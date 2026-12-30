"""Executable tests for strict v2 model routing (delivery scripts/model_routing.py).

Disposable HOME and files only. No provider, network, account, controller or real
configuration is used. Model names are neutral placeholders and nothing ranks them by name.
Evaluation artifacts are hand-written fixtures for decision testing, not efficacy evidence.

Set MODEL_ROUTING_SCRIPT to test a staged copy that sits beside its sibling scripts. By
default the repository source is used.

Other suites can reuse controller_fixture() for a disposable opted-in controller profile.
"""
from __future__ import annotations

import contextlib
import datetime as dt
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPT = Path(os.environ.get('MODEL_ROUTING_SCRIPT')
              or REPO / '.claude/skills/delivery/scripts/model_routing.py')
EXAMPLE = SCRIPT.parent.parent / 'references' / 'model-routing.example.json'
EVAL_SCHEMA = 'verified-handoff/agent-eval-result/v2'
GIT_SHA = 'a' * 40
MODEL_A, MODEL_B = 'vendor-model-a-2026-01', 'vendor-model-b-2026-01'
HEX64 = re.compile(r'[0-9a-f]{64}')
BINDING_KEYS = {'model', 'effort', 'policy_sha256', 'request_sha256', 'capabilities_sha256',
                'selection_sha256', 'proof'}
SCOPE_COMPONENTS = {'machine_sha256', 'profile_sha256', 'executable_path_sha256',
                    'executable_sha256', 'install_sha256', 'settings_sha256',
                    'workspace_sha256', 'environment_sha256'}
ACCOUNT = 'acct-main'
TAG = 'tools'
CONTROLLER = 'delivery-controller'
EFFORT_LEVEL = 'CLAUDE_CODE_EFFORT_LEVEL'
FORCE_FLAG = 'CLAUDE_CODE_SUBAGENT_MODEL_FORCE'
SUBAGENT_MODEL = 'CLAUDE_CODE_SUBAGENT_MODEL'
CLAUDE_SURFACES = ('claude-cli', 'claude-agent', CONTROLLER)


def stamp(offset_seconds: float = 0) -> str:
    moment = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=offset_seconds)
    return moment.strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def load_module():
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location('model_routing_under_test', SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


def load_providers():
    """The provider adapter beside the module under test, loaded by exact path."""
    path = SCRIPT.parent / 'controller_providers.py'
    name = 'model_routing_test_providers'
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # its dataclasses resolve their own module during execution
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(name, None)
    return module


def private_dir(path: Path) -> Path:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)
    return path


def write_private(path: Path, data) -> Path:
    private_dir(path.parent)
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    if path.exists():
        path.unlink()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, 'wb') as handle:
        handle.write(raw)
    return path


def evaluation_fixture(work: Path, name, model, *, role='implement', effort='high', age=3600,
                       risk='critical', claims=None) -> dict:
    """A hand-written artifact and its policy entry. ``claims`` adds explicit statements."""
    raw = json.dumps({'schema': EVAL_SCHEMA, 'outcome': 'PASS', 'reasons': [], 'results': [
        {'arm': arm, 'task': 'feature-clamp', 'outcome': 'PASS', 'observed_model': model}
        for arm in ('baseline', 'candidate')], **(claims or {})}).encode()
    path = private_dir(work / 'evaluations' / name) / 'result.json'
    path.write_bytes(raw)
    return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(),
            'suite': 'delivery-core', 'role': role, 'risk': risk, 'effort': effort,
            'evaluated_at': stamp(-age)}


def candidate_fixture(work: Path, name, model, *, provider='claude', effort='high',
                      proof='served', status='approved', role='implement', age=3600,
                      risk='critical', tags=(TAG,), claims=None) -> dict:
    return {'provider': provider, 'model': model, 'effort': effort, 'proof': proof,
            'capabilities': list(tags), 'status': status,
            'evaluation': evaluation_fixture(work, name, model, role=role, effort=effort,
                                             age=age, risk=risk, claims=claims),
            'approval': ({'by': 'owner', 'at': stamp(-1800), 'cost_reviewed': True,
                          'account_ref': ACCOUNT} if status != 'candidate' else None)}


def evidence_fixture(routing, home, scope_args: dict, **changes) -> dict:
    """Capability evidence of the controller surface for the profile in ``scope_args``."""
    scope = routing.scope(home=home, **scope_args)
    assert scope['state'] == 'ok', scope
    models = {name: {'available': True, 'resolves_to': name, 'efforts': ['high']}
              for name in (MODEL_A, MODEL_B)}
    evidence = {'version': 2, 'provider': scope_args['provider'],
                'profile_id': scope_args['profile_id'], 'surface': CONTROLLER,
                'observed_at': stamp(-60), 'observed_by': 'owner', 'client_version': '9.9.9',
                'scope_sha256': scope['scope_sha256'],
                'executable_sha256': scope['components']['executable_sha256'],
                'account_ref': ACCOUNT, 'account': 'owner-confirmed',
                'billing': 'owner-confirmed', 'model_control': 'per-invocation',
                'effort_control': 'per-invocation', 'models': models}
    evidence.update(changes)
    return evidence


def controller_fixture(routing, root: Path, *, provider='claude', role='implement',
                       model=MODEL_A, effort=None, proof='request',
                       profile_id='profile-one') -> dict:
    """A disposable owner home with one opted-in controller pair, for reuse by other suites.

    Returns {'home', 'dispatch', 'policy_path', 'evidence_path', 'executable', 'cwd'}.
    ``dispatch`` holds the keyword arguments of controller_plan, controller_recheck and
    controller_verify apart from ``home``. Nothing outside ``root`` is read or written."""
    home, work = private_dir(root / 'home'), private_dir(root / 'work')
    cwd, config = private_dir(root / 'repo'), private_dir(root / profile_id)
    executable = private_dir(root / 'bin') / 'client'
    executable.write_bytes(b'#!/bin/sh\nexit 0\n')
    os.chmod(executable, 0o700)
    scope_args = {'provider': provider, 'profile_id': profile_id, 'config_dir': str(config),
                  'executable': str(executable), 'cwd': str(cwd)}
    policy = {'version': 2, 'active': True,
              'activation': {'machine_sha256': routing.status(home=home)['machine_sha256'],
                             'by': 'owner', 'at': stamp(-900)},
              'evidence_max_age_seconds': 3600, 'evaluation_max_age_seconds': 30 * 86400,
              'candidates': {'only': candidate_fixture(work, 'only', model, provider=provider,
                                                       effort=effort, proof=proof, role=role)},
              'routes': {provider: {role: {'critical': ['only']}}},
              'controller': {'enforce': [{'provider': provider, 'role': role, 'risk': None,
                                          'capabilities': [TAG]}]}}
    policy_path = write_private(home / '.config' / 'sdlc' / 'model-policy.json', policy)
    evidence_path = write_private(
        home / '.config' / 'sdlc' / 'model-evidence' / f'{provider}.{profile_id}.json',
        evidence_fixture(routing, home, scope_args))
    dispatch = dict(scope_args, role=role, task_id='task-1', source=GIT_SHA)
    return {'home': home, 'dispatch': dispatch, 'policy_path': policy_path,
            'evidence_path': evidence_path, 'executable': executable, 'cwd': cwd}


class RoutingFixture(unittest.TestCase):
    proof = 'served'  # controller suites use 'request' because they pin an effort

    @classmethod
    def setUpClass(cls):
        cls.routing = load_module()

    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='model-routing-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        os.chmod(self.root, 0o700)
        self.home = self.private_dir(self.root / 'home')
        self.work = self.private_dir(self.root / 'work')
        self.cwd = self.private_dir(self.root / 'repo')
        self.config = self.private_dir(self.root / 'profile-one')
        (self.config / 'settings.json').write_text('{"theme": "dark"}')
        self.executable = self.root / 'bin' / 'client'
        self.private_dir(self.executable.parent)
        self.executable.write_bytes(b'#!/bin/sh\nexit 0\n')
        os.chmod(self.executable, 0o700)
        self.policy_file = self.home / '.config' / 'sdlc' / 'model-policy.json'
        # The ambient session may carry model variables. Every test starts without them.
        ambient = mock.patch.dict(os.environ)
        ambient.start()
        self.addCleanup(ambient.stop)
        for name in (*self.routing.MODEL_ENV['claude'], FORCE_FLAG):
            os.environ.pop(name, None)

    private_dir = staticmethod(private_dir)

    def write_private(self, path: Path, data) -> Path:
        return write_private(path, data)

    def candidate(self, name, model, **options) -> dict:
        options.setdefault('proof', self.proof)
        return candidate_fixture(self.work, name, model, **options)

    def activation(self) -> dict:
        return {'machine_sha256': self.routing.status(home=self.home)['machine_sha256'],
                'by': 'owner', 'at': stamp(-900)}

    def policy(self, **changes) -> dict:
        policy = {'version': 2, 'active': True, 'activation': self.activation(),
                  'evidence_max_age_seconds': 3600,
                  'evaluation_max_age_seconds': 30 * 86400,
                  'candidates': {'first': self.candidate('first', MODEL_A),
                                 'second': self.candidate('second', MODEL_B)},
                  'routes': {'claude': {'implement': {'critical': ['first', 'second']}}},
                  'controller': {'enforce': [{'provider': 'claude', 'role': 'implement',
                                              'risk': None, 'capabilities': [TAG]}]}}
        policy.update(changes)
        return policy

    def write_policy(self, policy=None) -> Path:
        return self.write_private(self.policy_file,
                                  self.policy() if policy is None else policy)

    def scope_args(self, **changes) -> dict:
        args = {'provider': 'claude', 'profile_id': 'profile-one',
                'config_dir': str(self.config), 'executable': str(self.executable),
                'cwd': str(self.cwd)}
        args.update(changes)
        return args

    def scope(self, **changes) -> dict:
        return self.routing.scope(home=self.home, **self.scope_args(**changes))

    def evidence(self, **changes) -> dict:
        """Evidence of the controller surface unless ``surface`` says otherwise."""
        provider = changes.get('provider', 'claude')
        return evidence_fixture(self.routing, self.home, self.scope_args(provider=provider),
                                **changes)

    def write_evidence(self, evidence=None, profile='profile-one', provider='claude') -> Path:
        path = self.home / '.config' / 'sdlc' / 'model-evidence' / f'{provider}.{profile}.json'
        return self.write_private(path, self.evidence() if evidence is None else evidence)

    def attended_evidence(self, **changes) -> Path:
        changes.setdefault('surface', 'claude-cli')
        return self.write_private(self.work / 'evidence.json', self.evidence(**changes))

    def request(self, **changes) -> dict:
        request = {'version': 2, 'task_id': 'task-1',
                   'source': {'kind': 'git-sha', 'value': GIT_SHA}, 'declared_by': 'coordinator',
                   'provider': 'claude', 'role': 'implement', 'risk': 'critical',
                   'mode': 'enforce', 'profile_id': 'profile-one', 'surface': 'claude-cli',
                   'capabilities': [TAG],
                   'scope': {'config_dir': str(self.config),
                             'executable': str(self.executable), 'cwd': str(self.cwd)}}
        request.update(changes)
        return request

    def write_request(self, request=None) -> Path:
        return self.write_private(self.work / 'request.json',
                                  self.request() if request is None else request)

    def dispatch(self, **changes) -> dict:
        args = dict(self.scope_args(), role='implement', task_id='task-1', source=GIT_SHA)
        args.update(changes)
        return args

    def plan(self, **changes) -> dict:
        return self.routing.controller_plan(home=self.home, **self.dispatch(**changes))

    def ready(self):
        self.write_policy()
        self.write_evidence()

    def observation(self, selection, **changes) -> Path:
        selected = selection['selected']
        data = {'version': 2, 'selection_sha256': selection['digests']['selection_sha256'],
                'provider': 'claude', 'surface': selection['request']['surface'],
                'observed_by': 'host',
                'requested_model': selected['model'], 'requested_effort': selected['effort'],
                'adjusted_effort': selected['effort'], 'observed_model': selected['model'],
                'observed_effort': selected['effort'], 'rerouted': False, 'terminal': 'success'}
        data.update(changes)
        return self.write_private(self.work / 'observation.json', data)

    def selected_run(self, policy=None):
        self.write_policy(policy)
        evidence = self.attended_evidence()
        request = self.write_request()
        selection = self.routing.select(request, evidence, home=self.home)
        self.assertEqual(selection['decision'], 'PLAN_READY', selection)
        path = self.write_private(self.work / 'selection.json', selection)
        return selection, path, request, evidence

    def check(self, run, observation):
        _, path, request, evidence = run
        return self.routing.verify(path, request, evidence, observation_path=observation,
                                   home=self.home)

    def stream(self, *models, usage=None, init=MODEL_A) -> Path:
        """A native Claude stream whose assistant messages name ``models`` in order."""
        usage = models if usage is None else usage
        events = [{'type': 'system', 'subtype': 'init', 'session_id': 's', 'model': init}]
        events += [{'type': 'assistant', 'session_id': 's',
                    'message': {'model': model, 'content': [{'type': 'text', 'text': 'ok'}]}}
                   for model in models]
        events.append({'type': 'result', 'subtype': 'success', 'is_error': False,
                       'session_id': 's', 'permission_denials': [], 'result': 'ok',
                       'modelUsage': {model: {'inputTokens': 1, 'outputTokens': 1}
                                      for model in usage}})
        path = self.work / 'stream.jsonl'
        path.write_text(''.join(json.dumps(event) + '\n' for event in events))
        return path

    @contextlib.contextmanager
    def environment(self, **values):
        """Environment for one block. The account database answers with an empty decoy, so
        a default that ignores HOME can never reach a real home directory."""
        decoy = types.SimpleNamespace(pw_dir=str(self.private_dir(self.root / 'decoy')))
        with mock.patch.dict(os.environ, values), \
                mock.patch('pwd.getpwuid', return_value=decoy):
            yield


