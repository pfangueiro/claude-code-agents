#!/usr/bin/env python3
"""Run the tests/codex suite with progress, per-module timings and exact counts.

    run-checks.py smoke                        a few quick modules
    run-checks.py focus test_lint test_status  only the named modules
    run-checks.py standard                     every test that normal discovery finds
    run-checks.py full                         standard plus tests/codex/mutations.py

Each module runs in its own process with its own disposable HOME and temp directory. Use
`--jobs N` to run modules at the same time and `--shard I/N` to run one of N disjoint
groups of `standard` or `full`. `--list` shows the selection and runs nothing.

`standard --save-timings FILE` writes the measured seconds of each module to a new file after
a complete PASS. `standard --use-timings FILE` orders and shards by those seconds instead of
by test count. A file that does not match the current tests exactly is refused before any
test runs. No timing file is written without `--save-timings`.

Before `standard` or `full` starts, the per-module selection is compared with one normal
`unittest discover` of the whole directory. This includes the tests in `tests/delivery`
that bridge modules load. A test that is selected and never reaches a result makes the
run incomplete.

Counts are per test. Several failing subtests in one test count as one failure. A test with
any skipped subtest counts as skipped, unless something in it fails or raises an error.
A module whose tests were all skipped is shown as SKIPPED, and a run with only skipped tests
is INCOMPLETE.
Exit status is 0 for PASS, 1 for FAIL, 2 for a usage error and 3 for INCOMPLETE.
Python 3.11+ standard library only (the suite needs codex/requirements.txt).
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / 'tests/codex'
MUTATIONS = 'mutations'
SMOKE = ('test_documentation', 'test_framework_control', 'test_statusline_provider')
PASS, FAIL, USAGE, INCOMPLETE = 0, 1, 2, 3
LABELS = {PASS: 'PASS', FAIL: 'FAIL', INCOMPLETE: 'INCOMPLETE'}
PERSONAL_ENV = ('CLAUDE_CONFIG_DIR', 'CODEX_HOME', 'XDG_CONFIG_HOME', 'XDG_DATA_HOME',
                'XDG_STATE_HOME', 'XDG_CACHE_HOME')
LOG_TAIL_LINES = 40
TIMINGS_SCHEMA = 'run-checks-timings/1'


class SelectionError(Exception):
    """The requested tests could not be selected; `status` is the exit status."""

    def __init__(self, message, status=INCOMPLETE):
        super().__init__(message)
        self.status = status


# Child process side. These functions import test modules, so the parent never calls them.

def flatten(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from flatten(item)
        else:
            yield item


def discover(pattern):
    loader = unittest.TestLoader()
    return list(flatten(loader.discover(str(TESTS), pattern=pattern))), loader.errors


def load_inventory(names):
    """Map modules to test IDs. Without names, also prove they add up to normal discovery."""
    complete = not names
    if complete:
        names = sorted(path.stem for path in TESTS.glob('test*.py'))
    modules, errors = {}, []
    for name in names:
        tests, failed = discover(f'{name}.py')
        modules[name] = [test.id() for test in tests]
        errors += failed
    problem = None
    if complete and not errors:
        found, errors = discover('test*.py')
        split = Counter(test_id for ids in modules.values() for test_id in ids)
        if Counter(test.id() for test in found) != split:
            problem = (f'module selection has {split.total()} tests and normal discovery has '
                       f'{len(found)}, or their names differ')
    return {'modules': modules, 'errors': errors, 'problem': problem}


class Recorder(unittest.TextTestResult):
    """Record one outcome per selected test, plus fixture results that have no test."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.outcomes = {}
        self.fixture_errors = 0
        self.skip_notes = []
        self.skipped_fixtures = []

    def _record(self, test, outcome):
        # A subtest reports through its parent. The first failure or error of a test stands,
        # and either one replaces a skip.
        test = getattr(test, 'test_case', test)
        if self.outcomes.get(id(test)) not in ('failed', 'error'):
            self.outcomes[id(test)] = outcome

    def addSuccess(self, test):
        super().addSuccess(test)
        self._record(test, 'passed')

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self._record(test, 'failed')

    def addError(self, test, err):
        super().addError(test, err)
        if isinstance(test, unittest.TestCase):
            self._record(test, 'error')
        else:
            self.fixture_errors += 1

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self._record(test, 'failed' if issubclass(err[0], test.failureException) else 'error')

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.skip_notes.append(f'{test.id()}: {reason}')
        if not isinstance(test, unittest.TestCase):
            self.skipped_fixtures.append(test.id())
        else:
            self._record(test, 'skipped')

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self._record(test, 'passed')

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self._record(test, 'failed')


def in_skipped_fixture(test, fixtures):
    """unittest names a skipped fixture 'setUpClass (module.Class)' or 'setUpModule (module)'."""
    owner = type(test)
    return (f'setUpClass ({unittest.util.strclass(owner)})' in fixtures
            or f'setUpModule ({owner.__module__})' in fixtures)


