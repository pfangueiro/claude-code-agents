"""Offline checks of scripts/compare-trials.py.

Results come from the real evaluator driven by its fake local adapter, so the reporter is
checked against the artifact the evaluator really writes. No provider, network, account or
controller is contacted. Altered results are pinned again in the tests that target internal
contradictions, which keeps the digest check from hiding a missing consistency check.
"""
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import re
import tempfile
import unittest

import test_agent_eval as offline

SCRIPT = offline.ROOT / 'scripts/compare-trials.py'
GUIDE = offline.ROOT / 'docs/EFFECTIVENESS.md'
CODE_TASK, REVIEW_TASK = 'feature-clamp', 'review-defective-floor'
TASKS = (CODE_TASK, REVIEW_TASK)
NOT_APPLICABLE = {'not_applicable': 'no adapter for these tasks'}
GOOD = {task: offline.RESPONSES_A[task] for task in TASKS}
WRONG = dict(GOOD, **{CODE_TASK: offline.WRONG_CANDIDATE[CODE_TASK]})
UNAVAILABLE = {'envelope': {'status': 'unavailable', 'observed_model': None, 'cost_usd': None,
                            'response': {}}}


def load_script():
    spec = importlib.util.spec_from_file_location('compare_trials', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


compare_trials = load_script()


def arm_steps(responses, cost=None, model='fake-observed'):
    return offline.steps(responses, cost_usd=cost, observed_model=model)


def evaluate(lab, baseline, candidate, **options):
    options = {'tasks': TASKS, 'trials': 2, **options}
    run = lab.run(offline.build_plan(baseline, candidate), **options)
    if run.result is None:
        raise AssertionError(run.stderr)
    return run.result


def set_seconds(result, arm, values):
    """Give each trial number of one arm a fixed adapter time, so timing checks are stable."""
    for row in result['results']:
        if row['arm'] == arm:
            row['adapter']['duration_seconds'] = values[row['trial'] - 1]


def setUpModule():
    """Run the evaluator once per scenario. Tests share the results and change only copies."""
    lab_case = unittest.TestCase()
    unittest.addModuleCleanup(lab_case.doCleanups)
    lab = offline.Lab(lab_case)
    good = arm_steps(GOOD, cost=0.5)
    CompareCase.claude = evaluate(lab, arm_steps(WRONG, cost=0.25), good)
    CompareCase.codex = evaluate(lab, arm_steps(GOOD), arm_steps(GOOD))
    CompareCase.coordinated = evaluate(lab, good, arm_steps(GOOD, cost=1.0))
    CompareCase.controller = evaluate(lab, good, good)
    CompareCase.failed = evaluate(lab, arm_steps(GOOD), arm_steps(WRONG))
    CompareCase.unavailable = evaluate(lab, arm_steps(GOOD),
                                       dict(arm_steps(GOOD), **{CODE_TASK: UNAVAILABLE}))
    CompareCase.one_trial = evaluate(lab, good, good, trials=1)
    CompareCase.one_task = evaluate(lab, good, good, tasks=(CODE_TASK,))
    passing, failing = good[CODE_TASK], arm_steps(WRONG)[CODE_TASK]
    CompareCase.mixed = evaluate(lab, dict(good, **{CODE_TASK: [failing, passing, passing]}),
                                 dict(good, **{CODE_TASK: [passing, failing, passing]}), trials=3)
    CompareCase.late_pass = evaluate(lab, good, dict(good, **{CODE_TASK: [UNAVAILABLE, passing]}))
    CompareCase.none_graded = evaluate(lab, good, dict.fromkeys(TASKS, UNAVAILABLE))


class CompareCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='compare-trials-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    def save(self, name, result):
        path = self.root / f'{name}.json'
        raw = json.dumps(result, indent=2, sort_keys=True).encode()
        path.write_bytes(raw)
        return {'result': path.name, 'sha256': hashlib.sha256(raw).hexdigest()}

    def six(self, **changes):
        results = {'claude': self.claude, 'codex': self.codex, 'coordinated': self.coordinated,
                   'controller': self.controller, **changes}
        return {name: self.save(name, value) if 'schema' in value else value
                for name, value in results.items() if value is not None}

    def call(self, runs, observations=None, *flags):
        manifest = {'schema': 'sdlc-trial-comparison/v1', 'runs': runs}
        if observations is not None:
            manifest['observations'] = observations
        path = self.root / 'manifest.json'
        path.write_text(json.dumps(manifest), encoding='utf-8')
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = compare_trials.main([str(path), *flags])
        return code, stdout.getvalue(), stderr.getvalue()

    def report(self, runs, observations=None):
        code, stdout, stderr = self.call(runs, observations, '--json')
        self.assertEqual(stderr, '')
        return code, json.loads(stdout)

    def comparison(self, report, left, right):
        return next(item for item in report['comparisons'] if (item['left'], item['right']) == (left, right))

    def assert_rejected(self, result, reason):
        code, report = self.report(self.six(claude=result))
        self.assertEqual((code, report['outcome']), (1, 'FAIL'))
        self.assertEqual(report['results']['claude']['reason'], reason)
        self.assertIsNone(report['variants']['claude-guided']['metrics'])
        self.assertEqual(self.comparison(report, 'claude-baseline', 'claude-guided')['status'], 'INCOMPLETE')

    def assert_usage(self, runs, reason, observations=None):
        code, stdout, stderr = self.call(runs, observations)
        self.assertEqual((code, stdout), (2, ''))
        self.assertEqual(json.loads(stderr), {'outcome': 'usage-error', 'reasons': [reason]})


class CompleteComparison(CompareCase):
    def test_six_variants_report_paired_outcomes_and_denominators(self):
        code, report = self.report(self.six())
        self.assertEqual((code, report['outcome'], report['failures'], report['gaps']), (0, 'PASS', [], []))
        self.assertEqual(set(report['variants']), {
            'claude-baseline', 'claude-guided', 'codex-baseline', 'codex-guided', 'coordinated',
            'controller-assisted'})
        pair = self.comparison(report, 'claude-baseline', 'claude-guided')
        self.assertEqual(pair['pairs'], {
            'planned': 4, 'graded': 4, 'excluded_unavailable': 0, 'both_pass': 2, 'both_fail': 0,
            'only_left_passes': 0, 'only_right_passes': 2})
        self.assertEqual(pair['cost_usd'], {'left': 1.0, 'right': 2.0, 'pairs_with_cost': 4, 'pairs': 4})
        self.assertEqual({item['status'] for item in report['comparisons']}, {'COMPARED'})
        baseline = report['variants']['claude-baseline']['metrics']
        self.assertEqual(baseline['pass_rate'], {'value': 0.5, 'numerator': 2, 'denominator': 4})
        self.assertEqual(baseline['defects']['failure_reasons'], {'behavior-mismatch': 2})
        self.assertEqual(baseline['cost_usd']['per_passing_trial'], 0.5)

    def test_cross_run_comparison_names_uncontrolled_differences(self):
        changed = copy.deepcopy(self.coordinated)
        changed['adapter']['requested_model'] = 'other-model'
        for row in changed['results']:
            row.update(requested_model='other-model', observed_model='other-observed')
        changed['instructions']['candidate']['sha256'] = 'a' * 64
        _, report = self.report(self.six(coordinated=changed))
        self.assertEqual(self.comparison(report, 'claude-guided', 'coordinated')['uncontrolled'],
                         ['adapter', 'run-time', 'requested-model', 'observed-model', 'instructions'])
        self.assertEqual(self.comparison(report, 'claude-baseline', 'claude-guided')['uncontrolled'], [])

    def test_unreported_metrics_stay_unknown(self):
        _, report = self.report(self.six())
        metrics = report['variants']['codex-guided']['metrics']
        self.assertIsNone(metrics['cost_usd']['reported_total'])
        self.assertEqual(metrics['cost_usd']['reported_trials'], 0)
        self.assertIsNone(metrics['cost_usd']['per_passing_trial'])
        self.assertIsNone(metrics['defects']['found_after_delivery'])
        self.assertIsNone(metrics['execution_efficiency']['tool_executions'])
        for key in ('input_tokens', 'output_tokens', 'human_interventions'):
            self.assertIsNone(metrics['operator_reported'][key], key)
        cost = self.comparison(report, 'codex-guided', 'coordinated')['cost_usd']
        self.assertEqual(cost, {'left': None, 'right': None, 'pairs_with_cost': 0, 'pairs': 4})

    def test_partial_cost_has_no_cost_per_pass(self):
        partial = copy.deepcopy(self.claude)
        row = next(row for row in partial['results'] if row['arm'] == 'candidate')
        row['cost_usd'] = None
        partial['aggregate']['candidate']['cost_usd'].update(reported_total=1.5, reported_trials=3)
        _, report = self.report(self.six(claude=partial))
        cost = report['variants']['claude-guided']['metrics']['cost_usd']
        self.assertEqual((cost['reported_total'], cost['reported_trials'], cost['trials']), (1.5, 3, 4))
        self.assertIsNone(cost['per_passing_trial'])

    def test_time_reading_respects_trial_variability(self):
        for values, reading in (((1.0, 2.0), 'right-lower-in-every-trial'), ((3.5, 9.0), 'overlapping'),
                                ((6.0, 9.0), 'right-higher-in-every-trial')):
            with self.subTest(reading=reading):
                timed = copy.deepcopy(self.claude)
                set_seconds(timed, 'baseline', (3.0, 5.0))
                set_seconds(timed, 'candidate', values)
                _, report = self.report(self.six(claude=timed))
                times = self.comparison(report, 'claude-baseline', 'claude-guided')['agent_seconds']
                self.assertEqual(times[CODE_TASK]['reading'], reading)
                self.assertEqual(times[CODE_TASK]['left'],
                                 {'trials': 2, 'median': 4.0, 'min': 3.0, 'max': 5.0})

    def test_single_trial_has_unknown_variability(self):
        timed = copy.deepcopy(self.one_trial)
        set_seconds(timed, 'baseline', (9.0,))
        set_seconds(timed, 'candidate', (1.0,))
        _, report = self.report(self.six(claude=timed))
        times = self.comparison(report, 'claude-baseline', 'claude-guided')['agent_seconds']
        self.assertEqual(times[CODE_TASK]['reading'], 'unknown-variability')

    def test_operator_counts_keep_source_and_coverage(self):
        entry = {'source': 'private wrapper log', 'trials_observed': 4, 'input_tokens': 900,
                 'output_tokens': None, 'human_interventions': 0}
        for observed, coverage, tokens, code in ((4, 'complete', 900, 0), (3, 'partial', 900, 0),
                                                 (5, 'mismatched', None, 3)):
            with self.subTest(coverage=coverage):
                got, report = self.report(self.six(), {'claude-guided': dict(entry, trials_observed=observed)})
                counts = report['variants']['claude-guided']['metrics']['operator_reported']
                self.assertEqual((got, counts['coverage'], counts['input_tokens'], counts['output_tokens']),
                                 (code, coverage, tokens, None))

    def test_text_report_states_unknowns_and_omits_paths(self):
        code, text, _ = self.call(self.six(controller=NOT_APPLICABLE))
        self.assertEqual(code, 0)
        self.assertIn('claude-guided: 4 passed, 0 failed, 0 unavailable of 4 trials', text)
        self.assertIn('input tokens unknown', text)
        self.assertIn('controller-assisted: NOT_APPLICABLE (no adapter for these tasks)', text)
        _, full, _ = self.call(self.six(), None, '--json')
        for private in (str(self.root), str(offline.ROOT), 'agent-eval-lab-'):
            self.assertNotIn(private, text + full)


class IncompleteEvidence(CompareCase):
    def test_missing_and_undeclared_runs_are_listed(self):
        code, report = self.report(self.six(codex={'missing': 'not started'}, coordinated=None,
                                            controller=NOT_APPLICABLE))
        self.assertEqual((code, report['outcome']), (3, 'INCOMPLETE'))
        self.assertEqual(report['gaps'], ['result-missing:codex', 'result-missing:coordinated'])
        self.assertEqual(report['variants']['coordinated']['reason'], 'not declared in the manifest')
        self.assertEqual(self.comparison(report, 'claude-baseline', 'claude-guided')['status'], 'COMPARED')
        self.assertEqual(self.comparison(report, 'coordinated', 'controller-assisted')['status'],
                         'NOT_APPLICABLE')

    def test_unavailable_trials_are_excluded_from_pairs_and_counted(self):
        code, report = self.report(self.six(claude=self.unavailable))
        self.assertEqual((code, report['gaps']), (3, ['unavailable-trials:claude-guided']))
        pair = self.comparison(report, 'claude-baseline', 'claude-guided')
        self.assertEqual((pair['status'], pair['pairs']['graded'], pair['pairs']['excluded_unavailable']),
                         ('INCOMPLETE', 2, 2))
        self.assertEqual(pair['regressions_undetermined'], [CODE_TASK])
        rate = report['variants']['claude-guided']['metrics']['pass_rate']
        self.assertEqual(rate, {'value': None, 'numerator': 2, 'denominator': 2})

    def test_stale_harness_or_corpus_is_not_compared(self):
        for field, name in (('script_sha256', 'harness'), ('evidence_sha256', 'evidence'),
                            ('corpus_sha256', 'corpus')):
            with self.subTest(name=name):
                stale = copy.deepcopy(self.claude)
                harness = stale['harness']
                harness[field] = 'b' * 64
                recorded = {'harness': harness['script_sha256'], 'evidence': harness['evidence_sha256'],
                            'corpus': harness['corpus_sha256']}
                harness['digest'] = hashlib.sha256(json.dumps(recorded, sort_keys=True).encode()).hexdigest()
                code, report = self.report(self.six(claude=stale))
                self.assertEqual((code, report['results']['claude']['reason']), (3, f'stale-{name}'))

    def test_source_drift_old_schema_and_absent_file_are_gaps(self):
        drifted = copy.deepcopy(self.codex)
        drifted.update(source_changes=['adapter'], reasons=['source-changed:adapter'], outcome='INCOMPLETE')
        old = dict(copy.deepcopy(self.codex), schema='verified-handoff/agent-eval-result/v1')
        absent = {'result': 'absent.json', 'sha256': 'c' * 64}
        for value, reason in ((drifted, 'sources-changed-during-run'), (old, 'result-schema-unsupported'),
                              (absent, 'result-unreadable')):
            with self.subTest(reason=reason):
                code, report = self.report(self.six(codex=value))
                self.assertEqual((code, report['results']['codex']['reason']), (3, reason))

    def test_unmatched_runs_are_not_paired(self):
        slower = copy.deepcopy(self.coordinated)
        slower['config']['timeout_seconds'] = 60.0
        other_python = copy.deepcopy(self.coordinated)
        other_python['harness']['python']['version'] = '0.0.0'
        same_adapter = copy.deepcopy(self.coordinated)
        same_adapter['adapter']['config_sha256'] = self.claude['adapter']['config_sha256']
        for value, reason in ((self.one_trial, 'different-trial-counts'), (self.one_task, 'different-tasks'),
                              (slower, 'different-timeouts'), (other_python, 'different-grader-python'),
                              (same_adapter, 'same-adapter')):
            with self.subTest(reason=reason):
                code, report = self.report(self.six(coordinated=value))
                item = self.comparison(report, 'claude-guided', 'coordinated')
                self.assertEqual((code, item['status'], item['reasons'], item['pairs']),
                                 (3, 'MISMATCHED', [reason], None))

    def test_arms_need_different_instructions_and_the_same_observed_model(self):
        same = copy.deepcopy(self.claude)
        same['instructions']['candidate']['sha256'] = same['instructions']['baseline']['sha256']
        switched = copy.deepcopy(self.claude)
        for row in switched['results']:
            if row['arm'] == 'candidate':
                row['observed_model'] = 'other-observed'
        for value, reason in ((same, 'identical-instructions'), (switched, 'different-observed-models')):
            with self.subTest(reason=reason):
                code, report = self.report(self.six(claude=value))
                item = self.comparison(report, 'claude-baseline', 'claude-guided')
                self.assertEqual((code, item['status'], item['reasons']), (3, 'MISMATCHED', [reason]))


class FailedEvidence(CompareCase):
    def test_failed_trials_fail_and_gaps_stay_listed(self):
        code, report = self.report(self.six(claude=self.failed, codex={'missing': 'not started'}))
        self.assertEqual((code, report['failures'], report['gaps']),
                         (1, ['failed-trials:claude-guided'], ['result-missing:codex']))
        pair = self.comparison(report, 'claude-baseline', 'claude-guided')
        self.assertEqual(pair['regressions'],
                         [{'task': CODE_TASK, 'left_passes': 2, 'right_passes': 0, 'trials': 2}])
        self.assertEqual(pair['pairs']['only_left_passes'], 2)

    def test_changed_bytes_do_not_match_the_pin(self):
        runs = self.six()
        path = self.root / runs['claude']['result']
        path.write_bytes(path.read_bytes() + b'\n')
        code, report = self.report(runs)
        self.assertEqual((code, report['results']['claude']['reason']), (1, 'result-sha256-mismatch'))

    def test_repinned_verdict_and_totals_changes_are_rejected(self):
        verdict = dict(copy.deepcopy(self.failed), outcome='PASS', reasons=[])
        self.assert_rejected(verdict, 'result-totals-inconsistent')
        totals = copy.deepcopy(self.failed)
        totals['aggregate']['candidate']['counts'].update(PASS=4, FAIL=0)
        self.assert_rejected(totals, 'result-totals-inconsistent')

    def test_repinned_failure_relabelled_as_pass_is_rejected(self):
        forged = copy.deepcopy(self.failed)
        for row in forged['results']:
            row.update(outcome='PASS', reasons=[])
        forged.update(outcome='PASS', reasons=[], regressions=[])
        forged['aggregate']['candidate']['counts'].update(PASS=4, FAIL=0)
        self.assert_rejected(forged, 'result-row-inconsistent')

    def test_dropped_duplicated_and_malformed_rows_are_rejected(self):
        dropped = copy.deepcopy(self.claude)
        dropped['results'].pop()
        self.assert_rejected(dropped, 'result-trials-incomplete')
        repeated = copy.deepcopy(self.claude)
        repeated['results'][-1] = copy.deepcopy(repeated['results'][0])
        self.assert_rejected(repeated, 'result-trials-incomplete')
        for field, value in (('cost_usd', -1), ('outcome', 'GREAT'), ('behavior', None)):
            with self.subTest(field=field):
                malformed = copy.deepcopy(self.claude)
                malformed['results'][0][field] = value
                self.assert_rejected(malformed, 'result-malformed')

    def test_edited_harness_identity_is_rejected(self):
        edited = copy.deepcopy(self.claude)
        edited['harness']['corpus_sha256'] = 'd' * 64
        self.assert_rejected(edited, 'result-harness-inconsistent')


class SuccessAtK(CompareCase):
    """First trial, at least one success and all successes stay separate figures for one task."""

    UNKNOWN = {'first_trial': None, 'at_least_one': None, 'all_trials': None}

    def success(self, report, variant):
        return report['variants'][variant]['metrics']['success_at_k']

    def figures(self, group):
        return {name: group[name] for name in self.UNKNOWN}

    def test_mixed_outcomes_keep_the_three_figures_apart(self):
        code, report = self.report(self.six(claude=self.mixed))
        baseline, guided = (self.success(report, name) for name in ('claude-baseline', 'claude-guided'))
        self.assertEqual(baseline['by_task'][CODE_TASK], {
            'status': 'COMPLETE', 'reasons': [], 'outcomes': ['FAIL', 'PASS', 'PASS'],
            'observed_models': ['fake-observed'], 'model_unknown_trials': 0,
            'first_trial': False, 'at_least_one': True, 'all_trials': False})
        self.assertEqual(self.figures(guided['by_task'][CODE_TASK]),
                         {'first_trial': True, 'at_least_one': True, 'all_trials': False})
        self.assertEqual((baseline['k'], baseline['tasks'], baseline['complete_tasks']), (3, 2, 2))
        self.assertEqual(baseline['totals'], {'first_trial': 1, 'at_least_one': 2, 'all_trials': 1})
        pair = self.comparison(report, 'claude-baseline', 'claude-guided')['success_at_k']
        self.assertEqual((pair['k'], pair['tasks'], pair['comparable_tasks']), (3, 2, 2))
        self.assertEqual(pair['left'], {'first_trial': 1, 'at_least_one': 2, 'all_trials': 1})
        self.assertEqual(pair['right'], {'first_trial': 2, 'at_least_one': 2, 'all_trials': 1})
        # A later success never hides the failed guided trial.
        self.assertEqual((code, report['failures']), (1, ['failed-trials:claude-guided']))

    def test_no_success_and_every_success_are_the_negative_and_positive_controls(self):
        _, report = self.report(self.six(claude=self.failed))
        guided = self.success(report, 'claude-guided')['by_task']
        self.assertEqual(self.figures(guided[CODE_TASK]), dict.fromkeys(self.UNKNOWN, False))
        self.assertEqual(self.figures(guided[REVIEW_TASK]), dict.fromkeys(self.UNKNOWN, True))

    def test_first_trial_follows_the_trial_number_and_not_the_file_order(self):
        reordered = copy.deepcopy(self.mixed)
        reordered['results'].reverse()
        _, report = self.report(self.six(claude=reordered))
        self.assertEqual(self.success(report, 'claude-baseline')['by_task'][CODE_TASK]['outcomes'],
                         ['FAIL', 'PASS', 'PASS'])
        self.assertIs(self.success(report, 'claude-baseline')['by_task'][CODE_TASK]['first_trial'], False)

    def test_later_success_never_replaces_an_unavailable_first_trial(self):
        code, report = self.report(self.six(claude=self.late_pass))
        self.assertEqual((code, report['gaps']), (3, ['unavailable-trials:claude-guided']))
        guided = self.success(report, 'claude-guided')
        group = guided['by_task'][CODE_TASK]
        self.assertEqual((group['status'], group['reasons'], group['outcomes']),
                         ('EXCLUDED', ['unavailable-trials'], ['UNAVAILABLE', 'PASS']))
        self.assertEqual(self.figures(group), self.UNKNOWN)
        self.assertEqual((guided['tasks'], guided['complete_tasks']), (2, 1))
        pair = self.comparison(report, 'claude-baseline', 'claude-guided')['success_at_k']
        self.assertEqual(pair['by_task'][CODE_TASK], {
            'status': 'EXCLUDED', 'reasons': ['right:unavailable-trials'], 'left': None, 'right': None})
        # The complete baseline group is left out too, so both totals cover the same tasks.
        self.assertEqual((pair['comparable_tasks'], pair['left'], pair['right']),
                         (1, dict.fromkeys(self.UNKNOWN, 1), dict.fromkeys(self.UNKNOWN, 1)))

    def test_no_complete_group_is_unknown_and_not_zero(self):
        _, report = self.report(self.six(claude=self.none_graded))
        guided = self.success(report, 'claude-guided')
        self.assertEqual((guided['complete_tasks'], guided['totals']), (0, self.UNKNOWN))
        pair = self.comparison(report, 'claude-baseline', 'claude-guided')['success_at_k']
        self.assertEqual((pair['comparable_tasks'], pair['left'], pair['right']), (0, self.UNKNOWN, self.UNKNOWN))

    def test_trials_answered_by_different_models_are_not_one_group(self):
        switched = copy.deepcopy(self.claude)
        for row in switched['results']:
            if row['trial'] == 2 and row['task'] == CODE_TASK:
                row['observed_model'] = 'other-observed'
        code, report = self.report(self.six(claude=switched))
        group = self.success(report, 'claude-guided')['by_task'][CODE_TASK]
        self.assertEqual((group['status'], group['reasons']), ('EXCLUDED', ['mixed-observed-models']))
        self.assertEqual(self.figures(group), self.UNKNOWN)
        self.assertEqual((code, report['gaps']), (0, []))

    def test_models_swapped_between_tasks_are_not_compared(self):
        # Each arm saw the same two models overall, so only a check per task finds the swap.
        swapped = copy.deepcopy(self.claude)
        for row in swapped['results']:
            if (row['arm'] == 'candidate') == (row['task'] == CODE_TASK):
                row['observed_model'] = 'other-observed'
        _, report = self.report(self.six(claude=swapped))
        pair = self.comparison(report, 'claude-baseline', 'claude-guided')
        self.assertEqual(pair['status'], 'COMPARED')
        self.assertEqual(pair['success_at_k']['comparable_tasks'], 0)
        self.assertEqual({tuple(item['reasons']) for item in pair['success_at_k']['by_task'].values()},
                         {('different-observed-models',)})

    def test_unknown_model_is_counted_and_not_guessed(self):
        unknown = copy.deepcopy(self.claude)
        next(row for row in unknown['results'] if row['arm'] == 'candidate'
             and row['task'] == CODE_TASK)['observed_model'] = None
        _, report = self.report(self.six(claude=unknown))
        group = self.success(report, 'claude-guided')['by_task'][CODE_TASK]
        self.assertEqual((group['status'], group['model_unknown_trials']), ('COMPLETE', 1))
        _, text, _ = self.call(self.six(claude=unknown))
        self.assertIn(f'observed model unknown for {CODE_TASK} (1/2 trials)', text)

    def test_different_k_and_absent_results_have_no_comparison_figures(self):
        _, report = self.report(self.six(codex={'missing': 'not started'}, coordinated=self.one_trial))
        self.assertEqual(self.success(report, 'coordinated')['k'], 1)
        for left, status in (('claude-guided', 'MISMATCHED'), ('codex-guided', 'INCOMPLETE')):
            item = self.comparison(report, left, 'coordinated')
            self.assertEqual((item['status'], item['success_at_k']), (status, None))
        self.assertIsNone(report['variants']['codex-guided']['metrics'])

    def test_earlier_fields_keep_their_shape(self):
        _, report = self.report(self.six(claude=self.mixed))
        self.assertEqual(report['schema'], 'sdlc-trial-comparison-report/v1')
        metrics = report['variants']['claude-guided']['metrics']
        self.assertEqual(set(metrics['by_task'][CODE_TASK]), {'outcomes', 'agent_seconds'})
        self.assertEqual(metrics['by_task'][CODE_TASK]['outcomes'], {'PASS': 2, 'FAIL': 1})
        self.assertEqual(metrics['pass_rate'], {'value': 0.833333, 'numerator': 5, 'denominator': 6})

    def test_text_report_names_k_and_every_excluded_task(self):
        _, text, _ = self.call(self.six(claude=self.mixed))
        self.assertIn('k=3, 2/2 tasks complete, first trial passed 1, at least one passed 2, all passed 1', text)
        self.assertIn('k=3, 2/2 tasks comparable, first trial passed 1 -> 2, at least one passed 2 -> 2, '
                      'all passed 1 -> 1', text)
        _, text, _ = self.call(self.six(claude=self.none_graded))
        self.assertIn('k=2, 0/2 tasks complete, first trial passed unknown', text)
        self.assertIn(f'excluded from k figures {CODE_TASK} (unavailable-trials)', text)
        self.assertIn(f'excluded from k figures {REVIEW_TASK} (right:unavailable-trials)', text)


class ManifestInputs(CompareCase):
    def test_invalid_manifests_compare_nothing(self):
        runs = self.six()
        self.assert_usage(dict(runs, codex=runs['claude']), 'manifest-duplicate-result')
        self.assert_usage(dict(runs, codex=NOT_APPLICABLE), 'manifest-run-required')
        self.assert_usage(dict(runs, gemini={'missing': 'x'}), 'manifest-unknown-run')
        self.assert_usage(dict(runs, claude={'result': 'claude.json'}), 'manifest-run-schema')
        self.assert_usage(dict(runs, claude={'result': 'claude.json', 'sha256': 'abc'}),
                          'manifest-result-sha256')
        self.assert_usage(dict(runs, controller={'missing': 'line\nbreak'}), 'manifest-run-reason')

    def test_invalid_observations_compare_nothing(self):
        entry = {'source': 'log', 'trials_observed': 4, 'input_tokens': 1, 'output_tokens': 1,
                 'human_interventions': 0}
        runs = self.six(codex={'missing': 'not started'})
        for observations, reason in (
                ({'claude-guided': dict(entry, input_tokens=-1)}, 'manifest-observation-count'),
                ({'claude-guided': dict(entry, input_tokens=True)}, 'manifest-observation-count'),
                ({'claude-guided': dict(entry, trials_observed=0)}, 'manifest-observation-trials'),
                ({'claude-guided': dict(entry, saved_work=9)}, 'manifest-observation-schema'),
                ({'codex-guided': entry}, 'manifest-observation-without-result'),
                ({'unknown': entry}, 'manifest-unknown-variant')):
            with self.subTest(reason=reason, observations=observations):
                self.assert_usage(runs, reason, observations)


class GuideExamples(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='compare-trials-guide-')
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.text = GUIDE.read_text(encoding='utf-8')
        self.adapter, self.manifest = re.findall(r'```json\n(.*?)```', self.text, re.S)

    def test_manifest_example_is_valid(self):
        path = self.root / 'manifest.json'
        path.write_text(self.manifest, encoding='utf-8')
        self.assertEqual(set(compare_trials.load_manifest(path)['runs']), set(compare_trials.RUNS))

    def test_preflight_example_runs_without_a_provider(self):
        files = offline.write_lab_files(self.root / 'lab', {})
        files['adapter'].write_text(self.adapter, encoding='utf-8')
        run = offline.evaluate(files, tasks=(CODE_TASK,))
        self.assertEqual((run.code, run.result['outcome']), (3, 'INCOMPLETE'))
        self.assertEqual(run.result['results'][0]['reasons'], ['adapter-reported-unavailable'])

    def test_local_links_resolve(self):
        links = re.findall(r'\]\(([^)#]+)\)', self.text)
        self.assertTrue(links)
        for link in links:
            self.assertTrue((GUIDE.parent / link).is_file(), link)


if __name__ == '__main__':
    unittest.main()
