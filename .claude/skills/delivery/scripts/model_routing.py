#!/usr/bin/env python3
"""Strict version 2 model routing for attended delivery and the opt-in controller.

Pure decision API (standard library only, Python 3.11+). Nothing here invokes a provider,
runs an executable, discovers accounts, reads credentials, changes a model, effort, approval
or default, or writes a file. Results are JSON-serializable and carry reason codes only,
never a host path or a verbatim error. The version 1 helper (model_policy.py) is unchanged
and remains the legacy interface. This module reuses its private-file and stream conventions.

Owner policy (the same single file, ~/.config/sdlc/model-policy.json, mode within 0600)
    {"version": 2, "active": bool,
     "evidence_max_age_seconds": 60..604800, "evaluation_max_age_seconds": 3600..31536000,
     "candidates": {ID: {"provider": "claude|codex", "model": concrete ID,
                         "effort": level or null, "proof": "served|request",
                         "status": "candidate|approved|revoked",
                         "evaluation": null or {"path", "sha256", "suite", "role",
                                                "effort", "evaluated_at"},
                         "approval": null or {"by", "at", "cost_reviewed": true}}},
     "routes": {PROVIDER: {ROLE: {RISK: [candidate IDs in owner order]}}},
     "controller": {"enforce": [{"provider", "role", "risk": null or RISK}]}}
    Every schema is closed. An approved candidate needs an evaluation bound to its effort and
    an approval with cost_reviewed true. "active" turns on attended selection. The separate
    "controller.enforce" list opts single provider and role pairs in to controller
    enforcement, at critical risk unless the entry names another class. Order is owner data.
    No model name, order, price or successor is built in.

Request (private file, version 2)
    {"version": 2, "task_id", "source": {"kind", "value"}, "declared_by", "provider", "role",
     "risk", "mode": "preview|enforce", "profile_id",
     "scope": {"config_dir": absolute or null, "executable": absolute, "cwd": absolute}}

Capability evidence (private file, version 2, one provider profile on one machine)
    {"version": 2, "provider", "profile_id", "observed_at", "observed_by",
     "client_version": text or null, "scope_sha256", "account": "owner-confirmed|unknown",
     "billing": "owner-confirmed|unknown", "model_control", "effort_control",
     "models": {ID: {"available": bool|null, "resolves_to": ID|null, "efforts": [..]|null}}}
    scope_sha256 comes from scope(). select and controller_plan recompute it locally on every
    call, so a changed executable, settings file, profile or machine denies the plan. The
    controller reads this file from evidence_path(provider, profile_id) in the owner HOME.

Observation (retained file, version 2)
    {"version": 2, "selection_sha256", "provider", "observed_by", "requested_model",
     "requested_effort", "adjusted_effort", "observed_model", "observed_effort",
     "rerouted": bool|null, "terminal"}

API
    status(), preferences(), scope(), evidence_path(), select(), verify(), controller_plan().
    select never launches. "preview" plans beside existing behavior and is never proof.
    "enforce" adds the binding a launch path must apply. verify reports requested,
    client_adjusted and observed separately. proof "served" passes only with an observed
    served model and any chosen effort. proof "request" passes without contradictions and
    claims "requested" only.
"""
from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import importlib.util
import os
from pathlib import Path
import platform
import pwd
import stat
import sys

sys.dont_write_bytecode = True  # read-only tool: never leave bytecode beside installed sources
RUNTIME_DIR = Path(__file__).resolve().parent


def _load_sibling(name: str, filename: str):
    """Load a co-located module by exact path under a private name, once per interpreter."""
    path = RUNTIME_DIR / filename
    loaded = sys.modules.get(name)
    location = getattr(loaded, '__file__', None)
    if location and Path(location).resolve() == path:
        return loaded
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f'{filename} is not loadable')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


legacy = _load_sibling('sdlc_model_routing_legacy', 'model_policy.py')
inputs = legacy.inputs
InputError = inputs.InputError

SELECTION_SCHEMA = 'sdlc-model-selection/v2'
RUN_CHECK_SCHEMA = 'sdlc-model-run-check/v2'
STATUS_SCHEMA = 'sdlc-model-routing-status/v2'
SCOPE_SCHEMA = 'sdlc-model-scope/v2'
PREFERENCES_SCHEMA = 'sdlc-model-preferences/v2'
VERSION = 2
PROVIDERS = inputs.PROVIDERS
ROLES = legacy.ROLES
CONTROLLER_ROLES = ('implement', 'review')
RISKS = legacy.RISKS
DEFAULT_CONTROLLER_RISK = 'critical'
MODES = ('preview', 'enforce')
PROOFS = ('served', 'request')
ATTESTATIONS = ('owner-confirmed', 'unknown')
EVIDENCE_PARTS = ('.config', 'sdlc', 'model-evidence')
POLICY_KEYS = ('version', 'active', 'evidence_max_age_seconds', 'evaluation_max_age_seconds',
               'candidates', 'routes', 'controller')
CANDIDATE_KEYS = ('provider', 'model', 'effort', 'proof', 'status', 'evaluation', 'approval')
EVALUATION_KEYS = ('path', 'sha256', 'suite', 'role', 'effort', 'evaluated_at')
APPROVAL_KEYS = ('by', 'at', 'cost_reviewed')
ENFORCE_KEYS = ('provider', 'role', 'risk')
REQUEST_KEYS = ('version', 'task_id', 'source', 'declared_by', 'provider', 'role', 'risk',
                'mode', 'profile_id', 'scope')
