"""Offline tests for the worker pool helper. Synthetic disposable homes and a fake native
``claude`` only: no real profile, login, network or provider is touched."""
import importlib.util
import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / '.claude' / 'skills' / 'delivery' / 'scripts' / 'worker_pool.py'
SECRET = 'sk-ant-api03-' + 'Z' * 40
EMAIL = 'person@example.invalid'
wp = None

FAKE = '''#!{python} -I
import json, os, sys, time
cfg = os.environ.get('CLAUDE_CONFIG_DIR', '')
with open(os.path.join(cfg, 'probe-record.json'), 'w') as handle:
    json.dump({{'argv': sys.argv[1:], 'env': dict(os.environ), 'cwd': os.getcwd()}}, handle)
path = os.path.join(cfg, 'fake-status.json')
spec = json.load(open(path)) if os.path.exists(path) else {{'stdout': 'not json', 'exit': 1}}
time.sleep(spec.get('sleep', 0))
body = spec.get('stdout')
sys.stdout.write(body if isinstance(body, str) else json.dumps(body))
sys.stderr.write({secret!r})
sys.exit(spec.get('exit', 0))
'''


def setUpModule():
    """Load the delivery copy by exact path beside its sibling controller modules."""
    global wp
    spec = importlib.util.spec_from_file_location('worker_pool_under_test', MODULE)
    wp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wp)


def status(config_dir, logged_in=True, org='org-1', user='user-1', email=EMAIL, **extra):
    body = {'loggedIn': logged_in, 'configDirectory': str(config_dir), 'authMethod': 'claude.ai',
            'orgId': org, 'accountUuid': user, 'email': email, 'orgName': 'Example Org'}
    body.update(extra)
    return {key: value for key, value in body.items() if value is not None}


def evidence(labels, task_ids, checked_at, **override):
    """Valid readiness evidence per label, bound to ``task_ids``, for tests about other rules."""
    body = {'tasks': list(task_ids), 'checked_at': checked_at, 'reference': 'readiness-check-1',
            'observation': 'benign read-only task completed'}
    body.update(override)
    return {label: dict(body) for label in labels}


def ready(document, labels, checked_at):
    """``document`` with valid readiness for every task on every label unless already given."""
    ids = [task['id'] for task in document.get('tasks', []) if isinstance(task, dict)]
    return {**document, 'readiness': document.get('readiness', evidence(labels, ids, checked_at))}


class Home(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix='worker-pool-')))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.home = self.root / 'home'
        self.home.mkdir()
        self.tools = self.root / 'tools'
        self.tools.mkdir()
        self.claude = self.tools / 'claude'
        self.claude.write_text(FAKE.format(python=sys.executable, secret=SECRET))
        self.claude.chmod(0o755)

    def profile(self, label, answer=None, **spec):
        directory = self.home / ('.claude' if label == 'default' else '.claude-' + label)
        directory.mkdir()
        if answer is not None or spec:
            spec.setdefault('stdout', answer)
            (directory / 'fake-status.json').write_text(json.dumps(spec))
        return directory

    def cli(self, *args, cwd=None, extra_env=None):
        env = {'HOME': str(self.home), 'PATH': '/usr/bin:/bin', 'ANTHROPIC_API_KEY': SECRET,
               'CLAUDE_CODE_OAUTH_TOKEN': SECRET, 'CLAUDE_CONFIG_DIR': str(self.root)}
        env.update(extra_env or {})
        return subprocess.run([sys.executable, '-B', str(MODULE), *args], cwd=cwd or self.home,
                              env=env, capture_output=True, text=True, timeout=60)

    def run_json(self, *args, **kwargs):
        done = self.cli(*args, **kwargs)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout), done


class DiscoverTests(Home):
    def test_lists_only_owned_immediate_real_directories(self):
        self.profile('default')
        work = self.profile('work')
        (work / '.claude-nested').mkdir()
        (self.home / '.claude-link').symlink_to(work)
        (self.home / '.claude-file').write_text('x')
        (self.home / '.claude-Bad!').mkdir()
        (self.home / '.claude-default').mkdir()
        (self.home / '.claude.json').write_text('{}')
        (self.home / '.codex').mkdir()
        result = wp.discover(str(self.home))
        self.assertEqual([row['label'] for row in result['candidates']], ['default', 'work'])
        self.assertEqual(result['candidates'][1]['directory'], str(work))
        self.assertEqual(result['ignored'], {'symlink': 1, 'not_owned': 0, 'not_directory': 1,
                                             'unsafe_label': 2})

    def test_not_owned_directories_are_ignored(self):
        self.profile('default')
        result = wp.discover(str(self.home), uid=os.getuid() + 1)
        self.assertEqual(result['candidates'], [])
        self.assertEqual(result['ignored']['not_owned'], 1)

    def test_discover_without_probe_runs_nothing_and_authorizes_nothing(self):
        self.profile('default', status(self.home / '.claude'))
        report, _ = self.run_json('discover')
        self.assertFalse((self.home / '.claude' / 'probe-record.json').exists())
        self.assertEqual(report['profiles'][0]['status'], 'unprobed')
        self.assertFalse(report['profiles'][0]['allowed'])
        self.assertEqual(report['counts']['candidate_directories'], 1)
        self.assertIsNone(report['counts']['logged_in'])
        self.assertIsNone(report['counts']['distinct_subscriptions'])

    def test_probe_requires_explicit_allow_and_trusted_claude(self):
        self.profile('default', status(self.home / '.claude'))
        self.assertEqual(self.cli('discover', '--probe', '--claude', str(self.claude)).returncode, 2)
        self.assertEqual(self.cli('discover', '--probe', '--allow', 'default').returncode, 2)
        self.assertEqual(self.cli('discover', '--probe', '--allow', 'default',
                                  '--claude', 'claude').returncode, 2)
        self.assertEqual(self.cli('discover', '--probe', '--allow', 'missing',
                                  '--claude', str(self.claude)).returncode, 2)
        inside = self.cli('discover', '--probe', '--allow', 'default', '--claude', str(self.claude),
                          cwd=self.tools)
        self.assertEqual(inside.returncode, 2)
        self.assertFalse((self.home / '.claude' / 'probe-record.json').exists())

    def test_probe_uses_fixed_argv_minimal_env_and_neutral_cwd(self):
        work = self.profile('work', status(self.home / '.claude-work'))
        other = self.profile('other', status(self.home / '.claude-other'))
        report, _ = self.run_json('discover', '--probe', '--allow', 'work', '--claude', str(self.claude))
        self.assertFalse((other / 'probe-record.json').exists())
        record = json.loads((work / 'probe-record.json').read_text())
        self.assertEqual(record['argv'], ['auth', 'status', '--json'])
        self.assertEqual(record['cwd'], '/')
        self.assertEqual(record['env']['CLAUDE_CONFIG_DIR'], str(work))
        self.assertEqual(record['env']['HOME'], str(self.home))
        interpreter_added = {'__CF_USER_TEXT_ENCODING', 'LC_CTYPE'}
        self.assertLessEqual(set(record['env']) - interpreter_added,
                             {'HOME', 'PATH', 'CLAUDE_CONFIG_DIR', 'USER'})
        self.assertEqual(set(wp._probe_env(str(self.claude), str(self.home), str(work))),
                         {'HOME', 'PATH', 'CLAUDE_CONFIG_DIR', 'USER'})
        self.assertEqual([(row['label'], row['status']) for row in report['profiles']],
                         [('work', 'logged_in'), ('other', 'unprobed')])

    def test_probe_user_is_the_os_account_never_the_caller_value(self):
        work = self.profile('work', status(self.home / '.claude-work'))
        account = pwd.getpwuid(os.getuid()).pw_name
        self.run_json('discover', '--probe', '--allow', 'work', '--claude', str(self.claude),
                      extra_env={'USER': 'intruder', 'LOGNAME': 'intruder'})
        record = json.loads((work / 'probe-record.json').read_text())
        self.assertEqual(record['env']['USER'], account)
        self.assertNotIn('LOGNAME', record['env'])
        for name in ('ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN'):
            self.assertNotIn(name, record['env'])
        with mock.patch.dict(os.environ, {'USER': 'intruder'}):
            env = wp._probe_env(str(self.claude), str(self.home), str(work))
        self.assertEqual(env['USER'], account)
        with mock.patch.dict(os.environ, clear=True):
            self.assertEqual(wp._probe_env(str(self.claude), str(self.home), str(work))['USER'], account)

    def test_omitting_both_allow_and_configured_probes_nothing(self):
        self.profile('default', status(self.home / '.claude'))
        done = self.cli('discover', '--probe', '--claude', str(self.claude))
        self.assertEqual(done.stderr.strip(), 'worker_pool: error: probe-needs-allow')
        document = self.root / 'plan.json'
        document.write_text(json.dumps({'max_parallel': 1, 'tasks': []}))
        done = self.cli('plan', str(document), '--claude', str(self.claude))
        self.assertEqual(done.stderr.strip(), 'worker_pool: error: plan-needs-allow')
        self.assertFalse((self.home / '.claude' / 'probe-record.json').exists())

    def test_counts_dirs_logins_and_subscriptions_with_aliases_and_orgs(self):
        self.profile('default', status(self.home / '.claude'))
        self.profile('alias', status(self.home / '.claude-alias'))
        self.profile('org2', status(self.home / '.claude-org2', org='org-2', user=None))
        self.profile('out', status(self.home / '.claude-out', logged_in=False), exit=1)
        self.profile('spare')
        report, done = self.run_json('discover', '--probe', '--claude', str(self.claude), '--allow',
                                     'default', '--allow', 'alias', '--allow', 'org2', '--allow', 'out')
        rows = {row['label']: row for row in report['profiles']}
        self.assertEqual(rows['default']['subscription'], rows['alias']['subscription'])
        self.assertNotEqual(rows['default']['subscription'], rows['org2']['subscription'])
        self.assertEqual(rows['out']['status'], 'logged_out')
        self.assertEqual(rows['spare']['status'], 'unprobed')
        self.assertEqual(report['counts'], {
            'candidate_directories': 5, 'allowed': 4, 'probed': 4, 'logged_in': 3,
            'logged_out': 1, 'unknown': 0, 'distinct_subscriptions': 2,
            'distinct_subscriptions_at_least': 2})
        for secret in (SECRET, EMAIL, 'org-1', 'org-2', 'user-1', 'Example Org'):
            self.assertNotIn(secret, done.stdout + done.stderr)

    def test_unknown_answers_are_not_counted_as_zero(self):
        self.profile('good', status(self.home / '.claude-good'))
        self.profile('wrongdir', status(self.home / '.claude-good'))
        self.profile('garbage', 'not json at all ' + SECRET)
        self.profile('noid', status(self.home / '.claude-noid', org=None))
        self.profile('failed', status(self.home / '.claude-failed', org='org-9'), exit=3)
        report, done = self.run_json('discover', '--probe', '--claude', str(self.claude), '--allow', 'good',
                                     '--allow', 'wrongdir', '--allow', 'garbage', '--allow', 'noid',
                                     '--allow', 'failed')
        rows = {row['label']: row for row in report['profiles']}
        self.assertEqual((rows['wrongdir']['status'], rows['wrongdir']['reason']), ('unknown', 'config_mismatch'))
        self.assertEqual((rows['garbage']['status'], rows['garbage']['reason']), ('unknown', 'invalid_json'))
        self.assertEqual((rows['noid']['status'], rows['noid']['reason']), ('logged_in', 'identity_unknown'))
        self.assertNotIn('subscription', rows['noid'])
        self.assertEqual((rows['failed']['status'], rows['failed']['reason']), ('unknown', 'exit_status'))
        counts = report['counts']
        self.assertEqual((counts['logged_in'], counts['unknown']), (2, 3))
        self.assertIsNone(counts['distinct_subscriptions'])
        self.assertEqual(counts['distinct_subscriptions_at_least'], 1)
        self.assertNotIn(SECRET, done.stdout + done.stderr)

    def test_same_user_in_different_orgs_is_two_subscriptions(self):
        self.profile('first', status(self.home / '.claude-first', org='org-1', user='user-1'))
        self.profile('second', status(self.home / '.claude-second', org='org-2', user='user-1'))
        self.profile('mail', status(self.home / '.claude-mail', org='org-3', user=None))
        self.profile('mail2', status(self.home / '.claude-mail2', org='org-4', user=None))
        report, done = self.run_json('discover', '--probe', '--claude', str(self.claude), '--allow', 'first',
                                     '--allow', 'second', '--allow', 'mail', '--allow', 'mail2')
        self.assertEqual([row['subscription'] for row in report['profiles']], ['s1', 's2', 's3', 's4'])
        self.assertEqual(report['counts']['distinct_subscriptions'], 4)
        for secret in (EMAIL, 'org-1', 'org-2', 'user-1'):
            self.assertNotIn(secret, done.stdout + done.stderr)

    def test_unusable_home_reports_a_code_not_a_raw_error(self):
        missing = self.root / 'gone'
        done = self.cli('discover', extra_env={'HOME': str(missing)})
        self.assertEqual(done.returncode, 2)
        self.assertEqual(done.stderr.strip(), 'worker_pool: error: home-unusable')
        self.assertNotIn(str(self.root), done.stdout + done.stderr)

    def test_probe_timeout_is_unknown(self):
        directory = self.profile('slow', status(self.home / '.claude-slow'), sleep=5)
        self.assertEqual(wp.probe(str(self.claude), str(directory), str(self.home), timeout=0.5),
                         ('unknown', 'timeout', None))


