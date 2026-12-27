#!/usr/bin/env python3
"""Compare saved agent evaluation results across six ways of working.

Usage:
    compare-trials.py MANIFEST [--corpus FILE] [--json]

The command reads result.json files that verified-handoff/scripts/agent_eval.py already
wrote. It starts no agent, adapter, controller or network call and it writes no file.
The guide is docs/EFFECTIVENESS.md.

One evaluation run supplies the variants below. Its baseline arm holds the plain
instructions and its candidate arm holds the guided instructions.

    claude       claude-baseline and claude-guided
    codex        codex-baseline and codex-guided
    coordinated  coordinated (candidate arm)
    controller   controller-assisted (candidate arm)

The manifest pins each result by SHA-256. A result is used only when its bytes match the
pin, it came from the evaluator in this checkout and the selected corpus, every planned
trial is present, and its totals and verdict can be recomputed from its trial rows.

The evaluator's bundled corpus is selected unless --corpus names another file. A result
recorded with any other corpus bytes is reported as stale-corpus. An unusable --corpus file
is a usage error, and the bundled corpus is never used in its place.

Outcomes and exit codes
    0 PASS        every applicable comparison is complete and no trial failed in the
                  guided, coordinated or controller-assisted variants
    1 FAIL        such a trial failed, or a result was altered or contradicts itself
    2 usage       the manifest or corpus is invalid and nothing was compared
    3 INCOMPLETE  a result, trial or matching condition is missing

FAIL takes precedence and the report still lists every gap. PASS describes the supplied
trials. It is no proof that one variant is better in general.

The success_at_k figures describe the k planned trials of each task and never change the
outcome. They keep the first trial, at least one success and all successes apart.
"""
from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import statistics
import sys

REPO = Path(__file__).resolve().parent.parent
AGENT_EVAL_PATH = REPO / '.claude/skills/verified-handoff/scripts/agent_eval.py'

# Reading results must leave no bytecode cache in the source tree.
sys.dont_write_bytecode = True


def _load_agent_eval():
    spec = importlib.util.spec_from_file_location('compare_trials_agent_eval', AGENT_EVAL_PATH)
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve string annotations through sys.modules[cls.__module__].
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


agent_eval = _load_agent_eval()
Invalid = agent_eval.Invalid

MANIFEST_SCHEMA = 'sdlc-trial-comparison/v1'
REPORT_SCHEMA = 'sdlc-trial-comparison-report/v1'
# Run name -> the variant held by each evaluator arm.
RUNS = {
    'claude': {'baseline': 'claude-baseline', 'candidate': 'claude-guided'},
    'codex': {'baseline': 'codex-baseline', 'candidate': 'codex-guided'},
    'coordinated': {'candidate': 'coordinated'},
    'controller': {'candidate': 'controller-assisted'},
}
VARIANTS = {variant: (run, arm) for run, arms in RUNS.items() for arm, variant in arms.items()}
OPTIONAL_RUNS = ('coordinated', 'controller')
COMPARISONS = (
    ('claude-baseline', 'claude-guided'),
    ('codex-baseline', 'codex-guided'),
    ('claude-guided', 'coordinated'),
    ('codex-guided', 'coordinated'),
    ('claude-guided', 'controller-assisted'),
    ('codex-guided', 'controller-assisted'),
    ('coordinated', 'controller-assisted'),
)
OBSERVED_COUNTS = ('input_tokens', 'output_tokens', 'human_interventions')
OBSERVATION_KEYS = ('source', 'trials_observed') + OBSERVED_COUNTS
RESULT_KEYS = ('schema', 'started_at', 'ended_at', 'outcome', 'reasons', 'harness', 'instructions',
               'adapter', 'config', 'source_changes', 'results', 'aggregate', 'regressions',
               'regressions_undetermined', 'limitations')
SHA256_RE = re.compile(r'[0-9a-f]{64}')
SUCCESS_FIGURES = ('first_trial', 'at_least_one', 'all_trials')
REASON_RE = re.compile(r'[A-Za-z0-9:_-]{1,120}')
LIMITATIONS = (
    'Counts describe a few small synthetic tasks from one corpus and carry no statistical claim.',
    'Variant names are declared by the operator. A result records an adapter and cannot prove '
    'which workflow ran behind it.',
    'A matching SHA-256 shows that a file is unchanged since it was pinned. It does not show who '
    'produced it.',
    'Trials from separate runs are paired by task and trial number. Host load, run order and '
    'provider changes between runs are not controlled.',
    'Token and human intervention counts come from the operator and are not checked here.',
    'Cost is what each adapter reported. It is not an invoice.',
    'Success at k describes the k planned trials of one result. It is no estimate of a success rate, '
    'and at least one success does not cancel a failed trial.',
    'Defects found after delivery are outside this evaluation and stay unknown.',
)