SCOPE_KEYS = ('config_dir', 'executable', 'cwd')
EVIDENCE_KEYS = ('version', 'provider', 'profile_id', 'observed_at', 'observed_by',
                 'client_version', 'scope_sha256', 'account', 'billing', 'model_control',
                 'effort_control', 'models')
OBSERVATION_KEYS = ('version', 'selection_sha256', 'provider', 'observed_by',
                    'requested_model', 'requested_effort', 'adjusted_effort', 'observed_model',
                    'observed_effort', 'rerouted', 'terminal')
SELECTION_KEYS = ('schema', 'decided_at', 'decision', 'reasons', 'mode', 'policy', 'request',
                  'capabilities', 'selected', 'considered', 'digests', 'executed',
                  'limitations')
# Retained fields that are a pure function of the digest-bound inputs.
SELECTION_DERIVED = ('decision', 'reasons', 'mode', 'policy', 'request', 'capabilities',
                     'selected', 'considered', 'digests', 'executed', 'binding')
# Provider settings whose content can change the effective model. Only digests are kept.
PROFILE_SETTINGS = {'claude': ('settings.json',), 'codex': ('config.toml',)}
WORKSPACE_SETTINGS = {'claude': ('.claude/settings.json', '.claude/settings.local.json'),
                      'codex': ('.codex/config.toml',)}
MAX_SETTINGS_BYTES = 1 << 20
MAX_EXECUTABLE_BYTES = 1 << 30
LIMITATIONS = (
    'trusted inputs, not authentication: private-file checks and digests are no signature, '
    'sandbox or boundary against the same OS user',
    'PLAN_READY is a plan: this module launches nothing and renders no flags',
    'the scope digest is a local attestation built from the host name, platform, user id, '
    'executable bytes and provider settings files; it is not hardware or account proof, and '
    'environment overrides and managed settings are outside it',
    'account, billing and client version are owner statements in the evidence file; unknown '
    'is never guessed from a profile or file name and always denies the plan',
    'the evaluation suite, role, effort and date are owner declarations bound to a pinned '
    'artifact digest; whether its tasks cover the routed work is the owner\'s judgment',
    'proof "request" shows the selected request was planned and nothing observed '
    'contradicted it; it never shows the served model or an unobserved effort',
    'a native stream carries no requested flags and no effort; the caller links the actual '
    'argv and raw log to the execution receipt',
    'a verify result is evidence about one run, not acceptance of the work',
)


# ---- primitives -------------------------------------------------------------------

def _owner_home(home) -> str:
    """The owner HOME from the account database, so a provider HOME override is ignored."""
    return os.fspath(home) if home is not None else pwd.getpwuid(os.geteuid()).pw_dir


def _policy_file(home) -> Path:
    return Path(_owner_home(home), *legacy.POLICY_PARTS)


def evidence_path(provider: str, profile_id: str, *, home=None) -> Path:
    """Where the controller expects the capability evidence of one provider profile."""
    inputs._enum(provider, PROVIDERS, 'provider')
    inputs._match(profile_id, inputs.SAFE_ID, 'profile_id')
    return Path(_owner_home(home), *EVIDENCE_PARTS, f'{provider}.{profile_id}.json')


def _optional(value, check, *args):
    return None if value is None else check(value, *args)


def _machine_parts() -> tuple:
    return (platform.node(), platform.machine(), platform.system(), str(os.geteuid()))


def _text_digest(*parts: str) -> str:
    return hashlib.sha256('\0'.join(parts).encode('utf-8', 'surrogatepass')).hexdigest()


def _executable_digest(path: str) -> str:
    """sha256 of the resolved executable bytes, streamed. The file is never run."""
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    try:
        fd = os.open(os.path.realpath(path), flags)
    except OSError as err:
        raise InputError('file', 'executable unreadable') from err
    digest, total = hashlib.sha256(), 0
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise InputError('file', 'executable must be a regular file')
        while chunk := os.read(fd, 1 << 20):
            total += len(chunk)
            if total > MAX_EXECUTABLE_BYTES:
                raise InputError('file', 'executable exceeds the size limit')
            digest.update(chunk)
    except OSError as err:
        raise InputError('file', 'executable unreadable') from err
    finally:
        os.close(fd)
    return digest.hexdigest()


def _settings_digest(directory: str, names) -> str:
    """One digest over named settings files. A missing file is recorded as absent."""
    states = []
    for name in names:
        path = os.path.join(directory, name)
        if not os.path.lexists(path):
            states.append('absent')
            continue
        raw = inputs._read_regular(os.path.realpath(path), 'settings', MAX_SETTINGS_BYTES)
        states.append(hashlib.sha256(raw).hexdigest())
    return _text_digest(*names, *states)


