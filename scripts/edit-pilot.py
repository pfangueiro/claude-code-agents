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

Exit 0 PASS, 1 FAIL (a confirmed failure), 2 INCOMPLETE (nothing proven). The tool adds
no permission flag and writes no settings. It is not a check for real repositories.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import secrets
import stat
import sys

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
STREAM_LIMIT = 16 << 20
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

def _evidence_dir(text, state, roots):
    """Create the new private evidence directory outside the state and every repository root."""
    path = cli._abs_arg(text, '--evidence')
    parent = os.path.dirname(path)
    if os.path.lexists(path) or not os.path.isdir(parent) or os.path.realpath(parent) != parent:
        raise Pilot('FAIL', 'evidence_path', '--evidence must be a new directory under an existing '
                    'symlink-free parent')
    if ledger_mod._overlaps(path, [state, *roots]):
        raise Pilot('FAIL', 'evidence_inside', '--evidence must be outside the state and the repository')
    return private_dir(path, 'new')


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


def _launch(context, attempts_root, prompt):
    """One native session through the provider lifecycle the controller uses. Returns
    (attempt path, settlement, provider outcome or None)."""
    profile, timeout = context['profile'], context['timeout']
    invocation = providers.Invocation(profile['provider'], profile['executable'], context['worktree'],
                                      prompt, f'pilot-{secrets.token_hex(4)}', profile['config_dir'])
    attempt = providers.create_attempt(attempts_root, invocation, timeout_seconds=timeout)
    pending = providers.spawn(attempt)
    try:
        owned = pending.release()
    except BaseException:
        pending.abort()
        raise
    budget = timeout + providers.DEFAULT_TERM_GRACE + providers.DEFAULT_LINGER + SETTLE_MARGIN
    try:
        settled = providers.settle(owned, budget, engine_mod.DRAIN)
    except KeyboardInterrupt:
        settled = providers.settle(owned, 0.0, engine_mod.DRAIN)
        settled = providers.Settlement(settled.state, 'interrupted', settled.identity_status, False,
                                       settled.stop_status)
    outcome = None
    if settled.state in process.FINALIZABLE_STATES:
        outcome = engine_mod.Engine._finalize_native(attempt, owned)
    return attempt, settled, outcome


def _tool_calls(attempt, outcome):
    """(calls, results) from the hashed native stdout: every tool_use block the assistant
    sent and whether each tool_result came back as an error."""
    reference = (outcome.raw_logs or {}).get('stdout')
    data = _read_plain(providers.process_attempt(attempt) / process.STDOUT, STREAM_LIMIT)
    if reference is None or data is None or hashlib.sha256(data).hexdigest() != reference['sha256']:
        return None, None
    calls, results = [], {}
    for line in data.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        message = event.get('message') if isinstance(event, dict) else None
        content = message.get('content') if isinstance(message, dict) else None
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if event.get('type') == 'assistant' and block.get('type') == 'tool_use':
                calls.append({'id': block.get('id'), 'name': block.get('name'),
                              'input': block.get('input') if isinstance(block.get('input'), dict) else {}})
            elif event.get('type') == 'user' and block.get('type') == 'tool_result':
                results[block.get('tool_use_id')] = block.get('is_error') is True
    return calls, results


def _edit_proven(calls, results, worktree):
    target = os.path.join(worktree, TARGET)
    edits = [call for call in calls if call['name'] == 'Edit']
    if len(edits) != 1 or type(edits[0]['input'].get('file_path')) is not str:
        return False
    named = os.path.realpath(os.path.join(worktree, edits[0]['input']['file_path']))
    return named == target and results.get(edits[0]['id']) is False


def _verdict(report):
    """(outcome, code) from the collected facts. Order matters: an unsettled process or a
    drifted tree decides before anything the stream says."""
    if not report['settled']:
        return 'INCOMPLETE', 'process_unsettled'
    if report['file'] == 'unrecognized' or report['restore'] in ('unsafe', 'unrecognized') \
            or report['other_changes'] or not report['tree_restored']:
        return 'FAIL', 'drift'
    if report['category'] == 'permission_denied':
        return 'FAIL', 'edit_denied'
    if report['forbidden_tools']:
        return 'FAIL', 'tool_outside_probe'
    if report['category'] != 'success' or not report['execution_admitted']:
        return 'INCOMPLETE', f"terminal_{report['category']}"
    if report['file'] == 'original':
        return 'FAIL', 'no_edit'
    if not report['edit_proven']:
        return 'INCOMPLETE', 'edit_evidence_gap'
    if not report['ledger_unchanged']:
        return 'INCOMPLETE', 'ledger_changed'
    return 'PASS', 'edit_confirmed'


