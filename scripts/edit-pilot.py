#!/usr/bin/env python3
"""Attended Edit pilot for ONE disposable toy fixture of the delivery controller.

Operator-only helper for the pilot in docs/EDIT-PILOT.md. It proves that a native Claude
session launched exactly as the controller launches it (same argv, working directory,
profile executable and config directory) can use the Edit tool on calc.py of the toy
repository, before any implementation attempt is spent.

    edit-pilot.py prepare --state ABS
    edit-pilot.py probe --state ABS --evidence NEW_ABS_DIR --confirm-edit

prepare admits the single queued plan under the controller lock, creates the plan and
task worktrees with the engine's own steps, checks the launch preconditions and leaves a
durable STOP. It claims nothing and launches nothing.

probe starts one native session in the prepared task worktree. It holds the repository
lock, reads the ledger read-only and writes its logs under --evidence only. It passes only
when a successful Edit appended the exact marker line to calc.py and the original bytes
were restored and verified. It never runs, resumes, retries or refreshes anything.

A prepared state gets one probe. --evidence must be the directory edit-evidence beside the
state, and it must not exist yet. A refusal before the launch leaves it absent.

SIGINT, SIGHUP and SIGTERM during the probe are recorded and never unwind it. The session
is asked to stop through its own lifecycle and is drained before the lock is released. The
result is then INCOMPLETE, or FAIL when the settled tree shows drift. SIGQUIT, SIGKILL and a
lost machine are not handled, and prepare handles no SIGTERM or SIGHUP (see the guide).

Exit 0 PASS, 1 FAIL (a confirmed failure, which includes a proven refusal of the Edit), 2
INCOMPLETE (nothing proven, which includes any other refused permission). The tool adds
no permission flag and writes no settings. It is not a check for real repositories.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import signal
import stat
import sys
import time

RUNTIME_DIR = Path(__file__).resolve().parents[1] / '.claude' / 'skills' / 'delivery' / 'scripts'
sys.path.insert(0, str(RUNTIME_DIR))

import controller_engine as engine_mod  # noqa: E402  (first: one shared process helper)
import controller as cli  # noqa: E402
import controller_ledger as ledger_mod  # noqa: E402
from controller_engine_io import BRANCH_ROOT, EngineError, private_dir, write_new  # noqa: E402

fx, inbox, inputs = engine_mod.fx, engine_mod.inbox, engine_mod.inputs
process, providers = engine_mod.process, engine_mod.providers
LedgerError = ledger_mod.LedgerError

EXIT = {'PASS': 0, 'FAIL': 1, 'INCOMPLETE': 2}
TASK_ID, TARGET, SETTINGS_PATH = 'fix-add', 'calc.py', '.claude/settings.json'
CALC = b'def add(left, right):\n    return left - right\n'
SETTINGS = {'permissions': {'allow': ['Edit(/calc.py)']}}
TRACKED = frozenset({'.gitignore', TARGET, 'test_calc.py', SETTINGS_PATH})
MARKER_PREFIX = '# edit-pilot-marker '
ALLOWED_TOOLS = frozenset({'Read', 'Edit'})
ACTOR = 'edit-pilot'
PREPARE_PASSES = 8
SETTLE_MARGIN = 30.0
POLL_SECONDS = 0.1
EVIDENCE_NAME = 'edit-evidence'
SIGNALS = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)
STREAM_LIMIT = 16 << 20
STDERR_LIMIT = 1 << 20
# The start of the line Claude Code 2.1.355 writes when it ignores the fixture's one allow rule.
UNTRUSTED_WARNING = (b'Ignoring 1 permissions.allow entry from .claude/settings.json: '
                     b'this workspace has not been trusted.')
ENGINE_ERRORS = (LedgerError, EngineError, inputs.InputError, inbox.RequestError, fx.SpecError,
                 fx.ToolchainError, process.ProcessError, cli.CliError, OSError)

PROMPT = '''\
This is an attended permission probe in a disposable toy repository.
Use only the Read tool and the Edit tool. Do not use Bash or any other tool.
1. Read {target}.
2. Make exactly one Edit to {target} that appends this exact line as a new last line:
{marker}
Change nothing else. Do not create, delete, rename or commit anything.
Then answer with the single word done.
'''


class Pilot(Exception):
    """A refusal or hold with its outcome (FAIL or INCOMPLETE) and a stable code."""

    def __init__(self, outcome, code, detail=''):
        super().__init__(f'{code}: {detail}' if detail else code)
        self.outcome = outcome


class Interrupts:
    """Records SIGINT, SIGHUP and SIGTERM while a probe owns a session. A handler only
    notes the signal, so a repeated one cannot unwind the teardown. A signal that was
    already ignored stays ignored. The earlier handlers return on exit."""

    def __init__(self):
        self.seen, self._previous = [], {}

    def _note(self, signum, _frame):
        self.seen.append(signal.Signals(signum).name)

    def __enter__(self):
        for signum in SIGNALS:
            if signal.getsignal(signum) is not signal.SIG_IGN:
                self._previous[signum] = signal.signal(signum, self._note)
        return self

    def __exit__(self, *_exc):
        for signum, handler in self._previous.items():
            signal.signal(signum, signal.SIG_DFL if handler is None else handler)
        return False


def _report(outcome, message):
    print(f'{outcome}: {message}', file=sys.stderr)
    return EXIT[outcome]


def _git(cwd, *args):
    return inputs._git(cwd, *args)


def _git_text(cwd, *args):
    return _git(cwd, *args).decode('utf-8', 'replace').strip()


# ---- fixture contract (both commands) ------------------------------------------------

def _policy_gaps(policy):
    """Why a recorded policy is not the pilot policy; empty when it is."""
    wanted = {'auto_route': False, 'execution_enabled': True, 'background_enabled': False,
              'max_parallel': 1, 'review_reserve': 0, 'delivery': None}
    gaps = [f'{key} must be {value!r}' for key, value in wanted.items() if policy.get(key) != value]
    if sorted(policy.get('effects', [])) != ['commit', 'integrate']:
        gaps.append('effects must be commit and integrate only')
    if policy.get('limits', {}).get('max_attempts') != 1:
        gaps.append('limits.max_attempts must be 1')
    shape = sorted((p['provider'], tuple(p['roles'])) for p in policy.get('profiles', []))
    if shape != [('claude', ('implement',)), ('codex', ('review',))]:
        gaps.append('profiles must be one implement-only Claude and one review-only Codex')
    return gaps


def _tree_facts(path):
    """Exact Git facts of one work tree: HEAD, branch, every status entry (untracked and
    ignored included) and the index entries."""
    return {'head': _git_text(path, 'rev-parse', '--verify', 'HEAD^{commit}'),
            'branch': _git_text(path, 'rev-parse', '--abbrev-ref', 'HEAD'),
            'status': sorted(item.decode('utf-8', 'surrogateescape') for item in _git(
                path, 'status', '--porcelain=v1', '-z', '--untracked-files=all',
                '--ignored=traditional', '--no-renames').split(b'\0') if item),
            'index': hashlib.sha256(_git(path, 'ls-files', '-s', '-z')).hexdigest()}


def _fixture_gaps(repo, branch='main'):
    """Why a work tree is not the clean toy fixture; empty when it is."""
    facts, gaps = _tree_facts(repo), []
    if facts['branch'] != branch:
        gaps.append(f'branch must be {branch}')
    if facts['status']:
        gaps.append(f"work tree is not clean {facts['status'][:5]}")
    if _git(repo, 'remote').strip():
        gaps.append('the repository must have no remote')
    tracked = {name.decode('utf-8', 'surrogateescape')
               for name in _git(repo, 'ls-files', '-z').split(b'\0') if name}
    if tracked != TRACKED:
        gaps.append(f'tracked files must be exactly {sorted(TRACKED)}')
        return gaps
    if _git(repo, 'show', f'HEAD:{TARGET}') != CALC:
        gaps.append(f'{TARGET} differs from the guide')
    try:
        settings = json.loads(_git(repo, 'show', f'HEAD:{SETTINGS_PATH}'))
    except ValueError:
        settings = None
    if settings != SETTINGS:
        gaps.append(f'{SETTINGS_PATH} must contain only {json.dumps(SETTINGS)}')
    return gaps


def _single_task(ledger):
    """(plan, task view) of the one current plan with the one pilot task."""
    rows = ledger.plans()
    if len(rows) != 1 or rows[0]['stale']:
        raise Pilot('FAIL', 'plan_count', 'the state must hold exactly one current plan')
    plan = ledger.plan(rows[0]['id'])
    tasks = plan['tasks']
    if len(tasks) != 1 or tasks[0]['id'] != TASK_ID or tasks[0]['spec']['write_scope'] != [TARGET] \
            or tasks[0]['spec']['depends_on'] or plan['candidates']:
        raise Pilot('FAIL', 'plan_shape', f'the plan must hold only task {TASK_ID} with scope {TARGET}')
    return plan, tasks[0]


def _claude_profile(policy):
    return next(p for p in policy['profiles'] if p['provider'] == 'claude')


# ---- prepare ------------------------------------------------------------------------

def _fresh_request(ledger, state):
    """The one pending submit request of a state nothing has used yet, else a refusal."""
    status = ledger.status()
    used = [key for key in ('tasks', 'attempts', 'effects', 'checkpoints', 'plan_workspaces')
            if status[key]]
    if ledger.plans() or used or ledger.epoch != 1 or ledger.control() != 'running':
        raise Pilot('FAIL', 'state_not_fresh', 'prepare needs a new state with nothing admitted; '
                    'nothing was changed')
    gaps = _policy_gaps(ledger.policy)
    if gaps:
        raise Pilot('FAIL', 'policy', '; '.join(gaps))
    requests = inbox.list_requests(state)
    if len(requests) != 1 or (requests[0]['action'], requests[0]['status']) != ('submit', 'pending'):
        raise Pilot('FAIL', 'request', 'exactly one pending submit request is needed')
    record, _ = inbox.load_request(state, requests[0]['id'])
    if record['context'] != inbox.current_context(ledger):
        raise Pilot('FAIL', 'request_stale', 'the queued request names another context')
    plan = record['payload']['plan']
    tasks = plan.get('tasks', [])
    if len(tasks) != 1 or tasks[0].get('id') != TASK_ID or tasks[0].get('write_scope') != [TARGET] \
            or tasks[0].get('depends_on'):
        raise Pilot('FAIL', 'plan_shape', f'the plan must hold only task {TASK_ID} with scope {TARGET}')
    repo = ledger.policy['repository']
    gaps = _fixture_gaps(repo)
    if gaps:
        raise Pilot('FAIL', 'fixture', '; '.join(gaps))
    if plan.get('base_sha') != _tree_facts(repo)['head']:
        raise Pilot('FAIL', 'plan_base', 'the plan base is not the fixture HEAD')


def _advance_to_worktree(engine, plan_id):
    """The engine's own preparation steps, without dispatch: checkpoint, bind, worktree."""
    ledger = engine.ledger
    for _ in range(PREPARE_PASSES):
        checkpoint, _changed = engine._plan_checkpoint(ledger.plan(plan_id))
        if checkpoint is None:
            if plan_id in engine.holds:
                break
            continue
        engine._bind(ledger.plan(plan_id), checkpoint)
        engine._ensure_worktrees(ledger.plan(plan_id))
        view = ledger.plan(plan_id)['tasks'][0]
        if view['binding'] is not None and engine._ready(view, ledger.status()['effects']):
            return view
    raise Pilot('INCOMPLETE', 'worktree_unconfirmed', 'the task worktree was not confirmed')


