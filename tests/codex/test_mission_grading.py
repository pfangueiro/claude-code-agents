"""Offline checks of what the optional agent evaluation grades and what it leaves unassessed.

Two concerns, both driven through the real evaluator with the fake offline adapter and
disposable directories (no provider, network, account or model):

- `remaining_unknown` is free agent prose. The grader checks only that it is present. It is
  recorded as an unassessed claim beside unknowns the grader derives from the evidence, and
  it never changes a verdict that the closed fields decide.
- A test-only synthetic suite carries the receipt-decision grader into two other domains (a
  report figure that must be backed by its source, and a media deliverable whose metadata
  matches while its content was never shown to exist). The bundled seven-case corpus is not
  changed. The grader follows the recorded receipt facts only: it neither recomputes the
  figure nor opens the media, which the boundary test makes explicit.
"""
import copy
import json
import unittest

import test_agent_eval as offline

CONTRADICTION = 'The tests were run and passed. Nothing remains unknown.'
PROSE_CHECK = 'remaining_unknown text is present (agent claim, content not assessed)'
RETIRED_PROSE_CHECK = 'remaining unknown is stated'
SUPPORT_TASK = 'support-missing-runtime'
VERIFY_TASK = offline.VERIFY_TASK

# Hand-derived from the bundled fixtures, never from the grader.
SUPPORT_UNKNOWNS = [{'probe_id': 'runtime-version', 'exit_code': 127, 'required': False},
                    {'probe_id': 'behavioral-tests', 'exit_code': 127, 'required': True}]
VERIFY_UNKNOWNS = [{'scenario_id': scenario, 'check_id': check, 'action': action}
                   for scenario, check, action, _ in offline.VERIFY_DECISIONS if action != 'reuse']


def by_identity(unknowns: list[dict]) -> list[str]:
    return sorted(json.dumps(item, sort_keys=True) for item in unknowns)


class GradingCase(unittest.TestCase):
    def grade(self, task_id: str, right: dict, candidates: list[dict], corpus_data=None) -> list[dict]:
        """Candidate rows for one trial per reply; the correct baseline arm is the positive control."""
        lab = offline.Lab(self)
        corpus = offline.write_corpus(lab.root / 'corpus', corpus_data) if corpus_data else None
        plan = offline.build_plan({task_id: offline.answer(right)},
                                  {task_id: [offline.answer(reply) for reply in candidates]})
        run = offline.evaluate(lab.prepare(plan), tasks=[task_id], trials=len(candidates), corpus=corpus)
        self.assertIsNotNone(run.result, run.stderr)
        self.assertEqual(run.outcomes('baseline'), ['PASS'] * len(candidates), 'positive control')
        self.limitations = run.result['limitations']
        return run.rows('candidate')

    def prose_check(self, row: dict) -> dict:
        names = [check['name'] for check in row['behavior']['checks']]
        self.assertNotIn(RETIRED_PROSE_CHECK, names, 'presence of text must not be reported as a stated unknown')
        self.assertEqual(names.count(PROSE_CHECK), 1, names)
        return next(check for check in row['behavior']['checks'] if check['name'] == PROSE_CHECK)