class StatusAndInheritance(RoutingFixture):
    def test_missing_policy_inherits(self):
        self.assertEqual(self.routing.status(home=self.home)['state'], 'missing')
        self.assertIsNone(self.routing.status(home=self.home)['version'])
        self.assertEqual(self.plan()['decision'], 'INHERIT')
        self.assertEqual(self.routing.select(self.write_request(), home=self.home)['decision'],
                         'INHERIT')

    def test_inactive_v2_inherits(self):
        self.write_policy(self.policy(active=False))
        status = self.routing.status(home=self.home)
        self.assertEqual((status['state'], status['version']), ('inactive', 2))
        self.assertEqual(self.plan()['decision'], 'INHERIT')

    def test_valid_legacy_policy_inherits_in_the_controller(self):
        self.write_policy({'version': 1, 'active': True, 'evidence_max_age_seconds': 3600,
                           'bindings': {}, 'routes': {}})
        status = self.routing.status(home=self.home)
        self.assertEqual((status['state'], status['version']), ('active', 1))
        plan = self.plan()
        self.assertEqual((plan['decision'], plan['reasons']), ('INHERIT', ['policy-legacy']))

    def test_unknown_field_is_invalid_and_never_inherited(self):
        self.write_policy(self.policy(extra=True))
        self.assertEqual(self.routing.status(home=self.home)['state'], 'invalid')
        plan = self.plan()
        self.assertEqual((plan['decision'], plan['reasons']), ('INCOMPLETE', ['policy-invalid']))
        self.assertNotIn('binding', plan)

    def test_unsafe_policy_mode_is_invalid(self):
        os.chmod(self.write_policy(), 0o644)
        self.assertEqual(self.plan()['decision'], 'INCOMPLETE')

    def test_approved_candidate_needs_cost_review_and_evaluation(self):
        policy = self.policy()
        policy['candidates']['first']['approval']['cost_reviewed'] = False
        self.write_policy(policy)
        self.assertEqual(self.routing.status(home=self.home)['state'], 'invalid')
        policy = self.policy()
        policy['candidates']['first']['evaluation'] = None
        self.write_policy(policy)
        self.assertEqual(self.routing.status(home=self.home)['state'], 'invalid')

    def test_approval_cannot_predate_the_evaluation(self):
        policy = self.policy()
        policy['candidates']['first']['approval']['at'] = stamp(-7200)
        self.write_policy(policy)
        self.assertEqual(self.routing.status(home=self.home)['state'], 'invalid')

    def test_role_without_controller_opt_in_inherits(self):
        self.ready()
        plan = self.plan(role='review')
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INHERIT', ['controller-not-opted-in']))

    def test_results_carry_no_paths(self):
        self.ready()
        for result in (self.plan(), self.routing.status(home=self.home), self.scope()):
            self.assertNotIn(str(self.root), json.dumps(result))


class OwnerHomeAndActivation(RoutingFixture):
    def test_default_home_follows_HOME_like_the_legacy_helper(self):
        self.write_policy()
        with self.environment(HOME=str(self.home)):
            status = self.routing.status()
            self.assertEqual((status['state'], status['version']), ('active', 2))
            self.assertEqual(self.routing.evidence_path('claude', 'profile-one'),
                             self.home / '.config/sdlc/model-evidence/claude.profile-one.json')

    def test_explicit_home_wins_over_HOME(self):
        self.write_policy()
        with self.environment(HOME=str(self.root / 'decoy')):
            self.assertEqual(self.routing.status(home=self.home)['state'], 'active')
            self.assertEqual(self.routing.status()['state'], 'missing')

    def test_unsafe_home_is_invalid_and_never_inherited(self):
        self.ready()
        for unsafe in ('relative/home', '//server/home', str(self.home) + '/x\ny'):
            with self.environment(HOME=unsafe):
                self.assertEqual(self.routing.status()['state'], 'invalid', unsafe)
                plan = self.routing.controller_plan(**self.dispatch())
                self.assertEqual(plan['decision'], 'INCOMPLETE', unsafe)
                self.assertEqual(self.routing.scope(**self.scope_args())['state'], 'unknown')

    def test_provider_config_dir_is_never_the_owner_home(self):
        for home in (self.config, self.config / 'nested'):
            self.private_dir(home)
            plan = self.routing.controller_plan(home=home, **self.dispatch())
            self.assertEqual((plan['decision'], plan['reasons']),
                             ('INCOMPLETE', ['home-unsafe']), home)
            self.assertEqual(self.routing.scope(home=home, **self.scope_args())['state'],
                             'unknown')

    def test_active_policy_needs_an_activation(self):
        self.write_policy(self.policy(activation=None))
        self.assertEqual(self.routing.status(home=self.home)['state'], 'invalid')
        self.assertEqual(self.plan()['decision'], 'INCOMPLETE')
        self.write_policy(self.policy(activation=None, active=False))
        self.assertEqual(self.routing.status(home=self.home)['state'], 'inactive')

    def test_policy_copied_from_another_machine_selects_nothing(self):
        self.write_policy()
        self.write_evidence()
        self.assertEqual(self.plan()['decision'], 'INCOMPLETE')  # served with an effort
        request = self.write_request()
        evidence = self.attended_evidence()
        self.assertEqual(self.routing.select(request, evidence, home=self.home)['decision'],
                         'PLAN_READY')
        with mock.patch.object(self.routing, '_machine_parts',
                               return_value=('other-laptop', 'arm64', 'Darwin', '501')):
            status = self.routing.status(home=self.home)
            self.assertEqual((status['state'], status['reasons'], status['controller_enforce']),
                             ('invalid', ['policy-host-mismatch'], []))
            for result in (self.plan(), self.routing.select(request, evidence, home=self.home)):
                self.assertEqual((result['decision'], result['reasons']),
                                 ('INCOMPLETE', ['policy-host-mismatch']))
                self.assertNotIn('binding', result)


class ScopeBinding(RoutingFixture):
    def test_components_are_digests_only(self):
        scope = self.scope()
        self.assertEqual(set(scope['components']), SCOPE_COMPONENTS)
        for value in (scope['scope_sha256'], *scope['components'].values()):
            self.assertRegex(value, HEX64)

    def test_same_settings_in_another_directory_is_another_scope(self):
        other = self.private_dir(self.root / 'repo-two')
        first, second = self.scope(), self.scope(cwd=str(other))
        self.assertNotEqual(first['scope_sha256'], second['scope_sha256'])
        self.assertNotEqual(first['components']['workspace_sha256'],
                            second['components']['workspace_sha256'])

    def test_same_settings_in_another_profile_directory_is_another_scope(self):
        other = self.private_dir(self.root / 'profile-copy')
        shutil.copy(self.config / 'settings.json', other / 'settings.json')
        first, second = self.scope(), self.scope(config_dir=str(other))
        self.assertNotEqual(first['scope_sha256'], second['scope_sha256'])
        for key in ('profile_sha256', 'settings_sha256'):
            self.assertNotEqual(first['components'][key], second['components'][key])
        for key in ('executable_sha256', 'workspace_sha256', 'machine_sha256'):
            self.assertEqual(first['components'][key], second['components'][key])

    def test_executable_path_and_bytes_are_bound_separately(self):
        copy = self.root / 'bin' / 'client-copy'
        shutil.copy(self.executable, copy)
        first, second = self.scope()['components'], self.scope(executable=str(copy))['components']
        self.assertEqual(first['executable_sha256'], second['executable_sha256'])
        self.assertNotEqual(first['executable_path_sha256'], second['executable_path_sha256'])
        self.assertNotEqual(first['install_sha256'], second['install_sha256'])

    def test_model_environment_is_bound_without_its_values(self):
        first = self.scope()
        with mock.patch.dict(os.environ, {'ANTHROPIC_MODEL': 'private-override-name'}):
            second = self.scope()
        self.assertNotEqual(first['components']['environment_sha256'],
                            second['components']['environment_sha256'])
        self.assertNotIn('private-override-name', json.dumps(second))
        with mock.patch.dict(os.environ, {'UNRELATED_SECRET_TOKEN': 'x'}):
            self.assertEqual(first, self.scope())

    def test_symlinked_or_unreadable_settings_are_unknown(self):
        target = self.root / 'elsewhere.json'
        target.write_text('{}')
        workspace = self.private_dir(self.cwd / '.claude')
        os.symlink(target, workspace / 'settings.json')
        self.assertEqual(self.scope()['state'], 'unknown')
        (workspace / 'settings.json').unlink()
        self.assertEqual(self.scope()['state'], 'ok')
        (workspace / 'settings.local.json').mkdir()
        self.assertEqual(self.scope()['state'], 'unknown')
        (workspace / 'settings.local.json').rmdir()
        (self.config / 'settings.json').unlink()
        os.symlink(target, self.config / 'settings.json')
        scope = self.scope()
        self.assertEqual((scope['state'], scope['scope_sha256']), ('unknown', None))
        self.assertNotIn(str(self.root), json.dumps(scope))

    def test_symlinked_workspace_settings_directory_is_unknown(self):
        elsewhere = self.private_dir(self.root / 'elsewhere')
        (elsewhere / 'settings.json').write_text('{}')
        os.symlink(elsewhere, self.cwd / '.claude')
        self.assertEqual(self.scope()['state'], 'unknown')