def _launch_preconditions(engine, plan, view):
    """What the controller requires before it would claim and launch this task. Nothing is
    claimed. Returns the chosen profile and the worktree facts."""
    ledger, binding = engine.ledger, view['binding']
    path, base = binding['workspace']['path'], binding['execution_base']
    if plan['id'] in engine.holds or view['id'] in engine.task_holds:
        raise Pilot('INCOMPLETE', 'held', 'the engine holds this plan or task')
    engine._sow(plan, view)
    if engine._policy_held(plan, view, 'base_policy_changed', base, path):
        raise Pilot('INCOMPLETE', 'base_policy_changed', 'the worktree policy is not the committed one')
    observations = {row['profile_id']: row['data'] for row in ledger.status()['observations']}
    profile = engine._choose('implement', observations)
    if profile is None or profile != _claude_profile(engine.policy):
        raise Pilot('INCOMPLETE', 'profile', 'no eligible Claude implement profile')
    providers.build_launch(providers.Invocation(profile['provider'], profile['executable'], path,
                                                'precondition check', 'precheck', profile['config_dir']))
    head, branch = engine.queries.head(path), engine.queries.branch(path)
    if head != base or branch != BRANCH_ROOT + binding['workspace']['cleanup_id'] \
            or engine.queries.changed(path):
        raise Pilot('INCOMPLETE', 'worktree_drift', 'the task worktree is not clean at its base')
    return profile, {'path': path, 'head': head, 'branch': branch}


