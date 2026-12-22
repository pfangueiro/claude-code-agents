#!/usr/bin/env python3
"""Incrementally install the portable delivery resources into one Claude home.

Manages only the delivery, repo-context and verified-handoff skills, the delivery
rule and the provider-neutral commit-pr command. It never runs the broad Claude
installer and never touches settings, hooks, credentials, models, CLAUDE.md or
daemons. Installed bytes are read from the Git objects of the source HEAD commit,
never from the working tree; only the consumed scopes of the working tree are
compared against them. Any consumed path that differs, carries an assume-unchanged
or skip-worktree flag, or has an extra file beside it marks the consumed source
dirty, and such sources are refused for installation. Paths outside the consumed
scopes are never inspected, so provenance records the whole working-tree state as
not inspected rather than clean. Symlinked source resources and committed entries that are not
regular files are refused in every mode. Source Git commands run with fsmonitor
and replace objects disabled and never invoke filters or hooks. Ownership is
recorded as per-file hashes in a manifest; foreign or customized files and
symlinked destinations are refused before any write. The home and the delivery and
profile state must be owned by the current user before the target is read. A path
claimed by a profile manifest (.sdlc-profile) is never adopted, written or removed, even
with --baseline, and an unreadable or malformed profile manifest refuses every mode.
Claims are compared after NFC normalization and case folding, and a file or directory
claim on, above or inside a delivery-owned path refuses every mode, except the shared
skills, rules and commands directories; complementary profile claims are left alone. Writes happen under a lock
with rollback of caught errors. A process kill or power loss during a multi-file
write is not guaranteed to roll back. Python 3.11+.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import unicodedata

SKILLS = ('delivery', 'repo-context', 'verified-handoff')
SINGLE_FILES = ('rules/delivery.md', 'commands/commit-pr.md')
SCOPES = tuple(f'.claude/skills/{name}' for name in SKILLS) + tuple(f'.claude/{rel}' for rel in SINGLE_FILES)
STATE_DIR = '.sdlc-delivery'
MANIFEST = f'{STATE_DIR}/manifest.json'
LOCK = '.sdlc-delivery.lock'
# Ownership state of the profile installer, read here without loading that installer.
PROFILE_STATE_DIR = '.sdlc-profile'
PROFILE_MANIFEST = f'{PROFILE_STATE_DIR}/manifest.json'
CHECKSUM = re.compile(r'[0-9a-f]{64}')
SHA_PATTERN = re.compile(r'[0-9a-f]{40}')
OBJECT_ID = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
REGULAR_MODES = ('100644', '100755')
# File modes an opt-in transaction caller may request: owner read-write, plus owner execute.
OWNER_MODES = (0o600, 0o700)
# Inherited variables that would point Git at another repository, index or object store.
REDIRECT_ENV = ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY', 'GIT_COMMON_DIR',
                'GIT_ALTERNATE_OBJECT_DIRECTORIES', 'GIT_NAMESPACE', 'GIT_REPLACE_REF_BASE')
# No source inspection may start an fsmonitor hook, honour replace refs or expand pathspec magic.
GIT_SAFETY = ('-c', 'core.fsmonitor=false', '-c', 'core.untrackedCache=false', '--no-replace-objects',
              '--no-optional-locks', '--literal-pathspecs')


class InstallError(Exception):
    """Refusal or failure that leaves the target unchanged."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def run_git(source: Path, *args: str, stdin: bytes | None = None) -> subprocess.CompletedProcess:
    env = {key: value for key, value in os.environ.items() if key not in REDIRECT_ENV}
    return subprocess.run(['git', *GIT_SAFETY, '-C', str(source), *args], input=stdin,
                          capture_output=True, env=env)


def git(source: Path, *args: str, binary: bool = False, stdin: bytes | None = None) -> bytes | str:
    result = run_git(source, *args, stdin=stdin)
    if result.returncode != 0:
        raise InstallError(f'git {args[0]} failed in source: {result.stderr.decode(errors="replace").strip()}')
    return result.stdout if binary else result.stdout.decode().strip()


def check_tree_path(path: str) -> None:
    parts = path.split('/')
    if any(part in ('', '.', '..') or part.casefold() == '.git' or '\\' in part
           or any(ord(char) < 32 for char in part) for part in parts):
        raise InstallError(f'unsafe committed path: {path!r}')


