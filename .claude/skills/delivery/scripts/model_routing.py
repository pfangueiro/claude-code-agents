#!/usr/bin/env python3
"""Strict version 2 model routing for attended delivery and the opt-in controller.

Pure decision API (standard library only, Python 3.11+). Nothing here invokes a provider,
runs an executable, discovers accounts, reads credentials, changes a model, effort, approval
or default, or writes a file. Results are JSON-serializable and carry reason codes only,
never a host path or a verbatim error. The version 1 helper (model_policy.py) is unchanged
and remains the legacy interface. This module reuses its private-file and stream conventions.

Owner policy (the same single file, ~/.config/sdlc/model-policy.json, mode within 0600)
    {"version": 2, "active": bool,
     "activation": null or {"machine_sha256", "by", "at"},
     "evidence_max_age_seconds": 60..604800, "evaluation_max_age_seconds": 3600..31536000,
     "candidates": {ID: {"provider": "claude|codex", "model": concrete ID,
                         "effort": level or null, "proof": "served|request",
                         "capabilities": [tags], "status": "candidate|approved|revoked",
                         "evaluation": null or {"path", "sha256", "suite", "role", "risk",
                                                "effort", "evaluated_at"},
                         "approval": null or {"by", "at", "cost_reviewed": true,
                                              "account_ref"}}},
     "routes": {PROVIDER: {ROLE: {RISK: [candidate IDs in owner order]}}},
     "controller": {"enforce": [{"provider", "role", "risk": null or RISK,
                                 "capabilities": [tags]}]}}
    Every schema is closed. An approved candidate needs an evaluation bound to its role, risk
    class and effort, and a later approval with cost_reviewed true for one account_ref. A
    candidate that is not approved is never selected. "active" turns on attended selection and
    needs an activation naming this machine (machine_sha256 from status()). A policy copied to
    another machine or user therefore selects nothing (policy-host-mismatch) until its owner
    activates it there. Version 1 files are never read as version 2. The separate
    "controller.enforce" list opts single provider and role pairs in to controller
    enforcement, at critical risk unless the entry names another class, with the capability
    tags the controller requires. Order is owner data. No model name, order, price or
    successor is built in.

Surfaces
    claude-cli, claude-agent, codex-review, codex-cli, codex-spawn, codex-fork and
    delivery-controller. A request, its evidence and its observation must name the same
    surface, and a native surface belongs to one provider. codex-review is the native review
    command and is distinct from codex-cli. Only controller_plan declares
    delivery-controller. A request file that names it is invalid.

Request (private file, version 2)
    {"version": 2, "task_id", "source": {"kind", "value"}, "declared_by", "provider", "role",
     "risk", "mode": "preview|enforce", "profile_id", "surface", "capabilities": [tags],
     "scope": {"config_dir": absolute, "executable": absolute, "cwd": absolute}}
    capabilities are required tags. A candidate lacking one is refused before selection.
    config_dir is the concrete profile directory the launch will use. Null is refused as
    request-invalid, because a home default would ignore CLAUDE_CONFIG_DIR or CODEX_HOME and
    could plan for a profile the client does not use.

Capability evidence (private file, version 2, one provider profile and surface on one machine)
    {"version": 2, "provider", "profile_id", "surface", "observed_at", "observed_by",
     "client_version": text or null, "scope_sha256", "executable_sha256",
     "account_ref", "account": "owner-confirmed|unknown",
     "billing": "owner-confirmed|unknown", "model_control", "effort_control",
     "models": {ID: {"available": bool|null, "resolves_to": ID|null, "efforts": [..]|null}}}
    scope_sha256 and executable_sha256 come from scope(). select and controller_plan
    recompute them locally on every call, so a changed machine, user, profile directory,
    executable path or bytes, settings file, working directory or model environment denies
    the plan. A changed client file is reported as client-executable-changed because the
    recorded client_version no longer describes it. account_ref is an opaque label the owner
    chooses for the signed-in account (for example "acct-main"), never an email, account id
    or key. Cost approval applies to one account_ref only. No credential file is read, so an
    account change is not detected here. The owner must record new evidence with another
    account_ref after signing in elsewhere, and a changed OS user changes the scope digest.
    The controller reads this file from evidence_path(provider, profile_id) in the owner HOME
    and accepts it only with the delivery-controller surface.

Observation (retained file, version 2)
    {"version": 2, "selection_sha256", "provider", "surface", "observed_by",
     "requested_model", "requested_effort", "adjusted_effort", "observed_model",
     "observed_effort", "rerouted": bool|null, "terminal"}

API
    status(), preferences(), scope(), evidence_path(), select(), verify(), controller_plan(),
    controller_recheck(), controller_verify().
    The owner HOME is the explicit home argument, otherwise HOME as model_policy.py resolves
    it. It is never a provider configuration directory.
    select never launches. "preview" plans beside existing behavior and is never proof.
    "enforce" adds the binding a launch path must apply. verify reports requested,
    client_adjusted and observed separately. proof "served" passes only with an observed
    served model and any chosen effort. proof "request" passes without contradictions and
    claims "requested" only. On a native stream a reroute event or a configured model other
    than the selected one is a contradiction. Usage metadata that no authored model explains
    is a gap, because usage is not an observed identity.
    controller_plan refuses proof "served" for Codex and for any explicit effort before
    launch, because a native stream proves neither, and then tries the next owner-ordered
    candidate. A fixed model and effort for those cases is the explicit proof "request".
    It also refuses a model or effort that controller_providers.py would reject at launch
    (model-id-not-concrete for an alias, model-effort-unsupported for a level the client does
    not send as named), whatever the catalog lists, and
    provider-constraints-unavailable when that file cannot be read.

Claude effort hold
    A flag is not the last word on a Claude effort. CLAUDE_CODE_EFFORT_LEVEL in the process
    environment or in a settings env block replaces it, and maxEffortLevel caps it. So every
    Claude candidate on claude-cli, claude-agent and delivery-controller is also resolved
    against the visible configuration of the request scope, by model_claude.py loaded from
    its exact path, with no client run and no probe. A candidate with an effort is refused
    when that resolution differs (effort-overridden), is capped lower (effort-capped) or
    cannot be settled, as with auto, unset, a hidden value, layers that disagree or an
    unreadable settings file (effort-unresolved). A value equal to the approved effort
    passes. On claude-agent a forced subagent model other than the candidate is refused
    (model-overridden, or model-unresolved when it cannot be read). A file that cannot be
    loaded refuses the candidate (client-resolution-unavailable). controller_recheck repeats
    the hold before release. It reads configuration only, so it proves neither support nor
    the effort or model that served a run.
    selection_sha256 covers decided_at, so a later plan has another one. Before release call
    controller_recheck(binding, ...), which recomputes the plan now and compares
    STABLE_BINDING (model, effort, proof and the policy, request and capabilities digests).
    controller_plan(now=the retained decided_at) reproduces the whole binding exactly.
"""
from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import importlib.util
import os
from pathlib import Path
import platform
import re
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
RECHECK_SCHEMA = 'sdlc-model-recheck/v2'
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
CONTROLLER_SURFACE = legacy.CONTROLLER_SURFACE
# Exact invocation surfaces and the provider each belongs to. The controller surface serves
# either provider and is declared by controller_plan alone.
SURFACES = {'claude-cli': 'claude', 'claude-agent': 'claude', 'codex-review': 'codex',
            'codex-cli': 'codex', 'codex-spawn': 'codex', 'codex-fork': 'codex',
            CONTROLLER_SURFACE: None}
