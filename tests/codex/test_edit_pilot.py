"""Tests for scripts/edit-pilot.py against real disposable controller state.

Every test builds the toy fixture of docs/EDIT-PILOT.md in a private temp root and drives
the real operator CLIs as subprocesses with a disposable HOME. The Claude and Codex
executables are synthetic scripts that log each launch, so no account, network or real
provider is touched. The Codex one must never start.

A prepared state gets one probe, so every trial that starts the synthetic Claude builds
its own fixture. The signal test owns its toy processes and waits until they are gone.
"""
import datetime
import fcntl
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
PILOT = ROOT / 'scripts' / 'edit-pilot.py'
GUIDE = ROOT / 'docs' / 'EDIT-PILOT.md'
CONTROLLER = ROOT / '.claude' / 'skills' / 'delivery' / 'scripts' / 'controller.py'
CALC = 'def add(left, right):\n    return left - right\n'
TEST_CALC = ('import unittest\n\nfrom calc import add\n\n\nclass AddTest(unittest.TestCase):\n'
             '    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n\n\n'
             "if __name__ == '__main__':\n    unittest.main()\n")
SETTINGS = {'permissions': {'allow': ['Edit(/calc.py)']}}
LOCK_NAME = 'sdlc-controller.lock'
WARNING = ('Ignoring 1 permissions.allow entry from .claude/settings.json: '
           'this workspace has not been trusted.')
RAW_DETAIL = 'raw-log-detail-7c1d'

FAKE_CLAUDE = '''#!{python} -I
import json, os, re, signal, sys, time
home = os.environ['CLAUDE_CONFIG_DIR']
with open(os.path.join(home, 'launches.jsonl'), 'a') as handle:
    handle.write(json.dumps({{'argv': sys.argv, 'cwd': os.getcwd(), 'pid': os.getpid()}}) + '\\n')
behavior = open(os.path.join(home, 'behavior')).read().strip()
if os.path.exists(os.path.join(home, 'stderr')):
    sys.stderr.write(open(os.path.join(home, 'stderr')).read())
marker = re.search(r'^# edit-pilot-marker [0-9a-f]+$', sys.stdin.read(), re.M).group(0)
target = os.path.join(os.getcwd(), 'calc.py')
session = '11111111-2222-3333-4444-555555555555'

def emit(event):
    sys.stdout.write(json.dumps(event) + '\\n')
    sys.stdout.flush()

def tool(number, name, error=False, answers=None, **inputs):
    ident = 'toolu_%d' % number
    emit({{'type': 'assistant', 'session_id': session, 'message': {{'role': 'assistant', 'content': [
        {{'type': 'tool_use', 'id': ident, 'name': name, 'input': inputs}}]}}}})
    emit({{'type': 'user', 'session_id': session, 'message': {{'role': 'user', 'content': [
        {{'type': 'tool_result', 'tool_use_id': answers or ident, 'is_error': error}}]}}}})

def append_marker():
    with open(target, 'a') as handle:
        handle.write(marker + '\\n')

def hold_ending(signum, _frame):
    # Asked to end. Stay until the test releases the session, then end by the same signal.
    # The supervisor's grace period bounds this wait, and the limit here covers its loss.
    open(os.path.join(home, 'ending'), 'w').close()
    limit = time.monotonic() + 60
    while not os.path.exists(os.path.join(home, 'release')) and time.monotonic() < limit:
        time.sleep(0.02)
    signal.signal(signum, signal.SIG_DFL)
    os.kill(os.getpid(), signum)

emit({{'type': 'system', 'subtype': 'init', 'session_id': session, 'cwd': os.getcwd(),
      'model': 'synthetic-fixture', 'tools': []}})
denials = []
tool(1, 'Read', error=behavior == 'deny-read', file_path=target)
if behavior in ('edit', 'drift', 'bash', 'edit-sleep', 'edit-report', 'bad-line'):
    append_marker()
    tool(2, 'Edit', file_path=target, old_string='', new_string=marker)
if behavior == 'wrong-id':
    append_marker()
    tool(2, 'Edit', answers='toolu_9', file_path=target, old_string='', new_string=marker)
if behavior == 'bad-flag':
    append_marker()
    tool(2, 'Edit', error='false', file_path=target, old_string='', new_string=marker)
if behavior == 'other-text':
    append_marker()
    tool(2, 'Edit', file_path=target, old_string='', new_string='# something else')
if behavior == 'bad-line':
    sys.stdout.write('this line is not JSON\\n')
    sys.stdout.flush()
if behavior == 'drift':
    with open('extra.txt', 'w') as handle:
        handle.write('stray\\n')
if behavior == 'bash':
    tool(3, 'Bash', command='true')
if behavior.startswith('garble'):
    with open(target, 'w') as handle:
        handle.write('garbled\\n')
    tool(2, 'Edit', file_path=target, old_string='', new_string=marker)
if behavior.startswith('deny') and behavior != 'deny-read':
    named = os.path.join(os.getcwd(), 'test_calc.py') if behavior == 'deny-other-path' else target
    tool(2, 'Edit', error=behavior != 'deny-no-error', file_path=named, old_string='', new_string=marker)
if behavior in ('deny', 'deny-other-path', 'deny-no-error', 'deny-then-edit'):
    denials = [{{'tool_name': 'Edit', 'tool_use_id': 'toolu_2'}}]
if behavior == 'deny-other-id':
    denials = [{{'tool_name': 'Edit', 'tool_use_id': 'toolu_9'}}]
if behavior == 'deny-read':
    denials = [{{'tool_name': 'Read', 'tool_use_id': 'toolu_1'}}]
if behavior == 'deny-generic':
    emit({{'type': 'system', 'subtype': 'permission_denied', 'session_id': session}})
if behavior in ('deny-event', 'deny-cut', 'deny-sleep'):
    emit({{'type': 'system', 'subtype': 'permission_denied', 'session_id': session,
          'tool_name': 'Edit', 'tool_use_id': 'toolu_2'}})
if behavior == 'deny-then-edit':
    append_marker()
    tool(3, 'Edit', file_path=target, old_string='', new_string=marker)
if behavior == 'deny-cut':
    raise SystemExit(0)
if behavior in ('garble-report', 'edit-report'):  # a file at the report path blocks the report
    open(os.path.join(os.path.dirname(home), 'edit-evidence', 'report.json'), 'x').close()
if behavior in ('edit-sleep', 'garble-sleep'):
    signal.signal(signal.SIGTERM, hold_ending)
    open(os.path.join(home, 'edited'), 'w').close()
if behavior in ('sleep', 'edit-sleep', 'garble-sleep', 'deny-sleep'):
    time.sleep(120)
emit({{'type': 'result', 'subtype': 'success', 'is_error': False, 'session_id': session,
      'result': 'done', 'permission_denials': denials}})
'''
FAKE_CODEX = '''#!{python} -I
import os
open(os.path.join(os.environ['CODEX_HOME'], 'launched'), 'w').close()
raise SystemExit(1)
'''


