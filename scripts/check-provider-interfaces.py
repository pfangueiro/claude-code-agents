#!/usr/bin/env python3
"""Check the command-line interface of the native CLIs you name, before you rely on them.

Runs only `--version` and the help command of each executable given with --claude or
--codex, through the delivery controller's own probe (controller_providers.probe_cli).
Nothing is searched for on PATH and nothing runs without an explicit path. Each run gets
an empty disposable home, config and temp directory and a small fixed environment, so
your account directories, tokens and shell variables are not passed on. No session, sign-in
or controller is started, and no controller state is read or written.

The named executable still runs with your user permissions. The empty home is no sandbox,
and this script cannot stop an executable from using the network.

PASS (exit 0) means every CLI reported the exact version the adapter was checked at and
its help lists every flag the adapter uses. FAIL (exit 1) means a known problem, such as a
missing flag or a failing command. INCOMPLETE (exit 2) means evidence is missing, which
includes any version other than the checked one. FAIL wins when both apply. No outcome
says anything about sign-in, quota or how a real session behaves.

With --model-flags the outcome and exit code come from a separate check of the same output.
Its PASS means the exact version whose help was checked for `--model` and `--effort`, with
those two and every adapter flag listed. The adapter result is still shown unchanged and
may stay INCOMPLETE. It covers help text only, never which model or effort a session uses.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile

# The source tree stays untouched, bytecode caches included.
sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parent.parent
PROVIDERS_PATH = REPO / '.claude/skills/delivery/scripts/controller_providers.py'
EXIT = {'PASS': 0, 'FAIL': 1, 'INCOMPLETE': 2}
CONFIG_LEAF = {'claude': '.claude', 'codex': '.codex'}
SYSTEM_PATH = '/usr/bin:/bin:/usr/sbin:/sbin'
PROBE_ID = 'probe'
COMMANDS = ('version', 'help')
TIMEOUT_RANGE = (1.0, 60.0)
# Shell convention for "found but not runnable" and "command not found", for example a
# wrapper whose interpreter is absent from the small PATH used here.
NOT_RUNNABLE_EXITS = (126, 127)
# Attempt states in which no process of the probe can still be running.
SETTLED_STATES = ('prepared', 'not-launched', 'finalized')
NOT_CHECKED = ['sign-in', 'quota', 'session behavior']
MODEL_NOT_CHECKED = ['model access', 'model identity', 'applied effort', 'price']


def load_providers():
    spec = importlib.util.spec_from_file_location('interface_check_providers', PROVIDERS_PATH)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def display_path(path) -> str:
    """The path with the home directory shortened and unprintable characters escaped."""
    text, home = str(path), os.path.expanduser('~').rstrip('/')
    if home and (text == home or text.startswith(home + '/')):
        text = '~' + text[len(home):]
    return text if text.isprintable() else ascii(text)


def isolated_environment(home: Path, executable: str) -> dict:
    """A fixed environment. The executable's own directory is on PATH because script
    wrappers usually find their interpreter beside themselves."""
    return {'HOME': str(home), 'PATH': f'{os.path.dirname(executable)}:{SYSTEM_PATH}',
            'LANG': 'C.UTF-8', 'DISABLE_AUTOUPDATER': '1',
            'CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC': '1'}


def command_attempts(providers, attempts: Path) -> dict:
    """The probe's owned process directories that exist, by command name."""
    root = attempts / PROBE_ID / providers.PROCESS_DIR
    return {name: root / name for name in COMMANDS if (root / name).is_dir()}


def attempt_statuses(providers, attempts: Path) -> dict:
    statuses = {}
    for name, attempt in command_attempts(providers, attempts).items():
        try:
            statuses[name] = providers.controller_process.read_status(attempt)
        except providers.ProcessError as err:
            statuses[name] = {'state': f'unreadable-{err.code}', 'record': None}
    return statuses


def explain_unavailable(name: str, status: dict | None) -> tuple[str, str]:
    """('failure' | 'gap', detail) for a command the probe could not read cleanly."""
    record = (status or {}).get('record')
    if record is None:
        return 'gap', f'{name}-not-run'
    if record['termination'] != 'exited':
        return 'gap', f"{name}-{record['termination']}"
    if record['signal'] is not None:
        return 'failure', f"{name}-signal-{record['signal']}"
    if record['exitCode'] in NOT_RUNNABLE_EXITS:
        return 'gap', f"{name}-not-runnable-exit-{record['exitCode']}"
    if record['exitCode']:
        return 'failure', f"{name}-exit-{record['exitCode']}"
    return 'gap', f'{name}-not-clean'


def version_relation(version: str | None, checked: str) -> str:
    if version is None:
        return 'unknown'
    observed, reference = (tuple(map(int, text.split('.'))) for text in (version, checked))
    if observed == reference:
        return 'same'
    return 'newer' if observed > reference else 'older'