# An opaque owner label for one signed-in account. Identifier shapes are refused.
ACCOUNT_REF = re.compile(r'[a-z][a-z0-9-]{0,31}')
ACCOUNT_REF_RAW = re.compile(r'^sk-|\d{5}|[0-9a-f]{12}')
EVIDENCE_PARTS = ('.config', 'sdlc', 'model-evidence')
POLICY_KEYS = ('version', 'active', 'activation', 'evidence_max_age_seconds',
               'evaluation_max_age_seconds', 'candidates', 'routes', 'controller')
ACTIVATION_KEYS = ('machine_sha256', 'by', 'at')
CANDIDATE_KEYS = ('provider', 'model', 'effort', 'proof', 'capabilities', 'status',
                  'evaluation', 'approval')
EVALUATION_KEYS = ('path', 'sha256', 'suite', 'role', 'risk', 'effort', 'evaluated_at')
APPROVAL_KEYS = ('by', 'at', 'cost_reviewed', 'account_ref')
ENFORCE_KEYS = ('provider', 'role', 'risk', 'capabilities')
REQUEST_KEYS = ('version', 'task_id', 'source', 'declared_by', 'provider', 'role', 'risk',
                'mode', 'profile_id', 'surface', 'capabilities', 'scope')
REQUEST_SUMMARY = ('task_id', 'source', 'provider', 'role', 'risk', 'mode', 'profile_id',
                   'surface', 'capabilities')
SCOPE_KEYS = ('config_dir', 'executable', 'cwd')
EVIDENCE_KEYS = ('version', 'provider', 'profile_id', 'surface', 'observed_at', 'observed_by',
                 'client_version', 'scope_sha256', 'executable_sha256', 'account_ref',
                 'account', 'billing', 'model_control', 'effort_control', 'models')
OBSERVATION_KEYS = ('version', 'selection_sha256', 'provider', 'surface', 'observed_by',
                    'requested_model', 'requested_effort', 'adjusted_effort', 'observed_model',
                    'observed_effort', 'rerouted', 'terminal')
BINDING_KEYS = ('model', 'effort', 'proof', 'policy_sha256', 'request_sha256',
                'capabilities_sha256', 'selection_sha256')
# Binding fields that do not depend on decided_at. A release recheck compares exactly these.
STABLE_BINDING = BINDING_KEYS[:-1]
# What an evaluation artifact may state about itself, and the declaration each must equal.
ARTIFACT_CLAIMS = {'model': 'model', 'requested_model': 'model', 'suite': 'suite',
                   'role': 'role', 'risk': 'risk', 'effort': 'effort'}
# Top-level artifact dates that must be the declared evaluated_at instant. Trials have their own.
ARTIFACT_DATES = ('ended_at', 'evaluated_at')
# Environment variables that can change the effective model or effort. Only one digest over
# their names and values is kept. No Codex variable is confirmed, so none is listed.
MODEL_ENV = {'claude': ('ANTHROPIC_MODEL', 'ANTHROPIC_DEFAULT_FABLE_MODEL',
                        'ANTHROPIC_DEFAULT_HAIKU_MODEL', 'ANTHROPIC_DEFAULT_OPUS_MODEL',
                        'ANTHROPIC_DEFAULT_SONNET_MODEL', 'CLAUDE_CODE_SUBAGENT_MODEL',
                        'CLAUDE_CODE_SUBAGENT_MODEL_FORCE', 'CLAUDE_CODE_SUBAGENT_EFFORT',
                        'CLAUDE_CODE_EFFORT_LEVEL',
                        'CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK', 'CLAUDE_CODE_USE_BEDROCK',
                        'CLAUDE_CODE_USE_VERTEX', 'CLAUDE_CODE_USE_FOUNDRY'),
             'codex': ()}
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
# Surfaces whose Claude candidates are resolved against the visible client configuration.
CLAUDE_HOLD_SURFACES = ('claude-cli', 'claude-agent', CONTROLLER_SURFACE)
# model_claude.py warnings that leave the effective effort unsettled.
EFFORT_UNSETTLED = ('effort-invalid', 'effort-cap-uncertain', 'environment-conflict',
                    'environment-blank-override', 'settings-env-invalid')
