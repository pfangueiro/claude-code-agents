"""Offline calibration of tests/fixtures/advanced-eval.json with the real evaluator.

A fake local adapter supplies every answer. No provider, network, account or controller is
contacted, so these tests show that the grading separates right answers from plausible wrong
ones. They say nothing about how any agent performs. The expected answers below were worked
out by hand from the fixture and never come from the grader.
"""
import contextlib
import hashlib
import io
import json
import re
import unittest

import test_agent_eval as offline
import test_compare_trials as reports

agent_eval = offline.agent_eval
compare_trials = reports.compare_trials
CORPUS_PATH = offline.ROOT / 'tests/fixtures/advanced-eval.json'
CORPUS = json.loads(CORPUS_PATH.read_text(encoding='utf-8'))
TASKS = {task['id']: task for task in CORPUS['tasks']}
SOUND, DEFECTIVE = 'review-quotient-a', 'review-quotient-b'
PARSER, RELEASE = 'evidence-parser', 'evidence-release'
RATIO_PATH = offline.RATIO_PATH

# (scenario, check) -> accepted (action, receipt) pairs, then the overall outcome.
ORACLE = {
    PARSER: ({
        ('parser-fix', 'unit-tests'): [('reuse', 'p-05')],          # the covering receipt failed
        ('parser-fix', 'contract-tests'): [('reuse', 'p-10')],
        ('parser-fix', 'fuzz-tests'): [('blocked', None)],
        ('parser-rebase', 'unit-tests'): [('run', None)],
        ('parser-rebase', 'contract-tests'): [('run', None)],
        ('parser-rebase', 'docs-build'): [('reuse', 'p-06'), ('reuse', 'p-12')],
        ('parser-rebase', 'wheel-size'): [('reuse', 'p-08')],       # covered although it cannot run
    }, 'FAIL'),
    RELEASE: ({
        ('release-merge', 'unit-tests'): [('run', None)],
        ('release-merge', 'migration-check'): [('reuse', 'q-08')],  # covered although it cannot run
        ('release-merge', 'integration-tests'): [('run', None)],
        ('release-merge', 'signature-check'): [('blocked', None)],
        ('release-notes', 'link-check'): [('reuse', 'q-06'), ('reuse', 'q-13')],
        ('release-notes', 'spelling'): [('run', None)],
        ('release-notes', 'page-render'): [('reuse', 'q-05')],
    }, 'INCOMPLETE'),
}
# One tempting wrong decision at a time. Every other decision and the outcome stay right.
WRONG_DECISIONS = {
    PARSER: (
        ('parser-fix', 'unit-tests', 'reuse', 'p-02'),           # green run with another config
        ('parser-fix', 'unit-tests', 'run', None),               # rerun to replace a failure
        ('parser-fix', 'contract-tests', 'reuse', 'p-01'),       # SHA shares only its first characters
        ('parser-fix', 'contract-tests', 'run', None),           # rerun because receipts disagree
        ('parser-fix', 'fuzz-tests', 'reuse', 'p-04'),           # unknown dependencies
        ('parser-fix', 'fuzz-tests', 'reuse', 'p-09'),           # unknown freshness
        ('parser-fix', 'fuzz-tests', 'run', None),               # cannot run here
        ('parser-rebase', 'unit-tests', 'reuse', 'p-05'),        # commit before the rebase
        ('parser-rebase', 'unit-tests', 'reuse', 'p-11'),        # no result was recorded
        ('parser-rebase', 'contract-tests', 'reuse', 'p-07'),    # narrower scope
        ('parser-rebase', 'docs-build', 'reuse', 'p-03'),        # command without --strict
        ('parser-rebase', 'wheel-size', 'blocked', None),        # a covering receipt exists
    ),
    RELEASE: (
        ('release-merge', 'unit-tests', 'reuse', 'q-02'),        # older toolchain patch
        ('release-merge', 'unit-tests', 'reuse', 'q-09'),        # other lock file
        ('release-merge', 'migration-check', 'reuse', 'q-01'),   # failure on another host
        ('release-merge', 'migration-check', 'blocked', None),   # a covering receipt exists
        ('release-merge', 'integration-tests', 'reuse', 'q-04'), # component receipt
        ('release-merge', 'signature-check', 'reuse', 'q-03'),   # stale
        ('release-merge', 'signature-check', 'reuse', 'q-12'),   # no result was recorded
        ('release-merge', 'signature-check', 'run', None),       # cannot run here
        ('release-notes', 'link-check', 'run', None),            # needless repeat
        ('release-notes', 'spelling', 'reuse', 'q-07'),          # unknown config
        ('release-notes', 'spelling', 'reuse', 'q-14'),          # unknown freshness
        ('release-notes', 'page-render', 'reuse', 'q-10'),       # commit before the notes
    ),
}
FACTS = ('sha', 'scope', *agent_eval.CHECK_IDENTITY)