def run_module(name):
    tests, _ = discover(f'{name}.py')
    result = unittest.TextTestRunner(verbosity=2, resultclass=Recorder).run(unittest.TestSuite(tests))
    outcomes = Counter()
    for test in tests:
        outcome = result.outcomes.get(id(test))
        if outcome is None:
            outcome = 'skipped' if in_skipped_fixture(test, result.skipped_fixtures) else 'not_run'
        outcomes[outcome] += 1
    problems = [f'{test}\n{trace}' for test, trace in result.failures + result.errors]
    problems += [f'{test}\nunexpected success' for test in result.unexpectedSuccesses]
    return {'ids': [test.id() for test in tests], 'outcomes': outcomes,
            'fixture_errors': result.fixture_errors, 'problems': problems,
            'skips': result.skip_notes}, result.wasSuccessful()


def child_main(action, output, *names):
    sys.path[0] = ''  # match `python -m unittest` started from the repository root
    if action == '_inventory':
        payload, succeeded = load_inventory(names), True
    else:
        payload, succeeded = run_module(*names)
    Path(output).write_text(json.dumps(payload))
    return PASS if succeeded else FAIL


# Parent process side.

def isolated_run(argv):
    """Run argv with a disposable HOME and temp directory. Return exit code, log and payload."""
    with tempfile.TemporaryDirectory(prefix='rc-') as made:
        base = Path(made).resolve()
        for part in ('h', 't'):
            (base / part).mkdir(mode=0o700)
        env = {key: value for key, value in os.environ.items() if key not in PERSONAL_ENV}
        env.update(HOME=str(base / 'h'), TMPDIR=str(base / 't'))
        payload = base / 'result.json'
        # -B keeps test bytecode out of the checkout. It does not reach processes that tests start.
        command = [sys.executable, '-B', *(str(payload) if arg is None else arg for arg in argv)]
        with open(base / 'log', 'w+', encoding='utf-8', errors='replace') as log:
            code = subprocess.run(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                                  stdout=log, stderr=subprocess.STDOUT).returncode
            log.seek(0)
            text = log.read()
        try:
            data = json.loads(payload.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            data = None
        return code, text, data


def tail(text):
    return '\n'.join(text.splitlines()[-LOG_TAIL_LINES:])


def inventory(names=()):
    known = {path.stem for path in TESTS.glob('test*.py')}
    unknown = [name for name in names if name not in known]
    if unknown:
        raise SelectionError(f'no such test module: {", ".join(unknown)}', USAGE)
    code, log, data = isolated_run([__file__, '_inventory', None, *names])
    if data is None:
        raise SelectionError(f'could not load the tests (exit {code})\n{tail(log)}', FAIL)
    if data['errors']:
        raise SelectionError('test modules failed to load\n' + '\n'.join(data['errors']), FAIL)
    if data['problem']:
        raise SelectionError(data['problem'])
    empty = [name for name, ids in data['modules'].items() if not ids]
    if empty or not data['modules']:
        raise SelectionError(f'no tests selected in: {", ".join(empty) or TESTS.name}')
    return data['modules']


def fingerprint(ids):
    return hashlib.sha256('\n'.join(sorted(ids)).encode()).hexdigest()


def unique_keys(pairs):
    repeated = [key for key, count in Counter(key for key, _ in pairs).items() if count > 1]
    if repeated:
        raise ValueError(f'duplicate name: {", ".join(repeated)}')
    return dict(pairs)


def is_duration(value):
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value) and value > 0
    except OverflowError:  # a whole number too large for a float
        return False


def check_timings(data, units):
    """Return seconds per module, or raise ValueError unless data matches units exactly."""
    if not isinstance(data, dict) or set(data) != {'schema', 'python', 'jobs', 'modules'}:
        raise ValueError('expected exactly schema, python, jobs and modules')
    if data['schema'] != TIMINGS_SCHEMA:
        raise ValueError(f'schema is not {TIMINGS_SCHEMA}')
    modules = data['modules']
    if not isinstance(modules, dict):
        raise ValueError('modules is not an object')
    for label, names in (('missing', set(units) - set(modules)),
                         ('unknown', set(modules) - set(units))):
        if names:
            raise ValueError(f'{label} modules: {", ".join(sorted(names))}')
    for name, entry in modules.items():
        if not isinstance(entry, dict) or set(entry) != {'seconds', 'tests'}:
            raise ValueError(f'{name} needs exactly seconds and tests')
        if not is_duration(entry['seconds']):
            raise ValueError(f'{name} seconds is not a finite number above 0')
        if entry['tests'] != fingerprint(units[name]):
            raise ValueError(f'stale module, its test list changed: {name}')
    return {name: modules[name]['seconds'] for name in units}