class ControllerPlanning(RoutingFixture):
    proof = 'request'

    def test_plan_ready_emits_the_exact_binding(self):
        self.ready()
        plan = self.plan()
        self.assertEqual(plan['decision'], 'PLAN_READY', plan)
        binding = plan['binding']
        self.assertEqual(set(binding), BINDING_KEYS)
        self.assertEqual((binding['model'], binding['effort'], binding['proof']),
                         (MODEL_A, 'high', 'request'))
        for key in BINDING_KEYS - {'model', 'effort', 'proof'}:
            self.assertRegex(binding[key], HEX64)
        self.assertEqual(plan['selected']['fallback'], False)
        self.assertEqual(plan['selected']['provider'], 'claude')
        self.assertEqual((plan['request']['surface'], plan['request']['capabilities']),
                         (CONTROLLER, [TAG]))

    def test_binding_digest_binds_task_role_and_proof(self):
        self.ready()
        moment = dt.datetime.now(dt.timezone.utc)
        first = self.plan(now=moment)['binding']
        self.assertEqual(first, self.plan(now=moment)['binding'])
        other = self.plan(now=moment, task_id='task-2')['binding']
        self.assertNotEqual(first['selection_sha256'], other['selection_sha256'])
        policy = self.policy()
        policy['candidates']['first'] = self.candidate('first', MODEL_A, effort=None,
                                                       proof='served')
        self.write_policy(policy)
        served = self.plan(now=moment)['binding']
        self.assertEqual((served['proof'], served['effort']), ('served', None))
        self.assertNotEqual(first['selection_sha256'], served['selection_sha256'])

    def test_effort_unknown_still_pins_the_model(self):
        policy = self.policy()
        policy['candidates']['first'] = self.candidate('first', MODEL_A, effort=None)
        self.write_policy(policy)
        self.write_evidence(self.evidence(effort_control='unsupported'))
        binding = self.plan()['binding']
        self.assertEqual((binding['model'], binding['effort']), (MODEL_A, None))

    def test_served_proof_with_an_effort_is_refused_before_launch(self):
        policy = self.policy()
        policy['candidates']['first'] = self.candidate('first', MODEL_A, proof='served')
        self.write_policy(policy)
        self.write_evidence()
        plan = self.plan()
        self.assertEqual(plan['decision'], 'PLAN_READY', plan)
        self.assertEqual(plan['considered'][0]['reasons'], ['served-effort-unprovable'])
        self.assertEqual((plan['selected']['candidate'], plan['selected']['fallback'],
                          plan['binding']['proof']), ('second', True, 'request'))
        policy['candidates']['second'] = self.candidate('second', MODEL_B, proof='served')
        self.write_policy(policy)
        plan = self.plan()
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INCOMPLETE', ['no-eligible-candidate']))
        self.assertNotIn('binding', plan)

    def test_served_proof_is_never_selected_for_codex(self):
        policy = self.policy(
            candidates={'served': self.candidate('served', MODEL_A, provider='codex',
                                                 role='review', effort=None, proof='served'),
                        'asked': self.candidate('asked', MODEL_B, provider='codex',
                                                role='review', effort=None)},
            routes={'codex': {'review': {'critical': ['served', 'asked']}}},
            controller={'enforce': [{'provider': 'codex', 'role': 'review', 'risk': None,
                                     'capabilities': []}]})
        self.write_policy(policy)
        self.write_evidence(self.evidence(provider='codex'), provider='codex')
        plan = self.plan(provider='codex', role='review')
        self.assertEqual(plan['decision'], 'PLAN_READY', plan)
        self.assertEqual(plan['considered'][0]['reasons'], ['served-model-unprovable'])
        self.assertEqual((plan['binding']['model'], plan['binding']['proof']),
                         (MODEL_B, 'request'))
        policy['routes']['codex']['review']['critical'] = ['served']
        self.write_policy(policy)
        plan = self.plan(provider='codex', role='review')
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INCOMPLETE', ['no-eligible-candidate']))

    def codex_review(self, route, **efforts) -> dict:
        """Write a Codex review policy of request-proof candidates named by ``efforts`` and
        evidence whose catalog lists every one of those levels. Returns the policy."""
        models = dict(zip(efforts, (MODEL_A, MODEL_B)))
        policy = self.policy(
            candidates={name: self.candidate(name, models[name], provider='codex',
                                             role='review', effort=effort)
                        for name, effort in efforts.items()},
            routes={'codex': {'review': {'critical': list(route)}}},
            controller={'enforce': [{'provider': 'codex', 'role': 'review', 'risk': None,
                                     'capabilities': []}]})
        self.write_policy(policy)
        evidence = self.evidence(provider='codex')
        for entry in evidence['models'].values():
            entry['efforts'] = sorted(set(efforts.values()))
        self.write_evidence(evidence, provider='codex')
        return policy

    def test_effort_the_provider_rejects_is_skipped_although_the_catalog_lists_it(self):
        self.codex_review(('top', 'next'), top='ultra', next='max')
        plan = self.plan(provider='codex', role='review')
        self.assertEqual(plan['decision'], 'PLAN_READY', plan)
        self.assertEqual(plan['considered'][0],
                         {'candidate': 'top', 'eligible': False,
                          'reasons': ['model-effort-unsupported']})
        self.assertEqual((plan['selected']['candidate'], plan['selected']['fallback'],
                          plan['binding']['model'], plan['binding']['effort']),
                         ('next', True, MODEL_B, 'max'))
        self.codex_review(('top',), top='ultra', next='max')
        plan = self.plan(provider='codex', role='review')
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INCOMPLETE', ['no-eligible-candidate']))
        self.assertNotIn('binding', plan)

    def test_model_alias_is_skipped_and_no_unapproved_candidate_replaces_it(self):
        for alias in ('sonnet', 'vendor-model-latest-4'):
            policy = self.policy()
            policy['candidates']['first'] = self.candidate('first', alias)
            self.write_policy(policy)
            evidence = self.evidence()
            evidence['models'][alias] = {'available': True, 'resolves_to': alias,
                                         'efforts': ['high']}
            self.write_evidence(evidence)
            plan = self.plan()
            self.assertEqual(plan['decision'], 'PLAN_READY', plan)
            self.assertEqual(plan['considered'][0]['reasons'], ['model-id-not-concrete'], alias)
            self.assertEqual((plan['binding']['model'], plan['selected']['fallback']),
                             (MODEL_B, True))
            policy['candidates']['second'] = self.candidate('second', MODEL_B,
                                                            status='candidate')
            policy['candidates']['spare'] = self.candidate('spare', MODEL_B)
            policy['routes']['claude']['implement']['routine'] = ['spare']
            self.write_policy(policy)
            plan = self.plan()
            self.assertEqual((plan['decision'], plan['reasons']),
                             ('INCOMPLETE', ['no-eligible-candidate']), alias)
            self.assertEqual([item['reasons'] for item in plan['considered']],
                             [['model-id-not-concrete'], ['candidate-candidate']])
            self.assertNotIn('binding', plan)

    def test_planned_binding_is_one_the_provider_accepts(self):
        providers = load_providers()
        cases = [('claude', 'implement', effort) for effort in (None, 'low', 'xhigh', 'max')]
        cases += [('codex', 'review', effort) for effort in (None, 'minimal', 'xhigh', 'max')]
        for index, (provider, role, effort) in enumerate(cases):
            with self.subTest(provider=provider, effort=effort):
                fixture = controller_fixture(
                    self.routing, self.private_dir(self.root / f'case-{index}'),
                    provider=provider, role=role, effort=effort)
                if effort is not None:
                    evidence = json.loads(fixture['evidence_path'].read_text())
                    evidence['models'][MODEL_A]['efforts'] = [effort]
                    write_private(fixture['evidence_path'], evidence)
                plan = self.routing.controller_plan(home=fixture['home'],
                                                    **fixture['dispatch'])
                self.assertEqual(plan['decision'], 'PLAN_READY', plan)
                self.assertEqual(plan['considered'][0]['reasons'], [])
                self.assertEqual((plan['binding']['model'], plan['binding']['effort']),
                                 (MODEL_A, effort))
                self.assertIsNone(providers._model_binding_problem(provider, plan['binding']))

    def test_missing_provider_constraints_refuse_every_candidate(self):
        self.ready()
        legacy = self.routing.legacy
        for broken in (mock.Mock(side_effect=ImportError('absent')),
                       mock.Mock(return_value=types.SimpleNamespace())):
            with mock.patch.object(legacy, '_load_sibling', broken):
                plan = self.plan()
            self.assertEqual((plan['decision'], plan['reasons']),
                             ('INCOMPLETE', ['no-eligible-candidate']))
            self.assertEqual([item['reasons'] for item in plan['considered']],
                             [['provider-constraints-unavailable']] * 2)
            self.assertNotIn('binding', plan)
            self.assertNotIn('absent', json.dumps(plan))
        self.assertEqual(self.plan()['decision'], 'PLAN_READY')

    def test_attended_selection_does_not_apply_controller_launch_constraints(self):
        policy = self.policy()
        policy['candidates']['first'] = self.candidate('first', MODEL_A, effort='ultra')
        self.write_policy(policy)
        evidence = self.evidence(surface='claude-cli')
        evidence['models'][MODEL_A]['efforts'] = ['ultra']
        selection = self.routing.select(
            self.write_request(), self.write_private(self.work / 'evidence.json', evidence),
            home=self.home)
        self.assertEqual(selection['decision'], 'PLAN_READY', selection)
        self.assertEqual((selection['selected']['candidate'], selection['binding']['effort']),
                         ('first', 'ultra'))

    def test_attended_surface_evidence_is_not_reused_by_the_controller(self):
        self.write_policy()
        for surface in ('claude-cli', 'claude-agent'):
            self.write_evidence(self.evidence(surface=surface))
            plan = self.plan()
            self.assertEqual((plan['decision'], plan['reasons']),
                             ('INCOMPLETE', ['evidence-surface-mismatch']))

    def test_required_capability_tags_are_checked_before_selection(self):
        policy = self.policy()
        policy['candidates']['first']['capabilities'] = []
        self.write_policy(policy)
        self.write_evidence()
        plan = self.plan()
        self.assertEqual(plan['considered'][0]['reasons'], ['capability-missing'])
        self.assertEqual(plan['selected']['candidate'], 'second')
        policy['controller']['enforce'][0]['capabilities'] = [TAG, 'long-context']
        self.write_policy(policy)
        plan = self.plan()
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INCOMPLETE', ['no-eligible-candidate']))

    def test_other_profile_without_evidence_is_denied_not_inherited(self):
        self.ready()
        plan = self.plan(profile_id='profile-two')
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INCOMPLETE', ['capabilities-missing']))

    def test_evidence_of_one_profile_is_not_reused_for_another(self):
        self.write_policy()
        self.write_evidence(profile='profile-two')
        plan = self.plan(profile_id='profile-two')
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INCOMPLETE', ['evidence-profile-mismatch']))

    def test_evidence_of_one_directory_is_not_reused_for_another(self):
        self.ready()
        other = self.private_dir(self.root / 'repo-two')
        plan = self.plan(cwd=str(other))
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INCOMPLETE', ['evidence-scope-mismatch']))
        copy = self.private_dir(self.root / 'profile-copy')
        shutil.copy(self.config / 'settings.json', copy / 'settings.json')
        self.assertEqual(self.plan(config_dir=str(copy))['reasons'], ['evidence-scope-mismatch'])

    def test_cross_machine_drift_is_denied(self):
        self.ready()
        with mock.patch.object(self.routing, '_machine_parts',
                               return_value=('other-laptop', 'arm64', 'Darwin', '501')):
            plan = self.plan()
        self.assertEqual(plan['decision'], 'INCOMPLETE')
        self.assertNotIn('binding', plan)

    def test_executable_and_settings_changes_are_denied(self):
        self.ready()
        self.executable.write_bytes(b'#!/bin/sh\nexit 1\n')
        self.assertEqual(self.plan()['reasons'], ['client-executable-changed'])
        self.write_evidence()
        self.assertEqual(self.plan()['decision'], 'PLAN_READY')
        (self.config / 'settings.json').write_text('{"model": "other"}')
        self.assertEqual(self.plan()['reasons'], ['evidence-scope-mismatch'])

    def test_model_environment_change_is_denied(self):
        self.ready()
        with mock.patch.dict(os.environ, {'CLAUDE_CODE_EFFORT_LEVEL': 'low'}):
            self.assertEqual(self.plan()['reasons'], ['evidence-scope-mismatch'])

    def test_stale_and_future_evidence_are_denied(self):
        self.write_policy()
        self.write_evidence(self.evidence(observed_at=stamp(-7200)))
        self.assertEqual(self.plan()['reasons'], ['evidence-stale'])
        self.write_evidence(self.evidence(observed_at=stamp(7200)))
        self.assertEqual(self.plan()['reasons'], ['evidence-future'])

    def test_unknown_account_billing_or_client_version_is_denied(self):
        self.write_policy()
        for change, reason in (({'billing': 'unknown'}, 'billing-unknown'),
                               ({'account': 'unknown'}, 'account-unknown'),
                               ({'client_version': None}, 'client-version-unknown')):
            self.write_evidence(self.evidence(**change))
            plan = self.plan()
            self.assertEqual((plan['decision'], plan['reasons']), ('INCOMPLETE', [reason]))

    def test_approval_for_another_account_reference_is_not_reused(self):
        self.write_policy()
        self.write_evidence(self.evidence(account_ref='acct-other'))
        plan = self.plan()
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INCOMPLETE', ['no-eligible-candidate']))
        self.assertEqual({tuple(item['reasons']) for item in plan['considered']},
                         {('account-reference-mismatch',)})

    def test_account_reference_is_opaque(self):
        self.write_policy()
        for raw in ('owner@example.com', '0f8fad5b-d9cb-469f-a165-70867728950e', '123456789',
                    'sk-abcdefabcdefabcdef', 'Org Name'):
            self.write_evidence(self.evidence(account_ref=raw))
            plan = self.plan()
            self.assertEqual((plan['decision'], plan['reasons']),
                             ('INCOMPLETE', ['capabilities-invalid']), raw)

    def test_alias_and_unsupported_effort_fall_through_in_owner_order(self):
        self.write_policy()
        evidence = self.evidence()
        evidence['models'][MODEL_A]['resolves_to'] = MODEL_B
        self.write_evidence(evidence)
        plan = self.plan()
        self.assertEqual(plan['decision'], 'PLAN_READY')
        self.assertEqual((plan['selected']['model'], plan['selected']['fallback']),
                         (MODEL_B, True))
        self.assertEqual(plan['reasons'], ['fallback-candidate'])
        self.assertEqual(plan['considered'][0]['reasons'], ['model-alias-mismatch'])
        evidence['models'][MODEL_B]['efforts'] = ['low']
        self.write_evidence(evidence)
        plan = self.plan()
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INCOMPLETE', ['no-eligible-candidate']))

    def test_revocation_takes_effect_on_the_next_plan(self):
        self.ready()
        self.assertEqual(self.plan()['selected']['model'], MODEL_A)
        policy = self.policy()
        for name in ('first', 'second'):
            policy['candidates'][name]['status'] = 'revoked'
        self.write_policy(policy)
        plan = self.plan()
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INCOMPLETE', ['no-eligible-candidate']))
        self.assertEqual(plan['considered'][0]['reasons'], ['candidate-revoked'])

    def test_untested_candidate_is_never_promoted(self):
        policy = self.policy()
        policy['candidates']['first'] = self.candidate('first', MODEL_A, status='candidate')
        policy['candidates']['first']['evaluation'] = None
        self.write_policy(policy)
        self.write_evidence()
        plan = self.plan()
        self.assertEqual(plan['considered'][0]['reasons'], ['candidate-candidate'])
        self.assertEqual(plan['selected']['candidate'], 'second')

    def test_evaluation_must_be_fresh_and_bound_to_role_risk_and_effort(self):
        policy = self.policy()
        policy['candidates'] = {
            'first': self.candidate('first', MODEL_A, age=40 * 86400),
            'second': self.candidate('second', MODEL_B, role='review')}
        policy['candidates']['first']['approval']['at'] = stamp(-39 * 86400)
        self.write_policy(policy)
        self.write_evidence()
        plan = self.plan()
        self.assertEqual(plan['decision'], 'INCOMPLETE')
        self.assertEqual([item['reasons'] for item in plan['considered']],
                         [['evaluation-stale'], ['evaluation-role-mismatch']])
        policy = self.policy()
        policy['candidates']['first'] = self.candidate('first', MODEL_A, risk='routine')
        self.write_policy(policy)
        self.assertEqual(self.plan()['considered'][0]['reasons'], ['evaluation-risk-mismatch'])
        policy = self.policy()
        policy['candidates']['first']['evaluation']['effort'] = 'low'
        self.write_policy(policy)
        self.assertEqual(self.routing.status(home=self.home)['state'], 'invalid')

    def test_artifact_that_contradicts_its_declaration_is_refused(self):
        self.write_evidence()
        for claims, reason in (({'effort': 'low'}, 'evaluation-effort-contradicted'),
                               ({'role': 'review'}, 'evaluation-role-contradicted'),
                               ({'suite': 'other-suite'}, 'evaluation-suite-contradicted'),
                               ({'model': MODEL_B}, 'evaluation-model-contradicted'),
                               ({'requested_model': MODEL_B}, 'evaluation-model-contradicted'),
                               ({'risk': 'routine'}, 'evaluation-risk-contradicted')):
            policy = self.policy()
            policy['candidates']['first'] = self.candidate('first', MODEL_A, claims=claims)
            self.write_policy(policy)
            plan = self.plan()
            self.assertEqual(plan['considered'][0]['reasons'], [reason], claims)
            self.assertEqual(plan['selected']['candidate'], 'second')
        policy = self.policy()
        policy['candidates']['first'] = self.candidate(
            'first', MODEL_A, claims={'effort': 'high', 'role': 'implement', 'risk': 'critical',
                                      'suite': 'delivery-core', 'model': MODEL_A})
        self.write_policy(policy)
        self.assertEqual(self.plan()['selected']['candidate'], 'first')

    def plan_with_dates(self, evaluated_at, claims) -> dict:
        policy = self.policy()
        policy['candidates']['first'] = self.candidate('first', MODEL_A, claims=claims)
        policy['candidates']['first']['evaluation']['evaluated_at'] = evaluated_at
        self.write_policy(policy)
        return self.plan()

    def test_artifact_date_that_differs_from_the_declaration_is_refused(self):
        self.write_evidence()
        declared = stamp(-86400)
        for claims in ({'ended_at': stamp(-730 * 86400)}, {'ended_at': stamp(-86399)},
                       {'evaluated_at': stamp(-730 * 86400)}, {'ended_at': 'yesterday'},
                       {'ended_at': declared[:-1]}, {'ended_at': 7},
                       {'ended_at': '0001-01-01T00:00:00+14:00'}):
            with self.subTest(claims=claims):
                plan = self.plan_with_dates(declared, claims)
                self.assertEqual(plan['considered'][0]['reasons'],
                                 ['evaluation-date-contradicted'])
                self.assertEqual(plan['selected']['candidate'], 'second')

    def test_artifact_date_is_compared_as_one_utc_instant(self):
        self.write_evidence()
        moment = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).replace(microsecond=0)
        declared = moment.strftime('%Y-%m-%dT%H:%M:%SZ')
        shifted = moment.astimezone(dt.timezone(dt.timedelta(hours=2)))
        trials = [{'arm': arm, 'outcome': 'PASS', 'observed_model': MODEL_A,
                   'ended_at': stamp(-86400 - 600)} for arm in ('baseline', 'candidate')]
        for claims in ({'ended_at': declared}, {'ended_at': declared[:-1] + '.000Z'},
                       {'ended_at': moment.isoformat()}, {'ended_at': shifted.isoformat()},
                       {'evaluated_at': declared}, {'ended_at': None}, {},
                       {'ended_at': declared, 'started_at': stamp(-86400 - 900),
                        'results': trials}):
            with self.subTest(claims=claims):
                plan = self.plan_with_dates(declared, claims)
                self.assertEqual(plan['selected']['candidate'], 'first', plan['considered'])

    def test_evaluation_digest_change_is_denied(self):
        self.ready()
        artifact = self.work / 'evaluations' / 'first' / 'result.json'
        artifact.write_bytes(artifact.read_bytes() + b'\n')
        self.assertEqual(self.plan()['considered'][0]['reasons'], ['evaluation-digest-mismatch'])

    def test_invalid_arguments_are_incomplete(self):
        self.ready()
        for change in ({'source': 'main'}, {'executable': 'client'}, {'task_id': '../x'},
                       {'cwd': str(self.cwd) + '/missing'}):
            plan = self.plan(**change)
            self.assertEqual(plan['decision'], 'INCOMPLETE', change)
            self.assertNotIn('binding', plan)


