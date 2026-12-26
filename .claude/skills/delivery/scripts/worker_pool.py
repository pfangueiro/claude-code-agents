#!/usr/bin/env python3
"""Discover local Claude profile directories and plan one ready wave across them.

A foreground helper for an operator or the delivery controller. It never logs in, never
writes billing or profile state, never executes or retries a task and never runs on
install or startup. Finding a directory authorizes nothing.

Commands (exact argv)
    worker_pool.py discover [--allow LABEL ...] [--probe --claude /ABS/PATH/claude]
    worker_pool.py discover --probe --configured --claude /ABS/PATH/claude
    worker_pool.py plan FILE --claude /ABS/PATH/claude --allow LABEL [--allow LABEL ...]
    worker_pool.py plan FILE --claude /ABS/PATH/claude --configured

discover
    Lists the current user's immediate home entries ``.claude`` (label ``default``) and
    ``.claude-<label>`` that are real directories owned by that user. Symlinks, non-owned
    entries and unsafe labels are only counted. Nothing is scanned recursively and no file
    inside a profile is read.
--configured (alternative to --allow, never combined with it)
    Reads only ~/.config/sdlc/claude-pool.json, exactly
    {"version": 1, "profiles": ["LABEL", ...], "max_parallel": N}. The file must be a
    single-link regular file owned by the current user with mode within 0600, reached
    without any symlinked component through owner-controlled directories. Profiles are the
    owner preference order (unique, 1..16) and only those directories are checked and
    probed, so home is not enumerated. A missing, unsafe or malformed file, an unknown key
    or a listed profile that is not an owned real directory fails the whole run before any
    probe, and no part of a bad file is used. max_parallel (1..16) caps the wave and a
    larger plan max_parallel never raises it. The file holds no executable and the script
    never creates or writes it.
probe (``--probe`` and ``plan``), for each allowed label only, in owner order
    /ABS/PATH/claude auth status --json
    cwd ``/``, stdin closed, stderr discarded, TIMEOUT seconds, environment exactly HOME,
    PATH (the executable's directories plus system directories), CLAUDE_CONFIG_DIR set to
    the profile directory and USER taken from the OS account of the real uid (the native
    CLI reports logged out without it on macOS). No inherited USER, API key or token
    passes. The executable must be
    absolute and outside the current directory and every profile. An answer counts only
    when its ``configDirectory`` resolves to the queried directory. Identity groups aliases
    in memory only. Within one ``orgId`` a matching nonblank ``accountUuid`` or a matching
    trimmed, lowercased ``email`` joins two profiles, transitively. A group holding two
    different account ids is reported ``identity_ambiguous`` and never assigned or counted.
    Output names subscription groups by ordinal (s1, s2) and never prints, logs or stores
    identity.
plan FILE
    JSON object with keys
      tasks         list of {id, status, depends_on, write_scope, profile?, outcome?}
                    status pending | running (needs profile) | completed |
                    attempted (needs outcome, held and never rescheduled)
      max_parallel  integer 1..16, counts running tasks and active_load
      active_load   optional {label: count 0..16} of other local work already running
      blocked       optional [label] whose subscription is excluded
      holds         optional {label: {availability, retry_at?, utilization?}} observed state.
                    retry_at is the deadline of a rate_limited or cooldown hold and is kept
                    as supplied on every run. Without it a rate limit waits unbounded and a
                    cooldown backs off TRANSIENT_BACKOFF_SECONDS from the current run. Holds
                    of labels that share a subscription merge to the most restrictive one in
                    any order (auth or permission hold, then the latest or unbounded deadline,
                    then unknown or elapsed, then available) with the highest utilization.
                    A subscription whose wait elapsed gets one probe task per wave across its
                    aliases and none while work is active on it. Further tasks wait with
                    ``probe_pending`` until the caller records the probe result.
      readiness     optional {label: {tasks, checked_at, reference, observation, method?}}
                    evidence of a real benign task on that exact label. tasks lists the task
                    ids it covers, checked_at is epoch seconds no later than now and at most
                    READINESS_MAX_AGE old, reference and observation are nonblank and method
                    is capability_check (default) or fallback. A task routed to a label without
                    such evidence goes to pending_readiness, never to assignments. A check
                    taken before the latest elapsed retry_at of the subscription (any alias)
                    predates the recovery and does not count (``predates_hold``).
    Unknown keys, unknown dependencies, cycles, NaN or Infinity, out-of-range numbers, more
    than MAX_TASKS tasks, dependency chains longer than MAX_DEPTH, a running, attempted or
    completed task whose dependency is not completed and overlapping write scopes of tasks
    that could run concurrently are rejected. Scopes are compared per path component after
    Unicode normalization and case folding, so names that differ only by case or by
    composed and decomposed characters overlap. No filesystem is consulted. Labels and limits fit controller policy ids
    and its 16-profile, 16-parallel bounds. One profile per distinct subscription is eligible;
    ties keep owner (--allow or configured) order via controller_routing.choose_profile.
    The plan is validated before any configuration read or probe. Output assigns task id
    -> profile label and validated directory; it executes nothing. The caller supplies the
    running and attempted tasks and other active load of the current wave.

A logged-in auth status is not readiness. Only an assignment backed by fresh readiness
evidence bound to its task is actionable. A pending_readiness entry still takes its slot
and names the label to check (next ``capability_check``). Run that check, then plan again.
Every pending_readiness entry is provisional whatever its gap. It keeps the slot and the
single probe turn of its subscription and is not counted in the reported profile load.
The reported load is projected from running work, active_load and ready assignments. The
planner executes nothing.

Every plan also carries ``usage``, a report-only summary that changes no decision. It holds
``slots`` (limit, reported running and active_load, ready assignments, readiness
reservations, free and oversubscribed), ``tasks`` by state, ``waiting_reasons``,
``waiting_on_held`` (tasks behind an attempted one), ``subscriptions`` counts and one
``by_profile`` row per distinct subscription with aliases folded in and an ``idle_reason``
when it takes no slot. Unknown quota is counted as unknown and never as available.

Exit 0 with JSON on stdout, 2 with an error code on stderr.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import pwd
import re
import stat
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

RUNTIME_DIR = Path(__file__).resolve().parent


def _load_sibling(name: str, filename: str):
    """Load a co-located module by exact path so no other copy can stand in."""
    path = RUNTIME_DIR / filename
    for candidate in (name, filename[:-len('.py')]):
        location = getattr(sys.modules.get(candidate), '__file__', None)
        if location and Path(location).resolve() == path:
            return sys.modules[candidate]
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(filename + ' is not loadable')
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


routing = _load_sibling('sdlc_delivery_controller_routing', 'controller_routing.py')
inputs = _load_sibling('sdlc_delivery_controller_inputs', 'controller_inputs.py')

SCHEMA = 'sdlc-delivery/worker-pool/v1'
LABEL = re.compile(r'[a-z0-9][a-z0-9_-]{0,31}')
TASK_ID = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,63}')
SYSTEM_PATH = ('/usr/bin', '/bin', '/usr/sbin', '/sbin')
TIMEOUT = 15
MAX_OUTPUT = 64 << 10
MAX_PLAN_BYTES = 1 << 20
MAX_PARALLEL = 16  # controller policy max_parallel and profile limits
MAX_PROFILES = 16
MAX_TASKS = 128
MAX_DEPTH = 32  # tasks in the longest dependency chain
MAX_EDGES = 32  # depends_on entries per task
MAX_SCOPES = 16
MAX_SCOPE_CHARS = 1024
STATUSES = ('pending', 'running', 'completed', 'attempted')
TASK_KEYS = frozenset({'id', 'status', 'depends_on', 'write_scope', 'profile', 'outcome'})
PLAN_KEYS = frozenset({'tasks', 'max_parallel', 'active_load', 'blocked', 'holds', 'readiness'})
HOLD_KEYS = frozenset({'availability', 'retry_at', 'utilization'})
READINESS_KEYS = frozenset({'tasks', 'checked_at', 'reference', 'observation', 'method'})
READINESS_REQUIRED = READINESS_KEYS - {'method'}
READINESS_METHODS = ('capability_check', 'fallback')
READINESS_MAX_AGE = 900  # seconds a readiness check stays fresh
USAGE_KINDS = ('running', 'active_load', 'assigned', 'pending_readiness')  # slots per subscription
MAX_REFERENCE_CHARS = 256
MAX_OBSERVATION_CHARS = 1024
WAITS = ('rate_limited', 'cooldown')  # availabilities that block until a deadline
CONFIG_PARTS = ('.config', 'sdlc', 'claude-pool.json')
CONFIG_KEYS = frozenset({'version', 'profiles', 'max_parallel'})
MAX_CONFIG_BYTES = 64 << 10


class PoolError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def discover(home: str, uid: int | None = None) -> dict:
    """Owned immediate profile directories of ``home``, default first, then by label."""
    uid = os.getuid() if uid is None else uid
    home = os.path.realpath(home)
    candidates, ignored = [], dict.fromkeys(('symlink', 'not_owned', 'not_directory', 'unsafe_label'), 0)
    try:
        with os.scandir(home) as entries:
            listing = sorted(entries, key=lambda entry: entry.name)
    except OSError:
        raise PoolError('home-unusable') from None
    for entry in listing:
        if entry.name == '.claude':
            label = 'default'
        elif entry.name.startswith('.claude-'):
            label = entry.name[len('.claude-'):]
            if not LABEL.fullmatch(label) or label == 'default':
                ignored['unsafe_label'] += 1
                continue
        else:
            continue
        try:
            info = entry.stat(follow_symlinks=False)
        except OSError:
            raise PoolError('home-unusable') from None
        reason = ('symlink' if stat.S_ISLNK(info.st_mode) else
                  'not_directory' if not stat.S_ISDIR(info.st_mode) else
                  'not_owned' if info.st_uid != uid else None)
        if reason:
            ignored[reason] += 1
            continue
        candidates.append({'label': label, 'directory': os.path.join(home, entry.name)})
    candidates.sort(key=lambda row: (row['label'] != 'default', row['label']))
    return {'home': home, 'candidates': candidates, 'ignored': ignored}


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)


def check_claude(claude: str | None, directories: list[str]) -> str:
    """The trusted executable path, or PoolError."""
    if not claude or '\0' in claude or not os.path.isabs(claude):
        raise PoolError('claude-not-absolute')
    if not os.path.isfile(claude) or not os.access(claude, os.X_OK):
        raise PoolError('claude-not-executable')
    real = os.path.realpath(claude)
    for root in (os.path.realpath(os.getcwd()), *directories):
        if _inside(claude, root) or _inside(real, root):
            raise PoolError('claude-inside-project-or-profile')
    return claude


def _os_user() -> str:
    """The login name of the real uid from the OS account database, never the caller's USER."""
    try:
        name = pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        raise PoolError('os-user-unknown') from None
    _require(isinstance(name, str) and bool(name) and '\0' not in name and '=' not in name, 'os-user-unknown')
    return name