class PlanUnitTests(unittest.TestCase):
    PROFILES = [
        {'label': 'a', 'directory': '/p/a', 'status': 'logged_in', 'subscription': 's1'},
        {'label': 'b', 'directory': '/p/b', 'status': 'logged_in', 'subscription': 's2'},
        {'label': 'a2', 'directory': '/p/a2', 'status': 'logged_in', 'subscription': 's1'},
        {'label': 'x', 'directory': '/p/x', 'status': 'unknown', 'reason': 'timeout'},
        {'label': 'n', 'directory': '/p/n', 'status': 'logged_in', 'reason': 'identity_unknown'},
    ]
    LABELS = ('a', 'b', 'a2', 'x', 'n')
    NOW = 1_800_000_000

    def task(self, task_id, status='pending', deps=(), scope=(), **extra):
        return dict(id=task_id, status=status, depends_on=list(deps), write_scope=list(scope), **extra)

    def plan(self, tasks, max_parallel=4, **extra):
        document = ready(dict(tasks=tasks, max_parallel=max_parallel, **extra), self.LABELS, self.NOW)
        return wp.plan(document, self.PROFILES, self.NOW)

    def rejects(self, code, tasks, **extra):
        with self.assertRaises(wp.PoolError) as caught:
            self.plan(tasks, **extra)
        self.assertEqual(caught.exception.code, code)

    def test_balances_across_distinct_subscriptions_in_owner_order(self):
        result = self.plan([self.task(name, scope=[name]) for name in ('t1', 't2', 't3')])
        self.assertEqual([(row['task'], row['profile']) for row in result['assignments']],
                         [('t1', 'a'), ('t2', 'b'), ('t3', 'a')])
        self.assertEqual(result['assignments'][0]['directory'], '/p/a')
        rows = {row['label']: row for row in result['profiles']}
        self.assertEqual(rows['a2']['alias_of'], 'a')
        self.assertFalse(rows['a2']['eligible'])
        self.assertFalse(rows['x']['eligible'])
        self.assertFalse(rows['n']['eligible'])
        self.assertEqual(rows['a']['quota'], 'unknown')
        self.assertEqual(result['execution'], 'none')

    def test_running_work_and_alias_load_count_against_capacity(self):
        tasks = [self.task('r1', 'running', scope=['r'], profile='a2'),
                 self.task('t1', scope=['t1']), self.task('t2', scope=['t2']), self.task('t3', scope=['t3'])]
        result = self.plan(tasks, max_parallel=3, active_load={'outside': 1})
        self.assertEqual([(row['task'], row['profile']) for row in result['assignments']], [('t1', 'b')])
        self.assertEqual([(row['task'], row['reason']) for row in result['waiting']],
                         [('t2', 'capacity'), ('t3', 'capacity')])

    def test_dependencies_and_attempted_tasks_are_never_rescheduled(self):
        tasks = [self.task('done', 'completed', scope=['s']),
                 self.task('failed', 'attempted', scope=['f'], outcome='failed'),
                 self.task('limited', 'attempted', scope=['l'], outcome='rate_limited'),
                 self.task('ready', deps=['done'], scope=['s/x']),
                 self.task('after', deps=['failed'], scope=['f/y'])]
        result = self.plan(tasks)
        self.assertEqual([row['task'] for row in result['assignments']], ['ready'])
        self.assertEqual([(row['task'], row['outcome']) for row in result['held']],
                         [('failed', 'failed'), ('limited', 'rate_limited')])
        self.assertEqual(result['waiting'], [{'task': 'after', 'reason': 'dependencies'}])

    def test_blocked_and_held_profiles_are_skipped_with_observed_quota(self):
        tasks = [self.task('t1', scope=['1']), self.task('t2', scope=['2'])]
        result = self.plan(tasks, blocked=['a'],
                           holds={'b': {'availability': 'rate_limited', 'retry_at': self.NOW + 600}})
        self.assertEqual(result['assignments'], [])
        self.assertEqual({row['reason'] for row in result['waiting']}, {'waiting_rate_limited'})
        result = self.plan(tasks, holds={'a2': {'availability': 'auth_hold'},
                                         'b': {'availability': 'available', 'utilization': 0.25}})
        self.assertEqual([row['profile'] for row in result['assignments']], ['b', 'b'])
        rows = {row['label']: row for row in result['profiles']}
        self.assertEqual((rows['b']['quota'], rows['b']['utilization']), ('observed', 0.25))

    def test_rejects_invalid_documents(self):
        self.rejects('unknown-key', [self.task('t')], surprise=1)
        self.rejects('unknown-key', [self.task('t', extra=1)])
        self.rejects('unknown-dependency', [self.task('t', deps=['ghost'])])
        self.rejects('duplicate-task', [self.task('t'), self.task('t')])
        self.rejects('dependency-cycle', [self.task('a', deps=['b']), self.task('b', deps=['a'])])
        self.rejects('scope-overlap', [self.task('a', scope=['src']), self.task('b', scope=['src/x.py'])])
        self.rejects('invalid-scope', [self.task('a', scope=['../etc'])])
        self.rejects('invalid-scope', [self.task('a', scope=['/abs'])])
        self.rejects('invalid-status', [self.task('a', 'failed')])
        self.rejects('invalid-task', [self.task('a', 'attempted')])
        self.rejects('invalid-task', [self.task('a', 'running')])
        self.rejects('invalid-max-parallel', [self.task('a')], max_parallel=0)
        self.rejects('invalid-hold', [self.task('a')], holds={'a': {'availability': 'great'}})

    def test_unhashable_values_are_rejected_not_raised(self):
        self.rejects('invalid-hold', [self.task('a')], holds={'a': {'availability': ['available']}})
        self.rejects('invalid-hold', [self.task('a')], holds={'a': {'availability': {}}})
        self.rejects('invalid-task', [self.task('a', 'attempted', outcome=['failed'])])
        self.rejects('invalid-status', [self.task('a', ['pending'])])
        self.rejects('invalid-task', [self.task('a', 'running', profile=['a'])])
        self.rejects('invalid-blocked', [self.task('a')], blocked=[['a']])
        self.rejects('invalid-max-parallel', [self.task('a')], max_parallel=[2])
        with self.assertRaises(wp.PoolError):
            wp.plan([], self.PROFILES, self.NOW)

    def test_rejects_huge_and_non_finite_numbers(self):
        self.rejects('invalid-active-load', [self.task('a')], active_load={'a': 1000})
        self.rejects('invalid-active-load', [self.task('a')], active_load={'a': wp.MAX_PARALLEL + 1})
        self.rejects('invalid-active-load', [self.task('a')], active_load={'a': True})
        self.rejects('invalid-max-parallel', [self.task('a')], max_parallel=wp.MAX_PARALLEL + 1)
        for hold in ({'availability': 'rate_limited', 'retry_at': float('inf')},
                     {'availability': 'rate_limited', 'retry_at': float('nan')},
                     {'availability': 'rate_limited', 'retry_at': 10 ** 30},
                     {'availability': 'available', 'utilization': float('nan')},
                     {'availability': 'available', 'utilization': float('inf')},
                     {'availability': 'available', 'utilization': 10 ** 30}):
            with self.subTest(hold=hold):
                self.rejects('invalid-hold', [self.task('a')], holds={'a': hold})

    def test_rejects_unreasonable_graph_size_and_depth(self):
        many = [self.task('t%d' % idx) for idx in range(wp.MAX_TASKS + 1)]
        self.rejects('too-many-tasks', many)
        chain = [self.task('c0', 'completed')] + [
            self.task('c%d' % idx, deps=['c%d' % (idx - 1)]) for idx in range(1, wp.MAX_DEPTH + 1)]
        self.rejects('graph-too-deep', chain)
        self.assertEqual([row['task'] for row in self.plan(chain[:wp.MAX_DEPTH])['assignments']], ['c1'])
        wide = [self.task('t%d' % idx) for idx in range(wp.MAX_EDGES + 1)]
        self.rejects('invalid-task', wide + [self.task('x', deps=[row['id'] for row in wide])])
        self.rejects('invalid-task', [self.task('a', scope=['s%d' % idx for idx in range(wp.MAX_SCOPES + 1)])])
        self.rejects('invalid-scope', [self.task('a', scope=['x' * 1025])])

    def test_rejects_flow_where_work_ran_before_its_dependencies(self):
        for status, extra in (('completed', {}), ('running', {'profile': 'a'}),
                              ('attempted', {'outcome': 'failed'})):
            with self.subTest(status=status):
                self.rejects('invalid-flow', [self.task('dep', scope=['d']),
                                              self.task('late', status, deps=['dep'], scope=['l'], **extra)])
        self.rejects('invalid-flow', [self.task('root', scope=['r']),
                                      self.task('mid', 'completed', deps=['root'], scope=['m']),
                                      self.task('leaf', deps=['mid'], scope=['x'])])
        self.rejects('invalid-flow', [self.task('root', 'running', scope=['r'], profile='a'),
                                      self.task('mid', 'completed', deps=['root'], scope=['m'])])

    def test_labels_and_caps_fit_the_controller_policy(self):
        self.assertTrue(wp.inputs.SAFE_ID.fullmatch('a' + '-' * 31))
        self.assertEqual(wp.MAX_PARALLEL, 16)
        self.assertEqual(wp.MAX_PROFILES, 16)
        labels = ['p%d' % idx for idx in range(wp.MAX_PROFILES + 1)]
        with self.assertRaises(wp.PoolError):
            wp._validate_config({'version': 1, 'profiles': labels, 'max_parallel': 1})
        self.assertEqual(wp._validate_config({'version': 1, 'profiles': labels[:-1], 'max_parallel': 16}),
                         {'profiles': labels[:-1], 'max_parallel': 16})

    def test_cap_limits_a_larger_requested_wave(self):
        tasks = [self.task(name, scope=[name]) for name in ('t1', 't2', 't3')]
        result = wp.plan(ready(dict(tasks=tasks, max_parallel=8), self.LABELS, self.NOW),
                         self.PROFILES, self.NOW, cap=2)
        self.assertEqual(result['max_parallel'], 2)
        self.assertEqual([row['task'] for row in result['assignments']], ['t1', 't2'])
        self.assertEqual(result['waiting'], [{'task': 't3', 'reason': 'capacity'}])
        result = wp.plan(ready(dict(tasks=tasks, max_parallel=1), self.LABELS, self.NOW),
                         self.PROFILES, self.NOW, cap=2)
        self.assertEqual(result['max_parallel'], 1)
        self.assertEqual(len(result['assignments']), 1)

    def test_ordered_overlap_is_allowed(self):
        result = self.plan([self.task('a', scope=['src']), self.task('b', deps=['a'], scope=['src/x.py'])])
        self.assertEqual([row['task'] for row in result['assignments']], ['a'])

    def test_scope_overlap_ignores_case_and_unicode_normalization(self):
        composed, decomposed = 'docs/caf\u00e9', 'docs/cafe\u0301'
        pairs = (('.claude/skills/Delivery/SKILL.md', '.claude/skills/delivery/SKILL.md'),
                 ('SRC', 'src/x.py'), ('src/API/handlers', 'Src/api'),
                 (composed, decomposed), (decomposed.upper() + '/menu.md', composed),
                 ('stra\u00dfe/a', 'STRASSE'), ('\u212b.md', '\u00e5.md'))
        for first, second in pairs:
            for one, two in ((first, second), (second, first)):
                with self.subTest(first=one, second=two):
                    self.rejects('scope-overlap', [self.task('a', scope=[one]), self.task('b', scope=[two])])
        siblings = [self.task('a', scope=['src/Api', composed]), self.task('b', scope=['src/api2', 'docs/cafe']),
                    self.task('c', scope=['src/ap', 'Docs/caf\u00e9s'])]
        self.assertEqual([row['task'] for row in self.plan(siblings)['assignments']], ['a', 'b', 'c'])
        ordered = [self.task('a', scope=['SRC']), self.task('b', deps=['a'], scope=['src/x.py'])]
        self.assertEqual([row['task'] for row in self.plan(ordered)['assignments']], ['a'])

    def test_no_eligible_profile(self):
        result = wp.plan({'tasks': [self.task('t')], 'max_parallel': 1}, self.PROFILES[3:], self.NOW)
        self.assertEqual(result['waiting'], [{'task': 't', 'reason': 'no_eligible_profile'}])