def _scope_components(provider, profile_id, config_dir, executable, cwd, home) -> dict:
    inputs._enum(provider, PROVIDERS, 'provider')
    inputs._match(profile_id, inputs.SAFE_ID, 'profile_id')
    inputs._abs_path(executable, 'executable')
    inputs._abs_path(cwd, 'cwd')
    if config_dir is None:
        config_dir = os.path.join(_owner_home(home), inputs.DEFAULT_CONFIG[provider][1])
    inputs._abs_path(config_dir, 'config_dir')
    if not os.path.isdir(cwd):
        raise InputError('path', 'cwd is not a directory')
    return {'machine_sha256': _text_digest('sdlc-machine-v2', *_machine_parts()),
            'profile_sha256': _text_digest('sdlc-profile-v2', provider, profile_id),
            'executable_sha256': _executable_digest(executable),
            'settings_sha256': _settings_digest(config_dir, PROFILE_SETTINGS[provider]),
            'workspace_sha256': _settings_digest(cwd, WORKSPACE_SETTINGS[provider])}


def scope(*, provider, profile_id, config_dir, executable, cwd, home=None) -> dict:
    """Nonsecret fingerprint of the current machine, profile, executable and settings.

    The owner copies scope_sha256 into the capability evidence after checking the profile.
    Every strict decision recomputes it. Only digests are returned, never a path or content."""
    record = {'schema': SCOPE_SCHEMA, 'state': 'unknown', 'reasons': ['scope-unknown'],
              'scope_sha256': None, 'components': None,
              'trust': 'local host attestation, not hardware, account or billing proof'}
    try:
        components = _scope_components(provider, profile_id, config_dir, executable, cwd, home)
    except (InputError, OSError):
        return record
    digest = inputs.canonical_digest({'schema': SCOPE_SCHEMA, **components})
    return dict(record, state='ok', reasons=[], scope_sha256=digest, components=components)


# ---- schemas ----------------------------------------------------------------------

def _validate_candidate(candidate, where: str) -> None:
    inputs._fields(candidate, CANDIDATE_KEYS, where)
    inputs._enum(candidate['provider'], PROVIDERS, f'{where}.provider')
    legacy._model(candidate['model'], f'{where}.model')
    effort = _optional(candidate['effort'], inputs._match, legacy.TOKEN, f'{where}.effort')
    inputs._enum(candidate['proof'], PROOFS, f'{where}.proof')
    status = inputs._enum(candidate['status'], legacy.STATUSES, f'{where}.status')
    evaluation, approval = candidate['evaluation'], candidate['approval']
    if evaluation is not None:
        inputs._fields(evaluation, EVALUATION_KEYS, f'{where}.evaluation')
        inputs._abs_path(evaluation['path'], f'{where}.evaluation.path')
        inputs._match(evaluation['sha256'], inputs.DIGEST, f'{where}.evaluation.sha256')
        inputs._match(evaluation['suite'], legacy.TOKEN, f'{where}.evaluation.suite')
        inputs._enum(evaluation['role'], ROLES, f'{where}.evaluation.role')
        _optional(evaluation['effort'], inputs._match, legacy.TOKEN,
                  f'{where}.evaluation.effort')
        if evaluation['effort'] != effort:
            raise InputError('schema', f'{where}.evaluation.effort must equal the effort')
        legacy._moment(evaluation['evaluated_at'], f'{where}.evaluation.evaluated_at')
    if approval is not None:
        inputs._fields(approval, APPROVAL_KEYS, f'{where}.approval')
        inputs._text(approval['by'], f'{where}.approval.by', limit=200)
        inputs._timestamp(approval['at'], f'{where}.approval.at')
        inputs._bool(approval['cost_reviewed'], f'{where}.approval.cost_reviewed')
    if status == 'approved' and (evaluation is None or approval is None
                                 or not approval['cost_reviewed']):
        raise InputError('unauthorized', f'{where} is approved without an evaluation and an '
                                         'approval that reviewed cost')
    if status == 'candidate' and approval is not None:
        raise InputError('unauthorized', f'{where} is a candidate carrying an approval')


def _keyed(value, allowed, where: str) -> dict:
    if type(value) is not dict or not set(value) <= set(allowed):
        raise InputError('schema', f'{where} must be an object keyed by {list(allowed)}')
    return value


def _validate_routes(routes, candidates: dict) -> None:
    for provider, roles in _keyed(routes, PROVIDERS, 'policy.routes').items():
        for role, risks in _keyed(roles, ROLES, f'policy.routes.{provider}').items():
            for risk, route in _keyed(risks, RISKS, f'policy.routes.{provider}.{role}').items():
                where = f'policy.routes.{provider}.{role}.{risk}'
                ids = inputs._list(route, where, min_len=1, max_len=legacy.MAX_ROUTE)
                for item in inputs._unique(
                        [inputs._match(item, inputs.SAFE_ID, f'{where}[]') for item in ids],
                        where):
                    if candidates.get(item, {}).get('provider') != provider:
                        raise InputError('unauthorized', f'{where} names a candidate that is '
                                                         'unknown or of another provider')


def _validate_controller(controller, routes: dict) -> None:
    inputs._fields(controller, ('enforce',), 'policy.controller')
    entries = inputs._list(controller['enforce'], 'policy.controller.enforce', max_len=8)
    pairs = []
    for entry in entries:
        inputs._fields(entry, ENFORCE_KEYS, 'policy.controller.enforce[]')
        provider = inputs._enum(entry['provider'], PROVIDERS, 'enforce.provider')
        role = inputs._enum(entry['role'], CONTROLLER_ROLES, 'enforce.role')
        risk = _optional(entry['risk'], inputs._enum, RISKS, 'enforce.risk')
        if not routes.get(provider, {}).get(role, {}).get(risk or DEFAULT_CONTROLLER_RISK):
            raise InputError('schema', 'policy.controller.enforce names a pair with no route')
        pairs.append(f'{provider}/{role}')
    inputs._unique(pairs, 'policy.controller.enforce')