class Gap(Exception):
    """Evidence that cannot be used yet, with a fixed reason code."""


# ---------------------------------------------------------------- manifest

def text_field(value, code: str, high: int = 300) -> str:
    agent_eval.require_text(value, code, 1, high)
    if not value.isprintable() or not value.strip():
        raise Invalid(code)
    return value


def is_count(value) -> bool:
    return agent_eval.is_int(value) and value >= 0


def validate_run_entry(name: str, entry) -> dict:
    if not isinstance(entry, dict):
        raise Invalid('manifest-run-schema')
    if set(entry) == {'result', 'sha256'}:
        text_field(entry['result'], 'manifest-result-path', 4096)
        if not isinstance(entry['sha256'], str) or not SHA256_RE.fullmatch(entry['sha256']):
            raise Invalid('manifest-result-sha256')
    elif set(entry) in ({'missing'}, {'not_applicable'}):
        text_field(next(iter(entry.values())), 'manifest-run-reason')
        if 'not_applicable' in entry and name not in OPTIONAL_RUNS:
            raise Invalid('manifest-run-required')
    else:
        raise Invalid('manifest-run-schema')
    return entry


def validate_observation(variant: str, entry, runs: dict) -> None:
    if variant not in VARIANTS:
        raise Invalid('manifest-unknown-variant')
    agent_eval.require_keys(entry, OBSERVATION_KEYS, 'manifest-observation-schema')
    text_field(entry['source'], 'manifest-observation-source')
    if not is_count(entry['trials_observed']) or entry['trials_observed'] == 0:
        raise Invalid('manifest-observation-trials')
    if any(entry[key] is not None and not is_count(entry[key]) for key in OBSERVED_COUNTS):
        raise Invalid('manifest-observation-count')
    if 'result' not in runs[VARIANTS[variant][0]]:
        raise Invalid('manifest-observation-without-result')


def load_manifest(path: Path) -> dict:
    data, digest = agent_eval.read_json_file(path, 'manifest')
    if (not isinstance(data, dict) or data.get('schema') != MANIFEST_SCHEMA
            or not {'schema', 'runs'} <= set(data) <= {'schema', 'runs', 'observations'}):
        raise Invalid('manifest-schema')
    declared, observations = data['runs'], data.get('observations', {})
    if not isinstance(declared, dict) or not isinstance(observations, dict):
        raise Invalid('manifest-schema')
    if not set(declared) <= set(RUNS):
        raise Invalid('manifest-unknown-run')
    runs = {name: validate_run_entry(name, declared.get(name, {'missing': 'not declared in the manifest'}))
            for name in RUNS}
    pins = [entry['sha256'] for entry in runs.values() if 'sha256' in entry]
    if len(set(pins)) != len(pins):
        raise Invalid('manifest-duplicate-result')
    for variant, entry in observations.items():
        validate_observation(variant, entry, runs)
    return {'sha256': digest, 'runs': runs, 'observations': observations}


# ---------------------------------------------------------------- result checks

def ensure(condition: bool, code: str) -> None:
    if not condition:
        raise Invalid(code)


def is_duration(value) -> bool:
    return value is None or (agent_eval.is_finite_number(value) and value >= 0)


def check_passing_row(row: dict) -> None:
    """A PASS needs a clean adapter exit and graded evidence that agrees with it."""
    adapter, behavior = row['adapter'], row['behavior']
    ensure(adapter['launched'] is True and adapter['exit_code'] == 0 and adapter['signal'] is None
           and adapter['timed_out'] is False and adapter['group_empty'] is True
           and adapter['descendants_outlived_deadline'] is False, 'result-row-inconsistent')
    if row['kind'] == 'review':
        ensure(row['review']['false_positives'] == 0 and row['review']['false_negatives'] == 0,
               'result-row-inconsistent')
    else:
        ensure(behavior['total'] > 0 and behavior['passed'] == behavior['total'],
               'result-row-inconsistent')
    ensure(row['kind'] != 'verification' or row['verification'] is not None,
           'result-row-inconsistent')