MAX_SETTINGS_BYTES = 1 << 20
MAX_EXECUTABLE_BYTES = 1 << 30
LIMITATIONS = (
    'trusted inputs, not authentication: private-file checks and digests are no signature, '
    'sandbox or boundary against the same OS user',
    'PLAN_READY is a plan: this module launches nothing and renders no flags',
    'the scope digest is a local attestation built from the host name, platform, user id, '
    'profile directory, executable path, file identity and bytes, provider settings files, '
    'working directory and listed model environment variables; it is not hardware or account '
    'proof, and endpoint settings, managed settings and unlisted variables are outside it',
    'account, billing, account_ref and client version are owner statements in the evidence '
    'file; no credential file is read, so a changed sign-in is not detected, and unknown is '
    'never guessed from a profile or file name and always denies the plan',
    'the activation is an owner statement naming one machine digest; it keeps a copied policy '
    'from selecting elsewhere and is not a signature',
    'the evaluation suite, role, risk class, effort and date are owner declarations bound to '
    'a pinned artifact digest; an artifact that states another value is refused, a silent one '
    'is not confirmed, and coverage of the routed work is the owner\'s judgment',
    'the controller refuses proof "served" for Codex and for any explicit effort before '
    'launch; proof "request" for them is a request-only mode that claims no served identity',
    'the Claude effort hold compares the approved effort with visible settings and listed '
    'variables only; managed settings and launch flags are outside it, and it shows neither '
    'support nor the effort or model that served a run',
    'proof "request" shows the selected request was planned and nothing observed '
    'contradicted it; it never shows the served model or an unobserved effort',
    'native reroute events are matched by name and their shapes are not verified against a '
    'client, so a stream without one leaves rerouted unknown; a configured model and usage '
    'metadata can contradict a plan but never show which model served it',
    'a native stream carries no requested flags and no effort; the caller links the actual '
    'argv and raw log to the execution receipt',
    'a verify result is evidence about one run, not acceptance of the work',
)


# ---- primitives -------------------------------------------------------------------

def _owner_home(home) -> str:
    """The owner HOME: the explicit argument, otherwise HOME as model_policy.py resolves it.
    A relative, unnormalizable or control-character value is refused, never guessed."""
    text = os.fspath(home) if home is not None else os.path.expanduser('~')
    if type(text) is not str or not os.path.isabs(text):
        raise InputError('path', 'home must be an absolute path')
    return inputs._abs_path(os.path.normpath(text), 'home')


def _home_conflict(home, config_dir) -> bool:
    """Whether the owner HOME is a provider configuration directory or lies inside one."""
    if config_dir is None:
        return False
    owner, profile = os.path.realpath(_owner_home(home)), os.path.realpath(config_dir)
    return owner == profile or owner.startswith(profile.rstrip('/') + '/')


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


def _machine_digest() -> str:
    return _text_digest('sdlc-machine-v2', *_machine_parts())


def _executable_digests(path: str) -> dict:
    """Digests of the given and resolved path, the file identity and the streamed bytes of
    one executable. The file is never run."""
    resolved = os.path.realpath(path)
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    try:
        fd = os.open(resolved, flags)
    except OSError as err:
        raise InputError('file', 'executable unreadable') from err
    digest, total = hashlib.sha256(), 0
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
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
    return {'executable_path_sha256': _text_digest('sdlc-executable-path-v2', path, resolved),
            'executable_sha256': digest.hexdigest(),
            'install_sha256': _text_digest('sdlc-install-v2', resolved, str(info.st_dev),
                                           str(info.st_ino), str(info.st_size))}


def _settings_states(directory: str, names) -> tuple[str, list]:
    """(resolved directory, one state per named settings file). A missing file is recorded
    as absent. A symlinked, unreadable or irregular one is refused."""
    resolved = os.path.realpath(directory)
    if not os.path.isdir(resolved):
        raise InputError('path', 'settings directory is not a directory')
    states = []
    for name in names:
        path = os.path.join(resolved, name)
        if not os.path.lexists(path):
            states.append('absent')
            continue
        if os.path.realpath(path) != path:
            raise InputError('file', 'settings must not be reached through a symlink')
        raw = inputs._read_regular(path, 'settings', MAX_SETTINGS_BYTES)
        states.append(hashlib.sha256(raw).hexdigest())
    return resolved, states


def _settings_digest(label: str, directory: str, names) -> str:
    """One digest over the resolved directory and its named settings files."""
    resolved, states = _settings_states(directory, names)
    return _text_digest(label, resolved, *names, *states)


def _shares_workspace_settings(provider: str, cwd: str, repo: str) -> bool:
    """Whether a controller worktree holds exactly the workspace model settings of the stable
    repository checkout. Each named file must be absent on both sides or a regular file with
    the same bytes. A symlink, an unreadable file or a missing directory is a difference."""
    try:
        names = WORKSPACE_SETTINGS[provider]
        return (_settings_states(inputs._abs_path(cwd, 'cwd'), names)[1]
                == _settings_states(inputs._abs_path(repo, 'repo'), names)[1])
    except (InputError, OSError):
        return False


def _environment_digest(provider: str) -> str:
    states = [f'{name}={os.environ[name]}' if name in os.environ else f'{name} absent'
              for name in MODEL_ENV[provider]]
    return _text_digest('sdlc-environment-v2', provider, *states)