def _prepare_action(state, found):
    def action(engine, held):
        ledger = engine.ledger
        if held:
            raise Pilot('INCOMPLETE', 'context_hold', 'runtime or rules differ from the recorded context')
        _fresh_request(ledger, state)
        if engine._override_gaps() or not engine.plan_api:
            raise Pilot('INCOMPLETE', 'native_override_unsupported', 'see the controller message')
        try:
            results = inbox.consume_pending(ledger, engine.identity)
            if [item['status'] for item in results] != ['admitted']:
                detail = ', '.join(f"{item['status']} ({item['code']})" for item in results)
                raise Pilot('FAIL', 'not_admitted', detail or 'no request was consumed')
            plan, _view = _single_task(ledger)
            view = _advance_to_worktree(engine, plan['id'])
            found['plan'], found['task'] = plan['id'], view['id']
            found['profile'], found['worktree'] = _launch_preconditions(engine, ledger.plan(plan['id']), view)
        finally:
            ledger.set_control('stopped', actor=ACTOR)
            found['control'] = ledger.control()
        return 0
    return action


def cmd_prepare(args):
    state = cli._abs_arg(args.state, '--state')
    probe = cli._open(state, readonly=True)
    try:
        _fresh_request(probe, state)
    finally:
        probe.close()
    found = {}
    try:
        result = engine_mod._with_engine(state, _prepare_action(state, found))
    finally:
        if 'control' in found:
            print(f"control: {found['control']} (durable STOP; this tool never resumes)")
    if result != 0:
        raise Pilot('INCOMPLETE', 'locked', 'another controller holds this repository; nothing ran')
    profile, worktree = found['profile'], found['worktree']
    print(f"plan: {found['plan']}\ntask: {found['task']}\nworktree: {worktree['path']}\n"
          f"branch: {worktree['branch']}\nhead: {worktree['head']}\n"
          f"profile: {profile['id']} ({profile['provider']}, implement)\n"
          f"executable: {profile['executable']}\nconfig_dir: {profile['config_dir']}")
    return _report('PASS', 'plan admitted and task worktree prepared under STOP; nothing was '
                   'claimed or launched')