class HoldMergeTests(unittest.TestCase):
    """Holds of labels that share one subscription merge to the most restrictive state,
    whatever order the caller listed them in, and a supplied deadline never moves."""
    ONE = [{'label': 'a', 'directory': '/p/a', 'status': 'logged_in', 'subscription': 's1'},
           {'label': 'a2', 'directory': '/p/a2', 'status': 'logged_in', 'subscription': 's1'}]
    TWO = ONE + [{'label': 'b', 'directory': '/p/b', 'status': 'logged_in', 'subscription': 's2'}]
    NOW = 1000

    def plan(self, holds, now=NOW, profiles=None, count=1, tasks=(), **extra):
        tasks = list(tasks) + [{'id': 't%d' % idx, 'status': 'pending', 'depends_on': [],
                                'write_scope': ['s%d' % idx]} for idx in range(1, count + 1)]
        document = ready({'tasks': tasks, 'max_parallel': 4, 'holds': holds, **extra}, ('a', 'a2', 'b'), now)
        return wp.plan(document, profiles or self.ONE, now)

    @staticmethod
    def orders(first, second):
        """The same two holds with either label listed first and with the labels swapped."""
        return ({'a': first, 'a2': second}, {'a2': second, 'a': first},
                {'a': second, 'a2': first}, {'a2': first, 'a': second})

    def assert_orders(self, first, second, waiting=(), assigned=()):
        """Every order waits with exactly ``waiting`` and assigns exactly the ``assigned`` reasons."""
        for holds in self.orders(first, second):
            with self.subTest(holds=holds):
                result = self.plan(holds)
                self.assertEqual([(row['profile'], row['reason']) for row in result['assignments']],
                                 [('a', reason) for reason in assigned])
                self.assertEqual(result['waiting'], list(waiting))

    def limited(self, retry_at=None):
        hold = {'availability': 'rate_limited'}
        if retry_at is not None:
            hold['retry_at'] = retry_at
        return hold

    def test_alias_rate_limits_wait_for_the_latest_deadline_in_either_order(self):
        self.assert_orders(self.limited(999), self.limited(2000),
                           waiting=[{'task': 't1', 'reason': 'waiting_rate_limited', 'wait_until': 2000}])

    def test_alias_unbounded_rate_limit_outlasts_any_deadline_in_either_order(self):
        for other in (self.limited(999), self.limited(2000)):
            self.assert_orders(other, self.limited(),
                               waiting=[{'task': 't1', 'reason': 'waiting_rate_limited_unbounded'}])

    def test_alias_deadlines_that_all_elapsed_allow_one_probe(self):
        self.assert_orders(self.limited(998), self.limited(999), assigned=['probe_unknown'])
        self.assert_orders(self.limited(999), self.limited(self.NOW), assigned=['probe_unknown'])

    def test_alias_holds_of_different_kinds_keep_the_one_that_still_blocks(self):
        cooldown = {'availability': 'cooldown', 'retry_at': 2000}
        waiting = [{'task': 't1', 'reason': 'waiting_cooldown', 'wait_until': 2000}]
        self.assert_orders(self.limited(999), cooldown, waiting=waiting)
        self.assert_orders(self.limited(1500), cooldown, waiting=waiting)
        for blocking in ('auth_hold', 'permission_hold'):
            for other in (self.limited(), self.limited(999), {'availability': 'available'}):
                self.assert_orders(other, {'availability': blocking},
                                   waiting=[{'task': 't1', 'reason': blocking}])

    def test_alias_unknown_hold_is_never_dropped_for_an_available_one(self):
        available = {'availability': 'available', 'utilization': 0.1}
        self.assert_orders(available, {'availability': 'unknown'}, assigned=['probe_unknown'])
        self.assert_orders(available, self.limited(999), assigned=['probe_unknown'])

    def test_alias_utilization_reports_the_highest_observed_value(self):
        low, high = ({'availability': 'available', 'utilization': value} for value in (0.2, 0.7))
        for other in (low, {'availability': 'available'}):
            self.assert_orders(other, high, assigned=['observed_available'])
            for holds in self.orders(other, high):
                with self.subTest(holds=holds):
                    rows = {row['label']: row for row in self.plan(holds)['profiles']}
                    self.assertEqual((rows['a']['quota'], rows['a']['utilization']), ('observed', 0.7))

    def test_cooldown_deadline_stays_where_the_caller_put_it(self):
        holds = {'a': {'availability': 'cooldown', 'retry_at': 1300}}
        for now in (1000, 1200, 1299):
            with self.subTest(now=now):
                result = self.plan(holds, now)
                self.assertEqual(result['assignments'], [])
                self.assertEqual(result['waiting'],
                                 [{'task': 't1', 'reason': 'waiting_cooldown', 'wait_until': 1300}])
        for now in (1300, 1301, 5000):
            with self.subTest(now=now):
                result = self.plan(holds, now)
                self.assertEqual([(row['profile'], row['reason']) for row in result['assignments']],
                                 [('a', 'probe_unknown')])
                self.assertEqual(result['waiting'], [])

    def test_cooldown_deadline_beyond_the_fixed_backoff_is_not_shortened(self):
        result = self.plan({'a': {'availability': 'cooldown', 'retry_at': 5000}})
        self.assertEqual(result['assignments'], [])
        self.assertEqual(result['waiting'], [{'task': 't1', 'reason': 'waiting_cooldown', 'wait_until': 5000}])

    def test_cooldown_deadline_long_past_is_elapsed_and_without_one_backs_off_from_now(self):
        now = PlanUnitTests.NOW
        for retry_at in (1, 300, now):
            with self.subTest(retry_at=retry_at):
                result = self.plan({'a': {'availability': 'cooldown', 'retry_at': retry_at}}, now)
                self.assertEqual([row['reason'] for row in result['assignments']], ['probe_unknown'])
        result = self.plan({'a': {'availability': 'cooldown'}})
        self.assertEqual(result['waiting'], [{'task': 't1', 'reason': 'waiting_cooldown',
                                              'wait_until': self.NOW + wp.routing.TRANSIENT_BACKOFF_SECONDS}])

    def test_unavailable_subscription_gets_no_assignment_and_reports_stay_truthful(self):
        result = self.plan({'a2': self.limited(2000), 'a': self.limited(999)}, profiles=self.TWO, count=3)
        self.assertEqual([(row['task'], row['profile']) for row in result['assignments']],
                         [('t1', 'b'), ('t2', 'b'), ('t3', 'b')])
        rows = {row['label']: row for row in result['profiles']}
        self.assertEqual((rows['a']['eligible'], rows['a']['reason'], rows['a']['availability'],
                          rows['a']['quota'], rows['a']['load']), (False, 'rate_limited', 'rate_limited', 'observed', 0))
        self.assertEqual((rows['a2']['eligible'], rows['a2']['alias_of'], rows['a2']['availability']),
                         (False, 'a', 'rate_limited'))
        self.assertEqual((rows['b']['quota'], rows['b']['load']), ('unknown', 3))
        self.assertNotIn('utilization', rows['a'])
        result = self.plan({'a': self.limited(999), 'a2': self.limited(),
                            'b': {'availability': 'cooldown', 'retry_at': 1300}}, profiles=self.TWO, count=2)
        self.assertEqual(result['assignments'], [])
        self.assertEqual(result['waiting'],
                         [{'task': task, 'reason': 'waiting_cooldown', 'wait_until': 1300} for task in ('t1', 't2')])

    def report(self, holds, now=NOW, profiles=None):
        return {row['label']: row for row in self.plan(holds, now, profiles)['profiles']}

    def fields(self, row):
        return (row['eligible'], row.get('reason'), row['availability'], row['quota'], row.get('utilization'))

    def test_held_profile_is_reported_ineligible_with_unknown_quota(self):
        only = [self.ONE[0]]
        for blocking in ('auth_hold', 'permission_hold'):
            with self.subTest(blocking=blocking):
                result = self.plan({'a': {'availability': blocking}}, profiles=only)
                self.assertEqual(result['assignments'], [])
                self.assertEqual(result['waiting'], [{'task': 't1', 'reason': blocking}])
                row = result['profiles'][0]
                self.assertEqual(self.fields(row), (False, blocking, blocking, 'unknown', None))
                self.assertEqual(row['load'], 0)

    def test_alias_hold_disqualifies_the_subscription_in_the_report(self):
        rows = self.report({'a2': {'availability': 'auth_hold'}})
        self.assertEqual(self.fields(rows['a']), (False, 'auth_hold', 'auth_hold', 'unknown', None))
        self.assertEqual((rows['a2']['eligible'], rows['a2']['alias_of'], rows['a2']['availability'],
                          rows['a2']['quota']), (False, 'a', 'auth_hold', 'unknown'))
        rows = self.report({'a2': {'availability': 'cooldown', 'retry_at': 2000, 'utilization': 0.5}})
        self.assertEqual(self.fields(rows['a']), (False, 'cooldown', 'cooldown', 'observed', 0.5))
        rows = self.report({'a2': {'availability': 'cooldown'}})
        self.assertEqual(self.fields(rows['a']), (False, 'cooldown', 'cooldown', 'unknown', None))

    def test_elapsed_hold_is_reported_as_unknown_not_observed(self):
        for hold in (self.limited(999), self.limited(self.NOW), {'availability': 'cooldown', 'retry_at': 1}):
            with self.subTest(hold=hold):
                for holds in ({'a': hold}, {'a2': hold}):
                    rows = self.report(holds)
                    self.assertEqual(self.fields(rows['a']), (True, None, 'unknown', 'unknown', None))
                    self.assertEqual(rows['a']['load'], 1)
        rows = self.report({'a': {'availability': 'rate_limited', 'retry_at': 999, 'utilization': 0.9}})
        self.assertEqual(self.fields(rows['a']), (True, None, 'unknown', 'observed', 0.9))

    def test_reported_quota_is_observed_only_from_a_rate_status_or_utilization(self):
        self.assertEqual(self.fields(self.report({})['a']), (True, None, 'unknown', 'unknown', None))
        self.assertEqual(self.fields(self.report({'a': {'availability': 'unknown'}})['a']),
                         (True, None, 'unknown', 'unknown', None))
        self.assertEqual(self.fields(self.report({'a': {'availability': 'available'}})['a']),
                         (True, None, 'available', 'unknown', None))
        self.assertEqual(self.fields(self.report({'a': self.limited()})['a']),
                         (False, 'rate_limited', 'rate_limited', 'observed', None))
        rows = self.report({'a': {'availability': 'available'}}, profiles=self.TWO)
        self.assertEqual(self.fields(rows['b']), (True, None, 'unknown', 'unknown', None))

    def test_blocked_reason_is_kept_and_availability_still_reported(self):
        result = wp.plan({'tasks': [], 'max_parallel': 1, 'blocked': ['a'],
                          'holds': {'a': {'availability': 'auth_hold'}}}, self.ONE, self.NOW)
        row = result['profiles'][0]
        self.assertEqual(self.fields(row), (False, 'blocked', 'auth_hold', 'unknown', None))