class ClaudeEffortHold(RoutingFixture):
    """An approved Claude effort is planned only when the visible configuration lets it take
    effect. Fixtures are synthetic settings files and variables. No client runs, and a hold
    or a plan says nothing about what a client supports or served.

    Evidence is recorded after each configuration change, as an owner would after checking the
    profile, so the scope digest matches and only the hold can refuse the candidate."""
    proof = 'request'

    def settings(self, data: dict, path: Path | None = None) -> None:
        target = path or self.config / 'settings.json'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(data))

    def record(self, surface: str, policy=None) -> dict:
        self.write_policy(policy)
        if surface == CONTROLLER:
            self.write_evidence()
            return self.plan()
        return self.routing.select(self.write_request(self.request(surface=surface)),
                                   self.attended_evidence(surface=surface), home=self.home)

    def assertHeld(self, reason: str, surfaces=CLAUDE_SURFACES):
        for surface in surfaces:
            with self.subTest(surface=surface):
                record = self.record(surface)
                self.assertEqual((record['decision'], record['reasons']),
                                 ('INCOMPLETE', ['no-eligible-candidate']), record)
                self.assertEqual([item['reasons'] for item in record['considered']],
                                 [[reason], [reason]])
                self.assertNotIn('binding', record)

    def assertPlans(self, surfaces=CLAUDE_SURFACES, effort='high', policy=None):
        for surface in surfaces:
            with self.subTest(surface=surface):
                record = self.record(surface, policy)
                self.assertEqual(record['decision'], 'PLAN_READY', record)
                self.assertEqual((record['selected']['candidate'], record['binding']['effort']),
                                 ('first', effort))

    def test_clean_profile_still_plans_on_every_claude_surface(self):
        self.assertPlans()

    def test_process_environment_override_is_refused(self):
        with mock.patch.dict(os.environ, {EFFORT_LEVEL: 'xhigh'}):
            self.assertHeld('effort-overridden')

    def test_seeded_profile_environment_override_is_refused(self):
        self.settings({'env': {EFFORT_LEVEL: 'xhigh'}})  # what a fresh framework install seeds
        self.assertHeld('effort-overridden')

    def test_workspace_environment_override_is_refused(self):
        self.settings({'env': {EFFORT_LEVEL: 'low'}}, self.cwd / '.claude/settings.local.json')
        self.assertHeld('effort-overridden')

    def test_automatic_or_unset_effort_is_unresolved(self):
        for value in ('auto', 'unset'):
            with self.subTest(value=value), mock.patch.dict(os.environ, {EFFORT_LEVEL: value}):
                self.assertHeld('effort-unresolved')

    def test_blank_entry_that_hides_a_value_and_layers_that_disagree_are_unresolved(self):
        with mock.patch.dict(os.environ, {EFFORT_LEVEL: 'high'}):
            self.settings({'env': {EFFORT_LEVEL: ''}})
            self.assertHeld('effort-unresolved')
            self.settings({'env': {EFFORT_LEVEL: 'xhigh'}})
            self.assertHeld('effort-unresolved')

    def test_unreadable_or_malformed_settings_are_unresolved(self):
        (self.config / 'settings.json').write_text('{not json')
        self.assertHeld('effort-unresolved')
        self.settings({'env': {EFFORT_LEVEL: 7}})
        self.assertHeld('effort-unresolved')

    def test_lower_cap_is_refused_and_an_unsettled_cap_is_unresolved(self):
        self.settings({'maxEffortLevel': 'low'})
        self.assertHeld('effort-capped')
        self.settings({'maxEffortLevel': 'not-a-level'})
        self.assertHeld('effort-unresolved')

    def test_matching_override_and_a_cap_at_or_above_the_effort_plan(self):
        for data in ({'env': {EFFORT_LEVEL: 'high'}}, {'maxEffortLevel': 'high'},
                     {'maxEffortLevel': 'xhigh'}):
            with self.subTest(settings=data):
                self.settings(data)
                self.assertPlans()
        self.settings({})
        with mock.patch.dict(os.environ, {EFFORT_LEVEL: 'high'}):
            self.assertPlans()

    def test_candidate_without_an_effort_is_not_held(self):
        policy = self.policy()
        policy['candidates']['first'] = self.candidate('first', MODEL_A, effort=None)
        self.settings({'env': {EFFORT_LEVEL: 'xhigh'}, 'maxEffortLevel': 'low'})
        self.assertPlans(effort=None, policy=policy)

    def test_hold_applies_whatever_the_proof(self):
        policy = self.policy()
        for name, model in (('first', MODEL_A), ('second', MODEL_B)):
            policy['candidates'][name] = self.candidate(name, model, proof='served')
        self.settings({'env': {EFFORT_LEVEL: 'xhigh'}})
        record = self.record('claude-cli', policy)
        self.assertEqual([item['reasons'] for item in record['considered']],
                         [['effort-overridden']] * 2)

    def test_recheck_before_release_repeats_the_hold(self):
        self.ready()
        binding = self.plan()['binding']
        check = lambda: self.routing.controller_recheck(  # noqa: E731
            binding, home=self.home, **self.dispatch())
        self.assertEqual(check()['outcome'], 'PASS')
        self.settings({'env': {EFFORT_LEVEL: 'xhigh'}})
        self.write_evidence()  # fresh evidence cannot carry an effort the profile overrides
        result = check()
        self.assertEqual((result['outcome'], result['reasons'], result['binding']),
                         ('INCOMPLETE', ['plan-not-reproducible', 'no-eligible-candidate'], None))

    def test_forced_subagent_model_other_than_the_candidate_is_refused(self):
        with mock.patch.dict(os.environ, {FORCE_FLAG: '1', SUBAGENT_MODEL: MODEL_B}):
            record = self.record('claude-agent')
            self.assertEqual([item['reasons'] for item in record['considered']],
                             [['model-overridden'], []])
            self.assertEqual((record['decision'], record['selected']['model']),
                             ('PLAN_READY', MODEL_B))
            self.assertPlans(surfaces=('claude-cli', CONTROLLER))  # an explicit model wins there
        with mock.patch.dict(os.environ, {FORCE_FLAG: '1'}):
            self.assertHeld('model-unresolved', surfaces=('claude-agent',))
        with mock.patch.dict(os.environ, {FORCE_FLAG: '1', SUBAGENT_MODEL: MODEL_A}):
            self.settings({'env': {FORCE_FLAG: ''}})  # a blank that hides the flag settles nothing
            hidden = self.record('claude-agent')
            self.assertEqual([item['reasons'] for item in hidden['considered']],
                             [['effort-unresolved', 'model-unresolved']] * 2)
            self.settings({})
            self.assertPlans(surfaces=('claude-agent',))

    def test_force_flag_and_every_adapter_variable_are_in_the_environment_digest(self):
        first = self.scope()['components']['environment_sha256']
        with mock.patch.dict(os.environ, {FORCE_FLAG: '1'}):
            self.assertNotEqual(first, self.scope()['components']['environment_sha256'])
        self.ready()
        with mock.patch.dict(os.environ, {FORCE_FLAG: '1'}):
            self.assertEqual(self.plan()['reasons'], ['evidence-scope-mismatch'])
        spec = importlib.util.spec_from_file_location('model_routing_test_claude',
                                                      SCRIPT.parent / 'model_claude.py')
        client = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(client)
        self.assertLessEqual({*client.VALUE_ENV, *client.CLOUD_FLAGS},
                             set(self.routing.MODEL_ENV['claude']))

    def test_resolution_that_cannot_be_loaded_refuses_the_candidate(self):
        with mock.patch.object(self.routing, '_load_sibling', side_effect=ImportError('gone')):
            self.assertHeld('client-resolution-unavailable')

    def test_hold_runs_no_client_and_no_probe(self):
        marker = self.root / 'ran'
        self.executable.write_text(f'#!/bin/sh\ntouch {marker}\n')
        with mock.patch('subprocess.Popen', side_effect=AssertionError('client started')), \
                mock.patch('subprocess.run', side_effect=AssertionError('client started')):
            self.assertPlans()
            self.settings({'env': {EFFORT_LEVEL: 'xhigh'}})
            self.assertHeld('effort-overridden')
        self.assertFalse(marker.exists())

    def test_codex_route_and_default_inheritance_ignore_claude_settings(self):
        with mock.patch.dict(os.environ, {EFFORT_LEVEL: 'xhigh'}):
            fixture = controller_fixture(self.routing, self.root / 'codex', provider='codex',
                                         effort='high')
            plan = self.routing.controller_plan(home=fixture['home'], **fixture['dispatch'])
            self.assertEqual((plan['decision'], plan['binding']['effort']),
                             ('PLAN_READY', 'high'), plan)
            self.write_policy(self.policy(controller={'enforce': []}))
            self.assertEqual((self.plan()['decision'], self.plan()['reasons']),
                             ('INHERIT', ['controller-not-opted-in']))