def _probe_env(claude: str, home: str, directory: str) -> dict:
    dirs = (os.path.dirname(claude), os.path.dirname(os.path.realpath(claude)), *SYSTEM_PATH)
    return {'HOME': home, 'PATH': os.pathsep.join(dict.fromkeys(dirs)), 'CLAUDE_CONFIG_DIR': directory,
            'USER': _os_user()}


def read_status(returncode: int, stdout: bytes, directory: str) -> tuple:
    """(status, reason, identity) from one native answer. Identity stays in memory."""
    if len(stdout) > MAX_OUTPUT:
        return 'unknown', 'oversized', None
    try:
        data = json.loads(stdout)
    except ValueError:
        return 'unknown', 'invalid_json', None
    if not isinstance(data, dict) or type(data.get('loggedIn')) is not bool:
        return 'unknown', 'invalid_status', None
    config = data.get('configDirectory')
    if not (isinstance(config, str) and '\0' not in config and os.path.isabs(config)
            and os.path.realpath(config) == directory):
        return 'unknown', 'config_mismatch', None
    if not data['loggedIn']:
        return 'logged_out', None, None
    if returncode != 0:
        return 'unknown', 'exit_status', None
    org, uuid, email = (_identity_part(data.get(key)) for key in ('orgId', 'accountUuid', 'email'))
    email = email and email.lower()
    if not (org and (uuid or email)):
        return 'logged_in', 'identity_unknown', None
    return 'logged_in', None, (org, uuid, email)