def _scope_components(provider, profile_id, config_dir, executable, cwd, home) -> dict:
    inputs._enum(provider, PROVIDERS, 'provider')
    inputs._match(profile_id, inputs.SAFE_ID, 'profile_id')
    inputs._abs_path(executable, 'executable')
    inputs._abs_path(cwd, 'cwd')
    owner = _owner_home(home)
    if _home_conflict(home, _optional(config_dir, inputs._abs_path, 'config_dir')):
        raise InputError('path', 'home is a provider configuration directory')
    if config_dir is None:
        config_dir = os.path.join(owner, inputs.DEFAULT_CONFIG[provider][1])
    return {'machine_sha256': _machine_digest(),
            'profile_sha256': _text_digest('sdlc-profile-v2', provider, profile_id,
                                           os.path.realpath(config_dir)),
            **_executable_digests(executable),
            'settings_sha256': _settings_digest('sdlc-settings-v2', config_dir,
                                                PROFILE_SETTINGS[provider]),
            'workspace_sha256': _settings_digest('sdlc-workspace-v2', cwd,
                                                 WORKSPACE_SETTINGS[provider]),
            'environment_sha256': _environment_digest(provider)}


def scope(*, provider, profile_id, config_dir, executable, cwd, home=None) -> dict:
    """Nonsecret fingerprint of the current machine, user, profile directory, executable,
    settings, working directory and model environment.

    The owner copies scope_sha256 and components.executable_sha256 into the capability
    evidence after checking the profile. Every strict decision recomputes them. Only digests
    are returned, never a path, a value or content."""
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

def _account_ref(value, where: str) -> str:
    """An opaque owner label. An email, a numeric or hexadecimal identifier or a key shape
    is refused so that no raw account data is stored or digested."""
    inputs._match(value, ACCOUNT_REF, where)
    if ACCOUNT_REF_RAW.search(value):
        raise InputError('schema', f'{where} must be an opaque label, not an identifier')
    return value


def _surface(value, provider: str, where: str, *, controller: bool) -> str:
    """A surface of this provider. The controller surface is accepted or required by flag."""
    surface = inputs._enum(value, tuple(SURFACES), where)
    owner = SURFACES[surface]
    if (owner is None and not controller) or owner not in (None, provider):
        raise InputError('schema', f'{where} is not a surface of this provider here')
    return surface


def _validate_candidate(candidate, where: str) -> None:
    inputs._fields(candidate, CANDIDATE_KEYS, where)
    inputs._enum(candidate['provider'], PROVIDERS, f'{where}.provider')
    legacy._model(candidate['model'], f'{where}.model')
    effort = _optional(candidate['effort'], inputs._match, legacy.TOKEN, f'{where}.effort')
    inputs._enum(candidate['proof'], PROOFS, f'{where}.proof')
    legacy._tags(candidate['capabilities'], f'{where}.capabilities')
    status = inputs._enum(candidate['status'], legacy.STATUSES, f'{where}.status')
    evaluation, approval = candidate['evaluation'], candidate['approval']
    if evaluation is not None:
        inputs._fields(evaluation, EVALUATION_KEYS, f'{where}.evaluation')
        inputs._abs_path(evaluation['path'], f'{where}.evaluation.path')
        inputs._match(evaluation['sha256'], inputs.DIGEST, f'{where}.evaluation.sha256')
        inputs._match(evaluation['suite'], legacy.TOKEN, f'{where}.evaluation.suite')
        inputs._enum(evaluation['role'], ROLES, f'{where}.evaluation.role')
        inputs._enum(evaluation['risk'], RISKS, f'{where}.evaluation.risk')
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
        _account_ref(approval['account_ref'], f'{where}.approval.account_ref')
    if status == 'approved' and (evaluation is None or approval is None
                                 or not approval['cost_reviewed']):
        raise InputError('unauthorized', f'{where} is approved without an evaluation and an '
                                         'approval that reviewed cost')
    if status == 'approved' and (legacy._moment(approval['at'], 'approval.at')
                                 < legacy._moment(evaluation['evaluated_at'], 'evaluated_at')):
        raise InputError('unauthorized', f'{where} was approved before its evaluation')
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
        legacy._tags(entry['capabilities'], 'enforce.capabilities')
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
    activation = data['activation']
    if activation is not None:
        inputs._fields(activation, ACTIVATION_KEYS, 'policy.activation')
        inputs._match(activation['machine_sha256'], inputs.DIGEST, 'activation.machine_sha256')
        inputs._text(activation['by'], 'policy.activation.by', limit=200)
        inputs._timestamp(activation['at'], 'policy.activation.at')
    elif data['active']:
        raise InputError('unauthorized', 'policy is active without an activation')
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