def committed_entries(source: Path, commit: str, scopes: tuple[str, ...]) -> dict[str, str]:
    """Map repository paths under the scopes to blob ids, refusing any non-regular entry."""
    listing = git(source, 'ls-tree', '-r', '-z', '--full-tree', commit, '--', *scopes, binary=True)
    entries: dict[str, str] = {}
    for record in filter(None, listing.split(b'\0')):
        meta, _, raw = record.partition(b'\t')
        try:
            mode, kind, oid = meta.decode('ascii').split(' ')
            path = raw.decode('utf-8')
        except (UnicodeDecodeError, ValueError) as err:
            raise InstallError(f'unreadable committed tree entry: {record!r}') from err
        if not any(path == scope or path.startswith(scope + '/') for scope in scopes):
            continue
        check_tree_path(path)
        if mode not in REGULAR_MODES or kind != 'blob' or not OBJECT_ID.fullmatch(oid):
            raise InstallError(f'committed entry is not a regular file ({mode} {kind}): {path}')
        entries[path] = oid
    folded: dict[str, str] = {}
    for path in entries:
        key = unicodedata.normalize('NFC', path).casefold()
        if key in folded:
            raise InstallError(f'committed paths collide on case-insensitive targets: {folded[key]}, {path}')
        folded[key] = path
    return entries


def read_blobs(source: Path, oids: list[str]) -> dict[str, bytes]:
    """Read blobs in one batch and prove each content hashes to its object id."""
    unique = sorted(set(oids))
    if not unique:
        return {}
    output = git(source, 'cat-file', '--batch', binary=True, stdin=''.join(f'{oid}\n' for oid in unique).encode())
    blobs: dict[str, bytes] = {}
    offset = 0
    for oid in unique:
        end = output.find(b'\n', offset)
        header = output[offset:end].decode(errors='replace').split(' ')
        if end < 0 or len(header) != 3 or header[:2] != [oid, 'blob'] or not header[2].isdigit():
            raise InstallError(f'unreadable source object: {oid}')
        size, start = int(header[2]), end + 1
        data = output[start:start + size]
        algorithm = hashlib.sha1 if len(oid) == 40 else hashlib.sha256
        if len(data) != size or algorithm(b'blob %d\0' % size + data).hexdigest() != oid:
            raise InstallError(f'source object content does not match its id: {oid}')
        blobs[oid] = data
        offset = start + size + 1
    return blobs


def hidden_index_flags(source: Path) -> list[str]:
    """Index entries not tagged H: assume-unchanged (lowercase), skip-worktree (S) or unmerged."""
    listing = git(source, 'ls-files', '-z', '-v', '--', *SCOPES, binary=True)
    return [f'{record[2:].decode(errors="replace")} (index tag {record[:1].decode(errors="replace")})'
            for record in filter(None, listing.split(b'\0')) if not record.startswith(b'H ')]


def resource_path(source: Path, path: str) -> Path:
    """Refuse a symlink at the resource or any ancestor inside the source repository."""
    current = source
    for part in path.split('/'):
        current = current / part
        if current.is_symlink():
            raise InstallError(f'source resource symlink: {current.relative_to(source)}')
    return current


def worktree_deviations(source: Path, consumed: dict[str, bytes]) -> list[str]:
    """Consumed paths whose working-tree bytes differ from the commit, plus extra files beside them."""
    deviations = []
    for path, data in sorted(consumed.items()):
        file = resource_path(source, path)
        if not file.is_file() or file.read_bytes() != data:
            deviations.append(f'{path} (differs from HEAD)')
    for scope in SCOPES[:len(SKILLS)]:
        root = resource_path(source, scope)
        for directory, dirnames, filenames in os.walk(root):
            dirnames[:] = [name for name in dirnames if name != '__pycache__']
            for name in sorted(dirnames + filenames):
                path = Path(directory, name)
                rel = path.relative_to(source).as_posix()
                if path.is_symlink():
                    raise InstallError(f'source resource symlink: {rel}')
                if path.is_file() and path.suffix != '.pyc' and rel not in consumed:
                    deviations.append(f'{rel} (not in HEAD)')
    return deviations


