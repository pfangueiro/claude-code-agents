"""Model preflight command: parsing, decisions, presentation, policy routing and ./framework models.

The real command is copied beside synthetic provider and routing modules in a disposable folder, so
no case reads a real configuration, starts a provider or depends on the sibling implementations.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / '.claude/skills/delivery/scripts'
SCRIPT = SCRIPTS / 'model_check.py'
CONTROL = ROOT / 'scripts/framework_control.py'
SENTINEL = 'sentinel-private-value'
PROVIDER_STUB = '''
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent


def inspect(options):
    (HERE / 'options.json').write_text(json.dumps(options))
    report = json.loads((HERE / 'report.json').read_text())
    if report == 'raise':
        raise RuntimeError('sentinel-private-value')
    return report
'''
POLICY_STUB = '''
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = Path(__file__).name


def answer(command, args, kwargs):
    with (HERE / 'calls.jsonl').open('a') as handle:
        handle.write(json.dumps([NAME, command, args, kwargs]) + '\\n')
    value = json.loads((HERE / 'answers.json').read_text())[command]
    if value == 'raise':
        raise RuntimeError('sentinel-private-value')
    return value


def status(**kwargs):
    return answer('status', [], kwargs)


def select(*args, **kwargs):
    return answer('select', list(args), kwargs)


def verify(*args, **kwargs):
    return answer('verify', list(args), kwargs)


def preferences(**kwargs):
    return answer('preferences', [], kwargs)
'''


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def entry(**changes) -> dict:
    return {'hidden': False, 'efforts': ['low', 'high'], 'upgrade': None, 'default_effort': 'low', **changes}


def catalog(source='codex-app-server', default='model-a', **models) -> dict:
    return {'source': source, 'default': default, 'models': models or {'model-a': entry()}}


def report(**changes) -> dict:
    return {'model': 'model-a', 'model_source': 'user-config', 'effort': 'high',
            'effort_source': 'user-config', 'catalog': catalog(), 'client_version': '1.2.3',
            'warnings': [], 'fallback': [], 'config_digest': 'a' * 64, 'control': 'per-invocation', **changes}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='model-check-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / 'home'
        self.home.mkdir(mode=0o700)
        self.tools = self.root / 'tools'
        self.tools.mkdir(mode=0o700)
        for name in ('model_check.py', 'controller_inputs.py'):
            shutil.copyfile(SCRIPTS / name, self.tools / name)
        for name in ('model_codex.py', 'model_claude.py'):
            (self.tools / name).write_text(PROVIDER_STUB)
        for name in ('model_routing.py', 'model_policy.py'):
            (self.tools / name).write_text(POLICY_STUB)
        environment = patch.dict(os.environ, {'HOME': str(self.home)})
        environment.start()
        self.addCleanup(environment.stop)
        for name in ('CLAUDE_CONFIG_DIR', 'CODEX_HOME'):
            os.environ.pop(name, None)
        self.cli = self.tools / 'fake-cli'
        self.cli.write_text('#!/bin/sh\nexit 97\n')
        self.cli.chmod(0o700)
        self.module = load('model_check_under_test', self.tools / 'model_check.py')
        self.report()

    def report(self, value=None, **changes) -> None:
        (self.tools / 'report.json').write_text(json.dumps(report(**changes) if value is None else value))

    def options(self) -> dict:
        return json.loads((self.tools / 'options.json').read_text())

    def private(self, name: str, value) -> Path:
        path = self.root / name
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        path.chmod(0o600)
        return path

    def run_main(self, *argv, **kwargs):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.module.main([str(item) for item in argv], **kwargs)
        return code, out.getvalue(), err.getvalue()

    def check(self, *argv) -> dict:
        code, out, err = self.run_main('check', '--json', *argv)
        self.assertNotEqual(code, 2, err)
        record = json.loads(out)
        self.assertEqual(code, {'READY': 0, 'FAIL': 1, 'INCOMPLETE': 3}[record['result']])
        return record

    def probed(self, *argv) -> dict:
        return self.check('--provider', 'codex', '--probe', '--cli', self.cli, *argv)


class Parsing(Base):
    def test_defaults_follow_the_provider_role_and_surface(self):
        cases = {
            ('--provider', 'claude'): ('claude', 'claude-cli', 'implement'),
            ('--provider', 'codex'): ('codex', 'codex-cli', 'coordinate'),
            ('--provider', 'codex', '--role', 'review'): ('codex', 'codex-review', 'review'),
            ('--provider', 'codex', '--review-model', 'model-a'): ('codex', 'codex-review', 'coordinate'),
            ('--surface', 'codex-review'): ('codex', 'codex-review', 'review'),
            ('--surface', 'claude-agent'): ('claude', 'claude-agent', 'implement'),
        }
        for argv, expected in cases.items():
            with self.subTest(argv):
                record = self.check(*argv)
                self.assertEqual((record['provider'], record['surface'], record['role']), expected)
                options = self.options()
                self.assertEqual((options['home'], options['cwd']), (str(self.home), os.getcwd()))
                self.assertEqual((options['probe'], options['cli'], options['catalog']), (False, None, None))

    def test_every_option_reaches_the_provider_module(self):
        self.check('--surface', 'claude-agent', '--model', 'opus[1m]', '--effort', 'high', '--agent', 'reviewer',
                   '--agent-model', 'model-b', '--agent-effort', 'low', '--session-model', 'model-c',
                   '--config-dir', self.root / 'profile', '--cwd', self.root)
        options = self.options()
        expected = {'model': 'opus[1m]', 'effort': 'high', 'agent': 'reviewer', 'agent_model': 'model-b',
                    'agent_effort': 'low', 'session_model': 'model-c', 'cwd': str(self.root),
                    'config_dir': str(self.root / 'profile')}
        self.assertEqual({key: options[key] for key in expected}, expected)

    def test_misused_options_are_friendly_usage_errors_and_inspect_nothing(self):
        cases = [
            ((), '--provider codex'), (('--surface', 'delivery-controller'), '--provider codex'),
            (('--provider', 'claude', '--surface', 'codex-cli'), 'other provider'),
            (('--provider', 'codex', '--probe'), 'used together'),
            (('--provider', 'codex', '--cli', self.cli), 'used together'),
            (('--provider', 'codex', '--probe', '--cli', 'codex'), 'absolute path'),
            (('--provider', 'claude', '--review-model', 'model-a'), 'codex-review'),
            (('--provider', 'claude', '--agent-model', 'model-a'), 'agent'),
            (('--provider', 'claude', '--effort', 'HIGH!'), 'effort name'),
        ]
        for argv, expected in cases:
            with self.subTest(argv):
                code, out, err = self.run_main('check', *argv)
                self.assertEqual((code, out), (2, ''))
                self.assertIn(expected, err)
                self.assertIn('Nothing was run', err)
        self.assertFalse((self.tools / 'options.json').exists())

    def test_usage_errors_do_not_repeat_private_values(self):
        secret = 'sk-' + 'a' * 30
        for argv in (('--api-key', secret), ('--model', secret), ('--model', f'https://{SENTINEL}/v1'),
                     ('--model', f'arn:aws:bedrock:{SENTINEL}'), ('--agent', f'/{SENTINEL}')):
            with self.subTest(argv):
                code, out, err = self.run_main('check', '--provider', 'claude', *argv)
                self.assertEqual(code, 2)
                self.assertNotIn(secret, out + err)
                self.assertNotIn(SENTINEL, out + err)

    def test_help_states_the_boundaries(self):
        code, out, _ = self.run_main('check', '--help')
        text = ' '.join(out.split())
        self.assertEqual(code, 0)
        for expected in ('never sends a model turn', 'credentials', 'profiles and settings', '--catalog'):
            self.assertIn(expected, text)
        code, out, _ = self.run_main()
        self.assertEqual(code, 0)
        self.assertIn('preferences', out)


class Decision(Base):
    def test_ready_needs_catalog_support_and_never_claims_execution(self):
        record = self.probed('--model', 'model-a', '--effort', 'high')
        self.assertEqual((record['result'], record['reasons'], record['mode']), ('READY', [], 'requested'))
        self.assertEqual((record['executed'], record['verified']), (False, False))
        self.assertEqual((record['availability'], record['catalog']['freshness']), ('listed', 'fetched-now'))

    def test_inherited_configuration_is_labelled_and_never_verified(self):
        record = self.probed()
        self.assertEqual((record['mode'], record['verified']), ('inherited', False))
        self.assertIn('inherited', record['notes'])
        self.report(model=None, model_source='unset')
        self.assertIn('model-unknown', self.probed()['reasons'])

    def test_a_losing_model_or_effort_flag_fails(self):
        cases = {
            'model': (('--model', 'model-b'), {}, 'requested-model-not-effective'),
            'review': (('--surface', 'codex-review', '--review-model', 'model-b'), {},
                       'requested-model-not-effective'),
            'agent': (('--surface', 'codex-spawn', '--agent-model', 'model-b'), {},
                      'requested-model-not-effective'),
            'effort': (('--effort', 'low'), {}, 'requested-effort-not-effective'),
            'adjusted': (('--effort', 'high'), {'adjusted_effort': 'low'}, 'effort-adjusted'),
        }
        for name, (argv, changes, reason) in cases.items():
            with self.subTest(name):
                self.report(**changes)
                record = self.probed(*argv)
                self.assertEqual(record['result'], 'FAIL')
                self.assertIn(reason, record['reasons'])

    def test_an_unknown_effort_is_a_gap_and_a_known_override_still_fails(self):
        gap, failure = 'requested-effort-unknown', 'requested-effort-not-effective'
        automatic = {'effort': None, 'warnings': ['effort-auto']}
        cases = {
            'inspection stopped': ('raise', gap),
            'report without fields': ({'model': 'model-a'}, gap),
            'unknown source': (report(effort=None, effort_source='unknown'), gap),
            'unknown parent': (report(effort=None, effort_source='parent-session-unknown'), gap),
            'withheld value': (report(effort='Not Plain'), gap),
            'automatic without a source': (report(**automatic, effort_source='unknown'), gap),
            'automatic override': (report(**automatic, effort_source='environment'), failure),
            'request not applied': (report(effort=None, effort_source='model-default'), failure),
            'another level': (report(effort='low'), failure),
        }
        for name, (value, reason) in cases.items():
            with self.subTest(name):
                self.report(value)
                record = self.probed('--effort', 'high')
                self.assertEqual(record['result'], 'INCOMPLETE' if reason == gap else 'FAIL')
                self.assertEqual([code for code in record['reasons'] if code in (gap, failure)], [reason])
                out = self.run_main('check', '--provider', 'codex', '--effort', 'high')[1]
                self.assertEqual('Another setting wins' in out, reason == failure)
                self.assertEqual('Effort: unknown' in out, reason == gap)

    def test_alias_and_main_model_on_an_agent_surface_are_not_mismatches(self):
        self.report(alias='opus')
        self.assertEqual(self.probed('--model', 'opus')['result'], 'READY')
        record = self.probed('--surface', 'codex-spawn', '--model', 'model-b')
        self.assertEqual(record['result'], 'READY')
        self.assertIn('main-model-not-agent', record['notes'])

    def test_explicit_model_needs_per_invocation_control(self):
        for control in ('role-default', 'inherit-only', 'unknown'):
            with self.subTest(control):
                self.report(control=control)
                record = self.probed('--model', 'model-a')
                self.assertEqual((record['result'], record['reasons']),
                                 ('INCOMPLETE', [f'model-control-{control}']))

    def test_availability_states_stay_distinct(self):
        cases = {
            'unlisted': (catalog(**{'model-b': entry()}), 'unlisted', 'model-unlisted'),
            'hidden': (catalog(**{'model-a': entry(hidden=True)}), 'hidden', 'model-hidden'),
            'no catalog': (None, 'unknown', 'catalog-unavailable'),
            'cached': (catalog('cached'), 'listed', 'catalog-not-current'),
            'bundled': (catalog('bundled'), 'listed', 'catalog-not-current'),
            'unknown': (catalog('unknown'), 'listed', 'catalog-age-unknown'),
        }
        for name, (value, availability, reason) in cases.items():
            with self.subTest(name):
                self.report(catalog=value)
                record = self.probed()
                self.assertEqual((record['result'], record['availability'], record['reasons']),
                                 ('INCOMPLETE', availability, [reason]))

    def test_older_listed_models_stay_usable(self):
        self.report(catalog=catalog(default='model-z', **{'model-a': entry(upgrade='model-z')}))
        record = self.probed('--model', 'model-a')
        self.assertEqual((record['result'], record['notes']), ('READY', ['upgrade-offered']))
        self.report(catalog=catalog(default='model-z'))
        self.assertIn('not-catalog-default', self.probed()['notes'])

    def test_unsupported_effort_fails_only_against_a_current_catalog(self):
        models = {'model-a': entry(efforts=['low'])}
        self.report(catalog=catalog(**models))
        self.assertEqual(self.probed()['reasons'], ['effort-unsupported'])
        self.report(catalog=catalog('cached', **models))
        record = self.probed()
        self.assertEqual(record['result'], 'INCOMPLETE')
        self.assertIn('effort-unsupported-unconfirmed', record['reasons'])
        self.report(catalog=catalog(**{'model-a': entry(efforts=None)}))
        self.assertEqual(self.probed()['reasons'], ['effort-support-unknown'])

    def test_an_adjusted_effort_fails_only_when_its_basis_is_certain(self):
        stale, rule = catalog('cached'), 'codex-0.180.0-rule'
        cases = {
            'current catalog': ({'adjusted_effort_basis': 'catalog'}, 'FAIL'),
            'stale catalog': ({'adjusted_effort_basis': 'catalog', 'catalog': stale}, 'INCOMPLETE'),
            'unlabelled and stale': ({'catalog': stale}, 'INCOMPLETE'),
            'cap': ({'adjusted_effort_basis': 'settings-cap', 'catalog': stale}, 'FAIL'),
            'cap then catalog': ({'adjusted_effort_basis': 'settings-cap-and-catalog', 'catalog': stale}, 'FAIL'),
            'rule of this version': ({'adjusted_effort_basis': rule, 'client_version': '0.180.0'}, 'FAIL'),
            'rule of another version': ({'adjusted_effort_basis': rule, 'client_version': '0.181.0'}, 'INCOMPLETE'),
            'rule without a version': ({'adjusted_effort_basis': rule, 'client_version': None}, 'INCOMPLETE'),
        }
        for name, (changes, result) in cases.items():
            with self.subTest(name):
                self.report(adjusted_effort='low', **changes)
                record = self.probed('--effort', 'high')
                self.assertEqual(record['result'], result)
                reason = 'effort-adjusted' if result == 'FAIL' else 'effort-adjusted-unconfirmed'
                self.assertIn(reason, record['reasons'])
                self.assertEqual('effort-adjusted' in record['reasons'], result == 'FAIL')
                self.assertEqual(record['effective']['adjusted_effort_basis'], changes.get('adjusted_effort_basis'))

    def test_an_inherited_adjustment_is_stated_as_fact_only_for_the_version_of_its_rule(self):
        for version, note in (('0.180.0', 'client-adjusts-effort'), ('0.181.0', 'client-may-adjust-effort'),
                              (None, 'client-may-adjust-effort')):
            with self.subTest(version):
                self.report(adjusted_effort='low', adjusted_effort_basis='codex-0.180.0-rule', client_version=version)
                record = self.probed()
                self.assertEqual((record['result'], record['notes']), ('READY', ['inherited', note]))
                out = self.run_main('check', '--provider', 'codex', '--probe', '--cli', self.cli)[1]
                self.assertIn('rule seen in Codex 0.180.0', out)
                self.assertEqual('not confirmed' in out, version != '0.180.0')

    def test_a_settled_alias_and_fixed_visibility_limits_do_not_block_ready(self):
        limits = ['managed-settings-unobserved', 'launch-flags-unobserved', 'account-access-unobserved']
        self.report(warnings=['alias-follows-parent-model', *limits])
        record = self.probed()
        self.assertEqual((record['result'], record['blocking_warnings']), ('READY', []))
        self.assertEqual(record['visibility_limits'], limits)
        self.report(visibility_limits=limits[:1], warnings=limits[:2])
        self.assertEqual(self.probed()['visibility_limits'], limits[:2])
        out = self.run_main('check', '--provider', 'codex', '--probe', '--cli', self.cli)[1]
        self.assertIn('Not visible from here: managed device settings, launch flags', out)
        self.report()
        self.assertEqual(self.probed()['visibility_limits'], [])
        self.assertNotIn('Not visible', self.run_main('check', '--provider', 'codex', '--probe', '--cli', self.cli)[1])
        self.report(adjusted_effort='low', adjusted_effort_basis=SENTINEL.upper(), visibility_limits=['Bad Value'])
        code, out, err = self.run_main('check', '--provider', 'codex', '--json')
        self.assertEqual((code, json.loads(out)['visibility_limits']), (3, []))
        self.assertIn('provider-report-invalid', json.loads(out)['reasons'])
        self.assertNotIn(SENTINEL.upper(), out + err)

    def test_provider_problems_are_incomplete_and_withhold_private_text(self):
        cases = {
            'raises': ('raise', 'provider-inspection-failed'),
            'not an object': ([], 'provider-report-invalid'),
            'missing field': ({'model': 'model-a'}, 'provider-report-invalid'),
            'endpoint': (report(model=f'https://{SENTINEL}/v1'), 'provider-report-invalid'),
            'account': (report(model='profile/123456789012/x'), 'provider-report-invalid'),
            'control text': (report(model_source=f'x\x1b[31m{SENTINEL}'), 'provider-report-invalid'),
            'raw warning': (report(warnings=[f'/Users/{SENTINEL}']), 'provider-report-invalid'),
            'warning': (report(warnings=['config-unreadable']), 'provider-warnings'),
        }
        for name, (value, reason) in cases.items():
            with self.subTest(name):
                self.report(value)
                code, out, err = self.run_main('check', '--provider', 'codex', '--json')
                self.assertEqual(code, 3)
                self.assertIn(reason, json.loads(out)['reasons'])
                for text in (SENTINEL, '123456789012', '\x1b'):
                    self.assertNotIn(text, out + err)
        self.report(dict(report(), extra=SENTINEL))
        self.assertNotIn(SENTINEL, json.dumps(self.probed()))

    def test_missing_provider_module_is_incomplete(self):
        (self.tools / 'model_codex.py').unlink()
        self.assertIn('provider-module-unavailable', self.check('--provider', 'codex')['reasons'])

    def test_retirement_notice_is_scoped_and_never_changes_the_result(self):
        name = 'gpt-5.6-sol'
        base = {'model': name, 'catalog': catalog(default=name, **{name: entry()})}
        cases = {
            'chatgpt': ({'auth_class': 'chatgpt', 'provider_id': 'openai'}, ['applies']),
            'unverified': ({}, ['unverified']),
            'api': ({'auth_class': 'api-key', 'provider_id': 'openai'}, []),
            'third party': ({'auth_class': 'chatgpt', 'provider_id': 'other'}, []),
            'other model': ({'model': 'model-a', 'catalog': catalog(), 'auth_class': 'chatgpt'}, []),
        }
        for label, (changes, expected) in cases.items():
            with self.subTest(label):
                self.report(**{**base, **changes})
                record = self.probed()
                self.assertEqual([item['applicability'] for item in record['advisories']], expected)
                self.assertEqual(record['result'], 'READY')
                self.assertTrue(all(item['source'].startswith('https://') for item in record['advisories']))


class Catalog(Base):
    def supplied(self, value, *argv) -> dict:
        return self.check('--provider', 'codex', '--catalog', self.private('catalog.json', value), *argv)

    def test_supplied_catalog_age_decides_readiness(self):
        now = dt.datetime.now(dt.timezone.utc)
        cases = {None: 'unknown', now: 'current', now - dt.timedelta(days=3): 'not-current',
                 now + dt.timedelta(days=3): 'unknown'}
        self.report(catalog=catalog('provided'))
        for moment, freshness in cases.items():
            with self.subTest(freshness):
                value = catalog('provided')
                if moment is not None:
                    value['observed_at'] = moment.strftime('%Y-%m-%dT%H:%M:%SZ')
                record = self.supplied(value)
                self.assertEqual(record['catalog']['freshness'], freshness)
                self.assertEqual(record['result'], 'READY' if freshness == 'current' else 'INCOMPLETE')
                self.assertEqual(self.options()['catalog'], catalog('provided'))

    def test_sdk_catalog_is_passed_through_for_claude_only(self):
        value = {'source': 'claude-sdk', 'data': [{'value': 'model-a', 'displayName': 'A'}]}
        path = self.private('sdk.json', value)
        self.check('--provider', 'claude', '--catalog', path)
        self.assertEqual(self.options()['catalog'], value)
        self.assertEqual(self.run_main('check', '--provider', 'codex', '--catalog', path)[0], 2)

    def test_unsafe_catalogs_are_refused_without_content(self):
        good = catalog('provided')
        cases = {
            'extra key': dict(good, note=SENTINEL), 'not an object': [SENTINEL],
            'bad source': dict(good, source=SENTINEL), 'bad entry': dict(good, models={'model-a': {'x': SENTINEL}}),
            'bad effort': dict(good, models={'model-a': entry(efforts=[f'/{SENTINEL}'])}),
            'integer hidden': dict(good, models={'model-a': entry(hidden=1)}),
            'bad time': dict(good, observed_at=SENTINEL), 'bad sdk item': {'source': 'claude-sdk', 'data': [SENTINEL]},
            'duplicate key': f'{{"source": "provided", "source": "{SENTINEL}"}}', 'not JSON': SENTINEL,
        }
        for name, value in cases.items():
            with self.subTest(name):
                path = self.private('bad.json', value)
                code, out, err = self.run_main('check', '--provider', 'claude', '--catalog', path)
                self.assertEqual((code, out), (2, ''))
                self.assertIn('--catalog was refused', err)
                self.assertNotIn(SENTINEL, err)
        shared = self.private('shared.json', good)
        shared.chmod(0o644)
        link = self.root / 'link.json'
        link.symlink_to(self.private('target.json', good))
        for path in (shared, link, self.root / 'absent.json'):
            self.assertEqual(self.run_main('check', '--provider', 'codex', '--catalog', path)[0], 2)
        self.assertFalse((self.tools / 'options.json').exists())


class Presentation(Base):
    def test_text_names_sources_reasons_and_limits(self):
        name = 'gpt-5.6-terra'
        self.report(model=name, adjusted_effort='low', fallback=['model-b'], warnings=['config-unreadable'],
                    catalog=catalog('cached', default='model-z', **{name: entry(upgrade='model-z')}))
        code, out, _ = self.run_main('check', '--provider', 'codex', '--effort', 'high')
        self.assertEqual(code, 3)  # a stored catalog cannot make the adjustment certain
        self.assertNotIn('[effort-adjusted]', out)
        for expected in ('Model preflight: INCOMPLETE (no model turn was run)', f'Model: {name} (from user-config)',
                         'You asked for effort: high', 'Effort after client adjustment: low (not confirmed',
                         'freshness not-current',
                         'Catalog default: model-z (not necessarily the latest)', 'Supported efforts: low, high',
                         'Offered upgrade: model-z', 'Configured fallback: model-b', '[effort-adjusted-unconfirmed]',
                         '[config-unreadable]', 'sign-in type not verified',
                         'billing were not checked', 'reroute or fall back'):
            self.assertIn(expected, out)

    def test_text_says_whether_an_alias_is_pinned_or_follows_the_parent(self):
        for warnings, expected in (([], 'opus is pinned to this model'),
                                   (['alias-follows-parent-model'], 'opus follows the model of the parent session')):
            with self.subTest(expected):
                self.report(alias='opus', warnings=warnings)
                out = self.run_main('check', '--provider', 'claude')[1]
                self.assertIn(f'Alias: {expected}', out)
                self.assertEqual('pinned' in out, not warnings)

    def test_a_model_without_effort_support_never_advises_choosing_a_level(self):
        none = {'model-a': entry(efforts=[], default_effort=None)}
        adjusted = {'adjusted_effort': 'low', 'adjusted_effort_basis': 'catalog'}
        cases = (('codex-app-server', {}, (), 1, ['effort-unsupported']),
                 ('codex-app-server', {}, ('--effort', 'high'), 1, ['effort-unsupported']),
                 ('codex-app-server', adjusted, ('--effort', 'high'), 1, ['effort-adjusted', 'effort-unsupported']),
                 ('cached', adjusted, ('--effort', 'high'), 3,
                  ['effort-adjusted-unconfirmed', 'catalog-not-current', 'effort-unsupported-unconfirmed']))
        for source, changes, argv, expected, reasons in cases:
            with self.subTest(source=source, reasons=reasons, argv=argv):
                self.report(catalog=catalog(source, **none), **changes)
                self.assertEqual(self.probed(*argv)['reasons'], reasons)
                code, out, _ = self.run_main('check', '--provider', 'codex', '--probe', '--cli', self.cli, *argv)
                self.assertEqual(code, expected)
                self.assertIn('lists no effort level for this model', out)
                for advice in ('listed effort', 'Choose an effort'):
                    self.assertNotIn(advice, out)
                if expected == 1:
                    self.assertIn('choose a model that lists effort support', out)
                    self.assertIn('take the effort source above to its owner', out)
        # A model that lists other levels keeps the advice to choose one of them.
        self.report(catalog=catalog(**{'model-a': entry(efforts=['low'])}))
        out = self.run_main('check', '--provider', 'codex', '--probe', '--cli', self.cli)[1]
        self.assertIn('Choose one of the listed efforts', out)
        self.assertNotIn('lists no effort level', out)

    def test_every_reason_and_note_code_has_text(self):
        self.report('raise')
        code, out, _ = self.run_main('check', '--provider', 'claude')
        self.assertEqual(code, 3)
        self.assertIn('Model: unknown (from unknown source)', out)
        for control in self.module.CONTROLS:
            if control != 'per-invocation':
                self.assertIn(f'model-control-{control}', self.module.GAPS)
        self.report(control='inherit-only')
        code, out, _ = self.run_main('check', '--provider', 'claude', '--surface', 'delivery-controller',
                                     '--session-model', 'model-b')
        self.assertEqual(code, 3)
        self.assertIn('separate owner opt-in', out)
        self.assertIn('active session model differs', out)
        texts = {**self.module.FAILURES, **self.module.GAPS, **self.module.NOTES, **self.module.WARNING_HELP,
                 **self.module.REASON_HELP, **self.module.VISIBILITY}
        for code in ('effort-adjusted-unconfirmed', 'client-may-adjust-effort', 'effort-capped',
                     'effort-cap-configured', 'effort-cap-uncertain', 'managed-settings-unobserved',
                     'review-model-setting-unverified', 'review-config-value-invalid',
                     'review-system-config-not-read'):
            self.assertIn(code, texts)


class Policy(Base):
    SELECTED = {'provider': 'claude', 'model': 'model-a', 'effort': 'high', 'fallback': False, 'extra': SENTINEL}

    def answers(self, *, version=2, state='active', decision='PLAN_READY', outcome='PASS', **changes) -> None:
        value = {'status': {'state': state, 'version': version, 'path': SENTINEL},
                 'select': {'decision': decision, 'reasons': [], 'selected': self.SELECTED
                            if decision == 'PLAN_READY' else None},
                 'verify': {'outcome': outcome}, 'preferences': {'active': False}, **changes}
        (self.tools / 'answers.json').write_text(json.dumps(value))

    def calls(self) -> list:
        path = self.tools / 'calls.jsonl'
        found = [json.loads(line) for line in path.read_text().splitlines()]
        path.unlink()
        return found

    def test_select_and_verify_use_the_helper_of_the_policy_version(self):
        for version, helper in ((1, 'model_policy.py'), (2, 'model_routing.py'), (None, 'model_routing.py')):
            with self.subTest(version):
                self.answers(version=version)
                code, out, err = self.run_main('select', '--request', '/r', '--capabilities', '/c')
                self.assertEqual((code, json.loads(out)['decision']), (0, 'PLAN_READY'))
                self.assertIn('Nothing was run', err)
                self.assertEqual('version 1 policy' in err, version == 1)
                self.assertEqual(self.calls()[-1], [helper, 'select', ['/r', '/c'], {}])
                code, _, _ = self.run_main('verify', '--selection', '/s', '--request', '/r', '--stream', '/e')
                self.assertEqual(code, 0)
                self.assertEqual(self.calls()[-1], [helper, 'verify', ['/s', '/r', None],
                                                    {'stream_path': '/e', 'observation_path': None}])

    def test_exit_codes_and_unknown_outcomes_fail_closed(self):
        for decision, expected in (('INHERIT', 0), ('INCOMPLETE', 3), ('SURPRISE', 3)):
            self.answers(decision=decision)
            self.assertEqual(self.run_main('select', '--request', '/r')[0], expected)
            self.assertEqual(self.run_main('preview', '--request', '/r')[0], expected)
        for outcome, expected in (('PASS', 0), ('FAIL', 1), ('INCOMPLETE', 3), ('SURPRISE', 3)):
            self.answers(outcome=outcome)
            argv = ('verify', '--selection', '/s', '--request', '/r', '--observation', '/o')
            self.assertEqual(self.run_main(*argv)[0], expected)

    def test_preview_describes_the_plan_without_making_a_record(self):
        self.answers()
        code, out, _ = self.run_main('preview', '--request', '/r')
        self.assertEqual(code, 0)
        self.assertIn('Approved request: claude model model-a, effort high', out)
        self.assertIn('nothing was run', out)
        code, out, _ = self.run_main('preview', '--request', '/r', '--json')
        record = json.loads(out)
        self.assertEqual((record['schema'], record['executed']), ('sdlc-model-preview/v1', False))
        self.assertNotIn(SENTINEL, out)

    def test_status_is_redacted_and_an_invalid_policy_is_incomplete(self):
        for state, expected in (('missing', 0), ('inactive', 0), ('active', 0), ('invalid', 3)):
            with self.subTest(state):
                self.answers(state=state, version=1)
                for flags in ((), ('--json',)):
                    code, out, err = self.run_main('status', *flags)
                    self.assertEqual(code, expected)
                    self.assertIn(state, out)
                    self.assertNotIn(SENTINEL, out + err)

    def test_status_names_a_policy_of_another_host_and_this_host_digest(self):
        digest = 'b' * 64
        status = {'state': 'invalid', 'version': 2, 'reasons': ['policy-host-mismatch'], 'machine_sha256': digest,
                  'path': SENTINEL}
        self.answers(status=status)
        code, out, _ = self.run_main('status')
        self.assertEqual(code, 3)
        for expected in ('Model policy: invalid', 'another machine or user', digest, 'activates nothing'):
            self.assertIn(expected, out)
        code, out, _ = self.run_main('status', '--json')
        record = json.loads(out)
        self.assertEqual((code, record['reasons'], record['machine_sha256']), (3, ['policy-host-mismatch'], digest))
        self.assertEqual(set(record), {'schema', 'state', 'version', 'handled_by', 'reasons', 'machine_sha256'})
        self.answers(status=dict(status, state='active', reasons=[f'/{SENTINEL}'], machine_sha256=SENTINEL))
        code, out, _ = self.run_main('status', '--json')
        record = json.loads(out)
        self.assertEqual((code, record['reasons'], record['machine_sha256']), (0, [], None))
        self.assertNotIn('another machine', self.run_main('status')[1])

    def test_preferences_and_helper_errors(self):
        self.answers()
        code, out, _ = self.run_main('preferences')
        self.assertEqual((code, json.loads(out)), (0, {'active': False}))
        self.answers(select='raise')
        code, out, err = self.run_main('select', '--request', '/r')
        self.assertEqual((code, out), (3, ''))
        self.assertIn('INCOMPLETE', err)
        self.assertNotIn(SENTINEL, err)
        (self.tools / 'model_routing.py').unlink()
        self.module = load('model_check_without_routing', self.tools / 'model_check.py')
        sys.modules.pop('sdlc_model_check_routing', None)
        self.assertEqual(self.run_main('status')[0], 3)


class EntryPoints(Base):
    def test_direct_isolated_run_ignores_modules_in_the_working_folder(self):
        work = self.root / 'work'
        work.mkdir()
        (work / 'controller_inputs.py').write_text('raise RuntimeError("wrong module")\n')
        (work / 'model_codex.py').write_text('raise RuntimeError("wrong module")\n')
        result = subprocess.run([sys.executable, '-I', '-B', str(self.tools / 'model_check.py'), 'check',
                                 '--provider', 'codex', '--json'], capture_output=True, text=True, cwd=work,
                                timeout=60, check=False)
        self.assertEqual(result.returncode, 3, result.stderr)
        self.assertEqual(json.loads(result.stdout)['effective']['model'], 'model-a')
        self.assertEqual(list(self.root.rglob('__pycache__')), [])

    def test_source_command_help_runs_from_the_checkout(self):
        for argv in ([str(SCRIPT), '--help'], [str(ROOT / 'framework'), 'models', '--help']):
            with self.subTest(Path(argv[0]).name):
                result = subprocess.run([sys.executable, '-I', '-B', *argv], capture_output=True, text=True,
                                        cwd=self.root, timeout=60, check=False)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('preferences', result.stdout)

    def test_framework_forwards_models_lazily_with_raw_arguments(self):
        control = load('framework_control_for_models', CONTROL)
        fake = self.root / 'fake.py'
        fake.write_text('import json\n\n\ndef main(argv, *, invocation):\n'
                        '    print(json.dumps([argv, invocation]))\n    return 3\n')
        for command in ('check', 'scope', 'status', 'preview', 'select', 'verify', 'preferences'):
            out = io.StringIO()
            with patch.object(control, 'MODEL_CHECK', fake), contextlib.redirect_stdout(out):
                code = control.main(['models', command, '--unknown=value'])
            self.assertEqual((code, json.loads(out.getvalue())),
                             (3, [[command, '--unknown=value'], './framework models']))
        err = io.StringIO()
        with patch.object(control, 'MODEL_CHECK', self.root / 'absent.py'), contextlib.redirect_stderr(err):
            self.assertEqual(control.main(['models', 'check']), 2)
        self.assertIn('nothing was run', err.getvalue())

    def test_framework_status_points_to_the_check_without_running_it(self):
        control = load('framework_control_for_status', CONTROL)
        broken = self.root / 'broken.py'
        broken.write_text('raise RuntimeError("status loaded the model check")\n')
        clean = {'state': 'incomplete', 'exit': 2, 'detail': 'synthetic'}
        with patch.object(control, 'MODEL_CHECK', broken), \
                patch.object(control, 'compare_with_checkout', return_value=clean):
            shown = {}
            for flags in ((), ('--json',)):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    self.assertEqual(control.main(['status', *flags]), 2)
                shown[flags] = out.getvalue()
        pointer = ('Models: not checked by status. Before a run, use ./framework models check --provider codex '
                   '(or claude)')
        self.assertEqual(control.MODELS_POINTER, pointer)
        # The pointer is one line of the readable report. It is text and the broken check never loaded.
        self.assertEqual(shown[()].splitlines().count(pointer), 1)
        self.assertNotIn('Models: not checked by status', shown[('--json',)])
        self.assertEqual(set(json.loads(shown[('--json',)])),
                         {'schema', 'exit_code', 'installed', 'source_comparison'})
        self.assertNotIn('framework_model_check', sys.modules)


if __name__ == '__main__':
    unittest.main()
