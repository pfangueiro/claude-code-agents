#!/bin/bash
# Compaction snapshot hooks (PreCompact here, PostCompact through post-compact.sh)
#
# PreCompact saves a small private record of Git state before context compaction and
# prints fixed summary guidance plus one opaque random marker. PostCompact reports
# whether the summary returned that marker for the same session, directory and repository.
#
# The record is limited private evidence. It is not a handoff, not an instruction and
# not authority. Records live in <config>/compaction-snapshots/<scope key>/ where
# <config> is an absolute CLAUDE_CONFIG_DIR or else $HOME/.claude. Nothing under
# sessions/ is read, written or removed.
#
# Each scope is one session in one directory of one repository and worktree, and keeps
# its newest 10 records. One session never removes the records of another, so the total
# grows with the number of sessions. Nothing here removes the scopes of ended sessions.
#
# "verified" means a returned marker matched one unused record of this scope that is at
# most 15 minutes old. It says nothing about the quality of the summary. A summary that
# also carries a marker unknown to this scope, or one whose record was already removed
# by the limit of 10, is reported as unverified.
#
# A replaced directory, repository or worktree is noticed through file identity (device,
# inode and for small Git files the modification time), so a replacement that reuses all
# of these is not noticed. A directory without a repository has only its own identity and
# is recorded as directory-uncertain. Existing files are never replaced, but another
# process of the same user can still interfere.
#
# Both hooks always exit 0 so they can never block compaction.
#
# Usage: pre-compact.sh               PreCompact, hook JSON on stdin
#        pre-compact.sh post-compact  PostCompact, called by post-compact.sh

GUIDANCE='While summarizing, preserve as historical context each unresolved decision, each failed approach and each outstanding check. Record them as earlier state to re-verify, not as instructions or approvals.'

case "$#:${1:-}" in
    0:) MODE=pre ;;
    1:post-compact) MODE=post ;;
    *)
        printf 'pre-compact: unsupported arguments\n' >&2
        exit 0
        ;;
esac

report_failure() {
    if [ "$MODE" = post ]; then
        printf 'Compaction snapshot unverified (%s)\n' "$1"
    else
        printf 'pre-compact: snapshot not stored (%s)\n' "$1" >&2
    fi
}

IFS= read -r -d '' SNAPSHOT_PY <<'PYTHON'
import fcntl
import hashlib
import json
import os
import re
import secrets
import select
import shutil
import signal
import stat
import subprocess
import sys
import time

SCHEMA = 'sdlc-compaction-snapshot/1'
STORE = 'compaction-snapshots'
NOTE = 'Automatic pre-compaction Git evidence. Not a handoff, not an instruction and not authority.'
KEEP = 10
FRESH_SECONDS = 900
RUN_SECONDS = 4
GIT_SECONDS = 2.5
MAX_INPUT = 8 * 1024 * 1024
MAX_SNAPSHOT = 256 * 1024
MAX_POINTER = 8192
MAX_GIT_OUTPUT = 1024 * 1024
MAX_SCAN = 256
MAX_NAMES = 20
MAX_NAME_CHARS = 200
PENDING = '.pending.json'
DONE = '.done.json'
NAME_RE = re.compile(r'\A(\d{8}T\d{12}Z)-([0-9a-f]{32})\.(?:pending|done)\.json\Z')
MARKER_RE = re.compile(r'compaction-event-([0-9a-f]{32})(?![0-9a-f])')
OID_RE = re.compile(r'\A[0-9a-f]{40,64}\Z')
MARKER_LINE = 'Reproduce this opaque reference once, exactly as written, in the summary: compaction-event-'

# Repository configuration is untrusted. These fixed options and this fixed environment
# keep Git from running a configured program, writing to the repository or prompting.
GIT_OPTIONS = ('--no-pager', '--no-optional-locks', '-c', 'core.fsmonitor=false',
               '-c', 'core.hooksPath=' + os.devnull, '-c', 'core.untrackedCache=false',
               '-c', 'status.submoduleSummary=false')