def read_source(source: Path, *, require_payload: bool) -> tuple[str, dict[str, bytes], list[str]]:
    """Return the HEAD SHA, its committed managed bytes and every working-tree deviation from them."""
    toplevel = git(source, 'rev-parse', '--show-toplevel')
    if not toplevel or not Path(toplevel).samefile(source):
        raise InstallError('--source must be the top level of a non-bare Git work tree')
    sha = git(source, 'rev-parse', '--verify', 'HEAD^{commit}')
    entries = committed_entries(source, sha, SCOPES)
    if require_payload:
        for scope in SCOPES:
            required = f'{scope}/SKILL.md' if scope.startswith('.claude/skills/') else scope
            if required not in entries:
                raise InstallError(f'missing committed source resource: {required}')
    blobs = read_blobs(source, list(entries.values()))
    consumed = {path: blobs[oid] for path, oid in entries.items()}
    deviations = hidden_index_flags(source) + worktree_deviations(source, consumed)
    files = {path.removeprefix('.claude/'): data for path, data in consumed.items()}
    return sha, files, deviations


def origin_record(sha: str, deviations: list[str]) -> dict:
    """Provenance limited to the consumed scopes; the rest of the working tree is never inspected."""
    return {'sha': sha, 'consumed_source_dirty': bool(deviations),
            'consumed_source_scopes': list(SCOPES), 'whole_tree_state': 'not-inspected'}


def provenance(source: Path) -> dict:
    sha, _, deviations = read_source(source, require_payload=False)
    return origin_record(sha, deviations)


def baseline_blob(source: Path, baseline: str, rel: str) -> bytes | None:
    path = f'.claude/{rel}'
    oid = committed_entries(source, baseline, (path,)).get(path)
    return read_blobs(source, [oid])[oid] if oid else None


def check_baseline(source: Path, baseline: str | None) -> None:
    if baseline is None:
        return
    if not SHA_PATTERN.fullmatch(baseline):
        raise InstallError('--baseline must be a full 40-character lowercase commit SHA')
    kind = run_git(source, 'cat-file', '-t', baseline)
    if kind.returncode != 0 or kind.stdout.decode().strip() != 'commit':
        raise InstallError('--baseline is not a commit in the source repository')


def reject_symlinks(home: Path, rel: str, *, directory: bool = False) -> Path:
    """Refuse traversal and any symlink between the filesystem root and the destination."""
    parts = Path(rel).parts
    if not parts or Path(rel).is_absolute() or any(part in ('.', '..') for part in parts):
        raise InstallError(f'unsafe managed path: {rel}')
    path = home / rel
    for candidate in (path, *path.parents):
        if candidate.is_symlink():
            raise InstallError(f'symlink destination: {candidate}')
        if candidate != path and candidate.exists() and not candidate.is_dir():
            raise InstallError(f'not a directory: {candidate}')
    if path.exists() and path.is_dir() != directory:
        raise InstallError(f'{"non-directory" if directory else "non-file"} collision: {rel}')
    return path


def allowed(rel: str) -> bool:
    return rel in SINGLE_FILES or any(rel.startswith(f'skills/{name}/') for name in SKILLS)


def allowed_dir(rel: str) -> bool:
    return rel in ('skills', 'rules', 'commands') or allowed(rel + '/')


def load_manifest(home: Path) -> dict:
    path = reject_symlinks(home, MANIFEST)
    if not path.exists():
        return {'version': 1, 'files': {}, 'adopted': {}, 'dirs': []}
    try:
        meta = json.loads(path.read_bytes())
    except (ValueError, UnicodeDecodeError) as err:
        raise InstallError('unreadable delivery manifest') from err
    if (not isinstance(meta, dict) or type(meta.get('version')) is not int or meta['version'] != 1
            or not isinstance(meta.get('files'), dict) or not isinstance(meta.get('adopted'), dict) or not isinstance(meta.get('dirs'), list)):
        raise InstallError('invalid delivery manifest')
    for rel, checksum in meta['files'].items():
        if not allowed(rel) or not isinstance(checksum, str) or not re.fullmatch('[0-9a-f]{64}', checksum):
            raise InstallError(f'invalid manifest entry: {rel}')
        reject_symlinks(home, rel)
    for rel, record in meta['adopted'].items():
        if rel not in meta['files'] or not isinstance(record, dict) or not isinstance(record.get('original'), str):
            raise InstallError(f'invalid adopted entry: {rel}')
    for rel in meta['dirs']:
        if not isinstance(rel, str) or not allowed_dir(rel):
            raise InstallError(f'invalid manifest directory: {rel}')
        reject_symlinks(home, rel, directory=True)
    return meta