def check_row(row: dict, task: dict, requested_model) -> None:
    outcome, reasons, checks = row['outcome'], row['reasons'], row['behavior']['checks']
    ensure(outcome in agent_eval.OUTCOMES, 'result-malformed')
    ensure(isinstance(reasons, list)
           and all(isinstance(item, str) and REASON_RE.fullmatch(item) for item in reasons),
           'result-malformed')
    ensure((row['kind'], row['grader']) == (task['kind'], task['grader'])
           and row['requested_model'] == requested_model, 'result-row-inconsistent')
    cost, model = row['cost_usd'], row['observed_model']
    ensure(is_duration(cost) and is_duration(row['trial_duration_seconds']), 'result-malformed')
    ensure(row['adapter'] is None or is_duration(row['adapter']['duration_seconds']), 'result-malformed')
    if model is not None:
        text_field(model, 'result-malformed')
    ensure(row['behavior']['total'] == len(checks)
           and row['behavior']['passed'] == sum(1 for check in checks if check['ok'] is True),
           'result-row-inconsistent')
    ensure((outcome == 'PASS') == (not reasons), 'result-row-inconsistent')
    ensure(outcome == 'FAIL' or not agent_eval.scope_failures(row['scope']), 'result-row-inconsistent')
    ensure((outcome != 'PASS' or not row['unavailable_reasons'])
           and (outcome != 'UNAVAILABLE' or bool(row['unavailable_reasons'])), 'result-row-inconsistent')
    if outcome == 'PASS':
        check_passing_row(row)


def check_trials(data: dict, tasks: dict) -> None:
    """Every planned (arm, task, trial) appears exactly once and each row agrees with itself."""
    config, rows = data['config'], data['results']
    selected, trials = config['tasks'], config['trials']
    ensure(agent_eval.is_int(trials) and 1 <= trials <= agent_eval.MAX_TRIALS
           and agent_eval.is_finite_number(config['timeout_seconds']), 'result-malformed')
    ensure(isinstance(selected, list) and bool(selected) and len(set(selected)) == len(selected)
           and set(selected) <= set(tasks), 'result-malformed')
    ensure(all(agent_eval.is_int(row['trial']) for row in rows), 'result-malformed')
    planned = {(arm, task, trial) for arm in agent_eval.ARMS for task in selected
               for trial in range(1, trials + 1)}
    found = [(row['arm'], row['task'], row['trial']) for row in rows]
    ensure(len(found) == len(planned) and set(found) == planned, 'result-trials-incomplete')
    for row in rows:
        check_row(row, tasks[row['task']], data['adapter']['requested_model'])


def check_totals(data: dict, tasks: dict) -> None:
    """Recompute totals, regressions and the verdict with the evaluator's own functions."""
    rows, config = data['results'], data['config']
    summaries = {arm: agent_eval.arm_summary([row for row in rows if row['arm'] == arm])
                 for arm in agent_eval.ARMS}
    regressions, undetermined = agent_eval.compare_arms(
        rows, [tasks[task] for task in config['tasks']], config['trials'])
    unavailable = any(summaries[arm]['counts']['UNAVAILABLE'] for arm in agent_eval.ARMS)
    candidate_failed = summaries['candidate']['counts']['FAIL'] > 0
    reasons = [f'source-changed:{name}' for name in data['source_changes']]
    reasons += ['unavailable-trials'] if unavailable else []
    reasons += ['candidate-failed-acceptance'] if candidate_failed else []
    reasons += ['regression'] if regressions else []
    failed = candidate_failed or bool(regressions)
    outcome = 'FAIL' if failed else 'INCOMPLETE' if reasons else 'PASS'
    ensure((data['aggregate'], data['regressions'], data['regressions_undetermined'],
            data['reasons'], data['outcome'])
           == (summaries, regressions, undetermined, reasons, outcome), 'result-totals-inconsistent')


def check_harness(harness: dict, corpus_sha: str) -> None:
    current = {'harness': agent_eval.file_sha(agent_eval.SCRIPT_PATH),
               'evidence': agent_eval.file_sha(agent_eval.EVIDENCE_PATH), 'corpus': corpus_sha}
    recorded = {'harness': harness['script_sha256'], 'evidence': harness['evidence_sha256'],
                'corpus': harness['corpus_sha256']}
    digest = hashlib.sha256(json.dumps(recorded, sort_keys=True).encode()).hexdigest()
    ensure(harness['digest'] == digest, 'result-harness-inconsistent')
    stale = sorted(name for name in current if recorded[name] != current[name])
    if stale:
        raise Gap('stale-' + '-'.join(stale))