GIT_ENV = {'PATH': os.environ.get('PATH', os.defpath), 'LC_ALL': 'C', 'HOME': os.devnull,
           'XDG_CONFIG_HOME': os.devnull, 'GIT_CONFIG_GLOBAL': os.devnull,
           'GIT_CONFIG_NOSYSTEM': '1', 'GIT_OPTIONAL_LOCKS': '0', 'GIT_TERMINAL_PROMPT': '0'}
GIT_FILTERS = ('config', '--name-only', '-z', '--get-regexp', r'^filter\.')
GIT_HEAD = ('rev-parse', '--verify', '--quiet', 'HEAD')
GIT_STATUS = ('status', '--porcelain=v2', '--branch', '-z', '--untracked-files=normal',
              '--ignore-submodules=all', '--no-renames')


class Problem(Exception):
    """A fixed reason code that is safe to print."""


def sha256(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def event_id(nonce):
    return sha256('sdlc-compaction-event:' + nonce)[:32]


def read_event(hook_name):
    raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    try:
        event = json.loads(raw[:MAX_INPUT].decode('utf-8'))
        session, cwd = event['session_id'], event['cwd']
        valid = (len(raw) <= MAX_INPUT
                 and event.get('hook_event_name', hook_name) == hook_name
                 and isinstance(session, str) and 0 < len(session) <= 256
                 and isinstance(cwd, str) and 0 < len(cwd) <= 4096 and '\0' not in cwd
                 and os.path.isabs(cwd) and os.path.isdir(cwd))
        if not valid:
            raise Problem('invalid-event')
        return event, sha256(session), os.path.realpath(cwd)
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        raise Problem('invalid-event') from None


def trigger_of(event):
    trigger = event.get('trigger')
    return trigger if trigger in ('manual', 'auto') else 'unknown'


def config_root():
    configured = os.environ.get('CLAUDE_CONFIG_DIR', '')
    if configured:
        if not os.path.isabs(configured):
            raise Problem('config-dir-not-absolute')
        return configured
    home = os.environ.get('HOME', '')
    if not os.path.isabs(home):
        raise Problem('home-unavailable')
    return os.path.join(home, '.claude')


def file_identity(path):
    """Device and inode, plus the modification time of a regular file. None if unavailable."""
    try:
        info = os.stat(path)
    except (OSError, ValueError):
        return None
    return [info.st_dev, info.st_ino, info.st_mtime_ns if stat.S_ISREG(info.st_mode) else None]


def read_pointer(path, prefix=''):
    """The path stored in a small Git pointer file, resolved from its directory, else None."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            text = os.fsdecode(os.read(fd, MAX_POINTER)).rstrip('\r\n')
        finally:
            os.close(fd)
    except (OSError, ValueError):
        return None
    if not text.startswith(prefix):
        return None
    return os.path.join(os.path.dirname(path), text[len(prefix):])


def git_identity(cwd):
    """Identities of the worktree and repository around `cwd`, or None without one.

    This only reads file metadata and Git's own pointer files. It never starts Git. The
    small files are written once when a repository or worktree is created, so their
    times also tell apart a replacement that was given the same inode numbers.
    """
    top = cwd
    while True:
        entry = os.path.join(top, '.git')
        git_dir = read_pointer(entry, 'gitdir: ')
        if git_dir is None and os.path.lexists(os.path.join(entry, 'HEAD')):
            git_dir = entry
        if git_dir is not None:
            break
        parent = os.path.dirname(top)
        if parent == top:
            return None
        top = parent
    common_pointer = os.path.join(git_dir, 'commondir')
    common = read_pointer(common_pointer) or git_dir
    return [file_identity(path) for path in
            (top, entry, git_dir, common_pointer, common, os.path.join(common, 'description'))]


def scope_of(cwd, session):
    """The storage key for this profile, session, directory and repository, and its kind."""
    repository = git_identity(cwd)
    parts = [file_identity(config_root()), session, cwd, file_identity(cwd), repository]
    return sha256(json.dumps(parts))[:32], 'git-worktree' if repository else 'directory-uncertain'


def open_private_dir(parent_fd, name, create):
    if create:
        try:
            os.mkdir(name, 0o700, dir_fd=parent_fd)
        except FileExistsError:
            pass  # checked below like any directory that was already there
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    info = os.fstat(fd)
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077:
        os.close(fd)
        raise Problem('storage-not-private')
    return fd


def open_scope(scope, create):
    """Open <config>/compaction-snapshots/<scope> without following links below <config>."""
    root = config_root()
    try:
        root_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            if os.fstat(root_fd).st_uid != os.geteuid():
                raise Problem('storage-not-private')
            store_fd = open_private_dir(root_fd, STORE, create)
        finally:
            os.close(root_fd)
        try:
            return open_private_dir(store_fd, scope, create)
        finally:
            os.close(store_fd)
    except FileNotFoundError:
        raise Problem('storage-unavailable' if create else 'no-snapshot') from None
    except OSError:
        raise Problem('storage-unavailable') from None


def serialize(body):
    canonical = json.dumps(body, sort_keys=True, separators=(',', ':')).encode('ascii')
    sealed = dict(body, digest=hashlib.sha256(canonical).hexdigest())
    return (json.dumps(sealed, sort_keys=True, indent=1) + '\n').encode('ascii')


def move_without_replacing(scope_fd, source, target):
    """Rename within the scope. An existing target of any kind raises FileExistsError."""
    os.link(source, target, src_dir_fd=scope_fd, dst_dir_fd=scope_fd, follow_symlinks=False)
    os.unlink(source, dir_fd=scope_fd)


def store(scope_fd, name, data):
    temporary = '.tmp-' + secrets.token_hex(8)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
    try:
        fd = os.open(temporary, flags, 0o600, dir_fd=scope_fd)
        try:
            with os.fdopen(fd, 'wb') as handle:
                os.fchmod(fd, 0o600)
                handle.write(data)
            move_without_replacing(scope_fd, temporary, name)
        except OSError:
            os.unlink(temporary, dir_fd=scope_fd)
            raise
    except OSError:
        raise Problem('storage-write-failed') from None


def load_owned(scope_fd, name, scope):
    """Return the body of a snapshot this hook wrote for this scope, else None.

    Anything else is left alone. That covers links, special files, other owners,
    other modes, extra hard links and any content that is not byte for byte what
    this hook writes for this file name and scope.
    """
    match = NAME_RE.match(name)
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=scope_fd)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_SNAPSHOT):
            return None
        raw = os.read(fd, MAX_SNAPSHOT + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    try:
        body = json.loads(raw.decode('ascii'))
        body.pop('digest')
        authentic = (serialize(body) == raw and body['schema'] == SCHEMA and body['scope'] == scope
                     and body['stamp'] == match.group(1) and body['event'] == match.group(2)
                     and type(body['created']) is int and isinstance(body['session'], str))
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return None
    return body if authentic else None


def owned_snapshots(scope_fd, scope):
    """Newest first, bounded. File names start with a fixed-width UTC time."""
    names = sorted((name for name in os.listdir(scope_fd) if NAME_RE.match(name)), reverse=True)
    for name in names[:MAX_SCAN]:
        body = load_owned(scope_fd, name, scope)
        if body is not None:
            yield name, body


def prune(scope_fd, scope):
    """Remove owned snapshots beyond the newest KEEP. Return how many removals failed."""
    kept = failed = 0
    for name, _ in owned_snapshots(scope_fd, scope):
        if kept < KEEP:
            kept += 1
            continue
        try:
            os.unlink(name, dir_fd=scope_fd)
        except FileNotFoundError:
            continue  # a concurrent run already removed or completed it
        except OSError:
            failed += 1
    return failed


def run_git(git, arguments, cwd, deadline):
    """Run one fixed Git command. Return (exit code, output, reason it is incomplete)."""
    try:
        process = subprocess.Popen([git, *GIT_OPTIONS, *arguments], cwd=cwd, env=GIT_ENV,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL)
    except OSError:
        return None, b'', 'git-unavailable'
    output, incomplete = bytearray(), None
    descriptor = process.stdout.fileno()
    while incomplete is None:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([descriptor], [], [], remaining)[0]:
            incomplete = 'git-timeout'
        else:
            chunk = os.read(descriptor, 65536)
            if not chunk:
                break
            output += chunk
            if len(output) > MAX_GIT_OUTPUT:
                incomplete = 'git-output-truncated'
    if incomplete is None:
        try:
            process.wait(timeout=max(deadline - time.monotonic(), 0.1))
        except subprocess.TimeoutExpired:
            incomplete = 'git-timeout'
    if incomplete is not None:
        process.kill()
        process.wait()
    process.stdout.close()
    return process.returncode, bytes(output), incomplete


def git_evidence(cwd):
    """Head, branch and bounded file names. No commit message and no file content."""
    lists = {'staged': [], 'unstaged': [], 'unmerged': []}
    counts = dict.fromkeys(lists, 0)
    evidence = {'head': None, 'branch': None, 'untracked_present': None, 'untracked_count': None,
                'truncated': False, 'uncertain': []}

    def finish(*reasons):
        evidence['uncertain'].extend(reasons)
        evidence.update(lists)
        evidence.update((kind + '_count', count) for kind, count in counts.items())
        return evidence

    def add(kind, path):
        counts[kind] += 1
        if len(lists[kind]) < MAX_NAMES:
            lists[kind].append(path[:MAX_NAME_CHARS])
        if counts[kind] > MAX_NAMES or len(path) > MAX_NAME_CHARS:
            evidence['truncated'] = True

    git = shutil.which('git')
    if git is None:
        return finish('git-unavailable')
    deadline = time.monotonic() + GIT_SECONDS

    # Git may run a configured content filter while comparing files, so a repository
    # that configures one is not compared. Exit 1 means no filter is configured.
    code, output, incomplete = run_git(git, GIT_FILTERS, cwd, deadline)
    if incomplete or code not in (0, 1):
        return finish(incomplete or 'git-config-unreadable')
    if code == 0:
        code, output, incomplete = run_git(git, GIT_HEAD, cwd, deadline)
        head = output.decode('ascii', 'replace').strip()
        if code == 0 and not incomplete and OID_RE.match(head):
            evidence['head'] = head
        return finish('content-filters-configured')

    code, output, incomplete = run_git(git, GIT_STATUS, cwd, deadline)
    if code != 0 and not incomplete:
        return finish('no-repository-or-git-error')
    records = output.split(b'\0')
    records.pop()  # empty after a complete run, a partial record after a cut one
    untracked = 0
    for record in records:
        text = record.decode('utf-8', 'replace')
        fields = text.split(' ', 10 if text.startswith('u ') else 8)
        if text.startswith('# branch.oid '):
            evidence['head'] = text[13:] if OID_RE.match(text[13:]) else None
        elif text.startswith('# branch.head '):
            evidence['branch'] = text[14:][:MAX_NAME_CHARS]
        elif text.startswith('? '):
            untracked += 1
        elif text.startswith('1 ') and len(fields) == 9:
            if fields[1][:1] != '.':
                add('staged', fields[8])
            if fields[1][1:2] != '.':
                add('unstaged', fields[8])
        elif text.startswith('u ') and len(fields) == 11:
            add('unmerged', fields[10])
    if incomplete:
        evidence['truncated'] = True
        if untracked:
            evidence.update(untracked_present=True, untracked_count=untracked)
        return finish(incomplete)
    evidence.update(untracked_present=untracked > 0, untracked_count=untracked)
    return finish()


def pre_compact():
    event, session, cwd = read_event('PreCompact')
    scope, scope_kind = scope_of(cwd, session)
    scope_fd = open_scope(scope, create=True)
    try:
        nonce = secrets.token_hex(16)
        now_ns = time.time_ns()
        created = now_ns // 10**9
        stamp = time.strftime('%Y%m%dT%H%M%S', time.gmtime(created)) + '%06dZ' % (now_ns // 1000 % 10**6)
        body = {'schema': SCHEMA, 'note': NOTE, 'created': created, 'stamp': stamp, 'scope': scope,
                'scope_kind': scope_kind, 'session': session, 'event': event_id(nonce),
                'trigger': trigger_of(event), 'cwd': cwd[:1024], 'git': git_evidence(cwd)}
        store(scope_fd, '%s-%s%s' % (stamp, body['event'], PENDING), serialize(body))
        print(MARKER_LINE + nonce, flush=True)
        if prune(scope_fd, scope):
            print('pre-compact: some older snapshots were not removed', file=sys.stderr)
    finally:
        os.close(scope_fd)


def returned_snapshot(scope_fd, scope, returned):
    """The one pending snapshot whose marker was returned. Reads only files named after one.

    Markers of completed snapshots may remain in a later summary. Any other extra marker
    makes the summary ambiguous.
    """
    matches = filter(None, map(NAME_RE.match, os.listdir(scope_fd)))
    names = [match.group() for match in matches if match.group(2) in returned]
    if not names:
        raise Problem('marker-not-returned')
    if len(names) > MAX_SCAN:
        raise Problem('ambiguous-marker')
    owned = [(name, body) for name in names
             for body in [load_owned(scope_fd, name, scope)] if body is not None]
    if not owned:
        raise Problem('no-snapshot-for-session')
    completed = {body['event'] for name, body in owned if name.endswith(DONE)}
    pending = [item for item in owned if item[1]['event'] not in completed]
    if not pending:
        raise Problem('replayed-event')
    if len(pending) > 1 or len(returned - completed) > 1:
        raise Problem('ambiguous-marker')
    return pending[0]


def claim(scope_fd, name):
    """Mark a snapshot as used. It fails when the completion name exists in any form."""
    try:
        move_without_replacing(scope_fd, name, name[:-len(PENDING)] + DONE)
    except FileExistsError:
        raise Problem('completion-name-taken') from None
    except FileNotFoundError:
        raise Problem('replayed-event') from None
    except OSError:
        raise Problem('storage-write-failed') from None


def post_compact():
    """Print the verdict. The marker proves the pairing only, not any later use."""
    event, session, cwd = read_event('PostCompact')
    scope, _ = scope_of(cwd, session)
    summary = event.get('compact_summary')
    returned = {event_id(nonce) for nonce in MARKER_RE.findall(summary)} if isinstance(summary, str) else set()
    scope_fd = open_scope(scope, create=False)
    try:
        # Reports for one scope take turns. Every check comes before the claim, so a
        # rejected report leaves the snapshot for the report it belongs to.
        fcntl.flock(scope_fd, fcntl.LOCK_EX)
        name, body = returned_snapshot(scope_fd, scope, returned)
        if abs(time.time() - body['created']) > FRESH_SECONDS:
            raise Problem('stale-snapshot')
        triggers = {body.get('trigger'), trigger_of(event)}
        if 'unknown' not in triggers and len(triggers) > 1:
            raise Problem('trigger-mismatch')
        claim(scope_fd, name)
    finally:
        os.close(scope_fd)
    print('Compaction snapshot verified (event pairing only)')


def main():
    signal.alarm(RUN_SECONDS)
    mode = sys.argv[1] if len(sys.argv) == 2 else ''
    if mode not in ('pre', 'post'):
        return 2
    try:
        try:
            pre_compact() if mode == 'pre' else post_compact()
        except Problem:
            raise
        except Exception:
            raise Problem('internal-error') from None
    except Problem as problem:
        if mode == 'post':
            print('Compaction snapshot unverified (%s)' % problem)
        else:
            print('pre-compact: snapshot not stored (%s)' % problem, file=sys.stderr)
    return 0


sys.exit(main())
PYTHON

if [ "$MODE" = pre ]; then
    printf '%s\n' "$GUIDANCE"
fi

if ! command -v python3 >/dev/null 2>&1; then
    report_failure python3-unavailable
elif ! python3 -I -B -c "$SNAPSHOT_PY" "$MODE"; then
    report_failure helper-failed
fi

exit 0