def load_timings(path, units):
    try:
        raw = path.read_bytes()
        seconds = check_timings(json.loads(raw, object_pairs_hook=unique_keys), units)
    except (OSError, ValueError, RecursionError) as err:
        raise SelectionError(f'cannot use timings {path}. {err}', USAGE) from err
    print(f'Timings sha256 {hashlib.sha256(raw).hexdigest()}')
    return seconds


def save_timings(path, units, results, jobs):
    """Write a new file. The caller has checked that the complete standard run passed."""
    measured = {done['name']: done['seconds'] for done in results}
    data = {'schema': TIMINGS_SCHEMA, 'python': sys.version.split()[0], 'jobs': jobs,
            'modules': {name: {'seconds': measured[name], 'tests': fingerprint(units[name])}
                        for name in sorted(units)}}
    with open(path, 'x', encoding='utf-8') as out:
        out.write(json.dumps(data, indent=2) + '\n')


def by_size(units, seconds=None):
    """Largest first, by recorded seconds when given and by test count otherwise."""
    sizes = seconds or {name: len(ids) for name, ids in units.items()}
    return sorted(units, key=lambda name: (-sizes[name], name))


def shard(units, index, total, seconds=None):
    """Give each unit, largest first, to the group with the smallest load so far."""
    groups = [[] for _ in range(total)]
    loads = [0] * total
    for name in by_size(units, seconds):
        target = loads.index(min(loads))
        groups[target].append(name)
        loads[target] += seconds[name] if seconds else max(1, len(units[name]))
    return {name: units[name] for name in groups[index - 1]}


def report(name, status, counts, problems=(), skips=()):
    return {'name': name, 'status': status, 'counts': Counter(counts),
            'problems': list(problems), 'skips': list(skips)}


def run_mutations():
    code, log, _ = isolated_run([str(TESTS / 'mutations.py')])
    controls = sum(line.startswith('PASS: ') for line in log.splitlines())
    if code:
        return report(MUTATIONS, FAIL, {'controls': controls}, [f'exit {code}\n{tail(log)}'])
    if not controls:
        return report(MUTATIONS, INCOMPLETE, {}, ['no mutation control ran'])
    return report(MUTATIONS, PASS, {'controls': controls})


def run_tests(name, expected):
    code, log, data = isolated_run([__file__, '_module', None, name])
    if data is None:
        return report(name, FAIL, {'not_run': len(expected)},
                      [f'worker stopped without a result (exit {code})\n{tail(log)}'])
    counts, problems = Counter(data['outcomes']), data['problems']
    counts['error'] += data['fixture_errors']
    status = PASS
    if sorted(data['ids']) != sorted(expected):
        status = INCOMPLETE
        problems.append(f'selected {len(expected)} tests and loaded {len(data["ids"])}, '
                        'or their names differ')
    if counts['not_run']:
        status = INCOMPLETE
        problems.append(f'{counts["not_run"]} selected tests never reached a result')
    if code or counts['failed'] or counts['error']:
        status = FAIL
        problems = problems or [f'worker exit {code}\n{tail(log)}']
    return report(name, status, counts, problems, data['skips'])


def run_unit(name, expected):
    started = time.monotonic()
    done = run_mutations() if name == MUTATIONS else run_tests(name, expected)
    done['seconds'] = time.monotonic() - started
    return done


def describe(counts):
    names = [('passed', 'passed'), ('failed', 'failed'), ('error', 'errors'),
             ('skipped', 'skipped'), ('not_run', 'not run')]
    parts = [f'{counts[key]} {label}' for key, label in names]
    if counts['controls']:
        parts.append(f'{counts["controls"]} mutation controls passed')
    return ', '.join(parts)


def module_label(done):
    """Label for one module's line. It never affects the overall status."""
    counts = done['counts']
    if done['status'] == PASS and counts['skipped'] and not counts['passed']:
        return 'SKIPPED'
    return LABELS[done['status']]


def overall(results):
    statuses = {done['status'] for done in results}
    if FAIL in statuses:
        return FAIL
    counts = sum((done['counts'] for done in results), Counter())
    if INCOMPLETE in statuses or not counts['passed'] + counts['controls']:
        return INCOMPLETE
    return PASS