class PlanCliTests(Home):
    def test_plan_end_to_end_with_fake_probe(self):
        self.profile('default', status(self.home / '.claude'))
        self.profile('team', status(self.home / '.claude-team', org='org-2'))
        self.profile('dup', status(self.home / '.claude-dup', org='org-2'))
        document = self.root / 'plan.json'
        document.write_text(json.dumps(ready({'max_parallel': 2, 'tasks': [
            {'id': 'one', 'status': 'pending', 'depends_on': [], 'write_scope': ['a']},
            {'id': 'two', 'status': 'pending', 'depends_on': [], 'write_scope': ['b']},
            {'id': 'three', 'status': 'pending', 'depends_on': [], 'write_scope': ['c']}]},
            ('team', 'default'), int(time.time()))))
        report, done = self.run_json('plan', str(document), '--claude', str(self.claude),
                                     '--allow', 'team', '--allow', 'dup', '--allow', 'default')
        self.assertEqual([(row['task'], row['profile'], row['directory']) for row in report['assignments']],
                         [('one', 'team', str(self.home / '.claude-team')),
                          ('two', 'default', str(self.home / '.claude'))])
        self.assertEqual(report['waiting'], [{'task': 'three', 'reason': 'capacity'}])
        self.assertEqual(report['counts']['distinct_subscriptions'], 2)
        for secret in (SECRET, EMAIL, 'org-1', 'org-2', 'user-1'):
            self.assertNotIn(secret, done.stdout + done.stderr)

    def test_plan_requires_allowed_labels(self):
        self.profile('default', status(self.home / '.claude'))
        document = self.root / 'plan.json'
        document.write_text(json.dumps({'max_parallel': 1, 'tasks': []}))
        done = self.cli('plan', str(document), '--claude', str(self.claude))
        self.assertEqual(done.returncode, 2)
        self.assertFalse((self.home / '.claude' / 'probe-record.json').exists())

    def test_invalid_plan_reports_code_only(self):
        self.profile('default', status(self.home / '.claude'))
        document = self.root / 'plan.json'
        document.write_text(json.dumps({'max_parallel': 1, 'tasks': [
            {'id': 'a', 'status': 'pending', 'depends_on': ['a'], 'write_scope': []}]}))
        done = self.cli('plan', str(document), '--claude', str(self.claude), '--allow', 'default')
        self.assertEqual(done.returncode, 2)
        self.assertIn('dependency-cycle', done.stderr)

    def test_non_finite_or_huge_plan_values_fail_before_probe(self):
        self.profile('default', status(self.home / '.claude'))
        document = self.root / 'plan.json'
        cases = (('{"max_parallel": 1, "tasks": [], "holds": {"default": '
                  '{"availability": "available", "utilization": NaN}}}', 'plan-invalid-json'),
                 ('{"max_parallel": 1, "tasks": [], "holds": {"default": '
                  '{"availability": "rate_limited", "retry_at": 1e999}}}', 'plan-invalid-json'),
                 ('{"max_parallel": 1, "tasks": [], "active_load": {"default": 1000}}',
                  'invalid-active-load'))
        for body, code in cases:
            with self.subTest(code=code):
                document.write_text(body)
                done = self.cli('plan', str(document), '--claude', str(self.claude), '--allow', 'default')
                self.assertEqual(done.stderr.strip(), 'worker_pool: error: ' + code)
                self.assertEqual(done.stdout, '')
                self.assertFalse((self.home / '.claude' / 'probe-record.json').exists())