class Fixture:
    """One disposable toy repository with a new controller state and one queued plan."""

    def __init__(self, case, attempt_seconds=60, max_attempts=1, settings=None, tasks=1):
        self.case = case
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix='edit-pilot-')))
        case.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        for name in ('home', 'tmp', 'bin', 'pathbin', 'claude', 'codex'):
            (self.root / name).mkdir(mode=0o700)
        (self.root / 'pathbin' / 'git').symlink_to(os.path.realpath(shutil.which('git')))
        self.env = {'PATH': f"{self.root / 'pathbin'}:/usr/bin:/bin", 'HOME': str(self.root / 'home'),
                    'TMPDIR': str(self.root / 'tmp'), 'LANG': 'C.UTF-8', 'LC_ALL': 'C',
                    'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull,
                    'PYTHONDONTWRITEBYTECODE': '1'}
        self.repo, self.state = self.root / 'repo', self.root / 'state'
        self.evidence = self.root / 'edit-evidence'
        self.claude, self.codex = self._executable('claude', FAKE_CLAUDE), self._executable('codex', FAKE_CODEX)
        self.behave('edit')
        self._make_repo(SETTINGS if settings is None else settings)
        self._queue_plan(attempt_seconds, max_attempts, tasks)

    def _executable(self, name, source):
        path = self.root / 'bin' / name
        path.write_text(source.format(python=sys.executable))
        path.chmod(0o700)
        return path

    def behave(self, behavior):
        (self.root / 'claude' / 'behavior').write_text(behavior)

    def git(self, *args, cwd=None):
        done = subprocess.run(['git', '-C', str(cwd or self.repo), *args], env=self.env,
                              capture_output=True, text=True, timeout=60, check=False)
        self.case.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def _make_repo(self, settings):
        self.repo.mkdir()
        self.git('init', '-q', '-b', 'main')
        for key, value in (('user.name', 'Pilot Owner'), ('user.email', 'pilot@example.invalid'),
                           ('commit.gpgsign', 'false')):
            self.git('config', key, value)
        (self.repo / '.gitignore').write_text('__pycache__/\n')
        (self.repo / 'calc.py').write_text(CALC)
        (self.repo / 'test_calc.py').write_text(TEST_CALC)
        (self.repo / '.claude').mkdir()
        (self.repo / '.claude' / 'settings.json').write_text(json.dumps(settings) + '\n')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'test: pilot origin with a known bug')
        self.base = self.git('rev-parse', 'HEAD').strip()

    def _private_json(self, name, data):
        path = self.root / name
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, 'w') as handle:
            json.dump(data, handle)
        return str(path)

    def _queue_plan(self, attempt_seconds, max_attempts, tasks):
        policy = self._private_json('policy.json', {
            'version': 1, 'repository': str(self.repo),
            'profiles': [{'id': 'claude-1', 'provider': 'claude', 'executable': str(self.claude),
                          'config_dir': str(self.root / 'claude'), 'roles': ['implement']},
                         {'id': 'codex-1', 'provider': 'codex', 'executable': str(self.codex),
                          'config_dir': str(self.root / 'codex'), 'roles': ['review']}],
            'auto_route': False, 'execution_enabled': True, 'background_enabled': False,
            'max_parallel': 1, 'review_reserve': 0,
            'limits': {'max_attempts': max_attempts, 'attempt_seconds': attempt_seconds,
                       'max_total_seconds': 3600, 'max_no_progress': 1, 'max_cost_usd': None},
            'allowed_checks': {}, 'effects': ['commit', 'integrate'], 'delivery': None,
            'instruction_paths': []})
        self.expect(0, self.controller('init', '--policy', policy, '--state', str(self.state)))
        items = [{'id': 'fix-add',
                  'objective': 'Make add in calc.py return the sum of its arguments. Use only the Read '
                               'tool and the Edit tool. Do not use Bash or any other tool.',
                  'kind': 'bugfix', 'depends_on': [], 'write_scope': ['calc.py'], 'resources': [],
                  'checks': [], 'acceptance': ['add(2, 3) returns 5']},
                 {'id': 'extra', 'objective': 'Add a second file.', 'kind': 'feature', 'depends_on': [],
                  'write_scope': ['other.py'], 'resources': [], 'checks': [],
                  'acceptance': ['other.py exists']}][:tasks]
        plan = self.root / 'plan.json'
        plan.write_text(json.dumps({'version': 1, 'id': 'pilot-1', 'objective': 'Fix add.',
                                    'input_revision': 'edit-pilot', 'base_sha': self.base, 'tasks': items}))
        digest = self.expect(0, self.controller('digest', '--plan', str(plan), '--policy', policy)).stdout
        now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        authority = self._private_json('authority.json', {
            'version': 1, 'plan_digest': digest.strip(), 'effects': ['commit', 'integrate'],
            'authorizer': 'pilot owner', 'approved_at': now})
        self.expect(0, self.controller('submit', '--state', str(self.state), '--plan', str(plan),
                                       '--authority', authority))

    def _run(self, script, *args):
        return subprocess.run([sys.executable, '-I', '-B', str(script), *args], env=self.env,
                              cwd=self.root, capture_output=True, text=True, timeout=200, check=False)

    def controller(self, *args):
        return self._run(CONTROLLER, *args)

    def pilot(self, *args):
        return self._run(PILOT, *args)

    def expect(self, code, done):
        self.case.assertEqual(done.returncode, code, done.stderr[-3000:] + done.stdout[-1000:])
        return done

    def prepare(self):
        return self.pilot('prepare', '--state', str(self.state))

    def probe_args(self, evidence=None, confirm=True):
        return ['probe', '--state', str(self.state), '--evidence', str(evidence or self.evidence),
                *(['--confirm-edit'] if confirm else [])]

    def probe(self, evidence=None, confirm=True):
        return self.pilot(*self.probe_args(evidence, confirm))

    def status(self):
        done = self.expect(0, self.controller('status', '--state', str(self.state), '--json'))
        return json.loads(done.stdout)

    def launches(self):
        log = self.root / 'claude' / 'launches.jsonl'
        return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []

    def report(self):
        return json.loads((self.evidence / 'report.json').read_text())

    def lock(self):
        """Take the controller's repository lock for this test, as another controller would."""
        fd = os.open(self.repo / '.git' / LOCK_NAME, os.O_RDWR | os.O_CREAT, 0o600)
        self.case.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd

    def worktree(self):
        binding = self.status()['status']['effects']
        paths = [e['spec']['path'] for e in binding if e['kind'] == 'worktree.create' and e['owner'] == 'task']
        self.case.assertEqual(len(paths), 1)
        return Path(paths[0])


def alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


class EditPilotTest(unittest.TestCase):
    maxDiff = None

    def assert_untouched(self, fixture, launches):
        """The ledger spent nothing, STOP holds, the tree is clean and nothing else started."""
        report = fixture.status()
        self.assertEqual(report['status']['control'], 'stopped')
        self.assertEqual(report['status']['attempts'], [])
        self.assertEqual([task['state'] for task in report['status']['tasks']], ['pending'])
        self.assertEqual(len(fixture.launches()), launches)
        self.assertFalse((fixture.root / 'codex' / 'launched').exists())
        self.assertEqual(fixture.git('status', '--porcelain', '--ignored', cwd=fixture.repo), '')
        self.assertEqual(fixture.git('rev-parse', 'main').strip(), fixture.base)

    def assert_restored(self, fixture, worktree):
        self.assertEqual((worktree / 'calc.py').read_text(), CALC)
        self.assertEqual(fixture.git('status', '--porcelain', '--ignored', cwd=worktree), '')
        self.assertEqual(fixture.git('rev-parse', 'HEAD', cwd=worktree).strip(), fixture.base)

    def assert_probe_used(self, fixture, launches):
        """A later probe is refused before any launch, whichever directory it names."""
        other = fixture.root / 'edit-evidence-2'
        for evidence in (fixture.evidence, other):
            self.assertIn('evidence_path', fixture.expect(1, fixture.probe(evidence)).stderr)
        self.assertFalse(other.exists())
        self.assertEqual(len(fixture.launches()), launches)

    def wait_for(self, condition, seconds, what):
        deadline = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), deadline, what)
            time.sleep(0.05)

    def end_toys(self, fixture, pilot):
        """Leave no toy process behind, whatever the test found. Only processes it started."""
        if pilot.poll() is None:
            pilot.kill()
        pilot.communicate()
        for launch in fixture.launches():
            if alive(launch['pid']):
                os.kill(launch['pid'], signal.SIGKILL)
            self.wait_for(lambda: not alive(launch['pid']), 20, 'a toy session is still running')

    def prepared(self, behavior='edit', **options):
        fixture = Fixture(self, **options)
        fixture.behave(behavior)
        done = fixture.expect(0, fixture.prepare())
        return fixture, fixture.worktree(), done

    def test_prepare_then_probe_passes_and_every_refusal_holds(self):
        fixture, worktree, done = self.prepared()
        self.assertIn(f'worktree: {worktree}', done.stdout)
        self.assertIn(f'head: {fixture.base}', done.stdout)
        self.assertIn('profile: claude-1 (claude, implement)', done.stdout)
        self.assertIn(f'executable: {fixture.claude}', done.stdout)
        self.assert_untouched(fixture, 0)
        self.assert_restored(fixture, worktree)
        before = fixture.status()['status']

        with self.subTest('a second prepare refuses a used state and changes nothing'):
            again = fixture.expect(1, fixture.prepare())
            self.assertIn('state_not_fresh', again.stderr)
            self.assertEqual(fixture.status()['status'], before)

        with self.subTest('no opt-in means nothing runs'):
            held = fixture.expect(2, fixture.probe(confirm=False))
            self.assertIn('not_confirmed', held.stderr)

        with self.subTest('only the fixed new directory beside the state is accepted'):
            for other in (fixture.state / 'pilot-logs', fixture.root / 'evidence',
                          fixture.root / 'tmp' / 'edit-evidence'):
                self.assertIn('evidence_path', fixture.expect(1, fixture.probe(other)).stderr)
                self.assertFalse(other.exists())
            fixture.evidence.mkdir()
            self.assertIn('evidence_path', fixture.expect(1, fixture.probe()).stderr)
            self.assertEqual(list(fixture.evidence.iterdir()), [])
            fixture.evidence.rmdir()

        with self.subTest('a held repository lock is refused before any launch'):
            lock = fixture.lock()
            self.assertIn('locked', fixture.expect(2, fixture.probe()).stderr)
            fcntl.flock(lock, fcntl.LOCK_UN)

        with self.subTest('a dirty task worktree is refused before any launch'):
            (worktree / 'stray.txt').write_text('left by someone else\n')
            self.assertIn('fixture', fixture.expect(1, fixture.probe()).stderr)
            self.assertEqual((worktree / 'stray.txt').read_text(), 'left by someone else\n')
            (worktree / 'stray.txt').unlink()

        with self.subTest('no refusal used the single probe'):
            self.assertFalse(fixture.evidence.exists())
            self.assertEqual(fixture.status()['status'], before)
            self.assert_untouched(fixture, 0)

        with self.subTest('a real Edit of the marker passes and is restored'):
            fixture.expect(0, fixture.probe())
            report = fixture.report()
            self.assertEqual((report['outcome'], report['code']), ('PASS', 'edit_confirmed'))
            self.assertEqual((report['file'], report['restore']), ('edited', 'restored'))
            self.assertEqual((report['tools'], report['tool_evidence']), (['Read', 'Edit'], 'ok'))
            self.assertEqual((report['launched'], report['signals'], report['errors']), (True, [], []))
            launch = fixture.launches()[-1]
            self.assertEqual(launch['argv'], [str(fixture.claude), '-p', '--output-format', 'stream-json',
                                              '--verbose'])
            self.assertEqual(launch['cwd'], str(worktree))
            self.assertEqual(report['argv'], launch['argv'])
            self.assertEqual(fixture.status()['status'], before)
            self.assert_untouched(fixture, 1)
            self.assert_restored(fixture, worktree)

        with self.subTest('the state has no second probe'):
            self.assert_probe_used(fixture, 1)
            self.assertEqual(fixture.status()['status'], before)

    def test_every_other_trial_holds_on_its_own_state(self):
        gap = ('INCOMPLETE', 'edit_evidence_gap')
        cases = (('noop', 1, ('FAIL', 'no_edit'), 'original', 'not-attempted', 'ok'),
                 ('bash', 1, ('FAIL', 'tool_outside_probe'), 'edited', 'restored', 'ok'),
                 ('wrong-id', 2, gap, 'edited', 'restored', 'line 5 holds an invalid tool_result'),
                 ('bad-flag', 2, gap, 'edited', 'restored', 'line 5 holds an invalid tool_result'),
                 ('other-text', 2, gap, 'edited', 'restored', 'ok'),
                 ('bad-line', 2, ('INCOMPLETE', 'terminal_incomplete'), 'edited', 'restored',
                  'line 6 is not JSON'))
        for behavior, code, verdict, content, restore, evidence in cases:
            with self.subTest(behavior):
                fixture, worktree, _ = self.prepared(behavior)
                held = fixture.expect(code, fixture.probe())
                report = fixture.report()
                self.assertEqual((report['outcome'], report['code']), verdict)
                self.assertEqual((report['file'], report['restore']), (content, restore))
                self.assertEqual(report['tool_evidence'], evidence)
                self.assertEqual(report['edit_proven'], behavior == 'bash')
                self.assertIn('Do not continue', held.stderr)
                self.assert_untouched(fixture, 1)
                self.assert_restored(fixture, worktree)
                self.assert_probe_used(fixture, 1)

    def assert_refusal(self, behavior, verdict, content='original', refused=False):
        """One probe whose session reported a denied permission. refused is what the log alone
        shows about the Edit of calc.py."""
        with self.subTest(behavior):
            fixture, worktree, _ = self.prepared(behavior)
            held = fixture.expect(1 if verdict[0] == 'FAIL' else 2, fixture.probe())
            report = fixture.report()
            self.assertEqual((report['outcome'], report['code']), verdict)
            self.assertEqual((report['category'], report['file'], report['edit_refused']),
                             ('permission_denied', content, refused))
            self.assertIn(f'{verdict[0]}: {verdict[1]}; hold.', held.stderr)
            self.assertEqual('dependent delivery is INCOMPLETE' in held.stderr, verdict[0] == 'FAIL')
            self.assertIn('Do not continue', held.stderr)
            self.assert_untouched(fixture, 1)
            self.assert_restored(fixture, worktree)
            self.assert_probe_used(fixture, 1)

    def test_a_verified_refusal_of_the_edit_fails(self):
        for behavior in ('deny', 'deny-event'):
            self.assert_refusal(behavior, ('FAIL', 'edit_denied'), refused=True)

    def test_a_refusal_not_matched_to_the_edit_is_incomplete(self):
        for behavior in ('deny-read', 'deny-generic', 'deny-other-id', 'deny-other-path'):
            self.assert_refusal(behavior, ('INCOMPLETE', 'permission_unproven'))

    def test_a_refusal_with_a_contradiction_or_no_end_is_incomplete(self):
        unproven = ('INCOMPLETE', 'permission_unproven')
        self.assert_refusal('deny-no-error', unproven)
        self.assert_refusal('deny-then-edit', unproven, content='edited')
        self.assert_refusal('deny-cut', unproven, refused=True)

    def test_an_ignored_project_rule_is_reported_and_changes_no_verdict(self):
        warned = f'{WARNING} {RAW_DETAIL}\n'
        cases = (('deny', '', 1, ('FAIL', 'edit_denied'), 'not_seen'),
                 ('deny', warned, 1, ('FAIL', 'edit_denied'), 'rule_ignored_untrusted'),
                 ('edit', warned, 0, ('PASS', 'edit_confirmed'), 'rule_ignored_untrusted'))
        for behavior, stderr, code, verdict, rule in cases:
            with self.subTest(behavior=behavior, rule=rule):
                fixture, worktree, _ = self.prepared(behavior)
                (fixture.root / 'claude' / 'stderr').write_text(stderr)
                done = fixture.expect(code, fixture.probe())
                report = fixture.report()
                self.assertEqual((report['outcome'], report['code']), verdict)
                self.assertEqual((report['version'], report['project_rule']), (5, rule))
                self.assertIn(f'project rule: {rule}. ', done.stdout)
                self.assertEqual('does not prove why a call failed' in done.stdout, bool(stderr))
                self.assertEqual('does not show that the workspace is trusted' in done.stdout, not stderr)
                log = next((Path(report['attempt']) / 'process').glob('*/stderr.log'))
                self.assertEqual(log.read_text(), stderr)
                for shown in (done.stdout, done.stderr, json.dumps(report)):
                    self.assertNotIn(RAW_DETAIL, shown)
                    self.assertNotIn(WARNING, shown)
                self.assert_untouched(fixture, 1)
                self.assert_restored(fixture, worktree)

    def test_a_resumed_controller_is_refused_before_any_launch(self):
        fixture, _, _ = self.prepared()
        fixture.expect(0, fixture.controller('resume', '--state', str(fixture.state)))
        self.assertIn('control_required', fixture.expect(2, fixture.probe()).stderr)
        self.assertEqual(fixture.launches(), [])
        self.assertEqual(fixture.status()['status']['control'], 'running')
        self.assertFalse(fixture.evidence.exists())

    def interrupt(self, fixture, signals):
        """Probe a toy session that changes calc.py and keeps running, then send the signals.
        The first one starts the teardown. The session holds it open until the others are sent,
        so none can arrive after the pilot returned its handlers.
        Returns (exit code, stderr, session pid)."""
        pilot = subprocess.Popen([sys.executable, '-I', '-B', str(PILOT), *fixture.probe_args()],
                                 env=fixture.env, cwd=fixture.root, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, text=True, start_new_session=True)
        self.addCleanup(self.end_toys, fixture, pilot)
        self.wait_for((fixture.root / 'claude' / 'edited').exists, 60, 'the toy session did not edit')
        session = fixture.launches()[0]['pid']
        self.assertTrue(alive(session))
        first, *repeated = signals
        pilot.send_signal(first)
        self.wait_for((fixture.root / 'claude' / 'ending').exists, 60, 'the session was not asked to end')
        for signum in repeated:
            pilot.send_signal(signum)
        # The handlers return only after the lock is released, so a held lock proves the order.
        with self.assertRaises(BlockingIOError, msg='the lock was released during the teardown'):
            fixture.lock()
        (fixture.root / 'claude' / 'release').touch()
        _, stderr = pilot.communicate(timeout=90)
        return pilot.returncode, stderr, session

    def test_signals_stop_and_drain_the_session_before_the_lock_is_released(self):
        fixture, worktree, _ = self.prepared('edit-sleep')
        # A repeated signal must not cut the teardown short.
        code, stderr, session = self.interrupt(
            fixture, (signal.SIGTERM, signal.SIGHUP, signal.SIGINT, signal.SIGTERM))
        self.assertEqual(code, 2, stderr[-3000:])
        self.assertFalse(alive(session), 'the session outlived the interrupted probe')
        self.assertIn('interrupted; hold', stderr)
        report = fixture.report()
        self.assertEqual((report['outcome'], report['code']), ('INCOMPLETE', 'interrupted'))
        self.assertEqual(report['signals'][0], 'SIGTERM')
        self.assertLessEqual({'SIGTERM', 'SIGHUP', 'SIGINT'}, set(report['signals']))
        self.assertEqual(report['signals'].count('SIGTERM'), 2, report['signals'])
        self.assertEqual((report['launched'], report['settled'], report['lifecycle_gap'],
                          report['stop_status']), (True, True, None, 'owned'))
        self.assertEqual((report['file'], report['restore']), ('edited', 'restored'))
        record = json.loads(next((Path(report['attempt']) / 'process').glob('*/lifecycle.json')).read_text())
        self.assertEqual((record['termination'], record['stopSource'], record['groupEmpty']),
                         ('stopped', 'file', True))
        fcntl.flock(fixture.lock(), fcntl.LOCK_UN)  # the lock is free again
        self.assert_untouched(fixture, 1)
        self.assert_restored(fixture, worktree)
        self.assert_probe_used(fixture, 1)

    def test_unrecognized_content_is_never_overwritten(self):
        fixture, worktree, _ = self.prepared('garble')
        fixture.expect(1, fixture.probe())
        report = fixture.report()
        self.assertEqual((report['outcome'], report['code']), ('FAIL', 'drift'))
        self.assertEqual((report['file'], report['restore']), ('unrecognized', 'not-attempted'))
        self.assertEqual((worktree / 'calc.py').read_text(), 'garbled\n')
        self.assertEqual(fixture.status()['status']['attempts'], [])
        self.assertEqual(fixture.status()['status']['control'], 'stopped')

    def test_a_signal_does_not_hide_unrecognized_content(self):
        fixture, worktree, _ = self.prepared('garble-sleep')
        code, stderr, session = self.interrupt(fixture, (signal.SIGTERM,))
        self.assertEqual(code, 1, stderr[-3000:])
        self.assertFalse(alive(session), 'the session outlived the interrupted probe')
        report = fixture.report()
        self.assertEqual((report['outcome'], report['code']), ('FAIL', 'drift'))
        self.assertEqual((report['signals'], report['settled'], report['stop_status']),
                         (['SIGTERM'], True, 'owned'))
        self.assertEqual((report['file'], report['restore']), ('unrecognized', 'not-attempted'))
        self.assertEqual((worktree / 'calc.py').read_text(), 'garbled\n')
        fcntl.flock(fixture.lock(), fcntl.LOCK_UN)  # the lock is free again
        self.assert_untouched(fixture, 1)
        self.assert_probe_used(fixture, 1)

    def test_an_unwritten_report_hides_no_drift_and_never_passes(self):
        for behavior, code, ended in (('garble-report', 1, 'FAIL drift'),
                                      ('edit-report', 2, 'PASS edit_confirmed')):
            with self.subTest(behavior):
                fixture, _, _ = self.prepared(behavior)
                held = fixture.expect(code, fixture.probe())
                self.assertIn('report_unwritten', held.stderr)
                self.assertIn(f'the probe ended as {ended}', held.stderr)
                self.assertEqual((fixture.evidence / 'report.json').read_bytes(), b'')
                self.assert_untouched(fixture, 1)
                self.assert_probe_used(fixture, 1)

    def test_a_stray_file_fails_and_is_left_in_place(self):
        fixture, worktree, _ = self.prepared('drift')
        fixture.expect(1, fixture.probe())
        report = fixture.report()
        self.assertEqual((report['outcome'], report['code']), ('FAIL', 'drift'))
        self.assertEqual(report['other_changes'], ['?? extra.txt'])
        self.assertEqual(report['restore'], 'restored')
        self.assertEqual((worktree / 'calc.py').read_text(), CALC)
        self.assertEqual((worktree / 'extra.txt').read_text(), 'stray\n')

    def test_a_timeout_is_incomplete_and_leaves_no_process(self):
        for behavior in ('sleep', 'deny-sleep'):  # a refusal logged before the timeout settles nothing
            with self.subTest(behavior):
                fixture, worktree, _ = self.prepared(behavior, attempt_seconds=2)
                fixture.expect(2, fixture.probe())
                report = fixture.report()
                self.assertEqual((report['outcome'], report['code']), ('INCOMPLETE', 'terminal_interrupted'))
                self.assertTrue(report['settled'])
                self.assertIsNone(report['lifecycle_gap'])
                self.assertFalse(alive(fixture.launches()[0]['pid']))
                self.assert_untouched(fixture, 1)
                self.assert_restored(fixture, worktree)

    def test_prepare_refuses_fixtures_outside_the_contract(self):
        broad = {'permissions': {'allow': ['Edit(/calc.py)', 'Bash(*)']}}
        cases = (('policy', {'max_attempts': 2}), ('fixture', {'settings': broad}),
                 ('plan_shape', {'tasks': 2}))
        for code, options in cases:
            with self.subTest(code):
                fixture = Fixture(self, **options)
                self.assertIn(code, fixture.expect(1, fixture.prepare()).stderr)
                self.assert_nothing_admitted(fixture)
        with self.subTest('dirty repository'):
            fixture = Fixture(self)
            (fixture.repo / 'notes.txt').write_text('uncommitted\n')
            self.assertIn('fixture', fixture.expect(1, fixture.prepare()).stderr)
            self.assert_nothing_admitted(fixture)

    def assert_nothing_admitted(self, fixture):
        report = fixture.status()
        self.assertEqual(report['plans'], [])
        self.assertEqual(report['status']['control'], 'running')
        self.assertEqual(report['status']['effects'], [])
        self.assertEqual([item['status'] for item in report['requests']], ['pending'])
        self.assertEqual(fixture.launches(), [])
        self.assertFalse((fixture.root / 'codex' / 'launched').exists())