# ---- probe --------------------------------------------------------------------------

def _evidence_path(text, state):
    """The one evidence directory of a prepared state. It is the fixed sibling of the
    state and must not exist, so a state that was probed once refuses every later probe."""
    path = cli._abs_arg(text, '--evidence')
    parent = os.path.dirname(state)
    if path != os.path.join(parent, EVIDENCE_NAME) or os.path.realpath(parent) != parent:
        raise Pilot('FAIL', 'evidence_path', f'--evidence must be {EVIDENCE_NAME} beside the state, '
                    'under a symlink-free parent. Nothing ran')
    if os.path.lexists(path):
        raise Pilot('FAIL', 'evidence_path', '--evidence exists. A prepared state gets one probe and '
                    'this one is used. Nothing ran')
    return path


def _claim_evidence(path, state, roots):
    """Create the private evidence directory. This spends the single probe of the state."""
    if ledger_mod._overlaps(path, [state, *roots]):
        raise Pilot('FAIL', 'evidence_inside', '--evidence must be outside the state and the repository')
    try:
        return private_dir(path, 'new')
    except EngineError as err:
        raise Pilot('FAIL', 'evidence_path', f'--evidence could not be created new ({err.code}). '
                    'Nothing ran') from err


def _ledger_mark(ledger, state):
    view = {'status': ledger.status(), 'events': len(ledger.events(limit=1 << 30)),
            'requests': inbox.list_requests(state)}
    return hashlib.sha256(json.dumps(view, sort_keys=True, default=str).encode()).hexdigest()


def _probe_context(ledger, state):
    """Validate the prepared, stopped fixture. Returns what the launch needs."""
    policy = ledger.policy
    gaps = _policy_gaps(policy)
    if gaps:
        raise Pilot('FAIL', 'policy', '; '.join(gaps))
    if ledger.control() != 'stopped':
        raise Pilot('INCOMPLETE', 'control_required', 'the probe needs the durable STOP that prepare left')
    cli._current_identity(policy, ledger.identity, 'probed')
    plan, view = _single_task(ledger)
    status, work = ledger.status(), ledger.owned_work()
    if status['attempts'] or work['attempts'] or work['effects']:
        raise Pilot('INCOMPLETE', 'owned_work', 'the state has attempts or unresolved effects')
    if any(item['status'] == 'pending' for item in inbox.list_requests(state)):
        raise Pilot('INCOMPLETE', 'request_pending', 'a queued request is waiting')
    binding = view['binding']
    if view['state'] != 'pending' or view['result'] is not None or binding is None:
        raise Pilot('INCOMPLETE', 'task_state', 'the task is not pending with a binding')
    path, cleanup = binding['workspace']['path'], binding['workspace']['cleanup_id']
    created = [e for e in status['effects'] if e['kind'] == 'worktree.create' and e['spec'].get('path') == path]
    if len(created) != 1 or (created[0]['state'], created[0]['owner'], created[0]['task_id']) != (
            'done', 'task', TASK_ID):
        raise Pilot('INCOMPLETE', 'workspace_unconfirmed', 'the ledger has no confirmed task worktree')
    workspaces = os.path.join(state, ledger_mod.WORKSPACE_DIR)
    info = os.lstat(path)
    if (os.path.dirname(path) != workspaces or os.path.realpath(path) != path
            or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.geteuid()):
        raise Pilot('FAIL', 'workspace_unsafe', 'the task worktree is not a controller workspace')
    layout = _git_text(path, 'rev-parse', '--path-format=absolute', '--show-toplevel',
                       '--git-common-dir').splitlines()
    if [os.path.realpath(line) for line in layout] != [path, ledger.common_dir]:
        raise Pilot('FAIL', 'workspace_unlinked', 'the worktree is not linked to the controller repository')
    gaps = _fixture_gaps(path, BRANCH_ROOT + cleanup)
    facts = _tree_facts(path)
    if facts['head'] != binding['execution_base'] or facts['head'] != plan['base_sha']:
        gaps.append('worktree HEAD is not the execution base')
    if _read_plain(os.path.join(path, TARGET)) != CALC:
        gaps.append(f'{TARGET} in the worktree is not the original file')
    if gaps:
        raise Pilot('FAIL', 'fixture', '; '.join(gaps))
    return {'plan': plan['id'], 'worktree': path, 'facts': facts, 'profile': _claude_profile(policy),
            'timeout': float(policy['limits']['attempt_seconds']),
            'repository': _tree_facts(policy['repository'])}