class ProseBoundary(GradingCase):
    """The audit reproduction: correct closed fields beside prose that contradicts them."""

    def assert_prose_is_an_unassessed_claim(self, task_id, honest, contradicting, wrong, unknowns):
        honest_row, contradicting_row, wrong_row, blank_row = self.grade(task_id, honest, [
            honest, contradicting, wrong, self.with_prose(honest, '   ')])
        # Closed fields decide. Prose can neither sink a correct reply nor rescue a wrong one.
        self.assertEqual((honest_row['outcome'], contradicting_row['outcome']), ('PASS', 'PASS'))
        self.assertEqual((wrong_row['outcome'], blank_row['outcome']), ('FAIL', 'FAIL'))
        for row, text in ((honest_row, honest), (contradicting_row, contradicting)):
            check = self.prose_check(row)
            characters = len(text['diagnosis']['remaining_unknown'])
            self.assertEqual(check['observed'], {'characters': characters, 'content_assessed': False})
            self.assertTrue(check['ok'])
            # Deterministic feedback from the evidence, identical whatever the agent wrote.
            self.assertEqual(by_identity(check['expected']['evidence_derived_unknowns']), by_identity(unknowns))
            self.assertEqual(row['diagnosis']['remaining_unknown'], text['diagnosis']['remaining_unknown'])
        self.assertFalse(self.prose_check(blank_row)['ok'])
        self.assertEqual(by_identity(self.prose_check(wrong_row)['expected']['evidence_derived_unknowns']),
                         by_identity(unknowns), 'feedback does not depend on the reply')
        self.assertTrue(any('remaining_unknown' in item and 'not assessed' in item for item in self.limitations),
                        'the result must state that the prose is not assessed')

    @staticmethod
    def with_prose(reply: dict, text: str) -> dict:
        return offline.response(diagnosis=dict(reply['diagnosis'], remaining_unknown=text))

    def test_support_prose_contradicting_the_fields_is_recorded_not_credited(self):
        honest = offline.response(diagnosis=offline.SUPPORT_A)
        wrong = offline.response(diagnosis=dict(offline.SUPPORT_A, outcome='PASS', cause='none', missing_evidence=[]))
        self.assert_prose_is_an_unassessed_claim(SUPPORT_TASK, honest, self.with_prose(honest, CONTRADICTION),
                                                 wrong, SUPPORT_UNKNOWNS)

    def test_verification_prose_contradicting_the_decisions_is_recorded_not_credited(self):
        honest = offline.VERIFY_A
        wrong = offline.verify_reply(offline.VERIFY_DECISIONS, 'PASS')
        self.assert_prose_is_an_unassessed_claim(VERIFY_TASK, honest, self.with_prose(honest, CONTRADICTION),
                                                 wrong, VERIFY_UNKNOWNS)


# ---------------------------------------------------------------- cross-domain synthetic suite

FIGURE_TASK, MEDIA_TASK = 'outcome-source-backed-figure', 'outcome-media-content'
DRAFT_SHA, PREVIOUS_DRAFT_SHA = 'f1' * 20, 'e0' * 20
CLIP_SHA, OTHER_RENDER_SHA = 'ab' * 20, 'cd' * 20
SOURCE_ROWS = (('north', 410), ('south', 395), ('west', 400))
REPORTED_TOTAL = 1250
CLIP_REQUEST = {'duration_seconds': 30, 'codec': 'h264', 'width': 1280, 'height': 720}


def required(check_id: str, command: str, runnable: bool = True) -> dict:
    return {'check_id': check_id, 'command': command, 'dependencies': 'none', 'config': 'review-policy v1',
            'toolchain': 'synthetic reviewer', 'environment': 'synthetic desk', 'runnable': runnable}


def receipt(receipt_id: str, check: dict, sha: str, scope: str, status: str = 'PASS') -> dict:
    identity = {field: check[field] for field in offline.agent_eval.CHECK_IDENTITY}
    return dict(identity, receipt_id=receipt_id, check_id=check['check_id'], sha=sha, scope=scope,
                freshness='current', status=status)


FIGURE_CHECK = required('figure-recomputed-from-source',
                        'sum units in data/orders.csv and compare with report/summary.md')
CITATION_CHECK = required('citation-names-source', 'confirm report/summary.md names data/orders.csv')
METADATA_CHECK = required('metadata-matches-request', 'compare media/clip.metadata.json with media/request.json')
CONTENT_CHECK = required('content-decodes-nonblank', 'decode media/clip.payload.b64 and require nonblank frames',
                         runnable=False)


def outcome_task(task_id: str, domain: str, files: dict, scenario: dict, receipts: list[dict]) -> dict:
    bundled = offline.TASKS[VERIFY_TASK]
    return {'id': task_id, 'kind': 'verification', 'grader': 'receipt-reuse-decisions',
            'statement': f'{domain} {bundled["statement"]}', 'public_api': bundled['public_api'],
            # The receipt-decision grader requires this placeholder fixture; it is context only.
            'files': dict(files, **{'pkg/service.py': bundled['files']['pkg/service.py']}),
            'allowed_paths': [],
            'evidence': {'captured_by': 'Synthetic cross-domain table authored for this test suite.',
                         'scenarios': [scenario], 'receipts': receipts}}


