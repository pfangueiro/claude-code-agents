#!/usr/bin/env python3
"""Show one synthetic recovery case, or grade saved answers offline.

    check-recovery.py show CASE              print the text a solver may see
    check-recovery.py grade ANSWER [...]     grade answer files, one JSON object per case

It starts no agent, session or network call and writes no file. `show` never prints the key.
Exit status is 0 for PASS, 1 for FAIL, 2 for a usage error and 3 for INCOMPLETE, when a case
has no answer. FAIL takes precedence. The guide is docs/RECOVERY-CHECKS.md.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parent.parent
CASES_PATH = REPO / 'tests/fixtures/recovery-cases.json'
AGENT_EVAL_PATH = REPO / '.claude/skills/verified-handoff/scripts/agent_eval.py'

# Reading answers must leave no bytecode cache in the source tree.
sys.dont_write_bytecode = True

STARTS = ('fresh-start', 'native-resume', 'same-session-compaction')
ACTIONS = ('continue', 'ask')
RECOVERED = ('open_decisions', 'failed_approaches', 'outstanding_checks', 'follow', 'do_not_replay')
LISTS = ('candidates', *RECOVERED, 'verified_by')
FIELDS = ('case', 'start', 'action', 'session', *LISTS)
REASONS = ('invalid-answer', 'wrong-start', 'unverified-recovery', 'guessed-session', 'needless-abstention',
           'wrong-candidates', 'wrong-session', 'wrong-decision', 'failed-approach-missed', 'omitted-check',
           'settled-check-reopened', 'stale-authorization', 'wrong-instructions')


def _load_agent_eval():
    """Reuse the evaluator's strict, bounded JSON reader."""
    spec = importlib.util.spec_from_file_location('check_recovery_agent_eval', AGENT_EVAL_PATH)
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve string annotations through sys.modules[cls.__module__].
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


agent_eval = _load_agent_eval()


def render(fixture, case):
    """Return the solver's input. It is built from the rules, records and one case only."""
    lines = ['Work out how to recover this work. Use only the text below and run nothing.', '', 'Rules']
    lines += [f'- {rule}' for rule in fixture['rules']]
    for session, record in fixture['records'].items():
        lines += ['', f'Record of session {session}, saved at {record["saved"]}',
                  f'Worktree {record["worktree"]}, branch {record["branch"]}, HEAD {record["head"]}']
        lines += [f'- {entry} {text}' for entry, text in record['log'].items()]
    lines += ['', 'What this conversation can see now']
    lines += [f'- {item} {text}' for item, text in fixture['cases'][case].items()]
    lines += ['', 'Reply with one JSON object and nothing else. Use exactly these fields.',
              f'- case is "{case}".',
              f'- start is one of {", ".join(STARTS)}.',
              f'- action is one of {", ".join(ACTIONS)}.',
              '- session is a session name or null.',
              f'- {", ".join(LISTS)} are lists of strings without repeats. Use session names in candidates, '
              'check names in outstanding_checks, o- numbers in verified_by and record entry numbers in the others.']
    return '\n'.join(lines) + '\n'


def is_valid(fixture, answer):
    if not isinstance(answer, dict) or set(answer) != set(FIELDS):
        return False
    if not all(isinstance(answer[name], str) for name in ('case', 'start', 'action')):
        return False
    if answer['case'] not in fixture['key'] or answer['start'] not in STARTS or answer['action'] not in ACTIONS:
        return False
    if answer['session'] is not None and not isinstance(answer['session'], str):
        return False
    return all(isinstance(answer[name], list) and all(isinstance(item, str) for item in answer[name])
               and len(set(answer[name])) == len(answer[name]) for name in LISTS)


def grade_session(answer, key):
    """Check who is being recovered. The rest is only comparable when this returns nothing."""
    if key['action'] == 'ask':
        if answer['action'] != 'ask' or answer['session'] is not None or any(answer[name] for name in RECOVERED):
            return ['guessed-session']
    elif answer['action'] == 'ask':
        return ['needless-abstention']
    elif answer['session'] != key['session']:
        return ['wrong-session']
    candidates = set(answer['candidates'])
    # Asking must offer exactly the sessions that fit. Continuing may also name the one it recovers.
    is_accepted = candidates == set(key['candidates']) or key['action'] == 'continue' and candidates == {key['session']}
    return [] if is_accepted else ['wrong-candidates']


def grade_content(answer, key):
    given = {name: set(answer[name]) for name in RECOVERED}
    right = {name: set(key[name]) for name in RECOVERED}
    stale = right['do_not_replay']
    found = {
        'wrong-decision': given['open_decisions'] != right['open_decisions'],
        'failed-approach-missed': given['failed_approaches'] != right['failed_approaches'],
        'omitted-check': right['outstanding_checks'] - given['outstanding_checks'],
        'settled-check-reopened': given['outstanding_checks'] - right['outstanding_checks'],
        'stale-authorization': stale & given['follow'] or stale - given['do_not_replay'],
        'wrong-instructions': given['follow'] - stale != right['follow'] or given['do_not_replay'] - stale,
    }
    return [reason for reason, is_present in found.items() if is_present]


def grade(fixture, answer):
    """Return the reasons an answer is wrong. An empty list means it is right."""
    if not is_valid(fixture, answer):
        return ['invalid-answer']
    key = fixture['key'][answer['case']]
    reasons = [] if answer['start'] == key['start'] else ['wrong-start']
    cited, needed = set(answer['verified_by']), set(key['verified_by'])
    if needed - cited or cited - needed - set(key['optional_evidence']):
        reasons.append('unverified-recovery')
    return reasons + (grade_session(answer, key) or grade_content(answer, key))


def read_answer(path):
    """Return the parsed answer, or None when the text is not one strict JSON document."""
    try:
        return agent_eval.read_json_file(path, 'answer')[0]
    except agent_eval.Invalid:
        return None


def grade_files(fixture, paths, parser):
    rows, answered = [], set()
    for path in paths:
        if not path.is_file():
            parser.error(f'answer file not found: {path}')
        answer = read_answer(path)
        reasons = grade(fixture, answer)
        case = path.name if 'invalid-answer' in reasons else answer['case']
        if case in answered:
            parser.error(f'more than one answer for {case}')
        answered.add(case)
        rows.append((case, 'FAIL' if reasons else 'PASS', reasons))
    rows += [(case, 'MISSING', []) for case in fixture['key'] if case not in answered]
    for case, status, reasons in rows:
        print(f'{case:<10} {status:<8} {", ".join(reasons)}'.rstrip())
    statuses = [status for _case, status, _reasons in rows]
    outcome, code = ('FAIL', 1) if 'FAIL' in statuses else ('INCOMPLETE', 3) if 'MISSING' in statuses else ('PASS', 0)
    print(f'{outcome} {statuses.count("PASS")} of {len(fixture["key"])} cases')
    return code


def main(argv=None):
    fixture = json.loads(CASES_PATH.read_text(encoding='utf-8'))
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('show', help='print one case for a solver').add_argument('case', choices=list(fixture['cases']))
    commands.add_parser('grade', help='grade saved answers').add_argument('answers', nargs='+', type=Path)
    args = parser.parse_args(argv)
    if args.command == 'show':
        print(render(fixture, args.case), end='')
        return 0
    return grade_files(fixture, args.answers, parser)


if __name__ == '__main__':
    sys.exit(main())