def load_pilot():
    """The helper as a module, with the import path left as it was."""
    spec = importlib.util.spec_from_file_location('edit_pilot_under_test', PILOT)
    module = importlib.util.module_from_spec(spec)
    with mock.patch.object(sys, 'path', list(sys.path)):
        spec.loader.exec_module(module)
    return module


class VerdictOverlapTest(unittest.TestCase):
    """The real step order, restore and verdict of a probe with a synthetic launch and
    synthetic Git facts. No process starts. Every report begins with the helper's defaults."""

    @classmethod
    def setUpClass(cls):
        cls.pilot = load_pilot()

    def probe(self, content='edited', signals=(), launch='ended', gap=None, status=(), moved=False,
              unread=None, tools_fail=False):
        """One report. launch is 'ended', 'unended', 'refused' or 'lost'. unread names the tree
        whose Git facts cannot be read after the launch."""
        pilot = self.pilot
        root = Path(os.path.realpath(tempfile.mkdtemp(prefix='edit-pilot-verdict-')))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        target = root / 'calc.py'
        target.write_text(CALC)
        clean = {'head': 'h', 'branch': 'b', 'status': [], 'index': 'i'}
        context = {'plan': 'pilot-1', 'worktree': str(root), 'facts': clean, 'repository': clean,
                   'timeout': 1.0, 'profile': {'id': 'claude-1', 'provider': 'claude',
                                               'executable': '/synthetic', 'config_dir': None}}

        def session(_context, _attempts, prompt, interrupts, report):
            interrupts.seen.extend(signals)
            if launch == 'refused':
                raise RuntimeError('the release was refused')
            report['launched'] = True
            if content == 'edited':
                marker = re.search(r'^# edit-pilot-marker [0-9a-f]+$', prompt, re.M).group(0)
                target.write_text(f'{CALC}{marker}\n')
            elif content == 'garbled':
                target.write_text('garbled\n')
            if launch == 'lost':
                raise RuntimeError('the session was lost')
            outcome = SimpleNamespace(category='interrupted' if signals else 'success', reasons=[],
                                      execution_admitted=True, session_id=None, observed_model=None)
            return root / 'attempt', outcome if launch == 'ended' else None

        def facts(path):
            name = 'worktree' if path == str(root) else 'repository'
            if name == unread:
                raise RuntimeError(f'git could not read the {name}')
            if name == 'repository':
                return {**clean, 'head': 'moved' if moved else 'h'}
            return {**clean, 'status': [*status, *([' M calc.py'] if content == 'garbled' else [])]}

        def tools(report, *_args):
            if tools_fail:
                raise RuntimeError('the log could not be read')
            report.update(tools=['Read', 'Edit'], tool_evidence='ok', edit_proven=True)

        ledger = SimpleNamespace(policy={'repository': '/synthetic-repository'})
        with mock.patch.multiple(pilot, _launch=session, _tree_facts=facts, _read_tools=tools,
                                 _ledger_mark=lambda *_args: 'mark'), \
                mock.patch.object(pilot.providers, 'build_launch', return_value=SimpleNamespace(argv=[])), \
                mock.patch.object(pilot.engine_mod, '_lifecycle_gap', return_value=gap):
            return pilot._run_probe(ledger, '/synthetic-state', context, str(root), SimpleNamespace(seen=[]))

    def assert_verdict(self, verdict, **options):
        with self.subTest(**options):
            report = self.probe(**options)
            self.assertEqual((report['outcome'], report['code']), verdict, report['errors'])
            return report

    def test_the_synthetic_probe_can_pass(self):
        # Its outcome holds no log reference, so an unread diagnostic does not stop a pass.
        report = self.assert_verdict(('PASS', 'edit_confirmed'))
        self.assertEqual((report['project_rule'], report['errors']), ('unread', []))

    def test_verified_drift_outranks_a_signal_and_other_errors(self):
        term, stray = ('SIGTERM',), ('?? extra.txt',)
        for options in ({'content': 'garbled', 'signals': term},
                        {'content': 'garbled', 'tools_fail': True},
                        {'content': 'garbled', 'signals': term, 'unread': 'worktree'},
                        {'status': stray, 'signals': term},
                        {'status': stray, 'unread': 'repository'},
                        {'moved': True, 'signals': term},
                        {'moved': True, 'tools_fail': True}):
            self.assert_verdict(('FAIL', 'drift'), **options)

    def test_an_inspection_that_did_not_finish_proves_no_drift(self):
        for tree in ('worktree', 'repository'):
            self.assert_verdict(('INCOMPLETE', 'step_failed'), unread=tree)
            self.assert_verdict(('INCOMPLETE', 'interrupted'), unread=tree, signals=('SIGINT',))
        self.assertIsNone(self.probe(unread='worktree')['tree_restored'])
        self.assert_verdict(('INCOMPLETE', 'step_failed'), tools_fail=True)

    def test_an_ordinary_signal_is_an_interruption(self):
        self.assert_verdict(('INCOMPLETE', 'interrupted'), signals=('SIGTERM',))
        self.assert_verdict(('INCOMPLETE', 'interrupted'), signals=('SIGHUP',), content='original')

    def test_an_unsettled_process_decides_before_the_tree(self):
        for options in ({'gap': 'group_not_empty'}, {'launch': 'unended'}, {'launch': 'lost'}):
            for signals in ((), ('SIGTERM',)):
                report = self.assert_verdict(('INCOMPLETE', 'process_unsettled'), content='garbled',
                                             signals=signals, **options)
                self.assertEqual((report['file'], report['restore']), ('unread', 'not-attempted'))
                self.assertEqual(report['project_rule'], 'unread')

    def test_a_launch_that_was_never_released_proves_no_drift(self):
        self.assert_verdict(('INCOMPLETE', 'not_launched'), launch='refused')
        self.assert_verdict(('INCOMPLETE', 'interrupted'), launch='refused', signals=('SIGTERM',))


