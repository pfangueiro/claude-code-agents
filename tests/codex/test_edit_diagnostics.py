"""Permission hold diagnostics of the controller status and run text.

The end-to-end cases reuse ControllerHarness from test_controller_engine.py. The real operator
CLI and engine run real owned attempts of a synthetic Claude executable that replays one JSONL
stream, in a disposable repository, state and home. No account or network is used.

The table cases call the text functions with ledger-shaped rows and no attempt log, so nothing
in them can prove a tool name.
"""
import json
from pathlib import Path
import shlex
import sys
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import test_controller_engine as harness
finally:
    sys.path.pop(0)

controller = harness._module('controller', harness.SCRIPTS)
harness._module('controller_providers', harness.SCRIPTS)  # imported lazily by the text functions

ACTIVE = 'permission_hold is active on profile solo'
UNKNOWN_TOOL = 'the tool is unknown'
PRIVATE = 'private-fixture-text'
JSON_KEYS = {'state_dir', 'policy', 'status', 'owned_work', 'plans', 'requests', 'identity_check'}
REPLAY = '''import json, sys
from pathlib import Path
sys.stdin.buffer.read()
home = Path(sys.argv[1])
with open(home / 'log' / 'launches', 'a') as handle:
    handle.write('launch\\n')
for event in json.loads((home / 'stream.json').read_text()):
    print(json.dumps(dict(event, session_id='fixture-session')))
sys.exit(1)
'''


def call(tool, call_id, is_error):
    return [{'type': 'assistant', 'message': {'content': [
                {'type': 'tool_use', 'id': call_id, 'name': tool, 'input': {'text': PRIVATE}}]}},
            {'type': 'user', 'message': {'content': [
                {'type': 'tool_result', 'tool_use_id': call_id, 'is_error': is_error, 'content': PRIVATE}]}}]


def stream(*middle, denials=(), success=True):
    return [{'type': 'system', 'subtype': 'init', 'model': 'synthetic-fixture'}, *middle,
            {'type': 'result', 'subtype': 'success' if success else 'error_during_execution',
             'is_error': not success, 'result': PRIVATE, 'permission_denials': list(denials)}]


DENIED_EDIT = stream(*call('Read', 'r1', False), *call('Edit', 'e1', True), denials=[
    {'tool_name': 'Edit', 'tool_use_id': 'e1', 'tool_input': {'new_string': PRIVATE}}])
# A failed Edit call is present, but the denial itself names no tool.
GENERIC_DENIAL = stream(*call('Edit', 'e1', True), {'type': 'system', 'subtype': 'permission_denied'})
QUOTA = stream({'type': 'rate_limit_event', 'rate_limit_info': {'status': 'rejected',
                                                                'rateLimitType': 'five_hour'}}, success=False)


class PermissionHoldRunTests(harness.ControllerHarness):
    def start(self, events):
        entry = self.profile('solo', 'claude', {})
        self.home = Path(entry['config_dir'])
        self.replay(events)
        script = self.root / 'bin' / 'replay.py'
        script.write_text(REPLAY)
        Path(entry['executable']).write_text('#!/bin/sh\nexec ' + ' '.join(
            shlex.quote(part) for part in (sys.executable, '-I', '-B', str(script), str(self.home))) + '\n')
        self.setup_controller({})
        self.submit('edit', [harness.task('T', ['tee.py'], [])])

    def replay(self, events):
        (self.home / 'stream.json').write_text(json.dumps(events))

    def launches(self):
        return len((self.home / 'log' / 'launches').read_text().splitlines())

    def text(self):
        return self.expect_cli(0, 'status').stdout

    def run_incomplete(self):
        done = self.run_once()
        self.assertEqual(done.returncode, 2, done.stderr)
        return done.stderr

    def test_proven_denial_is_named_held_and_becomes_history_after_refresh(self):
        self.start(DENIED_EDIT)
        for source in (self.run_incomplete(), self.text()):
            self.assertIn(ACTIVE, source)
            self.assertIn('task T waits. Its implement attempt 1 was denied', source)
            self.assertIn('records a denied call to Edit.', source)
            self.assertIn('Calls to Read completed without an error', source)
            self.assertIn('needs the native CLI to edit files inside write_scope', source)
            self.assertIn('implement launches 1 of 6. Counted toward max_attempts 0 of 3.', source)
            self.assertIn('no check result and no review approval', source)
            self.assertLess(source.index('verifies the scoped native permission'), source.index('refresh-profile'))
            self.assertNotIn(PRIVATE, source)
        report = self.status()
        self.assertEqual(set(report), JSON_KEYS)
        self.assertEqual(report['status']['evidence'], [])

        # A restart explains the same hold again and launches nothing.
        self.assertIn(ACTIVE, self.run_incomplete())
        self.assertEqual(self.launches(), 1)

        # A changed log no longer proves the tool. The hold itself stays.
        attempt = report['status']['attempts'][0]
        log = next(Path(attempt['launch']['locator']).rglob('stdout*'))
        original = log.read_bytes()
        log.write_bytes(original + b'\n')
        tampered = self.text()
        self.assertIn(ACTIVE, tampered)
        self.assertIn(UNKNOWN_TOOL, tampered)
        self.assertNotIn('denied call to', tampered)
        log.write_bytes(original)

        # After an explicit refresh the next real attempt meets a quota limit instead.
        self.replay(QUOTA)
        time.sleep(1.1)  # refresh requests carry whole seconds and must be newer than the hold
        self.expect_cli(0, 'refresh-profile', '--profile', 'solo', '--actor', 'owner')
        self.assertIn(ACTIVE, self.text())
        self.assertNotIn(ACTIVE, self.run_incomplete())
        self.assertEqual(self.launches(), 2)
        after = self.text()
        self.assertNotIn(ACTIVE, after)
        self.assertIn('solo=rate_limited', after)
        self.assertIn('(attempts 1) is not an active hold', after)

    def test_generic_denial_names_no_tool(self):
        self.start(GENERIC_DENIAL)
        for source in (self.run_incomplete(), self.text()):
            self.assertIn(ACTIVE, source)
            self.assertIn(UNKNOWN_TOOL, source)
            self.assertNotIn('denied call to', source)
            self.assertNotIn('completed without an error', source)