class ConfiguredTests(Home):
    """``--configured`` reads only the private owner file and the profiles it lists."""
    CONFIG = {'version': 1, 'profiles': ['work', 'default'], 'max_parallel': 2}

    def setUp(self):
        super().setUp()
        self.default = self.profile('default', status(self.home / '.claude', org='org-1'))
        self.work = self.profile('work', status(self.home / '.claude-work', org='org-2'))
        self.other = self.profile('other', status(self.home / '.claude-other', org='org-3'))
        self.config = self.home / '.config' / 'sdlc' / 'claude-pool.json'

    def write_config(self, data, mode=0o600):
        self.config.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(self.config.parent.parent, 0o700)
        os.chmod(self.config.parent, 0o700)
        self.config.write_text(data if isinstance(data, str) else json.dumps(data))
        os.chmod(self.config, mode)

    def write_plan(self, max_parallel=8, count=3, **extra):
        document = self.root / 'plan.json'
        tasks = [{'id': 't%d' % idx, 'status': 'pending', 'depends_on': [], 'write_scope': ['s%d' % idx]}
                 for idx in range(1, count + 1)]
        body = ready(dict(max_parallel=max_parallel, tasks=tasks, **extra), ('work', 'default', 'other'),
                     int(time.time()))
        document.write_text(json.dumps(body))
        return document

    def probed(self):
        return [path.name for path in (self.default, self.work, self.other)
                if (path / 'probe-record.json').exists()]

    def assert_fails_closed(self, *args, code=None):
        done = self.cli(*args)
        self.assertEqual(done.returncode, 2, done.stdout)
        self.assertTrue(done.stderr.startswith('worker_pool: error: '), done.stderr)
        if code:
            self.assertEqual(done.stderr.strip(), 'worker_pool: error: ' + code)
        self.assertEqual(done.stdout, '')
        self.assertNotIn(str(self.root), done.stderr)
        self.assertEqual(self.probed(), [])
        return done

    def test_discover_probe_reads_only_listed_labels_in_owner_order(self):
        self.write_config(self.CONFIG)
        report, done = self.run_json('discover', '--probe', '--configured', '--claude', str(self.claude))
        self.assertEqual([(row['label'], row['status'], row['allowed']) for row in report['profiles']],
                         [('work', 'logged_in', True), ('default', 'logged_in', True)])
        self.assertEqual(report['scope'], 'configured')
        self.assertEqual(report['max_parallel'], 2)
        self.assertIsNone(report['ignored'])
        self.assertEqual(report['counts']['candidate_directories'], 2)
        self.assertNotIn('.claude-other', done.stdout)
        self.assertEqual(sorted(self.probed()), ['.claude', '.claude-work'])

    def test_plan_keeps_owner_order_and_config_cap_wins_over_larger_wave(self):
        self.write_config(self.CONFIG)
        report, _ = self.run_json('plan', str(self.write_plan(max_parallel=8)), '--configured',
                                  '--claude', str(self.claude))
        self.assertEqual(report['max_parallel'], 2)
        self.assertEqual([(row['task'], row['profile']) for row in report['assignments']],
                         [('t1', 'work'), ('t2', 'default')])
        self.assertEqual(report['waiting'], [{'task': 't3', 'reason': 'capacity'}])
        self.assertNotIn('other', [row['label'] for row in report['profiles']])
        self.assertNotIn('.claude-other', self.probed())

    def test_lower_plan_cap_is_kept(self):
        self.write_config(self.CONFIG)
        report, _ = self.run_json('plan', str(self.write_plan(max_parallel=1)), '--configured',
                                  '--claude', str(self.claude))
        self.assertEqual(report['max_parallel'], 1)
        self.assertEqual([row['profile'] for row in report['assignments']], ['work'])

    def test_invalid_or_missing_config_fails_closed_before_any_probe(self):
        plan = str(self.write_plan())
        self.assert_fails_closed('plan', plan, '--configured', '--claude', str(self.claude),
                                 code='config-unavailable')
        self.assertFalse(self.config.exists())
        good = dict(self.CONFIG)
        bad = [
            'not json', '[]', '{"version": 1, "version": 1, "profiles": ["work"], "max_parallel": 1}',
            dict(good, extra=1), {'version': 1, 'profiles': ['work']},
            dict(good, version=2), dict(good, version=True), dict(good, version=1.0),
            dict(good, max_parallel=0), dict(good, max_parallel=17), dict(good, max_parallel=True),
            '{"version": 1, "profiles": ["work"], "max_parallel": NaN}',
            dict(good, max_parallel='2'), dict(good, profiles=[]), dict(good, profiles='work'),
            dict(good, profiles=['work', 'work']), dict(good, profiles=['Work']),
            dict(good, profiles=[['work']]), dict(good, profiles=[{'label': 'work'}]),
            dict(good, profiles=['work', 'missing']), dict(good, profiles=['../x']),
            dict(good, claude='/bin/sh'),
        ]
        for data in bad:
            with self.subTest(config=data):
                self.write_config(data)
                self.assert_fails_closed('plan', plan, '--configured', '--claude', str(self.claude))
                self.assert_fails_closed('discover', '--probe', '--configured', '--claude', str(self.claude))

    def test_unsafe_config_file_or_path_fails_closed(self):
        plan = str(self.write_plan())
        args = ('plan', plan, '--configured', '--claude', str(self.claude))
        self.write_config(self.CONFIG, mode=0o644)
        self.assert_fails_closed(*args, code='config-unsafe')
        self.write_config(self.CONFIG)
        os.chmod(self.config.parent, 0o777)
        self.assert_fails_closed(*args)
        os.chmod(self.config.parent, 0o700)
        real = self.root / 'real.json'
        real.write_text(json.dumps(self.CONFIG))
        real.chmod(0o600)
        self.config.unlink()
        self.config.symlink_to(real)
        self.assert_fails_closed(*args)
        shutil.rmtree(self.home / '.config')
        elsewhere = self.root / 'elsewhere'
        (elsewhere / 'sdlc').mkdir(parents=True, mode=0o700)
        shutil.copy2(real, elsewhere / 'sdlc' / 'claude-pool.json')
        (self.home / '.config').symlink_to(elsewhere)
        self.assert_fails_closed(*args)
        (self.home / '.config').unlink()
        self.write_config(self.CONFIG)
        os.link(self.config, self.root / 'hardlink.json')
        self.assert_fails_closed(*args)

    def test_configured_profile_directory_must_be_a_real_owned_directory(self):
        self.write_config(dict(self.CONFIG, profiles=['work', 'link']))
        (self.home / '.claude-link').symlink_to(self.work)
        self.assert_fails_closed('plan', str(self.write_plan()), '--configured', '--claude', str(self.claude),
                                 code='configured-profile-unavailable')

    def test_plan_shape_is_validated_before_config_or_probe(self):
        document = self.root / 'plan.json'
        document.write_text(json.dumps({'max_parallel': 1, 'tasks': [
            {'id': 'a', 'status': 'pending', 'depends_on': ['a'], 'write_scope': []}]}))
        self.assert_fails_closed('plan', str(document), '--configured', '--claude', str(self.claude),
                                 code='dependency-cycle')
        document.write_text(json.dumps({'max_parallel': 1, 'tasks': [],
                                        'holds': {'work': {'availability': []}}}))
        self.assert_fails_closed('plan', str(document), '--configured', '--claude', str(self.claude),
                                 code='invalid-hold')

    def test_configured_and_allow_are_exclusive_alternatives(self):
        self.write_config(self.CONFIG)
        plan = str(self.write_plan())
        self.assert_fails_closed('plan', plan, '--configured', '--allow', 'work', '--claude', str(self.claude),
                                 code='configured-excludes-allow')
        self.assert_fails_closed('discover', '--probe', '--configured', '--allow', 'work',
                                 '--claude', str(self.claude), code='configured-excludes-allow')
        self.assert_fails_closed('discover', '--configured', code='configured-needs-probe')

    def test_config_is_never_written(self):
        self.write_config(self.CONFIG)
        before = (self.config.read_bytes(), os.lstat(self.config))
        self.run_json('plan', str(self.write_plan()), '--configured', '--claude', str(self.claude))
        after = (self.config.read_bytes(), os.lstat(self.config))
        self.assertEqual(before[0], after[0])
        self.assertEqual((before[1].st_mode, before[1].st_mtime_ns, before[1].st_ino),
                         (after[1].st_mode, after[1].st_mtime_ns, after[1].st_ino))
        self.assertEqual(sorted(os.listdir(self.config.parent)), ['claude-pool.json'])

    def test_manual_discover_and_allow_remain_unchanged(self):
        self.write_config(self.CONFIG)
        report, _ = self.run_json('discover')
        self.assertEqual([row['label'] for row in report['profiles']], ['default', 'other', 'work'])
        self.assertEqual(report['scope'], 'discovered')
        report, _ = self.run_json('plan', str(self.write_plan(max_parallel=3)), '--claude', str(self.claude),
                                  '--allow', 'other', '--allow', 'work', '--allow', 'default')
        self.assertEqual([row['profile'] for row in report['assignments']], ['other', 'work', 'default'])