class ProjectRuleTest(unittest.TestCase):
    """The stderr diagnostic against a synthetic attempt directory. No process starts."""

    @classmethod
    def setUpClass(cls):
        cls.pilot = load_pilot()

    def setUp(self):
        root = Path(os.path.realpath(tempfile.mkdtemp(prefix='edit-pilot-stderr-')))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.attempt = root / 'pilot-1'
        self.log = self.pilot.providers.process_attempt(self.attempt) / 'stderr.log'
        self.log.parent.mkdir(parents=True, mode=0o700)

    def record(self, data):
        """Write a private log and return the reference its lifecycle record would hold."""
        self.log.write_bytes(data)
        self.log.chmod(0o600)
        return {'path': str(self.log), 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest()}

    def rule(self, reference):
        return self.pilot._project_rule(self.attempt, SimpleNamespace(raw_logs={'stderr': reference}))

    def test_only_the_known_start_of_a_line_counts(self):
        known = WARNING.encode()
        for data, rule in ((known, 'rule_ignored_untrusted'),
                           (b'first\n' + known + b' more\nlast\n', 'rule_ignored_untrusted'),
                           (b'\xff\n' + known, 'rule_ignored_untrusted'),
                           (b'', 'not_seen'),
                           (b'note ' + known, 'not_seen'),
                           (b' ' + known, 'not_seen'),
                           (known.lower(), 'not_seen'),
                           (known.replace(b' not', b''), 'not_seen'),
                           (known.replace(b'settings.json', b'settings.local.json'), 'not_seen'),
                           (known.replace(b': ', b':\n'), 'not_seen')):
            with self.subTest(data):
                self.assertEqual(self.rule(self.record(data)), rule)

    def test_a_log_that_cannot_be_vouched_for_is_unread(self):
        known = WARNING.encode()
        good = self.record(known)
        self.assertEqual(self.rule(good), 'rule_ignored_untrusted')
        other = self.log.with_name('other.log')
        shutil.copy(self.log, other)
        for reference in (None, {}, 'text', {**good, 'path': str(other)}, {**good, 'size': 1},
                          {**good, 'size': None}, {**good, 'sha256': '0' * 64}):
            with self.subTest(reference=reference):
                self.assertEqual(self.rule(reference), 'unread')
        for outcome in (None, SimpleNamespace(raw_logs=None), SimpleNamespace(raw_logs={})):
            self.assertEqual(self.pilot._project_rule(self.attempt, outcome), 'unread')

        def altered():
            self.log.write_bytes(known.replace(b'1', b'2'))
            self.log.chmod(0o600)

        for name, replace in (('altered', altered), ('missing', lambda: None),
                              ('symbolic link', lambda: self.log.symlink_to(other)),
                              ('second hard link', lambda: os.link(other, self.log)),
                              ('no regular file', lambda: os.mkfifo(self.log, 0o600))):
            with self.subTest(name):
                self.log.unlink(missing_ok=True)
                replace()
                self.assertEqual(self.rule(good), 'unread')

    def test_the_size_limit_is_exact(self):
        limit, known = self.pilot.STDERR_LIMIT, WARNING.encode() + b'\n'
        self.assertEqual(self.rule(self.record(known.ljust(limit, b'x'))), 'rule_ignored_untrusted')
        large = self.record(known.ljust(limit + 1, b'x'))
        self.assertEqual(self.rule(large), 'unread')
        self.assertEqual(self.rule({**large, 'size': limit}), 'unread')