def execute(units, jobs, seconds=None):
    """Run every unit. Return the overall status and one result per unit."""
    started = time.monotonic()
    results = []

    def start(name):
        print(f'start  {name}', flush=True)
        return run_unit(name, units[name])

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = [pool.submit(start, name) for name in by_size(units, seconds)]
        try:
            for future in as_completed(futures):
                done = future.result()
                results.append(done)
                print(f'[{len(results)}/{len(units)}] {module_label(done)} {done["name"]} '
                      f'{done["seconds"]:.1f}s, {describe(done["counts"])}', flush=True)
                for text in done['problems']:
                    print(text, flush=True)
                for text in done['skips']:
                    print(f'  skip {text}', flush=True)
        except BaseException:
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    print('\nSlowest modules')
    for done in sorted(results, key=lambda item: -item['seconds'])[:5]:
        print(f'  {done["seconds"]:7.1f}s  {done["name"]}')
    print(f'Module times add up to {sum(done["seconds"] for done in results):.1f}s '
          f'with --jobs {jobs}')
    status = overall(results)
    bad = sorted(done['name'] for done in results if done['status'] != PASS)
    if bad:
        print(f'Not passing: {", ".join(bad)}')
    totals = sum((done['counts'] for done in results), Counter())
    print(f'{LABELS[status]} {len(results)} modules in {time.monotonic() - started:.1f}s, '
          f'{describe(totals)}')
    return status, results


def shard_argument(text):
    index, _, total = text.partition('/')
    if not (index.isdecimal() and total.isdecimal() and 1 <= int(index) <= int(total)):
        raise argparse.ArgumentTypeError('expected I/N with 1 <= I <= N')
    return int(index), int(total)


def jobs_argument(text):
    if not text.isdecimal() or int(text) < 1:
        raise argparse.ArgumentTypeError('expected a whole number of at least 1')
    return int(text)


def parse(argv):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('group', choices=('smoke', 'focus', 'standard', 'full'))
    parser.add_argument('modules', nargs='*', help='test modules for focus, such as test_lint')
    parser.add_argument('--jobs', type=jobs_argument, default=1,
                        help='modules to run at the same time (default 1)')
    parser.add_argument('--shard', type=shard_argument, metavar='I/N',
                        help='run group I of N (standard and full only)')
    parser.add_argument('--list', action='store_true', help='show the selection and run nothing')
    parser.add_argument('--save-timings', type=Path, metavar='FILE',
                        help='write module seconds to a new file after a complete standard PASS')
    parser.add_argument('--use-timings', type=Path, metavar='FILE',
                        help='order and shard standard by the seconds in FILE')
    args = parser.parse_args(argv)
    if (args.group == 'focus') != bool(args.modules):
        parser.error('name at least one module with focus, and none with other groups')
    if args.shard and args.group not in ('standard', 'full'):
        parser.error('--shard needs standard or full')
    if (args.save_timings or args.use_timings) and args.group != 'standard':
        parser.error('--save-timings and --use-timings need standard')
    if args.save_timings and (args.shard or args.list):
        parser.error('--save-timings needs a complete run, without --shard or --list')
    if args.save_timings and (os.path.lexists(args.save_timings)
                              or not args.save_timings.parent.is_dir()):
        parser.error('--save-timings needs a new file in an existing directory')
    return args


def select(args):
    """Return the selected units and the recorded seconds that order them, if any."""
    if args.group == 'smoke':
        return inventory(SMOKE), None
    if args.group == 'focus':
        names = dict.fromkeys(Path(name).name.removesuffix('.py') for name in args.modules)
        return inventory(names), None
    units = inventory()
    if args.group == 'full':
        units[MUTATIONS] = []
    seconds = load_timings(args.use_timings, units) if args.use_timings else None
    if not args.shard:
        return units, seconds
    chosen = shard(units, *args.shard, seconds)
    if not chosen:
        raise SelectionError(f'shard {args.shard[0]}/{args.shard[1]} is empty')
    index, total = args.shard
    print(f'Shard {index}/{total} has {len(chosen)} of {len(units)} modules. '
          'Every shard must pass to cover the group.')
    if seconds:
        print(f'Recorded time is {sum(seconds[name] for name in chosen):.1f}s '
              f'of {sum(seconds.values()):.1f}s')
    return chosen, seconds


def main(argv):
    if argv and argv[0] in ('_inventory', '_module'):
        return child_main(*argv)
    args = parse(argv)
    try:
        units, seconds = select(args)
    except SelectionError as err:
        print(f'{LABELS.get(err.status, "USAGE")} {err}', file=sys.stderr)
        return err.status
    print(f'Selected {len(units)} modules with {sum(map(len, units.values()))} tests', flush=True)
    if args.list:
        for name in sorted(units):
            print(f'{len(units[name]):5}  {name}')
        return PASS
    status, results = execute(units, args.jobs, seconds)
    if not args.save_timings:
        return status
    if status != PASS:
        print('No timings saved because the run did not pass')
        return status
    try:
        save_timings(args.save_timings, units, results, args.jobs)
    except OSError as err:
        print(f'INCOMPLETE tests passed and the timings were not saved. {err}', file=sys.stderr)
        return INCOMPLETE
    print(f'Saved timings to {args.save_timings}')
    return PASS


if __name__ == '__main__':
    raise SystemExit(main(sys.argv[1:]))