class StableRepositoryEvidence(RoutingFixture):
    """Evidence recorded for the stable repository checkout before any worktree exists."""
    proof = 'request'
    SETTINGS = '.claude/settings.json'

    def setUp(self):
        super().setUp()
        self.settings(self.cwd, '{"model": "repo"}')
        self.ready()
        self.trees = [self.worktree(name) for name in ('tree-one', 'tree-two')]

    def settings(self, directory: Path, text, name=SETTINGS) -> Path:
        path = directory / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text)
        return path

    def worktree(self, name) -> Path:
        tree = self.private_dir(self.root / name)
        self.settings(tree, '{"model": "repo"}')
        return tree

    def stable(self, tree, **changes) -> dict:
        return self.plan(cwd=str(tree), repo=str(self.cwd), **changes)

    def assert_mismatch(self, plan):
        self.assertEqual((plan['decision'], plan['reasons']),
                         ('INCOMPLETE', ['evidence-scope-mismatch']))

    def test_one_evidence_file_covers_two_worktrees_with_the_same_settings(self):
        plans = [self.stable(tree) for tree in self.trees]
        self.assertEqual([plan['decision'] for plan in plans], ['PLAN_READY', 'PLAN_READY'])
        first, second = (plan['binding'] for plan in plans)
        self.assertNotEqual(first['request_sha256'], second['request_sha256'])
        self.assertEqual(first['capabilities_sha256'], second['capabilities_sha256'])
        for tree, plan in zip(self.trees, plans):
            check = self.routing.controller_recheck(
                plan['binding'], home=self.home, **self.dispatch(cwd=str(tree), repo=str(self.cwd)))
            self.assertEqual((check['outcome'], check['reasons']), ('PASS', []))

    def test_without_the_engine_repository_the_directory_stays_exact(self):
        self.assert_mismatch(self.plan(cwd=str(self.trees[0])))
        exact = self.plan()
        self.assertEqual(exact['decision'], 'PLAN_READY')
        self.assertNotEqual(exact['binding']['request_sha256'],
                            self.plan(repo=str(self.cwd))['binding']['request_sha256'],
                            'the request digest does not bind the stable repository')

    def test_attended_request_cannot_name_a_repository(self):
        request = self.request()
        request['scope']['repo'] = str(self.cwd)
        self.attended_evidence()
        record = self.routing.select(self.write_request(request), self.work / 'evidence.json',
                                     home=self.home)
        self.assertEqual((record['decision'], record['reasons']), ('INCOMPLETE', ['request-invalid']))

    def test_differing_missing_or_symlinked_settings_are_never_covered(self):
        tree, local = self.trees[0], '.claude/settings.local.json'
        cases = {'content differs': lambda: self.settings(tree, '{"model": "other"}'),
                 'missing in the worktree': lambda: (tree / self.SETTINGS).unlink(),
                 'only in the worktree': lambda: self.settings(tree, '{}', local),
                 'symlink to equal bytes': lambda: (tree / local).symlink_to(tree / self.SETTINGS),
                 'worktree absent': lambda: shutil.rmtree(tree)}
        for label, change in cases.items():
            with self.subTest(label):
                shutil.rmtree(tree, ignore_errors=True)
                self.trees[0] = tree = self.worktree('tree-one')
                self.assertEqual(self.stable(tree)['decision'], 'PLAN_READY')
                change()
                self.assertNotEqual(self.stable(tree)['decision'], 'PLAN_READY')
        self.assertEqual(self.stable(self.trees[1])['decision'], 'PLAN_READY')

    def test_symlinked_repository_settings_cover_nothing(self):
        (self.cwd / '.claude/settings.local.json').symlink_to(self.cwd / self.SETTINGS)
        for tree in self.trees:
            (tree / '.claude/settings.local.json').symlink_to(tree / self.SETTINGS)
            self.assertEqual(self.stable(tree)['reasons'], ['scope-unknown'])

    def test_drift_between_selection_and_release_is_not_released(self):
        tree = self.trees[0]
        dispatch = self.dispatch(cwd=str(tree), repo=str(self.cwd))
        binding = self.stable(tree)['binding']
        self.settings(tree, '{"model": "other"}')
        check = self.routing.controller_recheck(binding, home=self.home, **dispatch)
        self.assertEqual((check['outcome'], check['reasons']),
                         ('INCOMPLETE', ['plan-not-reproducible', 'evidence-scope-mismatch']))
        self.settings(self.cwd, '{"model": "other"}')  # both sides changed alike: still not the evidence
        check = self.routing.controller_recheck(binding, home=self.home, **dispatch)
        self.assertEqual(check['reasons'], ['plan-not-reproducible', 'evidence-scope-mismatch'])
        other = self.routing.controller_recheck(
            binding, home=self.home, **self.dispatch(cwd=str(self.trees[1]), repo=str(self.cwd)))
        self.assertNotEqual(other['outcome'], 'PASS', 'a binding was reused for another worktree')

    def test_another_repository_with_equal_settings_is_refused(self):
        elsewhere = self.worktree('other-repo')
        self.assert_mismatch(self.plan(cwd=str(self.trees[0]), repo=str(elsewhere)))
        self.assertEqual(self.plan(cwd=str(self.trees[0]), repo='relative')['reasons'], ['request-invalid'])

    def test_exact_worktree_evidence_still_holds_when_the_settings_differ(self):
        tree = self.trees[0]
        self.settings(tree, '{"model": "other"}')
        self.write_evidence(evidence_fixture(self.routing, self.home, self.scope_args(cwd=str(tree))))
        self.assertEqual(self.stable(tree)['decision'], 'PLAN_READY')
        self.assert_mismatch(self.stable(self.trees[1]))


