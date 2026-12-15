#!/usr/bin/env python3
"""SDLC framework statusline provider for the Codex TUI (newline-delimited MCP over stdio).

Read-only and stdlib-only. Each resource read renders the displayed thread's snapshot plus
the installed framework build taken from the sibling manifest.json (source_sha,
framework_version, framework_ahead). It never writes files, logs snapshots or runs project
code; the only subprocess is a bounded `git symbolic-ref` for the git-branch item.

`--qwen` is an opt-in one-shot mode for the Qwen Code status line: it reads one bounded JSON
payload from stdin and prints one plain-text line. The build comes from the user-installed
Codex manifest (~/.codex/framework/manifest.json); it runs no subprocess and reads nothing else."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import time
import unicodedata

SERVER = 'sdlc-statusline'
URI = 'ui://sdlc-statusline/footer'
STATE_KEY = 'com.openai/codex-statusline-state'
TOOL = {
    'name': 'statusline',
    'title': 'SDLC framework',
    'description': 'Show the installed SDLC framework build and the selected Codex items in the footer.',
    'inputSchema': {'type': 'object', 'properties': {}},
    '_meta': {'openai/ui': {'entrypoints': [{'type': 'statusline', 'resourceUri': URI}]}},
}
MANIFEST = Path(__file__).absolute().parent / 'manifest.json'
MANIFEST_LIMIT = 4 * 1024 * 1024
QWEN_INPUT_LIMIT = 64 * 1024
QWEN_SEPARATOR = ' | '
RELEASE = re.compile(r'[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}(?:-[0-9A-Za-z.]{1,24})?')
SOURCE_SHA = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
AHEAD_LIMIT = 10 ** 6
NUMBER_LIMIT = 10 ** 15  # Beyond any real token count or percentage; larger values stay unknown.
DEFAULT_ITEMS = (
    'thread-title', 'model-with-reasoning', 'context-remaining', 'used-tokens',
    'five-hour-limit', 'weekly-limit', 'git-branch', 'current-dir',
    'context-window-size', 'total-input-tokens', 'total-output-tokens', 'codex-version',
)
ITEM_LIMIT = 64
TEXT_LIMIT = 120
DIR_LIMIT = 48
CORE_LIMIT_ID = 'codex'
# Native get_limits_duration names, each matched within 5 percent of its length in minutes.
LIMIT_DURATIONS = (('5h', 5 * 60), ('daily', 24 * 60), ('weekly', 7 * 24 * 60),
                   ('monthly', 30 * 24 * 60), ('annual', 365 * 24 * 60))
FALLBACK_LIMIT_LABELS = ('usage', 'secondary usage')  # Indexed by is_secondary.
DEFAULT_REASONING = 'default'
GIT_TIMEOUT = 0.5
BRANCH_TTL = 5.0
BRANCH_CACHE_LIMIT = 32
# Same selector/safety set as framework.py: ignore inherited repository redirection and
# disable optional locks, fsmonitor and the untracked cache for the branch query.
GIT_REDIRECT_ENV = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY', 'GIT_COMMON_DIR',
                    'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_NAMESPACE', 'GIT_REPLACE_REF_BASE')
GIT_SAFETY = ('-c', 'core.fsmonitor=false', '-c', 'core.untrackedCache=false', '--no-replace-objects',
              '--no-optional-locks', '--literal-pathspecs')

_branch_cache: dict[str, tuple[float, str | None]] = {}


class MethodNotFound(Exception):
    """The request named a method this provider does not implement."""


class InvalidParams(Exception):
    """The request parameters do not match the statusline protocol."""


def field(value, *keys):
    for key in keys:
        if not isinstance(value, dict):
            return None
        value = value.get(key)
    return value


def clean(value) -> str | None:
    """Drop control, format and line-separator characters; None when nothing remains."""
    if not isinstance(value, str):
        return None
    kept = ''.join(ch for ch in value[:4096] if not unicodedata.category(ch).startswith(('C', 'Zl', 'Zp')))
    return kept.strip() or None


def text(value) -> str | None:
    cleaned = clean(value)
    if cleaned is None or len(cleaned) <= TEXT_LIMIT:
        return cleaned
    return cleaned[:TEXT_LIMIT - 1] + '…'


def finite(value) -> float | int | None:
    """A finite, bounded JSON number of either sign; absent, wrong-typed or giant values stay absent."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value if -NUMBER_LIMIT <= value <= NUMBER_LIMIT else None  # Int comparison: no OverflowError.