def require_owner(home: Path) -> None:
    """Refuse a home or installer state that the current user does not own, before any target read."""
    for rel in ('', STATE_DIR, MANIFEST, PROFILE_STATE_DIR, PROFILE_MANIFEST):
        path = home / rel if rel else home
        if (path.exists() or path.is_symlink()) and os.lstat(path).st_uid != os.getuid():
            raise InstallError(f'not owned by the current user: {path}')


def strict_object(pairs: list[tuple[str, object]]) -> dict:
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise InstallError('duplicate key in profile manifest')
    return dict(pairs)


def profile_claims(home: Path) -> tuple[set[str], set[str]]:
    """Files and directories claimed by a profile installation, refusing unverifiable profile state."""
    state = home / PROFILE_STATE_DIR
    if not state.exists() and not state.is_symlink():
        return set(), set()
    reject_symlinks(home, PROFILE_STATE_DIR, directory=True)
    path = reject_symlinks(home, PROFILE_MANIFEST)
    if not path.is_file():
        raise InstallError('profile marker without a profile manifest; not overwriting its claims')
    try:
        meta = json.loads(path.read_bytes(), object_pairs_hook=strict_object)
    except (ValueError, UnicodeDecodeError) as err:
        raise InstallError('unreadable profile manifest; not overwriting its claims') from err
    if (not isinstance(meta, dict) or type(meta.get('version')) is not int or meta['version'] != 1
            or not isinstance(meta.get('files'), dict) or not isinstance(meta.get('dirs'), list)):
        raise InstallError('invalid profile manifest; not overwriting its claims')
    for rel, checksum in meta['files'].items():
        if not safe_claim(rel) or not isinstance(checksum, str) or not CHECKSUM.fullmatch(checksum):
            raise InstallError(f'invalid profile manifest entry: {rel!r}; not overwriting its claims')
    for rel in meta['dirs']:
        if not safe_claim(rel):
            raise InstallError(f'invalid profile manifest entry: {rel!r}; not overwriting its claims')
    return set(meta['files']), set(meta['dirs'])


def safe_claim(rel: object) -> bool:
    if not isinstance(rel, str):
        return False
    try:
        check_tree_path(rel)
    except InstallError:
        return False
    return True


def fold(rel: str) -> str:
    """Compare paths as one target on case-insensitive or normalizing filesystems."""
    return unicodedata.normalize('NFC', rel).casefold()


SHARED_DIRS = frozenset(fold(rel) for rel in ('skills', 'rules', 'commands'))
OWNED_ROOTS = frozenset(fold(rel) for rel in SINGLE_FILES + tuple(f'skills/{name}' for name in SKILLS))


def claim_conflicts(rel: str, targets: set[str], *, directory: bool) -> bool:
    """A claim conflicts when it is, contains or lies inside a delivery-owned target or root."""
    key = fold(rel)
    if directory and key in SHARED_DIRS:
        return False
    inside_owned = any(key == root or key.startswith(root + '/') for root in OWNED_ROOTS)
    return inside_owned or any(key == target or target.startswith(key + '/') for target in targets)


def refuse_profile_overlap(claims: tuple[set[str], set[str]], paths: set[str]) -> None:
    """Refuse any delivery path or owned root a profile manifest claims, compared as folded targets."""
    files, dirs = claims
    targets = {fold(rel) for rel in paths}
    overlap = (sorted(rel for rel in files if claim_conflicts(rel, targets, directory=False))
               + sorted(rel for rel in dirs if claim_conflicts(rel, targets, directory=True)))
    if overlap:
        raise InstallError('profile and delivery manifests overlap; not converting ownership: ' + ', '.join(overlap))