def check_identity(data: dict) -> None:
    """The names and digests the report prints or uses for matching."""
    adapter = data['adapter']
    for value in (adapter['name'], adapter['version'], data['started_at'],
                  data['harness']['python']['version']):
        text_field(value, 'result-malformed')
    if adapter['requested_model'] is not None:
        text_field(adapter['requested_model'], 'result-malformed')
    digests = [adapter['config_sha256']] + [data['instructions'][arm]['sha256'] for arm in agent_eval.ARMS]
    ensure(all(SHA256_RE.fullmatch(digest) for digest in digests), 'result-malformed')


def load_result(path: Path, pinned: str, tasks: dict, corpus_sha: str) -> dict:
    """A usable result, Gap when evidence is absent or stale, Invalid when it is untrustworthy."""
    digest = agent_eval.file_sha(path)
    if digest is None:
        raise Gap('result-unreadable')
    ensure(digest == pinned, 'result-sha256-mismatch')
    data, parsed_digest = agent_eval.read_json_file(path, 'result')
    ensure(parsed_digest == pinned, 'result-sha256-mismatch')
    ensure(isinstance(data, dict), 'result-malformed')
    if data.get('schema') != agent_eval.RESULT_SCHEMA:
        raise Gap('result-schema-unsupported')
    ensure(set(data) == set(RESULT_KEYS), 'result-malformed')
    try:
        check_harness(data['harness'], corpus_sha)
        check_identity(data)
        check_trials(data, tasks)
        check_totals(data, tasks)
        changes = data['source_changes']
    except (KeyError, TypeError, AttributeError, ValueError) as err:
        raise Invalid('result-malformed') from err
    if changes:
        raise Gap('sources-changed-during-run')
    return data


def load_run(entry: dict, base: Path, tasks: dict, corpus_sha: str) -> dict:
    for key, status in (('missing', 'MISSING'), ('not_applicable', 'NOT_APPLICABLE')):
        if key in entry:
            return {'status': status, 'reason': entry[key], 'data': None}
    try:
        data = load_result(base / entry['result'], entry['sha256'], tasks, corpus_sha)
    except Gap as gap:
        return {'status': 'INCOMPLETE', 'reason': str(gap), 'data': None}
    except Invalid as invalid:
        return {'status': 'REJECTED', 'reason': invalid.code, 'data': None}
    return {'status': 'ACCEPTED', 'reason': None, 'data': data}


# ---------------------------------------------------------------- variants

def spread(values: list) -> dict:
    """Median and range. An empty list is unknown, never zero."""
    if not values:
        return {'trials': 0, 'median': None, 'min': None, 'max': None}
    return {'trials': len(values), 'median': round(statistics.median(values), 3),
            'min': min(values), 'max': max(values)}


def agent_seconds(row: dict):
    """Measured adapter time of a graded trial, or None."""
    if row['outcome'] == 'UNAVAILABLE' or row['adapter'] is None:
        return None
    return row['adapter']['duration_seconds']


def measured_seconds(rows: list[dict]) -> list:
    return [seconds for seconds in map(agent_seconds, rows) if seconds is not None]


def success_group(rows: list[dict]) -> dict:
    """One task's trials in trial order. A figure is known only for a complete group on one model."""
    outcomes = [row['outcome'] for row in sorted(rows, key=lambda row: row['trial'])]
    models = {row['observed_model'] for row in rows} - {None}
    reasons = ['unavailable-trials'] if 'UNAVAILABLE' in outcomes else []
    reasons += ['mixed-observed-models'] if len(models) > 1 else []
    passed = [outcome == 'PASS' for outcome in outcomes]
    figures = (None, None, None) if reasons else (passed[0], any(passed), all(passed))
    return {'status': 'EXCLUDED' if reasons else 'COMPLETE', 'reasons': reasons, 'outcomes': outcomes,
            'observed_models': sorted(models),
            'model_unknown_trials': sum(1 for row in rows if row['observed_model'] is None),
            **dict(zip(SUCCESS_FIGURES, figures))}


def success_groups(data: dict, arm: str) -> dict:
    rows = variant_rows(data, arm)
    return {task: success_group([row for row in rows if row['task'] == task])
            for task in data['config']['tasks']}


def success_totals(groups: list[dict]) -> dict:
    """Tasks that meet each figure. No group at all is unknown, never zero."""
    return {name: sum(group[name] for group in groups) if groups else None for name in SUCCESS_FIGURES}