def outcome_of(failures: list, gaps: list) -> str:
    return 'FAIL' if failures else 'INCOMPLETE' if gaps else 'PASS'


def dotted(version: tuple) -> str:
    return '.'.join(map(str, version))


def read_evidence(probe, statuses: dict) -> tuple[list, list, dict]:
    """(failures, gaps, adapter flags) from the two commands, before any version comparison."""
    failures, gaps, flags = [], [], dict(probe.help_flags)
    for name in COMMANDS:
        if f'{name}-unresolved' in probe.problems:
            gaps.append(f'{name}-unresolved')
        elif f'{name}-unavailable' in probe.problems:
            kind, detail = explain_unavailable(name, statuses.get(name))
            (failures if kind == 'failure' else gaps).append(detail)
    if 'version-unparsed' in probe.problems:
        gaps.append('version-unparsed')
    if any(problem.startswith('help-') for problem in probe.problems):
        flags = dict.fromkeys(flags)
    elif 'required-flag-missing' in probe.problems:
        if statuses['help']['record']['logs']['stdout']['size'] == 0:
            gaps.append('help-empty')
            flags = dict.fromkeys(flags)
        else:
            failures.extend(f'flag-missing {flag}' for flag, found in flags.items() if not found)
    return failures, gaps, flags


def assess(probe, statuses: dict) -> dict:
    """Split the probe result into known failures and missing evidence."""
    failures, gaps, flags = read_evidence(probe, statuses)
    relation = version_relation(probe.version, probe.checked_version)
    if relation in ('newer', 'older'):
        gaps.append(f'version-{relation}-than-checked')
    return {'version': probe.version, 'checked_version': probe.checked_version,
            'version_relation': relation, 'flags': flags, 'failures': failures, 'gaps': gaps}


def assess_model_flags(probe, statuses: dict, checked: str) -> dict:
    """The opt-in check. Same evidence, its own checked version and two more flags."""
    failures, gaps, flags = read_evidence(probe, statuses)
    if None in flags.values():
        flags.update(dict.fromkeys(probe.model_flags))
    else:
        flags.update(probe.model_flags)
        failures.extend(f'flag-missing {flag}' for flag, found in probe.model_flags.items() if not found)
    relation = version_relation(probe.version, checked)
    if relation in ('newer', 'older'):
        gaps.append(f'version-{relation}-than-checked')
    elif 'version-qualified' in probe.problems:
        relation = 'qualified'
        gaps.append('version-qualified')
    return {'outcome': outcome_of(failures, gaps), 'checked_version': checked,
            'version_relation': relation, 'flags': flags, 'failures': failures, 'gaps': gaps}


def check_target(providers, provider: str, executable: str, root: Path, timeout: float,
                 model_flags: bool = False) -> dict:
    home, attempts = root / 'home', root / 'attempts'
    config = home / CONFIG_LEAF[provider]
    for directory in (root, home, config, attempts):
        directory.mkdir(mode=0o700)
    result = {'provider': provider, 'executable': display_path(executable),
              'resolved': display_path(os.path.realpath(executable))}
    model_checked = dotted(providers.MODEL_FLAG_CHECKED_VERSIONS[provider])
    try:
        probe = providers.probe_cli(provider, executable, str(attempts), PROBE_ID,
                                    config_dir=str(config), timeout_seconds=timeout,
                                    environment=isolated_environment(home, executable),
                                    model_flags=model_flags)
    except providers.ProcessError as err:
        unknown = {'version_relation': 'unknown', 'failures': [], 'gaps': [err.code]}
        flags = dict.fromkeys(providers.REQUIRED_HELP_FLAGS[provider])
        result.update(version=None, checked_version=dotted(providers.CHECKED_VERSIONS[provider]),
                      flags=flags, **unknown)
        model = {'outcome': 'INCOMPLETE', 'checked_version': model_checked,
                 'flags': {**flags, **dict.fromkeys(providers.MODEL_HELP_FLAGS)}, **unknown}
    else:
        statuses = attempt_statuses(providers, attempts)
        result.update(assess(probe, statuses))
        model = assess_model_flags(probe, statuses, model_checked) if model_flags else None
    result['outcome'] = outcome_of(result['failures'], result['gaps'])
    if model_flags:
        result['model_flags'] = model
    return result


def overall(results: list[dict]) -> str:
    outcomes = {result['outcome'] for result in results}
    return next((name for name in ('FAIL', 'INCOMPLETE') if name in outcomes), 'PASS')


def is_settled(providers, scratch: Path) -> bool:
    return all(status['state'] in SETTLED_STATES
               for attempts in scratch.glob('*/attempts')
               for status in attempt_statuses(providers, attempts).values())