class IdentityTests(Home):
    """Aliases group by organization plus a matching account id or normalized email, and the
    grouping is transitive. The native CLI always returns orgId and email, often no accountUuid."""

    def probe_all(self, *labels):
        args = ['discover', '--probe', '--claude', str(self.claude)]
        for label in labels:
            args += ['--allow', label]
        report, done = self.run_json(*args)
        return {row['label']: row for row in report['profiles']}, report['counts'], done

    def test_same_org_and_email_with_and_without_account_id_is_one_subscription(self):
        self.profile('with', status(self.home / '.claude-with', user='user-1'))
        self.profile('without', status(self.home / '.claude-without', user=None))
        self.profile('blank', status(self.home / '.claude-blank', user='  ', email=' Person@Example.INVALID '))
        rows, counts, done = self.probe_all('with', 'without', 'blank')
        self.assertEqual({rows[label]['subscription'] for label in rows}, {'s1'})
        self.assertEqual(counts['distinct_subscriptions'], 1)
        self.assertNotIn(EMAIL, done.stdout + done.stderr)

    def test_email_only_answers_group_like_the_native_cli(self):
        self.profile('one', status(self.home / '.claude-one', user=None))
        self.profile('two', status(self.home / '.claude-two', user=None, email=EMAIL.upper()))
        self.profile('other', status(self.home / '.claude-other', user=None, email='other@example.invalid'))
        self.profile('elsewhere', status(self.home / '.claude-elsewhere', org='org-2', user=None))
        rows, counts, _ = self.probe_all('one', 'two', 'other', 'elsewhere')
        self.assertEqual([rows[label]['subscription'] for label in ('one', 'two', 'other', 'elsewhere')],
                         ['s1', 's1', 's2', 's3'])
        self.assertEqual(counts['distinct_subscriptions'], 3)

    def test_grouping_is_transitive_across_account_id_and_email(self):
        self.profile('a', status(self.home / '.claude-a', user='user-1', email='first@example.invalid'))
        self.profile('b', status(self.home / '.claude-b', user='user-1', email='second@example.invalid'))
        self.profile('c', status(self.home / '.claude-c', user=None, email='second@example.invalid'))
        rows, counts, _ = self.probe_all('c', 'a', 'b')
        self.assertEqual({rows[label]['subscription'] for label in rows}, {'s1'})
        self.assertEqual(counts['distinct_subscriptions'], 1)

    def test_conflicting_account_ids_for_one_email_are_dropped_not_counted(self):
        self.profile('a', status(self.home / '.claude-a', user='user-1'))
        self.profile('b', status(self.home / '.claude-b', user='user-2'))
        self.profile('c', status(self.home / '.claude-c', user=None))
        self.profile('d', status(self.home / '.claude-d', org='org-2'))
        rows, counts, _ = self.probe_all('a', 'b', 'c', 'd')
        for label in ('a', 'b', 'c'):
            self.assertEqual((rows[label]['status'], rows[label]['reason']), ('logged_in', 'identity_ambiguous'))
            self.assertNotIn('subscription', rows[label])
        self.assertEqual(rows['d']['subscription'], 's1')
        self.assertIsNone(counts['distinct_subscriptions'])
        self.assertEqual(counts['distinct_subscriptions_at_least'], 1)

    def test_blocking_one_label_blocks_its_email_alias(self):
        self.profile('a', status(self.home / '.claude-a', user='user-1'))
        self.profile('b', status(self.home / '.claude-b', user=None))
        document = self.root / 'plan.json'
        document.write_text(json.dumps(ready({'max_parallel': 2, 'blocked': ['a'], 'tasks': [
            {'id': 't1', 'status': 'pending', 'depends_on': [], 'write_scope': ['x']}]},
            ('a', 'b'), int(time.time()))))
        report, _ = self.run_json('plan', str(document), '--claude', str(self.claude), '--allow', 'b',
                                  '--allow', 'a')
        self.assertEqual(report['assignments'], [])
        self.assertEqual(report['waiting'], [{'task': 't1', 'reason': 'no_eligible_profile'}])
        self.assertEqual(report['counts']['distinct_subscriptions'], 1)