def validate_policy(data) -> dict:
    """Validate an owner routing policy (closed schema, version 2) and return a deep copy."""
    inputs._fields(data, POLICY_KEYS, 'policy')
    if type(data['version']) is not int or data['version'] != VERSION:
        raise InputError('unsupported', 'policy.version must be the integer 2')
    inputs._bool(data['active'], 'policy.active')
    inputs._int(data['evidence_max_age_seconds'], 60, 604800, 'policy.evidence_max_age_seconds')
    inputs._int(data['evaluation_max_age_seconds'], 3600, 31536000,
                'policy.evaluation_max_age_seconds')
    candidates = data['candidates']
    if type(candidates) is not dict or len(candidates) > legacy.MAX_BINDINGS:
        raise InputError('schema', 'policy.candidates must be a bounded object')
    for candidate_id, candidate in candidates.items():
        inputs._match(candidate_id, inputs.SAFE_ID, 'policy.candidates key')
        _validate_candidate(candidate, f'policy.candidates.{candidate_id}')
    _validate_routes(data['routes'], candidates)
    _validate_controller(data['controller'], data['routes'])
    return copy.deepcopy(data)


def _validate_core(data, where: str) -> None:
    """Fields shared by a request file and the controller's in-memory declaration."""
    inputs._match(data['task_id'], inputs.SAFE_ID, f'{where}.task_id')
    source = inputs._fields(data['source'], legacy.SOURCE_KEYS, f'{where}.source')
    kind = inputs._enum(source['kind'], tuple(legacy.SOURCE_KINDS), f'{where}.source.kind')
    inputs._match(source['value'], legacy.SOURCE_KINDS[kind], f'{where}.source.value')
    inputs._text(data['declared_by'], f'{where}.declared_by', limit=200)
    inputs._enum(data['provider'], PROVIDERS, f'{where}.provider')
    inputs._enum(data['role'], ROLES, f'{where}.role')
    inputs._enum(data['risk'], RISKS, f'{where}.risk')
    inputs._enum(data['mode'], MODES, f'{where}.mode')
    inputs._match(data['profile_id'], inputs.SAFE_ID, f'{where}.profile_id')
    paths = inputs._fields(data['scope'], SCOPE_KEYS, f'{where}.scope')
    _optional(paths['config_dir'], inputs._abs_path, f'{where}.scope.config_dir')
    inputs._abs_path(paths['executable'], f'{where}.scope.executable')
    inputs._abs_path(paths['cwd'], f'{where}.scope.cwd')


def validate_request(data) -> dict:
    """Validate a coordinator task declaration (closed schema, version 2)."""
    inputs._fields(data, REQUEST_KEYS, 'request')
    if type(data['version']) is not int or data['version'] != VERSION:
        raise InputError('unsupported', 'request.version must be the integer 2')
    _validate_core(data, 'request')
    return copy.deepcopy(data)


def validate_evidence(data) -> dict:
    """Validate capability evidence of one provider profile (closed schema, version 2)."""
    inputs._fields(data, EVIDENCE_KEYS, 'capabilities')
    if type(data['version']) is not int or data['version'] != VERSION:
        raise InputError('unsupported', 'capabilities.version must be the integer 2')
    inputs._enum(data['provider'], PROVIDERS, 'capabilities.provider')
    inputs._match(data['profile_id'], inputs.SAFE_ID, 'capabilities.profile_id')
    legacy._moment(data['observed_at'], 'capabilities.observed_at')
    inputs._text(data['observed_by'], 'capabilities.observed_by', limit=200)
    _optional(data['client_version'], inputs._text, 'capabilities.client_version')
    inputs._match(data['scope_sha256'], inputs.DIGEST, 'capabilities.scope_sha256')
    inputs._enum(data['account'], ATTESTATIONS, 'capabilities.account')
    inputs._enum(data['billing'], ATTESTATIONS, 'capabilities.billing')
    inputs._enum(data['model_control'], legacy.MODEL_CONTROLS, 'capabilities.model_control')
    inputs._enum(data['effort_control'], legacy.EFFORT_CONTROLS, 'capabilities.effort_control')
    models = data['models']
    if type(models) is not dict or len(models) > legacy.MAX_EVIDENCE_MODELS:
        raise InputError('schema', 'capabilities.models must be a bounded object')
    for model, entry in models.items():
        legacy._model(model, 'capabilities.models key')
        inputs._fields(entry, legacy.EVIDENCE_MODEL_KEYS, 'capabilities.models entry')
        _optional(entry['available'], inputs._bool, 'available')
        _optional(entry['resolves_to'], legacy._model, 'resolves_to')
        _optional(entry['efforts'], legacy._tags, 'efforts')
    return copy.deepcopy(data)