def _identity_part(value) -> str | None:
    """A stripped nonblank string, else None. Blank or non-string values never match."""
    return (value.strip() or None) if isinstance(value, str) else None


def _subscriptions(identities: list) -> list:
    """Ordinal group (s1, s2 ...) per identity, numbered in the given order. Within one
    organization a matching account id or a matching normalized email joins two identities,
    transitively. A group that holds two different account ids is ambiguous and yields
    ``'ambiguous'`` for every member instead of being split, so one subscription is never
    counted twice. A None identity stays None."""
    parent = list(range(len(identities)))

    def root(idx: int) -> int:
        while parent[idx] != idx:
            parent[idx] = parent[parent[idx]]
            idx = parent[idx]
        return idx

    first: dict[tuple, int] = {}
    for idx, identity in enumerate(identities):
        if identity is None:
            continue
        org, uuid, email = identity
        for key in (('uuid', org, uuid), ('email', org, email)):
            if key[2] is None:
                continue
            if key in first:
                parent[root(idx)] = root(first[key])
            else:
                first[key] = idx
    accounts: dict[int, set] = {}
    for idx, identity in enumerate(identities):
        if identity is not None and identity[1] is not None:
            accounts.setdefault(root(idx), set()).add(identity[1])
    names: dict[int, str] = {}
    groups = []
    for idx, identity in enumerate(identities):
        if identity is None:
            groups.append(None)
        elif len(accounts.get(root(idx), ())) > 1:
            groups.append('ambiguous')
        else:
            groups.append(names.setdefault(root(idx), 's%d' % (len(names) + 1)))
    return groups


