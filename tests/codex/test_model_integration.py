"""The models command with its real provider adapters, router and version 1 helper together.

Homes, projects, policies and executables are synthetic and disposable. The Codex client is a
local script that answers four metadata methods. No provider, account, network, controller or
real configuration is used, and passing here says nothing about any real model.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / '.claude/skills/delivery/scripts/model_check.py'
LAUNCHER = ROOT / 'framework'
SENTINEL = 'sentinel-private-value'
SECRET = 'sk-' + 'a' * 24  # fits the effort identifier shape, so only a credential check stops it
GIT_SHA = 'a' * 40
MODEL = 'vendor-model-a'
FAKE_CODEX = '''
import json, os, sys
here = os.path.dirname(os.path.abspath(__file__))
plan = json.load(open(os.path.join(here, 'plan.json')))
print('sentinel-private-value', file=sys.stderr)
for line in sys.stdin:
    message = json.loads(line)
    if 'id' not in message:
        continue
    method = message['method']
    if method == plan.get('reject'):
        reply = dict(error=dict(code=-1, message='sentinel-private-value'))
    else:
        reply = dict(result=plan[method])
    print(json.dumps(dict(reply, id=message['id'])), flush=True)
'''


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def stamp(offset: int = 0) -> str:
    moment = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=offset)
    return moment.strftime('%Y-%m-%dT%H:%M:%SZ')


def row(name: str, efforts=('low', 'high'), **changes) -> dict:
    return {'id': name, 'model': name, 'hidden': False, 'isDefault': False, 'upgrade': None,
            'defaultReasoningEffort': 'low',
            'supportedReasoningEfforts': [{'reasoningEffort': item} for item in efforts], **changes}


def catalog(*names: str, **changes) -> dict:
    entry = {'hidden': False, 'efforts': ['low', 'high'], 'upgrade': None, 'default_effort': None, **changes}
    return {'source': 'provided', 'default': None, 'observed_at': stamp(-60),
            'models': {name: entry for name in names}}


class Integration(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix='model-integration-')
        self.addCleanup(holder.cleanup)
        self.root = Path(holder.name).resolve()
        self.home, self.project, self.bin = (self.root / name for name in ('home', 'project', 'bin'))
        for folder in (self.home / '.codex', self.home / '.claude', self.project / '.git', self.bin):
            folder.mkdir(parents=True, mode=0o700)
        environment = patch.dict(os.environ, {'HOME': str(self.home), 'PATH': '/usr/bin:/bin'}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.module = load('model_check_integration', SCRIPT)
        codex = self.module._load_sibling('sdlc_model_check_codex', 'model_codex.py')
        # The host system files are the only input outside HOME. The router takes the owner home from HOME.
        change = patch.object(codex, 'SYSTEM_FILES', ())
        change.start()
        self.addCleanup(change.stop)
        self.codex = codex

    def write(self, path: Path, value, mode: int = 0o600) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        path.write_text(value if isinstance(value, str) else json.dumps(value))
        path.chmod(mode)
        return path

    def codex_config(self, text: str) -> Path:
        return self.write(self.home / '.codex/config.toml', text)

    def claude_settings(self, value) -> Path:
        return self.write(self.home / '.claude/settings.json', value)

    def codex_cli(self, *rows, config=None, **plan) -> Path:
        plan = {'initialize': {'userAgent': 'sdlc_model_check/0.180.0 (Test)'},
                'config/read': {'config': config or {'model': MODEL}, 'origins': {}},
                'model/list': {'data': list(rows) or [row(MODEL)], 'nextCursor': None}, **plan}
        self.write(self.bin / 'plan.json', plan)
        return self.write(self.bin / 'codex', f'#!{os.path.realpath(sys.executable)} -I\n{FAKE_CODEX}', 0o700)

    def claude_cli(self, version: str = '2.1.300') -> Path:
        return self.write(self.bin / 'claude', f'#!/bin/sh\necho "{version} (Claude Code)"\n', 0o700)

    def main(self, *argv) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = self.module.main([str(item) for item in argv])
        for private in (SENTINEL, SECRET, str(self.root), self.root.name):
            self.assertNotIn(private, out.getvalue() + err.getvalue())
        return code, out.getvalue(), err.getvalue()

    def check(self, provider: str, *argv) -> dict:
        code, out, err = self.main('check', '--provider', provider, '--cwd', self.project, '--json', *argv)
        self.assertNotEqual(code, 2, err)
        record = json.loads(out)
        self.assertEqual(code, {'READY': 0, 'FAIL': 1, 'INCOMPLETE': 3}[record['result']])
        self.assertEqual((record['executed'], record['verified']), (False, False))
        return record

    def supplied(self, value) -> tuple:
        return '--catalog', self.write(self.root / 'catalog.json', value)


class CodexChecks(Integration):
    def probe(self, *argv, rows=(), **plan) -> dict:
        return self.check('codex', '--probe', '--cli', self.codex_cli(*rows, **plan), *argv)

    def test_inherited_setup_without_a_policy_reads_the_client(self):
        record = self.probe()
        self.assertEqual((record['result'], record['mode'], record['effective']['model']),
                         ('READY', 'inherited', MODEL))
        self.assertEqual((record['catalog']['freshness'], record['catalog']['may_be_cached']), ('fetched-now', True))
        self.assertEqual(record['client_version'], '0.180.0')

    def test_configuration_alone_is_incomplete(self):
        self.codex_config(f'model = "{MODEL}"\n')
        record = self.check('codex')
        self.assertEqual((record['result'], record['reasons']), ('INCOMPLETE', ['catalog-unavailable']))

    def test_unknown_visibility_hidden_and_unlisted_are_not_support(self):
        cases = {'visibility-unknown': row(MODEL, hidden=None), 'hidden': row(MODEL, hidden=True),
                 'unlisted': row('other-model')}
        for availability, item in cases.items():
            with self.subTest(availability):
                record = self.probe('--model', MODEL, rows=[item])
                self.assertEqual((record['result'], record['availability'], record['reasons']),
                                 ('INCOMPLETE', availability, [f'model-{availability}']))

    def test_rejected_metadata_is_unknown_and_private(self):
        self.codex_config(f'model = "{MODEL}"\n')
        for method in ('initialize', 'config/read', 'model/list'):
            with self.subTest(method):
                record = self.probe(reject=method)
                self.assertEqual((record['result'], record['catalog']), ('INCOMPLETE', None))
                self.assertIn('probe-request-rejected', record['blocking_warnings'])

    def test_review_model_belongs_to_native_review_only(self):
        items = [row(MODEL), row('review-b')]
        pinned = {'model': MODEL, 'review_model': 'review-b'}
        record = self.probe('--surface', 'codex-cli', '--role', 'review', '--review-model', 'review-c',
                            rows=items, config=pinned)
        self.assertEqual((record['result'], record['effective']['model']), ('READY', MODEL))
        self.assertIn('review-model-not-used', record['notes'])
        self.assertIsNone(record['requested']['model'])
        record = self.probe('--surface', 'codex-review', '--review-model', 'review-b', rows=items)
        self.assertEqual((record['result'], record['effective']['model']), ('READY', 'review-b'))
        record = self.probe('--surface', 'codex-review', '--model', MODEL, rows=items, config=pinned)
        self.assertEqual((record['result'], record['reasons']), ('FAIL', ['requested-model-not-effective']))

    def test_inherited_effort_the_client_adjusts_is_not_a_failure(self):
        record = self.probe('--surface', 'codex-review', rows=[row(MODEL, ('xhigh',)), row('review-b')],
                            config={'model': MODEL, 'review_model': 'review-b', 'model_reasoning_effort': 'xhigh'})
        self.assertEqual((record['result'], record['effective']['adjusted_effort']), ('READY', 'low'))
        self.assertIn('client-adjusts-effort', record['notes'])

    def test_the_adjustment_rule_is_certain_only_for_the_client_version_it_was_seen_in(self):
        rows = [row(MODEL, ('xhigh',)), row('review-b')]
        config = {'model': MODEL, 'review_model': 'review-b', 'model_reasoning_effort': 'xhigh'}
        other = {'initialize': {'userAgent': 'sdlc_model_check/0.181.0 (Test)'}}
        record = self.probe('--surface', 'codex-review', rows=rows, config=config, **other)
        self.assertEqual((record['result'], record['effective']['adjusted_effort_basis']),
                         ('READY', 'codex-0.180.0-rule'))
        self.assertIn('client-may-adjust-effort', record['notes'])
        self.assertNotIn('client-adjusts-effort', record['notes'])
        out = self.main('check', '--provider', 'codex', '--cwd', self.project, '--surface', 'codex-review',
                        '--probe', '--cli', self.codex_cli(*rows, config=config, **other))[1]
        self.assertIn('rule seen in Codex 0.180.0, not confirmed for this client', out)
        asked = ('--surface', 'codex-review', '--effort', 'xhigh')
        record = self.probe(*asked, rows=rows, config=config, **other)
        self.assertEqual((record['result'], record['reasons']), ('INCOMPLETE', ['effort-adjusted-unconfirmed']))
        record = self.probe(*asked, rows=rows, config=config)
        self.assertEqual(record['result'], 'FAIL')
        self.assertIn('effort-adjusted', record['reasons'])

    def test_files_alone_name_the_managed_layer_they_cannot_see(self):
        self.codex_config(f'model = "{MODEL}"\n')
        self.assertEqual(self.check('codex')['visibility_limits'], ['managed-settings-unobserved'])
        out = self.main('check', '--provider', 'codex', '--cwd', self.project)[1]
        self.assertIn('Not visible from here: managed device settings', out)
        self.assertEqual(self.probe()['visibility_limits'], [])

    def test_spawn_request_competes_with_the_agent_definition(self):
        argv = ('--surface', 'codex-spawn', '--agent', 'helper', '--agent-model', MODEL, '--agent-effort', 'high')
        definition = self.write(self.home / '.codex/agents/helper.toml', 'name = "helper"\n')
        self.assertEqual(self.probe(*argv)['result'], 'READY')
        definition.write_text('name = "helper"\nmodel = "agent-c"\n')
        record = self.probe(*argv, rows=[row(MODEL), row('agent-c')])
        self.assertEqual((record['result'], record['effective']['model']), ('FAIL', 'agent-c'))
        self.assertIn('requested-model-not-effective', record['reasons'])

    def test_spawn_inherits_the_main_model_and_names_unused_effort(self):
        record = self.probe('--surface', 'codex-spawn', '--model', MODEL, '--effort', 'high')
        self.assertEqual((record['result'], record['effective']['model']), ('READY', MODEL))
        for note in ('main-model-not-agent', 'main-effort-not-agent'):
            self.assertIn(note, record['notes'])

    def test_fork_ignores_an_explicit_model(self):
        record = self.probe('--surface', 'codex-fork', '--session-model', MODEL, '--agent-model', 'other-model')
        self.assertEqual(record['result'], 'FAIL')
        self.assertIn('model-control-inherit-only', record['reasons'])

    def test_system_configuration_blocks_only_when_the_client_was_not_asked(self):
        system = self.write(self.root / 'system.toml', 'model = "system-model"\n')
        self.codex_config(f'model = "{MODEL}"\n')
        with patch.object(self.codex, 'SYSTEM_FILES', (str(system),)):
            self.assertIn('system-config-not-read', self.check('codex')['blocking_warnings'])
            self.assertEqual(self.probe()['blocking_warnings'], [])

    def test_probe_and_catalog_conflict_and_missing_folders_are_reported(self):
        code, _, err = self.main('check', '--provider', 'codex', '--probe', '--cli', self.codex_cli(),
                                 *self.supplied(catalog(MODEL)))
        self.assertEqual(code, 2)
        self.assertIn('one catalog source', err)
        record = self.check('codex', '--config-dir', self.root / 'absent', '--model', MODEL)
        self.assertIn('config-dir-missing', record['blocking_warnings'])

    def test_configuration_secrets_and_placeholders_are_withheld(self):
        for text in (f'model = "{MODEL}"\nmodel_reasoning_effort = "{SECRET}"\n', 'model = "<your-model>"\n',
                     f'model = "{"0a" * 16}"\n', f'model = "https://{SENTINEL}/v1"\n'):
            with self.subTest(text):
                self.codex_config(text)
                self.assertEqual(self.check('codex')['result'], 'INCOMPLETE')
                self.assertNotIn('0a' * 16, self.main('check', '--provider', 'codex', '--cwd', self.project)[1])

    def test_profiles_are_read_separately(self):
        other = self.root / 'other-profile'
        self.write(other / 'config.toml', 'model = "other-model"\n')
        self.codex_config(f'model = "{MODEL}"\n')
        first, second = self.check('codex'), self.check('codex', '--config-dir', other)
        self.assertEqual([item['effective']['model'] for item in (first, second)], [MODEL, 'other-model'])
        self.assertNotEqual(first['config_digest'], second['config_digest'])

    def test_retirement_notice_is_dated_conditional_and_not_a_result(self):
        for name, candidate in (('gpt-5.6-sol', 'GPT-6.2 Sol'), ('gpt-5.6-terra', 'GPT-6.1 Terra')):
            with self.subTest(name):
                record = self.probe('--model', name, rows=[row(name)])
                notice, = record['advisories']
                self.assertEqual((record['result'], notice['applicability'], notice['candidate']),
                                 ('READY', 'unverified', candidate))
                self.assertEqual((notice['retired_for_most_on'], notice['switching_from']),
                                 ('2026-12-02', '2026-12-23'))
                self.assertTrue(notice['source'].startswith('https://learn.chatgpt.com/docs/models#'))
                for text in ('Daybreak Blue', 'UAE', 'does not show'):
                    self.assertIn(text, notice['text'])
        custom = {'model': 'gpt-5.6-sol', 'model_provider': 'private'}
        self.assertEqual(self.probe(rows=[row('gpt-5.6-sol')], config=custom)['advisories'], [])


class ClaudeChecks(Integration):
    def test_explicit_choice_with_a_supplied_catalog_is_ready(self):
        record = self.check('claude', '--model', MODEL, '--effort', 'high', *self.supplied(catalog(MODEL)))
        self.assertEqual((record['result'], record['reasons'], record['blocking_warnings']), ('READY', [], []))
        self.assertIn('managed-settings-unobserved', record['provider_warnings'])

    def test_an_inherited_effort_on_a_model_without_effort_support_fails_with_usable_advice(self):
        self.claude_settings({'model': MODEL, 'effortLevel': 'high'})
        for name, fields in (('flag', {'supportsEffort': False}), ('empty', {'supportedEffortLevels': []})):
            with self.subTest(name):
                known = self.supplied({'source': 'claude-sdk', 'observed_at': stamp(-60),
                                       'data': [{'value': MODEL, **fields}]})
                record = self.check('claude', *known)
                self.assertEqual((record['result'], record['requested']['effort'], record['effective']['effort']),
                                 ('FAIL', None, 'high'))
                self.assertIn('effort-unsupported', record['reasons'])
                code, out, _ = self.main('check', '--provider', 'claude', '--cwd', self.project, *known)
                self.assertEqual(code, 1)
                self.assertIn('take the effort source above to its owner', out)
                self.assertNotIn('listed efforts', out)

    def test_probe_reports_the_version_and_never_promises_a_catalog(self):
        argv = ('check', '--provider', 'claude', '--cwd', self.project, '--model', MODEL, '--probe', '--cli',
                self.claude_cli())
        code, out, _ = self.main(*argv)
        self.assertEqual(code, 3)
        self.assertIn('2.1.300', out)
        self.assertIn('--catalog', out)
        self.assertNotIn('--probe', out)
        self.assertEqual(self.main(*argv, *self.supplied(catalog(MODEL)))[0], 0)

    def test_aliases_are_reported_plainly(self):
        record = self.check('claude', '--model', 'opus', *self.supplied(catalog('opus')))
        self.assertEqual((record['result'], record['reasons']), ('INCOMPLETE', ['alias-unresolved']))
        self.claude_settings({'env': {'ANTHROPIC_DEFAULT_OPUS_MODEL': MODEL}})
        for name in ('opus', 'Opus', 'opus[1m]'):
            with self.subTest(name):
                known = self.supplied(catalog(MODEL, MODEL + '[1m]'))
                self.assertEqual(self.check('claude', '--model', name, *known)['result'], 'READY')

    def test_a_complete_agent_call_is_settled_once_the_client_version_is_known(self):
        self.claude_settings({'env': {'ANTHROPIC_DEFAULT_OPUS_MODEL': MODEL}})
        family_parent = 'vendor-opus-a'
        argv = ('--surface', 'claude-agent', '--agent-model', 'opus', '--agent-effort', 'high',
                *self.supplied(catalog(MODEL, family_parent)))
        probe = ('--probe', '--cli', self.claude_cli())
        parent = ('--session-model', family_parent)
        # Two independent unknowns. Each one alone keeps the call unsettled.
        record = self.check('claude', *argv)
        self.assertEqual((record['result'], sorted(record['blocking_warnings'])),
                         ('INCOMPLETE', ['alias-parent-family-unknown', 'per-call-effort-version-unknown']))
        record = self.check('claude', *argv, *probe)
        self.assertEqual((record['result'], record['blocking_warnings']),
                         ('INCOMPLETE', ['alias-parent-family-unknown']))
        self.assertIn('alias-unresolved', record['reasons'])
        record = self.check('claude', *argv, *parent)
        self.assertEqual((record['result'], record['blocking_warnings']),
                         ('INCOMPLETE', ['per-call-effort-version-unknown']))
        # A parent of the same family and a known client version settle it on the parent's model.
        record = self.check('claude', *argv, *parent, *probe)
        self.assertEqual((record['result'], record['effective']['model']), ('READY', family_parent))
        # A parent of no known family is still unknown, so a named parent alone proves nothing.
        record = self.check('claude', *argv, '--session-model', MODEL, *probe)
        self.assertEqual(record['blocking_warnings'], ['alias-parent-family-unknown'])
        record = self.check('claude', *argv, *parent, '--probe', '--cli', self.claude_cli('2.1.200'))
        self.assertEqual(record['result'], 'FAIL')

    def test_a_fallback_alias_does_not_block_a_concrete_choice(self):
        self.claude_settings({'fallbackModel': ['sonnet']})
        record = self.check('claude', '--model', MODEL, *self.supplied(catalog(MODEL)))
        self.assertEqual((record['result'], record['fallback']), ('READY', ['sonnet']))
        self.assertIn('fallback-configured', record['notes'])

    def test_rejections_and_overrides_fail(self):
        known = self.supplied(catalog(MODEL))
        self.claude_settings({'availableModels': ['haiku']})
        self.assertEqual(self.check('claude', '--model', MODEL, *known)['reasons'], ['model-not-allowlisted'])
        self.claude_settings({'env': {'CLAUDE_CODE_EFFORT_LEVEL': 'low'}})
        record = self.check('claude', '--model', MODEL, '--effort', 'high', *known)
        self.assertEqual(record['reasons'], ['requested-effort-not-effective'])

    def test_a_blank_effort_override_is_unknown_and_an_automatic_one_is_a_conflict(self):
        asked = ('--model', MODEL, '--effort', 'high', *self.supplied(catalog(MODEL)))
        with patch.dict(os.environ, {'CLAUDE_CODE_EFFORT_LEVEL': 'high'}):
            self.claude_settings({'env': {'CLAUDE_CODE_EFFORT_LEVEL': ''}})
            record = self.check('claude', *asked)
            self.assertEqual((record['result'], record['reasons']),
                             ('INCOMPLETE', ['requested-effort-unknown', 'provider-warnings']))
            out = self.main('check', '--provider', 'claude', '--cwd', self.project, *asked)[1]
            self.assertIn('blank', out)
            self.assertNotIn('See the provider configuration', out)
            self.assertNotIn('Another setting wins', out)
        for value in ('auto', 'unset'):
            with self.subTest(value):
                self.claude_settings({'env': {'CLAUDE_CODE_EFFORT_LEVEL': value}})
                record = self.check('claude', *asked)
                self.assertEqual((record['result'], record['reasons']), ('FAIL', ['requested-effort-not-effective']))

    def test_a_visible_cap_fails_a_higher_request_without_catalog_support(self):
        self.claude_settings({'maxEffortLevel': 'low'})
        for name, known in (('absent', ()), ('unlisted', self.supplied(catalog('other-model')))):
            with self.subTest(name):
                record = self.check('claude', '--model', MODEL, '--effort', 'high', *known)
                self.assertEqual((record['result'], record['effective']['adjusted_effort'],
                                  record['effective']['adjusted_effort_basis']), ('FAIL', 'low', 'settings-cap'))
                record = self.check('claude', '--model', MODEL, '--effort', 'low', *known)
                self.assertEqual(record['result'], 'INCOMPLETE')

    def test_an_effort_adjustment_is_certain_from_a_cap_or_a_current_catalog_only(self):
        asked = ('--model', MODEL, '--effort', 'high')
        dated = catalog(MODEL, efforts=['low'])
        undated = {key: value for key, value in dated.items() if key != 'observed_at'}
        record = self.check('claude', *asked, *self.supplied(undated))
        self.assertEqual(record['result'], 'INCOMPLETE')
        self.assertIn('effort-adjusted-unconfirmed', record['reasons'])
        self.assertNotIn('effort-adjusted', record['reasons'])
        self.assertEqual(record['effective']['adjusted_effort_basis'], 'catalog')
        out = self.main('check', '--provider', 'claude', '--cwd', self.project, *asked, *self.supplied(undated))[1]
        self.assertIn('Effort after client adjustment: low (not confirmed', out)
        self.assertNotIn('would change the effort', out)
        record = self.check('claude', *asked, *self.supplied(dated))
        self.assertEqual((record['result'], record['reasons']), ('FAIL', ['effort-adjusted']))
        # A visible cap does not depend on the catalog, so it stays a failure with a stale one.
        self.claude_settings({'maxEffortLevel': 'low'})
        listed = {key: value for key, value in catalog(MODEL).items() if key != 'observed_at'}
        record = self.check('claude', *asked, *self.supplied(listed))
        self.assertEqual((record['result'], record['effective']['adjusted_effort_basis']), ('FAIL', 'settings-cap'))
        self.assertIn('effort-adjusted', record['reasons'])
        out = self.main('check', '--provider', 'claude', '--cwd', self.project, *asked, *self.supplied(listed))[1]
        self.assertIn('capped by maxEffortLevel', out)
        self.assertNotIn('See the provider configuration', out)

    def test_layers_that_files_cannot_show_are_named_in_text(self):
        known = self.supplied(catalog(MODEL))
        record = self.check('claude', '--model', MODEL, *known)
        self.assertEqual(record['result'], 'READY')
        self.assertIn('managed-settings-unobserved', record['visibility_limits'])
        out = self.main('check', '--provider', 'claude', '--cwd', self.project, '--model', MODEL, *known)[1]
        self.assertIn('Not visible from here: managed device settings, launch flags, account access', out)

    def test_automatic_effort_is_an_accepted_request(self):
        argv = ('--model', MODEL, '--effort', 'auto', *self.supplied(catalog(MODEL)))
        self.assertEqual(self.check('claude', *argv)['result'], 'READY')
        self.claude_settings({'env': {'CLAUDE_CODE_EFFORT_LEVEL': 'low'}})
        self.assertEqual(self.check('claude', *argv)['result'], 'FAIL')

    def test_unknown_visibility_from_sdk_metadata_is_not_support(self):
        path = self.supplied({'source': 'claude-sdk', 'observed_at': stamp(-60),
                              'data': [{'value': MODEL, 'supportedEffortLevels': ['low']}]})
        self.assertEqual(self.check('claude', '--model', MODEL, *path)['reasons'], ['model-visibility-unknown'])

    def test_project_settings_need_trust_only_when_they_matter(self):
        self.write(self.project / '.claude/settings.json', {'model': MODEL})
        known = self.supplied(catalog(MODEL))
        self.assertIn('workspace-trust-unobserved', self.check('claude', *known)['blocking_warnings'])
        self.assertEqual(self.check('claude', '--model', MODEL, *known)['result'], 'READY')

    def test_environment_of_another_profile_is_a_blocker(self):
        other = self.root / 'other-profile'
        other.mkdir()
        with patch.dict(os.environ, {'ANTHROPIC_MODEL': 'other-model'}):
            record = self.check('claude', '--config-dir', other)
        self.assertIn('process-environment-from-active-profile', record['blocking_warnings'])

    def test_unreadable_settings_and_credentials_stay_private(self):
        for value in (f'{{"apiKeyHelper": "{SENTINEL}"', {'model': f'arn:aws:bedrock:{SENTINEL}'},
                      {'effortLevel': SECRET}, {'env': {'ANTHROPIC_BASE_URL': f'https://{SENTINEL}'}}):
            with self.subTest(value):
                self.claude_settings(value)
                self.assertEqual(self.check('claude', '--model', MODEL)['result'], 'INCOMPLETE')
                self.main('check', '--provider', 'claude', '--cwd', self.project)


class ScopeAndPolicy(Integration):
    def scope_argv(self, **changes) -> list:
        values = {'--provider': 'claude', '--profile-id': 'profile-one', '--config-dir': self.home / '.claude',
                  '--cli': self.bin / 'client', '--cwd': self.project, **changes}
        return ['scope', *(item for pair in values.items() for item in pair)]

    def client(self) -> Path:
        # Running this client would leave a marker, so its absence shows it was only hashed.
        return self.write(self.bin / 'client', f'#!/bin/sh\ntouch "{self.root}/ran"\n', 0o700)

    def scope_sha(self) -> str:
        code, out, _ = self.main(*self.scope_argv(), '--json')
        self.assertEqual(code, 0)
        return json.loads(out)['scope_sha256']

    def test_scope_shows_digests_without_running_the_client(self):
        self.client()
        digest = self.scope_sha()
        routing = self.module._routing()
        direct = routing.scope(provider='claude', profile_id='profile-one', config_dir=str(self.home / '.claude'),
                               executable=str(self.bin / 'client'), cwd=str(self.project))
        self.assertEqual(digest, direct['scope_sha256'])
        code, out, _ = self.main(*self.scope_argv())
        self.assertEqual(code, 0)
        self.assertIn(digest, out)
        self.assertFalse((self.root / 'ran').exists())
        self.claude_settings({'model': MODEL})
        self.assertNotEqual(self.scope_sha(), digest)

    def test_unknown_scope_and_missing_options(self):
        self.client()
        for flags in ((), ('--json',)):
            code, out, _ = self.main(*self.scope_argv(**{'--cwd': self.root / 'absent'}), *flags)
            self.assertEqual(code, 3)
            self.assertIn('unknown', out)
        for name in ('--provider', '--profile-id', '--config-dir', '--cli', '--cwd'):
            argv = self.scope_argv()
            index = argv.index(name)
            del argv[index:index + 2]
            self.assertEqual(self.main(*argv)[0], 2, name)
        self.assertEqual(self.main(*self.scope_argv(**{'--cli': 'client'}))[0], 2)

    def evaluation(self) -> dict:
        raw = json.dumps({'schema': 'verified-handoff/agent-eval-result/v2', 'outcome': 'PASS', 'reasons': [],
                          'results': [{'arm': arm, 'task': 'feature-clamp', 'outcome': 'PASS',
                                       'observed_model': MODEL} for arm in ('baseline', 'candidate')]})
        path = self.write(self.root / 'evaluation/result.json', raw)
        return {'path': str(path), 'sha256': hashlib.sha256(raw.encode()).hexdigest()}

    def policy(self, value: dict) -> None:
        self.write(self.home / '.config/sdlc/model-policy.json', value)
        for folder in (self.home / '.config', self.home / '.config/sdlc'):
            folder.chmod(0o700)

    def request(self, **changes) -> Path:
        return self.write(self.root / 'request.json', {
            'task_id': 'task-1', 'source': {'kind': 'git-sha', 'value': GIT_SHA}, 'declared_by': 'coordinator',
            'provider': 'claude', 'role': 'implement', 'risk': 'critical', **changes})

    def evidence(self, **changes) -> Path:
        support = {MODEL: {'available': True, 'resolves_to': MODEL, 'efforts': ['high']}}
        return self.write(self.root / 'evidence.json', {
            'provider': 'claude', 'observed_at': stamp(-60), 'observed_by': 'owner', 'client_version': '9.9.9',
            'model_control': 'per-invocation', 'effort_control': 'per-invocation', 'models': support, **changes})

    def version_one(self) -> tuple:
        self.policy({'version': 1, 'active': True, 'evidence_max_age_seconds': 3600,
                     'routes': {'claude': {'critical': ['first']}},
                     'bindings': {'first': {'provider': 'claude', 'model': MODEL, 'effort': None, 'pinned': True,
                                            'capabilities': ['code'], 'status': 'approved',
                                            'evaluation': dict(self.evaluation(), model=MODEL),
                                            'approval': {'by': 'owner', 'at': stamp(-60)}}}})
        return (self.request(version=1, surface='claude-cli', capabilities=['code']),
                self.evidence(version=1, surface='claude-cli'))

    def machine(self) -> str:
        """The digest an owner activation names, as the command itself shows it."""
        code, out, _ = self.main(*self.scope_argv(), '--json')
        self.assertEqual(code, 0)
        return json.loads(out)['components']['machine_sha256']

    def version_two(self, mode: str = 'enforce', *, provider: str = 'claude', surface: str = 'claude-cli',
                    proof: str = 'served', machine: str | None = None, **candidate) -> tuple:
        """An owner policy, request and evidence as an owner would record them from scope output."""
        self.client()
        folder = self.home / f'.{provider}'
        argv = self.scope_argv(**{'--provider': provider, '--config-dir': folder})
        code, out, _ = self.main(*argv, '--json')
        self.assertEqual(code, 0)
        scope = json.loads(out)
        evaluation = dict(self.evaluation(), suite='core', role='implement', risk='critical', effort='high',
                          evaluated_at=stamp(-120))
        self.policy({'version': 2, 'active': True,
                     'activation': {'machine_sha256': machine or scope['components']['machine_sha256'],
                                    'by': 'owner', 'at': stamp(-30)},
                     'evidence_max_age_seconds': 3600, 'evaluation_max_age_seconds': 86400,
                     'controller': {'enforce': []},
                     'routes': {provider: {'implement': {'critical': ['first']}}},
                     'candidates': {'first': {
                         'provider': provider, 'model': MODEL, 'effort': 'high', 'proof': proof,
                         'capabilities': ['code'], 'status': 'approved', 'evaluation': evaluation,
                         'approval': {'by': 'owner', 'at': stamp(-60), 'cost_reviewed': True,
                                      'account_ref': 'acct-main'}, **candidate}}})
        paths = {'config_dir': str(folder), 'executable': str(self.bin / 'client'), 'cwd': str(self.project)}
        return (self.request(version=2, mode=mode, provider=provider, profile_id='profile-one', surface=surface,
                             capabilities=['code'], scope=paths),
                self.evidence(version=2, provider=provider, profile_id='profile-one', surface=surface,
                              scope_sha256=scope['scope_sha256'],
                              executable_sha256=scope['components']['executable_sha256'],
                              account_ref='acct-main', account='owner-confirmed', billing='owner-confirmed'))

    def edit(self, path: Path, **changes) -> Path:
        return self.write(path, {**json.loads(path.read_text()), **changes})

    def observation(self, selection: dict, **changes) -> Path:
        return self.write(self.root / 'observation.json', {
            'selection_sha256': selection['digests']['selection_sha256'], 'provider': 'claude',
            'surface': selection['request']['surface'],
            'observed_by': 'host', 'requested_model': MODEL, 'requested_effort': 'high',
            'observed_model': MODEL, 'observed_effort': 'high', 'rerouted': False, 'terminal': 'success', **changes})

    def stream(self, model: str) -> Path:
        session = {'session_id': 'session-1'}
        events = [{'type': 'system', 'subtype': 'init', 'model': model, **session},
                  {'type': 'assistant', 'message': {'model': model, 'content': [{'type': 'text', 'text': 'x'}]},
                   **session},
                  {'type': 'result', 'subtype': 'success', 'is_error': False, 'permission_denials': [],
                   'result': 'x', 'modelUsage': {model: {'inputTokens': 1, 'outputTokens': 1}}, **session}]
        return self.write(self.root / 'stream.jsonl', ''.join(json.dumps(event) + '\n' for event in events))

    def test_version_two_scope_select_and_verify_lifecycle(self):
        request, evidence = self.version_two()
        argv = ('--request', request, '--capabilities', evidence)
        code, out, _ = self.main('preview', *argv, '--json')
        self.assertEqual((code, json.loads(out)['decision']), (0, 'PLAN_READY'))
        for word in ('binding', 'digests', 'sha256'):
            self.assertNotIn(word, out)
        code, out, err = self.main('select', *argv)
        selection = json.loads(out)
        self.assertEqual((code, selection['binding']['model'], selection['executed']), (0, MODEL, False))
        # The guidance is text for a person. It names the surface, model and effort and no path.
        for text in ('Nothing was run', f'through claude-cli and request {MODEL} as its model, with effort high',
                     'model_check.py verify', 'needs the served model to be observed'):
            self.assertIn(text, err)
        kept = self.write(self.root / 'selection.json', out)
        cases = {'served': ({}, 0, 'served'), 'other model': ({'observed_model': 'other-model'}, 1, None),
                 'unobserved': ({'observed_model': None}, 3, None), 'rerouted': ({'rerouted': True}, 1, None),
                 'adjusted effort': ({'adjusted_effort': 'low'}, 1, None),
                 'other request': ({'requested_model': 'other-model'}, 1, None),
                 'other surface': ({'surface': 'claude-agent'}, 3, None),
                 'failed run': ({'terminal': 'failed'}, 3, None)}
        for name, (changes, expected, claim) in cases.items():
            with self.subTest(name):
                seen = self.observation(selection, **{'version': 2, 'adjusted_effort': None, **changes})
                code, out, _ = self.main('verify', '--selection', kept, *argv, '--observation', seen)
                record = json.loads(out)
                self.assertEqual((code, record['claim'], record['served_verified']),
                                 (expected, claim, claim == 'served'), record['reasons'])
        # A native stream names the model and no effort, so a chosen effort stays unproven.
        code, out, _ = self.main('verify', '--selection', kept, *argv, '--stream', self.stream(MODEL))
        self.assertEqual((code, json.loads(out)['reasons']), (3, ['observed-effort-unknown']))
        self.claude_settings({'model': 'changed'})
        code, out, _ = self.main('preview', *argv)
        self.assertEqual(code, 3)
        self.assertIn('evidence-scope-mismatch', out)
        self.assertIn('model_check.py scope', out)
        seen = self.observation(selection, version=2, adjusted_effort=None)
        self.assertEqual(self.main('verify', '--selection', kept, *argv, '--observation', seen)[0], 3)

    def test_guidance_names_the_profile_selector_and_never_the_path(self):
        cases = (('claude', 'claude-cli', 'CLAUDE_CONFIG_DIR'), ('codex', 'codex-cli', 'CODEX_HOME'),
                 ('codex', 'codex-review', 'CODEX_HOME'))
        for provider, surface, selector in cases:
            with self.subTest(surface):
                request, evidence = self.version_two(provider=provider, surface=surface)
                # main() also asserts that no output contains a private path.
                code, _, err = self.main('select', '--request', request, '--capabilities', evidence)
                self.assertEqual(code, 0)
                self.assertIn(f'For that run, set {selector} to the exact config_dir declared in the request', err)
        # An agent runs inside a session, so the selector belongs to that session.
        record = {'decision': 'PLAN_READY', 'binding': {'model': MODEL, 'effort': None, 'proof': 'served'},
                  'request': {'provider': 'claude', 'surface': 'claude-agent'}}
        text = ' '.join(self.module.launch_guidance(record, 'models'))
        self.assertIn('session that starts the agent must already run with CLAUDE_CONFIG_DIR set to', text)
        self.assertNotIn('For that run', text)

    def test_request_only_proof_never_claims_the_served_model(self):
        request, evidence = self.version_two(proof='request')
        argv = ('--request', request, '--capabilities', evidence)
        code, out, err = self.main('select', *argv)
        selection = json.loads(out)
        self.assertEqual((code, selection['binding']['proof']), (0, 'request'))
        self.assertIn('claims the request only, never the served model', err)
        kept = self.write(self.root / 'selection.json', out)
        seen = self.observation(selection, version=2, adjusted_effort=None, observed_model=None,
                                observed_effort=None, rerouted=None)
        code, out, _ = self.main('verify', '--selection', kept, *argv, '--observation', seen)
        record = json.loads(out)
        self.assertEqual((code, record['claim'], record['served_verified']), (0, 'requested', False))
        seen = self.observation(selection, version=2, adjusted_effort=None, observed_model='other-model')
        self.assertEqual(self.main('verify', '--selection', kept, *argv, '--observation', seen)[0], 1)

    def test_stale_changed_and_unconfirmed_evidence_approves_nothing(self):
        request, evidence = self.version_two()
        good = json.loads(evidence.read_text())
        cases = {'evidence-stale': {'observed_at': stamp(-7200)}, 'evidence-future': {'observed_at': stamp(7200)},
                 'billing-unknown': {'billing': 'unknown'}, 'account-unknown': {'account': 'unknown'},
                 'client-version-unknown': {'client_version': None},
                 'client-executable-changed': {'executable_sha256': 'c' * 64},
                 'evidence-surface-mismatch': {'surface': 'claude-agent'},
                 'evidence-profile-mismatch': {'profile_id': 'profile-two'},
                 'surface-inherit-only': {'model_control': 'inherit-only'}}
        for reason, changes in cases.items():
            with self.subTest(reason):
                self.write(evidence, {**good, **changes})
                code, out, _ = self.main('preview', '--request', request, '--capabilities', evidence, '--json')
                record = json.loads(out)
                self.assertEqual((code, record['decision'], record['reasons'], record['selected']),
                                 (3, 'INCOMPLETE', [reason], None))
        self.write(evidence, good)
        code, out, _ = self.main('select', '--request', request)
        self.assertEqual((code, json.loads(out)['reasons']), (3, ['capabilities-missing']))
        self.write(evidence, dict(good, account_ref='acct-other'))
        code, out, _ = self.main('preview', '--request', request, '--capabilities', evidence, '--json')
        self.assertEqual((code, json.loads(out)['candidate_reasons']), (3, ['account-reference-mismatch']))

    def test_unsupported_surfaces_and_unreviewed_cost_are_refused(self):
        request, evidence = self.version_two()
        argv = ('--request', request, '--capabilities', evidence)
        for surface in ('delivery-controller', 'codex-cli', 'claude-web'):
            with self.subTest(surface):
                self.edit(request, surface=surface)
                code, out, _ = self.main('select', *argv)
                self.assertEqual((code, json.loads(out)['reasons']), (3, ['request-invalid']))
        self.version_two(approval={'by': 'owner', 'at': stamp(-60), 'cost_reviewed': False,
                                   'account_ref': 'acct-main'})
        for command in ('status', 'preview', 'select'):
            with self.subTest(command):
                extra = () if command == 'status' else argv
                self.assertEqual(self.main(command, *extra)[0], 3)

    def test_a_policy_activated_on_another_host_is_named_and_selects_nothing(self):
        request, evidence = self.version_two(machine='d' * 64)
        machine = self.machine()
        code, out, _ = self.main('status')
        self.assertEqual(code, 3)
        for text in ('Model policy: invalid', 'another machine or user', machine):
            self.assertIn(text, out)
        code, out, _ = self.main('status', '--json')
        record = json.loads(out)
        self.assertEqual((record['state'], record['reasons'], record['machine_sha256']),
                         ('invalid', ['policy-host-mismatch'], machine))
        code, out, _ = self.main('preview', '--request', request, '--capabilities', evidence)
        self.assertEqual(code, 3)
        self.assertIn('model_check.py status shows the machine_sha256', out)
        code, out, _ = self.main('select', '--request', request, '--capabilities', evidence)
        self.assertEqual((code, json.loads(out)['reasons']), (3, ['policy-host-mismatch']))
        # A malformed policy is invalid for another reason, and an activated one is active.
        self.policy({'version': 2, 'active': True})
        code, out, _ = self.main('status')
        self.assertEqual(code, 3)
        self.assertNotIn('another machine', out)
        self.version_two()
        code, out, _ = self.main('status', '--json')
        self.assertEqual((code, json.loads(out)['state'], json.loads(out)['reasons']), (0, 'active', []))

    def test_the_activation_digest_is_shown_without_any_policy(self):
        self.client()
        machine = self.machine()
        self.assertRegex(machine, '^[0-9a-f]{64}$')
        code, out, _ = self.main(*self.scope_argv())
        self.assertEqual(code, 0)
        for text in (f'machine_sha256: {machine}', 'executable_sha256', 'policy activation names'):
            self.assertIn(text, out)
        code, out, _ = self.main('status', '--json')
        record = json.loads(out)
        self.assertEqual((code, record['state'], record['machine_sha256']), (0, 'missing', machine))
        self.assertIn(machine, self.main('status')[1])
        self.assertFalse((self.root / 'ran').exists())

    def review(self, config: str | None) -> tuple:
        request, evidence = self.version_two(provider='codex', surface='codex-review')
        if config is not None:
            self.codex_config(config)
            evidence = self.edit(evidence, scope_sha256=json.loads(self.main(*self.scope_argv(
                **{'--provider': 'codex', '--config-dir': self.home / '.codex'}), '--json')[1])['scope_sha256'])
        return '--request', request, '--capabilities', evidence

    def test_native_review_refuses_a_conflicting_review_model_setting(self):
        argv = self.review('review_model = "review-b"\n')
        code, out, err = self.main('select', *argv)
        record = json.loads(out)
        self.assertEqual((code, record['decision'], record['reasons']),
                         (3, 'INCOMPLETE', ['review-model-override-conflict']))
        self.assertEqual((record['selected'], record['digests'], 'binding' in record), (None, None, False))
        self.assertIn('sets another review_model', err)
        self.assertNotIn('To apply this plan', err)
        for flags in ((), ('--json',)):
            code, out, _ = self.main('preview', *argv, *flags)
            self.assertEqual(code, 3)
            self.assertIn('review-model-override-conflict', out)
        kept = self.write(self.root / 'selection.json', json.dumps(record))
        seen = self.write(self.root / 'observation.json', {})
        self.assertEqual(self.main('verify', '--selection', kept, *argv, '--observation', seen)[0], 3)
        self.assertFalse((self.root / 'ran').exists())

    def test_native_review_holds_an_unresolved_or_invalid_review_model_setting(self):
        cases = {'review-model-setting-unverified': 'profile = "named"\n[profiles.named]\nreview_model = "review-b"\n',
                 'review-config-value-invalid': 'review_model = "not a plain name"\n'}
        for reason, config in cases.items():
            with self.subTest(reason):
                argv = self.review(config)
                code, out, err = self.main('select', *argv)
                record = json.loads(out)
                self.assertEqual((code, record['decision'], record['reasons']), (3, 'INCOMPLETE', [reason]))
                self.assertEqual((record['selected'], record['digests'], 'binding' in record), (None, None, False))
                self.assertIn('owner must', err)
                self.assertNotIn('To apply this plan', err)
                self.assertNotIn('review-b', out + err)
                for flags in ((), ('--json',)):
                    code, out, _ = self.main('preview', *argv, *flags)
                    self.assertEqual(code, 3)
                    self.assertIn(reason, out)
        self.assertFalse((self.root / 'ran').exists())

    def expect_unresolved_review(self, argv: tuple) -> None:
        code, out, err = self.main('select', *argv)
        record = json.loads(out)
        self.assertEqual((code, record['decision'], record['reasons']),
                         (3, 'INCOMPLETE', ['review-model-setting-unresolved']))
        self.assertEqual((record['selected'], record['digests'], 'binding' in record), (None, None, False))
        self.assertIn('model_check.py check --surface codex-review', err)
        self.assertNotIn('To apply this plan', err)
        code, text, _ = self.main('preview', *argv)
        self.assertEqual(code, 3)
        self.assertIn('review-model-setting-unresolved', text)
        for value in ('review-b', '202612301200', '{invocation}'):
            self.assertNotIn(value, out + err + text)
        self.assertFalse((self.root / 'ran').exists())

    def test_native_review_holds_a_project_review_model_until_trust_is_known(self):
        shared = self.project / '.codex/config.toml'
        self.write(shared, 'review_model = "review-b"\n')
        self.expect_unresolved_review(self.review(''))
        trust = f'[projects."{self.project}"]\ntrust_level = "%s"\n'
        code, out, _ = self.main('select', *self.review(trust % 'trusted'))
        self.assertEqual((code, json.loads(out)['reasons']), (3, ['review-model-override-conflict']))
        self.assertEqual(self.main('select', *self.review(trust % 'untrusted'))[0], 0)
        # A project of unknown trust that says nothing about review leaves the plan alone.
        self.write(shared, 'model = "main-b"\n')
        self.assertEqual(self.main('select', *self.review(''))[0], 0)

    def test_native_review_holds_a_withheld_or_unreadable_review_model_setting(self):
        for config in ('review_model = "review-202612301200"\n', 'profile = "absent"\n', 'not toml'):
            with self.subTest(config):
                self.expect_unresolved_review(self.review(config))

    def test_native_review_holds_when_the_inspection_did_not_complete(self):
        argv = self.review(None)
        self.assertEqual(self.main('select', *argv)[0], 0)
        with patch.object(self.codex, 'inspect', side_effect=RuntimeError(SENTINEL)):
            self.expect_unresolved_review(argv)
        with patch.dict(self.module.PROVIDER_MODULES, codex='absent.py'):
            self.expect_unresolved_review(argv)

    def test_native_review_holds_when_a_system_file_was_not_read(self):
        system = self.write(self.root / 'system.toml', f'review_model = "{SENTINEL}"\n')
        dangling = self.root / 'dangling.toml'
        dangling.symlink_to(self.root / 'absent-target.toml')
        for present in (system, dangling):
            for config in (None, f'review_model = "{MODEL}"\n'):
                with self.subTest(present=present.name, config=config):
                    argv = self.review(config)
                    with patch.object(self.codex, 'SYSTEM_FILES', (str(self.root / 'absent.toml'), str(present))):
                        code, out, err = self.main('select', *argv)
                        record = json.loads(out)
                        self.assertEqual((code, record['decision'], record['reasons']),
                                         (3, 'INCOMPLETE', ['review-system-config-not-read']))
                        self.assertEqual((record['selected'], record['digests'], 'binding' in record),
                                         (None, None, False))
                        self.assertIn('model_check.py check --surface codex-review --probe --cli', err)
                        self.assertNotIn('To apply this plan', err)
                        code, text, _ = self.main('preview', *argv)
                        self.assertEqual(code, 3)
                        self.assertIn('System Codex configuration exists', text)
                        self.assertNotIn('{invocation}', err + text)
        # A visible conflict keeps its own reason, because its owner can act on it directly.
        argv = self.review('review_model = "review-b"\n')
        with patch.object(self.codex, 'SYSTEM_FILES', (str(system),)):
            self.assertEqual(json.loads(self.main('select', *argv)[1])['reasons'], ['review-model-override-conflict'])
        self.assertFalse((self.root / 'ran').exists())

    def test_a_system_file_holds_only_native_review_selections(self):
        system = self.write(self.root / 'system.toml', 'review_model = "review-b"\n')
        argv = self.review(None)
        with patch.object(self.codex, 'SYSTEM_FILES', (str(self.root / 'absent.toml'),)):
            self.assertEqual(self.main('select', *argv)[0], 0)
        with patch.object(self.codex, 'SYSTEM_FILES', (str(system),)):
            for provider, surface in (('codex', 'codex-cli'), ('claude', 'claude-cli')):
                with self.subTest(surface):
                    request, evidence = self.version_two(provider=provider, surface=surface)
                    self.assertEqual(self.main('select', '--request', request, '--capabilities', evidence)[0], 0)
            request, evidence = self.version_one()
            self.assertEqual(self.main('select', '--request', request, '--capabilities', evidence)[0], 0)
            (self.home / '.config/sdlc/model-policy.json').unlink()
            code, out, _ = self.main('select', *argv)
            self.assertEqual((code, json.loads(out)['decision']), (0, 'INHERIT'))

    def test_native_review_holds_an_unreadable_project_file(self):
        trust = f'[projects."{self.project}"]\ntrust_level = "trusted"\n'
        self.write(self.project / '.codex/config.toml', 'not toml')
        self.expect_unresolved_review(self.review(trust))

    def test_native_review_accepts_no_or_the_same_review_model_setting(self):
        for config in (None, f'review_model = "{MODEL}"\n', 'model = "main-b"\n'):
            with self.subTest(config):
                code, out, err = self.main('select', *self.review(config))
                self.assertEqual((code, json.loads(out)['binding']['model']), (0, MODEL))
                self.assertIn(f'through codex-review and request {MODEL} as the review model', err)
        # The same setting does not concern another surface of that profile.
        request, evidence = self.version_two(provider='codex', surface='codex-cli')
        self.codex_config('review_model = "review-b"\n')
        self.edit(evidence, scope_sha256=json.loads(self.main(*self.scope_argv(
            **{'--provider': 'codex', '--config-dir': self.home / '.codex'}), '--json')[1])['scope_sha256'])
        self.assertEqual(self.main('select', '--request', request, '--capabilities', evidence)[0], 0)

    def test_a_preview_request_is_never_an_enforceable_selection(self):
        request, evidence = self.version_two('preview')
        argv = ('--request', request, '--capabilities', evidence)
        code, out, err = self.main('select', *argv)
        self.assertEqual(code, 0)
        self.assertNotIn('binding', json.loads(out))
        self.assertIn('preview only', err)
        kept = self.write(self.root / 'selection.json', out)
        seen = self.observation(json.loads(out), version=2, adjusted_effort=None)
        self.assertEqual(self.main('verify', '--selection', kept, *argv, '--observation', seen)[0], 3)

    def test_version_one_lifecycle_is_unchanged(self):
        request, evidence = self.version_one()
        argv = ('--request', request, '--capabilities', evidence)
        self.assertEqual(self.main('preview', *argv)[0], 0)
        code, out, err = self.main('select', *argv)
        self.assertEqual((code, json.loads(out)['selected']['model']), (0, MODEL))
        self.assertIn('version 1 policy', err)
        self.assertNotIn('config_dir', err)
        kept = self.write(self.root / 'selection.json', out)
        for served, expected in ((MODEL, 'PASS'), ('other-model', 'FAIL')):
            code, out, _ = self.main('verify', '--selection', kept, *argv, '--stream', self.stream(served))
            record = json.loads(out)
            self.assertEqual((record['outcome'], code), (expected, 0 if expected == 'PASS' else 1), record['reasons'])
        code, out, _ = self.main('select', '--request', self.request(version=2), '--capabilities', evidence)
        self.assertEqual((code, json.loads(out)['reasons']), (3, ['request-invalid']))

    def test_blocked_candidates_explain_why(self):
        request, evidence = self.version_two()
        data = json.loads(evidence.read_text())
        data['models'][MODEL]['available'] = False
        self.write(evidence, data)
        for flags in ((), ('--json',)):
            code, out, _ = self.main('preview', '--request', request, '--capabilities', evidence, *flags)
            self.assertEqual(code, 3)
            self.assertIn('model-unavailable', out)

    def test_no_policy_keeps_native_behavior(self):
        code, out, _ = self.main('status', '--json')
        self.assertEqual((code, json.loads(out)['state']), (0, 'missing'))
        self.assertEqual(self.main('select', '--request', self.root / 'absent.json')[0], 0)


class Output(Integration):
    def test_usage_errors_never_repeat_a_rejected_value(self):
        for argv in (('check', '--provider', SECRET), (SENTINEL,), ('check', '--provider', 'codex', f'--json={SECRET}'),
                     ('check', '--provider', 'codex', '--effort', SECRET),
                     ('check', '--provider', 'codex', '--model', '<your-model>')):
            with self.subTest(argv[0]):
                self.assertEqual(self.main(*argv)[0], 2)

    def test_an_unexpected_error_is_incomplete_without_its_message(self):
        with patch.object(self.module.os, 'getcwd', side_effect=FileNotFoundError(SENTINEL)):
            code, out, err = self.main('check', '--provider', 'codex')
        self.assertEqual((code, out), (3, ''))
        self.assertIn('INCOMPLETE', err)

    def test_text_separates_configuration_evidence_and_blockers(self):
        code, out, _ = self.main('check', '--provider', 'codex', '--cwd', self.project, '--probe', '--cli',
                                 self.codex_cli())
        self.assertEqual(code, 0)
        for text in ('READY (no model turn was run)', 'Configuration', 'Evidence', 'not proof',
                     'own cache', 'Fallback: none seen'):
            self.assertIn(text, out)
        self.assertNotIn('billed', out)
        self.assertLess(len(out.splitlines()), 25)

    def test_source_launcher_and_direct_script_use_the_real_adapters(self):
        self.codex_config(f'model = "{MODEL}"\n')
        for start in ([str(LAUNCHER), 'models'], [str(SCRIPT)]):
            with self.subTest(Path(start[0]).name):
                done = subprocess.run([sys.executable, '-I', '-B', *start, 'check', '--provider', 'codex', '--json'],
                                      cwd=self.project, env=dict(os.environ), capture_output=True, text=True,
                                      timeout=60, check=False)
                self.assertEqual(done.returncode, 3, done.stderr)
                self.assertEqual(json.loads(done.stdout)['effective']['model'], MODEL)


if __name__ == '__main__':
    unittest.main()
