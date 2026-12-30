"""Offline checks of the Codex preflight adapter, delivery scripts/model_codex.py.

Every home, project and executable is synthetic and disposable. The app-server is a local
script that replays a prepared plan. No Codex installation, account or network is used.
"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / '.claude/skills/delivery/scripts/model_codex.py'
SECRET = 'must-not-leak'

# Replays plan.json beside itself and logs what it received to log.jsonl.
FAKE_SERVER = '''
import json, os, subprocess, sys, time
here = os.path.dirname(os.path.abspath(__file__))
plan = json.load(open(os.path.join(here, 'plan.json')))
log = open(os.path.join(here, 'log.jsonl'), 'a', buffering=1)

def record(**entry):
    log.write(json.dumps(entry) + '\\n')

record(argv=sys.argv[1:], env=dict(os.environ), cwd=os.getcwd())
print('must-not-leak', file=sys.stderr)
if plan.get('child'):  # ignores SIGTERM and keeps this stdout open
    stubborn = ('import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); '
                'print("ready", file=sys.stderr, flush=True); time.sleep(60)')
    child = subprocess.Popen([sys.executable, '-c', stubborn], stderr=subprocess.PIPE)
    child.stderr.readline()
    record(child=child.pid)
pages = iter(plan['pages'])
results = dict([('initialize', plan['hello']), ('config/read', plan['config'])])
for line in sys.stdin:
    message = json.loads(line)
    record(**message)
    method = message['method']
    if 'id' not in message:
        continue
    if plan.get('hang') == method:
        time.sleep(60)
    if plan.get('exit') == method:
        sys.exit(3)
    if plan.get('raw') and method == 'initialize':
        print(plan['raw'], flush=True)
        continue
    reply = dict(id=message['id'])
    if plan.get('error') == method:
        reply['error'] = dict(code=-1, message='must-not-leak')
    else:
        reply['result'] = results.get(method) or next(pages)
    print(json.dumps(dict(method='some/notification', params=dict())), flush=True)
    print(json.dumps(reply), flush=True)
'''


def load():
    spec = importlib.util.spec_from_file_location('sdlc_test_model_codex', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def row(name, efforts=('low', 'high'), **extra):
    return {'id': name, 'model': name, 'hidden': False, 'isDefault': False, 'upgrade': None,
            'defaultReasoningEffort': 'low',
            'supportedReasoningEfforts': [{'reasoningEffort': item, 'description': SECRET} for item in efforts],
            **extra}


def catalog(default=None, **models):
    return {'source': 'provided', 'default': default, 'models': {
        name.replace('_', '-'): {'hidden': False, 'efforts': efforts, 'upgrade': None, 'default_effort': 'low'}
        for name, efforts in models.items()}}


class CodexCase(unittest.TestCase):
    def setUp(self):
        self.codex = load()
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix='model-codex-')))
        self.addCleanup(shutil.rmtree, self.root)
        self.home, self.project = self.root / 'home', self.root / 'project'
        self.config = self.home / '.codex'
        self.cwd = self.project / 'nested'
        for folder in (self.config, self.cwd, self.project / '.git', self.root / 'bin'):
            folder.mkdir(parents=True)
        environment = patch.dict(os.environ)
        environment.start()
        self.addCleanup(environment.stop)
        os.environ.pop('CODEX_HOME', None)
        os.environ['PRIVATE_TOKEN'] = SECRET
        system = patch.object(self.codex, 'SYSTEM_FILES', ())
        system.start()
        self.addCleanup(system.stop)

    def write(self, path, text):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def user(self, text):
        return self.write(self.config / 'config.toml', text)

    def inspect(self, surface='codex-cli', **options):
        result = self.codex.inspect({'provider': 'codex', 'surface': surface, 'role': 'implement',
                                     'home': str(self.home), 'cwd': str(self.cwd), **options})
        text = json.dumps(result, allow_nan=False)
        for private in (SECRET, str(self.root), self.root.name):
            self.assertNotIn(private, text)
        self.assertRegex(result['config_digest'], r'\A[0-9a-f]{64}\Z')
        for key in ('model', 'model_source', 'effort', 'effort_source', 'catalog', 'client_version',
                    'warnings', 'fallback', 'control'):
            self.assertIn(key, result)
        return result

    def expect(self, result, **values):
        self.assertEqual({key: result.get(key) for key in values}, values)


class DiskTests(CodexCase):
    def test_default_starts_no_process_even_with_a_cli(self):
        self.user('model = "main-a"\nmodel_reasoning_effort = "high"\n')
        with patch.object(self.codex.subprocess, 'Popen', side_effect=AssertionError('process started')):
            for probe in (None, False, 'true', 1):
                result = self.inspect(cli=sys.executable, probe=probe)
        self.expect(result, model='main-a', model_source='user-config', effort='high',
                    effort_source='user-config', control='per-invocation', warnings=[],
                    provider_id='openai', config_origin='default')

    def test_review_pin_wins_over_an_explicit_main_model(self):
        self.user('model = "main-a"\nreview_model = "review-b"\n')
        self.expect(self.inspect('codex-review', role='review', model='main-c'), model='review-b',
                    model_source='user-config', warnings=['review-model-overrides-main-model'])
        self.expect(self.inspect('codex-review', model='main-c', review_model='review-d'),
                    model='review-d', model_source='explicit-review', review_model='review-d')

    def test_review_without_a_pin_uses_the_main_model(self):
        self.user('model = "main-a"\n')
        self.expect(self.inspect('codex-review'), model='main-a', review_model=None)
        self.expect(self.inspect('codex-review', session_model='live-b'), model='live-b',
                    model_source='parent-session')
        self.expect(self.inspect('codex-review', model='main-c'), model='main-c', model_source='explicit')

    def test_exec_ignores_the_review_pin_even_for_a_reviewer(self):
        self.user('model = "main-a"\nreview_model = "review-b"\n')
        for surface in ('codex-cli', 'delivery-controller'):
            with self.subTest(surface):
                self.expect(self.inspect(surface, role='review'), model='main-a',
                            warnings=['review-model-not-used-by-exec'])
        self.expect(self.inspect('delivery-controller', session_model='live-b'), model='main-a')

    def test_trusted_project_files_apply_closest_first(self):
        self.user(f'model = "main-a"\n[projects."{self.project}"]\ntrust_level = "trusted"\n')
        self.write(self.project / '.codex/config.toml', 'model = "root-b"\nmodel_reasoning_effort = "low"\n')
        self.write(self.cwd / '.codex/config.toml', 'model = "near-c"\nmodel_provider = "other"\n')
        self.expect(self.inspect(), model='near-c', model_source='project-config', effort='low',
                    provider_id='openai', warnings=['project-provider-settings-ignored'])
        self.expect(self.inspect(model='flag-d'), model='flag-d', model_source='explicit')

    def test_unknown_trust_is_unresolved_only_when_it_matters(self):
        self.user('model = "main-a"\n')
        path = self.write(self.project / '.codex/config.toml', 'model = "root-b"\n')
        self.expect(self.inspect(), model=None, model_source='project-trust-unknown',
                    warnings=['project-config-trust-unknown'])
        path.write_text('model = "main-a"\n')
        self.expect(self.inspect(), model='main-a', warnings=[])

    def test_untrusted_project_is_ignored_and_reported(self):
        self.user(f'model = "main-a"\n[projects."{self.project}"]\ntrust_level = "untrusted"\n')
        self.write(self.project / '.codex/config.toml', 'model = "root-b"\n')
        self.expect(self.inspect(), model='main-a', warnings=['project-config-untrusted-ignored'])

    def test_profile_ranks_above_files_and_is_reported(self):
        self.user('model = "main-a"\nprofile = "work"\n[profiles.work]\nmodel = "work-b"\n')
        self.expect(self.inspect(), model='work-b', model_source='profile-config',
                    warnings=['config-profile-version-dependent'])
        self.user('model = "main-a"\nprofile = "must-not-leak"\n')
        self.expect(self.inspect(), model=None, model_source='profile-config')

    def test_config_directory_order(self):
        for name in ('env', 'option'):
            self.write(self.root / name / 'config.toml', f'model = "{name}-model"\n')
        os.environ['CODEX_HOME'] = str(self.root / 'env')
        self.expect(self.inspect(), model='env-model', config_origin='environment')
        self.expect(self.inspect(config_dir=str(self.root / 'option')), model='option-model',
                    config_origin='option')
        self.expect(self.inspect(config_dir='relative'), model=None, warnings=['config-dir-invalid'])

    def test_invalid_working_directory_is_unresolved(self):
        self.user('model = "main-a"\n')
        self.expect(self.inspect(cwd='relative'), model=None, warnings=['cwd-invalid'])

    def test_custom_provider_name_and_secrets_stay_private(self):
        self.user('model = "main-a"\nmodel_provider = "must-not-leak"\n'
                  '[model_providers.must-not-leak]\nexperimental_bearer_token = "must-not-leak"\n')
        self.expect(self.inspect(), provider_id='custom', warnings=['custom-provider'])

    def test_unusable_files_never_become_defaults(self):
        path = self.config / 'config.toml'
        cases = {'malformed': b'model = "must-not-leak', 'encoding': b'\xff\xfe',
                 'oversized': b'#' * (self.codex.MAX_TOML_BYTES + 1)}
        for name, data in cases.items():
            with self.subTest(name):
                path.write_bytes(data)
                self.expect(self.inspect(), model=None, model_source='user-config',
                            warnings=['user-config-unreadable'])
        path.unlink()
        os.mkfifo(path)
        self.expect(self.inspect(), model=None, warnings=['user-config-unreadable'])
        self.expect(self.inspect(model='flag-a'), model='flag-a')

    def test_unsafe_values_are_dropped_and_do_not_fall_through(self):
        self.user('model = "main-a"\n')
        for bad in ('/etc/must-not-leak', 'https://must-not-leak', 'a\nmust-not-leak', 'a\n',
                    'sk-must-not-leak', '', 7, 'me@must-not-leak'):
            with self.subTest(bad=bad):
                self.expect(self.inspect(model=bad), model=None, model_source='explicit',
                            warnings=['model-invalid'])
        self.user('model = "/etc/must-not-leak"\n')
        self.expect(self.inspect(), model=None, warnings=['config-value-invalid'])

    def test_unset_model_and_missing_file(self):
        self.expect(self.inspect(), model=None, model_source='client-default', effort_source='model-default')
        self.expect(self.inspect(catalog=catalog('main-a', main_a=['low'])), model='main-a',
                    model_source='catalog-default', warnings=['default-model-inferred'])

    def test_unsupported_requests(self):
        self.expect(self.inspect('claude-cli'), warnings=['surface-unsupported'], control='unknown')
        self.expect(self.inspect(provider='claude'), warnings=['provider-unsupported'])

    def test_digest_is_stable_and_follows_the_settings_and_home(self):
        self.user('model = "main-a"\n')
        first = self.inspect()['config_digest']
        self.assertEqual(first, self.inspect()['config_digest'])
        self.write(self.root / 'other/config.toml', 'model = "main-a"\n')
        self.assertNotEqual(first, self.inspect(config_dir=str(self.root / 'other'))['config_digest'])
        self.user('model = "main-a"\nreview_model = "review-b"\n')
        self.assertNotEqual(first, self.inspect()['config_digest'])

    def test_system_files_are_reported_but_not_read(self):
        system = self.write(self.root / 'system.toml', 'model = "system-a"\n')
        with patch.object(self.codex, 'SYSTEM_FILES', (str(system),)):
            self.expect(self.inspect(), model=None, warnings=['system-config-not-read'])

    def test_file_only_result_names_unseen_managed_settings_without_a_warning(self):
        self.user('model = "main-a"\n')
        for surface in self.codex.SURFACES:
            with self.subTest(surface):
                self.expect(self.inspect(surface, session_model='main-a'), model='main-a', warnings=[],
                            visibility_limits=['managed-settings-unobserved'])


class AdjustmentTests(CodexCase):
    def review(self, efforts, **options):
        self.user('model = "main-a"\nreview_model = "review-b"\nmodel_reasoning_effort = "xhigh"\n')
        return self.inspect('codex-review', catalog=catalog(main_a=['low'], review_b=efforts), **options)

    def test_middle_level_is_inferred_and_labelled(self):
        cases = ((['low'], 'low'), (['low', 'medium'], 'low'), (['low', 'medium', 'high'], 'medium'),
                 (['minimal', 'low', 'medium', 'high'], 'low'), ([], 'low'))
        for efforts, expected in cases:
            with self.subTest(efforts=efforts):
                self.expect(self.review(efforts), effort='xhigh', adjusted_effort=expected,
                            adjusted_effort_basis='codex-0.180.0-rule', warnings=['effort-adjustment-inferred'])

    def test_no_inference_without_a_mismatch_or_metadata(self):
        self.expect(self.review(['low', 'xhigh']), adjusted_effort=None)
        self.expect(self.review(None), adjusted_effort=None)
        self.expect(self.review(['low'], review_model='main-a'), adjusted_effort=None)
        self.expect(self.review(['low'], review_model='absent-c'), adjusted_effort=None)
        self.expect(self.review(['low'], session_model='live-c'), effort=None, adjusted_effort=None,
                    warnings=['session-effort-unknown'])

    def test_malformed_supplied_catalog_is_dropped(self):
        for bad in ([], {'models': []}, {'models': {'a': None}}, {'models': {'/etc/x': {}}},
                    {'models': {'a': {'efforts': ['low', 'low']}}}, {'models': {'a': {'hidden': 1}}},
                    {'models': {'a': {'efforts': [None]}}}):
            with self.subTest(bad=bad):
                self.expect(self.inspect(catalog=bad), catalog=None, warnings=['provided-catalog-invalid'])


class ChildTests(CodexCase):
    def agent(self, text, folder=None):
        self.write((folder or self.config) / 'agents/helper.toml', text)

    def test_fork_only_inherits(self):
        self.user('model = "main-a"\nmodel_reasoning_effort = "high"\n')
        self.expect(self.inspect('codex-fork', model='flag-b'), model=None, control='inherit-only',
                    configured_model='main-a', warnings=['fork-ignores-request', 'parent-session-unknown'])
        self.expect(self.inspect('codex-fork', session_model='main-a'), model='main-a', effort='high')
        self.expect(self.inspect('codex-fork', session_model='live-b', effort='low'), model='live-b', effort=None)

    def test_spawn_request_and_inheritance(self):
        self.user('model = "main-a"\n')
        self.expect(self.inspect('codex-spawn', model='flag-b'), model='flag-b', effort=None,
                    effort_source='model-default', control='per-invocation', warnings=[])
        self.expect(self.inspect('codex-spawn', session_model='main-a'), model='main-a',
                    model_source='parent-session')
        self.expect(self.inspect('codex-spawn'), model=None, model_source='parent-session-unknown')

    def test_agent_definition_wins_over_the_request(self):
        self.agent('name = "helper"\nmodel = "agent-c"\nmodel_reasoning_effort = "low"\n')
        self.expect(self.inspect('codex-spawn', agent='helper', model='flag-b', effort='high'),
                    model='agent-c', model_source='agent-definition', effort='low', control='role-default',
                    warnings=['agent-model-overrides-request', 'agent-effort-overrides-request'])
        self.expect(self.inspect('codex-spawn', agent_model='agent-d', agent_effort='low'), model='agent-d',
                    control='role-default')

    def test_agent_without_a_model_keeps_the_request(self):
        self.agent('name = "helper"\n')
        self.expect(self.inspect('codex-spawn', agent='helper', model='flag-b'), model='flag-b',
                    control='per-invocation', warnings=[])

    def test_unknown_agent_definitions_leave_control_unknown(self):
        self.expect(self.inspect('codex-spawn', agent='absent', model='flag-b'), control='unknown',
                    warnings=['agent-definition-not-found'])
        self.expect(self.inspect('codex-spawn', agent='../must-not-leak', model='flag-b'), control='unknown',
                    warnings=['agent-invalid'])
        self.agent('model = "agent-c"\n', self.project / '.codex')
        self.expect(self.inspect('codex-spawn', agent='helper', model='flag-b'), control='unknown',
                    warnings=['agent-definition-unresolved'])
        self.user('[agents.other]\nconfig_file = "/must-not-leak"\n')
        self.expect(self.inspect('codex-spawn', agent='other', model='flag-b'), control='unknown')


class ProbeTests(CodexCase):
    def server(self, **plan):
        plan = {'hello': {'userAgent': 'sdlc_model_check/0.180.0 (Test 1; x) term'},
                'config': {'config': {'model': 'live-a', 'review_model': 'live-b', 'model_reasoning_effort': 'xhigh',
                                      'model_provider': None, 'profile': None, 'mcp_servers': {'x': SECRET}},
                           'origins': {'model': {'name': {'type': 'project', 'dotCodexFolder': SECRET}}}},
                'pages': [{'data': [row('live-a', isDefault=True)], 'nextCursor': 'two'},
                          {'data': [row('live-b', ('low', 'medium', 'high'), hidden=True)], 'nextCursor': None}],
                **plan}
        self.write(self.root / 'bin/plan.json', json.dumps(plan))
        cli = self.write(self.root / 'bin/codex', f'#!{os.path.realpath(sys.executable)} -I\n{FAKE_SERVER}')
        cli.chmod(0o700)
        return str(cli)

    def log(self):
        return [json.loads(line) for line in (self.root / 'bin/log.jsonl').read_text().splitlines()]

    def probe(self, surface='codex-review', **plan):
        return self.inspect(surface, probe=True, cli=self.server(**plan))

    def assert_failed(self, result, code):
        self.expect(result, catalog=None, client_version=None, model='disk-a', model_source='user-config',
                    warnings=[code], visibility_limits=['managed-settings-unobserved'])

    def test_complete_probe(self):
        self.user('model = "disk-a"\n')
        self.write(self.project / '.codex/config.toml', 'model = "live-a"\n')
        result = self.probe()
        self.expect(result, model='live-b', model_source='app-server-config', configured_model='live-a',
                    client_version='0.180.0', effort='xhigh', adjusted_effort='medium',
                    adjusted_effort_basis='codex-0.180.0-rule', visibility_limits=[],
                    warnings=['effort-adjustment-inferred'])
        self.expect(result['catalog'], source='codex-app-server', default='live-a')
        self.assertEqual(result['catalog']['models']['live-b'], {
            'hidden': True, 'efforts': ['low', 'medium', 'high'], 'upgrade': None, 'default_effort': 'low'})
        start, *messages = self.log()
        self.assertEqual(start['argv'], ['app-server', '--listen', 'stdio://'])
        self.assertEqual(start['cwd'], str(self.cwd))
        self.assertEqual(start['env']['CODEX_HOME'], str(self.config))
        self.assertNotIn('PRIVATE_TOKEN', start['env'])
        self.assertEqual([item['method'] for item in messages],
                         ['initialize', 'initialized', 'config/read', 'model/list', 'model/list'])
        self.assertEqual(messages[2]['params'], {'includeLayers': False, 'cwd': str(self.cwd)})
        self.assertEqual([item['params']['cursor'] for item in messages[3:]], [None, 'two'])
        self.assertTrue(messages[3]['params']['includeHidden'])
        self.expect(self.probe('codex-cli'), model='live-a', model_source='project-config')

    def test_catalog_errors_discard_the_whole_probe(self):
        self.user('model = "disk-a"\n')
        good = row('live-a')
        cases = {
            'duplicate-row': [{'data': [good, good]}],
            'duplicate-across-pages': [{'data': [good], 'nextCursor': 'two'}, {'data': [good]}],
            'repeated-cursor': [{'data': [good], 'nextCursor': 'x'}, {'data': [row('b')], 'nextCursor': 'x'}],
            'empty': [{'data': []}],
            'missing-data': [{'rows': []}],
            'cursor-type': [{'data': [good], 'nextCursor': 3}],
            'two-defaults': [{'data': [row('a', isDefault=True), row('b', isDefault=True)]}],
            'identity': [{'data': [row('a', id='b')]}],
            'unsafe-name': [{'data': [row('/etc/must-not-leak')]}],
            'duplicate-effort': [{'data': [row('a', ('low', 'low'))]}],
            'null-effort': [{'data': [row('a', (None,))]}],
            'hidden-type': [{'data': [row('a', hidden='no')]}],
        }
        for name, pages in cases.items():
            with self.subTest(name):
                self.assert_failed(self.probe('codex-cli', pages=pages), 'probe-catalog-invalid')
        endless = [{'data': [row(f'm{index}')], 'nextCursor': f'c{index}'}
                   for index in range(self.codex.MAX_PAGES + 1)]
        self.assert_failed(self.probe('codex-cli', pages=endless), 'probe-catalog-incomplete')

    def test_protocol_errors(self):
        self.user('model = "disk-a"\n')
        cases = ('must-not-leak', '[]', '{"id": 99, "result": {}}', '{"id": true, "result": {}}',
                 '{"id": 1, "id": 1, "result": {}}', '{"id": 1, "result": []}',
                 '{"id": 1, "method": "item/approval", "params": {}}')
        for raw in cases:
            with self.subTest(raw):
                self.assert_failed(self.probe('codex-cli', raw=raw), 'probe-protocol-error')
        self.assert_failed(self.probe('codex-cli', error='config/read'), 'probe-request-rejected')
        self.assert_failed(self.probe('codex-cli', exit='model/list'), 'probe-exited')

    def test_time_and_output_limits(self):
        self.user('model = "disk-a"\n')
        with patch.multiple(self.codex, PROBE_SECONDS=1.0, EXIT_SECONDS=0.2):
            started = time.monotonic()
            self.assert_failed(self.probe('codex-cli', hang='model/list'), 'probe-timeout')
            self.assertLess(time.monotonic() - started, 15)
        with patch.object(self.codex, 'MAX_OUTPUT_BYTES', 1000):
            self.assert_failed(self.probe('codex-cli', raw='x' * 5000), 'probe-output-limit')

    def test_leftover_child_is_stopped(self):
        with patch.object(self.codex, 'EXIT_SECONDS', 0.3):
            self.expect(self.probe(child=True), model='live-b')
        child = next(item['child'] for item in self.log() if 'child' in item)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            state = subprocess.run(['ps', '-o', 'stat=', '-p', str(child)], capture_output=True, text=True,
                                   check=False).stdout.strip()
            if not state or state.startswith('Z'):
                return
            time.sleep(0.05)
        self.fail('the child of the app-server is still running')

    def test_cli_must_be_an_explicit_absolute_executable(self):
        self.user('model = "disk-a"\n')
        folder = Path(self.server()).parent
        os.environ['PATH'] = f'{folder}:{os.environ["PATH"]}'
        plain = self.write(self.root / 'plain', 'x')
        for cli in (None, 'codex', './codex', str(folder), str(plain)):
            with self.subTest(cli=cli):
                self.assert_failed(self.inspect(probe=True, cli=cli), 'probe-cli-invalid')
        self.assertFalse((folder / 'log.jsonl').exists())

    def test_unparsed_version_is_unknown(self):
        result = self.probe(hello={'userAgent': SECRET})
        self.expect(result, client_version=None, model='live-b')
        self.assertIn('client-version-unknown', result['warnings'])


class IsolationTests(unittest.TestCase):
    def test_isolated_run_ignores_the_working_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'tomllib.py').write_text('raise SystemExit("planted")\n')
            done = subprocess.run([sys.executable, '-I', '-B', str(SCRIPT)], cwd=folder, capture_output=True,
                                  text=True, timeout=60, check=False)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))
            self.assertEqual(os.listdir(folder), ['tomllib.py'])


if __name__ == '__main__':
    unittest.main()