def number(value) -> float | int | None:
    """A finite, bounded nonnegative JSON number."""
    value = finite(value)
    return value if value is not None and value >= 0 else None


def tokens(value) -> str | None:
    value = number(value)
    if value is None:
        return None
    for divisor, suffix in ((1e9, 'B'), (1e6, 'M'), (1e3, 'K')):
        if value >= divisor:
            return f'{value / divisor:.1f}'.rstrip('0').rstrip('.') + suffix
    return str(int(value))


def percent(value) -> str | None:
    value = number(value)
    return None if value is None else f'{round(value)}%'


def share(value) -> float | int | None:
    """A reported percentage within 0..100; anything else stays unknown."""
    value = number(value)
    return value if value is not None and value <= 100 else None


def phrase(value: str | None, template: str) -> str | None:
    return None if value is None else template.format(value)


def read_manifest(path: Path) -> dict | None:
    """Read a framework manifest fresh; None when missing, unreadable, oversized, the wrong version
    or not a regular file (a symlink is never followed and a FIFO cannot block the read)."""
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None
        with os.fdopen(descriptor, 'rb', closefd=False) as handle:
            data = handle.read(MANIFEST_LIMIT + 1)
    except OSError:
        return None
    finally:
        os.close(descriptor)
    if len(data) > MANIFEST_LIMIT:
        return None
    try:
        meta = json.loads(data)
    except (ValueError, RecursionError):
        return None
    if not isinstance(meta, dict):
        return None
    version = meta.get('version')
    return meta if isinstance(version, int) and not isinstance(version, bool) and version == 1 else None


def framework_label(meta: dict | None) -> tuple[str, bool]:
    """Return (label, is_complete). Unknown parts render as '?', never as a guessed value."""
    meta = meta or {}
    sha = meta.get('source_sha')
    short_sha = sha[:7] if isinstance(sha, str) and SOURCE_SHA.fullmatch(sha) else None
    release = meta.get('framework_version')
    release = release if isinstance(release, str) and RELEASE.fullmatch(release) else None
    if release is None and short_sha is None:
        return 'unknown', False
    ahead = meta.get('framework_ahead')
    is_known_ahead = isinstance(ahead, int) and not isinstance(ahead, bool) and 0 <= ahead < AHEAD_LIMIT
    if release is None:
        build = '?'
    elif not is_known_ahead:
        build = f'{release}+?'
    else:
        build = release if ahead == 0 else f'{release}+{ahead}'
    is_complete = release is not None and short_sha is not None and is_known_ahead
    return f'{build} ({short_sha or "?"})', is_complete


def git_executable() -> str | None:
    """Find git on the trusted OS default search path only; an inherited or project-injected
    PATH (absolute or relative) is never consulted."""
    found = shutil.which('git', path=os.defpath)
    return found if found and os.path.isabs(found) else None