def _run_probe(ledger, state, context, evidence):
    worktree, profile = context['worktree'], context['profile']
    target = os.path.join(worktree, TARGET)
    marker = MARKER_PREFIX + secrets.token_hex(8)
    edited = CALC + marker.encode() + b'\n'
    mark = _ledger_mark(ledger, state)
    started = ledger_mod._now()
    attempt, settled, outcome = _launch(context, private_dir(os.path.join(evidence, 'attempts'), 'new'),
                                        PROMPT.format(target=target, marker=marker))
    gap = engine_mod._lifecycle_gap('native', str(attempt))
    report = {'version': 1, 'started_at': started, 'state': state, 'plan_id': context['plan'],
              'task_id': TASK_ID, 'role': 'implement', 'worktree': worktree, 'head': context['facts']['head'],
              'branch': context['facts']['branch'], 'profile': profile, 'marker': marker,
              'attempt': str(attempt), 'argv': list(providers.build_launch(providers.Invocation(
                  profile['provider'], profile['executable'], worktree, 'x', 'argv', profile['config_dir'])).argv),
              'lifecycle_state': settled.state, 'lifecycle_gap': gap,
              'settled': bool(settled.settled and outcome is not None and gap is None),
              'category': None, 'execution_admitted': False, 'reasons': [], 'session_id': None,
              'observed_model': None, 'tools': [], 'forbidden_tools': [], 'edit_proven': False,
              'file': 'unread', 'restore': 'not-attempted', 'other_changes': [], 'tree_restored': False,
              'ledger_unchanged': False}
    if outcome is not None:
        report.update(category=outcome.category, execution_admitted=outcome.execution_admitted,
                      reasons=list(outcome.reasons), session_id=outcome.session_id,
                      observed_model=outcome.observed_model)
        calls, results = _tool_calls(attempt, outcome)
        if calls is not None:
            report['tools'] = [call['name'] for call in calls]
            report['forbidden_tools'] = sorted({str(call['name']) for call in calls} - ALLOWED_TOOLS)
            report['edit_proven'] = _edit_proven(calls, results, worktree)
    if report['settled']:
        content = _read_plain(target)
        report['file'] = {CALC: 'original', edited: 'edited'}.get(content, 'unrecognized')
        after = _tree_facts(worktree)
        expected = [f' M {TARGET}'] if report['file'] != 'original' else []
        report['other_changes'] = [item for item in after['status'] if item not in expected] + [
            key for key in ('head', 'branch', 'index') if after[key] != context['facts'][key]]
        if report['file'] == 'edited':
            report['restore'] = _restore(target, CALC, edited)
        report['tree_restored'] = (_read_plain(target) == CALC and _tree_facts(worktree) == context['facts']
                                   and _tree_facts(ledger.policy['repository']) == context['repository'])
    report['ledger_unchanged'] = _ledger_mark(ledger, state) == mark
    report['outcome'], report['code'] = _verdict(report)
    report['ended_at'] = ledger_mod._now()
    return report


def cmd_probe(args):
    state = cli._abs_arg(args.state, '--state')
    if not args.confirm_edit:
        raise Pilot('INCOMPLETE', 'not_confirmed', 'probe starts a real session that edits a file; '
                    'pass --confirm-edit to run it. Nothing ran')
    ledger = cli._open(state, readonly=True)
    lock = None
    try:
        lock = ledger_mod._acquire(ledger.common_dir)
        context = _probe_context(ledger, state)
        roots = ledger_mod._repository_roots(ledger.policy['repository'], ledger.common_dir)
        evidence = _evidence_dir(args.evidence, state, roots)
        report = _run_probe(ledger, state, context, evidence)
        path = os.path.join(evidence, 'report.json')
        write_new(path, (json.dumps(report, indent=2, sort_keys=True) + '\n').encode())
    finally:
        if lock is not None:
            ledger_mod._release(lock)
        ledger.close()
    profile = report['profile']
    print(f"worktree: {report['worktree']}\nhead: {report['head']}\n"
          f"profile: {profile['id']} ({profile['provider']}, implement)\n"
          f"terminal: {report['category']} (lifecycle {report['lifecycle_state']})\n"
          f"tools: {', '.join(map(str, report['tools'])) or 'none seen'}\n"
          f"file: {report['file']}; restore: {report['restore']}; tree restored: {report['tree_restored']}\n"
          f"report: {path}")
    if report['outcome'] == 'PASS':
        return _report('PASS', 'a successful Edit appended the marker and the original bytes were '
                       'restored and verified. The state is still stopped; continuing is your decision')
    return _report(report['outcome'], f"{report['code']}; hold. Do not continue with this state. "
                   'Nothing was retried and the state is still stopped')


def build_parser():
    parser = argparse.ArgumentParser(prog='edit-pilot.py', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True, metavar='COMMAND')
    prepare = sub.add_parser('prepare', help='admit the queued toy plan and prepare its worktree under STOP')
    prepare.add_argument('--state', required=True, help='absolute state directory')
    probe = sub.add_parser('probe', help='start one native session that appends a marker to calc.py')
    probe.add_argument('--state', required=True, help='absolute state directory')
    probe.add_argument('--evidence', required=True, help='new absolute directory for private logs')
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