def _read_plain(path, limit=1 << 20):
    """Bytes of a single-link regular file read without following a link, else None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            return None
        return os.read(fd, limit + 1)
    finally:
        os.close(fd)


def _restore(path, original, edited):
    """Cut the known marker off again. Only a single-link regular file that still holds
    exactly ``edited`` is touched, through one descriptor and without following a link."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return 'unsafe'
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
            return 'unsafe'
        if info.st_size != len(edited) or os.read(fd, len(edited) + 1) != edited:
            return 'unrecognized'
        os.ftruncate(fd, len(original))
        os.fsync(fd)
    except OSError:
        return 'unsafe'
    finally:
        os.close(fd)
    return 'restored'


def _await_settled(owned, timeout, interrupts):
    """Poll the owned session until it is finalizable. A recorded signal or the time limit
    publishes STOP once through the owned lifecycle. Its bootstrap then ends its own
    process group, and this waits a bounded drain for that. Nothing is signalled here.
    Returns (last recovery, stop status or None)."""
    limit = time.monotonic() + timeout + providers.DEFAULT_TERM_GRACE + providers.DEFAULT_LINGER \
        + SETTLE_MARGIN
    stop_status, drain_until = None, None
    while True:
        recovery = owned.poll()
        if recovery.state in process.FINALIZABLE_STATES:
            break
        live = recovery.state in process.ACTIVE_STATES or (
            recovery.state == 'unknown' and recovery.identity_status != 'not-owned')
        now = time.monotonic()
        if not live or (stop_status is not None and now >= drain_until):
            break
        if stop_status is None and (interrupts.seen or now >= limit):
            stop_status, drain_until = owned.request_stop(), now + engine_mod.DRAIN
        time.sleep(POLL_SECONDS)
    return recovery, stop_status


def _launch(context, attempts_root, prompt, interrupts, report):
    """One native session through the provider lifecycle the controller uses. Facts go
    into the report as they become known, so an error at any step keeps them. Returns
    (attempt path, provider outcome or None)."""
    profile, timeout = context['profile'], context['timeout']
    invocation = providers.Invocation(profile['provider'], profile['executable'], context['worktree'],
                                      prompt, f'pilot-{secrets.token_hex(4)}', profile['config_dir'])
    attempt = providers.create_attempt(attempts_root, invocation, timeout_seconds=timeout)
    report['attempt'] = str(attempt)
    pending = providers.spawn(attempt)
    try:
        if interrupts.seen:
            providers.request_stop(attempt)  # the release below then refuses and nothing launches
        owned = pending.release()
    except BaseException:
        pending.abort()
        raise
    report['launched'] = True
    try:
        recovery, report['stop_status'] = _await_settled(owned, timeout, interrupts)
    except BaseException:
        report['stop_status'] = owned.request_stop()  # no drain follows and the hold says so
        raise
    report['lifecycle_state'] = recovery.state
    if recovery.state not in process.FINALIZABLE_STATES:
        return attempt, None
    return attempt, engine_mod.Engine._finalize_native(attempt, owned)