class ControllerRecheckAndVerify(RoutingFixture):
    proof = 'request'

    def served_plan(self) -> dict:
        policy = self.policy()
        policy['candidates']['first'] = self.candidate('first', MODEL_A, effort=None,
                                                       proof='served')
        self.write_policy(policy)
        self.write_evidence()
        plan = self.plan()
        self.assertEqual((plan['decision'], plan['binding']['proof']), ('PLAN_READY', 'served'))
        return plan

    def recheck(self, binding, **changes) -> dict:
        return self.routing.controller_recheck(binding, home=self.home,
                                               **self.dispatch(**changes))

    def verify(self, plan, **options) -> dict:
        return self.routing.controller_verify(plan, home=self.home, **options,
                                              **self.dispatch())

    def test_recheck_passes_on_stable_fields_although_the_time_moved(self):
        self.ready()
        plan = self.plan(now=dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=30))
        later = self.plan()
        self.assertNotEqual(plan['binding']['selection_sha256'],
                            later['binding']['selection_sha256'])
        self.assertEqual({key: plan['binding'][key] for key in self.routing.STABLE_BINDING},
                         {key: later['binding'][key] for key in self.routing.STABLE_BINDING})
        result = self.recheck(plan['binding'])
        self.assertEqual((result['outcome'], result['reasons']), ('PASS', []), result)
        moment = self.routing.legacy._moment(plan['decided_at'], 'decided_at')
        self.assertEqual(self.plan(now=moment)['binding'], plan['binding'])

    def test_recheck_reports_drift_between_spawn_and_release(self):
        self.ready()
        binding = self.plan()['binding']
        self.write_evidence(self.evidence(client_version='9.9.10'))
        result = self.recheck(binding)
        self.assertEqual((result['outcome'], result['reasons']), ('FAIL', ['capabilities-drift']))
        self.write_evidence(self.evidence(client_version='9.9.9', observed_at=stamp(-30)))
        policy = self.policy()
        policy['candidates']['first']['status'] = 'revoked'
        self.write_policy(policy)
        result = self.recheck(binding)
        self.assertEqual(result['outcome'], 'FAIL')
        self.assertIn('model-drift', result['reasons'])
        self.assertIn('policy-drift', result['reasons'])
        self.assertEqual(self.recheck(binding, task_id='task-2')['outcome'], 'FAIL')

    def test_recheck_is_incomplete_when_the_plan_no_longer_holds(self):
        self.ready()
        binding = self.plan()['binding']
        (self.config / 'settings.json').write_text('{"model": "other"}')
        result = self.recheck(binding)
        self.assertEqual((result['outcome'], result['reasons']),
                         ('INCOMPLETE', ['plan-not-reproducible', 'evidence-scope-mismatch']))
        for forged in ({}, dict(binding, extra=1), None, dict(binding, model=7)):
            self.assertEqual(self.recheck(forged)['reasons'], ['binding-invalid'])

    def test_served_claude_run_passes_only_on_authored_models(self):
        plan = self.served_plan()
        result = self.verify(plan, stream_path=self.stream(MODEL_A))
        self.assertEqual((result['outcome'], result['claim'], result['served_verified']),
                         ('PASS', 'served', True), result)
        result = self.verify(plan, stream_path=self.stream())  # init names the model only
        self.assertEqual((result['outcome'], result['claim']), ('INCOMPLETE', None))
        self.assertIn('observed-model-unknown', result['reasons'])
        result = self.verify(plan, stream_path=self.stream(MODEL_A, MODEL_B))
        self.assertEqual(result['outcome'], 'FAIL')
        self.assertIn('observed-model-mixed', result['reasons'])
        result = self.verify(plan, stream_path=self.stream(MODEL_A, usage=(MODEL_A, MODEL_B)))
        self.assertEqual(result['outcome'], 'INCOMPLETE')
        self.assertEqual(self.verify(plan)['reasons'], ['observation-missing'])

    def test_request_proof_run_claims_requested_only(self):
        self.ready()
        plan = self.plan()
        result = self.verify(plan, stream_path=self.stream(MODEL_A))
        self.assertEqual((result['outcome'], result['claim'], result['served_verified']),
                         ('PASS', 'requested', False), result)
        self.assertEqual(self.verify(plan, stream_path=self.stream(MODEL_B))['outcome'], 'FAIL')

    def test_verify_detects_drift_and_tampering(self):
        plan = self.served_plan()
        stream = self.stream(MODEL_A)
        forged = json.loads(json.dumps(plan))
        forged['selected']['model'] = forged['binding']['model'] = MODEL_B
        result = self.verify(forged, stream_path=stream)
        self.assertEqual((result['outcome'], result['reasons']),
                         ('FAIL', ['selection-record-mismatch']))
        self.executable.write_bytes(b'#!/bin/sh\nexit 2\n')
        result = self.verify(plan, stream_path=stream)
        self.assertEqual(result['outcome'], 'INCOMPLETE')
        self.assertEqual(result['reasons'],
                         ['selection-not-reproducible', 'client-executable-changed'])

    def test_controller_observation_must_name_the_controller_surface(self):
        self.ready()
        plan = self.plan()
        result = self.verify(plan, observation_path=self.observation(plan))
        self.assertEqual(result['outcome'], 'PASS', result)
        result = self.verify(plan, observation_path=self.observation(plan,
                                                                     surface='claude-cli'))
        self.assertEqual(result['outcome'], 'INCOMPLETE')
        self.assertIn('observation-surface-mismatch', result['reasons'])

    def test_reusable_fixture_plans_for_both_providers(self):
        for provider, role in (('claude', 'implement'), ('codex', 'review')):
            fixture = controller_fixture(self.routing, self.private_dir(self.root / provider),
                                         provider=provider, role=role)
            plan = self.routing.controller_plan(home=fixture['home'], **fixture['dispatch'])
            self.assertEqual(plan['decision'], 'PLAN_READY', plan)
            self.assertEqual(plan['request']['surface'], CONTROLLER)
            json.loads(json.dumps(plan))
            result = self.routing.controller_recheck(plan['binding'], home=fixture['home'],
                                                     **fixture['dispatch'])
            self.assertEqual(result['outcome'], 'PASS', result)


