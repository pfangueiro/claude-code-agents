"""Offline checks of scripts/check-provider-interfaces.py and the pilot guide that uses it.

The script runs as a subprocess against synthetic executables in disposable directories.
No real CLI, account or network is used. The guide's offline blocks are executed as
written, up to queueing a plan. The engine is never started here.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts/check-provider-interfaces.py'
CONTROLLER = ROOT / '.claude/skills/delivery/scripts/controller.py'
GUIDE = ROOT / 'docs/NATIVE-VALIDATION.md'
CONTROLLER_GUIDE = ROOT / 'docs/PERSISTENT-DELIVERY.md'
CLAUDE_HELP = '-p, --print\n--output-format <format>\n--verbose'
CODEX_HELP = '--json\n-C, --cd <DIR>'
CLAUDE_VERSION, CODEX_VERSION = '2.1.323 (Claude Code)', 'codex-cli 0.169.0'
MODEL_VERSION = {'claude': '2.1.355 (Claude Code)', 'codex': 'codex-cli 0.180.0'}
MODEL_HELP = {'claude': f'{CLAUDE_HELP}\n  --model <model>\n  --effort <level>',
              'codex': f'{CODEX_HELP}\n  -m, --model <MODEL>\n      --effort <EFFORT>'}

FAKE_CLI = '''#!{python} -I
import json, os, sys, time
with open({log!r}, 'a') as handle:
    handle.write(json.dumps({{'argv': sys.argv[1:], 'env': dict(os.environ), 'cwd': os.getcwd(),
                             'stdin': sys.stdin.read(),
                             'config': os.listdir(os.environ[{selector!r}])}}) + '\\n')
plan = {plan!r}
name = 'help' if '--help' in sys.argv else 'version'
time.sleep(plan.get(name + '_sleep', 0))
print(plan.get(name, ''))
sys.exit(plan.get(name + '_exit', 0))
'''


class InterfaceCheckTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix='interface-test-')))
        self.addCleanup(shutil.rmtree, self.root)
        for name in ('home', 'tmp', 'bin'):
            (self.root / name).mkdir(mode=0o700)
        self.log = self.root / 'calls.jsonl'

    def fake(self, provider='claude', name=None, **plan):
        path = self.root / 'bin' / (name or provider)
        selector = 'CLAUDE_CONFIG_DIR' if provider == 'claude' else 'CODEX_HOME'
        path.write_text(FAKE_CLI.format(python=os.path.realpath(sys.executable), log=str(self.log),
                                        selector=selector, plan=plan))
        path.chmod(0o700)
        return str(path)

    def environment(self):
        return {'HOME': str(self.root / 'home'), 'TMPDIR': str(self.root / 'tmp'),
                'PATH': '/usr/bin:/bin', 'SECRET_TOKEN': 'must-not-leak',
                'CLAUDE_CONFIG_DIR': str(self.root / 'home/real-account')}

    def run_script(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], env=self.environment(), cwd=self.root,
                              capture_output=True, text=True, timeout=120, check=False)

    def wait_for(self, condition, what):
        deadline = time.monotonic() + 30
        while not condition():
            self.assertLess(time.monotonic(), deadline, f'timed out waiting for {what}')
            time.sleep(0.05)

    def report(self, expected_exit, *args):
        done = self.run_script('--json', *args)
        self.assertEqual(done.returncode, expected_exit, done.stderr + done.stdout)
        return json.loads(done.stdout)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def scratch(self):
        return list((self.root / 'tmp').iterdir())

    def test_checked_versions_with_all_flags_pass_in_isolation(self):
        report = self.report(0, '--claude', self.fake(version=CLAUDE_VERSION, help=CLAUDE_HELP),
                             '--codex', self.fake('codex', version=CODEX_VERSION, help=CODEX_HELP))
        self.assertEqual([(r['provider'], r['outcome'], r['version_relation']) for r in report['results']],
                         [('claude', 'PASS', 'same'), ('codex', 'PASS', 'same')])
        self.assertEqual(report['not_checked'], ['sign-in', 'quota', 'session behavior'])
        calls = self.calls()
        self.assertEqual([call['argv'] for call in calls],
                         [['--version'], ['--help'], ['--version'], ['exec', '--help']])
        for call in calls:
            env = call['env']
            self.assertNotIn('SECRET_TOKEN', env)
            self.assertNotIn(str(self.root / 'home'), (env['HOME'], env.get('CLAUDE_CONFIG_DIR')))
            self.assertTrue(env['HOME'].startswith(str(self.root / 'tmp')))
            config = env.get('CLAUDE_CONFIG_DIR') or env['CODEX_HOME']
            self.assertTrue(config.startswith(env['HOME'] + '/'))
            self.assertEqual((call['config'], call['stdin']), ([], ''))
        self.assertEqual(self.scratch(), [])
        self.assertEqual(list((self.root / 'home').iterdir()), [])

    def test_other_versions_are_incomplete_even_with_all_flags(self):
        for version, relation in (('2.1.324', 'newer'), ('3.0.0', 'newer'), ('2.1.99', 'older')):
            with self.subTest(version):
                result = self.report(2, '--claude', self.fake(version=version, help=CLAUDE_HELP))['results'][0]
                self.assertEqual((result['version_relation'], result['failures'], result['gaps']),
                                 (relation, [], [f'version-{relation}-than-checked']))
                self.assertTrue(all(result['flags'].values()))

    def test_missing_flag_is_a_known_failure_and_dominates(self):
        result = self.report(1, '--codex', self.fake('codex', version='codex-cli 9.0.0', help='--json'),
                             '--claude', '/nonexistent/claude')
        codex = next(r for r in result['results'] if r['provider'] == 'codex')
        self.assertEqual((codex['failures'], codex['gaps']),
                         (['flag-missing --cd'], ['version-newer-than-checked']))
        self.assertEqual(codex['flags'], {'--json': True, '--cd': False})
        self.assertEqual(result['outcome'], 'FAIL')

    def model_report(self, expected_exit, provider='claude', **plan):
        plan = {'version': MODEL_VERSION[provider], 'help': MODEL_HELP[provider], **plan}
        report = self.report(expected_exit, '--model-flags', f'--{provider}', self.fake(provider, **plan))
        return report, report['results'][0]

    def test_model_flags_pass_at_their_own_versions_and_keep_the_adapter_result(self):
        targets = [arg for provider in ('claude', 'codex')
                   for arg in (f'--{provider}', self.fake(provider, version=MODEL_VERSION[provider],
                                                         help=MODEL_HELP[provider]))]
        plain = self.report(2, *targets)
        self.assertEqual(set(plain), {'outcome', 'results', 'not_checked', 'evidence'})
        self.log.unlink()
        report = self.report(0, '--model-flags', *targets)
        self.assertEqual([call['argv'] for call in self.calls()],
                         [['--version'], ['--help'], ['--version'], ['exec', '--help']])
        self.assertEqual((report['check'], report['outcome']), ('model-flags', 'PASS'))
        self.assertLess(set(plain['not_checked']), set(report['not_checked']))
        for before, after, checked in zip(plain['results'], report['results'], ('2.1.355', '0.180.0')):
            with self.subTest(before['provider']):
                model = after.pop('model_flags')
                self.assertEqual(after, before)
                self.assertEqual((before['outcome'], before['gaps']),
                                 ('INCOMPLETE', ['version-newer-than-checked']))
                self.assertEqual(model, {'outcome': 'PASS', 'checked_version': checked,
                                         'version_relation': 'same', 'failures': [], 'gaps': [],
                                         'flags': {**before['flags'], '--model': True, '--effort': True}})

    def test_model_flags_are_incomplete_at_any_other_version(self):
        cases = (('claude', '2.1.323', 'older'), ('claude', '2.1.356', 'newer'),
                 ('codex', '0.169.0', 'older'), ('codex', '0.181.0', 'newer'))
        for provider, version, relation in cases:
            with self.subTest(provider=provider, version=version):
                report, result = self.model_report(2, provider, version=version)
                model = result['model_flags']
                self.assertEqual((report['outcome'], model['version_relation'], model['failures'], model['gaps']),
                                 ('INCOMPLETE', relation, [], [f'version-{relation}-than-checked']))
        _, result = self.model_report(2, 'codex', version='codex-cli 0.180.0-alpha.2')
        self.assertEqual((result['model_flags']['version_relation'], result['model_flags']['gaps']),
                         ('qualified', ['version-qualified']))

    def test_missing_model_flag_or_adapter_flag_fails_the_model_check(self):
        for provider, adapter_flag in (('claude', '--verbose'), ('codex', '--json')):
            for flag in ('--model', '--effort', adapter_flag):
                with self.subTest(provider=provider, flag=flag):
                    text = '\n'.join(line for line in MODEL_HELP[provider].splitlines() if flag not in line)
                    report, result = self.model_report(1, provider, help=f'{text}\n  {flag}-other <value>')
                    self.assertEqual((report['outcome'], result['model_flags']['failures']),
                                     ('FAIL', [f'flag-missing {flag}']))
                    self.assertIs(result['model_flags']['flags'][flag], False)

    def test_model_flags_stay_unknown_without_help_evidence(self):
        for expected_exit, key, detail, plan in ((1, 'failures', 'help-exit-3', {'help_exit': 3}),
                                                 (2, 'gaps', 'help-not-runnable-exit-127', {'help_exit': 127}),
                                                 (2, 'gaps', 'version-unparsed', {'version': 'unknown build'})):
            with self.subTest(detail):
                _, result = self.model_report(expected_exit, **plan)
                self.assertEqual(result['model_flags'][key], [detail])
                known = {True} if detail == 'version-unparsed' else {None}
                self.assertEqual(set(result['model_flags']['flags'].values()), known)
        result, = self.report(2, '--model-flags', '--claude', '/nonexistent/claude')['results']
        self.assertEqual((result['model_flags']['outcome'], result['model_flags']['gaps']),
                         ('INCOMPLETE', ['executable-not-executable']))
        self.assertEqual(result['model_flags']['flags'],
                         dict.fromkeys(('--print', '--output-format', '--verbose', '--model', '--effort')))

    def test_model_flag_text_names_both_checks_and_what_stays_unchecked(self):
        target = self.fake(version=MODEL_VERSION['claude'], help=MODEL_HELP['claude'])
        done = self.run_script('--model-flags', '--claude', target)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('claude  INCOMPLETE\n', done.stdout)
        self.assertIn('model flags PASS (checked at 2.1.355, same)', done.stdout)
        self.assertIn('model identity', done.stdout)
        plain = self.run_script('--claude', target)
        self.assertEqual(plain.returncode, 2)
        self.assertNotIn('model', plain.stdout + plain.stderr)

    def test_failing_command_is_failure_and_its_flags_stay_unknown(self):
        result = self.report(1, '--claude', self.fake(version=CLAUDE_VERSION, help=CLAUDE_HELP,
                                                      help_exit=3))['results'][0]
        self.assertEqual((result['failures'], result['gaps']), (['help-exit-3'], []))
        self.assertEqual(set(result['flags'].values()), {None})

    def test_absent_evidence_is_incomplete_and_never_failure_or_pass(self):
        cases = {
            'version-unparsed': {'version': 'unknown build', 'help': CLAUDE_HELP},
            'help-empty': {'version': CLAUDE_VERSION, 'help_quiet': True},
            'version-timeout': {'version': CLAUDE_VERSION, 'version_sleep': 30, 'help': CLAUDE_HELP},
            'help-not-runnable-exit-127': {'version': CLAUDE_VERSION, 'help_exit': 127},
        }
        for gap, plan in cases.items():
            with self.subTest(gap):
                path = self.fake(**plan)
                if plan.get('help_quiet'):
                    text = Path(path).read_text()
                    Path(path).write_text(text.replace("print(plan.get(name, ''))",
                                                       "sys.stdout.write(plan.get(name, ''))"))
                result = self.report(2, '--claude', path, '--timeout', '3')['results'][0]
                self.assertEqual((result['failures'], result['gaps']), ([], [gap]))
        self.assertEqual(self.scratch(), [])

    def test_missing_or_unsafe_executable_is_incomplete_and_runs_nothing(self):
        shared = self.fake(name='shared', version=CLAUDE_VERSION, help=CLAUDE_HELP)
        os.chmod(shared, 0o777)
        for path, gap in (('/nonexistent/claude', 'executable-not-executable'),
                          (shared, 'executable-unsafe')):
            with self.subTest(gap):
                result = self.report(2, '--claude', path)['results'][0]
                self.assertEqual((result['gaps'], result['version']), ([gap], None))
        self.assertEqual(self.calls(), [])

    def test_nothing_runs_without_an_explicit_absolute_path(self):
        self.fake(version=CLAUDE_VERSION, help=CLAUDE_HELP)
        for args in ((), ('--claude', 'bin/claude'), ('--claude', 'claude')):
            with self.subTest(args=args):
                done = self.run_script(*args)
                self.assertEqual((done.returncode, done.stdout), (1, ''))
                self.assertIn('FAIL', done.stderr)
        self.assertEqual((self.calls(), self.scratch()), ([], []))

    def test_paths_are_shortened_and_evidence_is_kept_on_request(self):
        target = self.fake(version=CLAUDE_VERSION, help=CLAUDE_HELP)
        link = self.root / 'home' / 'claude\x1b[31m'
        link.symlink_to(target)
        done = self.run_script('--claude', str(link), '--keep-evidence')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn('\x1b', done.stdout)
        self.assertIn('~/claude', done.stdout)
        self.assertNotIn(str(link), done.stdout)
        self.assertIn(target, done.stdout)
        kept, = self.scratch()
        self.assertIn(str(kept), done.stdout)
        self.assertTrue(list(kept.rglob('*stdout*')), 'raw logs were not kept')

    def test_interrupt_stops_the_owned_command_and_keeps_evidence(self):
        target = self.fake(version=CLAUDE_VERSION, version_sleep=50, help=CLAUDE_HELP)
        proc = subprocess.Popen([sys.executable, str(SCRIPT), '--claude', target, '--timeout', '60'],
                                env=self.environment(), cwd=self.root, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.addCleanup(proc.communicate)
        self.wait_for(self.calls, 'the synthetic CLI to start')
        proc.send_signal(signal.SIGINT)
        _, stderr = proc.communicate(timeout=30)
        self.assertEqual(proc.returncode, 2, stderr)
        self.assertIn('INCOMPLETE: interrupted', stderr)
        kept, = self.scratch()
        self.wait_for(lambda: list(kept.rglob('exit.json')), 'the owned command to be stopped')
        record = json.loads(next(kept.rglob('exit.json')).read_text())
        self.assertEqual(record['termination'], 'stopped')
        self.assertEqual(len(self.calls()), 1, 'a command started after the interrupt')


def section(text, heading):
    match = re.search(rf'^## {re.escape(heading)}$(.*?)(?=^## |\Z)', text, re.M | re.S)
    if match is None:
        raise AssertionError(f'guide section missing: {heading}')
    return match.group(1)


def bash_blocks(text):
    return re.findall(r'^```bash\n(.*?)^```$', text, re.M | re.S)


def load_controller():
    spec = importlib.util.spec_from_file_location('pilot_guide_controller', CONTROLLER)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class PilotGuideTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = GUIDE.read_text()

    def test_every_controller_command_parses(self):
        parser = load_controller().build_parser()
        commands = re.findall(r'python3 "\$CTL" ([^)>\n]*)', '\n'.join(bash_blocks(self.text)))
        parsed = {parser.parse_args(shlex.split(command)).command for command in commands}
        self.assertEqual(parsed, {'init', 'digest', 'submit', 'status', 'run', 'stop', 'recover', 'resume',
                                  'cleanup-workspaces'})

    def test_named_tests_exist(self):
        table = section(self.text, '8. Ten situations and how to test them')
        named = re.findall(r'`(test_\w+\.py)` `(test_\w+)`', table)
        self.assertEqual(len(named), 10)
        for filename, test in named:
            with self.subTest(test):
                self.assertIn(f'def {test}(', (ROOT / 'tests/codex' / filename).read_text())

    def test_controller_guide_links_here(self):
        self.assertIn('NATIVE-VALIDATION.md', CONTROLLER_GUIDE.read_text())

    def test_offline_steps_work_as_written(self):
        root = Path(os.path.realpath(tempfile.mkdtemp(prefix='pilot-guide-')))
        self.addCleanup(shutil.rmtree, root)
        for name in ('home/.claude', 'tmp', 'bin'):
            (root / name).mkdir(parents=True, mode=0o700)
        claude = root / 'bin/claude'
        claude.write_text(f'#!/bin/sh\ntouch {shlex.quote(str(root / "launched"))}\nexit 1\n')
        claude.chmod(0o700)
        (root / 'bin/python3').symlink_to(os.path.realpath(sys.executable))
        prepare, oracle = bash_blocks(section(self.text, '2. Prepare'))
        approve, = bash_blocks(section(self.text, '3. Plan and approve'))
        refuse, queue = bash_blocks(section(self.text, '4. Try to break the approval'))
        refused = [line for line in refuse.splitlines() if line.startswith('python3 "$CTL" submit')]
        self.assertEqual(len(refused), 2)
        for line in refused:
            refuse = refuse.replace(line, f'code=0; {line} || code=$?; test "$code" -eq 1')
        stop, *_ = bash_blocks(section(self.text, '7. Stop and recover'))
        script = '\n'.join(['set -e', prepare, f'if {oracle.strip()}; then exit 90; fi', approve, refuse,
                            'test "$(python3 "$CTL" status --state "$PILOT/state" --json | '
                            'python3 -c \'import json, sys; print(len(json.load(sys.stdin)["requests"]))\')" = 0',
                            queue, stop])
        self.assertNotIn(' run --state', script)
        env = {'HOME': str(root / 'home'), 'TMPDIR': str(root / 'tmp'), 'SRC': str(ROOT),
               'CLAUDE_BIN': str(claude), 'PATH': f'{root / "bin"}:{os.path.dirname(shutil.which("git"))}:'
                                                  '/usr/bin:/bin',
               'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull}
        done = subprocess.run(['/bin/bash', '-c', script], env=env, cwd=root, capture_output=True, text=True,
                              timeout=180, check=False)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn('FAIL: digest:', done.stderr)
        self.assertIn('FAIL: unauthorized:', done.stderr)
        self.assertIn('requests: pending=1', done.stdout)
        self.assertIn('unresolved attempts: 0', done.stdout)
        self.assertIn('control running -> stopped', done.stderr)
        self.assertFalse((root / 'launched').exists(), 'an offline step launched the provider CLI')


if __name__ == '__main__':
    unittest.main()