def validate_observation(data) -> dict:
    """Validate a host observation of one run (closed schema, version 2)."""
    inputs._fields(data, OBSERVATION_KEYS, 'observation')
    if type(data['version']) is not int or data['version'] != VERSION:
        raise InputError('unsupported', 'observation.version must be the integer 2')
    inputs._match(data['selection_sha256'], inputs.DIGEST, 'observation.selection_sha256')
    inputs._enum(data['provider'], PROVIDERS, 'observation.provider')
    inputs._text(data['observed_by'], 'observation.observed_by', limit=200)
    for key in ('requested_model', 'observed_model'):
        _optional(data[key], legacy._model, f'observation.{key}')
    for key in ('requested_effort', 'adjusted_effort', 'observed_effort'):
        _optional(data[key], inputs._match, legacy.TOKEN, f'observation.{key}')
    _optional(data['rerouted'], inputs._bool, 'observation.rerouted')
    inputs._enum(data['terminal'], legacy.TERMINALS, 'observation.terminal')
    return copy.deepcopy(data)


# ---- owner policy -------------------------------------------------------------------

def load_policy(home=None) -> dict:
    """{'state': missing|invalid|inactive|active, 'version', 'policy', 'sha256'}. The file is
    re-read on every call, so a revocation or rollback applies to the next decision."""
    state = {'state': 'invalid', 'version': None, 'policy': None, 'sha256': None}
    path = _policy_file(home)
    try:
        os.lstat(path)
    except FileNotFoundError:
        return dict(state, state='missing')
    except OSError:
        return state
    try:
        raw = inputs._read_regular(inputs.private_file(path), 'model policy',
                                   legacy.MAX_POLICY_BYTES, 0o600)
        state['sha256'] = hashlib.sha256(raw).hexdigest()
        data = inputs._parse_json(raw, 'model policy')
        version = data.get('version') if type(data) is dict else None
        if type(version) is int and version == 1:
            policy = legacy.validate_policy(data)
        else:
            policy = validate_policy(data)
    except InputError:
        return state
    return dict(state, state='active' if policy['active'] else 'inactive',
                version=policy['version'], policy=policy)


def _policy_summary(state: dict) -> dict:
    return {'state': state['state'], 'version': state['version'], 'sha256': state['sha256']}


def _enforced(policy: dict) -> list:
    return [dict(entry, risk=entry['risk'] or DEFAULT_CONTROLLER_RISK)
            for entry in policy['controller']['enforce']]


def status(*, home=None) -> dict:
    """Read-only state of the owner policy and its controller opt-ins."""
    state = load_policy(home)
    record = {'schema': STATUS_SCHEMA, **_policy_summary(state), 'controller_enforce': [],
              'candidates': None, 'limitations': list(LIMITATIONS)}
    if state['version'] != VERSION:
        return record
    policy = state['policy']
    counts = {name: 0 for name in legacy.STATUSES}
    for candidate in policy['candidates'].values():
        counts[candidate['status']] += 1
    enforced = _enforced(policy) if state['state'] == 'active' else []
    return dict(record, controller_enforce=enforced, candidates=counts)


def preferences(*, home=None) -> dict:
    """Portable ordering of models and efforts for another laptop. It is inactive data with
    no approval, evidence, digest, path, label or setting, and it is not a valid policy."""
    state = load_policy(home)
    record = {'schema': PREFERENCES_SCHEMA, 'active': False, 'authority': 'none',
              'preferences': {}}
    if state['version'] != VERSION:
        return record
    policy = state['policy']
    for provider, roles in policy['routes'].items():
        for role, risks in roles.items():
            for risk, route in risks.items():
                entries = [{'model': policy['candidates'][item]['model'],
                            'effort': policy['candidates'][item]['effort']} for item in route]
                record['preferences'].setdefault(provider, {}).setdefault(role, {})[risk] = entries
    return record


# ---- decision -----------------------------------------------------------------------

def _evaluation_reasons(candidate: dict, role: str, policy: dict, now) -> list[str]:
    evaluation = candidate['evaluation']
    reasons = []
    if evaluation['role'] != role:
        reasons.append('evaluation-role-mismatch')
    evaluated_at = legacy._moment(evaluation['evaluated_at'], 'evaluated_at')
    if evaluated_at > now + inputs.CLOCK_SKEW:
        reasons.append('evaluation-future')
    elif (now - evaluated_at).total_seconds() > policy['evaluation_max_age_seconds']:
        reasons.append('evaluation-stale')
    artifact = legacy.check_evaluation({'path': evaluation['path'],
                                        'sha256': evaluation['sha256'],
                                        'model': candidate['model']})
    return reasons + ([artifact] if artifact else [])


def candidate_reasons(candidate: dict, role: str, evidence: dict, policy: dict, now) -> list:
    """Every reason one candidate is not eligible now (empty when eligible)."""
    if candidate['status'] != 'approved':
        return [f'candidate-{candidate["status"]}']
    reasons = _evaluation_reasons(candidate, role, policy, now)
    seen = evidence['models'].get(candidate['model'])
    if seen is None:
        reasons.append('model-support-unknown')
    else:
        if seen['available'] is None:
            reasons.append('availability-unknown')
        elif not seen['available']:
            reasons.append('model-unavailable')
        if seen['resolves_to'] is None:
            reasons.append('model-resolution-unknown')
        elif seen['resolves_to'] != candidate['model']:
            reasons.append('model-alias-mismatch')
    effort = candidate['effort']
    if effort is not None:
        if evidence['effort_control'] != 'per-invocation':
            reasons.append('effort-control-unsupported')
        elif seen is None or seen['efforts'] is None:
            reasons.append('effort-support-unknown')
        elif effort not in seen['efforts']:
            reasons.append('effort-unsupported')
    return reasons


