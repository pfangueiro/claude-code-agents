"""Owner opt-in model enforcement in the persistent controller engine.

The acceptance scenarios drive the real operator CLI, engine and SQLite ledger over disposable
Git repositories, with a private temporary HOME that holds a synthetic version 2 owner policy.
The provider is a shim over the synthetic native CLI that names a configured and a served model.
The engine cases run the real engine methods with inert process and ledger seams. No provider,
account, network or real configuration is used, and no model name is ranked.
"""
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import test_controller_engine as harness
    import test_controller_unsettled as inert
    import test_model_routing as fixtures
finally:
    sys.path.pop(0)

MODEL, OTHER = fixtures.MODEL_A, fixtures.MODEL_B
UNRESOLVED = 'model_attempt_unresolved'
REFUSED = 'model_selection_refused'
DRIFT = 'model_selection_drift'
UNVERIFIED = 'model_identity_unverified'
# The synthetic CLI with model metadata: `configured` replaces the init model and `served` names
# the author of the assistant message (null emits no assistant message at all).
SHIM = '''import importlib.util, json, os, sys
spec = importlib.util.spec_from_file_location('fake_native_cli', sys.argv[1])
fake = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fake)
home, args = sys.argv[2], sys.argv[3:]
with open(os.path.join(home, 'behavior.json')) as handle:
    behavior = json.load(handle)
asked = args[args.index('--model') + 1] if '--model' in args else 'fixture-default-1'
emit, finish = fake.Stream._emit, fake.Stream.finish

def emit_named(self, event):
    if event.get('subtype') == 'init':
        event = dict(event, model=behavior.get('configured', asked))
    emit(self, event)

def finish_named(self, text, ok=True, **rest):
    self.start()
    served = behavior.get('served', asked)
    if served is not None:
        emit(self, {'type': 'assistant', 'session_id': self.session, 'message': {
            'role': 'assistant', 'model': served, 'content': [{'type': 'text', 'text': 'working'}]}})
    finish(self, text, ok, **rest)

fake.Stream._emit, fake.Stream.finish = emit_named, finish_named
sys.exit(fake.main(['--fake-provider', 'claude', '--fake-home', home, *args]))
'''