def variant_success(data: dict, arm: str) -> dict:
    groups = success_groups(data, arm)
    complete = [group for group in groups.values() if group['status'] == 'COMPLETE']
    return {'k': data['config']['trials'], 'tasks': len(groups), 'complete_tasks': len(complete),
            'totals': success_totals(complete), 'by_task': groups}


def operator_counts(entry: dict | None, trials: int) -> dict:
    """Operator counts with their coverage. Counts covering more trials than exist are dropped."""
    unknown = dict.fromkeys(OBSERVED_COUNTS)
    if entry is None:
        return {'coverage': 'unknown', 'source': None, 'trials_observed': None, 'trials': trials, **unknown}
    observed = entry['trials_observed']
    coverage = 'mismatched' if observed > trials else 'partial' if observed < trials else 'complete'
    counts = unknown if coverage == 'mismatched' else {key: entry[key] for key in OBSERVED_COUNTS}
    return {'coverage': coverage, 'source': entry['source'], 'trials_observed': observed,
            'trials': trials, **counts}


def variant_rows(data: dict, arm: str) -> list[dict]:
    return [row for row in data['results'] if row['arm'] == arm]


def summarize_variant(variant: str, run: dict, observation: dict | None) -> dict:
    name, arm = VARIANTS[variant]
    summary = {'run': name, 'evidence': run['status'], 'reason': run['reason'], 'metrics': None}
    data = run['data']
    if data is None:
        return summary
    rows, totals = variant_rows(data, arm), data['aggregate'][arm]
    counts, cost = totals['counts'], totals['cost_usd']
    models = {row['observed_model'] for row in rows}
    all_reported = cost['reported_trials'] == len(rows) and cost['reported_total'] is not None
    seconds = measured_seconds(rows)
    summary['metrics'] = {
        'started_at': data['started_at'],
        'instructions_sha256': data['instructions'][arm]['sha256'],
        'adapter': {key: data['adapter'][key] for key in ('name', 'version', 'config_sha256')},
        'requested_model': data['adapter']['requested_model'],
        'observed_models': sorted(models - {None}),
        'model_unknown_trials': sum(1 for row in rows if row['observed_model'] is None),
        'trials': len(rows),
        'counts': counts,
        'pass_rate': agent_eval.ratio(counts['PASS'], len(rows) - counts['UNAVAILABLE'],
                                      counts['UNAVAILABLE'] == 0),
        'by_task': {task: {'outcomes': dict(Counter(row['outcome'] for row in rows if row['task'] == task)),
                           'agent_seconds': spread(measured_seconds(
                               [row for row in rows if row['task'] == task]))}
                    for task in data['config']['tasks']},
        'success_at_k': variant_success(data, arm),
        'defects': {
            'failure_reasons': dict(sorted(Counter(
                reason for row in rows if row['outcome'] == 'FAIL' for reason in row['reasons']).items())),
            'review': totals['review'], 'found_after_delivery': None},
        'verification': totals['verification'],
        'agent_seconds': {'total': round(sum(seconds), 3) if seconds else None,
                          'measured_trials': len(seconds), 'trials': len(rows)},
        'cost_usd': dict(cost, per_passing_trial=(
            round(cost['reported_total'] / counts['PASS'], 6) if all_reported and counts['PASS'] else None)),
        'operator_reported': operator_counts(observation, len(rows)),
        'execution_efficiency': totals['execution_efficiency'],
    }
    return summary


# ---------------------------------------------------------------- comparisons

def mismatches(left: dict, right: dict, same_run: bool) -> list[str]:
    """Conditions that must match before trials are paired."""
    if same_run:
        found = []
        instructions = left['instructions']
        if instructions['baseline']['sha256'] == instructions['candidate']['sha256']:
            found.append('identical-instructions')
        models = [{row['observed_model'] for row in variant_rows(left, arm)} - {None}
                  for arm in agent_eval.ARMS]
        if all(models) and models[0] != models[1]:
            found.append('different-observed-models')
        return found
    checks = {
        'different-tasks': set(left['config']['tasks']) != set(right['config']['tasks']),
        'different-trial-counts': left['config']['trials'] != right['config']['trials'],
        'different-timeouts': left['config']['timeout_seconds'] != right['config']['timeout_seconds'],
        'different-grader-python': left['harness']['python']['version'] != right['harness']['python']['version'],
        'same-adapter': left['adapter']['config_sha256'] == right['adapter']['config_sha256'],
    }
    return [code for code, is_mismatched in checks.items() if is_mismatched]