def request_stops(providers, scratch: Path) -> None:
    """Ask the probe's own supervisors to stop. Each one also has its own time limit."""
    for attempts in scratch.glob('*/attempts'):
        for name, attempt in command_attempts(providers, attempts).items():
            try:
                providers.controller_process.request_stop(attempt)
            except providers.ProcessError as err:
                print(f'stop of {name} not recorded ({err.code})', file=sys.stderr)


def flags_text(flags: dict) -> str:
    return ', '.join(f"{flag} {'unknown' if found is None else 'yes' if found else 'MISSING'}"
                     for flag, found in flags.items())


def print_model_flags(model: dict) -> None:
    print(f"  model flags {model['outcome']} (checked at {model['checked_version']}, "
          f"{model['version_relation']})\n"
          f"    flags     {flags_text(model['flags'])}\n"
          f"    failures  {', '.join(model['failures']) or 'none'}\n"
          f"    gaps      {', '.join(model['gaps']) or 'none'}")


def print_text(report: dict) -> None:
    for result in report['results']:
        print(f"{result['provider']}  {result['outcome']}\n"
              f"  executable  {result['executable']}\n"
              f"  resolved    {result['resolved']}\n"
              f"  version     {result['version'] or 'unknown'} "
              f"(checked at {result['checked_version']}, {result['version_relation']})\n"
              f"  flags       {flags_text(result['flags'])}\n"
              f"  failures    {', '.join(result['failures']) or 'none'}\n"
              f"  gaps        {', '.join(result['gaps']) or 'none'}")
        if 'model_flags' in result:
            print_model_flags(result['model_flags'])
    *others, last = report['not_checked']
    print(f"{', '.join(others)} and {last}  not checked")
    if report['evidence']:
        print(f"evidence kept in  {report['evidence']}")


def absolute_path(value: str) -> str:
    if '\0' in value or not os.path.isabs(value):
        raise argparse.ArgumentTypeError('needs an absolute path')
    return value


def timeout_seconds(value: str) -> float:
    low, high = TIMEOUT_RANGE
    seconds = float(value)
    if not low <= seconds <= high:
        raise argparse.ArgumentTypeError(f'must be within {low:g}..{high:g}')
    return seconds


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.print_usage(sys.stderr)
        self.exit(EXIT['FAIL'], f'FAIL: {message}\n')


def parse_args(argv):
    parser = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for provider in CONFIG_LEAF:
        parser.add_argument(f'--{provider}', action='append', default=[], metavar='PATH',
                            type=absolute_path, help=f'absolute path of a {provider} executable '
                                                     '(repeat to check several)')
    parser.add_argument('--model-flags', action='store_true',
                        help='decide the outcome by the separate check that help lists '
                             '--model and --effort')
    parser.add_argument('--timeout', type=timeout_seconds, default=10.0, metavar='SECONDS',
                        help='limit for each command (default 10)')
    parser.add_argument('--keep-evidence', action='store_true',
                        help='keep the disposable directory with raw logs')
    parser.add_argument('--json', action='store_true', help='print the report as JSON')
    args = parser.parse_args(argv)
    if not args.claude and not args.codex:
        parser.error('name at least one executable with --claude or --codex')
    return args


def main(argv=None) -> int:
    args = parse_args(argv)
    targets = [(provider, path) for provider in CONFIG_LEAF for path in getattr(args, provider)]
    providers = load_providers()
    scratch = Path(os.path.realpath(tempfile.mkdtemp(prefix='sdlc-interface-check-')))
    try:
        results = [check_target(providers, provider, path, scratch / f'{idx}-{provider}', args.timeout,
                                args.model_flags)
                   for idx, (provider, path) in enumerate(targets, 1)]
    except KeyboardInterrupt:
        request_stops(providers, scratch)
        print(f'INCOMPLETE: interrupted, evidence kept in {display_path(scratch)}', file=sys.stderr)
        return EXIT['INCOMPLETE']
    keep = args.keep_evidence or not is_settled(providers, scratch)
    if not keep:
        shutil.rmtree(scratch)
    report = {'outcome': overall(results), 'results': results,
              'not_checked': NOT_CHECKED,
              'evidence': display_path(scratch) if keep else None}
    if args.model_flags:
        report.update(check='model-flags', outcome=overall([result['model_flags'] for result in results]),
                      not_checked=NOT_CHECKED + MODEL_NOT_CHECKED)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_text(report)
    scope = ' for model flags' if args.model_flags else ''
    print(f"{report['outcome']}: {len(results)} executable(s) checked{scope}", file=sys.stderr)
    return EXIT[report['outcome']]


if __name__ == '__main__':
    sys.exit(main())