def _evidence_reason(policy: dict, request: dict, evidence, scope_sha, now) -> str | None:
    """The first reason the host evidence cannot support any plan for this request."""
    if evidence is None:
        return 'capabilities-missing'
    if evidence['provider'] != request['provider']:
        return 'evidence-provider-mismatch'
    if evidence['profile_id'] != request['profile_id']:
        return 'evidence-profile-mismatch'
    if scope_sha is None:
        return 'scope-unknown'
    if evidence['scope_sha256'] != scope_sha:
        return 'evidence-scope-mismatch'
    observed_at = legacy._moment(evidence['observed_at'], 'observed_at')
    if observed_at > now + inputs.CLOCK_SKEW:
        return 'evidence-future'
    if (now - observed_at).total_seconds() > policy['evidence_max_age_seconds']:
        return 'evidence-stale'
    if evidence['client_version'] is None:
        return 'client-version-unknown'
    if evidence['account'] != 'owner-confirmed':
        return 'account-unknown'
    if evidence['billing'] != 'owner-confirmed':
        return 'billing-unknown'
    if evidence['model_control'] != 'per-invocation':
        return f'surface-{evidence["model_control"]}'
    return None


def decide(policy: dict, request: dict, evidence, scope_sha, now) -> dict:
    """Decision for an active validated policy. Only the request's provider, role, exact risk
    class and profile are used, in owner order. No other class, profile or account is tried."""
    blocked = _evidence_reason(policy, request, evidence, scope_sha, now)
    if blocked:
        return {'decision': 'INCOMPLETE', 'reasons': [blocked], 'selected': None,
                'considered': []}
    route = (policy['routes'].get(request['provider'], {}).get(request['role'], {})
             .get(request['risk']) or [])
    if not route:
        return {'decision': 'INCOMPLETE', 'reasons': ['no-route'], 'selected': None,
                'considered': []}
    considered = []
    for index, candidate_id in enumerate(route):
        candidate = policy['candidates'][candidate_id]
        reasons = candidate_reasons(candidate, request['role'], evidence, policy, now)
        considered.append({'candidate': candidate_id, 'eligible': not reasons,
                           'reasons': reasons})
        if not reasons:
            selected = {'candidate': candidate_id, 'provider': candidate['provider'],
                        'model': candidate['model'], 'effort': candidate['effort'],
                        'proof': candidate['proof'], 'fallback': index > 0,
                        'route_index': index, 'suite': candidate['evaluation']['suite'],
                        'evaluation_sha256': candidate['evaluation']['sha256']}
            return {'decision': 'PLAN_READY', 'reasons': ['fallback-candidate'] if index else [],
                    'selected': selected, 'considered': considered}
    return {'decision': 'INCOMPLETE', 'reasons': ['no-eligible-candidate'], 'selected': None,
            'considered': considered}


def _record(now, state: dict) -> dict:
    return {'schema': SELECTION_SCHEMA, 'decided_at': legacy._stamp(now),
            'decision': 'INCOMPLETE', 'reasons': [], 'mode': None,
            'policy': _policy_summary(state), 'request': None, 'capabilities': None,
            'selected': None, 'considered': [], 'digests': None, 'executed': False,
            'limitations': list(LIMITATIONS)}


def _plan(record: dict, state: dict, request: dict, request_sha: str, evidence,
          evidence_sha, now) -> dict:
    """Fill one record from validated inputs. The scope is recomputed here on every call."""
    paths = request['scope']
    scope_sha = scope(provider=request['provider'], profile_id=request['profile_id'],
                      home=state['home'], **paths)['scope_sha256']
    summary = {key: request[key] for key in ('task_id', 'source', 'provider', 'role', 'risk',
                                             'mode', 'profile_id')}
    record.update(mode=request['mode'],
                  request=dict(summary, scope_sha256=scope_sha, sha256=request_sha))
    if evidence is not None:
        record['capabilities'] = {'observed_at': evidence['observed_at'],
                                  'client_version': evidence['client_version'],
                                  'sha256': evidence_sha}
    record.update(decide(state['policy'], request, evidence, scope_sha, now))
    if record['decision'] != 'PLAN_READY':
        return record
    selected = record['selected']
    digests = {'policy_sha256': state['sha256'], 'request_sha256': request_sha,
               'capabilities_sha256': evidence_sha}
    digests['selection_sha256'] = inputs.canonical_digest(
        {'schema': SELECTION_SCHEMA, 'decided_at': record['decided_at'], **summary,
         'scope_sha256': scope_sha, **digests, 'selected': selected})
    record['digests'] = digests
    if request['mode'] == 'enforce':
        record['binding'] = {'model': selected['model'], 'effort': selected['effort'],
                             'proof': selected['proof'], **digests}
    return record


