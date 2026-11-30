#!/usr/bin/env python3
"""Read-only compatibility check for the optional REA (rea-agents) 7.0.0 integration.

This module is the single source of truth for the pin. It verifies, offline:
  * an optional, caller-selected local copy of the official npm archive against the exact
    SHA-512 SRI pin (streamed; never extracted, imported or executed), and
  * an optional, caller-observed Node version string against the supported range
    (Node itself is never run by this helper).
It reads no configuration, environment, account or plugin state, writes nothing, starts
nothing and uses no network. A PASS covers only the declared scope: it never shows that
a plugin is installed, enabled, connected, capable, or that installed contents equal the
verified archive.

Exit codes: 0 PASS, 1 FAIL, 2 INCOMPLETE (missing/unusable input) or usage error.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import stat
import sys

PACKAGE = 'rea-agents'
VERSION = '7.0.0'
INTEGRITY = 'sha512-aIQx6EVG94lYF0B6CR9LZY0Su+rfhekljIgEdCrAvB/YwIeL9heJYgDDXvKn/2XIbuggNLAs512JmWmAodGMng=='
UPSTREAM_TAG = 'rea-agents-7.0.0'
UPSTREAM_COMMIT = 'fc6867c5145d81031fe7637a56b75e4b720f20c9'
NPM_PAGE = f'https://www.npmjs.com/package/{PACKAGE}/v/{VERSION}'
TARBALL_URL = f'https://registry.npmjs.org/{PACKAGE}/-/{PACKAGE}-{VERSION}.tgz'
NODE_RANGE = '^22.23.4 || ^24.22.1 || >=26.12.1'
# Caret ranges: same major, at or above the floor. Open range: at or above, any later major.
NODE_CARET_FLOORS = ((22, 23, 4), (24, 22, 1))
NODE_OPEN_FLOOR = (26, 12, 1)
STABLE_SEMVER = re.compile(r'v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)', re.ASCII)
# npm semver bounds: at most 256 characters (checked before int(), so oversized input is
# `invalid`, never an int-conversion error) and each component at most Number.MAX_SAFE_INTEGER.
MAX_NODE_VERSION_CHARS = 256
MAX_SEMVER_COMPONENT = 2**53 - 1
MAX_ARCHIVE_BYTES = 256 * 1024 * 1024
CHUNK_BYTES = 1 << 20
SCHEMA = 'rea-compat/v1'
EXIT = {'PASS': 0, 'FAIL': 1, 'INCOMPLETE': 2}
OUTCOME = {'verified': 'PASS', 'supported': 'PASS', 'mismatch': 'FAIL', 'unsupported': 'FAIL'}
NOT_ESTABLISHED = ('plugin installed', 'plugin enabled or connected', 'tool capability',
                   'analysis run', 'installed contents equal the verified archive')


def pin() -> dict:
    return {'package': PACKAGE, 'version': VERSION, 'integrity': INTEGRITY,
            'upstream_tag': UPSTREAM_TAG, 'upstream_commit': UPSTREAM_COMMIT,
            'npm_page': NPM_PAGE, 'tarball_url': TARBALL_URL, 'node_range': NODE_RANGE}


def check_node(observed: str | None) -> dict:
    """Classify a caller-observed `node --version` string; stable releases only."""
    if observed is None:
        return {'status': 'not_checked'}
    text = observed.strip()
    match = STABLE_SEMVER.fullmatch(text) if len(text) <= MAX_NODE_VERSION_CHARS else None
    version = tuple(int(part) for part in match.groups()) if match else ()
    if not version or max(version) > MAX_SEMVER_COMPONENT:
        return {'status': 'invalid',
                'detail': 'not a stable X.Y.Z version (prerelease/build tags, components above '
                          '2**53-1 and input over 256 characters are refused)'}
    in_caret = any(version[0] == floor[0] and version >= floor for floor in NODE_CARET_FLOORS)
    supported = in_caret or version >= NODE_OPEN_FLOOR
    return {'status': 'supported' if supported else 'unsupported',
            'observed': 'v' + '.'.join(map(str, version)), 'range': NODE_RANGE}


def _refused(status: str, detail: str) -> dict:
    return {'status': status, 'detail': detail}


def verify_archive(path: str, expected: str = INTEGRITY) -> dict:
    """Stream-hash a regular local file; refuse symlinks, FIFOs, devices and directories."""
    try:
        before = os.lstat(path)
    except FileNotFoundError:
        return _refused('missing', 'archive not found')
    except OSError as err:
        return _refused('unreadable', os.strerror(err.errno or 0))
    if stat.S_ISLNK(before.st_mode):
        return _refused('not_regular', 'symlink refused; pass the archive file itself')
    if not stat.S_ISREG(before.st_mode):
        return _refused('not_regular', 'not a regular file (directory, FIFO, socket or device)')
    if before.st_size > MAX_ARCHIVE_BYTES:
        return _refused('unreadable', 'larger than the supported archive bound')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    try:
        descriptor = os.open(path, flags)
    except OSError as err:
        return _refused('unreadable', os.strerror(err.errno or 0))
    digest = hashlib.sha512()
    total = 0
    try:
        opened = os.fstat(descriptor)
        if not stat.S_ISREG(opened.st_mode) or (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
            return _refused('not_regular', 'file changed while opening')
        while chunk := os.read(descriptor, CHUNK_BYTES):
            total += len(chunk)
            if total > MAX_ARCHIVE_BYTES:
                return _refused('unreadable', 'larger than the supported archive bound')
            digest.update(chunk)
    except OSError as err:
        return _refused('unreadable', os.strerror(err.errno or 0))
    finally:
        os.close(descriptor)
    observed = 'sha512-' + base64.b64encode(digest.digest()).decode('ascii')
    matched = hmac.compare_digest(observed.encode(), expected.encode())
    return {'status': 'verified' if matched else 'mismatch', 'observed_integrity': observed,
            'expected_integrity': expected, 'bytes': total}


def next_steps(checks: dict) -> list[str]:
    archive, node = checks['archive']['status'], checks['node']['status']
    steps = []
    if archive == 'not_checked':
        steps.append(f'Download {TARBALL_URL} into a new empty directory and pass it with --archive; '
                     'never extract, install or run it.')
    elif archive == 'mismatch':
        steps.append(f'Do not use this archive: it is not {PACKAGE}@{VERSION} as pinned. Re-download the '
                     'exact URL; a repeated mismatch is a supply-chain stop, not something to override.')
    elif archive in ('missing', 'not_regular', 'unreadable'):
        steps.append('Pass a readable regular archive file (not a symlink, FIFO, device or directory).')
    if node == 'not_checked':
        steps.append('Run `node --version` from a neutral directory (not the target or archive directory) '
                     'and pass the output with --node-version.')
    elif node == 'invalid':
        steps.append('Pass the exact stable version string printed by `node --version`, e.g. v24.22.1.')
    elif node == 'unsupported':
        steps.append(f'Use a Node release in {NODE_RANGE} (no 23.x, 25.x or prereleases); '
                     'this helper never changes Node for you.')
    steps.append('This result says nothing about plugin installation, enablement, connection or '
                 'capability; follow references/rea.md for the owner-native checks.')
    return steps


def evaluate(scope: tuple[str, ...], archive: str | None, node_version: str | None) -> dict:
    checks = {
        'archive': (verify_archive(archive) if archive is not None else {'status': 'not_checked'})
        if 'archive' in scope else {'status': 'not_in_scope'},
        'node': check_node(node_version) if 'node' in scope else {'status': 'not_in_scope'},
    }
    outcomes = [OUTCOME.get(checks[name]['status'], 'INCOMPLETE') for name in scope]
    result = 'FAIL' if 'FAIL' in outcomes else 'PASS' if all(o == 'PASS' for o in outcomes) else 'INCOMPLETE'
    return {'schema': SCHEMA, 'result': result, 'scope': list(scope), 'pin': pin(), **checks,
            'not_established': list(NOT_ESTABLISHED), 'next_steps': next_steps(checks)}


def render(report: dict) -> str:
    lines = [f"REA compatibility ({PACKAGE}@{VERSION}): {report['result']} for scope {', '.join(report['scope'])}"]
    for name in ('archive', 'node'):
        check = report[name]
        extra = check.get('observed') or check.get('detail') or ''
        lines.append(f"  {name}: {check['status']}" + (f' ({extra})' if extra else ''))
    lines.append('Not established: ' + '; '.join(report['not_established']))
    lines += ['Next:'] + [f'  - {step}' for step in report['next_steps']]
    lines.append('Exit: 0 PASS, 1 FAIL, 2 INCOMPLETE or usage error.')
    return '\n'.join(lines)


def parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0],
                                     epilog='Exit: 0 PASS, 1 FAIL, 2 INCOMPLETE or usage error.')
    parser.add_argument('--archive', metavar='PATH', help='local copy of the official npm archive')
    parser.add_argument('--node-version', metavar='VERSION', help='output of `node --version`, observed by you')
    parser.add_argument('--scope', choices=('both', 'archive', 'node'), help='checks to run (default: both)')
    parser.add_argument('--pin', action='store_true', help='print the pin only (takes no check options)')
    parser.add_argument('--json', action='store_true', help='machine-readable output')
    args = parser.parse_args(argv)
    if args.pin and (args.archive is not None or args.node_version is not None or args.scope is not None):
        parser.error('--pin prints the pin only; it does not take --archive, --node-version or --scope')
    if args.scope == 'node' and args.archive is not None:
        parser.error('--archive is outside --scope node')
    if args.scope == 'archive' and args.node_version is not None:
        parser.error('--node-version is outside --scope archive')
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse(sys.argv[1:] if argv is None else argv)
    if args.pin:
        data = pin()
        print(json.dumps(data, indent=2) if args.json else '\n'.join(f'{k}: {v}' for k, v in data.items()))
        return 0
    scope_name = args.scope or 'both'
    scope = ('archive', 'node') if scope_name == 'both' else (scope_name,)
    report = evaluate(scope, args.archive, args.node_version)
    print(json.dumps(report, indent=2) if args.json else render(report))
    return EXIT[report['result']]


if __name__ == '__main__':
    sys.exit(main())