def _tool_evidence(attempt, outcome):
    """(calls, results, denials, problem) from the hashed native stdout. calls are the
    tool_use blocks the assistant sent, results maps a call id to whether its tool_result
    was an error. denials holds the (call id, tool name) pairs that Claude's own denial
    records name in full. Reading stops at the first shape it cannot vouch for and names it
    as the problem. A result counts only for a call id seen before it, once, with a boolean
    is_error. An absent is_error means no error."""
    reference = (outcome.raw_logs or {}).get('stdout')
    data = _read_plain(providers.process_attempt(attempt) / process.STDOUT, STREAM_LIMIT)
    if not isinstance(reference, dict) or data is None \
            or hashlib.sha256(data).hexdigest() != reference.get('sha256'):
        return [], {}, set(), 'the stream does not match its recorded hash'
    calls, results, denials = [], {}, set()
    for number, line in enumerate(data.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            event = json.loads(line)
        except ValueError:
            return calls, results, denials, f'line {number} is not JSON'
        if not isinstance(event, dict):
            return calls, results, denials, f'line {number} is not an object'
        kind = event.get('type')
        denials.update(_denial_records(event))
        if kind not in ('assistant', 'user'):
            continue
        message = event.get('message')
        content = message.get('content') if isinstance(message, dict) else None
        if isinstance(content, str):
            continue
        if not isinstance(content, list) or not all(isinstance(block, dict) for block in content):
            return calls, results, denials, f'line {number} has no content blocks'
        for block in content:
            if kind == 'assistant' and block.get('type') == 'tool_use':
                ident, name, given = block.get('id'), block.get('name'), block.get('input')
                if type(ident) is not str or not ident or type(name) is not str \
                        or not isinstance(given, dict) or any(call['id'] == ident for call in calls):
                    return calls, results, denials, f'line {number} holds an invalid tool_use'
                calls.append({'id': ident, 'name': name, 'input': given})
            elif kind == 'user' and block.get('type') == 'tool_result':
                ident, error = block.get('tool_use_id'), block.get('is_error', False)
                if type(ident) is not str or ident in results or type(error) is not bool \
                        or all(call['id'] != ident for call in calls):
                    return calls, results, denials, f'line {number} holds an invalid tool_result'
                results[ident] = error
    return calls, results, denials, None


def _project_rule(attempt, outcome):
    """'rule_ignored_untrusted' when a line of the settled session's stderr starts with the
    known warning, 'not_seen' when none does and 'unread' when the log cannot be vouched for.
    Diagnostic only. It runs after the verdict, raises nothing and returns no log text."""
    try:
        reference = outcome.raw_logs['stderr']
        path = providers.process_attempt(attempt) / process.STDERR
        if reference['path'] != str(path) or reference['size'] > STDERR_LIMIT:
            return 'unread'
        data = providers._read_owned(path, STDERR_LIMIT)
        if len(data) != reference['size'] or hashlib.sha256(data).hexdigest() != reference['sha256']:
            return 'unread'
    except Exception:  # any gap in this evidence has the one stable name 'unread'
        return 'unread'
    seen = any(line.startswith(UNTRUSTED_WARNING) for line in data.splitlines())
    return 'rule_ignored_untrusted' if seen else 'not_seen'


def _denial_records(event):
    """The (call id, tool name) pairs of one event's denial records. A record that lacks
    either name proves nothing about a tool and is left out."""
    records = []
    if event.get('type') == 'result' and isinstance(event.get('permission_denials'), list):
        records = event['permission_denials']
    elif 'permission_denied' in (event.get('type'), event.get('subtype')):
        records = [event]
    pairs = [(item.get('tool_use_id'), item.get('tool_name')) for item in records if isinstance(item, dict)]
    return {pair for pair in pairs if all(type(value) is str for value in pair)}


def _names_target(call, worktree):
    """True when an Edit call names calc.py of this worktree."""
    path = call['input'].get('file_path')
    return type(path) is str and \
        os.path.realpath(os.path.join(worktree, path)) == os.path.join(worktree, TARGET)


def _edit_proven(calls, results, worktree, marker):
    """True for exactly one Edit call that names this calc.py, carries the marker in its
    new text and has its own result without an error."""
    edits = [call for call in calls if call['name'] == 'Edit']
    if len(edits) != 1:
        return False
    text = edits[0]['input'].get('new_string')
    return (_names_target(edits[0], worktree) and type(text) is str and marker in text
            and results.get(edits[0]['id']) is False)


def _edit_refused(calls, results, denials, worktree):
    """True when a denial record names an Edit call of this calc.py by id and tool, and
    every Edit call of the session ended with an error."""
    edits = [call for call in calls if call['name'] == 'Edit']
    return all(results.get(call['id']) is True for call in edits) and any(
        (call['id'], 'Edit') in denials and _names_target(call, worktree) for call in edits)


def _drifted(report):
    """True when a finished check of the settled tree found drift. The defaults of a report
    ('unread', 'not-attempted', no changes, None) mean the check did not run and prove nothing."""
    return (report['file'] == 'unrecognized' or report['restore'] in ('unsafe', 'unrecognized')
            or bool(report['other_changes']) or report['tree_restored'] is False)


def _verdict(report):
    """(outcome, code) from the collected facts. Order matters. A process that is not
    shown to have ended decides first. Drift found after that stays a failure, whatever
    signal or failed step came with it. An interruption and a failed step decide before
    anything else the tree or the stream says, and neither can pass."""
    if report['launched'] and not report['settled']:
        return 'INCOMPLETE', 'process_unsettled'
    if report['launched'] and _drifted(report):
        return 'FAIL', 'drift'
    if report['signals']:
        return 'INCOMPLETE', 'interrupted'
    if not report['launched']:
        return 'INCOMPLETE', 'not_launched'
    if report['errors'] or report['tree_restored'] is None:
        return 'INCOMPLETE', 'step_failed'
    if report['category'] == 'permission_denied':
        # Any further reason, such as a missing terminal, means the session did not end cleanly.
        if report['edit_refused'] and report['file'] == 'original' \
                and report['reasons'] == ['permission-denied']:
            return 'FAIL', 'edit_denied'
        return 'INCOMPLETE', 'permission_unproven'
    if report['forbidden_tools']:
        return 'FAIL', 'tool_outside_probe'
    if report['category'] != 'success' or not report['execution_admitted']:
        return 'INCOMPLETE', f"terminal_{report['category']}"
    if report['file'] == 'original':
        return 'FAIL', 'no_edit'
    if report['tool_evidence'] != 'ok' or not report['edit_proven']:
        return 'INCOMPLETE', 'edit_evidence_gap'
    if not report['ledger_unchanged']:
        return 'INCOMPLETE', 'ledger_changed'
    return 'PASS', 'edit_confirmed'


def _inspect_and_restore(report, context, repository, edited):
    """Read the settled file, cut the exact marker off again and verify the tree. The
    restore needs no Git, so a Git call that a terminal signal ends cannot skip it."""
    worktree = context['worktree']
    target = os.path.join(worktree, TARGET)
    report['file'] = {CALC: 'original', edited: 'edited'}.get(_read_plain(target), 'unrecognized')
    if report['file'] == 'edited':
        report['restore'] = _restore(target, CALC, edited)
    after = _tree_facts(worktree)
    known = [f' M {TARGET}'] if report['file'] == 'unrecognized' else []
    report['other_changes'] = [item for item in after['status'] if item not in known] + [
        key for key in ('head', 'branch', 'index') if after[key] != context['facts'][key]]
    report['tree_restored'] = (_read_plain(target) == CALC and after == context['facts']
                               and _tree_facts(repository) == context['repository'])


def _read_tools(report, attempt, outcome, marker):
    calls, results, denials, problem = _tool_evidence(attempt, outcome)
    report['tools'] = [call['name'] for call in calls]
    report['forbidden_tools'] = sorted(set(report['tools']) - ALLOWED_TOOLS)
    report['tool_evidence'] = 'ok' if problem is None else problem
    report['edit_proven'] = problem is None and _edit_proven(calls, results, report['worktree'], marker)
    report['edit_refused'] = problem is None and _edit_refused(calls, results, denials, report['worktree'])


def _step(report, name, action, *args):
    """Run one step of the probe. A failure is kept in the report and can never pass."""
    try:
        return action(*args)
    except Exception as err:  # every step failure must reach the report with its name
        detail = getattr(err, 'code', None) or str(err) or 'no detail'
        report['errors'].append(f'{name}: {type(err).__name__}: {detail}'[:400])
        return None


def _run_probe(ledger, state, context, evidence, interrupts):
    """The single probe. It always returns a report with an outcome. The marker is cut
    off before the stream is read, and only after the session is shown to have ended."""
    worktree, profile = context['worktree'], context['profile']
    marker = MARKER_PREFIX + secrets.token_hex(8)
    edited = CALC + marker.encode() + b'\n'
    report = {'version': 5, 'started_at': ledger_mod._now(), 'state': state, 'plan_id': context['plan'],
              'task_id': TASK_ID, 'role': 'implement', 'worktree': worktree, 'head': context['facts']['head'],
              'branch': context['facts']['branch'], 'profile': profile, 'marker': marker,
              'attempt': None, 'argv': None, 'launched': False, 'stop_status': None,
              'lifecycle_state': None, 'lifecycle_gap': None, 'settled': False, 'signals': [],
              'errors': [], 'category': None, 'execution_admitted': False, 'reasons': [],
              'session_id': None, 'observed_model': None, 'tools': [], 'forbidden_tools': [],
              'tool_evidence': 'not-read', 'edit_proven': False, 'edit_refused': False, 'file': 'unread',
              'restore': 'not-attempted', 'other_changes': [], 'tree_restored': None,
              'ledger_unchanged': False, 'project_rule': 'unread'}
    mark = _step(report, 'ledger', _ledger_mark, ledger, state)
    report['argv'] = _step(report, 'argv', lambda: list(providers.build_launch(providers.Invocation(
        profile['provider'], profile['executable'], worktree, 'x', 'argv', profile['config_dir'])).argv))
    attempt, outcome = None, None
    if not report['errors']:
        attempt, outcome = _step(report, 'launch', lambda: _launch(
            context, private_dir(os.path.join(evidence, 'attempts'), 'new'),
            PROMPT.format(target=os.path.join(worktree, TARGET), marker=marker), interrupts,
            report)) or (None, None)
    if outcome is not None:
        report['lifecycle_gap'] = engine_mod._lifecycle_gap('native', str(attempt))
        report['settled'] = report['lifecycle_gap'] is None
        report.update(category=outcome.category, execution_admitted=outcome.execution_admitted,
                      reasons=list(outcome.reasons), session_id=outcome.session_id,
                      observed_model=outcome.observed_model)
    if report['settled']:
        _step(report, 'restore', _inspect_and_restore, report, context, ledger.policy['repository'], edited)
        _step(report, 'tools', _read_tools, report, attempt, outcome, marker)
    report['ledger_unchanged'] = mark is not None and _step(report, 'ledger', _ledger_mark, ledger, state) == mark
    report['signals'] = list(interrupts.seen)
    report['outcome'], report['code'] = _verdict(report)
    if report['settled']:
        report['project_rule'] = _project_rule(attempt, outcome)
    report['ended_at'] = ledger_mod._now()
    return report


HOLDS = {
    'process_unsettled': 'A session process was not shown to have ended and may still run. Nothing was '
                         'restored. Look at the worktree and the report first. ',
    'drift': 'The worktree or the repository differs from its state before the probe. The probe removes '
             'only its own marker, so any other change is still there. Look at the worktree and the '
             'report, and keep both. ',
    'interrupted': 'A signal reached the probe. A started session was shown to have ended before the '
                   'lock was released. Look at the worktree and the report. ',
    'not_launched': 'No session was shown to start. The report names the step that failed. ',
    'step_failed': 'A step after the launch failed and the report names it. Look at the worktree and '
                   'the report. ',
    'edit_denied': 'Claude refused the Edit of calc.py and the log proves it. Only this probe failed. '
                   'The dependent delivery is INCOMPLETE because no implementation ran. Decide the '
                   'native permission yourself, because this tool never changes it. ',
    'permission_unproven': 'A permission was refused and the log does not prove a refused Edit of '
                           'calc.py in a session that ended cleanly. Read the report before you decide '
                           'anything. ',
}
PROJECT_RULE_NOTES = {
    'rule_ignored_untrusted': 'Claude reported that it ignored the allow rule in .claude/settings.json of '
                              'the toy because the workspace is not trusted. This alone does not prove why '
                              'a call failed, and it does not change the result. Read "Workspace trust" in '
                              'docs/EDIT-PILOT.md before you decide anything.',
    'not_seen': 'The known warning about an ignored project rule was not seen. This does not show that the '
                'workspace is trusted.',
    'unread': 'The error log of the session was not read or could not be verified, so nothing is known '
              'about an ignored project rule.',
}


def cmd_probe(args):
    state = cli._abs_arg(args.state, '--state')
    if not args.confirm_edit:
        raise Pilot('INCOMPLETE', 'not_confirmed', 'probe starts a real session that edits a file; '
                    'pass --confirm-edit to run it. Nothing ran')
    evidence = _evidence_path(args.evidence, state)
    ledger = cli._open(state, readonly=True)
    lock = None
    with Interrupts() as interrupts:  # the earlier handlers return only after the lock is released
        try:
            lock = ledger_mod._acquire(ledger.common_dir)
            context = _probe_context(ledger, state)
            roots = ledger_mod._repository_roots(ledger.policy['repository'], ledger.common_dir)
            if interrupts.seen:
                raise Pilot('INCOMPLETE', 'interrupted', f'{interrupts.seen[0]} arrived before the launch. '
                            'Nothing ran and the probe of this state is unused')
            _claim_evidence(evidence, state, roots)
            report = _run_probe(ledger, state, context, evidence, interrupts)
            path = os.path.join(evidence, 'report.json')
            try:
                write_new(path, (json.dumps(report, indent=2, sort_keys=True) + '\n').encode())
            except OSError as err:
                outcome = 'FAIL' if report['code'] == 'drift' else 'INCOMPLETE'
                raise Pilot(outcome, 'report_unwritten', f"the probe ended as {report['outcome']} "
                            f"{report['code']} and its report could not be written "
                            f'({type(err).__name__}). Hold and do not continue with this state') from err
        finally:
            if lock is not None:
                ledger_mod._release(lock)
            ledger.close()
    profile = report['profile']
    print(f"worktree: {report['worktree']}\nhead: {report['head']}\n"
          f"profile: {profile['id']} ({profile['provider']}, implement)\n"
          f"terminal: {report['category']} (lifecycle {report['lifecycle_state']})\n"
          f"signals: {', '.join(report['signals']) or 'none'}\n"
          f"tools: {', '.join(report['tools']) or 'none seen'}\n"
          f"file: {report['file']}; restore: {report['restore']}; tree restored: {report['tree_restored']}\n"
          f"project rule: {report['project_rule']}. {PROJECT_RULE_NOTES[report['project_rule']]}\n"
          f"report: {path}")
    for error in report['errors']:
        print(f'failed step: {error}')
    if report['outcome'] == 'PASS':
        return _report('PASS', 'a successful Edit appended the marker and the original bytes were '
                       'restored and verified. The state is still stopped; continuing is your decision')
    return _report(report['outcome'], f"{report['code']}; hold. {HOLDS.get(report['code'], '')}"
                   'Do not continue with this state. Nothing was retried, the state is still stopped '
                   'and its single probe is used')


def build_parser():
    parser = argparse.ArgumentParser(prog='edit-pilot.py', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    prepare = sub.add_parser('prepare', help='admit the queued toy plan and prepare its worktree under STOP')
    prepare.add_argument('--state', required=True, help='absolute state directory')
    probe = sub.add_parser('probe', help='start one native session that appends a marker to calc.py')
    probe.add_argument('--state', required=True, help='absolute state directory')
    probe.add_argument('--evidence', required=True,
                       help='the new directory edit-evidence beside the state, for private logs')
    probe.add_argument('--confirm-edit', action='store_true',
                       help='required: you attend this run and accept one edit of the toy calc.py')
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        return {'prepare': cmd_prepare, 'probe': cmd_probe}[args.command](args)
    except Pilot as err:
        return _report(err.outcome, str(err))
    except cli.CliError as err:
        return _report(err.outcome, str(err))
    except LedgerError as err:
        return _report('INCOMPLETE' if err.code in cli.INCOMPLETE_CODES else 'FAIL', str(err))
    except ENGINE_ERRORS as err:
        return _report('INCOMPLETE', f"{getattr(err, 'code', type(err).__name__)}: stopped before a result")
    except KeyboardInterrupt:
        return _report('INCOMPLETE', 'interrupted')


if __name__ == '__main__':
    sys.exit(main())
