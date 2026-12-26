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
        self.expect_cli(0, 'refresh-profile', '--profile', 'solo', '--actor', 'fixture-owner')
        self.assert_blocked(self.run_switch(), 'implement')
        self.assertEqual(self.sessions('implement'), [], 'the restart started a session')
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


if __name__ == '__main__':
    unittest.main()