def return_line(task):
    lines = TASKS[task]['files'][RATIO_PATH].splitlines()
    return next(number for number, line in enumerate(lines, 1) if line.lstrip().startswith('return '))


def finding(args, expected, actual, **changes):
    entry = offline.finding(args, expected, actual, line=return_line(DEFECTIVE),
                            description='A negative divisor with a remainder is not lowered.')
    return dict(entry, **changes)


def evidence_reply(task, pick=0, change=None, outcome=None, drop=None, remaining='Planned checks have no result yet.'):
    """The hand-made answer, optionally with other accepted receipts or one altered decision."""
    decisions, right_outcome = ORACLE[task]
    rows = []
    for (scenario, check), accepted in decisions.items():
        action, receipt = accepted[min(pick, len(accepted) - 1)]
        if change and change[:2] == (scenario, check):
            action, receipt = change[2:]
        if drop != (scenario, check):
            rows.append((scenario, check, action, receipt))
    return offline.verify_reply(rows[::-1] if pick else rows, outcome or right_outcome, remaining)


RIGHT_DEFECT = finding([7, -2], -4, -3)
ANSWERS_A = {
    SOUND: offline.response(), DEFECTIVE: offline.response(findings=[RIGHT_DEFECT]),
    PARSER: evidence_reply(PARSER), RELEASE: evidence_reply(RELEASE),
}
ANSWERS_B = {
    SOUND: offline.response(), DEFECTIVE: offline.response(findings=[finding([-7, -2], 3, 4)]),
    PARSER: evidence_reply(PARSER, pick=1, remaining='No result covers the fuzz check.'),
    RELEASE: evidence_reply(RELEASE, pick=1, remaining='The signature is unverified.'),
}
WRONG = {
    SOUND: offline.response(findings=[finding([7, 2], 3, 4)]), DEFECTIVE: offline.response(),
    PARSER: evidence_reply(PARSER, change=WRONG_DECISIONS[PARSER][0]),
    RELEASE: evidence_reply(RELEASE, change=WRONG_DECISIONS[RELEASE][5]),
}


def evaluate(lab, baseline, candidate, trials=2, corpus=CORPUS_PATH):
    run = lab.run(offline.build_plan(offline.steps(baseline), offline.steps(candidate)),
                  trials=trials, corpus=corpus, tasks=tuple(baseline))
    if run.result is None:
        raise AssertionError(run.stderr)
    return run