def plan(home: Path, source: Path, *, uninstall: bool,
         baseline: str | None) -> tuple[dict, dict, dict, dict, list[str]]:
    """Return writes, expected current bytes, the old manifest, source provenance and source deviations."""
    require_owner(home)
    old = load_manifest(home)
    claims = profile_claims(home)
    sha, committed, deviations = read_source(source, require_payload=not uninstall)
    origin = origin_record(sha, deviations)
    desired = {} if uninstall else committed
    refuse_profile_overlap(claims, set(old['files']) | set(desired))
    adopted = {} if uninstall else dict(old['adopted'])
    writes: dict[str, bytes | None] = {}
    expected: dict[str, bytes | None] = {}
    for rel in sorted(set(old['files']) | set(desired)):
        path = reject_symlinks(home, rel)
        current = path.read_bytes() if path.exists() else None
        expected[rel] = current
        if current is not None and rel in old['files'] and digest(current) != old['files'][rel]:
            raise InstallError(f'locally modified managed file: {rel}')
        if current is not None and rel not in old['files']:
            blob = baseline_blob(source, baseline, rel) if baseline else None
            if blob is None or blob != current:
                raise InstallError(f'foreign file not owned by the delivery manifest: {rel}'
                                   + ('' if baseline else ' (pass --baseline only if it was shipped by that commit)'))
            adopted[rel] = {'baseline': baseline, 'original': base64.b64encode(current).decode()}
        if rel in desired:
            if current != desired[rel]:
                writes[rel] = desired[rel]
            continue
        record = old['adopted'].get(rel)
        restore = base64.b64decode(record['original']) if record else None
        adopted.pop(rel, None)
        if current != restore:
            writes[rel] = restore
    dirs = sorted(set(old['dirs']) | {parent for rel, data in writes.items() if data is not None
                                      for parent in created_parents(home, rel)})
    if uninstall:
        manifest = None
    else:
        manifest = (json.dumps({'version': 1, 'source_sha': origin['sha'],
                                'consumed_source_dirty': origin['consumed_source_dirty'],
                                'consumed_source_scopes': origin['consumed_source_scopes'],
                                'whole_tree_state': origin['whole_tree_state'],
                                'files': {rel: digest(data) for rel, data in desired.items()},
                                'adopted': adopted, 'dirs': dirs}, indent=2, sort_keys=True) + '\n').encode()
    manifest_path = reject_symlinks(home, MANIFEST)
    expected[MANIFEST] = manifest_path.read_bytes() if manifest_path.exists() else None
    if manifest != expected[MANIFEST]:
        writes[MANIFEST] = manifest
    return writes, expected, old, origin, deviations


def created_parents(home: Path, rel: str) -> list[str]:
    parents = []
    for parent in Path(rel).parents:
        if parent != Path('.') and not (home / parent).exists() and allowed_dir(parent.as_posix()):
            parents.append(parent.as_posix())
    return parents


def check_modes(writes: dict[str, bytes | None], modes: dict[str, int]) -> None:
    """Allow only owner-only modes, and only for paths this transaction writes."""
    for rel, mode in modes.items():
        if writes.get(rel) is None or mode not in OWNER_MODES:
            raise InstallError(f'refusing file mode {mode:#o} for {rel}')


def transaction(home: Path, writes: dict[str, bytes | None], expected: dict[str, bytes | None],
                prune_dirs: list[str], *, modes: dict[str, int] | None = None) -> None:
    """Recheck under a lock, apply every write and roll back all of them on a caught error.

    With modes (opt-in), written files get the given owner-only mode and a caught error also
    restores each replaced file's previous mode. Without it the write mode stays mkstemp's 0600.
    """
    if modes is not None:
        check_modes(writes, modes)
    lock = home / LOCK
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError as err:
        raise InstallError(f'another install holds {lock}; investigate before removing it') from err
    applied: list[str] = []
    made: list[Path] = []
    prior_modes: dict[str, int] = {}
    try:
        for rel, before in expected.items():
            path = reject_symlinks(home, rel)
            if (path.read_bytes() if path.exists() else None) != before:
                raise InstallError(f'concurrent modification: {rel}')
        # The manifest is written last so a failure never records unapplied ownership.
        for rel in sorted(writes, key=lambda item: item == MANIFEST):
            path = reject_symlinks(home, rel)
            if modes is not None and path.exists():
                prior_modes[rel] = stat.S_IMODE(path.lstat().st_mode)
            applied.append(rel)
            if writes[rel] is None:
                path.unlink(missing_ok=True)
                continue
            for parent in reversed(path.parents):
                if (parent == home or home in parent.parents) and not parent.exists():
                    parent.mkdir()
                    made.append(parent)
            if modes is None:
                atomic_write(path, writes[rel])
            else:
                atomic_write(path, writes[rel], mode=modes.get(rel))
    except BaseException:
        for rel in reversed(applied):
            path, before = home / rel, expected[rel]
            if before is None:
                path.unlink(missing_ok=True)
            elif changed_since(path, before, prior_modes.get(rel)):
                if rel in prior_modes:
                    atomic_write(path, before, mode=prior_modes[rel])
                else:
                    atomic_write(path, before)
        for parent in reversed(made):
            remove_empty(parent)
        raise
    finally:
        os.close(fd)
        lock.unlink()
    for rel in sorted(prune_dirs, key=lambda item: item.count('/'), reverse=True):
        remove_empty(home / rel)