def uncontrolled(left: dict, right: dict, same_run: bool) -> list[str]:
    """Known differences beside the variant itself, kept with every cross-run comparison."""
    if same_run:
        return []
    found = ['adapter', 'run-time']
    if left['adapter']['requested_model'] != right['adapter']['requested_model']:
        found.append('requested-model')
    models = [{row['observed_model'] for row in variant_rows(data, 'candidate')} for data in (left, right)]
    if None in models[0] | models[1]:
        found.append('observed-model-unknown')
    elif models[0] != models[1]:
        found.append('observed-model')
    if left['instructions']['candidate']['sha256'] != right['instructions']['candidate']['sha256']:
        found.append('instructions')
    return found


def timing(left: list[dict], right: list[dict]) -> dict:
    """Ranges that overlap, or a single trial, never support a faster or slower reading."""
    values = [measured_seconds(rows) for rows in (left, right)]
    if min(len(item) for item in values) < 2:
        reading = 'unknown-variability'
    elif max(values[1]) < min(values[0]):
        reading = 'right-lower-in-every-trial'
    elif max(values[0]) < min(values[1]):
        reading = 'right-higher-in-every-trial'
    else:
        reading = 'overlapping'
    return {'left': spread(values[0]), 'right': spread(values[1]), 'reading': reading}


def paired_cost(pairs: list[tuple[dict, dict]]) -> dict:
    """Totals over the pairs where both sides reported a cost."""
    priced = [pair for pair in pairs if all(row['cost_usd'] is not None for row in pair)]
    left, right = (agent_eval.arm_summary([pair[side] for pair in priced])['cost_usd']['reported_total']
                   for side in (0, 1))
    return {'left': left, 'right': right, 'pairs_with_cost': len(priced), 'pairs': len(pairs)}


def paired_success(left: dict, right: dict, k: int, same_run: bool) -> dict:
    """Success at k over the tasks whose groups are complete on both sides."""
    by_task, comparable = {}, []
    for task, first in left.items():
        second = right[task]
        reasons = [f'{side}:{reason}' for side, group in (('left', first), ('right', second))
                   for reason in group['reasons']]
        models = first['observed_models'], second['observed_models']
        # Between runs a model difference is already listed as uncontrolled.
        if same_run and not reasons and all(models) and models[0] != models[1]:
            reasons = ['different-observed-models']
        if not reasons:
            comparable.append((first, second))
        by_task[task] = {'status': 'EXCLUDED' if reasons else 'COMPARED', 'reasons': reasons,
                         **{side: None if reasons else {name: group[name] for name in SUCCESS_FIGURES}
                            for side, group in (('left', first), ('right', second))}}
    return {'k': k, 'tasks': len(by_task), 'comparable_tasks': len(comparable),
            'left': success_totals([pair[0] for pair in comparable]),
            'right': success_totals([pair[1] for pair in comparable]), 'by_task': by_task}


def compare(left_name: str, right_name: str, runs: dict) -> dict:
    (left_run, left_arm), (right_run, right_arm) = VARIANTS[left_name], VARIANTS[right_name]
    result = {'left': left_name, 'right': right_name, 'status': None, 'reasons': [], 'uncontrolled': [],
              'pairs': None, 'regressions': None, 'regressions_undetermined': None,
              'agent_seconds': None, 'cost_usd': None, 'success_at_k': None}
    sides = {left_name: runs[left_run], right_name: runs[right_run]}
    absent = [name for name, run in sides.items() if run['status'] == 'NOT_APPLICABLE']
    if absent:
        return dict(result, status='NOT_APPLICABLE', reasons=[f'not-applicable:{name}' for name in absent])
    unusable = [name for name, run in sides.items() if run['data'] is None]
    if unusable:
        return dict(result, status='INCOMPLETE', reasons=[f'no-usable-result:{name}' for name in unusable])
    left, right = runs[left_run]['data'], runs[right_run]['data']
    same_run = left_run == right_run
    found = mismatches(left, right, same_run)
    if found:
        return dict(result, status='MISMATCHED', reasons=found)

    left_rows = {(row['task'], row['trial']): row for row in variant_rows(left, left_arm)}
    right_rows = {(row['task'], row['trial']): row for row in variant_rows(right, right_arm)}
    pairs = [(left_rows[key], right_rows[key]) for key in left_rows]
    graded = [pair for pair in pairs if all(row['outcome'] != 'UNAVAILABLE' for row in pair)]
    outcomes = Counter((first['outcome'], second['outcome']) for first, second in graded)
    excluded = len(pairs) - len(graded)
    relabelled = ([dict(row, arm='baseline') for row in left_rows.values()]
                  + [dict(row, arm='candidate') for row in right_rows.values()])
    tasks = left['config']['tasks']
    regressions, undetermined = agent_eval.compare_arms(
        relabelled, [{'id': task} for task in tasks], left['config']['trials'])
    by_task = {task: [pair for pair in graded if pair[0]['task'] == task] for task in tasks}
    return dict(
        result, status='INCOMPLETE' if excluded else 'COMPARED',
        reasons=['unavailable-trials'] if excluded else [],
        uncontrolled=uncontrolled(left, right, same_run),
        pairs={'planned': len(pairs), 'graded': len(graded), 'excluded_unavailable': excluded,
               'both_pass': outcomes['PASS', 'PASS'], 'both_fail': outcomes['FAIL', 'FAIL'],
               'only_left_passes': outcomes['PASS', 'FAIL'], 'only_right_passes': outcomes['FAIL', 'PASS']},
        regressions=[{'task': item['task'], 'left_passes': item['baseline_passes'],
                      'right_passes': item['candidate_passes'], 'trials': item['trials']}
                     for item in regressions],
        regressions_undetermined=undetermined,
        agent_seconds={task: timing([pair[0] for pair in items], [pair[1] for pair in items])
                       for task, items in by_task.items()},
        cost_usd=paired_cost(graded),
        success_at_k=paired_success(success_groups(left, left_arm), success_groups(right, right_arm),
                                    left['config']['trials'], same_run))