def probe(claude: str, directory: str, home: str, timeout: float = TIMEOUT) -> tuple:
    try:
        done = subprocess.run([claude, 'auth', 'status', '--json'], cwd='/',
                              env=_probe_env(claude, home, directory), stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return 'unknown', 'timeout', None
    except OSError:
        return 'unknown', 'not_runnable', None
    return read_status(done.returncode, done.stdout, directory)


def _counts(rows: list[dict], candidates: int, probed: bool) -> dict:
    if not probed:
        return {'candidate_directories': candidates, 'allowed': sum(row['allowed'] for row in rows),
                'probed': 0, 'logged_in': None, 'logged_out': None, 'unknown': None,
                'distinct_subscriptions': None, 'distinct_subscriptions_at_least': None}
    tally = {name: sum(row['status'] == name for row in rows)
             for name in ('logged_in', 'logged_out', 'unknown')}
    groups = len({row['subscription'] for row in rows if 'subscription' in row})
    exact = tally['unknown'] == 0 and all('subscription' in row for row in rows if row['status'] == 'logged_in')
    return {'candidate_directories': candidates, 'allowed': sum(row['allowed'] for row in rows),
            'probed': sum(row['status'] != 'unprobed' for row in rows), **tally,
            'distinct_subscriptions': groups if exact else None,
            'distinct_subscriptions_at_least': groups}


def _probe_rows(candidates: list[dict], allow: list[str], claude: str | None, home: str,
                timeout: float) -> list[dict]:
    """Rows in owner order. Only allowed labels are probed, and only when ``claude`` is set."""
    by_label = {row['label']: row for row in candidates}
    order = allow + [label for label in by_label if label not in allow]
    rows, identities = [], []
    for label in order:
        row = {'label': label, 'directory': by_label[label]['directory'],
               'allowed': label in allow, 'status': 'unprobed'}
        identity = None
        if claude is not None and row['allowed']:
            status, reason, identity = probe(claude, row['directory'], home, timeout)
            row['status'] = status
            if reason:
                row['reason'] = reason
        rows.append(row)
        identities.append(identity)
    for row, group in zip(rows, _subscriptions(identities)):
        if group == 'ambiguous':
            row['reason'] = 'identity_ambiguous'
        elif group is not None:
            row['subscription'] = group
    return rows


def survey(home: str, allow: list[str], claude: str | None, timeout: float = TIMEOUT) -> dict:
    """Discovery plus, when ``claude`` is given, probes of the allowed labels only."""
    found = discover(home)
    labels = {row['label'] for row in found['candidates']}
    if len(set(allow)) != len(allow) or any(label not in labels for label in allow):
        raise PoolError('unknown-or-duplicate-label')
    if claude is not None:
        if not allow:
            raise PoolError('probe-needs-allow')
        check_claude(claude, [row['directory'] for row in found['candidates']])
    rows = _probe_rows(found['candidates'], allow, claude, found['home'], timeout)
    return {'schema': SCHEMA, 'scope': 'discovered', 'profiles': rows, 'ignored': found['ignored'],
            'counts': _counts(rows, len(rows), claude is not None)}


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise PoolError(code)


def _validate_config(data) -> dict:
    _require(isinstance(data, dict) and set(data) == CONFIG_KEYS, 'config-invalid')
    version, profiles, cap = data['version'], data['profiles'], data['max_parallel']
    _require(type(version) is int and version == 1, 'config-invalid')
    _require(type(cap) is int and 1 <= cap <= MAX_PARALLEL, 'config-invalid')
    _require(type(profiles) is list and 1 <= len(profiles) <= MAX_PROFILES, 'config-invalid')
    _labels(profiles, 'config-invalid')
    _require(len(set(profiles)) == len(profiles), 'config-invalid')
    return {'profiles': list(profiles), 'max_parallel': cap}


def read_config(home: str) -> dict:
    """The owner pool file under the validated ``home``, wholly valid or PoolError."""
    path = os.path.join(home, *CONFIG_PARTS)
    try:
        os.lstat(path)
    except OSError:
        raise PoolError('config-unavailable') from None
    try:
        raw = inputs._read_regular(inputs.private_file(path), 'pool config', MAX_CONFIG_BYTES, 0o600)
    except inputs.InputError:
        raise PoolError('config-unsafe') from None
    try:
        data = json.loads(raw, object_pairs_hook=_unique, parse_constant=_no_constant,
                          parse_float=_finite_float)
    except (ValueError, PoolError):
        raise PoolError('config-invalid') from None
    return _validate_config(data)


def configured_profiles(home: str, labels: list[str], uid: int | None = None) -> list[dict]:
    """The listed profile directories, each an owned real directory. Home is not enumerated."""
    uid = os.getuid() if uid is None else uid
    rows = []
    for label in labels:
        directory = os.path.join(home, '.claude' if label == 'default' else '.claude-' + label)
        try:
            info = os.lstat(directory)
        except OSError:
            raise PoolError('configured-profile-unavailable') from None
        _require(stat.S_ISDIR(info.st_mode) and info.st_uid == uid, 'configured-profile-unavailable')
        rows.append({'label': label, 'directory': directory})
    return rows


def survey_configured(home: str, config: dict, claude: str, timeout: float = TIMEOUT) -> dict:
    """Probes of exactly the configured labels, in configured owner order."""
    candidates = configured_profiles(home, config['profiles'])
    check_claude(claude, [row['directory'] for row in candidates])
    rows = _probe_rows(candidates, config['profiles'], claude, home, timeout)
    return {'schema': SCHEMA, 'scope': 'configured', 'max_parallel': config['max_parallel'],
            'profiles': rows, 'ignored': None, 'counts': _counts(rows, len(rows), True)}


def _scope(value) -> str:
    _require(isinstance(value, str) and 0 < len(value) <= MAX_SCOPE_CHARS and '\0' not in value
             and not os.path.isabs(value)
             and os.path.normpath(value) == value and value != '.'
             and '..' not in value.split('/'), 'invalid-scope')
    return value


def _labels(value, code: str) -> None:
    _require(all(isinstance(label, str) and LABEL.fullmatch(label) for label in value), code)


def _task(raw) -> dict:
    _require(isinstance(raw, dict), 'invalid-task')
    _require(set(raw) <= TASK_KEYS, 'unknown-key')
    _require(isinstance(raw.get('id'), str) and bool(TASK_ID.fullmatch(raw['id'])), 'invalid-task')
    _require(raw.get('status') in STATUSES, 'invalid-status')
    deps, scope = raw.get('depends_on', []), raw.get('write_scope', [])
    _require(isinstance(deps, list) and isinstance(scope, list), 'invalid-task')
    _require(len(deps) <= MAX_EDGES and len(scope) <= MAX_SCOPES, 'invalid-task')
    _require(all(isinstance(dep, str) for dep in deps), 'invalid-task')
    running, attempted = raw['status'] == 'running', raw['status'] == 'attempted'
    _require(('profile' in raw) == running and ('outcome' in raw) == attempted, 'invalid-task')
    if running:
        _labels([raw['profile']], 'invalid-task')
    if attempted:
        _require(isinstance(raw['outcome'], str) and raw['outcome'] in routing.CATEGORIES, 'invalid-task')
    return {**raw, 'depends_on': list(dict.fromkeys(deps)), 'write_scope': [_scope(path) for path in scope]}


def _ancestors(tasks: dict) -> dict:
    """Transitive dependencies of every task. Cycles and chains longer than MAX_DEPTH raise.
    Recursion is bounded by MAX_TASKS because a task is never revisited on one path."""
    done: dict[str, set] = {}
    height: dict[str, int] = {}
    visiting: set[str] = set()

    def walk(task_id: str) -> set:
        if task_id in done:
            return done[task_id]
        _require(task_id not in visiting, 'dependency-cycle')
        visiting.add(task_id)
        found, tallest = set(), 0
        for dep in tasks[task_id]['depends_on']:
            found |= {dep} | walk(dep)
            tallest = max(tallest, height[dep])
        visiting.discard(task_id)
        height[task_id] = tallest + 1
        _require(height[task_id] <= MAX_DEPTH, 'graph-too-deep')
        done[task_id] = found
        return found

    for task_id in tasks:
        walk(task_id)
    return done


def _scope_key(path: str) -> tuple:
    """Path components compared the way a case-insensitive, normalizing filesystem would:
    canonical caseless form (NFD, case fold) composed to NFC. Purely textual."""
    return tuple(unicodedata.normalize('NFC', unicodedata.normalize('NFD', part).casefold())
                 for part in path.split('/'))


def _overlaps(first: list[str], second: list[str]) -> bool:
    """True when a scope equals or contains another by whole components. Conservative:
    names that differ only by case or Unicode normalization count as the same path."""
    keys = [_scope_key(path) for path in second]
    for path in first:
        one = _scope_key(path)
        for two in keys:
            shared = min(len(one), len(two))
            if one[:shared] == two[:shared]:
                return True
    return False


def _validate(document) -> dict:
    _require(isinstance(document, dict), 'invalid-plan')
    _require(set(document) <= PLAN_KEYS, 'unknown-key')
    cap = document.get('max_parallel')
    _require(type(cap) is int and 1 <= cap <= MAX_PARALLEL, 'invalid-max-parallel')
    _require(isinstance(document.get('tasks'), list), 'invalid-plan')
    _require(len(document['tasks']) <= MAX_TASKS, 'too-many-tasks')
    tasks: dict[str, dict] = {}
    for raw in document['tasks']:
        task = _task(raw)
        _require(task['id'] not in tasks, 'duplicate-task')
        tasks[task['id']] = task
    _require(all(dep in tasks for task in tasks.values() for dep in task['depends_on']), 'unknown-dependency')
    ancestors = _ancestors(tasks)
    _require(all(tasks[dep]['status'] == 'completed' for task in tasks.values() if task['status'] != 'pending'
                 for dep in task['depends_on']), 'invalid-flow')
    open_ids = [task_id for task_id, task in tasks.items() if task['status'] != 'completed']
    for idx, first in enumerate(open_ids):
        for second in open_ids[idx + 1:]:
            ordered = first in ancestors[second] or second in ancestors[first]
            _require(ordered or not _overlaps(tasks[first]['write_scope'], tasks[second]['write_scope']),
                     'scope-overlap')
    load, blocked, holds = (document.get('active_load', {}), document.get('blocked', []),
                            document.get('holds', {}))
    _require(isinstance(load, dict) and len(load) <= MAX_PROFILES
             and all(type(count) is int and 0 <= count <= MAX_PARALLEL for count in load.values()),
             'invalid-active-load')
    _labels(load, 'invalid-active-load')
    _require(isinstance(blocked, list) and len(blocked) <= MAX_PROFILES, 'invalid-blocked')
    _labels(blocked, 'invalid-blocked')
    _require(isinstance(holds, dict) and len(holds) <= MAX_PROFILES, 'invalid-hold')
    _labels(holds, 'invalid-hold')
    for hold in holds.values():
        _require(isinstance(hold, dict) and set(hold) <= HOLD_KEYS
                 and isinstance(hold.get('availability'), str)
                 and hold['availability'] in routing.SEVERITY, 'invalid-hold')
        retry, utilization = hold.get('retry_at'), hold.get('utilization')
        _require(retry is None or (type(retry) in (int, float) and math.isfinite(retry)
                                   and 0 < retry <= routing.MAX_EPOCH), 'invalid-hold')
        _require(utilization is None or (type(utilization) in (int, float) and math.isfinite(utilization)
                                         and 0 <= utilization <= routing.MAX_EXACT_INT), 'invalid-hold')
    readiness = _readiness(document.get('readiness', {}))
    return {'tasks': tasks, 'max_parallel': cap, 'active_load': load, 'blocked': set(blocked), 'holds': holds,
            'readiness': readiness}


def _readiness(raw) -> dict:
    """Readiness evidence per label, well formed or PoolError. Freshness, blank text and the
    task binding are judged per assignment, never here."""
    _require(isinstance(raw, dict) and len(raw) <= MAX_PROFILES, 'invalid-readiness')
    _labels(raw, 'invalid-readiness')
    for evidence in raw.values():
        _require(isinstance(evidence, dict) and READINESS_REQUIRED <= set(evidence) <= READINESS_KEYS,
                 'invalid-readiness')
        tasks, checked = evidence['tasks'], evidence['checked_at']
        _require(type(tasks) is list and len(tasks) <= MAX_TASKS
                 and all(isinstance(task_id, str) and TASK_ID.fullmatch(task_id) for task_id in tasks),
                 'invalid-readiness')
        _require(type(checked) in (int, float) and math.isfinite(checked) and 0 < checked <= routing.MAX_EPOCH,
                 'invalid-readiness')
        for key, limit in (('reference', MAX_REFERENCE_CHARS), ('observation', MAX_OBSERVATION_CHARS)):
            text = evidence[key]
            _require(isinstance(text, str) and len(text) <= limit and '\0' not in text, 'invalid-readiness')
        method = evidence.get('method', READINESS_METHODS[0])
        _require(isinstance(method, str) and method in READINESS_METHODS, 'invalid-readiness')
    return raw


def _readiness_state(evidence: dict | None, task_id: str, now: int,
                     elapsed: int | float | None = None) -> str:
    """``ready`` only for evidence bound to ``task_id`` with nonblank reference and
    observation, checked no later than ``now`` and at most READINESS_MAX_AGE before it.
    ``elapsed`` is the latest elapsed hold deadline of the subscription. A check taken
    before it says nothing about the recovered state."""
    if evidence is None:
        return 'missing'
    if not (evidence['reference'].strip() and evidence['observation'].strip()):
        return 'blank'
    if evidence['checked_at'] > now:
        return 'future'
    if now - evidence['checked_at'] > READINESS_MAX_AGE:
        return 'stale'
    if elapsed is not None and evidence['checked_at'] < elapsed:
        return 'predates_hold'
    return 'ready' if task_id in evidence['tasks'] else 'wrong_task'


def _deadline(hold: dict, now: int) -> int | float:
    """When a rate_limited or cooldown hold stops blocking. A supplied ``retry_at`` is the
    deadline. Without one a rate limit is unbounded and a cooldown backs off from ``now``."""
    retry = hold.get('retry_at')
    if retry is not None:
        return retry
    return math.inf if hold['availability'] == 'rate_limited' else now + routing.TRANSIENT_BACKOFF_SECONDS


def _restriction(hold: dict, now: int) -> tuple:
    """Order-independent rank of one hold. Larger is more restrictive: an auth or permission
    hold, then a wait by latest deadline (unbounded last), then a state that only allows a
    probe (unknown or an elapsed wait), then available."""
    availability = hold['availability']
    severity = routing.SEVERITY[availability]
    if availability in routing.HOLD_STATES:
        return 3, 0, severity, availability
    if availability in WAITS:
        deadline = _deadline(hold, now)
        return (2 if deadline > now else 1), deadline, severity, availability
    return severity, 0, severity, availability


def _observation(hold: dict, now: int) -> dict:
    """The routing observation of one hold. Routing times a cooldown from ``ended_at`` and
    ignores its ``retry_at``, so a supplied cooldown deadline is expressed as the attempt
    end that yields exactly that deadline instead of restarting the backoff at ``now``."""
    ended = now
    retry = hold.get('retry_at')
    if hold['availability'] == 'cooldown' and retry is not None:
        ended = retry - routing.TRANSIENT_BACKOFF_SECONDS
        if ended <= 0 and retry <= now:
            # Elapsed deadline too early to have a valid end. Any end that elapsed is equivalent.
            # If this is not positive either, routing fails closed and waits.
            ended = now - routing.TRANSIENT_BACKOFF_SECONDS
    return {'schema': routing.SCHEMA, 'source': 'outcome', 'provider': 'claude',
            'availability': hold['availability'], 'ended_at': ended, 'captured_at': max(now, ended),
            'retry_at': retry, 'quota_utilization': hold.get('utilization')}


def _merged(holds: list[dict], now: int) -> dict:
    """One observation for a subscription from the holds of every label that maps to it.
    The most restrictive hold governs whatever order the caller listed them in, and the
    reported utilization is the highest one observed."""
    observation = _observation(max(holds, key=lambda hold: _restriction(hold, now)), now)
    known = [hold['utilization'] for hold in holds if hold.get('utilization') is not None]
    observation['quota_utilization'] = max(known) if known else None
    return observation


def _elapsed_deadline(holds: list[dict], now: int) -> int | float | None:
    """Latest known deadline of a rate_limited or cooldown hold that has passed, over every
    label of one subscription. None when no supplied deadline has elapsed."""
    passed = [hold['retry_at'] for hold in holds
              if hold['availability'] in WAITS and hold.get('retry_at') is not None and hold['retry_at'] <= now]
    return max(passed) if passed else None


def _eligibility(profiles: list[dict], blocked: set) -> tuple[list[dict], dict]:
    """Report rows and alias -> canonical label. One profile per subscription, owner order."""
    canonical: dict[str, str] = {}
    blocked_groups = {row.get('subscription') for row in profiles if row['label'] in blocked} - {None}
    report, alias_of = [], {}
    for row in profiles:
        out = {key: row[key] for key in ('label', 'directory', 'status', 'subscription', 'reason') if key in row}
        group = row.get('subscription')
        if row['status'] != 'logged_in' or group is None:
            out['eligible'] = False
        elif group in canonical:
            out.update(eligible=False, alias_of=canonical[group])
            alias_of[row['label']] = canonical[group]
        else:
            canonical[group] = row['label']
            out['eligible'] = group not in blocked_groups
            if not out['eligible']:
                out['reason'] = 'blocked'
        report.append(out)
    return report, alias_of


def _current_availability(observation: dict | None, now: int) -> str:
    """The subscription state at ``now``. No observation and an elapsed wait are ``unknown``."""
    if observation is None:
        return 'unknown'
    availability = observation['availability']
    if availability in WAITS and _deadline(observation, now) <= now:
        return 'unknown'
    return availability


def _report_state(row: dict, observation: dict | None, now: int) -> None:
    """Report-only fields of one row. A subscription on a hold or a running wait is not
    eligible now. Quota is observed only from a running rate limit or a supplied utilization."""
    availability = _current_availability(observation, now)
    row['availability'] = availability
    if row['eligible'] and (availability in routing.HOLD_STATES or availability in WAITS):
        row.update(eligible=False, reason=availability)
    utilization = observation and observation['quota_utilization']
    row['quota'] = 'observed' if availability == 'rate_limited' or utilization is not None else 'unknown'
    if utilization is not None:
        row['utilization'] = utilization


def plan(document, profiles: list[dict], now: int, cap: int | None = None) -> dict:
    """Pure wave planning over probed ``profiles`` (owner order). Executes nothing.
    ``cap`` is an owner ceiling, so the limit is the lower of it and the plan value."""
    spec = _validate(document)
    if cap is not None:
        spec['max_parallel'] = min(spec['max_parallel'], cap)
    tasks = spec['tasks']
    report, alias_of = _eligibility(profiles, spec['blocked'])
    eligible = [row for row in report if row['eligible']]

    def canonical(label: str) -> str:
        return alias_of.get(label, label)

    grouped: dict[str, list[dict]] = {}
    for label, hold in spec['holds'].items():
        grouped.setdefault(canonical(label), []).append(hold)
    observations = {target: _merged(holds, now) for target, holds in grouped.items()}
    elapsed = {target: _elapsed_deadline(holds, now) for target, holds in grouped.items()}
    active = [{'id': idx, 'profile_id': canonical(task['profile']), 'role': 'implement', 'state': 'launched'}
              for idx, task in enumerate(t for t in tasks.values() if t['status'] == 'running')]
    for label, count in spec['active_load'].items():
        active += [{'id': len(active), 'profile_id': canonical(label), 'role': 'implement',
                    'state': 'launched'} for _ in range(count)]
    directories = {row['label']: row['directory'] for row in eligible}
    # A subscription whose wait elapsed gets one probe task per wave, none while work is active on it.
    recovering = {row['label'] for row in eligible if _recovering(observations.get(row['label']), now)}
    locked = {label for label in recovering if any(entry['profile_id'] == label for entry in active)}
    assignments, pending, waiting = [], [], []
    held = [{'task': task_id, 'outcome': task['outcome'], 'reason': 'attempted_not_rescheduled'}
            for task_id, task in tasks.items() if task['status'] == 'attempted']
    for task_id, task in tasks.items():
        if task['status'] != 'pending':
            continue
        if any(tasks[dep]['status'] != 'completed' for dep in task['depends_on']):
            waiting.append({'task': task_id, 'reason': 'dependencies'})
            continue
        if not eligible:
            waiting.append({'task': task_id, 'reason': 'no_eligible_profile'})
            continue
        open_rows = [row for row in eligible if row['label'] not in locked]
        if not open_rows:
            full = len(active) >= spec['max_parallel']
            waiting.append({'task': task_id, 'reason': 'capacity' if full else 'probe_pending'})
            continue
        policy = {'profiles': [{'id': row['label'], 'provider': 'claude', 'roles': ['implement']}
                               for row in open_rows],
                  'auto_route': True, 'execution_enabled': True, 'max_parallel': spec['max_parallel']}
        decision = routing.choose_profile(policy, 'implement', observations, active, now)
        if decision.profile_id is None:
            entry = {'task': task_id, 'reason': decision.reason}
            if locked and decision.reason != 'capacity':
                entry['reason'] = 'probe_pending'
            elif decision.wait_until is not None:
                entry['wait_until'] = decision.wait_until
            waiting.append(entry)
            continue
        label = decision.profile_id
        is_probe = label in recovering
        if is_probe:
            locked.add(label)
        entry = {'task': task_id, 'profile': label, 'directory': directories[label],
                 'reason': decision.reason, 'probe': is_probe}
        evidence = spec['readiness'].get(label)
        state = _readiness_state(evidence, task_id, now, elapsed.get(label))
        if state == 'ready':
            entry['readiness'] = {'method': evidence.get('method', READINESS_METHODS[0]),
                                  'checked_at': evidence['checked_at']}
            assignments.append(entry)
        else:
            pending.append({**entry, 'readiness': state, 'next': 'capability_check'})
        # Only a ready assignment is projected load. Every pending entry is reserved. It holds
        # its slot and probe turn for the cap and balancing without being reported as load.
        active.append({'id': len(active), 'profile_id': label, 'role': 'implement',
                       'state': 'launched' if state == 'ready' else 'reserved'})
    for row in report:
        _report_state(row, observations.get(canonical(row['label'])), now)
        row['load'] = sum(entry['profile_id'] == row['label'] and entry['state'] == 'launched'
                          for entry in active)
    result = {'schema': SCHEMA, 'execution': 'none', 'now': now, 'max_parallel': spec['max_parallel'],
              'assignments': assignments, 'pending_readiness': pending, 'waiting': waiting, 'held': held,
              'running': [task_id for task_id, task in tasks.items() if task['status'] == 'running'],
              'profiles': report}
    result['usage'] = _usage(tasks, spec['active_load'], result, alias_of)
    return result


def _idle_reason(row: dict, waiting: list[dict], free: int) -> str:
    """Why a listed profile takes no slot in this wave. A profile that is not eligible gives
    its own reason. An eligible one is idle because nothing is left to place, because the
    wave limit is reached or because every remaining task waits for a dependency."""
    if not row['eligible']:
        return row.get('reason') or row['status']
    if not waiting:
        return 'no_pending_task'
    if free == 0 or any(entry['reason'] == 'capacity' for entry in waiting):
        return 'capacity'
    return 'dependencies'


def _usage(tasks: dict, active_load: dict, result: dict, alias_of: dict) -> dict:
    """Report-only capacity and usage figures of a finished plan. Nothing here feeds back
    into routing. Aliases fold into the first label of their subscription, so one
    subscription is one row and its slots are counted once. Quota is repeated as reported
    and never estimated."""
    owners = [row for row in result['profiles'] if 'alias_of' not in row]
    use = {row['label']: dict.fromkeys(USAGE_KINDS, 0) for row in owners}
    outside = 0
    reported = ([(tasks[task_id]['profile'], 'running', 1) for task_id in result['running']]
                + [(label, 'active_load', count) for label, count in active_load.items()])
    for label, kind, count in reported:
        target = alias_of.get(label, label)
        if target in use:
            use[target][kind] += count
        else:
            outside += count
    for kind, entries in (('assigned', result['assignments']), ('pending_readiness', result['pending_readiness'])):
        for entry in entries:
            use[entry['profile']][kind] += 1
    limit = result['max_parallel']
    running, extra = len(result['running']), sum(active_load.values())
    assigned, pending = len(result['assignments']), len(result['pending_readiness'])
    projected = running + extra + assigned + pending
    free = max(0, limit - projected)
    reasons: dict[str, int] = {}
    for entry in result['waiting']:
        reasons[entry['reason']] = reasons.get(entry['reason'], 0) + 1
    ancestors = _ancestors(tasks)
    attempted = {task_id for task_id, task in tasks.items() if task['status'] == 'attempted'}
    by_profile = []
    for row in owners:
        label = row['label']
        entry = {'profile': label, 'subscription': row.get('subscription'),
                 'aliases': [alias for alias, target in alias_of.items() if target == label],
                 'eligible': row['eligible'], 'quota': row['quota'], **use[label]}
        if not any(use[label].values()):
            entry['idle_reason'] = _idle_reason(row, result['waiting'], free)
        by_profile.append(entry)
    eligible = [entry for entry in by_profile if entry['eligible']]
    unknown = [entry for entry in by_profile if entry['quota'] == 'unknown']
    return {
        'slots': {'limit': limit, 'running': running, 'active_load': extra,
                  'reported_active': running + extra, 'assigned': assigned, 'pending_readiness': pending,
                  'projected': projected, 'free': free, 'oversubscribed': max(0, projected - limit)},
        'tasks': {'total': len(tasks),
                  'completed': sum(task['status'] == 'completed' for task in tasks.values()),
                  'running': running, 'assigned': assigned, 'pending_readiness': pending,
                  'waiting': len(result['waiting']), 'held': len(result['held'])},
        'waiting_reasons': reasons,
        'waiting_on_held': [entry['task'] for entry in result['waiting']
                            if entry['reason'] == 'dependencies' and ancestors[entry['task']] & attempted],
        'subscriptions': {'eligible': len(eligible),
                          'in_use': sum('idle_reason' not in entry for entry in by_profile),
                          'idle': sum('idle_reason' in entry for entry in eligible),
                          'not_eligible': len(by_profile) - len(eligible),
                          'unknown_quota': sum(entry['eligible'] for entry in unknown),
                          'projected_on_unknown_quota': sum(entry['assigned'] + entry['pending_readiness']
                                                            for entry in unknown),
                          'active_outside_listed': outside},
        'by_profile': by_profile,
    }


def _recovering(observation: dict | None, now: int) -> bool:
    """A rate_limited or cooldown wait whose deadline has elapsed, so only a probe may run."""
    return (observation is not None and observation['availability'] in WAITS
            and _deadline(observation, now) <= now)


def _no_constant(name):
    """NaN and Infinity are not JSON numbers. Reject them instead of admitting non-finite floats."""
    raise ValueError('non-finite constant ' + name)


def _finite_float(text: str) -> float:
    value = float(text)
    if not math.isfinite(value):
        raise ValueError('non-finite number')
    return value


def _unique(pairs):
    keys = [key for key, _ in pairs]
    _require(len(keys) == len(set(keys)), 'duplicate-key')
    return dict(pairs)


def _read_plan(path: str):
    try:
        with open(path, 'rb') as handle:
            data = handle.read(MAX_PLAN_BYTES + 1)
    except OSError:
        raise PoolError('plan-unreadable') from None
    _require(len(data) <= MAX_PLAN_BYTES, 'plan-too-large')
    try:
        return json.loads(data, object_pairs_hook=_unique, parse_constant=_no_constant,
                          parse_float=_finite_float)
    except ValueError as err:
        raise PoolError(getattr(err, 'code', 'plan-invalid-json')) from None


def _home() -> str:
    home = os.path.realpath(os.path.expanduser('~'))
    try:
        info = os.stat(home)
    except OSError:
        raise PoolError('home-unusable') from None
    _require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid(), 'home-not-owned')
    return home


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog='worker_pool.py', description=__doc__.split('\n\n')[0])
    commands = parser.add_subparsers(dest='command', required=True)
    find = commands.add_parser('discover', help='list profile directories, optionally probe allowed ones')
    find.add_argument('--allow', action='append', default=[], metavar='LABEL')
    find.add_argument('--configured', action='store_true')
    find.add_argument('--probe', action='store_true')
    find.add_argument('--claude', metavar='/ABS/PATH/claude')
    wave = commands.add_parser('plan', help='probe allowed labels and assign one ready wave')
    wave.add_argument('file')
    wave.add_argument('--allow', action='append', default=[], metavar='LABEL')
    wave.add_argument('--configured', action='store_true')
    wave.add_argument('--claude', required=True, metavar='/ABS/PATH/claude')
    args = parser.parse_args(argv)
    try:
        _require(not (args.configured and args.allow), 'configured-excludes-allow')
        if args.command == 'discover':
            _require(args.probe or not args.configured, 'configured-needs-probe')
            _require(args.probe == (args.claude is not None), 'probe-needs-claude')
            home = _home()
            result = (survey_configured(home, read_config(home), args.claude) if args.configured
                      else survey(home, args.allow, args.claude))
        else:
            _require(args.configured or bool(args.allow), 'plan-needs-allow')
            document = _read_plan(args.file)
            _validate(document)
            home = _home()
            config = read_config(home) if args.configured else None
            pool = (survey_configured(home, config, args.claude) if config
                    else survey(home, args.allow, args.claude))
            allowed = [row for row in pool['profiles'] if row['allowed']]
            result = plan(document, allowed, int(time.time()), config and config['max_parallel'])
            result.update(scope=pool['scope'], counts=pool['counts'])
    except PoolError as err:
        print('worker_pool: error: ' + err.code, file=sys.stderr)
        return 2
    json.dump(result, sys.stdout, indent=2)
    sys.stdout.write('\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
