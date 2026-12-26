"""`run --once --no-native-retries`: at most one implement and one review session per task.

The scenarios drive the real operator CLI, engine and SQLite ledger over disposable Git
repositories with the synthetic native CLI, reusing ControllerHarness. No real provider,
account or network is used. Session counts come from the fake CLI's own start log and from
the ledger. Each blocked case has a control without the switch in which the retry starts.
"""
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import test_controller_engine as harness
finally:
    sys.path.pop(0)

SWITCH = '--no-native-retries'
ALPHA = harness.ALPHA
HELD = 'native_retry_disabled'
FAILED = 'native_retry_disabled_after_failure'
# Runs once inside a reviewer's native turn and leaves an untracked file, so the engine closes
# that review as an execution failure without recording its verdict.
WRITE_ONCE = '''import os, sys
try:
    os.close(os.open(sys.argv[1], os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
except FileExistsError:
    sys.exit(0)
open('reviewer-note.txt', 'w').close()
'''


class NoNativeRetries(harness.ControllerHarness):
    limits = {}

    def _private_json(self, path, data):
        if path.name == 'policy.json':
            data = {**data, 'limits': {**data['limits'], **self.limits}}
        return super()._private_json(path, data)

    # ---- fixture helpers -------------------------------------------------------------------

    def start_plan(self, behavior, **options):
        self.entry = self.profile('solo', 'claude', behavior)
        self.setup_controller({'alpha': self.check_argv('module', 'alpha', '2')}, **options)
        self.submit('single', [harness.task('A', ['alpha.py'], ['alpha'])])

    def set_behavior(self, behavior):
        """Change what the next fake session does, and nothing the engine reads."""
        (Path(self.entry['config_dir']) / 'behavior.json').write_text(json.dumps(behavior))

    def run_switch(self):
        done = self.cli('run', '--once', SWITCH, timeout=harness.PASS_TIMEOUT)
        self._engine_present(done.stderr)
        return done

    def attempts(self, role, task_id='A'):
        return [row for row in self.status()['status']['attempts']
                if (row['role'], row['task_id']) == (role, task_id)]

    def sessions(self, role, task_id='A'):
        return [row for row in self.events('start') if (row['role'], row['task_id']) == (role, task_id)]

    def assert_blocked(self, done, role, code=2, hold=HELD, count=1):
        """The run ended with ``code``, named the hold and the recorded count, and the ledger
        holds exactly ``count`` attempts of the role."""
        self.assertEqual(done.returncode, code, done.stderr[-3000:])
        self.assertIn(f'task A held for the owner ({hold})', done.stderr)
        self.assertIn(f"{'FAIL' if code == 1 else 'INCOMPLETE'}: task A: no new {role} session", done.stderr)
        self.assertIn(f'one {role} attempt per task and {count} recorded', done.stderr)
        self.assertEqual(len(self.attempts(role)), count)

    # ---- allowed work ----------------------------------------------------------------------

    def test_first_sessions_run_through_checks_and_both_reviews(self):
        self.start_plan({'recipes': {'A': {'alpha.py': ALPHA}}})
        done = self.run_switch()
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        report = self.status()
        task = report['status']['tasks'][0]
        self.assertEqual((task['state'], len(self.sessions('implement'))), ('accepted', 1))
        reviewed = [row['task_id'] for row in self.events('start') if row['role'] == 'review']
        self.assertEqual(len(reviewed), 2, reviewed)
        self.assertEqual(reviewed[0], 'A')
        self.assertNotEqual(reviewed[1], 'A', 'the whole candidate had no review of its own')
        self.assert_check_receipts(report, 'A', task['result'])
        self.assertNotIn(HELD, done.stderr)
        self.assertFalse([row for row in self.events('start') if SWITCH in row['argv']],
                         'the switch reached a provider')
        self.assert_native_turns()
        again = self.run_switch()
        self.assertEqual(again.returncode, 0, again.stderr[-3000:])
        self.assertEqual(len(self.events('start')), 3, 'a finished plan started another session')
        self.assert_owner_boundaries(self.status())

    # ---- implementation --------------------------------------------------------------------

    def test_semantic_failure_is_fail_and_is_not_retried_below_the_limit(self):
        """max_attempts stays 3, so only the switch stops the second implementation."""
        self.start_plan({'recipes': {'A': {}}})
        self.assert_blocked(self.run_switch(), 'implement', code=1, hold=FAILED)
        self.assert_blocked(self.run_switch(), 'implement', code=1, hold=FAILED)
        self.assertEqual(self.status()['status']['tasks'][0]['failures'], 1)
        self.assertEqual(len(self.sessions('implement')), 1)
        # Control. The same state without the switch retries and is accepted.
        self.set_behavior({'recipes': {'A': {'alpha.py': ALPHA}}})
        legacy = self.run_once()
        self.assertEqual(legacy.returncode, 0, legacy.stderr[-3000:])
        self.assertEqual(len(self.sessions('implement')), 2)

    def test_launch_failure_counts_although_no_session_started(self):
        self.start_plan({'recipes': {'A': {'alpha.py': ALPHA}}}, max_attempts=1)
        wrapper = Path(self.entry['executable'])
        working = wrapper.read_text()
        wrapper.write_text('#!/nonexistent/interpreter\n')
        first = self.run_switch()
        wrapper.write_text(working)
        self.assertEqual(self.sessions('implement'), [])
        self.assert_blocked(first, 'implement')
        self.assertEqual(self.attempts('implement')[0]['attribution'], 'availability')
        # The refresh ends the profile cooldown, so only the switch can block what follows.
        [cooldown] = self.status()['status']['observations']
        self.assertEqual(cooldown['data']['availability'], 'cooldown')
        self.expect_cli(0, 'refresh-profile', '--profile', 'solo', '--actor', 'fixture-owner')
        [requested_at] = [row['summary']['requested_at'] for row in self.status()['requests']
                          if row['action'] == 'refresh_profile']
        self.assertGreater(requested_at, cooldown['data']['ended_at'])
        self.assert_blocked(self.run_switch(), 'implement')
        self.assertEqual(self.sessions('implement'), [], 'the restart started a session')
        [current] = self.status()['status']['observations']
        self.assertEqual((current['data']['source'], current['data']['ended_at']),
                         ('operator_refresh', requested_at), 'the refresh did not end the cooldown')
        # Control. max_attempts 1 alone lets the excused attempt be repeated.
        legacy = self.run_once()
        self.assertEqual(legacy.returncode, 0, legacy.stderr[-3000:])
        self.assertEqual(len(self.sessions('implement')), 1)

    def test_timeout_is_not_retried(self):
        self.limits = {'attempt_seconds': 5}
        self.start_plan({'recipes': {'A': {'alpha.py': ALPHA}}, 'hold': {'tasks': ['A'], 'timeout': 300}})
        self.assert_blocked(self.run_switch(), 'implement')
        row = self.attempts('implement')[0]
        self.assertEqual((row['attribution'], row['reason']), ('execution', 'timeout'))
        self.assertEqual(len(self.sessions('implement')), 1)

    def test_availability_failure_is_not_moved_to_another_profile(self):
        self.profile('solo', 'claude', {'mode': 'quota'})
        self.profile('spare', 'codex', {'recipes': {'A': {'alpha.py': ALPHA}}})
        self.setup_controller({'alpha': self.check_argv('module', 'alpha', '2')}, auto_route=True)
        self.submit('single', [harness.task('A', ['alpha.py'], ['alpha'])])
        self.assert_blocked(self.run_switch(), 'implement')
        self.assertEqual(self.attempts('implement')[0]['attribution'], 'availability')
        self.assertEqual([row['profile'] for row in self.sessions('implement')], ['solo'])
        # Control. Without the switch the router moves on to the other profile.
        self.assertEqual(self.run_once().returncode, 0)
        self.assertEqual([row['profile'] for row in self.sessions('implement')], ['solo', 'spare'])

    def test_lost_session_blocks_the_restart(self):
        self.start_plan({'recipes': {'A': {'alpha.py': ALPHA}},
                         'hold': {'tasks': ['A'], 'once': True, 'timeout': 300}})
        proc = self.start_run()
        held = self.wait_for(lambda: self.ready('solo', 'A'), 180, 'the implementer to start', proc)
        os.killpg(proc.pid, signal.SIGKILL)  # the test's own unreaped run group
        proc.wait(timeout=30)
        self.crash_worker('solo', held)
        self.wait_for(lambda: self.worker_state(held) == 'gone', 30, 'the worker to end itself')
        self.assert_blocked(self.run_switch(), 'implement')
        self.assertEqual(self.attempts('implement')[0]['reason'], 'lost')
        self.assertEqual(len(self.sessions('implement')), 1)
        self.assertEqual(self.run_once().returncode, 0)
        self.assertEqual(len(self.sessions('implement')), 2, 'the control did not retry')

    def test_reservation_without_a_launch_blocks_the_restart(self):
        """A controller that ended between claim and launch leaves only a reservation."""
        self.start_plan({'recipes': {'A': {'alpha.py': ALPHA}}})
        script = ('import os, sys\nsys.path.insert(0, sys.argv[1])\nimport controller_engine as engine\n'
                  'engine.providers.create_attempt = lambda *a, **k: os._exit(9)\n'
                  'engine.run_controller(sys.argv[2], once=True, no_native_retries=True)\n')
        done = subprocess.run([sys.executable, '-I', '-B', '-c', script, str(self.runtime), str(self.state)],
                              env=self.env, cwd=self.root, capture_output=True, text=True, timeout=300,
                              check=False)
        self.assertEqual(done.returncode, 9, done.stderr[-3000:])
        self.assertEqual([row['state'] for row in self.attempts('implement')], ['reserved'])
        self.assert_blocked(self.run_switch(), 'implement')
        self.assertEqual(self.attempts('implement')[0]['reason'], 'interrupted')
        self.assertEqual(self.sessions('implement'), [])

    # ---- review ----------------------------------------------------------------------------

    def test_nonsemantic_review_is_not_retried_and_keeps_the_result(self):
        self.start_plan({'recipes': {'A': {'alpha.py': ALPHA}}})
        self.break_first_review()
        first = self.run_switch()
        self.assertEqual(first.returncode, 2, first.stderr[-3000:])
        self.assertEqual([row['outcome'] for row in self.attempts('review')], ['failure'])
        # The drifted worktree is what legacy holds on, so clear it to isolate the switch.
        (Path(self.sessions('review')[0]['cwd']) / 'reviewer-note.txt').unlink()
        self.assert_blocked(self.run_switch(), 'review')
        report = self.status()
        task = report['status']['tasks'][0]
        self.assertEqual((task['state'], task['failures']), ('checked', 0))
        self.assert_check_receipts(report, 'A', task['result'])
        self.assertEqual((len(self.sessions('implement')), len(self.sessions('review'))), (1, 1))
        # Control. The same state without the switch gets a second review and is accepted.
        self.assertEqual(self.run_once().returncode, 0)
        self.assertEqual((len(self.sessions('implement')), len(self.sessions('review'))), (1, 2))

    def break_first_review(self):
        """The wrapper leaves one stray file in the first reviewer worktree."""
        wrapper = Path(self.entry['executable'])
        lines = wrapper.read_text().splitlines()
        marker = Path(self.entry['config_dir']) / 'log' / 'wrote-once'
        write = ' '.join(shlex.quote(part) for part in (sys.executable, '-I', '-c', WRITE_ONCE, str(marker)))
        lines[1:1] = [f'if [ -f alpha.py ] && [ "$1" = "-p" ]; then {write}; fi']
        wrapper.write_text('\n'.join(lines) + '\n')

    # ---- verdict of a spent attempt budget -------------------------------------------------

    def assert_missing_review(self, done, failures, implementations):
        """The implementation budget is spent on work that stands, and only the review is missing."""
        self.assertEqual(done.returncode, 2, done.stderr[-3000:])
        self.assertNotIn('budget is exhausted', done.stderr)
        task = self.status()['status']['tasks'][0]
        self.assertEqual((task['state'], task['failures']), ('checked', failures))
        self.assertEqual([row['outcome'] for row in self.attempts('implement')], implementations)
        self.assertEqual([(row['outcome'], row['attribution']) for row in self.attempts('review')],
                         [('failure', 'execution')])

    def test_missing_review_is_incomplete_with_one_allowed_attempt(self):
        self.start_plan({'recipes': {'A': {'alpha.py': ALPHA}}}, max_attempts=1)
        self.break_first_review()
        self.assert_missing_review(self.run_switch(), 0, ['success'])
        (Path(self.sessions('review')[0]['cwd']) / 'reviewer-note.txt').unlink()
        self.assert_blocked(self.run_switch(), 'review')
        # Control. The excused review may be repeated without the switch, and then the plan passes.
        legacy = self.run_once()
        self.assertEqual(legacy.returncode, 0, legacy.stderr[-3000:])
        self.assertEqual((len(self.sessions('implement')), len(self.attempts('review'))), (1, 2))

    def test_missing_review_is_incomplete_without_the_switch(self):
        self.start_plan({'recipes': {'A': {'alpha.py': ALPHA}}}, max_attempts=1)
        self.break_first_review()
        self.assert_missing_review(self.run_once(), 0, ['success'])

    def test_corrected_work_with_a_missing_review_is_incomplete(self):
        """The last allowed implementation corrected an earlier recorded failure."""
        self.start_plan({'recipes': {'A': {}}}, max_attempts=2)
        self.assert_blocked(self.run_switch(), 'implement', code=1, hold=FAILED)
        self.set_behavior({'recipes': {'A': {'alpha.py': ALPHA}}})
        self.break_first_review()
        self.assert_missing_review(self.run_once(), 1, ['failure', 'success'])

    def test_failed_work_stays_fail_with_one_allowed_attempt(self):
        """The implementation session succeeds here, and its declared check fails."""
        self.start_plan({'recipes': {'A': {'alpha.py': harness.BETA}}}, max_attempts=1)
        for run in (self.run_once, self.run_switch, self.run_once):
            done = run()
            self.assertEqual(done.returncode, 1, done.stderr[-3000:])
            self.assertIn('budget is exhausted', done.stderr)
        self.assertEqual([row['outcome'] for row in self.attempts('implement')], ['success'])
        self.assertEqual(self.status()['status']['tasks'][0]['failures'], 1)

    def test_spent_budget_is_a_failure_only_while_a_failure_stands(self):
        """States one run cannot leave behind on demand, given to the verdict rule directly."""
        module = harness._module('controller_engine', harness.SCRIPTS)
        result = 'a' * 40
        cases = (('requeued after a failure', 'pending', 1, None, None, True),
                 ('blocked after a failure', 'blocked', 1, None, None, True),
                 ('failed check beside a missing one', 'implemented', 0, result, 'FAIL', True),
                 ('requeued without a failure', 'pending', 0, None, None, False),
                 ('unresolved implementation', 'implementing', 0, None, None, False),
                 ('unresolved correction', 'implementing', 1, None, None, False),
                 ('missing check', 'implemented', 1, result, 'INCOMPLETE', False),
                 ('unrecorded review', 'checked', 1, result, 'PASS', False))
        for name, state, failures, kept, aggregate, expected in cases:
            for role in ('implement', 'review'):
                with self.subTest(case=name, role=role):
                    engine = module.Engine.__new__(module.Engine)
                    engine.limits = {'max_no_progress': 3}
                    engine.ledger = SimpleNamespace(checks=lambda _task_id, found=aggregate: {'aggregate': found})
                    task = {'id': 'A', 'state': state, 'failures': failures, 'no_progress': 0, 'result': kept}
                    lane = {'task_id': 'A', 'role': role, 'semantic': 1, 'semantic_limit': 1}
                    spent = {'tasks': [task], 'dispatch': [lane]}
                    self.assertEqual(engine._exhausted(spent), {'A'} if expected else set())
                    unspent = {'tasks': [task], 'dispatch': [{**lane, 'semantic_limit': 2}]}
                    self.assertEqual(engine._exhausted(unspent), set())
                    stalled = {'tasks': [{**task, 'no_progress': 3}], 'dispatch': []}
                    self.assertEqual(engine._exhausted(stalled), {'A'})

    # ---- options ---------------------------------------------------------------------------

    def test_incompatible_options_are_refused_before_anything_runs(self):
        self.start_plan({'recipes': {'A': {'alpha.py': ALPHA}}})
        for flags in ((SWITCH,), (SWITCH, '--background'), (SWITCH, '--once', '--background')):
            done = self.cli('run', *flags)
            self.assertEqual(done.returncode, 1, done.stderr)
            self.assertIn('no_native_retries', done.stderr)
            self.assertIn('nothing ran', done.stderr)
        engine = harness._module('controller_engine', harness.SCRIPTS)
        for options in ({}, {'background': True}, {'once': True, 'background': True}):
            self.assertEqual(engine.run_controller(str(self.state), no_native_retries=True, **options), 1)
        report = self.status()
        self.assertEqual((report['status']['attempts'], report['plans'], self.events('start')), ([], [], []))

    def test_switch_defaults_to_off(self):
        engine = harness._module('controller_engine', harness.SCRIPTS)
        cli = harness._module('controller', harness.SCRIPTS)
        self.assertIs(engine.Engine.no_native_retries, False)
        parse = cli.build_parser().parse_args
        self.assertIs(parse(['run', '--state', '/s', '--once']).no_native_retries, False)
        self.assertIs(parse(['run', '--state', '/s', '--once', SWITCH]).no_native_retries, True)