def select(request_path, evidence_path=None, *, home=None, now=None) -> dict:
    """Selection record for one coordinator request. Read-only, and it never launches."""
    now = now or legacy._now()
    state = dict(load_policy(home), home=home)
    record = _record(now, state)
    if state['state'] in ('missing', 'inactive'):
        return dict(record, decision='INHERIT', reasons=[f'policy-{state["state"]}'])
    if state['state'] == 'invalid':
        return dict(record, reasons=['policy-invalid'])
    if state['version'] != VERSION:
        return dict(record, decision='INHERIT', reasons=['policy-legacy'])
    try:
        request, request_sha = legacy._read_private_json(request_path, 'request',
                                                         validate_request)
    except InputError:
        return dict(record, reasons=['request-invalid'])
    evidence = evidence_sha = None
    if evidence_path is not None:
        try:
            evidence, evidence_sha = legacy._read_private_json(evidence_path, 'capabilities',
                                                               validate_evidence)
        except InputError:
            return dict(record, mode=request['mode'], reasons=['capabilities-invalid'])
    return _plan(record, state, request, request_sha, evidence, evidence_sha, now)


def controller_plan(*, provider, role, profile_id, config_dir, executable, cwd, task_id,
                    source, home=None, now=None) -> dict:
    """Plan for one controller dispatch. INHERIT unless the owner policy is an active version
    2 policy that opts this provider and role in. Then the plan is strict for every profile
    of that pair, at the opted-in risk class, and PLAN_READY carries the launch binding."""
    now = now or legacy._now()
    state = dict(load_policy(home), home=home)
    record = _record(now, state)
    if state['state'] in ('missing', 'inactive'):
        return dict(record, decision='INHERIT', reasons=[f'policy-{state["state"]}'])
    if state['state'] == 'invalid':
        return dict(record, reasons=['policy-invalid'])
    if state['version'] != VERSION:
        return dict(record, decision='INHERIT', reasons=['policy-legacy'])
    if provider not in PROVIDERS or role not in CONTROLLER_ROLES:
        return dict(record, reasons=['request-invalid'])
    entry = next((item for item in _enforced(state['policy'])
                  if (item['provider'], item['role']) == (provider, role)), None)
    if entry is None:
        return dict(record, decision='INHERIT', reasons=['controller-not-opted-in'])
    request = {'version': VERSION, 'task_id': task_id,
               'source': {'kind': 'git-sha', 'value': source},
               'declared_by': 'delivery-controller', 'provider': provider, 'role': role,
               'risk': entry['risk'], 'mode': 'enforce', 'profile_id': profile_id,
               'scope': {'config_dir': config_dir, 'executable': executable, 'cwd': cwd}}
    try:
        validate_request(request)
        request_sha = inputs.canonical_digest(request)
        target = evidence_path(provider, profile_id, home=home)
    except InputError:
        return dict(record, mode='enforce', reasons=['request-invalid'])
    evidence = evidence_sha = None
    if os.path.lexists(target):
        try:
            evidence, evidence_sha = legacy._read_private_json(target, 'capabilities',
                                                               validate_evidence)
        except InputError:
            return dict(record, mode='enforce', reasons=['capabilities-invalid'])
    return _plan(record, state, request, request_sha, evidence, evidence_sha, now)


# ---- verification -------------------------------------------------------------------

def _retained(data) -> _dt.datetime:
    if type(data) is not dict or data.get('schema') != SELECTION_SCHEMA:
        raise InputError('schema', 'selection is not a version 2 record')
    inputs._fields({key: value for key, value in data.items() if key != 'binding'},
                   SELECTION_KEYS, 'selection')
    inputs._enum(data['decision'], ('PLAN_READY', 'INHERIT', 'INCOMPLETE'), 'decision')
    return legacy._moment(data['decided_at'], 'selection.decided_at')


def _drift(retained: dict, request_path, evidence_path, home) -> list[str]:
    digests = retained['digests'] if type(retained['digests']) is dict else {}
    current = {'policy': load_policy(home)['sha256'],
               'request': legacy._private_digest(request_path),
               'capabilities': legacy._private_digest(evidence_path)}
    return [f'{key}-drift' for key, value in current.items()
            if value is None or value != digests.get(f'{key}_sha256')]


def _evaluation_view(considered):
    """{candidate: its evaluation reasons}, or None when the list is not well formed."""
    if type(considered) is not list:
        return None
    view = {}
    for item in considered:
        reasons = item.get('reasons') if type(item) is dict else None
        if type(reasons) is not list or type(item.get('candidate')) is not str:
            return None
        view[item['candidate']] = sorted(str(reason) for reason in reasons
                                         if str(reason).startswith('evaluation-'))
    return view