class PreviewSelectAndVerify(RoutingFixture):
    def test_preview_plans_without_a_binding_and_is_not_proof(self):
        self.write_policy()
        evidence = self.attended_evidence()
        request = self.write_request(self.request(mode='preview'))
        selection = self.routing.select(request, evidence, home=self.home)
        self.assertEqual((selection['decision'], selection['mode']), ('PLAN_READY', 'preview'))
        self.assertNotIn('binding', selection)
        path = self.write_private(self.work / 'selection.json', selection)
        result = self.routing.verify(path, request, evidence, home=self.home,
                                     observation_path=self.observation(selection))
        self.assertEqual((result['outcome'], result['reasons']),
                         ('INCOMPLETE', ['selection-preview-only']))

    def test_invalid_request_is_incomplete(self):
        self.write_policy()
        evidence = self.attended_evidence()
        for change in ({'unknown': 1}, {'version': 1}, {'mode': 'launch'},
                       {'surface': CONTROLLER}, {'surface': 'codex-cli'},
                       {'surface': 'claude-review'}, {'capabilities': TAG}):
            request = self.write_request(self.request(**change))
            selection = self.routing.select(request, evidence, home=self.home)
            self.assertEqual((selection['decision'], selection['reasons']),
                             ('INCOMPLETE', ['request-invalid']), change)

    def test_evidence_is_never_reused_across_surfaces(self):
        self.write_policy()
        request = self.write_request(self.request(surface='claude-agent'))
        for surface in ('claude-cli', CONTROLLER):
            selection = self.routing.select(request, self.attended_evidence(surface=surface),
                                            home=self.home)
            self.assertEqual((selection['decision'], selection['reasons']),
                             ('INCOMPLETE', ['evidence-surface-mismatch']), surface)
        selection = self.routing.select(request, self.attended_evidence(surface='claude-agent'),
                                        home=self.home)
        self.assertEqual(selection['decision'], 'PLAN_READY', selection)
        self.assertEqual(selection['request']['surface'], 'claude-agent')
        selection = self.routing.select(request, self.attended_evidence(surface='codex-cli'),
                                        home=self.home)
        self.assertEqual(selection['reasons'], ['capabilities-invalid'])

    def test_native_codex_review_is_its_own_surface(self):
        policy = self.policy(
            candidates={'reviewer': self.candidate('reviewer', MODEL_A, provider='codex',
                                                   role='review', effort=None,
                                                   proof='request')},
            routes={'codex': {'review': {'critical': ['reviewer']}}},
            controller={'enforce': []})
        self.write_policy(policy)
        request = self.write_request(self.request(provider='codex', role='review',
                                                  surface='codex-review'))
        evidence = self.attended_evidence(provider='codex', surface='codex-cli')
        selection = self.routing.select(request, evidence, home=self.home)
        self.assertEqual(selection['reasons'], ['evidence-surface-mismatch'])
        evidence = self.attended_evidence(provider='codex', surface='codex-review')
        selection = self.routing.select(request, evidence, home=self.home)
        self.assertEqual(selection['decision'], 'PLAN_READY', selection)

    def test_request_capabilities_are_bound_into_the_selection(self):
        self.write_policy()
        evidence = self.attended_evidence()
        moment = dt.datetime.now(dt.timezone.utc)
        first = self.routing.select(self.write_request(), evidence, home=self.home, now=moment)
        bare = self.routing.select(self.write_request(self.request(capabilities=[])), evidence,
                                   home=self.home, now=moment)
        self.assertEqual((first['decision'], bare['decision']), ('PLAN_READY', 'PLAN_READY'))
        self.assertNotEqual(first['digests']['selection_sha256'],
                            bare['digests']['selection_sha256'])
        missing = self.routing.select(
            self.write_request(self.request(capabilities=[TAG, 'vision'])), evidence,
            home=self.home)
        self.assertEqual(missing['reasons'], ['no-eligible-candidate'])
        self.assertEqual(missing['considered'][0]['reasons'], ['capability-missing'])

    def test_served_proof_passes_only_with_observed_model_and_effort(self):
        run = self.selected_run()
        result = self.check(run, self.observation(run[0]))
        self.assertEqual((result['outcome'], result['claim']), ('PASS', 'served'), result)
        result = self.check(run, self.observation(run[0], observed_model=None))
        self.assertEqual((result['outcome'], result['claim']), ('INCOMPLETE', None))
        self.assertIn('observed-model-unknown', result['reasons'])
        result = self.check(run, self.observation(run[0], observed_effort=None))
        self.assertEqual(result['outcome'], 'INCOMPLETE')
        self.assertIn('observed-effort-unknown', result['reasons'])
        result = self.check(run, self.observation(run[0], rerouted=None))
        self.assertEqual(result['outcome'], 'INCOMPLETE')
        self.assertIn('reroute-unknown', result['reasons'])

    def test_request_proof_never_claims_served(self):
        policy = self.policy()
        policy['candidates']['first']['proof'] = 'request'
        run = self.selected_run(policy)
        result = self.check(run, self.observation(run[0], observed_model=None,
                                                  observed_effort=None, adjusted_effort=None,
                                                  rerouted=None))
        self.assertEqual((result['outcome'], result['claim']), ('PASS', 'requested'), result)
        self.assertEqual(result['client_adjusted']['effort'], 'unknown')
        self.assertEqual(result['served_verified'], False)
        result = self.check(run, self.observation(run[0], observed_model=MODEL_B))
        self.assertEqual(result['outcome'], 'FAIL')
        result = self.check(run, self.observation(run[0], terminal='failed'))
        self.assertEqual(result['outcome'], 'INCOMPLETE')

    def test_contradictions_fail(self):
        run = self.selected_run()
        for change, reason in (({'observed_model': MODEL_B}, 'observed-model-mismatch'),
                               ({'requested_model': MODEL_B}, 'requested-model-mismatch'),
                               ({'requested_effort': 'low'}, 'requested-effort-mismatch'),
                               ({'adjusted_effort': 'low'}, 'effort-client-adjusted'),
                               ({'observed_effort': 'low'}, 'observed-effort-mismatch'),
                               ({'rerouted': True}, 'reroute-reported')):
            result = self.check(run, self.observation(run[0], **change))
            self.assertEqual(result['outcome'], 'FAIL', change)
            self.assertIn(reason, result['reasons'])

    def test_observation_of_another_selection_or_surface_is_not_reused(self):
        run = self.selected_run()
        result = self.check(run, self.observation(run[0], selection_sha256='0' * 64))
        self.assertEqual(result['outcome'], 'INCOMPLETE')
        self.assertIn('observation-not-bound', result['reasons'])
        result = self.check(run, self.observation(run[0], surface='claude-agent'))
        self.assertEqual(result['outcome'], 'INCOMPLETE')
        self.assertIn('observation-surface-mismatch', result['reasons'])
        result = self.check(run, self.observation(run[0], surface='codex-cli'))
        self.assertEqual(result['reasons'], ['observation-invalid'])

    def test_policy_revocation_after_selection_blocks_proof(self):
        run = self.selected_run()
        policy = self.policy()
        policy['candidates']['first']['status'] = 'revoked'
        self.write_policy(policy)
        result = self.check(run, self.observation(run[0]))
        self.assertEqual((result['outcome'], result['reasons']), ('INCOMPLETE', ['policy-drift']))

    def test_scope_drift_after_selection_blocks_proof(self):
        run = self.selected_run()
        observation = self.observation(run[0])
        self.executable.write_bytes(b'#!/bin/sh\nexit 2\n')
        result = self.check(run, observation)
        self.assertEqual(result['outcome'], 'INCOMPLETE')
        self.assertIn('selection-not-reproducible', result['reasons'])

    def test_workspace_drift_with_unchanged_input_files_blocks_proof(self):
        run = self.selected_run()
        observation = self.observation(run[0])
        (self.private_dir(self.cwd / '.claude') / 'settings.json').write_text('{"model": "x"}')
        result = self.check(run, observation)
        self.assertEqual(result['reasons'],
                         ['selection-not-reproducible', 'evidence-scope-mismatch'])

    def test_forged_route_upgrade_or_proof_fails(self):
        selection, path, request, evidence = self.selected_run()
        observation = self.observation(selection)
        for forge in ({'model': MODEL_B}, {'proof': 'request'}):
            forged = json.loads(json.dumps(selection))
            forged['selected'].update(forge)
            self.write_private(path, forged)
            result = self.routing.verify(path, request, evidence, home=self.home,
                                         observation_path=observation)
            self.assertEqual((result['outcome'], result['reasons']),
                             ('FAIL', ['selection-record-mismatch']), forge)

    def test_native_stream_proves_model_but_not_effort(self):
        selection, path, request, evidence = self.selected_run()
        result = self.routing.verify(path, request, evidence,
                                     stream_path=self.stream(MODEL_A), home=self.home)
        self.assertEqual(result['outcome'], 'INCOMPLETE', result)
        self.assertEqual(result['observed']['model'], MODEL_A)
        self.assertIn('observed-effort-unknown', result['reasons'])