def _validate_core(data, where: str, *, controller: bool = False) -> None:
    """Fields shared by a request file and the controller's in-memory declaration. Only the
    controller's declaration may, and must, name the controller surface. Only that
    declaration may leave config_dir null, since the controller passes the profile it froze
    when its policy was validated. A request file must name a concrete directory."""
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
    surface = _surface(data['surface'], data['provider'], f'{where}.surface',
                       controller=controller)
    if controller and surface != CONTROLLER_SURFACE:
        raise InputError('schema', f'{where}.surface must be the controller surface')
    legacy._tags(data['capabilities'], f'{where}.capabilities')
    paths = inputs._fields(data['scope'], SCOPE_KEYS, f'{where}.scope')
    if controller:
        _optional(paths['config_dir'], inputs._abs_path, f'{where}.scope.config_dir')
    else:
        inputs._abs_path(paths['config_dir'], f'{where}.scope.config_dir')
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
    provider = inputs._enum(data['provider'], PROVIDERS, 'capabilities.provider')
    inputs._match(data['profile_id'], inputs.SAFE_ID, 'capabilities.profile_id')
    _surface(data['surface'], provider, 'capabilities.surface', controller=True)
    legacy._moment(data['observed_at'], 'capabilities.observed_at')
    inputs._text(data['observed_by'], 'capabilities.observed_by', limit=200)
    _optional(data['client_version'], inputs._text, 'capabilities.client_version')
    inputs._match(data['scope_sha256'], inputs.DIGEST, 'capabilities.scope_sha256')
    inputs._match(data['executable_sha256'], inputs.DIGEST, 'capabilities.executable_sha256')
    _account_ref(data['account_ref'], 'capabilities.account_ref')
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
    provider = inputs._enum(data['provider'], PROVIDERS, 'observation.provider')
    _surface(data['surface'], provider, 'observation.surface', controller=True)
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
    """{'state': missing|invalid|inactive|active, 'reason', 'version', 'policy', 'sha256'}.
    The file is re-read on every call, so a revocation or rollback applies to the next
    decision. An active version 2 policy activated for another machine or user is invalid
    with the reason policy-host-mismatch, so a copied file selects nothing."""
    state = {'state': 'invalid', 'reason': 'policy-invalid', 'version': None, 'policy': None,
             'sha256': None}
    try:
        path = _policy_file(home)
        os.lstat(path)
    except FileNotFoundError:
        return dict(state, state='missing', reason='policy-missing')
    except (InputError, OSError):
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
    if not policy['active']:
        return dict(state, state='inactive', reason='policy-inactive',
                    version=policy['version'], policy=policy)
    if (policy['version'] == VERSION
            and policy['activation']['machine_sha256'] != _machine_digest()):
        return dict(state, reason='policy-host-mismatch', version=VERSION)
    return dict(state, state='active', reason=None, version=policy['version'], policy=policy)


def _policy_summary(state: dict) -> dict:
    return {'state': state['state'], 'version': state['version'], 'sha256': state['sha256']}


def _gate(state: dict, record: dict):
    """The record that ends a decision before any request is read, or None to continue."""
    if state['state'] in ('missing', 'inactive'):
        return dict(record, decision='INHERIT', reasons=[state['reason']])
    if state['state'] == 'invalid':
        return dict(record, reasons=[state['reason']])
    if state['version'] != VERSION:
        return dict(record, decision='INHERIT', reasons=['policy-legacy'])
    return None


def _enforced(policy: dict) -> list:
    return [dict(entry, risk=entry['risk'] or DEFAULT_CONTROLLER_RISK)
            for entry in policy['controller']['enforce']]


def status(*, home=None) -> dict:
    """Read-only state of the owner policy and its controller opt-ins."""
    state = load_policy(home)
    reasons = [state['reason']] if state['state'] == 'invalid' else []
    record = {'schema': STATUS_SCHEMA, **_policy_summary(state), 'reasons': reasons,
              'machine_sha256': _machine_digest(), 'controller_enforce': [],
              'candidates': None, 'limitations': list(LIMITATIONS)}
    if state['policy'] is None or state['version'] != VERSION:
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
    if state['policy'] is None or state['version'] != VERSION:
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

def _is_same_instant(stated, declared: str) -> bool:
    """Whether an artifact date is the declared UTC instant in any ISO 8601 spelling. A value
    that is malformed or has no UTC offset names no instant and never matches."""
    try:
        moment = _dt.datetime.fromisoformat(stated)
    except (TypeError, ValueError):
        return False
    return moment.tzinfo is not None and moment == legacy._moment(declared, 'evaluated_at')


def _artifact_reason(candidate: dict) -> str | None:
    """Why the pinned artifact does not support this candidate. Beside the legacy checks
    (digest, PASS, every trial on the bound model) an explicit statement of another model,
    suite, role, risk class or effort anywhere in the artifact, or of another overall date,
    is a contradiction. Silence is not."""
    evaluation = candidate['evaluation']
    try:
        raw = legacy._read_artifact(evaluation['path'], 'evaluation artifact',
                                    legacy.MAX_EVALUATION_BYTES)
    except InputError:
        return 'evaluation-unavailable'
    if hashlib.sha256(raw).hexdigest() != evaluation['sha256']:
        return 'evaluation-digest-mismatch'
    try:
        data = inputs._parse_json(raw, 'evaluation artifact')
    except InputError:
        return 'evaluation-malformed'
    verdict = legacy._evaluation_verdict(data, candidate['model'])
    if verdict:
        return verdict
    declared = dict(evaluation, model=candidate['model'])
    for item in (data, *data['results']):
        for key, field in ARTIFACT_CLAIMS.items():
            if item.get(key) is not None and item[key] != declared[field]:
                return f'evaluation-{field}-contradicted'
    if any(data.get(key) is not None
           and not _is_same_instant(data[key], evaluation['evaluated_at'])
           for key in ARTIFACT_DATES):
        return 'evaluation-date-contradicted'
    return None


def _evaluation_reasons(candidate: dict, request: dict, policy: dict, now) -> list[str]:
    evaluation = candidate['evaluation']
    reasons = []
    if evaluation['role'] != request['role']:
        reasons.append('evaluation-role-mismatch')
    if evaluation['risk'] != request['risk']:
        reasons.append('evaluation-risk-mismatch')
    evaluated_at = legacy._moment(evaluation['evaluated_at'], 'evaluated_at')
    if evaluated_at > now + inputs.CLOCK_SKEW:
        reasons.append('evaluation-future')
    elif (now - evaluated_at).total_seconds() > policy['evaluation_max_age_seconds']:
        reasons.append('evaluation-stale')
    artifact = _artifact_reason(candidate)
    return reasons + ([artifact] if artifact else [])