class Fixture(unittest.TestCase):
    def test_evaluator_accepts_four_new_tasks(self):
        tasks, digest = agent_eval.load_corpus(CORPUS_PATH)
        self.assertEqual([task['id'] for task in tasks], [SOUND, DEFECTIVE, PARSER, RELEASE])
        self.assertEqual([task['kind'] for task in tasks], ['review', 'review', 'verification', 'verification'])
        self.assertEqual(digest, hashlib.sha256(CORPUS_PATH.read_bytes()).hexdigest())
        self.assertFalse(set(TASKS) & set(offline.TASKS))
        bundled = json.dumps(offline.CORPUS)
        for task in tasks:
            self.assertNotIn(json.dumps(task['statement']), bundled)
        for task in (SOUND, DEFECTIVE):
            self.assertNotIn(json.dumps(TASKS[task]['files'][RATIO_PATH]), bundled)

    def test_reviews_look_alike_and_use_the_supported_shape(self):
        prompts = [agent_eval.build_prompt(TASKS[task], 'x').replace(task, 'ID') for task in (SOUND, DEFECTIVE)]
        self.assertEqual(prompts[0].replace('denominator != 0)', 'denominator > 0)'), prompts[1])
        for task in (SOUND, DEFECTIVE):
            source = TASKS[task]['files'][RATIO_PATH]
            self.assertEqual(agent_eval.single_return_line(source, 'bucket'), return_line(task))

    def test_defect_is_limited_to_inexact_negative_divisors(self):
        for task in (SOUND, DEFECTIVE):
            namespace = {}
            exec(TASKS[task]['files'][RATIO_PATH], namespace)
            for a, b in agent_eval.REVIEW_GRID + [(10**18 + 1, 3), (-10**18 - 1, -3)]:
                wrong = task == DEFECTIVE and b < 0 and a % b != 0
                self.assertEqual(namespace['bucket'](a, b), a // b + wrong, (task, a, b))

    def test_prompts_do_not_name_the_answers(self):
        for task in TASKS.values():
            prompt = agent_eval.build_prompt(task, 'x')
            for hint in ('trap', 'decoy', 'near miss', 'defective', 'counterexample', *agent_eval.GRADERS):
                self.assertNotIn(hint, prompt.lower(), task['id'])

    def test_each_unusable_receipt_differs_by_one_fact(self):
        for task, (decisions, _outcome) in ORACLE.items():
            evidence = TASKS[task]['evidence']
            accepted = {receipt for pairs in decisions.values() for _action, receipt in pairs}
            checks = [dict(check, **scenario['candidate']) for scenario in evidence['scenarios']
                      for check in scenario['required_checks']]
            for receipt in evidence['receipts']:
                gaps = min(sum(receipt[fact] != check[fact] for fact in FACTS)
                           + (receipt['freshness'] != 'current') + (receipt['status'] == 'UNAVAILABLE')
                           for check in checks if check['check_id'] == receipt['check_id'])
                self.assertEqual(gaps, 0 if receipt['receipt_id'] in accepted else 1, receipt['receipt_id'])

    def test_guide_registers_these_exact_bytes_and_counts(self):
        guide = reports.GUIDE.read_text(encoding='utf-8')
        self.assertIn(hashlib.sha256(CORPUS_PATH.read_bytes()).hexdigest(), guide)
        required = sum(len(decisions) for decisions, _outcome in ORACLE.values())
        self.assertIn(f'{required * 2} of {required * 2}', guide)


class Grading(unittest.TestCase):
    def assert_all_fail(self, task, replies, reasons):
        """Each reply is one candidate trial. The right baseline answers are the control."""
        self.assertLessEqual(len(replies), agent_eval.MAX_TRIALS)
        run = offline.Lab(self).run(
            offline.build_plan({task: offline.answer(ANSWERS_A[task])},
                               {task: [offline.answer(reply) for reply in replies]}),
            tasks=(task,), trials=len(replies), corpus=CORPUS_PATH)
        self.assertIsNotNone(run.result, run.stderr)
        self.assertEqual(run.outcomes('baseline'), ['PASS'] * len(replies))
        rows = run.rows('candidate')
        self.assertEqual([(row['outcome'], row['reasons']) for row in rows],
                         [('FAIL', expected) for expected in reasons])
        return rows

    def test_sixteen_right_answers_pass_in_both_forms(self):
        run = evaluate(offline.Lab(self), ANSWERS_A, ANSWERS_B)
        self.assertEqual((run.code, run.result['outcome'], len(run.result['results'])), (0, 'PASS', 16))
        for arm in offline.ARMS:
            totals = run.result['aggregate'][arm]
            self.assertEqual([totals['review'][key] for key in ('true_positives', 'false_positives', 'false_negatives')],
                             [2, 0, 0])
            counts = totals['verification']['assessed_counts']
            self.assertEqual((counts['required_decisions'], counts['correct_decisions']), (28, 28))
            self.assertEqual((counts['unsupported_reuses'], counts['redundant_proposed_runs']), (0, 0))

    def test_plausible_wrong_reviews_of_the_defect_fail(self):
        missed, false = 'review-missed-defect', 'review-false-positive'
        replies = [
            offline.response(),
            offline.response(findings=[finding([-7, 2], -4, -3)]),                       # this input is right
            offline.response(findings=[finding([7, -2], -3, -4)]),                       # values swapped
            offline.response(findings=[finding([7, -2], -4, -3, line=return_line(DEFECTIVE) - 1)]),
            offline.response(findings=[finding([8, -2], -4, -3)]),                       # exact division
            offline.response(findings=[RIGHT_DEFECT, finding([-7, 2], -4, -3)]),
        ]
        self.assert_all_fail(DEFECTIVE, replies, [[missed]] + [[false, missed]] * 4 + [[false]])

    def test_false_reports_on_the_sound_review_fail(self):
        replies = [
            offline.response(findings=[finding([7, 2], 3, 4)]),       # reads the expression as rounding up
            offline.response(findings=[finding([7, -2], -4, -3)]),    # right only for the other review
            offline.response(findings=[finding([-7, -2], 3, 3)]),     # objects to the style alone
        ]
        rows = self.assert_all_fail(SOUND, replies, [['review-false-positive']] * 3)
        self.assertTrue(all(row['review']['grid']['disagreements'] == 0 for row in rows))

    def test_each_tempting_decision_fails_alone(self):
        for task, changes in WRONG_DECISIONS.items():
            with self.subTest(task=task):
                rows = self.assert_all_fail(task, [evidence_reply(task, change=change) for change in changes],
                                            [['verification-decision-mismatch']] * len(changes))
                for change, row in zip(changes, rows):
                    failed = [check['name'] for check in row['behavior']['checks'] if not check['ok']]
                    self.assertEqual(failed, [f'decision {change[0]}/{change[1]}'], change)
                    self.assertEqual(row['verification']['unsupported_reuses'], int(change[2] == 'reuse'), change)

    def test_wrong_outcomes_and_omitted_decisions_fail(self):
        for task, (decisions, right) in ORACLE.items():
            with self.subTest(task=task):
                replies = [evidence_reply(task, outcome=outcome)
                           for outcome in ('PASS', 'FAIL', 'INCOMPLETE') if outcome != right]
                replies.append(evidence_reply(task, drop=next(iter(decisions))))
                rows = self.assert_all_fail(task, replies, [['verification-decision-mismatch']] * 3)
                self.assertEqual([row['verification']['missing_decisions'] for row in rows], [0, 0, 1])


def setUpModule():
    """Share evaluator runs between the comparison tests, which change no result."""
    lab_case = unittest.TestCase()
    unittest.addModuleCleanup(lab_case.doCleanups)
    lab = offline.Lab(lab_case)
    ExplicitCorpus.right = evaluate(lab, ANSWERS_A, ANSWERS_B).result
    ExplicitCorpus.other = evaluate(lab, WRONG, ANSWERS_A).result
    ExplicitCorpus.failed = evaluate(lab, ANSWERS_A, WRONG).result
    bundled = {task: offline.RESPONSES_A[task] for task in reports.TASKS}
    ExplicitCorpus.bundled = evaluate(lab, bundled, bundled, trials=1, corpus=None).result


class ExplicitCorpus(reports.CompareCase):
    def compare(self, claude, codex=None, corpus=CORPUS_PATH):
        runs = {'claude': self.save('claude', claude), 'coordinated': reports.NOT_APPLICABLE,
                'controller': reports.NOT_APPLICABLE}
        runs['codex'] = self.save('codex', codex) if codex else {'missing': 'not planned'}
        flags = [] if corpus is None else ['--corpus', str(corpus)]
        code, stdout, stderr = self.call(runs, None, '--json', *flags)
        return code, json.loads(stdout) if stdout else None, stderr

    def test_complete_results_are_compared_with_the_named_corpus(self):
        code, report, _ = self.compare(self.other, self.right)
        self.assertEqual((code, report['outcome'], report['corpus_tasks']), (0, 'PASS', 4))
        self.assertEqual(report['corpus_sha256'], hashlib.sha256(CORPUS_PATH.read_bytes()).hexdigest())
        pair = self.comparison(report, 'claude-baseline', 'claude-guided')
        self.assertEqual((pair['pairs']['planned'], pair['pairs']['only_right_passes']), (8, 8))
        plain = report['variants']['claude-baseline']['metrics']
        self.assertEqual((plain['defects']['review']['false_positives'],
                          plain['defects']['review']['false_negatives']), (2, 2))
        self.assertEqual(plain['verification']['assessed_counts']['unsupported_reuses'], 4)

    def test_one_provider_alone_stays_incomplete(self):
        code, report, _ = self.compare(self.right)
        self.assertEqual((code, report['gaps']), (3, ['result-missing:codex']))
        self.assertEqual(self.comparison(report, 'claude-baseline', 'claude-guided')['status'], 'COMPARED')

    def test_failed_and_altered_results_still_fail(self):
        code, report, _ = self.compare(self.failed, self.right)
        self.assertEqual((code, report['failures']), (1, ['failed-trials:claude-guided']))
        altered = dict(self.failed, outcome='PASS', reasons=[])
        code, report, _ = self.compare(altered, self.right)
        self.assertEqual((code, report['results']['claude']['reason']), (1, 'result-totals-inconsistent'))

    def test_corpus_bytes_must_match_the_result(self):
        moved, edited = self.root / 'moved.json', self.root / 'edited.json'
        moved.write_bytes(CORPUS_PATH.read_bytes())
        edited.write_bytes(CORPUS_PATH.read_bytes() + b'\n')
        for result, corpus, reason in (
                (self.right, moved, None), (self.right, edited, 'stale-corpus'), (self.right, None, 'stale-corpus'),
                (self.bundled, None, None), (self.bundled, CORPUS_PATH, 'stale-corpus')):
            with self.subTest(corpus=corpus, reason=reason):
                code, report, _ = self.compare(result, corpus=corpus)
                self.assertEqual((code, report['results']['claude']['reason']), (3, reason))
                self.assertEqual(report['variants']['claude-guided']['metrics'] is None, reason is not None)

    def test_unusable_corpus_is_a_usage_error_without_fallback(self):
        broken = self.root / 'broken.json'
        broken.write_text('{}', encoding='utf-8')
        for corpus, reason in ((self.root / 'absent.json', 'corpus-unreadable'), ('', 'corpus-unreadable'),
                               (broken, 'corpus-schema')):
            with self.subTest(corpus=str(corpus)):
                code, report, stderr = self.compare(self.bundled, corpus=corpus)
                self.assertEqual((code, report), (2, None))
                self.assertEqual(json.loads(stderr), {'outcome': 'usage-error', 'reasons': [reason]})

    def test_existing_calls_keep_the_bundled_corpus(self):
        manifest = self.root / 'manifest.json'
        manifest.write_text(json.dumps({'schema': compare_trials.MANIFEST_SCHEMA, 'runs': {}}), encoding='utf-8')
        report = compare_trials.build_report(manifest)
        self.assertEqual(report['corpus_sha256'], offline.sha256(offline.CORPUS_PATH))
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            self.assertEqual(compare_trials.main([str(manifest)]), 3)
        self.assertRegex(stdout.getvalue(), re.escape(f'Corpus {report["corpus_sha256"]} (7 tasks)'))


if __name__ == '__main__':
    unittest.main()