class RecoveryProbeTests(unittest.TestCase):
    """A subscription whose rate limit or cooldown deadline elapsed gets one probe task per
    wave across its aliases, and none while work is already active on it."""
    ONE, TWO, NOW = HoldMergeTests.ONE, HoldMergeTests.TWO, HoldMergeTests.NOW
    plan, limited = HoldMergeTests.plan, HoldMergeTests.limited

    def assignments(self, result):
        return [(row['task'], row['profile'], row['reason']) for row in result['assignments']]

    def test_elapsed_rate_limit_offers_one_probe_task(self):
        for holds in ({'a': self.limited(999)}, {'a2': self.limited(999)},
                      {'a': {'availability': 'cooldown', 'retry_at': 1}}):
            with self.subTest(holds=holds):
                result = self.plan(holds, count=3)
                self.assertEqual(self.assignments(result), [('t1', 'a', 'probe_unknown')])
                self.assertTrue(result['assignments'][0]['probe'])
                self.assertEqual(result['waiting'], [{'task': 't2', 'reason': 'probe_pending'},
                                                     {'task': 't3', 'reason': 'probe_pending'}])

    def test_no_probe_while_work_is_active_on_the_recovering_subscription(self):
        running = [{'id': 'r', 'status': 'running', 'profile': 'a2', 'depends_on': [], 'write_scope': ['r']}]
        for extra in ({'tasks': running}, {'active_load': {'a2': 1}}, {'active_load': {'a': 1}}):
            with self.subTest(extra=extra):
                result = self.plan({'a': self.limited(999)}, count=2, **extra)
                self.assertEqual(result['assignments'], [])
                self.assertEqual([row['reason'] for row in result['waiting']], ['probe_pending'] * 2)

    def test_other_subscriptions_keep_ordinary_distribution(self):
        result = self.plan({'a': self.limited(999)}, profiles=self.TWO, count=4)
        profiles = [row['profile'] for row in result['assignments']]
        self.assertEqual(profiles.count('a'), 1)
        self.assertEqual(profiles.count('b'), 3)
        self.assertEqual(result['waiting'], [])
        self.assertEqual([row['probe'] for row in result['assignments'] if row['profile'] == 'b'], [False] * 3)

    def test_subscription_without_expiry_is_not_limited(self):
        for holds in ({}, {'a': {'availability': 'unknown'}}, {'a': {'availability': 'available'}}):
            with self.subTest(holds=holds):
                result = self.plan(holds, count=3)
                self.assertEqual([row['profile'] for row in result['assignments']], ['a', 'a', 'a'])

    def test_probe_waiting_for_readiness_still_takes_the_probe_slot(self):
        result = self.plan({'a': self.limited(999)}, count=2, readiness={})
        self.assertEqual(result['assignments'], [])
        self.assertEqual([(row['task'], row['probe']) for row in result['pending_readiness']], [('t1', True)])
        self.assertEqual(result['waiting'], [{'task': 't2', 'reason': 'probe_pending'}])

    def recovery(self, holds, checked_at, now=1_800_000_000, **extra):
        """A wave at ``now`` whose only readiness record for label ``a`` was taken at ``checked_at``."""
        return self.plan(holds, now, readiness=evidence(['a'], ['t1', 't2'], checked_at), **extra)

    def test_readiness_older_than_the_elapsed_deadline_is_not_actionable(self):
        now, deadline, checked = 1_800_000_000, 1_799_999_940, 1_799_999_880
        for holds in ({'a': self.limited(deadline)}, {'a2': self.limited(deadline)},
                      {'a': {'availability': 'cooldown', 'retry_at': deadline}},
                      {'a': self.limited(checked - 60), 'a2': self.limited(deadline)},
                      {'a2': self.limited(checked - 60), 'a': self.limited(deadline)},
                      {'a': {'availability': 'unknown'}, 'a2': self.limited(deadline)}):
            with self.subTest(holds=holds):
                result = self.recovery(holds, checked, count=2)
                self.assertEqual(result['assignments'], [])
                self.assertEqual([(row['task'], row['profile'], row['readiness'], row['next'])
                                  for row in result['pending_readiness']][:1],
                                 [('t1', 'a', 'predates_hold', 'capability_check')])
                rows = {row['label']: row for row in result['profiles']}
                self.assertEqual((rows['a']['load'], rows['a2']['load']), (0, 0))

    def test_stale_recovery_record_keeps_one_provisional_probe_turn(self):
        deadline, checked = 1_799_999_940, 1_799_999_880
        result = self.recovery({'a': self.limited(deadline)}, checked, count=2)
        self.assertEqual([(row['task'], row['probe']) for row in result['pending_readiness']], [('t1', True)])
        self.assertEqual(result['waiting'], [{'task': 't2', 'reason': 'probe_pending'}])
        self.assertEqual(result['profiles'][0]['load'], 0)
        result = self.recovery({'a': self.limited(deadline)}, checked, count=2, max_parallel=1)
        self.assertEqual(result['assignments'], [])
        self.assertEqual([row['readiness'] for row in result['pending_readiness']], ['predates_hold'])
        self.assertEqual(result['waiting'], [{'task': 't2', 'reason': 'capacity'}])
        self.assertEqual([row['load'] for row in result['profiles']], [0, 0])
        result = self.recovery({'a': self.limited(deadline)}, checked, count=3, profiles=self.TWO, max_parallel=2)
        self.assertEqual(sorted((row['profile'], row['readiness']) for row in result['pending_readiness']),
                         [('a', 'predates_hold'), ('b', 'missing')])
        self.assertEqual(result['waiting'], [{'task': 't3', 'reason': 'capacity'}])
        self.assertEqual([row['load'] for row in result['profiles']], [0, 0, 0])

    def test_only_ready_evidence_counts_as_assigned_load(self):
        now, deadline, max_age = 1_800_000_000, 1_799_999_940, wp.READINESS_MAX_AGE
        holds = {'a': self.limited(deadline)}
        cases = (
            (evidence(['a'], ['t1'], now - max_age), 'predates_hold'),
            (evidence(['a'], ['t1'], now - max_age - 1), 'stale'),
            ({}, 'missing'),
            (evidence(['a'], ['t1'], now, reference=' '), 'blank'),
            (evidence(['a'], ['t1'], now + 1), 'future'),
            (evidence(['a'], ['other'], now), 'wrong_task'),
        )
        for readiness, state in cases:
            with self.subTest(state=state):
                result = self.plan(holds, now, count=2, max_parallel=1, readiness=readiness)
                self.assertEqual(result['assignments'], [])
                self.assertEqual([(row['task'], row['readiness'], row['probe'])
                                  for row in result['pending_readiness']], [('t1', state, True)])
                self.assertEqual(result['waiting'], [{'task': 't2', 'reason': 'capacity'}])
                self.assertEqual([row['load'] for row in result['profiles']], [0, 0])
        result = self.plan(holds, now, count=2, max_parallel=1, readiness=evidence(['a'], ['t1'], now))
        self.assertEqual(self.assignments(result), [('t1', 'a', 'probe_unknown')])
        self.assertEqual(result['waiting'], [{'task': 't2', 'reason': 'capacity'}])
        self.assertEqual([row['load'] for row in result['profiles']], [1, 0])

    def test_pending_entries_keep_balancing_without_reported_load(self):
        result = ReadinessTests().plan({}, count=3, max_parallel=2)
        self.assertEqual([row['readiness'] for row in result['pending_readiness']], ['missing', 'missing'])
        self.assertEqual(result['waiting'], [{'task': 't3', 'reason': 'capacity'}])
        self.assertEqual([row['load'] for row in result['profiles']], [0, 0])
        result = self.plan({}, 1_800_000_000, profiles=self.TWO, count=2, readiness={})
        self.assertEqual(sorted(row['profile'] for row in result['pending_readiness']), ['a', 'b'])
        self.assertEqual([row['load'] for row in result['profiles']], [0, 0, 0])

    def test_record_taken_at_or_after_the_elapsed_deadline_is_actionable(self):
        now, deadline = 1_800_000_000, 1_799_999_940
        for checked in (deadline, deadline + 1, now):
            with self.subTest(checked=checked):
                result = self.recovery({'a2': self.limited(deadline)}, checked, count=2)
                self.assertEqual(self.assignments(result), [('t1', 'a', 'probe_unknown')])
                self.assertEqual(result['assignments'][0]['readiness']['checked_at'], checked)
                self.assertEqual(result['pending_readiness'], [])
                self.assertEqual(result['waiting'], [{'task': 't2', 'reason': 'probe_pending'}])
                self.assertEqual(result['profiles'][0]['load'], 1)

    def test_running_wait_or_other_subscription_does_not_invalidate_readiness(self):
        now, checked = 1_800_000_000, 1_799_999_880
        result = self.recovery({'b': self.limited(now - 60)}, checked, profiles=self.TWO)
        self.assertEqual(self.assignments(result), [('t1', 'a', 'probe_unknown')])
        result = self.recovery({'a': {'availability': 'available'}}, checked)
        self.assertEqual(self.assignments(result), [('t1', 'a', 'observed_available')])