def _proof_reasons(candidate: dict, request: dict) -> list[str]:
    """Why the controller cannot prove what this candidate promises. A native stream names
    no served Codex model and no effort, so such a plan is refused before any launch."""
    if request['surface'] != CONTROLLER_SURFACE or candidate['proof'] != 'served':
        return []
    reasons = ['served-model-unprovable'] if candidate['provider'] == 'codex' else []
    return reasons + (['served-effort-unprovable'] if candidate['effort'] is not None else [])


def _launch_reasons(candidate: dict, request: dict) -> list[str]:
    """Why controller_providers.py would refuse to launch this candidate's model or effort.
    Its own rules are read from the co-located file by exact path. A catalog entry is no
    substitute for them, and a file that cannot be read refuses the candidate."""
    if request['surface'] != CONTROLLER_SURFACE:
        return []
    try:
        providers = legacy._load_sibling('sdlc_model_policy_providers',
                                         'controller_providers.py')
        is_concrete = providers._is_concrete_model(candidate['model'])
        efforts = providers.MODEL_EFFORTS[candidate['provider']]
    except Exception:  # any load or lookup failure denies, and no detail is echoed
        return ['provider-constraints-unavailable']
    reasons = [] if is_concrete is True else ['model-id-not-concrete']
    if candidate['effort'] is not None and candidate['effort'] not in efforts:
        reasons.append('model-effort-unsupported')
    return reasons


def _client_view(candidate: dict, request: dict, home) -> tuple[dict, set]:
    """(what model_claude.py resolves for this candidate in the request scope, its warnings).
    Configuration files and listed variables are read. No client is run or probed."""
    client = _load_sibling('sdlc_model_routing_claude', 'model_claude.py')
    owner, paths = _owner_home(home), request['scope']
    options = {'provider': 'claude', 'surface': request['surface'], 'home': owner,
               'cwd': paths['cwd'], 'config_dir': paths['config_dir'] or os.path.join(
                   owner, inputs.DEFAULT_CONFIG['claude'][1])}
    if request['surface'] == 'claude-agent':
        options['agent_effort'] = candidate['effort']
    else:
        options.update(model=candidate['model'], effort=candidate['effort'])
    seen = client.inspect(options)
    return seen, set(seen['warnings'])


def _client_reasons(candidate: dict, request: dict, home) -> list[str]:
    """Why the visible Claude configuration would not run this candidate as approved. An
    environment value or a settings env entry replaces a requested effort and a visible cap
    lowers it, so a differing, capped or unsettled effort is refused, as is a forced subagent
    model other than the candidate. Equal values pass. Nothing here shows what was served."""
    is_agent = request['surface'] == 'claude-agent'
    effort = candidate['effort']
    if (candidate['provider'] != 'claude' or request['surface'] not in CLAUDE_HOLD_SURFACES
            or (effort is None and not is_agent)):
        return []
    try:
        seen, warnings = _client_view(candidate, request, home)
        is_unreadable = any(code.endswith('-unreadable') for code in warnings)
        reasons = []
        if effort is not None:
            if seen['effort'] is None or is_unreadable or warnings & set(EFFORT_UNSETTLED):
                reasons.append('effort-unresolved')
            elif seen['effort'] != effort:
                reasons.append('effort-overridden')
            elif 'effort-capped' in warnings:
                reasons.append('effort-capped')
        if is_agent and seen['control'] == 'unknown':
            reasons.append('model-unresolved')
        elif is_agent and 'subagent-model-forced' in warnings \
                and seen['model'] != candidate['model']:
            reasons.append('model-unresolved' if seen['model'] is None else 'model-overridden')
    except Exception:  # any load or lookup failure denies, and no detail is echoed
        return ['client-resolution-unavailable']
    return reasons


def candidate_reasons(candidate: dict, request: dict, evidence: dict, policy: dict,
                      now, home=None) -> list:
    """Every reason one candidate is not eligible now (empty when eligible)."""
    if candidate['status'] != 'approved':
        return [f'candidate-{candidate["status"]}']
    reasons = _proof_reasons(candidate, request) + _launch_reasons(candidate, request)
    reasons += _client_reasons(candidate, request, home)
    reasons += _evaluation_reasons(candidate, request, policy, now)
    if set(request['capabilities']) - set(candidate['capabilities']):
        reasons.append('capability-missing')
    if candidate['approval']['account_ref'] != evidence['account_ref']:
        reasons.append('account-reference-mismatch')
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


def _evidence_reason(policy: dict, request: dict, evidence, current: dict, now) -> str | None:
    """The first reason the host evidence cannot support any plan for this request.
    ``current`` is the scope() record recomputed for this call."""
    if evidence is None:
        return 'capabilities-missing'
    if evidence['provider'] != request['provider']:
        return 'evidence-provider-mismatch'
    if evidence['profile_id'] != request['profile_id']:
        return 'evidence-profile-mismatch'
    if evidence['surface'] != request['surface']:
        return 'evidence-surface-mismatch'
    if current['scope_sha256'] is None:
        return 'scope-unknown'
    if evidence['executable_sha256'] != current['components']['executable_sha256']:
        return 'client-executable-changed'
    if evidence['scope_sha256'] != current['scope_sha256']:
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