class GuideCleanupTest(unittest.TestCase):
    def test_the_guide_deletes_only_the_directory_that_names_itself(self):
        """Run the guide's own delete block with an rm that only records its arguments."""
        blocks = re.findall(r'^```bash\n(.*?)^```$', GUIDE.read_text(), re.M | re.S)
        delete = [block for block in blocks if 'rm -rf' in block]
        self.assertEqual(len(delete), 1)
        root = Path(os.path.realpath(tempfile.mkdtemp(prefix='edit-pilot-guide-')))
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        pilot, copy, other, link = (root / name for name in ('pilot', 'copy', 'other', 'link'))
        for path in (root / 'bin', pilot, copy, other):
            path.mkdir()
        for path in (pilot, copy):
            (path / 'edit-pilot-directory').write_text(f'{pilot}\n')
        link.symlink_to(pilot)
        log, stub = root / 'removed', root / 'bin' / 'rm'
        stub.write_text('#!/bin/sh\nprintf "%s\\n" "$@" >> "$RM_LOG"\n')
        stub.chmod(0o700)
        env = {'PATH': f"{root / 'bin'}:/usr/bin:/bin", 'HOME': str(root), 'RM_LOG': str(log)}

        def run_block(named):
            subprocess.run(['/bin/sh', '-c', delete[0]], env={**env, **named}, cwd=root,
                           capture_output=True, timeout=30, check=False)

        for value in (None, '', '/', '.', 'pilot', str(root), str(other), str(copy), str(link),
                      str(root / 'missing')):
            with self.subTest(value):
                run_block({} if value is None else {'PILOT': value})
                self.assertFalse(log.exists(), 'a wrong path reached rm')
        run_block({'PILOT': str(pilot)})
        self.assertEqual(log.read_text().splitlines(), ['-rf', '--', str(pilot)])


if __name__ == '__main__':
    unittest.main()