def attempt(attempt_id=1, profile='solo', state='finished', category='permission_denied', epoch=1):
    return {'id': attempt_id, 'task_id': 'T', 'profile_id': profile, 'role': 'implement', 'state': state,
            'category': category, 'epoch': epoch, 'launch': None}


def ledger_status(availability, attempts, task_state='pending', profile='solo', source='outcome'):
    return {'epoch': 1, 'tasks': [{'id': 'T', 'state': task_state}], 'candidates': [], 'attempts': attempts,
            'dispatch': [], 'observations': [
                {'profile_id': profile, 'at': 'fixture', 'data': {'availability': availability, 'source': source}}]}


class PermissionHoldTextTests(unittest.TestCase):
    policy = {'profiles': [{'id': 'solo'}]}

    def reports(self, status):
        return '\n'.join(controller.permission_hold_reports(status, self.policy))

    def history(self, status):
        return '\n'.join(controller._permission_history(status, self.policy))

    def test_other_availability_is_never_a_permission_hold(self):
        for availability in ('unknown', 'rate_limited', 'auth_hold', 'cooldown', 'available'):
            with self.subTest(availability):
                status = ledger_status(availability, [attempt(category='auth_required')])
                self.assertEqual((self.reports(status), self.history(status)), ('', ''))
        self.assertIn(ACTIVE, self.reports(ledger_status('permission_hold', [attempt()])))

    def test_refreshed_denial_is_history(self):
        status = ledger_status('unknown', [attempt()], source='operator_refresh')
        self.assertEqual(self.reports(status), '')
        self.assertIn('is unknown after an operator refresh', self.history(status))

    def test_hold_of_a_removed_profile_is_stale(self):
        status = ledger_status('permission_hold', [attempt(profile='gone')], profile='gone')
        self.assertEqual(self.reports(status), '')
        self.assertIn('recorded for profile gone is stale', self.history(status))

    def test_unresolved_attempt_and_finished_task_are_not_called_denied(self):
        for status in (ledger_status('permission_hold', [attempt(state='unknown', category=None)]),
                       ledger_status('permission_hold', [attempt()], task_state='accepted')):
            text = self.reports(status)
            self.assertIn('No closed denied attempt belongs to an unfinished task.', text)
            self.assertNotIn('task T waits', text)
        self.assertIn('attempt 4 of task T on this profile is unresolved. Its cause is not inferred.',
                      self.reports(ledger_status('permission_hold', [attempt(4, state='unknown', category=None)])))

    def test_attempt_without_a_log_and_older_context_stay_qualified(self):
        text = self.reports(ledger_status('permission_hold', [attempt(epoch=0), attempt(2, epoch=0)]))
        self.assertIn('attempt 2 in an earlier context', text)
        self.assertIn(UNKNOWN_TOOL, text)

    def test_unrecognized_tool_names_are_not_printed(self):
        events = stream(denials=[{'tool_name': name} for name in (PRIVATE, f'mcp__{PRIVATE}__run', 'Write', 7)])
        self.assertEqual(controller._tool_calls(events), (['Write', 'an MCP tool', 'another tool'], []))

    def test_a_denied_call_is_never_also_completed(self):
        events = stream(*call('Edit', 'e1', False), denials=[{'tool_name': 'Edit', 'tool_use_id': 'e1'}])
        self.assertEqual(controller._tool_calls(events), (['Edit'], []))


if __name__ == '__main__':
    unittest.main()