# Runs the real refresh-profile command with a scripted clock in the CLI module only. The
# ledger, the request inbox and its consumer keep the real clock. A read beyond the scripted
# ones fails the command, so repeated waiting cannot pass.
CLOCK_SCRIPT = r'''
import json, sys
from types import SimpleNamespace
runtime, state, case = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
sys.path.insert(0, runtime)
import controller
import controller_ledger as ledger_mod
import controller_requests as inbox
import controller_routing as routing

profile = case['profile']
probe = ledger_mod.Ledger.open(state, readonly=True)
common, policy = probe.common_dir, probe.policy
probe.close()
identity, _ = controller._identity(policy)


def leased(action):
    with ledger_mod.ControllerLock(common, state, identity=identity) as ledger:
        return action(ledger)


def outcome(name):
    if name in case:
        category, ended = case[name]
        leased(lambda ledger: ledger.observe(profile, routing.observation_from_outcome(
            'claude', category, None, ended, ended)))


def sleep(seconds):
    waits.append(seconds)
    outcome('during')


def consume(ledger):
    inbox.consume_pending(ledger, identity, on_refresh=lambda request: ledger.observe(
        request.profile_id, routing.observation_from_operator_refresh(request.provider, request.requested_at)))
    return [[row['data']['source'], row['data']['ended_at'], row['reason']]
            for row in ledger.observation_history(profile)]


waits, clock = [], iter(case['clock'])
outcome('before')
controller.time = SimpleNamespace(time=lambda: next(clock), sleep=sleep)
code = controller.main(['refresh-profile', '--state', state, '--profile', profile, '--actor', 'owner'])
queued = [row['summary']['requested_at'] for row in inbox.list_requests(state)
          if row['summary']['profile_id'] == profile]
outcome('after')
print(json.dumps({'code': code, 'waits': waits, 'queued': queued, 'history': leased(consume)}))
'''