class ReadinessTests(unittest.TestCase):
    """An assignment is actionable only with fresh, task-bound readiness evidence for its label."""
    PROFILES = [{'label': 'a', 'directory': '/p/a', 'status': 'logged_in', 'subscription': 's1'},
                {'label': 'a2', 'directory': '/p/a2', 'status': 'logged_in', 'subscription': 's1'}]
    NOW = 1_800_000_000

    def plan(self, readiness, count=1, max_parallel=4):
        tasks = [{'id': 't%d' % idx, 'status': 'pending', 'depends_on': [], 'write_scope': ['s%d' % idx]}
                 for idx in range(1, count + 1)]
        document = {'tasks': tasks, 'max_parallel': max_parallel}
        if readiness is not None:
            document['readiness'] = readiness
        return wp.plan(document, self.PROFILES, self.NOW)

    def pending(self, result):
        return [(row['task'], row['profile'], row['readiness']) for row in result['pending_readiness']]

    def test_fresh_bound_evidence_makes_the_assignment_actionable(self):
        for age in (0, wp.READINESS_MAX_AGE):
            with self.subTest(age=age):
                result = self.plan(evidence(['a'], ['t1'], self.NOW - age))
                self.assertEqual([(row['task'], row['profile']) for row in result['assignments']], [('t1', 'a')])
                self.assertEqual(result['assignments'][0]['readiness'],
                                 {'method': 'capability_check', 'checked_at': self.NOW - age})
                self.assertEqual(result['pending_readiness'], [])

    def test_missing_stale_future_wrong_task_or_blank_evidence_is_not_actionable(self):
        cases = (
            (None, 'missing'), ({}, 'missing'),
            (evidence(['a2'], ['t1'], self.NOW), 'missing'),
            (evidence(['a'], ['t1'], self.NOW - wp.READINESS_MAX_AGE - 1), 'stale'),
            (evidence(['a'], ['t1'], self.NOW + 1), 'future'),
            (evidence(['a'], ['other'], self.NOW), 'wrong_task'),
            (evidence(['a'], [], self.NOW), 'wrong_task'),
            (evidence(['a'], ['t1'], self.NOW, reference=''), 'blank'),
            (evidence(['a'], ['t1'], self.NOW, observation=' \t'), 'blank'),
        )
        for readiness, reason in cases:
            with self.subTest(reason=reason, readiness=readiness):
                result = self.plan(readiness)
                self.assertEqual(result['assignments'], [])
                self.assertEqual(self.pending(result), [('t1', 'a', reason)])
                self.assertEqual(result['pending_readiness'][0]['directory'], '/p/a')
                self.assertEqual(result['pending_readiness'][0]['next'], 'capability_check')
                self.assertEqual(result['waiting'], [])

    def test_evidence_binds_each_task_separately(self):
        result = self.plan(evidence(['a'], ['t2'], self.NOW), count=2)
        self.assertEqual([row['task'] for row in result['assignments']], ['t2'])
        self.assertEqual(self.pending(result), [('t1', 'a', 'wrong_task')])

    def test_pending_assignments_take_capacity(self):
        result = self.plan(evidence(['a'], ['t2'], self.NOW), count=3, max_parallel=2)
        self.assertEqual([row['task'] for row in result['assignments']], ['t2'])
        self.assertEqual(self.pending(result), [('t1', 'a', 'wrong_task')])
        self.assertEqual(result['waiting'], [{'task': 't3', 'reason': 'capacity'}])

    def test_fallback_method_is_reported_as_fallback(self):
        result = self.plan(evidence(['a'], ['t1'], self.NOW, method='fallback'))
        self.assertEqual(result['assignments'][0]['readiness']['method'], 'fallback')

    def test_free_text_evidence_is_never_echoed(self):
        result = self.plan(evidence(['a'], ['t1'], self.NOW, reference='ref-' + SECRET, observation=SECRET))
        self.assertNotIn(SECRET, json.dumps(result))

    def test_malformed_evidence_is_rejected(self):
        good = evidence(['a'], ['t1'], self.NOW)['a']
        bad = ([], {'A': good}, {'a': []}, {'a': dict(good, extra=1)},
               {'a': {key: value for key, value in good.items() if key != 'tasks'}},
               {'a': dict(good, tasks='t1')}, {'a': dict(good, tasks=['bad id'])},
               {'a': dict(good, tasks=['t1'] * (wp.MAX_TASKS + 1))},
               {'a': dict(good, checked_at=True)}, {'a': dict(good, checked_at='1')},
               {'a': dict(good, checked_at=float('nan'))}, {'a': dict(good, checked_at=0)},
               {'a': dict(good, checked_at=10 ** 30)}, {'a': dict(good, reference=None)},
               {'a': dict(good, observation=1)}, {'a': dict(good, reference='x' * 257)},
               {'a': dict(good, observation='x' * 1025)}, {'a': dict(good, reference='a\0b')},
               {'a': dict(good, method='trust_me')},
               {'p%d' % idx: good for idx in range(wp.MAX_PROFILES + 1)})
        for readiness in bad:
            with self.subTest(readiness=readiness):
                with self.assertRaises(wp.PoolError) as caught:
                    self.plan(readiness)
                self.assertEqual(caught.exception.code, 'invalid-readiness')


class GuideExampleTests(unittest.TestCase):
    GUIDE = ROOT / '.claude' / 'skills' / 'delivery' / 'references' / 'worker-pool.md'
    PROFILES = [{'label': 'primary', 'directory': '/p/primary', 'status': 'logged_in', 'subscription': 's1'},
                {'label': 'work', 'directory': '/p/work', 'status': 'logged_in', 'subscription': 's2'}]
    NOW = 1_800_000_000

    def example(self):
        text = self.GUIDE.read_text()
        section = text[text.index('## The wave file'):]
        start = section.index('```json\n') + len('```json\n')
        return json.loads(section[start:section.index('\n```', start)])

    def test_wave_file_example_plans_as_documented(self):
        document = self.example()
        result = wp.plan(document, self.PROFILES, self.NOW, cap=2)
        self.assertEqual([(row['task'], row['profile']) for row in result['assignments']], [('ui', 'work')])
        self.assertEqual(result['waiting'], [{'task': 'docs', 'reason': 'capacity'},
                                             {'task': 'release', 'reason': 'dependencies'}])
        self.assertEqual([row['task'] for row in result['held']], ['load'])
        del document['readiness']
        result = wp.plan(document, self.PROFILES, self.NOW, cap=2)
        self.assertEqual(result['assignments'], [])
        self.assertEqual([(row['task'], row['readiness']) for row in result['pending_readiness']],
                         [('ui', 'missing')])


class ReadinessCliTests(Home):
    def test_cli_accepts_readiness_and_validates_it_before_any_probe(self):
        self.profile('work', status(self.home / '.claude-work'))
        document = self.root / 'plan.json'
        tasks = [{'id': 'one', 'status': 'pending', 'depends_on': [], 'write_scope': ['a']},
                 {'id': 'two', 'status': 'pending', 'depends_on': [], 'write_scope': ['b']}]
        document.write_text(json.dumps({'max_parallel': 2, 'tasks': tasks,
                                        'readiness': evidence(['work'], ['one'], int(time.time()))}))
        report, _ = self.run_json('plan', str(document), '--claude', str(self.claude), '--allow', 'work')
        self.assertEqual([row['task'] for row in report['assignments']], ['one'])
        self.assertEqual([(row['task'], row['readiness']) for row in report['pending_readiness']],
                         [('two', 'wrong_task')])
        (self.home / '.claude-work' / 'probe-record.json').unlink()
        document.write_text(json.dumps({'max_parallel': 2, 'tasks': tasks,
                                        'readiness': {'work': {'tasks': 'one'}}}))
        done = self.cli('plan', str(document), '--claude', str(self.claude), '--allow', 'work')
        self.assertEqual(done.stderr.strip(), 'worker_pool: error: invalid-readiness')
        self.assertFalse((self.home / '.claude-work' / 'probe-record.json').exists())


if __name__ == '__main__':
    unittest.main()