def decide(policy: dict, request: dict, evidence, current: dict, now, home=None) -> dict:
    """Decision for an active validated policy. Only the request's provider, role, exact risk
    class, surface and profile are used, in owner order. No other class, surface, profile or
    account is tried."""
    blocked = _evidence_reason(policy, request, evidence, current, now)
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
        reasons = candidate_reasons(candidate, request, evidence, policy, now, home)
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
          evidence_sha, now, repo=None) -> dict:
    """Fill one record from validated inputs. The scope is recomputed here on every call.

    ``repo`` is given by the controller alone. Evidence that does not match the exact
    working directory may then match the scope of that stable repository checkout, but only
    while the worktree holds the same workspace model settings. Everything else in the scope
    is recomputed either way, so the proof requirements are unchanged."""
    paths = request['scope']
    current = scope(provider=request['provider'], profile_id=request['profile_id'],
                    home=state['home'], **paths)
    if (repo is not None and evidence is not None
            and evidence['scope_sha256'] != current['scope_sha256']
            and _shares_workspace_settings(request['provider'], paths['cwd'], repo)):
        current = scope(provider=request['provider'], profile_id=request['profile_id'],
                        home=state['home'], **dict(paths, cwd=repo))
    scope_sha = current['scope_sha256']
    summary = {key: request[key] for key in REQUEST_SUMMARY}
    record.update(mode=request['mode'],
                  request=dict(summary, scope_sha256=scope_sha, sha256=request_sha))
    if evidence is not None:
        record['capabilities'] = {'surface': evidence['surface'],
                                  'observed_at': evidence['observed_at'],
                                  'client_version': evidence['client_version'],
                                  'sha256': evidence_sha}
    record.update(decide(state['policy'], request, evidence, current, now, state['home']))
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
    ended = _gate(state, record)
    if ended is not None:
        return ended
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
                    source, repo=None, home=None, now=None) -> dict:
    """Plan for one controller dispatch. INHERIT unless the owner policy is an active version
    2 policy that opts this provider and role in. Then the plan is strict for every profile
    of that pair, at the opted-in risk class, and PLAN_READY carries the launch binding.

    The request is declared here with the delivery-controller surface and the capability
    tags of the opt-in entry. A candidate whose proof "served" a native stream cannot show
    (any Codex model, any explicit effort) is refused before launch and the next
    owner-ordered candidate is tried. So is one whose model or effort the provider adapter
    would reject. Only approved candidates of the same route are tried. An owner HOME that
    is a provider configuration directory is refused (home-unsafe) instead of being read as
    an absent policy.

    ``repo`` is the stable repository checkout the engine is bound to, or None for exact
    per-directory matching. The owner can record evidence for that checkout before any
    worktree exists. It then covers each worktree whose workspace model settings are the same
    bytes, and no other. The request digest binds both paths, and controller_recheck repeats
    the comparison before release."""
    now = now or legacy._now()
    try:
        unsafe = _home_conflict(home, config_dir)
    except (InputError, OSError, TypeError, ValueError):
        unsafe = True
    state = dict(load_policy(home), home=home)
    record = _record(now, state)
    if unsafe:
        return dict(record, reasons=['home-unsafe'])
    ended = _gate(state, record)
    if ended is not None:
        return ended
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
               'surface': CONTROLLER_SURFACE, 'capabilities': list(entry['capabilities']),
               'scope': {'config_dir': config_dir, 'executable': executable, 'cwd': cwd}}
    try:
        inputs._fields(request, REQUEST_KEYS, 'request')
        _validate_core(request, 'request', controller=True)
        declared = request if repo is None else dict(
            request, repository=inputs._abs_path(repo, 'request.repository'))
        request_sha = inputs.canonical_digest(declared)
        target = evidence_path(provider, profile_id, home=home)
    except (InputError, TypeError):
        return dict(record, mode='enforce', reasons=['request-invalid'])
    evidence = evidence_sha = None
    if os.path.lexists(target):
        try:
            evidence, evidence_sha = legacy._read_private_json(target, 'capabilities',
                                                               validate_evidence)
        except InputError:
            return dict(record, mode='enforce', reasons=['capabilities-invalid'])
    return _plan(record, state, request, request_sha, evidence, evidence_sha, now, repo)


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


def _observe_stream(provider: str, stream_path) -> tuple[dict, list[str]]:
    """(fields one native stream shows, reasons they are incomplete), or no fields when it is
    unreadable. The configured model and usage metadata stay apart from the authored model.
    rerouted is true or unknown, because a stream never states that no reroute happened."""
    try:
        raw = legacy._read_artifact(stream_path, 'provider stream', legacy.MAX_STREAM_BYTES)
    except InputError:
        return {}, ['stream-unreadable']
    providers = legacy._load_sibling('sdlc_model_policy_providers', 'controller_providers.py')
    parsed = providers.parse_stream(provider, raw)
    identity, problems = legacy._stream_identity(provider, raw, parsed)
    if parsed.observed_model is not None and not legacy._usable(parsed.observed_model):
        problems.append('configured-model-unrecognized')
    if identity['usage_models'] and not identity['executed_models']:
        problems.append('usage-without-executed-model')
    is_rerouted = any(providers._is_reroute_event(event)
                      for event in providers._decode_events(raw)[0])
    return dict(identity, source='native-stream', rerouted=is_rerouted or None,
                terminal=legacy.STREAM_TERMINALS.get(parsed.category, 'failed')), problems


def _observe(selected: dict, surface: str, selection_sha, stream_path,
             observation_path) -> tuple:
    """(observed fields, reasons they are incomplete). Unknown stays null, and source stays
    null when nothing usable was supplied."""
    observed = {'source': None, 'requested_model': None, 'requested_effort': None,
                'adjusted_effort': None, 'model': None, 'configured_model': None,
                'executed_models': [], 'usage_models': None, 'effort': None,
                'rerouted': None, 'terminal': 'unknown'}
    if (stream_path is None) == (observation_path is None):
        return observed, ['observation-missing']
    if stream_path is not None:
        native, problems = _observe_stream(selected['provider'], stream_path)
        return dict(observed, **native), problems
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
    if data['surface'] != surface:
        reasons.append('observation-surface-mismatch')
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
    if observed['configured_model'] not in (None, model):
        failures.append('configured-model-mismatch')
    executed = observed['executed_models']
    if any(name != model for name in executed):
        failures.append('observed-model-mixed' if model in executed
                        else 'observed-model-mismatch')
    if effort is not None and observed['effort'] not in (None, effort):
        failures.append('observed-effort-mismatch')
    if selected['proof'] == 'served':
        if observed['model'] is None:
            gaps.append('observed-model-unknown')
        if effort is not None and observed['effort'] is None:
            gaps.append('observed-effort-unknown')
        if hosted and observed['rerouted'] is None:
            gaps.append('reroute-unknown')
    return failures, gaps