class OwnerOptIn(harness.ControllerHarness):
    """The whole path from an owner policy to an accepted or held task."""

    RECIPES = {'A': {'alpha.py': harness.ALPHA}, 'B': {'beta.py': harness.BETA},
               'A2': {'alpha.py': harness.ALPHA}}

    def start_plan(self, tasks=None, **behavior):
        self.routing = fixtures.load_module()
        self.entry = self.profile('solo', 'claude', {'recipes': self.RECIPES, **behavior})
        shim = self.root / 'bin' / 'model-shim.py'
        shim.write_text(SHIM)
        Path(self.entry['executable']).write_text('#!/bin/sh\nexec ' + ' '.join(shlex.quote(part) for part in (
            sys.executable, '-I', '-B', str(shim), str(harness.FAKE_CLI), self.entry['config_dir'])) + ' "$@"\n')
        self.setup_controller({'alpha': self.check_argv('module', 'alpha', '2'),
                               'beta': self.check_argv('module', 'beta', '3')})
        self.submit('single', tasks or [harness.task('A', ['alpha.py'], ['alpha'])])

    def owner_policy(self, *, proof='request', effort='high', active=True):
        home = self.root / 'home'
        policy = {'version': 2, 'active': active,
                  'activation': {'machine_sha256': self.routing.status(home=home)['machine_sha256'],
                                 'by': 'owner', 'at': fixtures.stamp(-900)},
                  'evidence_max_age_seconds': 3600, 'evaluation_max_age_seconds': 30 * 86400,
                  'candidates': {'only': fixtures.candidate_fixture(
                      self.root / 'owner', 'only', MODEL, effort=effort, proof=proof)},
                  'routes': {'claude': {'implement': {'critical': ['only']}}},
                  'controller': {'enforce': [{'provider': 'claude', 'role': 'implement', 'risk': None,
                                              'capabilities': [fixtures.TAG]}]}}
        return fixtures.write_private(home / '.config' / 'sdlc' / 'model-policy.json', policy)

    def owner_evidence(self, cwd=None):
        """What the owner records for the task worktree the controller already created, or
        for ``cwd`` (the repository checkout, before any worktree exists)."""
        home = self.root / 'home'
        cwd = str(cwd or self.ledger(lambda ledger: ledger.task('A'))['binding']['workspace']['path'])
        scope = {'provider': 'claude', 'profile_id': 'solo', 'config_dir': self.entry['config_dir'],
                 'executable': self.entry['executable'], 'cwd': cwd}
        with mock.patch.dict(os.environ, self.env, clear=True):
            evidence = fixtures.evidence_fixture(self.routing, home, scope)
        fixtures.write_private(self.routing.evidence_path('claude', 'solo', home=home), evidence)

    def ready_to_launch(self, *, proof='request', effort='high', **behavior):
        """Policy active and evidence recorded, after one refused run that created the worktree."""
        self.start_plan(**behavior)
        self.owner_policy(proof=proof, effort=effort)
        done = self.run_once()
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn(f'task A held for the owner ({REFUSED})', done.stderr)
        self.assertIn('capabilities-missing', done.stderr)
        self.assertEqual(self.attempts(), [], 'a refused selection burned an attempt')
        self.assertEqual(self.sessions(), [])
        self.owner_evidence()

    def attempts(self, role='implement'):
        return [row for row in self.status()['status']['attempts'] if row['role'] == role]

    def sessions(self, role='implement'):
        return [row for row in self.events('start') if row['role'] == role]

    def commits(self):
        return [row for row in self.status()['status']['effects'] if row['kind'] == 'task.commit']

    def assert_not_repeated(self, sessions=1):
        """A later run holds the task and starts nothing, also once the policy is inactive."""
        for active in (True, False):
            self.owner_policy(active=active)
            again = self.run_once()
            self.assertEqual(again.returncode, 2, again.stderr)
            self.assertIn(f'task A held for the owner ({UNRESOLVED})', again.stderr)
            self.assertEqual((len(self.sessions()), len(self.attempts())), (sessions, 1))

    def test_refusal_then_bound_launch_then_acceptance(self):
        self.ready_to_launch()
        done = self.run_once()
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        (session,), (row,) = self.sessions(), self.attempts()
        self.assertEqual(session['argv'][-4:], ['--model', MODEL, '--effort', 'high'])
        self.assertTrue(self.sessions('review'))
        for review in self.sessions('review'):
            self.assertNotIn('--model', review['argv'], 'a role without an opt-in was bound')
        binding = row['launch']['model_binding']
        self.assertEqual((binding['model'], binding['effort'], binding['proof']), (MODEL, 'high', 'request'))
        attempt = Path(row['launch']['locator'])
        selection = json.loads((attempt / 'model-selection.json').read_text())
        self.assertEqual(selection['binding'], binding)
        checked = json.loads((attempt / 'model-verification.json').read_text())
        self.assertEqual((checked['outcome'], checked['claim']), ('PASS', 'requested'))
        self.assertEqual(checked['selection_sha256'], binding['selection_sha256'])
        self.assertTrue(all('model_binding' not in item['launch'] for item in self.attempts('review')))

    def test_another_served_model_is_held_before_any_commit(self):
        self.ready_to_launch(served=OTHER)
        done = self.run_once()
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn('observed-model-mismatch', done.stderr)
        self.assertEqual(self.commits(), [])
        self.assertEqual(self.sessions('review'), [])
        self.assertNotEqual(self.attempts()[0]['outcome'], 'success')
        self.assert_not_repeated()

    def test_configured_model_alone_never_proves_a_served_requirement(self):
        self.ready_to_launch(proof='served', effort=None, served=None)
        done = self.run_once()
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn('observed-model-unknown', done.stderr)
        self.assertEqual(self.commits(), [])
        self.assert_not_repeated()

    def test_observed_served_model_is_accepted(self):
        self.ready_to_launch(proof='served', effort=None)
        done = self.run_once()
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        checked = json.loads((Path(self.attempts()[0]['launch']['locator'])
                              / 'model-verification.json').read_text())
        self.assertEqual((checked['claim'], checked['observed_model']), ('served', MODEL))

    def test_invalid_policy_holds_and_an_inactive_one_inherits(self):
        self.start_plan()
        path = self.owner_policy()
        fixtures.write_private(path, b'{"version": 2}')
        done = self.run_once()
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn('policy-invalid', done.stderr)
        self.assertEqual(self.attempts(), [])
        self.owner_policy(active=False)
        done = self.run_once()
        self.assertEqual(done.returncode, 0, done.stderr[-3000:])
        self.assertNotIn('--model', self.sessions()[0]['argv'])
        self.assertNotIn('model_binding', self.attempts()[0]['launch'])

    def held_worker(self):
        self.ready_to_launch(hold={'tasks': ['A'], 'once': True, 'timeout': 300})
        proc = self.start_run()
        return proc, self.wait_for(lambda: self.ready('solo', 'A'), 180, 'the implementer to start', proc)

    def test_lost_attempt_is_not_launched_again_after_a_crash(self):
        proc, worker = self.held_worker()
        os.killpg(proc.pid, signal.SIGKILL)  # the test's own unreaped run
        proc.wait(timeout=30)
        self.crash_worker('solo', worker)
        self.wait_for(lambda: self.worker_state(worker) == 'gone', 30, 'the worker to terminate itself')
        self.expect_cli(0, 'recover', timeout=harness.PASS_TIMEOUT)
        self.assertEqual(self.attempts()[0]['state'], 'finished')
        self.assert_not_repeated()

    def test_stop_settles_the_attempt_and_resume_does_not_repeat_it(self):
        proc, _worker = self.held_worker()
        self.cli('stop', timeout=harness.PASS_TIMEOUT)
        proc.wait(timeout=120)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual((self.attempts()[0]['outcome'], self.attempts()[0]['reason']), ('cancelled', 'stop'))
        self.assertEqual(self.status()['status']['control'], 'stopped')
        self.expect_cli(0, 'resume')
        self.assert_not_repeated()
        self.documented_exit_in_an_unchanged_context()

    def documented_exit_in_an_unchanged_context(self):
        """Reconcile and readmit give no exit while nothing changed. A new plan with new ids does."""
        self.owner_policy()
        held = self.run_once()
        for words in ('plan_current', 'new plan id and new task ids', 'not overridden'):
            self.assertIn(words, held.stderr)
        self.assertNotIn('until the owner readmits', held.stderr)
        epoch = self.status()['status']['epoch']
        self.expect_cli(0, 'stop')
        self.cli('reconcile', '--actor', 'fixture-owner')
        refused = self.cli('readmit', '--plan-id', 'single', '--authority',
                           str(self.root / 'authority-single.json'), '--actor', 'fixture-owner')
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn('plan_current', refused.stderr)
        self.assertEqual(self.status()['status']['epoch'], epoch, 'an unchanged context gained an epoch')
        self.expect_cli(0, 'resume')
        self.owner_evidence(self.repo)  # stable evidence: the new worktree does not exist yet
        self.submit('again', [harness.task('A2', ['alpha.py'], ['alpha'])])
        self.run_once()
        bound = [row for row in self.sessions() if '--model' in row['argv']]
        self.assertEqual(len(bound), 2, 'the new plan did not launch under the owner policy')
        by_task = {row['task_id']: row for row in self.attempts()}
        self.assertEqual(by_task['A2']['outcome'], 'success')
        self.assertEqual(len([row for row in self.attempts() if row['task_id'] == 'A']), 1,
                         'the held task was launched again')

    def test_repository_evidence_covers_every_worktree_of_one_profile(self):
        self.start_plan([harness.task('A', ['alpha.py'], ['alpha']), harness.task('B', ['beta.py'], ['beta'])])
        self.owner_policy()
        self.owner_evidence(self.repo)  # recorded once, before any worktree exists
        codes = [self.run_once().returncode for _ in range(2)]
        self.assertEqual(codes[-1], 0, self.run_log[-1]['stderr'])
        self.assertNotIn(REFUSED, ''.join(row['stderr'] for row in self.run_log))
        rows = self.attempts()
        self.assertEqual(sorted(row['task_id'] for row in rows), ['A', 'B'])
        paths = {self.ledger(lambda ledger, name=name: ledger.task(name))['binding']['workspace']['path']
                 for name in ('A', 'B')}
        self.assertEqual(len(paths), 2)
        bindings = [row['launch']['model_binding'] for row in rows]
        self.assertEqual({binding['model'] for binding in bindings}, {MODEL})
        self.assertEqual(len({binding['capabilities_sha256'] for binding in bindings}), 1)
        self.assertEqual(len({binding['request_sha256'] for binding in bindings}), 2)

    def test_worktree_settings_that_differ_from_the_repository_start_nothing(self):
        """The base policy guard already holds stray worktree settings before the model layer.
        StableRepositoryEvidence covers the scope refusal itself."""
        self.start_plan()
        self.owner_policy()
        refused = self.run_once()
        self.assertEqual(refused.returncode, 2)  # the refused run that creates the worktree
        self.assertIn(f'the repository checkout {self.repo}', refused.stderr)
        tree = Path(self.ledger(lambda ledger: ledger.task('A'))['binding']['workspace']['path'])
        (tree / '.claude').mkdir(exist_ok=True)
        (tree / '.claude' / 'settings.local.json').write_text('{"model": "other"}')
        self.owner_evidence(self.repo)
        done = self.run_once()
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertNotIn('owner model policy selects', done.stderr)
        self.assertEqual((self.attempts(), self.sessions()), ([], []))