class RefreshClock(harness.ControllerHarness):
    """refresh-profile requests a whole second that is later than the recorded restriction."""

    def refresh_cases(self, cases):
        """Run every (name, case) on its own profile and yield the case, its parsed result and
        its error text, which starts with the case name."""
        for index, (_name, case) in enumerate(cases):
            case['profile'] = f'p{index}'
            self.profile(case['profile'], 'claude', {})
        self.setup_controller({})
        for name, case in cases:
            done = subprocess.run([sys.executable, '-I', '-B', '-c', CLOCK_SCRIPT, str(self.runtime),
                                   str(self.state), json.dumps(case)], env=self.env, cwd=self.root,
                                  capture_output=True, text=True, timeout=120, check=False)
            detail = f'{name}: {done.stderr[-3000:]}'
            self.assertEqual(done.returncode, 0, detail)
            yield case, json.loads(done.stdout.splitlines()[-1]), detail

    def test_refresh_in_the_ending_second_waits_once_and_is_admitted(self):
        cases = [(category, {'before': (category, 100.68), 'clock': [100.70, 101.02], 'gap': 0.30})
                 for category in ('unavailable', 'rate_limited', 'auth_required', 'permission_denied')]
        cases.append(('integral end', {'before': ('unavailable', 100.0), 'clock': [100.0, 101.02], 'gap': 1.0}))
        cases.append(('late wake', {'before': ('unavailable', 100.68), 'clock': [100.70, 103.5], 'gap': 0.30}))
        for case, result, stderr in self.refresh_cases(cases):
            observed = int(case['clock'][-1])
            self.assertEqual((result['code'], result['queued']), (0, [observed]), stderr)
            self.assertEqual(len(result['waits']), 1)
            self.assertAlmostEqual(result['waits'][0], case['gap'], delta=0.05)
            self.assertGreaterEqual(result['waits'][0], case['gap'] - 1e-6)
            self.assertEqual(result['history'][-1], ['operator_refresh', observed, 'admitted'])

    def test_refresh_does_not_wait_without_need(self):
        cases = [('next second reached', {'before': ('unavailable', 100.68), 'clock': [101.0]}),
                 ('long after', {'before': ('permission_denied', 100.68), 'clock': [250.9]}),
                 ('usable profile', {'before': ('success', 100.68), 'clock': [100.70]}),
                 ('unknown availability', {'before': ('failed', 100.68), 'clock': [100.70]}),
                 ('never observed', {'clock': [100.70]})]
        for case, result, stderr in self.refresh_cases(cases):
            self.assertEqual((result['code'], result['waits'], result['queued']),
                             (0, [], [int(case['clock'][0])]), stderr)

    def test_unusable_clock_queues_nothing(self):
        before = ('unavailable', 100.68)
        cases = [('stalled', {'before': before, 'clock': [100.70, 100.70], 'waits': 1}),
                 ('set back during the wait', {'before': before, 'clock': [100.70, 40.0], 'waits': 1}),
                 ('invalid after the wait', {'before': before, 'clock': [100.70, float('inf')], 'waits': 1}),
                 ('set back before the command', {'before': before, 'clock': [99.9], 'waits': 0}),
                 ('far-future end', {'before': ('unavailable', 5000.5), 'clock': [100.70], 'waits': 0}),
                 ('invalid', {'before': before, 'clock': [float('nan')], 'waits': 0})]
        for case, result, stderr in self.refresh_cases(cases):
            self.assertEqual((result['code'], result['queued'], len(result['waits'])),
                             (2, [], case['waits']), stderr)
            self.assertIn('INCOMPLETE: refresh_clock', stderr)
            self.assertIn('nothing was queued', stderr)
            self.assertEqual([row[0] for row in result['history']], ['outcome'])

    def test_later_or_unseen_outcomes_still_win(self):
        cases = [('recorded during the wait', {'before': ('unavailable', 100.68), 'clock': [100.70, 101.02],
                                               'during': ('unavailable', 101.4), 'waits': 1}),
                 ('recorded after the request', {'before': ('unavailable', 100.68), 'clock': [101.2],
                                                 'after': ('permission_denied', 101.4), 'waits': 0}),
                 ('ended in the same second and not yet recorded', {
                     'clock': [100.70], 'after': ('unavailable', 100.68), 'waits': 0})]
        for case, result, stderr in self.refresh_cases(cases):
            observed = int(case['clock'][-1])
            self.assertEqual((result['code'], result['queued'], len(result['waits'])),
                             (0, [observed], case['waits']), stderr)
            self.assertEqual(result['history'][-1], ['operator_refresh', observed, 'stale'])


if __name__ == '__main__':
    unittest.main()