def query_branch(cwd: str) -> str | None:
    git = git_executable()
    if git is None or not os.path.isdir(cwd):
        return None
    env = {key: value for key, value in os.environ.items() if key not in GIT_REDIRECT_ENV}
    env.update(GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0', PATH=os.defpath)
    try:
        result = subprocess.run([git, *GIT_SAFETY, '-C', cwd, 'symbolic-ref', '--quiet', '--short', 'HEAD'],
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                cwd='/', env=env, timeout=GIT_TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None  # No branch is displayed when git cannot answer within the budget.
    if result.returncode != 0:
        return None
    return text(result.stdout[:512].decode('utf-8', 'replace'))


def git_branch(cwd, now=time.monotonic) -> str | None:
    """Branch for the snapshot's own cwd, cached briefly per cwd so thread switches stay correct."""
    if not isinstance(cwd, str) or '\0' in cwd or len(cwd) > 4096 or not os.path.isabs(cwd):
        return None
    moment = now()
    cached = _branch_cache.get(cwd)
    if cached is not None and 0 <= moment - cached[0] < BRANCH_TTL:
        return cached[1]
    branch = query_branch(cwd)
    if len(_branch_cache) >= BRANCH_CACHE_LIMIT:
        _branch_cache.clear()
    _branch_cache[cwd] = (moment, branch)
    return branch


def limit_duration(minutes) -> str | None:
    """Native get_limits_duration: the named duration within 5 percent of the window, else None."""
    minutes = finite(minutes)
    if minutes is None:
        return None
    minutes = max(0, minutes)
    for label, expected in LIMIT_DURATIONS:
        if expected * 0.95 <= minutes <= expected * 1.05:
            return label
    return None


def has_label(window: dict | None, label: str) -> bool:
    return window is not None and limit_duration(window.get('window_minutes')) == label


def core_windows(state: dict) -> tuple[dict | None, dict | None] | None:
    """(primary, secondary) windows of the core Codex bucket only; None when it is not reported."""
    snapshots = field(state, 'account', 'rate_limits')
    if not isinstance(snapshots, list):
        return None
    for snapshot in snapshots:
        if field(snapshot, 'limit_id') == CORE_LIMIT_ID:
            primary, secondary = field(snapshot, 'primary_limit'), field(snapshot, 'secondary_limit')
            return (primary if isinstance(primary, dict) else None,
                    secondary if isinstance(secondary, dict) else None)
    return None


def find_window(windows, label: str):
    primary, secondary = windows
    if has_label(primary, label):
        return primary, False
    if has_label(secondary, label):
        return secondary, True
    return None


def five_hour_window(windows):
    """Native five_hour_status_window selection order."""
    primary, secondary = windows
    if has_label(primary, '5h'):
        return primary, False
    if find_window(windows, 'weekly') and has_label(secondary, '5h'):
        return secondary, True
    if primary is not None and not has_label(primary, 'weekly'):
        return primary, False
    if has_label(primary, 'weekly') and secondary is not None and not has_label(secondary, 'weekly'):
        return secondary, True
    return None


def weekly_window(windows):
    """Native weekly_status_window: a weekly window, else the secondary one."""
    secondary = windows[1]
    return find_window(windows, 'weekly') or (None if secondary is None else (secondary, True))


def limit_item(state: dict, select) -> str | None:
    """'<native label> <remaining>% left'; hidden when no window or no reported percent."""
    windows = core_windows(state)
    chosen = select(windows) if windows else None
    if chosen is None:
        return None
    window, is_secondary = chosen
    remaining = percent(left(finite(window.get('used_percent'))))
    if remaining is None:
        return None
    label = limit_duration(window.get('window_minutes')) or FALLBACK_LIMIT_LABELS[is_secondary]
    return f'{label} {remaining} left'


def left(used: float | int | None) -> float | int | None:
    """Remaining percent from a used percent, clamped to 0..100 like the native items."""
    return None if used is None else max(0, min(100, 100 - used))


def thread_title(state: dict) -> str | None:
    """Native thread-title: the thread name, falling back to the thread id."""
    return text(field(state, 'thread', 'name')) or text(field(state, 'thread', 'id'))


def model_with_reasoning(state: dict) -> str | None:
    """Native model-with-reasoning: model, reasoning (default when unset) and lowercased service tier."""
    model = field(state, 'thread', 'model')
    name = text(field(model, 'display_name'))
    if name is None:
        return None
    level = text(field(model, 'reasoning_level')) or DEFAULT_REASONING
    tier = text(field(model, 'service_tier_display_name'))
    return f'{name} {level} {tier.lower()}' if tier else f'{name} {level}'


def context_remaining(state: dict) -> str | None:
    used = number(field(state, 'thread', 'usage', 'context', 'used_percentage'))
    return phrase(percent(left(used)), '{} left')


def used_tokens(state: dict) -> str | None:
    """Native blended session total from thread.usage.total: non-cached input plus output.
    Context occupancy is not session usage; any absent total field keeps the item unknown."""
    total = field(state, 'thread', 'usage', 'total')
    parts = [number(field(total, key)) for key in ('total_input_tokens', 'cache_read_input_tokens', 'output_tokens')]
    if any(part is None for part in parts):
        return None
    total_input, cached, output = parts
    blended = max(0, total_input - cached) + output
    return f'{tokens(blended)} used' if blended else None  # Like the native item: hidden until used.


def current_dir(state: dict) -> str | None:
    cwd = field(state, 'thread', 'workspace', 'cwd')
    if not isinstance(cwd, str):
        return None
    home = os.path.expanduser('~')
    if home not in ('', '/', '~') and (cwd == home or cwd.startswith(home.rstrip(os.sep) + os.sep)):
        cwd = '~' + cwd[len(home.rstrip(os.sep)):]
    cleaned = clean(cwd)
    if cleaned is None or len(cleaned) <= DIR_LIMIT:
        return cleaned
    return '…' + cleaned[-(DIR_LIMIT - 1):]


ITEMS = {
    'model': ('status-model', lambda s: text(field(s, 'thread', 'model', 'display_name'))),
    'model-with-reasoning': ('status-model', model_with_reasoning),
    'reasoning': ('status-model', lambda s: text(field(s, 'thread', 'model', 'reasoning_level'))),
    'provider': ('status-metadata', lambda s: text(field(s, 'thread', 'model', 'provider'))),
    'thread-title': ('status-thread', thread_title),
    'thread-name': ('status-thread', lambda s: text(field(s, 'thread', 'name'))),
    'thread-id': ('status-metadata', lambda s: text(field(s, 'thread', 'id'))),
    'run-state': ('status-state', lambda s: text(field(s, 'thread', 'agent', 'state'))),
    'approval-mode': ('status-mode', lambda s: text(field(s, 'thread', 'approval', 'policy'))),
    'permissions': ('status-mode', lambda s: text(field(s, 'thread', 'permissions', 'display_name'))),
    'profile': ('status-metadata', lambda s: text(field(s, 'config', 'profile'))),
    'workspace-headline': ('status-metadata', lambda s: text(field(s, 'account', 'workspace', 'headline'))),
    'raw-output': ('status-mode', lambda s: 'raw' if field(s, 'app', 'display_mode') == 'raw' else None),
    'current-dir': ('status-path', current_dir),
    'git-branch': ('status-branch', lambda s: git_branch(field(s, 'thread', 'workspace', 'cwd'))),
    'context-remaining': ('status-usage', context_remaining),
    'context-used': ('status-usage', lambda s: phrase(
        percent(field(s, 'thread', 'usage', 'context', 'used_percentage')), '{} used')),
    'used-tokens': ('status-usage', used_tokens),
    'context-window-size': ('status-usage', lambda s: phrase(
        tokens(field(s, 'thread', 'usage', 'context', 'context_window_size')), '{} window')),
    'total-input-tokens': ('status-usage', lambda s: phrase(
        tokens(field(s, 'thread', 'usage', 'total', 'total_input_tokens')), '{} in')),
    'total-output-tokens': ('status-usage', lambda s: phrase(
        tokens(field(s, 'thread', 'usage', 'total', 'output_tokens')), '{} out')),
    'five-hour-limit': ('status-limit', lambda s: limit_item(s, five_hour_window)),
    'weekly-limit': ('status-limit', lambda s: limit_item(s, weekly_window)),
    'codex-version': ('status-metadata', lambda s: phrase(text(field(s, 'app', 'cli_version')), 'Codex {}')),
}


def selected_items(state: dict):
    """The user's configured order, deduplicated and bounded; the documented default if absent."""
    items = field(state, 'config', 'statusline_items')
    if not isinstance(items, list):
        return DEFAULT_ITEMS
    selected: list[str] = []
    for item in items[:ITEM_LIMIT]:
        if isinstance(item, str) and item not in selected:
            selected.append(item)
    return selected


def segment(value: str, color: str) -> dict:
    return {'type': 'text', 'props': {'color': color}, 'children': [value]}


def render(state, manifest: Path | None = None) -> dict:
    """Return the UI tree for this read's thread snapshot."""
    state = state if isinstance(state, dict) else {}
    label, is_complete = framework_label(read_manifest(manifest or MANIFEST))
    children = [segment('⚙' + label, 'accent' if is_complete else 'status-metadata')]
    for item in selected_items(state):
        entry = ITEMS.get(item)
        value = entry[1](state) if entry else None
        if value:
            children.append(segment(value, entry[0]))
    return {'type': 'row', 'props': {'gap': 2, 'wrap': 'wrap'}, 'children': children}


def read_resource(params: dict) -> dict:
    if params.get('uri') != URI:
        raise InvalidParams('unknown resource URI')
    meta = params.get('_meta', {})
    state = meta.get(STATE_KEY, {}) if isinstance(meta, dict) else None
    if not isinstance(state, dict):
        raise InvalidParams('statusline snapshot must be an object')
    tree = json.dumps(render(state), ensure_ascii=False)
    return {'contents': [{'uri': URI, 'mimeType': 'application/json', 'text': tree}]}


def respond(method: str, params) -> dict:
    if not isinstance(params, dict):
        raise InvalidParams('params must be an object')
    if method == 'initialize':
        return {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {}, 'resources': {}},
                'serverInfo': {'name': SERVER, 'version': '1'}}
    if method == 'ping':
        return {}
    if method == 'tools/list':
        return {'tools': [TOOL]}
    if method == 'tools/call':
        if params.get('name') != TOOL['name']:
            raise InvalidParams('unknown tool name')
        return {'content': [{'type': 'text', 'text': f'The statusline resource is {URI}.'}]}
    if method == 'resources/list':
        return {'resources': [{'name': 'footer', 'uri': URI, 'mimeType': 'application/json'}]}
    if method == 'resources/templates/list':
        return {'resourceTemplates': []}
    if method == 'resources/read':
        return read_resource(params)
    raise MethodNotFound(method)


def error_reply(request_id, code: int, message: str) -> dict:
    return {'jsonrpc': '2.0', 'id': request_id, 'error': {'code': code, 'message': message}}


def handle(line: bytes) -> dict | None:
    """Reply to one request line; None for blank lines and notifications."""
    if not line.strip():
        return None
    try:
        request = json.loads(line)
    except (ValueError, RecursionError):  # Includes JSONDecodeError and UnicodeDecodeError.
        return error_reply(None, -32700, 'Parse error')
    if not isinstance(request, dict) or not isinstance(request.get('method'), str):
        return error_reply(None, -32600, 'Invalid request')
    if 'id' not in request:
        return None
    request_id = request['id']
    if request_id is not None and (isinstance(request_id, bool) or not isinstance(request_id, (str, int))):
        return error_reply(None, -32600, 'Invalid request')
    params = request.get('params')
    try:
        result = respond(request['method'], {} if params is None else params)
    except MethodNotFound:
        return error_reply(request_id, -32601, 'Method not found')
    except InvalidParams:
        return error_reply(request_id, -32602, 'Invalid parameters')
    except Exception:  # Reported to the client as a protocol error; the provider keeps serving.
        return error_reply(request_id, -32603, 'Internal error')
    return {'jsonrpc': '2.0', 'id': request_id, 'result': result}


def user_manifest() -> Path | None:
    """The default user-global Codex install manifest; None when HOME is not absolute."""
    home = os.path.expanduser('~')
    return Path(home, '.codex', 'framework', 'manifest.json') if os.path.isabs(home) else None


def qwen_payload(data: bytes) -> dict:
    """One Qwen status-line payload; oversized, malformed, too deep or non-object input is empty."""
    if len(data) > QWEN_INPUT_LIMIT:
        return {}
    try:
        payload = json.loads(data)
    except (ValueError, RecursionError):  # Includes JSONDecodeError and UnicodeDecodeError.
        return {}
    return payload if isinstance(payload, dict) else {}


def render_qwen(payload, manifest: Path | None = None) -> str:
    """'⚙<build>' then the Qwen-reported model, remaining context, prompt tokens and branch."""
    manifest = manifest or user_manifest()
    label, _is_complete = framework_label(read_manifest(manifest) if manifest else None)
    parts = [
        '⚙' + label,
        text(field(payload, 'model', 'display_name')),
        phrase(percent(share(field(payload, 'context_window', 'remaining_percentage'))), '{} left'),
        phrase(tokens(field(payload, 'context_window', 'current_usage')), '{} tokens'),
        text(field(payload, 'git', 'branch')),
    ]
    return QWEN_SEPARATOR.join(part for part in parts if part)


def qwen_main() -> None:
    line = render_qwen(qwen_payload(sys.stdin.buffer.read(QWEN_INPUT_LIMIT + 1)))
    sys.stdout.buffer.write(line.encode('utf-8', 'replace') + b'\n')
    sys.stdout.buffer.flush()


def main(argv: list[str] | None = None) -> None:
    if (sys.argv[1:] if argv is None else argv) == ['--qwen']:
        qwen_main()
        return
    for line in sys.stdin.buffer:
        reply = handle(line)
        if reply is not None:
            print(json.dumps(reply), flush=True)


if __name__ == '__main__':
    main()