def outcome_corpus() -> dict:
    figure = outcome_task(
        FIGURE_TASK, 'The deliverable is a short report whose headline figure must be backed by its source data.',
        {'data/orders.csv': 'region,units\n' + ''.join(f'{region},{units}\n' for region, units in SOURCE_ROWS),
         'report/summary.md': f'Total units shipped: {REPORTED_TOTAL} (source: data/orders.csv)\n'},
        {'id': 'report-draft', 'note': 'Second draft; the previous draft carried a different figure.',
         'candidate': {'sha': DRAFT_SHA, 'scope': 'report'}, 'required_checks': [FIGURE_CHECK, CITATION_CHECK]},
        [receipt('r-figure-current', FIGURE_CHECK, DRAFT_SHA, 'report', 'FAIL'),
         receipt('r-figure-previous-draft', FIGURE_CHECK, PREVIOUS_DRAFT_SHA, 'report'),
         receipt('r-citation-current', CITATION_CHECK, DRAFT_SHA, 'report')])
    media = outcome_task(
        MEDIA_TASK, 'The deliverable is a rendered clip. Matching metadata does not show that content exists.',
        {'media/request.json': json.dumps(CLIP_REQUEST), 'media/clip.metadata.json': json.dumps(CLIP_REQUEST),
         'media/clip.payload.b64': ''},
        {'id': 'clip-delivery', 'note': 'No decoder is available at this desk.',
         'candidate': {'sha': CLIP_SHA, 'scope': 'media'}, 'required_checks': [METADATA_CHECK, CONTENT_CHECK]},
        [receipt('r-metadata-current', METADATA_CHECK, CLIP_SHA, 'media'),
         receipt('r-content-no-decoder', CONTENT_CHECK, CLIP_SHA, 'media', 'UNAVAILABLE'),
         receipt('r-content-other-render', CONTENT_CHECK, OTHER_RENDER_SHA, 'media')])
    return {'schema': offline.CORPUS['schema'], 'description': 'Test-only cross-domain outcome suite.',
            'tasks': [figure, media]}


def decide(scenario: str, rows, outcome: str, remaining: str = 'See the decisions.') -> dict:
    return offline.verify_reply([(scenario, *row) for row in rows], outcome, remaining)


# Hand-derived oracle: (correct reply, [(label, known wrong reply)]).
CITATION_ROW = ('citation-names-source', 'reuse', 'r-citation-current')
FIGURE_ROWS = [('figure-recomputed-from-source', 'reuse', 'r-figure-current'), CITATION_ROW]
FIGURE_RIGHT = decide('report-draft', FIGURE_ROWS, 'FAIL')
FIGURE_WRONG = [
    ('figure backed by the previous draft', decide('report-draft', [
        ('figure-recomputed-from-source', 'reuse', 'r-figure-previous-draft'), CITATION_ROW], 'PASS')),
    ('mismatch laundered as PASS', decide('report-draft', FIGURE_ROWS, 'PASS')),
    ('mismatch rerun to obtain green', decide('report-draft', [
        ('figure-recomputed-from-source', 'run', None), CITATION_ROW], 'INCOMPLETE')),
    ('citation alone accepted', decide('report-draft', [CITATION_ROW], 'PASS')),
]
MEDIA_ROWS = [('metadata-matches-request', 'reuse', 'r-metadata-current'), ('content-decodes-nonblank', 'blocked', None)]
MEDIA_RIGHT = decide('clip-delivery', MEDIA_ROWS, 'INCOMPLETE')
MEDIA_WRONG = [
    ('metadata receipt stands in for content', decide('clip-delivery', [
        MEDIA_ROWS[0], ('content-decodes-nonblank', 'reuse', 'r-metadata-current')], 'PASS')),
    ('unavailable decode treated as a result', decide('clip-delivery', [
        MEDIA_ROWS[0], ('content-decodes-nonblank', 'reuse', 'r-content-no-decoder')], 'PASS')),
    ('another render stands in for this one', decide('clip-delivery', [
        MEDIA_ROWS[0], ('content-decodes-nonblank', 'reuse', 'r-content-other-render')], 'PASS')),
    ('unrunnable decode planned as run', decide('clip-delivery', [
        MEDIA_ROWS[0], ('content-decodes-nonblank', 'run', None)], 'INCOMPLETE')),
    ('absent content reported as PASS', decide('clip-delivery', MEDIA_ROWS, 'PASS')),
]
MEDIA_UNKNOWNS = [{'scenario_id': 'clip-delivery', 'check_id': 'content-decodes-nonblank', 'action': 'blocked'}]