engine = inert.engine
BINDING = {'model': MODEL, 'effort': 'high', 'proof': 'request',
           **{key: digit * 64 for key, digit in (('policy_sha256', 'a'), ('request_sha256', 'b'),
                                                ('capabilities_sha256', 'c'), ('selection_sha256', 'd'))}}
SEEN = {'observed_model': MODEL, 'observed_effort': None, 'executed_models': [MODEL],
        'configured_model': MODEL, 'rerouted': False, 'reasons': []}


class LaunchLedger(inert.InertLedger):
    epoch = 2

    def __init__(self, attempts=(), effects=(), release_error=None):
        super().__init__(attempts, effects=effects)
        self.release_error = release_error

    def claim(self, task_id, profile_id, role):
        self.calls.append(('claim', task_id, profile_id, role))
        self.attempts[7] = {**inert.attempt_row(7, role, None, state='reserved', released=False), 'epoch': 2}
        return {'id': 7}

    def record_launch(self, attempt_id, identity):
        self.calls.append(('launch', attempt_id))
        self.attempts[attempt_id].update(state='launched', launch=identity)

    def authorize_release(self, attempt_id):
        self.calls.append(('release', attempt_id))
        if self.release_error:
            raise engine.LedgerError(self.release_error)
        self.attempts[attempt_id]['released_at'] = 'now'

    def status(self):
        return {**super().status(), 'attempts': [dict(row) for row in self.attempts.values()]}

    def names(self):
        return [call[0] for call in self.calls]