def _check_run(retained, recompute, drift, stream_path, observation_path, now) -> dict:
    """Judge one run against a retained enforce record. ``recompute(decided_at)`` returns the
    record the current inputs give at that time and ``drift()`` names changed input files."""
    now = now or legacy._now()
    record = {'schema': RUN_CHECK_SCHEMA, 'checked_at': legacy._stamp(now),
              'outcome': 'INCOMPLETE', 'reasons': [], 'claim': None, 'served_verified': False,
              'proof': None, 'requested': None, 'client_adjusted': None, 'observed': None,
              'fallback_used': None, 'selection_sha256': None,
              'limitations': list(LIMITATIONS)}
    try:
        decided_at = _retained(retained)
    except InputError:
        return dict(record, reasons=['selection-invalid'])
    if retained['decision'] != 'PLAN_READY':
        return dict(record, reasons=['selection-not-plan-ready'])
    if retained['mode'] != 'enforce':
        return dict(record, reasons=['selection-preview-only'])
    if decided_at > now + inputs.CLOCK_SKEW:
        return dict(record, reasons=['selection-time-future'])
    changed = drift()
    if changed:
        return dict(record, reasons=changed)
    current = recompute(decided_at)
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
    observed, problems = _observe(selected, current['request']['surface'], selection_sha,
                                  stream_path, observation_path)
    record.update(proof=selected['proof'], fallback_used=selected['fallback'],
                  requested={'model': selected['model'], 'effort': selected['effort']},
                  selection_sha256=selection_sha)
    if observed['source'] is None:
        return dict(record, reasons=problems)
    failures, gaps = _compare(selected, observed)
    gaps = problems + gaps
    outcome = 'FAIL' if failures else 'INCOMPLETE' if gaps else 'PASS'
    served = outcome == 'PASS' and selected['proof'] == 'served'
    claim = None if outcome != 'PASS' else 'served' if served else 'requested'
    return dict(record, outcome=outcome, reasons=failures + gaps, claim=claim,
                served_verified=served, observed=observed,
                client_adjusted={'effort': observed['adjusted_effort'] or 'unknown'})


def verify(selection_path, request_path, evidence_path=None, *, stream_path=None,
           observation_path=None, home=None, now=None) -> dict:
    """Check one run against its retained enforce selection.

    The owner policy, request and evidence are re-read and the record is recomputed at its
    decision time, so a changed policy, revocation, evidence, surface or scope cannot be
    carried by an old record, even when every input file is byte-identical. PASS needs a
    successful terminal and no contradiction, plus the observed served model and chosen
    effort when proof is "served". Unknown is never a match. claim says what PASS asserts."""
    try:
        raw = legacy._read_artifact(selection_path, 'selection', legacy.MAX_SELECTION_BYTES)
        retained = inputs._parse_json(raw, 'selection')
    except InputError:
        retained = None
    return _check_run(
        retained, lambda moment: select(request_path, evidence_path, home=home, now=moment),
        lambda: _drift(retained, request_path, evidence_path, home),
        stream_path, observation_path, now)


def controller_recheck(binding, *, home=None, now=None, **dispatch) -> dict:
    """Recompute a controller plan now and compare it with a binding applied at launch.

    ``dispatch`` holds the controller_plan arguments of that launch. selection_sha256 covers
    decided_at and therefore differs on every later plan, so only STABLE_BINDING is compared.
    PASS means the same model, effort, proof, policy, request and evidence still plan. FAIL
    names each drifted field. INCOMPLETE means no plan holds now. Nothing is launched."""
    now = now or legacy._now()
    record = {'schema': RECHECK_SCHEMA, 'checked_at': legacy._stamp(now),
              'outcome': 'INCOMPLETE', 'reasons': [], 'binding': None}
    if (type(binding) is not dict or set(binding) != set(BINDING_KEYS)
            or type(binding['effort']) not in (str, type(None))
            or any(type(binding[key]) is not str for key in BINDING_KEYS if key != 'effort')):
        return dict(record, reasons=['binding-invalid'])
    current = controller_plan(home=home, now=now, **dispatch)
    if current['decision'] != 'PLAN_READY':
        return dict(record, reasons=['plan-not-reproducible', *current['reasons']])
    drift = [f'{key.removesuffix("_sha256")}-drift' for key in STABLE_BINDING
             if binding[key] != current['binding'][key]]
    return dict(record, outcome='FAIL' if drift else 'PASS', reasons=drift,
                binding=current['binding'])


def controller_verify(plan, *, stream_path=None, observation_path=None, home=None, now=None,
                      **dispatch) -> dict:
    """Check one controller run against the plan record retained for its attempt.

    ``plan`` is the parsed controller_plan record and ``dispatch`` its arguments. The plan is
    recomputed at its decision time from the current policy, evidence and scope, so drift or
    an edited record cannot pass. The outcome follows verify(): a native stream can show a
    served Claude model only, never an effort and never a Codex model."""
    return _check_run(plan, lambda moment: controller_plan(home=home, now=moment, **dispatch),
                      lambda: [], stream_path, observation_path, now)