def _observe(selected: dict, selection_sha, stream_path, observation_path) -> tuple:
    """(observed fields, reasons they are incomplete). Unknown stays null."""
    observed = {'source': None, 'requested_model': None, 'requested_effort': None,
                'adjusted_effort': None, 'model': None, 'executed_models': [],
                'effort': None, 'rerouted': None, 'terminal': 'unknown'}
    if (stream_path is None) == (observation_path is None):
        return observed, ['observation-missing']
    if stream_path is not None:
        native, problems = legacy._observe(selected['provider'], '', selection_sha,
                                           stream_path, None)
        observed.update(source='native-stream', model=native['model'],
                        executed_models=native['executed_models'],
                        terminal=native['terminal'])
        return observed, problems
    try:
        raw = legacy._read_artifact(observation_path, 'observation', legacy.MAX_INPUT_BYTES)
        data = validate_observation(inputs._parse_json(raw, 'observation'))
    except InputError:
        return observed, ['observation-invalid']
    reasons = []
    if data['selection_sha256'] != selection_sha:
        reasons.append('observation-not-bound')
    if data['provider'] != selected['provider']:
        reasons.append('observation-provider-mismatch')
    model = data['observed_model']
    observed.update(source='host-observation', requested_model=data['requested_model'],
                    requested_effort=data['requested_effort'],
                    adjusted_effort=data['adjusted_effort'], model=model,
                    executed_models=[] if model is None else [model],
                    effort=data['observed_effort'], rerouted=data['rerouted'],
                    terminal=data['terminal'])
    return observed, reasons


def _compare(selected: dict, observed: dict) -> tuple[list[str], list[str]]:
    """(contradictions, gaps) between the selected request and what was observed."""
    model, effort = selected['model'], selected['effort']
    hosted = observed['source'] == 'host-observation'
    failures, gaps = [], []
    if observed['terminal'] != 'success':
        gaps.append('terminal-not-success')
    if hosted and observed['requested_model'] != model:
        failures.append('requested-model-mismatch')
    if hosted and observed['requested_effort'] != effort:
        failures.append('requested-effort-mismatch')
    if effort is not None and observed['adjusted_effort'] not in (None, effort):
        failures.append('effort-client-adjusted')
    if observed['rerouted']:
        failures.append('reroute-reported')
    executed = observed['executed_models']
    if any(name != model for name in executed):
        failures.append('observed-model-mixed' if model in executed
                        else 'observed-model-mismatch')
    if effort is not None and observed['effort'] not in (None, effort):
        failures.append('observed-effort-mismatch')
    if selected['proof'] == 'served':
        if observed['model'] is None and not executed:
            gaps.append('observed-model-unknown')
        if effort is not None and observed['effort'] is None:
            gaps.append('observed-effort-unknown')
        if hosted and observed['rerouted'] is None:
            gaps.append('reroute-unknown')
    return failures, gaps


def verify(selection_path, request_path, evidence_path=None, *, stream_path=None,
           observation_path=None, home=None, now=None) -> dict:
    """Check one run against its retained enforce selection.

    The owner policy, request and evidence are re-read and the record is recomputed at its
    decision time, so a changed policy, revocation, evidence or scope cannot be carried by an
    old record. PASS needs a successful terminal and no contradiction, plus the observed
    served model and chosen effort when proof is "served". claim says what PASS asserts."""
    now = now or legacy._now()
    record = {'schema': RUN_CHECK_SCHEMA, 'checked_at': legacy._stamp(now),
              'outcome': 'INCOMPLETE', 'reasons': [], 'claim': None, 'served_verified': False,
              'proof': None, 'requested': None, 'client_adjusted': None, 'observed': None,
              'fallback_used': None, 'selection_sha256': None,
              'limitations': list(LIMITATIONS)}
    try:
        raw = legacy._read_artifact(selection_path, 'selection', legacy.MAX_SELECTION_BYTES)
        retained = inputs._parse_json(raw, 'selection')
        decided_at = _retained(retained)
    except InputError:
        return dict(record, reasons=['selection-invalid'])
    if retained['decision'] != 'PLAN_READY':
        return dict(record, reasons=['selection-not-plan-ready'])
    if retained['mode'] != 'enforce':
        return dict(record, reasons=['selection-preview-only'])
    if decided_at > now + inputs.CLOCK_SKEW:
        return dict(record, reasons=['selection-time-future'])
    drift = _drift(retained, request_path, evidence_path, home)
    if drift:
        return dict(record, reasons=drift)
    current = select(request_path, evidence_path, home=home, now=decided_at)
    if any(not legacy._same(retained.get(key), current.get(key)) for key in SELECTION_DERIVED):
        before, after = (_evaluation_view(item['considered']) for item in (retained, current))
        if before is not None and any(before[name] != after[name]
                                      for name in before.keys() & after.keys()):
            return dict(record, reasons=['evaluation-drift'])
        if current['decision'] != 'PLAN_READY':
            return dict(record, reasons=['selection-not-reproducible', *current['reasons']])
        return dict(record, outcome='FAIL', reasons=['selection-record-mismatch'])
    selected = current['selected']
    selection_sha = current['digests']['selection_sha256']
    observed, problems = _observe(selected, selection_sha, stream_path, observation_path)
    failures, gaps = _compare(selected, observed)
    gaps = problems + gaps
    outcome = 'FAIL' if failures else 'INCOMPLETE' if gaps else 'PASS'
    served = outcome == 'PASS' and selected['proof'] == 'served'
    claim = None if outcome != 'PASS' else 'served' if served else 'requested'
    return dict(record, outcome=outcome, reasons=failures + gaps, claim=claim,
                served_verified=served, proof=selected['proof'],
                requested={'model': selected['model'], 'effort': selected['effort']},
                client_adjusted={'effort': observed['adjusted_effort'] or 'unknown'},
                observed=observed, fallback_used=selected['fallback'],
                selection_sha256=selection_sha)