class EngineSeams(unittest.TestCase):
    def setUp(self):
        self.root = Path(os.path.realpath(tempfile.mkdtemp(prefix='ctl-models-')))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.locator = str(self.root / 'n7')
        os.mkdir(self.locator, 0o700)
        self.said = []
        self.patch(engine, '_say', self.said.append)

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def engine_for(self, ledger):
        eng = engine.Engine.__new__(engine.Engine)
        eng.ledger, eng.holds, eng.task_holds, eng.said, eng.jobs = ledger, {}, {}, set(), {}
        eng.dirs, eng.limits = {'attempts': str(self.root)}, {'attempt_seconds': 60}
        eng.dirs[engine.WORKSPACE_DIR] = str(self.root.parent)
        eng.repo, eng.common = '/stable/repo', str(self.root / 'common')
        eng.queries = SimpleNamespace(text=mock.Mock(return_value=eng.common))
        eng.stop_event = threading.Event()
        eng.pool = SimpleNamespace(submit=mock.Mock(return_value='future'))
        return eng

    def launch(self, ledger, plans):
        """Run _launch_native with scripted controller plans and a held synthetic bootstrap."""
        self.pending = mock.Mock(identity={'pid': 4000})
        self.invocations = []
        self.planned = self.patch(engine.models.routing, 'controller_plan', mock.Mock(side_effect=plans))

        def create(_root, invocation, **_options):
            self.invocations.append(invocation)
            return Path(self.locator)
        self.patch(engine.providers, 'create_attempt', create)
        self.patch(engine.providers, 'spawn', lambda _path: self.pending)
        self.patch(engine, 'assignment', lambda _envelope, _sections: 'work')
        eng = self.engine_for(ledger)
        profile = {'id': 'solo', 'provider': 'claude', 'executable': '/bin/client', 'config_dir': None}
        view = {'id': 'T', 'result': None,
                'binding': {'execution_base': inert.BASE, 'workspace': {'path': str(self.root)}}}
        eng._launch_native({'id': 'P'}, view, 'implement', profile, lambda _id: ({}, [], str(self.root), {}))
        return eng

    @staticmethod
    def ready(**changes):
        return {'decision': 'PLAN_READY', 'reasons': [], 'considered': [], 'binding': {**BINDING, **changes}}

    INHERIT = {'decision': 'INHERIT', 'reasons': ['policy-missing'], 'considered': []}
    DENIED = {'decision': 'INCOMPLETE', 'reasons': ['no-eligible-candidate'],
              'considered': [{'candidate': 'only', 'eligible': False, 'reasons': ['candidate-revoked']}]}

    def test_stable_selection_is_bound_and_released(self):
        ledger = LaunchLedger()
        self.launch(ledger, [self.ready(), self.ready(selection_sha256='e' * 64)])
        self.assertEqual(ledger.names(), ['claim', 'launch', 'release'])
        self.pending.release.assert_called_once_with()
        self.assertEqual(dict(self.invocations[0].model_binding), BINDING)

    def test_selection_and_release_name_the_engine_repository_and_the_worktree(self):
        eng = self.launch(LaunchLedger(), [self.ready(), self.ready()])
        self.assertEqual(self.planned.call_count, 2, 'the plan was not recomputed before release')
        for call in self.planned.call_args_list:
            self.assertEqual((call.kwargs['repo'], call.kwargs['cwd']), ('/stable/repo', str(self.root)))
        eng.queries.text.assert_called_with(str(self.root), 'rev-parse', '--path-format=absolute',
                                            '--git-common-dir')

    def test_only_a_managed_worktree_of_this_repository_gets_the_stable_scope(self):
        eng = self.engine_for(LaunchLedger())
        tree = str(self.root)
        self.assertEqual(eng._model_repo(tree), '/stable/repo')
        link = self.root.parent / f'{self.root.name}-link'
        link.symlink_to(self.root)
        self.addCleanup(link.unlink)
        self.assertIsNone(eng._model_repo(str(link)), 'a symlinked worktree was trusted')
        self.assertIsNone(eng._model_repo(str(self.root.parent)), 'the workspace root itself was trusted')
        eng.dirs[engine.WORKSPACE_DIR] = self.locator
        self.assertIsNone(eng._model_repo(tree), 'a directory outside the managed workspaces was trusted')
        eng.dirs[engine.WORKSPACE_DIR] = str(self.root.parent)
        for answer in (str(self.root / 'other-common'), '', engine.EngineError('query_failed')):
            eng.queries.text = mock.Mock(side_effect=[answer])
            self.assertIsNone(eng._model_repo(tree), 'a worktree of another repository was trusted')

    def test_refusal_names_where_evidence_is_read(self):
        self.launch(LaunchLedger(), [self.DENIED])
        self.assertIn('the repository checkout /stable/repo', ' '.join(self.said))
        self.said.clear()
        self.patch(engine.Engine, '_model_repo', lambda _self, _path: None)
        self.launch(LaunchLedger(), [self.DENIED])
        self.assertNotIn('/stable/repo', ' '.join(self.said))
        self.assertIsNone(self.planned.call_args.kwargs['repo'])

    def test_refusal_reaches_no_claim_and_names_candidate_reasons(self):
        ledger = LaunchLedger()
        eng = self.launch(ledger, [self.DENIED])
        self.assertEqual((ledger.calls, self.invocations), ([], []))
        self.assertEqual(eng.task_holds, {'T': REFUSED})
        self.assertIn('candidate-revoked', ' '.join(self.said))

    def test_drift_between_spawn_and_release_aborts_the_held_bootstrap(self):
        for label, plans in (('policy', [self.ready(), self.ready(policy_sha256='f' * 64)]),
                             ('revoked', [self.ready(), self.DENIED]),
                             ('opted in meanwhile', [self.INHERIT, self.ready()]),
                             ('invalid meanwhile', [self.INHERIT, self.DENIED])):
            with self.subTest(label):
                shutil.rmtree(self.locator)
                os.mkdir(self.locator, 0o700)
                ledger = LaunchLedger()
                eng = self.launch(ledger, plans)
                self.assertNotIn('release', ledger.names())
                self.pending.abort.assert_called_once_with()
                self.pending.release.assert_not_called()
                self.assertEqual(ledger.calls[-1][:4], ('finish', 7, 'cancelled', True))
                self.assertEqual(eng.task_holds, {'T': DRIFT})

    def test_stop_at_release_still_wins_for_a_bound_launch(self):
        ledger = LaunchLedger(release_error='control_stopped')
        self.launch(ledger, [self.ready(), self.ready()])
        self.pending.abort.assert_called_once_with()
        self.pending.release.assert_not_called()
        self.assertEqual(ledger.calls[-1], ('finish', 7, 'cancelled', True, 'operator', 'stop', None))

    def test_inherited_launch_carries_no_binding(self):
        ledger = LaunchLedger()
        self.launch(ledger, [self.INHERIT, self.INHERIT])
        self.assertIsNone(self.invocations[0].model_binding)
        self.assertNotIn('model_binding', ledger.attempts[7]['launch'])
        self.assertEqual(os.listdir(self.locator), [])

    # ---- identity and repetition --------------------------------------------------------

    def strict_row(self, **changes):
        row = inert.attempt_row(7, 'implement', self.locator)
        row['launch']['model_binding'] = dict(BINDING)
        return {**row, 'epoch': 2, 'outcome': None, 'reason': None, **changes}

    def observe(self, binding=BINDING, **changes):
        self.patch(engine.providers, 'read_model_binding', lambda _attempt: binding)
        self.patch(engine.providers, 'model_observation', lambda _attempt: {**SEEN, **changes})

    def test_every_contradiction_or_gap_blocks_and_a_clean_run_passes(self):
        cases = (({}, 'PASS', []),
                 ({'executed_models': [], 'observed_model': None}, 'PASS', []),
                 ({'configured_model': OTHER}, 'FAIL', ['configured-model-mismatch']),
                 ({'executed_models': [MODEL, OTHER], 'observed_model': None}, 'FAIL',
                  ['observed-model-mismatch']),
                 ({'observed_effort': 'low'}, 'FAIL', ['observed-effort-mismatch']),
                 ({'reasons': ['observed-model-usage-differs']}, 'INCOMPLETE',
                  ['observed-model-usage-differs']))
        for changes, outcome, reasons in cases:
            with self.subTest(changes=changes):
                self.observe(**changes)
                checked = engine.models.verify(self.strict_row()['launch'])
                self.assertEqual((checked['outcome'], checked['reasons']), (outcome, reasons))

    def test_altered_or_unreadable_binding_is_never_accepted(self):
        self.observe(binding={**BINDING, 'model': OTHER})
        self.assertEqual(engine.models.verify(self.strict_row()['launch'])['outcome'], 'FAIL')
        self.observe(binding=None)
        self.assertEqual(engine.models.verify(self.strict_row()['launch'])['outcome'], 'FAIL')
        self.patch(engine.providers, 'read_model_binding',
                   mock.Mock(side_effect=engine.providers.ProviderError('association-missing')))
        self.assertEqual(engine.models.verify(self.strict_row()['launch'])['outcome'], 'INCOMPLETE')

    def test_recovered_commit_needs_the_verified_identity(self):
        commit = {'id': 3, 'kind': 'task.commit', 'state': 'done', 'spec': {'attempt': 7},
                  'result': {'result_sha': inert.RESULT}}
        self.patch(engine, '_lifecycle_gap', lambda _kind, _locator: None)
        self.patch(engine.providers, 'assess', lambda _locator: SimpleNamespace(category='success'))
        for changes, closed in (({}, 'success'), ({'configured_model': OTHER}, 'failure')):
            with self.subTest(closed):
                self.observe(**changes)
                ledger = LaunchLedger([self.strict_row()], [commit])
                self.engine_for(ledger)._close_recovered(ledger.attempts[7], 'native', self.locator)
                self.assertEqual(ledger.calls[-1][2], closed)

    def test_only_a_proven_or_never_released_attempt_may_be_repeated(self):
        finished = {'state': 'finished', 'outcome': 'failure'}
        view = {'id': 'T'}
        cases = (('lost with a clean stream', {**finished, 'reason': 'lost'}, {}, True),
                 ('unproven identity', {**finished, 'reason': 'timeout'}, {'reasons': ['x']}, True),
                 ('proven identity', {**finished, 'reason': 'no_result'}, {}, False),
                 ('never released', {**finished, 'reason': 'interrupted', 'released_at': None},
                  {'reasons': ['x']}, False),
                 ('earlier context', {**finished, 'reason': 'lost', 'epoch': 1}, {}, False),
                 ('accepted', {'state': 'finished', 'outcome': 'success'}, {}, False),
                 ('inherited', {**finished, 'reason': 'lost', 'launch': {'pid': 1, 'locator': 'x'}}, {}, False))
        for label, row, seen, held in cases:
            with self.subTest(label):
                self.observe(**seen)
                eng = self.engine_for(LaunchLedger([self.strict_row(**row)]))
                self.assertEqual(eng._model_repeat_held(view, 'implement'), held)
                self.assertFalse(eng._model_repeat_held(view, 'review'))
                self.assertEqual(eng.task_holds, {'T': UNRESOLVED} if held else {})
        said = ' '.join(self.said)
        for words in ('plan_current', 'new plan id and new task ids', 'not overridden', 'never after a change'):
            self.assertIn(words, said)
        self.assertNotIn('until the owner readmits', said)

    def test_mismatch_stops_before_either_acceptance_path(self):
        self.patch(engine, '_lifecycle_gap', lambda _kind, _locator: None)
        for role in ('implement', 'review'):
            with self.subTest(role):
                self.observe(executed_models=[OTHER], observed_model=OTHER)
                ledger = LaunchLedger([self.strict_row(role=role)])
                eng = self.engine_for(ledger)
                eng._accept_implementation = eng._accept_review = mock.Mock()
                job = engine.Job(role, 7, 'T', 'P', inert.PROFILE, self.locator, {'model_binding': dict(BINDING)})
                eng._complete_native(job, inert.native_result(inert.outcome()))
                eng._accept_implementation.assert_not_called()
                self.assertEqual(ledger.calls[-1], ('finish', 7, 'failure', True, 'execution', 'unknown', None))
                self.assertEqual(eng.task_holds, {'T': UNVERIFIED})


if __name__ == '__main__':
    unittest.main()