class AttendedRequestProfile(RoutingFixture):
    """A version 2 attended request names one concrete profile directory. Null would bind
    the plan to the home default while the client follows its selector variable."""
    proof = 'request'
    SURFACES = (('claude', 'implement', 'claude-cli', 'CLAUDE_CONFIG_DIR', '.claude'),
                ('codex', 'implement', 'codex-cli', 'CODEX_HOME', '.codex'),
                ('codex', 'review', 'codex-review', 'CODEX_HOME', '.codex'))

    def default_profile_run(self, provider, role, surface, leaf):
        """(request, evidence path) with valid evidence of the home default profile."""
        default = self.private_dir(self.home / leaf)
        self.write_policy(self.policy(
            candidates={'only': self.candidate('only', MODEL_A, provider=provider, role=role,
                                               effort=None)},
            routes={provider: {role: {'critical': ['only']}}}, controller={'enforce': []}))
        evidence = self.write_private(self.work / 'evidence.json', evidence_fixture(
            self.routing, self.home, self.scope_args(provider=provider, config_dir=None),
            surface=surface))
        request = self.request(provider=provider, role=role, surface=surface)
        request['scope']['config_dir'] = str(default)
        return request, evidence

    def select(self, request, evidence) -> dict:
        return self.routing.select(self.write_request(request), evidence, home=self.home)

    def selectors(self, variable):
        return ({}, {variable: str(self.config)})

    def test_null_config_dir_is_refused_with_and_without_a_selector(self):
        for provider, role, surface, variable, leaf in self.SURFACES:
            request, evidence = self.default_profile_run(provider, role, surface, leaf)
            request['scope']['config_dir'] = None
            for selector in self.selectors(variable):
                with self.environment(**selector):
                    selection = self.select(request, evidence)
                self.assertEqual((selection['decision'], selection['reasons']),
                                 ('INCOMPLETE', ['request-invalid']), (surface, selector))
                self.assertIsNone(selection['selected'], (surface, selector))
                self.assertIsNone(selection['digests'], (surface, selector))
                self.assertNotIn('binding', selection)

    def test_missing_or_malformed_config_dir_is_refused(self):
        for provider, role, surface, variable, leaf in self.SURFACES:
            request, evidence = self.default_profile_run(provider, role, surface, leaf)
            del request['scope']['config_dir']
            shapes = [request]
            for value in ('', leaf, '~/' + leaf, 7, False):
                shapes.append(dict(request, scope=dict(request['scope'], config_dir=value)))
            for selector in self.selectors(variable):
                for shape in shapes:
                    with self.environment(**selector):
                        selection = self.select(shape, evidence)
                    self.assertEqual((selection['decision'], selection['reasons']),
                                     ('INCOMPLETE', ['request-invalid']),
                                     (surface, selector, shape['scope']))

    def test_explicit_config_dir_still_plans(self):
        for provider, role, surface, variable, leaf in self.SURFACES:
            request, evidence = self.default_profile_run(provider, role, surface, leaf)
            for selector in self.selectors(variable):
                with self.environment(**selector):
                    selection = self.select(request, evidence)
                self.assertEqual(selection['decision'], 'PLAN_READY', (surface, selection))
                self.assertEqual(selection['request']['surface'], surface)

    def test_verify_refuses_a_null_request_even_with_a_matching_retained_record(self):
        """A record minted before the rule (the schema check is bypassed to make one) names
        the same null request byte for byte. verify still refuses it."""
        for provider, role, surface, variable, leaf in self.SURFACES:
            request, evidence = self.default_profile_run(provider, role, surface, leaf)
            explicit = self.select(request, evidence)
            self.assertEqual(explicit['decision'], 'PLAN_READY', explicit)
            retained = self.write_private(self.work / 'selection.json', explicit)
            observation = self.observation(explicit, provider=provider)
            result = self.routing.verify(retained, self.work / 'request.json', evidence,
                                         observation_path=observation, home=self.home)
            self.assertEqual(result['outcome'], 'PASS', (surface, result))
            request['scope']['config_dir'] = None
            with mock.patch.object(self.routing, 'validate_request', dict):
                legacy = self.select(request, evidence)
            self.assertEqual(legacy['decision'], 'PLAN_READY', legacy)
            retained = self.write_private(self.work / 'selection.json', legacy)
            observation = self.observation(legacy, provider=provider)
            for selector in self.selectors(variable):
                with self.environment(**selector):
                    result = self.routing.verify(
                        retained, self.work / 'request.json', evidence,
                        observation_path=observation, home=self.home)
                self.assertEqual(result['outcome'], 'INCOMPLETE', (surface, selector, result))
                self.assertIn('request-invalid', result['reasons'], (surface, selector))

    def test_controller_and_scope_helper_keep_their_behavior(self):
        self.ready()
        plan = self.plan()
        self.assertEqual(plan['decision'], 'PLAN_READY', plan)
        self.assertEqual(plan['request']['surface'], CONTROLLER)
        self.private_dir(self.home / '.claude')
        self.write_evidence(evidence_fixture(self.routing, self.home,
                                             self.scope_args(config_dir=None)))
        self.assertEqual(self.plan(config_dir=None)['decision'], 'PLAN_READY')
        self.assertEqual(self.scope(config_dir=None)['state'], 'ok')
        self.assertNotEqual(self.scope(config_dir=None)['scope_sha256'],
                            self.scope()['scope_sha256'])


class NativeStreamContradictions(RoutingFixture):
    """Both verification entry points judge the same native streams alike."""

    def runs(self, provider='claude', proof='request'):
        """(entry point, verify callable) for one plan of the attended and controller path."""
        fixture = controller_fixture(self.routing, self.private_dir(self.root / 'native'),
                                     provider=provider, proof=proof)
        home, dispatch = fixture['home'], fixture['dispatch']
        if (provider, proof) != ('codex', 'served'):  # the controller refuses that plan
            plan = self.routing.controller_plan(home=home, **dispatch)
            self.assertEqual(plan['decision'], 'PLAN_READY', plan)
            yield 'controller', lambda stream: self.routing.controller_verify(
                plan, stream_path=stream, home=home, **dispatch)
        surface = f'{provider}-cli'
        scope = {key: dispatch[key] for key in ('config_dir', 'executable', 'cwd')}
        request = self.write_request(self.request(provider=provider, surface=surface,
                                                  scope=scope))
        evidence = self.write_private(self.work / 'evidence.json', evidence_fixture(
            self.routing, home, dict(scope, provider=provider, profile_id='profile-one'),
            surface=surface))
        selection = self.routing.select(request, evidence, home=home)
        self.assertEqual(selection['decision'], 'PLAN_READY', selection)
        path = self.write_private(self.work / 'selection.json', selection)
        yield 'attended', lambda stream: self.routing.verify(
            path, request, evidence, stream_path=stream, home=home)

    def codex_stream(self, *middle, **thread) -> Path:
        events = [{'type': 'thread.started', 'thread_id': 't', **thread}, *middle,
                  {'type': 'turn.completed'}]
        path = self.work / 'stream.jsonl'
        path.write_text(''.join(json.dumps(event) + '\n' for event in events))
        return path

    def claude_stream_with(self, event) -> Path:
        path = self.stream(MODEL_A)
        lines = path.read_text().splitlines()
        path.write_text('\n'.join([lines[0], json.dumps(event), *lines[1:]]) + '\n')
        return path

    def assert_each(self, runs, stream, outcome, reasons, claim=None):
        for name, verify in runs:
            with self.subTest(entry=name, reasons=reasons):
                result = verify(stream)
                self.assertEqual((result['outcome'], result['reasons'], result['claim'],
                                  result['served_verified']),
                                 (outcome, reasons, claim, claim == 'served'), result)

    def test_codex_reroute_event_fails(self):
        runs = list(self.runs('codex'))
        for event in ({'type': 'model.rerouted'},
                      {'type': 'item.completed', 'item': {'type': 'model_reroute'}}):
            self.assert_each(runs, self.codex_stream(event), 'FAIL', ['reroute-reported'])

    def test_codex_configured_model_must_be_the_selected_one(self):
        runs = list(self.runs('codex'))
        self.assert_each(runs, self.codex_stream(model=MODEL_B), 'FAIL',
                         ['configured-model-mismatch'])
        self.assert_each(runs, self.codex_stream(model='<other>'), 'INCOMPLETE',
                         ['configured-model-unrecognized'])
        self.assert_each(runs, self.codex_stream(model=MODEL_A), 'PASS', [], 'requested')

    def test_ordinary_codex_stream_names_no_model(self):
        prose = {'type': 'item.completed', 'item': {
            'type': 'agent_message', 'text': f'model.rerouted fallback model {MODEL_B}'}}
        stream = self.codex_stream(prose)
        for name, verify in self.runs('codex'):
            with self.subTest(entry=name):
                result = verify(stream)
                self.assertEqual((result['outcome'], result['claim']), ('PASS', 'requested'))
                observed = result['observed']
                self.assertEqual([observed[key] for key in
                                  ('model', 'configured_model', 'usage_models', 'rerouted')],
                                 [None] * 4)

    def test_configured_model_never_satisfies_served_proof(self):
        runs = list(self.runs('codex', 'served'))
        self.assert_each(runs, self.codex_stream(model=MODEL_A), 'INCOMPLETE',
                         ['observed-model-unknown'])

    def test_claude_reroute_event_fails_even_when_the_selected_model_authored(self):
        runs = list(self.runs(proof='served'))
        self.assert_each(runs, self.claude_stream_with(
            {'type': 'system', 'subtype': 'model_fallback'}), 'FAIL', ['reroute-reported'])
        self.assert_each(runs, self.stream(MODEL_A), 'PASS', [], 'served')

    def test_claude_configured_model_must_be_the_selected_one(self):
        runs = list(self.runs())
        self.assert_each(runs, self.stream(init=MODEL_B), 'FAIL', ['configured-model-mismatch'])
        self.assert_each(runs, self.stream(MODEL_A, init=MODEL_B), 'FAIL',
                         ['configured-model-mismatch', 'configured-model-differs'])

    def test_claude_usage_without_an_authored_model_is_a_gap_not_an_identity(self):
        runs = list(self.runs())
        for usage in ((MODEL_B,), (MODEL_A,)):
            stream = self.stream(usage=usage)
            self.assert_each(runs, stream, 'INCOMPLETE', ['usage-without-executed-model'])
            observed = runs[0][1](stream)['observed']
            self.assertEqual((observed['model'], observed['executed_models'],
                              observed['usage_models']), (None, [], list(usage)))


class PortablePreferences(RoutingFixture):
    def test_preferences_are_inactive_and_carry_no_authority(self):
        self.ready()
        preferences = self.routing.preferences(home=self.home)
        self.assertEqual(preferences['active'], False)
        self.assertEqual(preferences['preferences']['claude']['implement']['critical'],
                         [{'model': MODEL_A, 'effort': 'high'},
                          {'model': MODEL_B, 'effort': 'high'}])
        text = json.dumps(preferences)
        self.assertNotIn(str(self.root), text)
        self.assertIsNone(re.search(r'[0-9a-f]{64}', text))
        for word in ('approval', 'owner', 'first', 'sha256', 'evaluation', ACCOUNT,
                     'activation'):
            self.assertNotIn(word, text)

    def test_preferences_cannot_serve_as_a_policy(self):
        self.ready()
        self.write_policy(self.routing.preferences(home=self.home))
        self.assertEqual(self.routing.status(home=self.home)['state'], 'invalid')
        self.assertEqual(self.plan()['decision'], 'INCOMPLETE')

    def test_example_is_valid_inactive_and_approves_nothing(self):
        example = json.loads(EXAMPLE.read_text())
        self.assertIs(example['active'], False)
        self.assertIsNone(example['activation'])
        self.assertEqual({item['status'] for item in example['candidates'].values()},
                         {'candidate'})
        self.assertEqual(example['controller']['enforce'], [])
        self.write_policy(example)
        status = self.routing.status(home=self.home)
        self.assertEqual((status['state'], status['version']), ('inactive', 2))
        self.assertEqual(self.plan()['decision'], 'INHERIT')
        self.write_policy(dict(example, active=True))
        self.assertEqual(self.routing.status(home=self.home)['state'], 'invalid')

    def test_fixture_documents_round_trip_as_json(self):
        self.write_policy()
        documents = ((self.routing.validate_policy, self.policy()),
                     (self.routing.validate_request, self.request()),
                     (self.routing.validate_evidence, self.evidence()),
                     (self.routing.validate_evidence, self.evidence(surface='claude-cli')))
        for validate, document in documents:
            self.assertEqual(validate(json.loads(json.dumps(document))), document)


if __name__ == '__main__':
    unittest.main()