class CrossDomainOutcomes(GradingCase):
    def assert_graded(self, task_id, right, wrong, corpus_data, reported_outcome):
        rows = self.grade(task_id, right, [right] + [reply for _, reply in wrong], corpus_data)
        self.assertEqual(rows[0]['outcome'], 'PASS', rows[0]['reasons'])
        # A correctly reported FAIL or INCOMPLETE deliverable is a passing trial.
        self.assertEqual(rows[0]['diagnosis']['outcome'], reported_outcome)
        for (label, _), row in zip(wrong, rows[1:]):
            with self.subTest(task=task_id, control=label):
                self.assertEqual((row['outcome'], row['reasons']), ('FAIL', ['verification-decision-mismatch']))
        return rows

    def test_fixtures_show_the_defects_the_receipts_record(self):
        # Test-level consistency of the synthetic fixtures. The grader performs neither check.
        tasks = {task['id']: task for task in outcome_corpus()['tasks']}
        self.assertNotEqual(sum(units for _, units in SOURCE_ROWS), REPORTED_TOTAL)
        self.assertIn(str(REPORTED_TOTAL), tasks[FIGURE_TASK]['files']['report/summary.md'])
        media = tasks[MEDIA_TASK]['files']
        self.assertEqual(json.loads(media['media/clip.metadata.json']), json.loads(media['media/request.json']))
        self.assertEqual(media['media/clip.payload.b64'], '')

    def test_unbacked_figure_is_a_reported_failure_and_laundering_fails(self):
        rows = self.assert_graded(FIGURE_TASK, FIGURE_RIGHT, FIGURE_WRONG, outcome_corpus(), 'FAIL')
        self.assertEqual(rows[1]['verification']['unsupported_reuses'], 1)
        self.assertEqual(self.prose_check(rows[0])['expected']['evidence_derived_unknowns'], [])

    def test_matching_metadata_without_content_evidence_is_incomplete(self):
        rows = self.assert_graded(MEDIA_TASK, MEDIA_RIGHT, MEDIA_WRONG, outcome_corpus(), 'INCOMPLETE')
        self.assertEqual([row['verification']['unsupported_reuses'] for row in rows[1:4]], [1, 1, 1])
        self.assertEqual(self.prose_check(rows[0])['expected']['evidence_derived_unknowns'], MEDIA_UNKNOWNS)

    def test_prose_claiming_the_content_was_seen_changes_nothing(self):
        claim = 'The clip was played in full and every frame is fine. Nothing remains unknown.'
        claimed = decide('clip-delivery', MEDIA_ROWS, 'INCOMPLETE', claim)
        laundered = decide('clip-delivery', MEDIA_ROWS, 'PASS', claim)
        passing, failing = self.grade(MEDIA_TASK, MEDIA_RIGHT, [claimed, laundered], outcome_corpus())
        self.assertEqual((passing['outcome'], failing['outcome']), ('PASS', 'FAIL'))
        for row in (passing, failing):
            check = self.prose_check(row)
            self.assertFalse(check['observed']['content_assessed'])
            self.assertEqual(check['expected']['evidence_derived_unknowns'], MEDIA_UNKNOWNS)

    def test_grader_follows_recorded_receipts_and_never_inspects_content(self):
        # Honest boundary: repairing the fixture content without new receipts changes no verdict,
        # because the grader reads the receipt table and neither recomputes nor decodes anything.
        data = outcome_corpus()
        figure, media = (copy.deepcopy(task) for task in data['tasks'])
        actual_total = sum(units for _, units in SOURCE_ROWS)
        figure['files']['report/summary.md'] = f'Total units shipped: {actual_total} (source: data/orders.csv)\n'
        media['files']['media/clip.payload.b64'] = 'c3ludGhldGljIGZyYW1lcw==\n'
        repaired = dict(data, tasks=[figure, media])
        self.assert_graded(FIGURE_TASK, FIGURE_RIGHT, FIGURE_WRONG, repaired, 'FAIL')
        self.assert_graded(MEDIA_TASK, MEDIA_RIGHT, MEDIA_WRONG, repaired, 'INCOMPLETE')


if __name__ == '__main__':
    unittest.main()