# ---------------------------------------------------------------- report

def verdict(runs: dict, variants: dict, comparisons: list[dict]) -> tuple[str, list[str], list[str]]:
    failures = [f'result-rejected:{name}' for name, run in runs.items() if run['status'] == 'REJECTED']
    gaps = [f'result-{run["status"].lower()}:{name}' for name, run in runs.items()
            if run['status'] in ('MISSING', 'INCOMPLETE')]
    for variant, summary in variants.items():
        metrics = summary['metrics']
        if metrics is None:
            continue
        if metrics['counts']['FAIL'] and not variant.endswith('-baseline'):
            failures.append(f'failed-trials:{variant}')
        if metrics['counts']['UNAVAILABLE']:
            gaps.append(f'unavailable-trials:{variant}')
        if metrics['operator_reported']['coverage'] == 'mismatched':
            gaps.append(f'operator-counts-mismatched:{variant}')
    gaps += [f'comparison-mismatched:{item["left"]}:{item["right"]}' for item in comparisons
             if item['status'] == 'MISMATCHED']
    return 'FAIL' if failures else 'INCOMPLETE' if gaps else 'PASS', failures, gaps


def build_report(manifest_path: Path, corpus_path: Path = agent_eval.DEFAULT_CORPUS) -> dict:
    manifest = load_manifest(manifest_path)
    corpus, corpus_sha = agent_eval.load_corpus(corpus_path)
    tasks = {task['id']: task for task in corpus}
    runs = {name: load_run(entry, manifest_path.parent, tasks, corpus_sha)
            for name, entry in manifest['runs'].items()}
    variants = {variant: summarize_variant(variant, runs[name], manifest['observations'].get(variant))
                for variant, (name, _arm) in VARIANTS.items()}
    comparisons = [compare(left, right, runs) for left, right in COMPARISONS]
    outcome, failures, gaps = verdict(runs, variants, comparisons)
    return {'schema': REPORT_SCHEMA, 'outcome': outcome, 'failures': failures, 'gaps': gaps,
            'manifest_sha256': manifest['sha256'], 'corpus_sha256': corpus_sha,
            'corpus_tasks': len(tasks),
            'results': {name: {'status': run['status'], 'reason': run['reason'],
                               'sha256': manifest['runs'][name].get('sha256')} for name, run in runs.items()},
            'variants': variants, 'comparisons': comparisons, 'limitations': list(LIMITATIONS)}


def shown(value) -> str:
    return 'unknown' if value is None else str(value)


def success_text(success: dict, coverage: str, sides: list[dict]) -> str:
    figures = ', '.join(f'{label} passed ' + ' -> '.join(shown(side[name]) for side in sides)
                        for name, label in zip(SUCCESS_FIGURES, ('first trial', 'at least one', 'all')))
    return f'    k={success["k"]}, {coverage}, {figures}'


def excluded_lines(success: dict) -> list[str]:
    return [f'    excluded from k figures {task} ({", ".join(group["reasons"])})'
            for task, group in success['by_task'].items() if group['status'] == 'EXCLUDED']


