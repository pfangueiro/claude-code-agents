#!/usr/bin/env python3
"""Install the committed workflow sources into one explicitly selected alternative Claude home.

Managed sources are the committed files of the source HEAD under .claude/skills/<dir>/**,
.claude/commands/*.md, .claude/agents/*.md, .claude/rules/*.md and .claude/lib/**; the
index README.md files are skipped. Bytes come from Git objects, never the working tree.
Ownership is a per-file hash manifest in .sdlc-profile/manifest.json, separate from the
delivery manifest and the broad installer. A home carrying broad installer markers is refused,
as is the default ~/.claude, any foreign or locally modified file at a managed path, a foreign
file inside a managed skill directory, path traversal and symlinks. Real __pycache__
directories holding only regular .pyc files, written when a helper script runs, are left in
place and never trusted as symlinks.

A home that already holds a delivery installation (.sdlc-delivery) is accepted only when that
installation is complete and clean for the same source commit, that is install-delivery.py
would plan no operation. Its paths are then excluded from the profile manifest and verified
again on every run, including under the lock. A stale, modified or malformed delivery
installation, or one that overlaps profile ownership, is refused without writes; update it
first with install-delivery.py --claude-home. Ownership is never converted or deleted.

Settings, hooks, credentials, CLAUDE.md and accounts are never read or written. Safe Git
reading, path checks, the shared delivery lock, atomic writes and rollback are reused from
install-delivery.py, and the profile manifest is written last. The home and any profile state
must be owned by the current user. Files committed as 100755 are installed 0700 and all other
managed files 0600, taken from the commit tree and never from working-tree modes, and a caught
rollback restores previous modes. Delivery-owned files keep the delivery installer's modes, as
their commands are run with python3. Passing --check proves only that the managed files on
disk match this commit, including the owner execute bit. It does not prove that a session has
loaded them, so the runtime skill inventory stays a separate check. Python 3.11+.

Example:
  python3 -B scripts/install-profile.py --claude-home /abs/path/to/alt-home --dry-run
  python3 -B scripts/install-profile.py --claude-home /abs/path/to/alt-home --apply
  python3 -B scripts/install-profile.py --claude-home /abs/path/to/alt-home --check
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import sys

_spec = importlib.util.spec_from_file_location('sdlc_profile_delivery', Path(__file__).with_name('install-delivery.py'))
delivery = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(delivery)
# The module keeps delivery.LOCK, so both installers serialize on the same lock file.
InstallError = delivery.InstallError

KINDS = ('skills', 'commands', 'agents', 'rules', 'lib')
SCOPES = tuple(f'.claude/{kind}' for kind in KINDS)
STATE_DIR = '.sdlc-profile'
MANIFEST = f'{STATE_DIR}/manifest.json'
# Broad installer markers. Mixing that ownership model would make ownership ambiguous.
FOREIGN_OWNERS = ('.framework-version', '.framework-path')
EXIT_INCOMPLETE = 3


class Incomplete(Exception):
    """The profile is absent or drifted from the source commit."""


def managed(rel: str) -> bool:
    """True for a Claude-home relative path this installer may own."""
    parts = rel.split('/')
    if parts[0] == 'skills':
        return len(parts) >= 3
    if parts[0] in ('commands', 'agents', 'rules'):
        return len(parts) == 2 and parts[1].endswith('.md') and parts[1] != 'README.md'
    return parts[0] == 'lib' and len(parts) >= 2 and parts[-1] != 'README.md'


def managed_dir(rel: str) -> bool:
    parts = rel.split('/')
    return rel in KINDS or (parts[0] in ('skills', 'lib') and len(parts) >= 2)


def source_deviations(source: Path, files: dict[str, bytes]) -> list[str]:
    """Managed working-tree paths that differ from HEAD, are hidden by index flags or are extra."""
    listing = delivery.git(source, 'ls-files', '-z', '-v', '--', *SCOPES, binary=True)
    deviations = [f'{record[2:].decode(errors="replace")} (index tag {record[:1].decode(errors="replace")})'
                  for record in filter(None, listing.split(b'\0')) if not record.startswith(b'H ')]
    for rel, data in sorted(files.items()):
        file = delivery.resource_path(source, f'.claude/{rel}')
        if not file.is_file() or file.read_bytes() != data:
            deviations.append(f'.claude/{rel} (differs from HEAD)')
    for scope in SCOPES:
        root = delivery.resource_path(source, scope)
        for directory, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(name for name in dirnames if name != '__pycache__')
            for name in sorted(dirnames + filenames):
                path = Path(directory, name)
                if path.is_symlink():
                    raise InstallError(f'source resource symlink: {path.relative_to(source)}')
                rel = path.relative_to(source / '.claude').as_posix()
                if path.is_file() and path.suffix != '.pyc' and managed(rel) and rel not in files:
                    deviations.append(f'.claude/{rel} (not in HEAD)')
    return deviations


def executable_entries(source: Path, sha: str) -> set[str]:
    """Claude-home paths committed as 100755 in the commit tree; working-tree modes are never read."""
    listing = delivery.git(source, 'ls-tree', '-r', '-z', '--full-tree', sha, '--', *SCOPES, binary=True)
    records = (record.partition(b'\t') for record in filter(None, listing.split(b'\0')))
    return {raw.decode().removeprefix('.claude/') for meta, _, raw in records if meta.startswith(b'100755 ')}


def read_source(source: Path) -> tuple[str, dict[str, bytes], list[str], set[str]]:
    toplevel = delivery.git(source, 'rev-parse', '--show-toplevel')
    if not toplevel or not Path(toplevel).samefile(source):
        raise InstallError('--source must be the top level of a non-bare Git work tree')
    sha = delivery.git(source, 'rev-parse', '--verify', 'HEAD^{commit}')
    entries = {path.removeprefix('.claude/'): oid
               for path, oid in delivery.committed_entries(source, sha, SCOPES).items()}
    entries = {rel: oid for rel, oid in entries.items() if managed(rel)}
    skills = {rel.split('/')[1] for rel in entries if rel.startswith('skills/')}
    missing = sorted(name for name in skills if f'skills/{name}/SKILL.md' not in entries)
    if not entries or missing:
        raise InstallError('missing committed source resources: ' + (', '.join(missing) or 'none found'))
    blobs = delivery.read_blobs(source, list(entries.values()))
    files = {rel: blobs[oid] for rel, oid in entries.items()}
    return sha, files, source_deviations(source, files), executable_entries(source, sha) & set(files)


def resolve_home(raw: Path) -> Path:
    if not raw.is_absolute():
        raise InstallError('--claude-home must be an absolute path')
    home = delivery.resolve_home(raw)
    default = Path.home() / '.claude'
    if default.exists() and home.samefile(default):
        raise InstallError('refusing the default Claude home; select an alternative profile home')
    for marker in FOREIGN_OWNERS:
        if (home / marker).exists() or (home / marker).is_symlink():
            raise InstallError(f'home has another installer ownership marker ({marker}); not mixing ownership')
    return home


def require_owner(home: Path) -> None:
    """Refuse a home or profile state that the current user does not own."""
    for path in (home, home / STATE_DIR, home / MANIFEST):
        if (path.exists() or path.is_symlink()) and os.lstat(path).st_uid != os.getuid():
            raise InstallError(f'not owned by the current user: {path}')


def strict_json(path: Path, label: str) -> object:
    """Parse a manifest, refusing malformed JSON and duplicate keys that json.loads would silently merge."""
    def unique(pairs: list[tuple[str, object]]) -> dict:
        keys = [key for key, _ in pairs]
        if len(keys) != len(set(keys)):
            raise InstallError(f'duplicate key in {label} manifest')
        return dict(pairs)
    try:
        return json.loads(path.read_bytes(), object_pairs_hook=unique)
    except (ValueError, UnicodeDecodeError) as err:
        raise InstallError(f'unreadable {label} manifest') from err


def load_manifest(home: Path) -> dict:
    path = delivery.reject_symlinks(home, MANIFEST)
    if not path.exists():
        return {'files': {}, 'dirs': []}
    meta = strict_json(path, 'profile')
    if (not isinstance(meta, dict) or type(meta.get('version')) is not int or meta['version'] != 1
            or not isinstance(meta.get('files'), dict) or not isinstance(meta.get('dirs'), list)):
        raise InstallError('invalid profile manifest')
    for rel, checksum in meta['files'].items():
        if not managed(rel) or not isinstance(checksum, str) or not re.fullmatch('[0-9a-f]{64}', checksum):
            raise InstallError(f'invalid manifest entry: {rel}')
        delivery.reject_symlinks(home, rel)
    for rel in meta['dirs']:
        if not isinstance(rel, str) or not managed_dir(rel):
            raise InstallError(f'invalid manifest directory: {rel}')
        delivery.reject_symlinks(home, rel, directory=True)
    return meta


def generated_cache(path: Path) -> bool:
    """A real __pycache__ directory holding only regular .pyc files, as Python writes when a helper runs."""
    if path.name != '__pycache__' or path.is_symlink() or not path.is_dir():
        return False
    return all(not item.is_symlink() and item.is_file() and item.suffix == '.pyc' for item in path.iterdir())


def foreign_in_skill_dirs(home: Path, desired: dict[str, bytes], owned: dict[str, str]) -> list[str]:
    """Unowned files or symlinks inside a skill directory this profile would populate."""
    foreign = []
    for name in sorted({rel.split('/')[1] for rel in desired if rel.startswith('skills/')}):
        root = delivery.reject_symlinks(home, f'skills/{name}', directory=True)
        for directory, dirnames, filenames in os.walk(root) if root.exists() else ():
            caches = [entry for entry in dirnames if generated_cache(Path(directory, entry))]
            dirnames[:] = [entry for entry in dirnames if entry not in caches]
            for entry in sorted(dirnames + filenames):
                path = Path(directory, entry)
                rel = path.relative_to(home).as_posix()
                if path.is_symlink() or entry == '__pycache__' or (not path.is_dir() and rel not in owned):
                    foreign.append(rel)
    return foreign


def delivery_update_hint(home: Path) -> str:
    return f'update delivery first: python3 -B scripts/install-delivery.py --claude-home {home}'


def clean_delivery(home: Path, source: Path, sha: str) -> dict | None:
    """The delivery manifest when a complete, unmodified delivery install matches the source commit."""
    state = home / delivery.STATE_DIR
    if not state.exists() and not state.is_symlink():
        return None
    manifest_path = delivery.reject_symlinks(home, delivery.MANIFEST)
    if not manifest_path.is_file():
        raise InstallError('delivery marker without a delivery manifest; not mixing ownership')
    strict_json(manifest_path, 'delivery')
    writes, _, meta, origin, _ = delivery.plan(home, source, uninstall=False, baseline=None)
    if writes or origin['sha'] != sha or meta.get('source_sha') != sha or meta.get('consumed_source_dirty'):
        raise InstallError(f'delivery install is not clean at source {sha} (pending: '
                           + (', '.join(sorted(writes)) or 'provenance') + f'); {delivery_update_hint(home)}')
    return meta


def reserve_delivery(home: Path, meta: dict, old: dict, desired: dict[str, bytes]) -> dict[str, bytes]:
    """Remove delivery-owned paths from the profile payload and return their verified current bytes."""
    owned = meta['files']
    overlap = sorted(set(owned) & set(old['files'])) + [rel for rel in old['dirs'] if delivery.allowed(rel + '/')]
    if overlap:
        raise InstallError('profile and delivery manifests overlap; not converting ownership: ' + ', '.join(overlap))
    shipped = {rel for rel in desired if delivery.allowed(rel)}
    if set(owned) != shipped or any(delivery.digest(desired[rel]) != owned[rel] for rel in owned):
        raise InstallError(f'delivery-owned paths differ from the source delivery resources; {delivery_update_hint(home)}')
    reserved = {}
    for rel in sorted(owned):
        del desired[rel]
        reserved[rel] = delivery.reject_symlinks(home, rel).read_bytes()
    reserved[delivery.MANIFEST] = delivery.reject_symlinks(home, delivery.MANIFEST).read_bytes()
    return reserved


def mode_drift(path: Path, executable: bool) -> bool:
    """True when the owner execute bit of an installed file differs from its committed mode."""
    return bool(stat.S_IMODE(path.lstat().st_mode) & stat.S_IXUSR) != executable


def plan(home: Path, source: Path) -> tuple[dict, dict, list[str], str, list[str], dict[str, int]]:
    """Return writes, expected current bytes, directories to prune, source SHA, source deviations and modes.

    Expected bytes include verified delivery-owned paths, so the transaction rechecks them under the lock.
    A same-bytes file whose owner execute bit differs from the commit is rewritten with the right mode.
    """
    require_owner(home)
    old = load_manifest(home)
    sha, desired, deviations, executables = read_source(source)
    delivery_meta = clean_delivery(home, source, sha)
    reserved = reserve_delivery(home, delivery_meta, old, desired) if delivery_meta else {}
    foreign = foreign_in_skill_dirs(home, desired, old['files'])
    if foreign:
        raise InstallError('foreign content in a managed skill directory: ' + ', '.join(foreign))
    writes: dict[str, bytes | None] = {}
    expected: dict[str, bytes | None] = dict(reserved)
    for rel in sorted(set(old['files']) | set(desired)):
        path = delivery.reject_symlinks(home, rel)
        current = path.read_bytes() if path.exists() else None
        expected[rel] = current
        if current is not None and rel not in old['files']:
            raise InstallError(f'foreign file not owned by the profile manifest: {rel}')
        if current is not None and delivery.digest(current) != old['files'][rel]:
            raise InstallError(f'locally modified managed file: {rel}')
        if current != desired.get(rel) or (current is not None and rel in desired
                                           and mode_drift(path, rel in executables)):
            writes[rel] = desired.get(rel)
    created = {parent for rel, data in writes.items() if data is not None for parent in created_parents(home, rel)}
    needed = {parent.as_posix() for rel in desired for parent in Path(rel).parents if parent != Path('.')}
    protected = {parent.as_posix() for rel in reserved for parent in Path(rel).parents}
    dirs = sorted((set(old['dirs']) | created) & needed)
    prune = sorted(set(old['dirs']) - needed - protected - set(delivery_meta['dirs'] if delivery_meta else ()))
    manifest = (json.dumps({'version': 1, 'source_sha': sha, 'consumed_source_dirty': bool(deviations),
                            'files': {rel: delivery.digest(data) for rel, data in desired.items()},
                            'dirs': dirs}, indent=2, sort_keys=True) + '\n').encode()
    manifest_path = delivery.reject_symlinks(home, MANIFEST)
    expected[MANIFEST] = manifest_path.read_bytes() if manifest_path.exists() else None
    if manifest != expected[MANIFEST]:
        writes[MANIFEST] = manifest
    modes = {rel: 0o700 if rel in executables else 0o600 for rel, data in writes.items()
             if data is not None and rel in desired}
    return writes, expected, prune, sha, deviations, modes


def created_parents(home: Path, rel: str) -> list[str]:
    return [parent.as_posix() for parent in Path(rel).parents
            if parent != Path('.') and not (home / parent).exists() and managed_dir(parent.as_posix())]


def run(home: Path, source: Path, mode: str) -> tuple[list[str], str, list[str], list[str]]:
    """Return changed paths, source SHA, source deviations and the verified delivery-owned paths left alone."""
    writes, expected, prune, sha, deviations, modes = plan(home, source.absolute())
    changes = sorted(writes)
    # Only a verified clean delivery install puts its manifest in expected, and overlap was refused.
    excluded = (sorted(rel for rel in expected if delivery.allowed(rel))
                if delivery.MANIFEST in expected else [])
    if mode == 'check' and changes:
        state = 'absent' if expected.get(MANIFEST) is None else 'drift'
        raise Incomplete(f'profile {state}: ' + ', '.join(changes))
    if mode != 'apply' or not changes:
        return changes, sha, deviations, excluded
    if deviations:
        raise InstallError('source has uncommitted managed changes; commit them first: ' + ', '.join(deviations))
    if MANIFEST in writes and list(writes)[-1] != MANIFEST:
        raise InstallError('internal ordering error: the profile manifest must be the last write')
    # transaction() sorts with a stable key that only matches the delivery manifest, so this order is kept.
    delivery.transaction(home, writes, expected, prune, modes=modes)
    return changes, sha, deviations, excluded


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--claude-home', type=Path, required=True, help='existing alternative Claude home (absolute)')
    parser.add_argument('--source', type=Path, default=Path(__file__).resolve().parent.parent,
                        help='source repository (default: the repository owning this script)')
    mode = parser.add_mutually_exclusive_group(required=True)
    for name, text in (('check', 'exit 3 if the profile is absent or drifted'),
                       ('dry-run', 'report changes without writing'), ('apply', 'install or update the profile')):
        mode.add_argument(f'--{name}', dest='mode', action='store_const', const=name.replace('-', '_'), help=text)
    args = parser.parse_args()
    try:
        home = resolve_home(args.claude_home)
        changes, sha, deviations, excluded = run(home, args.source, args.mode)
    except Incomplete as err:
        print(f'INCOMPLETE: {err}', file=sys.stderr)
        return EXIT_INCOMPLETE
    except (InstallError, OSError) as err:
        print(f'FAIL: {err}', file=sys.stderr)
        return 1
    source_state = 'managed source paths deviate from HEAD' if deviations else 'managed source paths match HEAD'
    print(f'source {sha} ({source_state}); target {home}')
    if excluded:
        print(f'{len(excluded)} delivery-owned paths verified and excluded (clean delivery install)')
    if args.mode == 'check':
        print('READY: managed profile files match the source commit (session activation not checked)')
        return 0
    print(f'{"Would change" if args.mode == "dry_run" else "Changed"} {len(changes)} paths')
    for rel in changes:
        print(rel)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
