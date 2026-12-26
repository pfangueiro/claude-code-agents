"""Offline tests for the report-only ``usage`` summary of the worker pool planner.
Synthetic profiles, disposable homes and a fake native ``claude`` only: no real profile,
login, network or provider is touched and no profile is discovered outside the fixture."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / '.claude' / 'skills' / 'delivery' / 'scripts' / 'worker_pool.py'
GUIDE = ROOT / '.claude' / 'skills' / 'delivery' / 'references' / 'worker-pool.md'
NOW = 1_800_000_000
EMAIL = 'person@example.invalid'
PLAN_KEYS = {'schema', 'execution', 'now', 'max_parallel', 'assignments', 'pending_readiness', 'waiting',
             'held', 'running', 'profiles'}
PROFILES = [
    {'label': 'a', 'directory': '/p/a', 'status': 'logged_in', 'subscription': 's1'},
    {'label': 'b', 'directory': '/p/b', 'status': 'logged_in', 'subscription': 's2'},
    {'label': 'a2', 'directory': '/p/a2', 'status': 'logged_in', 'subscription': 's1'},
    {'label': 'x', 'directory': '/p/x', 'status': 'logged_out'},
    {'label': 'n', 'directory': '/p/n', 'status': 'logged_in', 'reason': 'identity_unknown'},
]
LABELS = tuple(row['label'] for row in PROFILES)
FAKE = '''#!{python} -I
import json, os, sys
cfg = os.environ.get('CLAUDE_CONFIG_DIR', '')
sys.stdout.write(open(os.path.join(cfg, 'fake-status.json')).read())
'''
wp = None


def setUpModule():
    """Load the delivery copy by exact path beside its sibling controller modules."""
    global wp
    spec = importlib.util.spec_from_file_location('worker_pool_usage_under_test', MODULE)
    wp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wp)


def task(task_id, status='pending', deps=(), **extra):
    return dict(id=task_id, status=status, depends_on=list(deps), write_scope=[task_id], **extra)


def evidence(task_ids, checked_at=NOW, labels=LABELS):
    body = {'tasks': list(task_ids), 'checked_at': checked_at, 'reference': 'readiness-check-1',
            'observation': 'benign read-only task completed'}
    return {label: dict(body) for label in labels}


def plan(tasks, max_parallel=4, ready=True, profiles=PROFILES, **extra):
    document = dict(tasks=tasks, max_parallel=max_parallel, **extra)
    if ready:
        document['readiness'] = evidence([row['id'] for row in tasks])
    return wp.plan(document, profiles, NOW)


def rows(result):
    return {row['profile']: row for row in result['usage']['by_profile']}


class SlotTests(unittest.TestCase):
    def test_capacity_is_split_into_reported_assigned_reserved_and_free(self):
        tasks = [task('r1', 'running', profile='a'), task('t1'), task('t2')]
        document = dict(tasks=tasks, max_parallel=6, active_load={'b': 1},
                        readiness=evidence(['t1']))
        slots = wp.plan(document, PROFILES, NOW)['usage']['slots']
        self.assertEqual(slots, {'limit': 6, 'running': 1, 'active_load': 1, 'reported_active': 2,
                                 'assigned': 1, 'pending_readiness': 1, 'projected': 4, 'free': 2,
                                 'oversubscribed': 0})

    def test_reported_work_above_the_limit_is_oversubscription_not_negative_free(self):
        tasks = [task('r1', 'running', profile='a'), task('r2', 'running', profile='b'), task('t1')]
        result = plan(tasks, max_parallel=2, active_load={'a': 1})
        slots = result['usage']['slots']
        self.assertEqual((slots['reported_active'], slots['projected'], slots['free'],
                          slots['oversubscribed']), (3, 3, 0, 1))
        self.assertEqual(result['assignments'], [])
        self.assertEqual(result['usage']['waiting_reasons'], {'capacity': 1})

    def test_a_full_wave_is_not_reported_as_oversubscribed(self):
        slots = plan([task('t1'), task('t2'), task('t3')], max_parallel=2)['usage']['slots']
        self.assertEqual((slots['projected'], slots['free'], slots['oversubscribed']), (2, 0, 0))

    def test_owner_cap_is_the_reported_limit(self):
        document = dict(tasks=[task('t1')], max_parallel=8, readiness=evidence(['t1']))
        self.assertEqual(wp.plan(document, PROFILES, NOW, cap=3)['usage']['slots']['limit'], 3)


class TaskStateTests(unittest.TestCase):
    def test_running_assigned_reserved_waiting_and_held_are_counted_apart(self):
        tasks = [task('done', 'completed'), task('r1', 'running', profile='a'),
                 task('failed', 'attempted', outcome='failed'), task('t1'), task('t2'),
                 task('after', deps=['failed']), task('later', deps=['after']), task('next', deps=['t1'])]
        document = dict(tasks=tasks, max_parallel=4, readiness=evidence(['t1']))
        usage = wp.plan(document, PROFILES, NOW)['usage']
        self.assertEqual(usage['tasks'], {'total': 8, 'completed': 1, 'running': 1, 'assigned': 1,
                                          'pending_readiness': 1, 'waiting': 3, 'held': 1})
        self.assertEqual(sum(usage['tasks'][key] for key in usage['tasks'] if key != 'total'), 8)
        self.assertEqual(usage['waiting_reasons'], {'dependencies': 3})
        self.assertEqual(usage['waiting_on_held'], ['after', 'later'])

    def test_dependency_on_ordinary_open_work_is_not_reported_as_held(self):
        usage = plan([task('t1'), task('next', deps=['t1'])])['usage']
        self.assertEqual(usage['waiting_reasons'], {'dependencies': 1})
        self.assertEqual(usage['waiting_on_held'], [])


class SubscriptionTests(unittest.TestCase):
    def test_alias_group_is_one_row_and_its_slots_are_counted_once(self):
        tasks = [task('r1', 'running', profile='a2'), task('t1'), task('t2')]
        result = plan(tasks, max_parallel=8, active_load={'a': 1, 'a2': 2})
        usage = result['usage']
        self.assertEqual([row['profile'] for row in usage['by_profile']], ['a', 'b', 'x', 'n'])
        first = rows(result)['a']
        self.assertEqual((first['subscription'], first['aliases']), ('s1', ['a2']))
        self.assertEqual((first['running'], first['active_load']), (1, 3))
        self.assertEqual(usage['subscriptions']['eligible'], 2)
        kinds = ('running', 'active_load', 'assigned', 'pending_readiness')
        self.assertEqual(sum(row[kind] for row in usage['by_profile'] for kind in kinds),
                         usage['slots']['projected'])

    def test_rows_agree_with_the_reported_profile_load(self):
        tasks = [task('r1', 'running', profile='a2'), task('t1'), task('t2'), task('t3')]
        document = dict(tasks=tasks, max_parallel=8, active_load={'b': 1}, readiness=evidence(['t1', 't2']))
        result = wp.plan(document, PROFILES, NOW)
        load = {row['label']: row['load'] for row in result['profiles']}
        for label, row in rows(result).items():
            self.assertEqual(row['running'] + row['active_load'] + row['assigned'], load[label], label)
        self.assertEqual(load['a2'], 0)
        self.assertEqual(result['usage']['slots']['pending_readiness'], 1)

    def test_work_on_an_unlisted_label_takes_a_slot_without_a_row(self):
        result = plan([task('t1')], max_parallel=3, active_load={'outside': 2})
        usage = result['usage']
        self.assertEqual(usage['subscriptions']['active_outside_listed'], 2)
        self.assertEqual((usage['slots']['active_load'], usage['slots']['free']), (2, 0))
        self.assertNotIn('outside', rows(result))

    def test_unknown_quota_is_counted_as_exposure_never_as_available(self):
        tasks = [task('t1'), task('t2'), task('t3')]
        result = plan(tasks, holds={'a': {'availability': 'available'},
                                    'b': {'availability': 'available', 'utilization': 0.25}})
        usage = result['usage']
        self.assertEqual((rows(result)['a']['quota'], rows(result)['b']['quota']), ('unknown', 'observed'))
        self.assertEqual(usage['subscriptions']['unknown_quota'], 1)
        on_a = sum(row['profile'] == 'a' for row in result['assignments'])
        self.assertGreater(on_a, 0)
        self.assertEqual(usage['subscriptions']['projected_on_unknown_quota'], on_a)
        for row in usage['by_profile']:
            self.assertIn(row['quota'], ('unknown', 'observed'))
            self.assertNotIn('utilization', row)

    def test_observed_quota_everywhere_reports_no_unknown_exposure(self):
        holds = {label: {'availability': 'available', 'utilization': 0.5} for label in ('a', 'b')}
        subscriptions = plan([task('t1'), task('t2')], holds=holds)['usage']['subscriptions']
        self.assertEqual((subscriptions['unknown_quota'], subscriptions['projected_on_unknown_quota']), (0, 0))

    def test_reservations_on_unknown_quota_count_as_exposure(self):
        subscriptions = plan([task('t1'), task('t2')], ready=False)['usage']['subscriptions']
        self.assertEqual(subscriptions['projected_on_unknown_quota'], 2)


class IdleReasonTests(unittest.TestCase):
    def idle(self, result):
        return {label: row.get('idle_reason') for label, row in rows(result).items()}

    def test_profiles_that_are_not_eligible_name_their_own_reason(self):
        result = plan([task('t1')], blocked=['a'])
        self.assertEqual(self.idle(result), {'a': 'blocked', 'b': None, 'x': 'logged_out',
                                             'n': 'identity_unknown'})
        self.assertEqual(result['usage']['subscriptions'],
                         {'eligible': 1, 'in_use': 1, 'idle': 0, 'not_eligible': 3, 'unknown_quota': 1,
                          'projected_on_unknown_quota': 1, 'active_outside_listed': 0})

    def test_subscription_hold_on_an_alias_is_the_idle_reason(self):
        result = plan([task('t1')], holds={'a2': {'availability': 'rate_limited', 'retry_at': NOW + 600}})
        self.assertEqual(self.idle(result)['a'], 'rate_limited')
        self.assertFalse(rows(result)['a']['eligible'])
        result = plan([task('t1')], holds={'b': {'availability': 'auth_hold'}})
        self.assertEqual(self.idle(result)['b'], 'auth_hold')

    def test_eligible_subscription_is_idle_for_lack_of_work(self):
        result = plan([task('t1')])
        self.assertEqual((self.idle(result)['a'], self.idle(result)['b']), (None, 'no_pending_task'))
        self.assertEqual(result['usage']['subscriptions']['idle'], 1)

    def test_eligible_subscription_is_idle_behind_dependencies(self):
        result = plan([task('t1'), task('next', deps=['t1'])])
        self.assertEqual(self.idle(result)['b'], 'dependencies')
        self.assertGreater(result['usage']['slots']['free'], 0)

    def test_eligible_subscription_is_idle_at_the_wave_limit(self):
        result = plan([task('t1'), task('t2')], max_parallel=1)
        self.assertEqual(self.idle(result)['b'], 'capacity')
        result = plan([task('r1', 'running', profile='a'), task('t1')], max_parallel=1)
        self.assertEqual(self.idle(result)['b'], 'capacity')

    def test_a_profile_holding_any_slot_has_no_idle_reason(self):
        result = plan([task('t1'), task('t2')], ready=False)
        self.assertEqual(self.idle(result), {'a': None, 'b': None, 'x': 'logged_out', 'n': 'identity_unknown'})
        result = plan([task('r1', 'running', profile='x')])
        self.assertIsNone(self.idle(result)['x'])
        self.assertEqual(result['usage']['subscriptions']['in_use'], 1)

    def test_no_eligible_profile_leaves_every_row_explained(self):
        result = plan([task('t1')], profiles=PROFILES[3:])
        self.assertEqual(result['usage']['waiting_reasons'], {'no_eligible_profile': 1})
        self.assertEqual(self.idle(result), {'x': 'logged_out', 'n': 'identity_unknown'})
        self.assertEqual(result['usage']['subscriptions']['eligible'], 0)


class CompatibilityTests(unittest.TestCase):
    def test_usage_is_additive_and_changes_no_decision(self):
        tasks = [task('r1', 'running', profile='a2'), task('t1'), task('t2'), task('t3')]
        result = plan(tasks, max_parallel=3, active_load={'outside': 1})
        self.assertEqual(set(result), PLAN_KEYS | {'usage'})
        self.assertEqual([(row['task'], row['profile']) for row in result['assignments']], [('t1', 'b')])
        self.assertEqual([(row['task'], row['reason']) for row in result['waiting']],
                         [('t2', 'capacity'), ('t3', 'capacity')])
        self.assertEqual(result['execution'], 'none')

    def test_summary_never_carries_directories_or_evidence_text(self):
        text = json.dumps(plan([task('t1'), task('t2')])['usage'])
        for leaked in ('/p/', 'readiness-check-1', 'benign read-only'):
            self.assertNotIn(leaked, text)

    def test_public_names_stay_available(self):
        for name in ('discover', 'survey', 'survey_configured', 'read_config', 'configured_profiles', 'plan',
                     'probe', 'read_status', 'check_claude', 'main', 'PoolError', 'SCHEMA'):
            self.assertTrue(hasattr(wp, name), name)
        self.assertEqual(wp.SCHEMA, 'sdlc-delivery/worker-pool/v1')


class GuideUsageTests(unittest.TestCase):
    PROFILES = [{'label': 'primary', 'directory': '/p/primary', 'status': 'logged_in', 'subscription': 's1'},
                {'label': 'work', 'directory': '/p/work', 'status': 'logged_in', 'subscription': 's2'}]

    def block(self, heading):
        text = GUIDE.read_text()
        section = text[text.index(heading):]
        start = section.index('```json\n') + len('```json\n')
        return json.loads(section[start:section.index('\n```', start)])

    def test_documented_usage_is_what_the_documented_wave_produces(self):
        result = wp.plan(self.block('## The wave file'), self.PROFILES, NOW, cap=2)
        self.assertEqual(self.block('## Capacity and usage summary'), result['usage'])

    def test_guide_explains_every_summary_field_and_the_manual_comparison(self):
        text = GUIDE.read_text()
        section = text[text.index('## Capacity and usage summary'):text.index('## Running the wave')]
        usage = wp.plan(self.block('## The wave file'), self.PROFILES, NOW, cap=2)['usage']
        names = set(usage) | {key for part in ('slots', 'subscriptions') for key in usage[part]}
        for name in sorted(names | {'idle_reason', 'no_pending_task'}):
            self.assertIn('`' + name + '`', section, name)
        self.assertIn('## Comparing planned and observed work', text)


class UsageCliTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix='pool-usage-')))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.home = self.root / 'home'
        self.home.mkdir()
        tools = self.root / 'tools'
        tools.mkdir()
        self.claude = tools / 'claude'
        self.claude.write_text(FAKE.format(python=sys.executable))
        self.claude.chmod(0o755)

    def profile(self, label, org='org-1', logged_in=True):
        directory = self.home / ('.claude-' + label)
        directory.mkdir()
        (directory / 'fake-status.json').write_text(json.dumps({
            'loggedIn': logged_in, 'configDirectory': str(directory), 'orgId': org, 'email': EMAIL}))

    def run_plan(self, document, *labels):
        path = self.root / 'plan.json'
        path.write_text(json.dumps(document))
        allow = [part for label in labels for part in ('--allow', label)]
        env = {'HOME': str(self.home), 'PATH': '/usr/bin:/bin'}
        return subprocess.run([sys.executable, '-B', str(MODULE), 'plan', str(path), '--claude',
                               str(self.claude), *allow], cwd=self.home, env=env, capture_output=True,
                              text=True, timeout=60)

    def test_cli_plan_reports_usage_for_synthetic_profiles(self):
        self.profile('team')
        self.profile('dup')
        self.profile('other', org='org-2')
        self.profile('gone', logged_in=False)
        tasks = [task('r1', 'running', profile='dup'), task('one'), task('two'), task('three'),
                 task('last', deps=['one'])]
        document = {'max_parallel': 3, 'tasks': tasks,
                    'readiness': evidence(['one'], int(time.time()), ('team', 'other'))}
        done = self.run_plan(document, 'team', 'dup', 'other', 'gone')
        self.assertEqual(done.returncode, 0, done.stderr)
        report = json.loads(done.stdout)
        usage = report['usage']
        self.assertEqual(usage['slots'], {'limit': 3, 'running': 1, 'active_load': 0, 'reported_active': 1,
                                          'assigned': 1, 'pending_readiness': 1, 'projected': 3, 'free': 0,
                                          'oversubscribed': 0})
        self.assertEqual(usage['waiting_reasons'], {'capacity': 1, 'dependencies': 1})
        by_profile = {row['profile']: row for row in usage['by_profile']}
        self.assertEqual(sorted(by_profile), ['gone', 'other', 'team'])
        self.assertEqual((by_profile['team']['aliases'], by_profile['team']['running']), (['dup'], 1))
        self.assertEqual(by_profile['gone']['idle_reason'], 'logged_out')
        self.assertEqual(usage['subscriptions']['eligible'], 2)
        self.assertEqual(report['counts']['distinct_subscriptions'], 2)
        for private in (EMAIL, 'org-1', 'org-2', str(self.home)):
            self.assertNotIn(private, json.dumps(usage))

    def test_cli_rejects_a_bad_plan_without_any_summary(self):
        self.profile('team')
        done = self.run_plan({'max_parallel': 2, 'tasks': [task('one', deps=['missing'])]}, 'team')
        self.assertEqual((done.returncode, done.stdout), (2, ''))
        self.assertEqual(done.stderr.strip(), 'worker_pool: error: unknown-dependency')


if __name__ == '__main__':
    unittest.main()