def variant_success_lines(success: dict) -> list[str]:
    coverage = f'{success["complete_tasks"]}/{success["tasks"]} tasks complete'
    unknown = [f'    observed model unknown for {task} ({group["model_unknown_trials"]}/{success["k"]} trials)'
               for task, group in success['by_task'].items()
               if group['status'] == 'COMPLETE' and group['model_unknown_trials']]
    return [success_text(success, coverage, [success['totals']]), *excluded_lines(success), *unknown]


def variant_line(variant: str, summary: dict) -> str:
    metrics = summary['metrics']
    if metrics is None:
        return f'  {variant}: {summary["evidence"]} ({summary["reason"]})'
    counts, cost, seconds = metrics['counts'], metrics['cost_usd'], metrics['agent_seconds']
    operator = metrics['operator_reported']
    coverage = (f'{operator["trials_observed"]}/{operator["trials"]} trials'
                if operator['trials_observed'] is not None else 'not recorded')
    return '\n'.join((
        f'  {variant}: {counts["PASS"]} passed, {counts["FAIL"]} failed, '
        f'{counts["UNAVAILABLE"]} unavailable of {metrics["trials"]} trials',
        f'    agent seconds {shown(seconds["total"])} ({seconds["measured_trials"]}/{seconds["trials"]} trials)'
        f', cost USD {shown(cost["reported_total"])} ({cost["reported_trials"]}/{cost["trials"]} trials)',
        f'    operator counts ({coverage}) input tokens {shown(operator["input_tokens"])}, output tokens '
        f'{shown(operator["output_tokens"])}, human interventions {shown(operator["human_interventions"])}',
        *variant_success_lines(metrics['success_at_k'])))


def comparison_line(item: dict) -> str:
    head = f'  {item["left"]} -> {item["right"]}: {item["status"]}'
    if item['reasons']:
        head += f' ({", ".join(item["reasons"])})'
    if item['pairs'] is None:
        return head
    pairs, cost = item['pairs'], item['cost_usd']
    readings = Counter(entry['reading'] for entry in item['agent_seconds'].values())
    lines = [head,
             f'    {pairs["graded"]}/{pairs["planned"]} pairs graded, both pass {pairs["both_pass"]}, '
             f'both fail {pairs["both_fail"]}, only left passes {pairs["only_left_passes"]}, '
             f'only right passes {pairs["only_right_passes"]}',
             '    time by task ' + ', '.join(f'{name} {count}' for name, count in sorted(readings.items())),
             f'    cost USD left {shown(cost["left"])}, right {shown(cost["right"])} '
             f'({cost["pairs_with_cost"]}/{cost["pairs"]} pairs)']
    success = item['success_at_k']
    coverage = f'{success["comparable_tasks"]}/{success["tasks"]} tasks comparable'
    lines += [success_text(success, coverage, [success['left'], success['right']]), *excluded_lines(success)]
    if item['regressions']:
        lines.append('    fewer passes on ' + ', '.join(entry['task'] for entry in item['regressions']))
    if item['uncontrolled']:
        lines.append('    also differs in ' + ', '.join(item['uncontrolled']))
    return '\n'.join(lines)


def render(report: dict) -> str:
    lines = [f'Outcome {report["outcome"]}']
    lines += [f'  failure {code}' for code in report['failures']]
    lines += [f'  gap {code}' for code in report['gaps']]
    lines += [f'Corpus {report["corpus_sha256"]} ({report["corpus_tasks"]} tasks)']
    lines += ['', 'Variants'] + [variant_line(*item) for item in report['variants'].items()]
    lines += ['', 'Comparisons'] + [comparison_line(item) for item in report['comparisons']]
    lines += ['', 'Limits'] + [f'  {text}' for text in report['limitations']]
    return '\n'.join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    parser.add_argument('manifest', help='comparison manifest (JSON)')
    parser.add_argument('--corpus', default=agent_eval.DEFAULT_CORPUS,
                        help='corpus JSON the results were recorded with (default: bundled corpus)')
    parser.add_argument('--json', action='store_true', help='print the full report as JSON')
    args = parser.parse_args(argv)
    try:
        report = build_report(Path(args.manifest).absolute(), Path(args.corpus).absolute())
    except Invalid as invalid:
        print(json.dumps({'outcome': 'usage-error', 'reasons': [invalid.code]}), file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True) if args.json else render(report))
    return {'PASS': 0, 'FAIL': 1}.get(report['outcome'], 3)


if __name__ == '__main__':
    sys.exit(main())