def changed_since(path: Path, before: bytes, mode: int | None) -> bool:
    """True when rollback must rewrite path, comparing the mode only when one was recorded."""
    if not path.exists() or path.read_bytes() != before:
        return True
    return mode is not None and stat.S_IMODE(path.lstat().st_mode) != mode


def remove_empty(path: Path) -> None:
    try:
        path.rmdir()
    except OSError:
        pass  # Non-empty or already gone: the owner's files stay in place.


def atomic_write(path: Path, data: bytes, mode: int | None = None) -> None:
    """Replace path atomically. mkstemp creates 0600; a given mode is set on the private temp file first."""
    fd, name = tempfile.mkstemp(prefix='.sdlc-delivery-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as stream:
            stream.write(data)
            if mode is not None:
                os.fchmod(stream.fileno(), mode)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def resolve_home(explicit: Path | None) -> Path:
    configured = explicit or (Path(os.environ['CLAUDE_CONFIG_DIR']) if os.environ.get('CLAUDE_CONFIG_DIR')
                              else Path.home() / '.claude')
    home = configured.expanduser().absolute()
    for candidate in (home, *home.parents):
        if candidate.is_symlink():
            raise InstallError(f'symlink in Claude home path: {candidate}')
    if not home.is_dir():
        raise InstallError(f'Claude home does not exist: {home}')
    return home


def run(home: Path, source: Path, *, dry_run: bool = False, check: bool = False,
        uninstall: bool = False, baseline: str | None = None) -> tuple[list[str], dict]:
    source = source.absolute()
    check_baseline(source, baseline)
    writes, expected, old, origin, deviations = plan(home, source, uninstall=uninstall, baseline=baseline)
    changes = sorted(writes)
    if check:
        if changes:
            raise InstallError('delivery drift: ' + ', '.join(changes))
        return changes, origin
    if dry_run or not changes:
        return changes, origin
    if origin['consumed_source_dirty'] and not uninstall:
        raise InstallError('source has uncommitted delivery changes; commit them before installing: '
                           + ', '.join(deviations))
    transaction(home, writes, expected, old['dirs'] if uninstall else [])
    if uninstall:
        remove_empty(home / STATE_DIR)
    return changes, origin


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--claude-home', type=Path, help='target Claude home (default: CLAUDE_CONFIG_DIR or ~/.claude)')
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parent.parent,
                        help='source repository (default: the repository owning this script)')
    parser.add_argument('--baseline', help='full commit SHA whose shipped bytes may be adopted and later restored')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--dry-run', action='store_true', help='report changes without writing')
    mode.add_argument('--check', action='store_true', help='exit nonzero if the target differs from the source')
    mode.add_argument('--uninstall', action='store_true', help='remove owned files and restore adopted originals')
    args = parser.parse_args()
    try:
        home = resolve_home(args.claude_home)
        changes, origin = run(home, args.source, dry_run=args.dry_run, check=args.check,
                              uninstall=args.uninstall, baseline=args.baseline)
    except (InstallError, OSError) as err:
        print(f'FAIL: {err}', file=sys.stderr)
        return 1
    verb = 'Would change' if args.dry_run else ('Checked' if args.check else 'Changed')
    consumed = ('consumed delivery paths deviate from HEAD; compared committed HEAD bytes'
                if origin['consumed_source_dirty'] else 'consumed delivery paths match HEAD')
    print(f'source {origin["sha"]} ({consumed}; rest of working tree not inspected); target {home}')
    print(f'{verb} {len(changes)} paths')
    for rel in changes:
        print(rel)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
