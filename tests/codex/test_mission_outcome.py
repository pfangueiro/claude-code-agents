"""Executable tests for the mission outcome gate (delivery scripts/outcome.py).

Disposable records and files only. Every case is a synthetic mission from a different domain
(code, video, research, non-code) and each expected verdict is written by hand here, not
derived from the checker. The tests exercise the delivery skill script only.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / '.claude/skills/delivery/scripts/outcome.py'
REFERENCE = REPO / '.claude/skills/delivery/references/outcome.md'


def load_script():
    """The gate as an importable module, for the few cases that call it in process."""
    spec = importlib.util.spec_from_file_location('mission_outcome', SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


outcome = load_script()
RESULT = 'candidate-2'
PASS, FAIL, USAGE, INCOMPLETE = 0, 1, 2, 3


def requirement(rid, criterion, counterexample, kind='measurable', checks=()):
    return {'id': rid, 'criterion': criterion, 'counterexample': counterexample,
            'kind': kind, 'checks': list(checks)}


def manual(reference, observation, **extra):
    return {'type': 'manual', 'result': RESULT, 'reference': reference,
            'observation': observation, **extra}


def probe(check_id):
    return {'type': 'probe', 'result': RESULT, 'check': check_id}


def judgment(rid, evidence, verdict='met', reviewer='reviewer-b'):
    return {'requirement': rid, 'result': RESULT, 'reviewer': reviewer,
            'verdict': verdict, 'evidence': list(evidence)}


def check(cid, status='passed'):
    return {'id': cid, 'result': RESULT, 'status': status, 'reference': f'logs/{cid}.log'}


def fallback(**fields):
    item = {'status': 'executed', 'result': RESULT, 'reference': 'logs/narration-take-1.txt',
            'observation': 'a person recorded narration for all six scenes'}
    item.update(fields)
    return {key: value for key, value in item.items() if value is not None}


def seen(name, **fields):
    item = {'capability': name, 'result': RESULT,
            'reference': f'logs/readiness-{name}.txt',
            'observation': f'{name} produced a sample for this candidate'}
    item.update(fields)
    return {key: value for key, value in item.items() if value is not None}


def record(requirements, assessment, checks=(), workers=(), readiness=()):
    return {'schema': 'mission-outcome/v1', 'mission': 'synthetic mission',
            'result': {'id': RESULT}, 'producers': ['maker-a'],
            'plan': {'requirements': list(requirements), 'workers': list(workers)},
            'readiness': list(readiness), 'checks': list(checks),
            'assessment': list(assessment), 'warnings': [], 'blockers': []}


def coding():
    return record(
        [requirement('parse-valid', 'valid durations parse to seconds',
                     'returns minutes for a seconds input', checks=['unit']),
         requirement('parse-boundary', 'zero and the maximum duration are accepted',
                     'rejects the maximum value as overflow', checks=['unit'])],
        [judgment('parse-valid', [probe('unit'), manual('diff hunk 1', 'unit conversion read')]),
         judgment('parse-boundary', [probe('unit')])],
        checks=[check('unit')])


def video():
    return record(
        [requirement('right-film', 'the cut is the commissioned harbour documentary',
                     'a different film with the same duration', kind='qualitative',
                     checks=['container']),
         requirement('narration', 'a narrator voice is audible throughout',
                     'an audio stream that holds only music', kind='qualitative',
                     checks=['audio-stream'])],
        [judgment('right-film', [probe('container'),
                                 manual('watched 00:00 to 02:10', 'harbour footage, agreed title card')]),
         judgment('narration', [probe('audio-stream'),
                                manual('listened to the full cut, scenes 1 to 6',
                                       'narrator speaks in all six scenes')])],
        checks=[check('container'), check('audio-stream')],
        workers=[{'id': 'editor', 'needs': ['video-render', 'voice-synthesis']}],
        readiness=[{'worker': 'editor',
                    'observed': [seen('video-render'), seen('voice-synthesis')]}])


def research():
    return record(
        [requirement('growth-figure', 'the stated growth figure matches the cited table',
                     'the citation exists but the table shows another value')],
        [judgment('growth-figure', [manual('source table 3, row 2', 'figure read in the source',
                                           expected='12.4', observed='12.4')])])


def with_values(expected, observed):
    """Research record text with number tokens written verbatim, so nothing here rounds them."""
    text = json.dumps(research())
    pair = '"expected": "12.4", "observed": "12.4"'
    assert text.count(pair) == 1
    return text.replace(pair, f'"expected": {expected}, "observed": {observed}')


def workshop():
    return record(
        [requirement('agenda-fit', 'the agenda fits one afternoon with two breaks',
                     'sessions that overrun the room booking', kind='qualitative')],
        [judgment('agenda-fit', [manual('agenda page 1', 'four sessions, two breaks, ends 17:00')])])


class OutcomeCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def run_cli(self, *argv):
        done = subprocess.run([sys.executable, '-B', str(SCRIPT), *argv], cwd=self.dir,
                              capture_output=True, text=True, timeout=10)
        return done.returncode, done.stdout

    def check(self, data, expected_exit, verdict=None, code=None):
        path = self.dir / 'outcome.json'
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')
        exit_code, stdout = self.run_cli('check', str(path))
        self.assertEqual(exit_code, expected_exit, stdout)
        report = json.loads(stdout)
        if verdict:
            self.assertEqual(report['verdict'], verdict, stdout)
        if code:
            self.assertIn(code, [finding['code'] for finding in report['findings']], stdout)
        return report


class PassingMissions(OutcomeCase):
    def test_each_domain_passes_with_counts_and_no_percentages(self):
        for name, data in (('coding', coding()), ('video', video()),
                           ('research', research()), ('workshop', workshop())):
            with self.subTest(name):
                report = self.check(data, PASS, 'PASS')
                self.assertEqual(report['findings'], [])
                counts = report['counts']
                self.assertEqual(counts['requirements'], len(data['plan']['requirements']))
                self.assertEqual(counts['met'], counts['requirements'])
                self.assertTrue(all(type(value) is int for value in counts.values()))
                self.assertNotRegex(json.dumps(report), r'%|percent|score')
                self.assertIn('record', report['limits'])

    def test_reference_example_is_copyable_and_passes(self):
        blocks = re.findall(r'```json\n(.*?)```', REFERENCE.read_text(encoding='utf-8'), re.S)
        self.assertTrue(blocks, 'reference has no json example')
        self.check(blocks[0], PASS, 'PASS')

    def test_reference_example_fallback_needs_executed_proof(self):
        block = re.findall(r'```json\n(.*?)```', REFERENCE.read_text(encoding='utf-8'), re.S)[0]
        example = json.loads(block)
        fallbacks = example['readiness'][0]['fallbacks']
        self.assertTrue(fallbacks, 'reference example shows no fallback')
        self.assertTrue(all(isinstance(item, dict) for item in example['readiness'][0]['observed']),
                        'reference example shows a capability name without evidence')
        need = next(iter(fallbacks))
        fallbacks[need] = 'UNAVAILABLE; no fallback has been tested'
        self.check(example, USAGE, 'INVALID')
        for status in ('unavailable', 'untested', 'proposed'):
            with self.subTest(status):
                fallbacks[need] = {'status': status}
                self.check(example, INCOMPLETE, 'INCOMPLETE', 'worker-not-ready')

    def test_checker_stays_offline_and_separate_from_the_controller(self):
        source = SCRIPT.read_text(encoding='utf-8')
        for forbidden in ('subprocess', 'urllib', 'socket', 'http', 'os.system', 'controller'):
            self.assertNotIn(forbidden, source)


class CodingMission(OutcomeCase):
    def with_file(self, data, recorded=b'def parse(): ...\n', current=b'def parse(): ...\n'):
        (self.dir / 'parser.py').write_bytes(current)
        data['result']['files'] = [{'path': 'parser.py',
                                    'sha256': hashlib.sha256(recorded).hexdigest()}]
        return data

    def test_matching_file_identity_passes(self):
        self.check(self.with_file(coding()), PASS, 'PASS')

    def test_file_drift_after_review_is_stale(self):
        self.check(self.with_file(coding(), current=b'def parse(): return 0\n'),
                   INCOMPLETE, 'INCOMPLETE', 'result-drift')

    def test_missing_result_file_is_incomplete(self):
        data = coding()
        data['result']['files'] = [{'path': 'absent.py', 'sha256': 'a' * 64}]
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'result-drift')

    def test_boundary_judged_not_met_fails_although_checks_pass(self):
        data = coding()
        data['assessment'][1] = judgment(
            'parse-boundary', [manual('ran maximum input', 'overflow error raised')], 'not_met')
        report = self.check(data, FAIL, 'FAIL', 'requirement-not-met')
        self.assertEqual(report['counts']['not_met'], 1)
        self.assertEqual(report['counts']['met'], 1)

    def test_passing_checks_without_judgments_are_not_acceptance(self):
        data = coding()
        data['assessment'] = []
        report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'requirement-omitted')
        self.assertEqual(report['counts']['checks_passed'], 1)
        self.assertEqual(report['counts']['met'], 0)

    def test_declared_check_missing_or_not_run_is_incomplete(self):
        missing = coding()
        missing['checks'] = []
        self.check(missing, INCOMPLETE, 'INCOMPLETE', 'check-missing')
        not_run = coding()
        not_run['checks'] = [check('unit', 'not_run')]
        self.check(not_run, INCOMPLETE, 'INCOMPLETE', 'check-missing')

    def test_check_from_an_earlier_result_is_stale(self):
        data = coding()
        data['checks'][0]['result'] = 'candidate-1'
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'check-stale')

    def test_known_failure_dominates_missing_evidence_and_blockers(self):
        data = coding()
        data['checks'] = [check('unit', 'failed')]
        data['assessment'].pop()
        data['blockers'] = ['reviewer unavailable']
        report = self.check(data, FAIL, 'FAIL', 'check-failed')
        self.assertIn('requirement-omitted', [f['code'] for f in report['findings']])

    def test_undeclared_failed_check_still_fails(self):
        data = coding()
        data['checks'].append(check('lint', 'failed'))
        self.check(data, FAIL, 'FAIL', 'check-failed')


class VideoMission(OutcomeCase):
    def test_wrong_film_fails_although_probes_pass(self):
        data = video()
        data['assessment'][0] = judgment(
            'right-film', [probe('container'),
                           manual('watched 00:00 to 02:10', 'a mountain film, other title card')],
            'not_met')
        self.check(data, FAIL, 'FAIL', 'requirement-not-met')

    def test_judgment_of_another_cut_is_stale(self):
        data = video()
        data['assessment'][0]['result'] = 'candidate-1'
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'judgment-stale')

    def test_evidence_of_another_cut_is_stale(self):
        data = video()
        data['assessment'][1]['evidence'][1]['result'] = 'candidate-1'
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'evidence-stale')

    def test_voice_needs_manual_evidence_beyond_a_passing_probe(self):
        data = video()
        data['assessment'][1]['evidence'] = [probe('audio-stream')]
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'manual-evidence-missing')

    def test_manual_evidence_needs_reference_and_observation(self):
        data = video()
        data['assessment'][1]['evidence'][1]['observation'] = ' '
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'evidence-incomplete')

    def test_worker_without_voice_capability_is_not_ready(self):
        data = video()
        data['readiness'][0]['observed'] = [seen('video-render')]
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'worker-not-ready')

    def test_capability_name_alone_is_not_readiness_evidence(self):
        cases = {
            'every name bare': ['video-render', 'voice-synthesis'],
            'one name bare': [seen('video-render'), 'voice-synthesis'],
            'bare name beside a stale object': [seen('video-render'), 'voice-synthesis',
                                                seen('voice-synthesis', result='candidate-1')],
        }
        for name, observed in cases.items():
            with self.subTest(name):
                data = video()
                data['readiness'][0]['observed'] = observed
                report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'worker-not-ready')
                self.assertEqual({f['subject'] for f in report['findings']}, {'editor'})

    def test_observed_capability_needs_proof_on_this_result(self):
        cases = {
            'stale result': {'result': 'candidate-1'},
            'result missing': {'result': None},
            'reference blank': {'reference': ' '},
            'reference missing': {'reference': None},
            'observation blank': {'observation': ' '},
            'observation missing': {'observation': None},
            'another capability': {'capability': 'voice-cloning'},
            'capability missing': {'capability': None},
        }
        for name, fields in cases.items():
            with self.subTest(name):
                data = video()
                data['readiness'][0]['observed'][1] = seen('voice-synthesis', **fields)
                self.check(data, INCOMPLETE, 'INCOMPLETE', 'worker-not-ready')

    def test_one_proven_observation_covers_only_its_own_capability(self):
        data = video()
        data['readiness'][0]['observed'] = [seen('video-render'), seen('video-render')]
        report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'worker-not-ready')
        self.assertEqual(len(report['findings']), 1)
        self.assertIn('voice-synthesis', report['findings'][0]['detail'])

    def with_fallback(self, **fields):
        data = video()
        data['readiness'][0]['observed'] = [seen('video-render')]
        data['readiness'][0]['fallbacks'] = {'voice-synthesis': fallback(**fields)}
        return data

    def test_executed_fallback_on_this_result_covers_the_missing_capability(self):
        self.check(self.with_fallback(), PASS, 'PASS')

    def test_fallback_that_was_not_executed_on_this_result_is_not_ready(self):
        cases = {
            'proposed': {'status': 'proposed'},
            'untested': {'status': 'untested'},
            'unavailable': {'status': 'unavailable'},
            'status missing': {'status': None},
            'stale result': {'result': 'candidate-1'},
            'result missing': {'result': None},
            'reference missing': {'reference': ' '},
            'observation missing': {'observation': None},
        }
        for name, fields in cases.items():
            with self.subTest(name):
                self.check(self.with_fallback(**fields), INCOMPLETE, 'INCOMPLETE',
                           'worker-not-ready')

    def test_executed_fallback_covers_a_capability_named_without_evidence(self):
        data = self.with_fallback()
        data['readiness'][0]['observed'].append('voice-synthesis')
        self.check(data, PASS, 'PASS')
        data['readiness'][0]['fallbacks']['voice-synthesis']['status'] = 'proposed'
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'worker-not-ready')

    def test_fallback_for_another_capability_does_not_cover_the_need(self):
        data = self.with_fallback()
        data['readiness'][0]['fallbacks'] = {'video-render': fallback()}
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'worker-not-ready')

    def test_declared_worker_without_readiness_is_incomplete(self):
        data = video()
        data['readiness'] = []
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'worker-not-ready')


class ResearchMission(OutcomeCase):
    def test_citation_exists_but_value_differs_fails(self):
        data = research()
        data['assessment'][0]['evidence'][0]['observed'] = '14.2'
        self.check(data, FAIL, 'FAIL', 'value-mismatch')

    def test_numbers_that_differ_beyond_float_precision_fail(self):
        cases = {
            'adjacent above 2**53': ('9007199254740992.0', '9007199254740993.0'),
            'integer against fraction': ('9007199254740992', '9007199254740992.5'),
            'long fraction': ('0.1000000000000000000000001', '0.1'),
            'exponent form': ('1.00000000000000000001e5', '1e5'),
            'tiny exponent': ('1e-400', '0.0'),
            'far apart exponents': ('1e-999999', '1e300'),
            'nested in a list': ('[1, 9007199254740992.0]', '[1, 9007199254740993.0]'),
            'nested in an object': ('{"p95": {"ms": 0.30000000000000004}}',
                                    '{"p95": {"ms": 0.3}}'),
            'list length': ('[1.5]', '[1.5, 1.5]'),
            'object keys': ('{"a": 1.5}', '{"b": 1.5}'),
            'deep nesting': ('[' * 400 + '1.5' + ']' * 400, '[' * 400 + '1.6' + ']' * 400),
        }
        for name, (expected, observed) in cases.items():
            with self.subTest(name):
                self.check(with_values(expected, observed), FAIL, 'FAIL', 'value-mismatch')

    def test_equal_values_pass_in_any_notation(self):
        cases = {
            'same high precision': ('9007199254740993.0', '9007199254740993.0'),
            'integer and decimal': ('121', '121.0'),
            'exponent and plain': ('1.5e3', '1500'),
            'trailing zeros': ('0.50', '0.5'),
            'signed zero': ('-0.0', '0'),
            'tiny exponent': ('1e-400', '10e-401'),
            'nested reordered object': ('{"p95": 12.40, "runs": [3, 3.0]}',
                                        '{"runs": [3.0, 3], "p95": 1.24e1}'),
            'text': ('"12.4"', '"12.4"'),
            'booleans and null': ('[true, false, null]', '[true, false, null]'),
            'deep nesting': ('[' * 400 + '1.50' + ']' * 400, '[' * 400 + '1.5' + ']' * 400),
        }
        for name, (expected, observed) in cases.items():
            with self.subTest(name):
                self.check(with_values(expected, observed), PASS, 'PASS')

    def test_booleans_text_and_null_never_equal_numbers(self):
        cases = {
            'true and one': ('true', '1'),
            'true and one point zero': ('true', '1.0'),
            'false and zero': ('false', '0'),
            'nested true and one': ('[true]', '[1]'),
            'true and false': ('true', 'false'),
            'null and zero': ('null', '0'),
            'null and false': ('null', 'false'),
            'text and number': ('"121"', '121'),
            'list and object': ('[]', '{}'),
        }
        for name, (expected, observed) in cases.items():
            with self.subTest(name):
                self.check(with_values(expected, observed), FAIL, 'FAIL', 'value-mismatch')

    def test_unknown_verdict_is_incomplete(self):
        data = research()
        data['assessment'][0]['verdict'] = 'unknown'
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'judgment-missing')

    def test_met_without_evidence_is_incomplete(self):
        data = research()
        data['assessment'][0]['evidence'] = []
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'evidence-missing')


class RecordDiscipline(OutcomeCase):
    def test_solo_mission_must_state_no_workers_explicitly(self):
        data = workshop()
        del data['plan']['workers']
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'workers-undeclared')

    def test_self_review_cannot_pass(self):
        for reviewer in ('maker-a', ' Maker-A ', ''):
            with self.subTest(reviewer):
                data = workshop()
                data['assessment'][0]['reviewer'] = reviewer
                self.check(data, INCOMPLETE, 'INCOMPLETE', 'reviewer-not-independent')

    def test_missing_producer_cannot_establish_independence(self):
        data = workshop()
        data['producers'] = []
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'producer-missing')

    def test_assessment_outside_the_plan_is_reported(self):
        data = workshop()
        data['assessment'].append(judgment('catering', [manual('menu', 'ordered')]))
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'requirement-unplanned')

    def test_requirement_needs_criterion_and_a_distinct_counterexample(self):
        for field, value in (('criterion', ''), ('counterexample', None),
                             ('counterexample', 'The agenda fits one afternoon with two breaks '),
                             ('kind', None)):
            with self.subTest(field=field, value=value):
                data = workshop()
                data['plan']['requirements'][0][field] = value
                self.check(data, INCOMPLETE, 'INCOMPLETE', 'requirement-underspecified')

    def test_missing_result_identity_is_incomplete(self):
        data = workshop()
        data['result'] = {}
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'result-identity-missing')

    def test_warnings_and_blockers(self):
        resolved = workshop()
        resolved['warnings'] = [{'text': 'room change', 'disposition': 'fixed',
                                 'resolution': 'new room confirmed'}]
        self.check(resolved, PASS, 'PASS')
        open_warning = workshop()
        open_warning['warnings'] = [{'text': 'speaker unconfirmed', 'resolution': None}]
        report = self.check(open_warning, INCOMPLETE, 'INCOMPLETE', 'warning-unresolved')
        self.assertEqual(report['counts']['warnings_unresolved'], 1)
        blocked = workshop()
        blocked['blockers'] = ['budget approval pending']
        self.check(blocked, INCOMPLETE, 'INCOMPLETE', 'blocker-open')
        silent = workshop()
        del silent['warnings']
        self.check(silent, INCOMPLETE, 'INCOMPLETE', 'section-missing')


class UsageAndInvalidRecords(OutcomeCase):
    def test_usage_errors_exit_two(self):
        for argv in ((), ('check',), ('verify', 'x.json'), ('check', 'absent.json')):
            with self.subTest(argv):
                self.assertEqual(self.run_cli(*argv)[0], USAGE)

    def test_invalid_records_exit_two_with_a_json_verdict(self):
        duplicate_ids = workshop()
        duplicate_ids['plan']['requirements'] *= 2
        double_judgment = workshop()
        double_judgment['assessment'] *= 2
        wrong_schema = dict(workshop(), schema='mission-outcome/v0')
        bad_verdict = copy.deepcopy(workshop())
        bad_verdict['assessment'][0]['verdict'] = 'mostly'
        no_requirements = workshop()
        no_requirements['plan']['requirements'] = []
        cases = {'not json': '{', 'not an object': '[]',
                 'duplicate key': '{"schema": "mission-outcome/v1", "schema": "mission-outcome/v1"}',
                 'duplicate ids': duplicate_ids, 'double judgment': double_judgment,
                 'wrong schema': wrong_schema, 'bad verdict': bad_verdict,
                 'no requirements': no_requirements}
        for name, data in cases.items():
            with self.subTest(name):
                report = self.check(data, USAGE, 'INVALID')
                self.assertTrue(report['errors'])

    def test_malformed_list_fields_do_not_become_empty(self):
        cases = {
            'producers text': lambda d: d.update(producers='maker-a'),
            'checks text': lambda d: d['plan']['requirements'][0].update(checks='container'),
            'needs text': lambda d: d['plan']['workers'][0].update(needs='video-render'),
            'needs number item': lambda d: d['plan']['workers'][0].update(needs=['video-render', 3]),
            'observed text': lambda d: d['readiness'][0].update(observed='video-render'),
            'observed object': lambda d: d['readiness'][0].update(observed=seen('video-render')),
            'observed number item': lambda d: d['readiness'][0].update(
                observed=[seen('video-render'), 3]),
            'observed blank item': lambda d: d['readiness'][0].update(observed=[' ']),
            'blockers text': lambda d: d.update(blockers='budget pending'),
            'blank blocker': lambda d: d.update(blockers=[' ']),
            'fallbacks list': lambda d: d['readiness'][0].update(fallbacks=['voice-synthesis']),
        }
        for name, mutate in cases.items():
            with self.subTest(name):
                data = video()
                mutate(data)
                self.check(data, USAGE, 'INVALID')

    def test_malformed_scalar_types_are_invalid(self):
        cases = {
            'mission number': lambda d: d.update(mission=7),
            'result id number': lambda d: d['result'].update(id=2),
            'reviewer number': lambda d: d['assessment'][0].update(reviewer=7),
            'observation list': lambda d: d['assessment'][0]['evidence'][1].update(observation=['x']),
            'probe check number': lambda d: d['assessment'][0]['evidence'][0].update(check=1),
            'check reference object': lambda d: d['checks'][0].update(reference={'log': 'x'}),
            'warning resolution number': lambda d: d.update(warnings=[{'text': 'x', 'resolution': 1}]),
            'observed capability number': lambda d: d['readiness'][0].update(
                observed=[seen('video-render', capability=3)]),
            'observed reference list': lambda d: d['readiness'][0].update(
                observed=[seen('video-render', reference=['logs/render.txt'])]),
            'observed observation true': lambda d: d['readiness'][0].update(
                observed=[seen('video-render', observation=True)]),
            'observed result number': lambda d: d['readiness'][0].update(
                observed=[seen('video-render', result=2)]),
            'fallback bare text': lambda d: d['readiness'][0].update(fallbacks={
                'voice-synthesis': 'UNAVAILABLE; no fallback has been tested'}),
            'fallback null': lambda d: d['readiness'][0].update(fallbacks={'voice-synthesis': None}),
            'fallback status unknown': lambda d: d['readiness'][0].update(fallbacks={
                'voice-synthesis': fallback(status='planned')}),
            'fallback status text case': lambda d: d['readiness'][0].update(fallbacks={
                'voice-synthesis': fallback(status='EXECUTED')}),
            'fallback reference number': lambda d: d['readiness'][0].update(fallbacks={
                'voice-synthesis': fallback(reference=3)}),
            'fallback observation list': lambda d: d['readiness'][0].update(fallbacks={
                'voice-synthesis': fallback(observation=['x'])}),
            'fallback result number': lambda d: d['readiness'][0].update(fallbacks={
                'voice-synthesis': fallback(result=2)}),
        }
        for name, mutate in cases.items():
            with self.subTest(name):
                data = video()
                mutate(data)
                self.check(data, USAGE, 'INVALID')

    def test_duplicate_readiness_is_invalid(self):
        data = video()
        data['readiness'] *= 2
        self.check(data, USAGE, 'INVALID')

    def test_result_file_outside_the_record_directory_is_invalid(self):
        for path in ('/etc/hosts', '../parser.py', 'sub/../../parser.py', '', 'C:\\parser.py'):
            with self.subTest(path):
                data = coding()
                data['result']['files'] = [{'path': path, 'sha256': 'a' * 64}]
                self.check(data, USAGE, 'INVALID')


class FailOpenEdges(OutcomeCase):
    def test_missing_or_blank_mission_title_cannot_pass(self):
        for value in (None, ' '):
            with self.subTest(value):
                data = workshop()
                data['mission'] = value
                self.check(data, INCOMPLETE, 'INCOMPLETE', 'mission-missing')

    def test_declared_worker_needs_cannot_be_empty(self):
        for needs in ([], None):
            with self.subTest(needs):
                data = video()
                data['plan']['workers'][0]['needs'] = needs
                self.check(data, INCOMPLETE, 'INCOMPLETE', 'worker-needs-missing')

    def test_declared_workers_need_an_explicit_readiness_section(self):
        data = video()
        del data['readiness']
        self.check(data, INCOMPLETE, 'INCOMPLETE', 'section-missing')

    def test_one_sided_expected_or_observed_is_incomplete(self):
        for key in ('expected', 'observed'):
            with self.subTest(key):
                data = research()
                del data['assessment'][0]['evidence'][0][key]
                self.check(data, INCOMPLETE, 'INCOMPLETE', 'evidence-incomplete')

    def test_probe_needs_a_real_referenced_check(self):
        absent = research()
        absent['assessment'][0]['evidence'] = [probe('table-diff')]
        self.check(absent, INCOMPLETE, 'INCOMPLETE', 'evidence-incomplete')
        unreferenced = research()
        unreferenced['checks'] = [dict(check('table-diff'), reference=' ')]
        unreferenced['assessment'][0]['evidence'] = [probe('table-diff')]
        self.check(unreferenced, INCOMPLETE, 'INCOMPLETE', 'evidence-incomplete')
        omitted = research()
        omitted['checks'] = [check('table-diff')]
        omitted['assessment'][0]['evidence'] = [{'type': 'probe', 'result': RESULT}]
        self.check(omitted, INCOMPLETE, 'INCOMPLETE', 'evidence-incomplete')


class FileSafety(OutcomeCase):
    def listed(self, path, content=b'def parse(): ...\n'):
        data = coding()
        data['result']['files'] = [{'path': path, 'sha256': hashlib.sha256(content).hexdigest()}]
        return data

    def test_symlinked_result_file_is_refused(self):
        (self.dir / 'real.py').write_bytes(b'def parse(): ...\n')
        (self.dir / 'parser.py').symlink_to(self.dir / 'real.py')
        self.check(self.listed('parser.py'), INCOMPLETE, 'INCOMPLETE', 'result-drift')

    def test_result_file_below_a_symlinked_directory_is_refused(self):
        (self.dir / 'real').mkdir()
        (self.dir / 'real/parser.py').write_bytes(b'def parse(): ...\n')
        (self.dir / 'link').symlink_to(self.dir / 'real', target_is_directory=True)
        self.check(self.listed('link/parser.py'), INCOMPLETE, 'INCOMPLETE', 'result-drift')

    def test_special_result_files_do_not_block(self):
        os.mkfifo(self.dir / 'pipe')
        (self.dir / 'folder').mkdir()
        for path in ('pipe', 'folder'):
            with self.subTest(path):
                self.check(self.listed(path), INCOMPLETE, 'INCOMPLETE', 'result-drift')

    def test_record_that_is_a_pipe_or_directory_is_invalid_without_blocking(self):
        os.mkfifo(self.dir / 'record.fifo')
        for name in ('record.fifo', '.'):
            with self.subTest(name):
                exit_code, stdout = self.run_cli('check', str(self.dir / name))
                self.assertEqual(exit_code, USAGE, stdout)
                self.assertEqual(json.loads(stdout)['verdict'], 'INVALID')

    def test_oversized_record_is_invalid(self):
        data = workshop()
        data['padding'] = 'x' * 1_000_001
        self.check(data, USAGE, 'INVALID')


class MalformedData(OutcomeCase):
    def with_extra(self, token):
        return json.dumps(workshop()).replace('"blockers": []', f'"blockers": [], "extra": {token}')

    def test_result_path_without_a_file_name_or_with_nul_is_invalid(self):
        for path in ('.', './', 'parser\x00.py', None):
            with self.subTest(path):
                data = coding()
                data['result']['files'] = [{'path': path, 'sha256': 'a' * 64}]
                report = self.check(data, USAGE, 'INVALID')
                self.assertTrue(report['errors'])

    def test_nonfinite_and_oversized_numbers_are_invalid(self):
        for token in ('NaN', 'Infinity', '-Infinity', '1e999', '-1e999', '1' * 5000,
                      '1' * 5000 + '.5', '1e99999999999999999999', '1e-99999999999999999999'):
            with self.subTest(token[:12]):
                self.check(self.with_extra(token), USAGE, 'INVALID')

    def test_extreme_exponents_are_compared_without_expansion(self):
        for expected, observed, exit_code, verdict in (
                ('1e-999999999', '1.0e-999999999', PASS, 'PASS'),
                ('1e-999999999', '1e-999999998', FAIL, 'FAIL'),
                ('1e-999999999', '1' + '0' * 300, FAIL, 'FAIL')):
            with self.subTest(expected=expected, observed=observed[:12]):
                self.check(with_values(expected, observed), exit_code, verdict)

    def test_overly_deep_nesting_is_invalid(self):
        report = self.check(self.with_extra('[' * 100_000 + ']' * 100_000), USAGE, 'INVALID')
        self.assertIn('nested too deeply', report['errors'][0])

    def test_parser_recursion_failure_is_still_reported_as_too_deep(self):
        path = self.dir / 'outcome.json'
        path.write_text(json.dumps(workshop()), encoding='utf-8')
        with mock.patch.object(outcome.json, 'loads', side_effect=RecursionError):
            with self.assertRaisesRegex(outcome.InvalidRecord, 'nested too deeply'):
                outcome.load_record(path)

    def test_repeated_warning_ids_are_invalid(self):
        data = workshop()
        data['warnings'] = [{'id': 'w1', 'text': 'room change', 'resolution': 'confirmed'},
                            {'id': ' w1 ', 'text': 'speaker late', 'resolution': 'rebooked'}]
        self.check(data, USAGE, 'INVALID')


def arrays(count):
    return '[' * count + ']' * count


def objects(count):
    return '{"k":' * (count - 1) + '{}' + '}' * (count - 1)


def mixed(count):
    """Alternating arrays and objects, count containers deep."""
    pairs, odd = divmod(count, 2)
    return '[{"k":' * pairs + ('[]' if odd else 'null') + '}]' * pairs


class NestingLimit(OutcomeCase):
    """At most 512 arrays and objects may be open at once, the record object included.

    The record object is the first open container, so a value placed directly in it may add
    511 more. Every expected verdict is written by hand.
    """

    def with_extra(self, token):
        return json.dumps(workshop()).replace('"blockers": []', f'"blockers": [], "extra": {token}')

    def invalid(self, text, reason):
        report = self.check(text, USAGE, 'INVALID')
        self.assertIn(reason, report['errors'][0])

    def test_limit_is_512_open_containers(self):
        self.assertEqual(outcome.MAX_OPEN_CONTAINERS, 512)

    def test_ignored_field_at_the_limit_passes_and_one_more_is_invalid(self):
        for name, build in (('arrays', arrays), ('objects', objects), ('mixed', mixed)):
            with self.subTest(name, depth=512):
                self.check(self.with_extra(build(511)), PASS, 'PASS')
            with self.subTest(name, depth=513):
                self.invalid(self.with_extra(build(512)), 'nested too deeply')

    def test_loader_boundary_in_process(self):
        path = self.dir / 'outcome.json'
        for build in (arrays, objects):
            path.write_text(self.with_extra(build(511)), encoding='utf-8')
            self.assertEqual(outcome.load_record(path)['schema'], 'mission-outcome/v1')
            path.write_text(self.with_extra(build(512)), encoding='utf-8')
            with self.assertRaisesRegex(outcome.InvalidRecord, 'nested too deeply'):
                outcome.load_record(path)

    def test_assessment_values_share_the_limit(self):
        # An evidence value sits below five open containers, so it may add 507 more.
        self.check(with_values('[' * 507 + '1.50' + ']' * 507, '[' * 507 + '1.5' + ']' * 507),
                   PASS, 'PASS')
        self.check(with_values('[' * 507 + '1.5' + ']' * 507, '[' * 507 + '1.6' + ']' * 507),
                   FAIL, 'FAIL', 'value-mismatch')
        self.invalid(with_values(arrays(508), arrays(508)), 'nested too deeply')
        self.invalid(with_values('1', objects(508)), 'nested too deeply')

    def test_containers_that_are_not_open_together_do_not_add_up(self):
        self.check(self.with_extra('[' + ', '.join(['[{}]'] * 2000) + ']'), PASS, 'PASS')

    def test_delimiters_inside_text_are_not_counted(self):
        cases = {
            'brackets in a value': '"' + '[' * 600 + '"',
            'braces in a value': '"' + '{' * 600 + '"',
            'brackets in a key': '{"' + '[{' * 300 + '": 1}',
            'after an escaped quote': '"\\"' + '[' * 600 + '"',
            'after an escaped backslash and quote': '"\\\\\\"' + '[' * 600 + '"',
            'unicode escape before brackets': '"\\u005b' + '[' * 600 + '"',
        }
        for name, token in cases.items():
            with self.subTest(name):
                self.check(self.with_extra(token), PASS, 'PASS')

    def test_text_ending_in_an_escaped_backslash_closes_before_real_nesting(self):
        # "\\" is one backslash and a closed string, so the arrays after it are real.
        self.check(self.with_extra('["\\\\", ' + arrays(510) + ']'), PASS, 'PASS')
        self.invalid(self.with_extra('["\\\\", ' + arrays(511) + ']'), 'nested too deeply')
        self.invalid(self.with_extra('["a]]]]", ' + arrays(511) + ']'), 'nested too deeply')

    def test_over_limit_input_is_too_deep_even_when_malformed(self):
        cases = {
            'never closed': '[' * 600,
            'wrong closers': '[' * 600 + '}' * 600,
            'bare word inside': '[' * 600 + 'oops' + ']' * 600,
            'repeated key inside': '[' * 600 + '{"a": 1, "a": 2}' + ']' * 600,
            'nonfinite number inside': '[' * 600 + 'NaN' + ']' * 600,
        }
        for name, token in cases.items():
            with self.subTest(name):
                self.invalid(self.with_extra(token), 'nested too deeply')

    def test_malformed_input_within_the_limit_is_not_valid_json(self):
        cases = {
            'never closed': '[' * 511,
            'wrong closers': '[' * 511 + '}' * 511,
            'closers with nothing open': ']' * 600,
            'unclosed text hiding brackets': '"' + '[' * 600,
            'unclosed text ending in a backslash': '"' + '[' * 600 + '\\',
        }
        for name, token in cases.items():
            with self.subTest(name):
                self.invalid(self.with_extra(token), 'not valid JSON')
        path = self.dir / 'bare.json'
        path.write_text(']' * 600 + '[' * 512 + ']' * 512, encoding='utf-8')
        exit_code, stdout = self.run_cli('check', str(path))
        self.assertEqual(exit_code, USAGE, stdout)
        self.assertIn('not valid JSON', json.loads(stdout)['errors'][0])


class TruthfulVerdicts(OutcomeCase):
    def stale_not_met(self):
        data = coding()
        data['assessment'][1] = dict(judgment(
            'parse-boundary', [manual('ran maximum input', 'overflow error raised')], 'not_met'),
            result='candidate-1')
        return data

    def test_not_met_judgment_of_an_older_result_is_incomplete(self):
        report = self.check(self.stale_not_met(), INCOMPLETE, 'INCOMPLETE', 'judgment-stale')
        self.assertNotIn('requirement-not-met', [f['code'] for f in report['findings']])
        self.assertEqual(report['counts']['not_met'], 0)
        self.assertEqual(report['counts']['unresolved'], 1)

    def test_current_failed_check_dominates_a_stale_judgment(self):
        data = self.stale_not_met()
        data['checks'] = [check('unit', 'failed')]
        self.check(data, FAIL, 'FAIL', 'check-failed')

    def test_planned_check_without_a_reference_is_not_counted_as_passed(self):
        data = coding()
        data['checks'][0]['reference'] = ' '
        report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'check-missing')
        self.assertEqual(report['counts']['checks_planned'], 1)
        self.assertEqual(report['counts']['checks_passed'], 0)
        self.assertEqual(report['counts']['met'], 0)

    def test_repeated_planned_check_id_is_reported_once(self):
        data = coding()
        data['plan']['requirements'][0]['checks'] = ['unit', ' unit ']
        data['checks'] = []
        report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'check-missing')
        own = [f for f in report['findings']
               if f['code'] == 'check-missing' and f['subject'] == 'parse-valid']
        self.assertEqual(len(own), 1)
        self.assertEqual(report['counts']['checks_planned'], 1)

    def test_blank_warning_resolution_stays_unresolved_with_a_subject_and_detail(self):
        data = workshop()
        data['warnings'] = [{'text': ' ', 'resolution': ' '}]
        report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'warning-unresolved')
        self.assertTrue(all(f['subject'] and f['detail'] for f in report['findings']))

    def test_unresolved_disposition_is_not_inferred_from_free_text(self):
        data = workshop()
        data['warnings'] = [{'text': 'speaker unconfirmed', 'resolution': 'unresolved'}]
        report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'warning-unresolved')
        self.assertEqual(report['counts']['warnings_unresolved'], 1)

    def test_explicit_unresolved_disposition_is_incomplete(self):
        data = workshop()
        data['warnings'] = [{'text': 'speaker unconfirmed', 'disposition': 'unresolved',
                             'resolution': 'still waiting for a reply'}]
        report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'warning-unresolved')
        self.assertEqual(report['counts']['warnings_unresolved'], 1)

    def test_closing_dispositions_with_reasons_pass(self):
        for disposition in ('fixed', 'accepted', 'out_of_scope'):
            with self.subTest(disposition):
                data = workshop()
                data['warnings'] = [{'text': 'speaker unconfirmed', 'disposition': disposition,
                                     'resolution': 'speaker confirmed by email'}]
                report = self.check(data, PASS, 'PASS')
                self.assertEqual(report['counts']['warnings_unresolved'], 0)

    def test_closing_disposition_needs_text_and_reason(self):
        for name, warning in (
                ('blank reason', {'text': 'room change', 'disposition': 'fixed', 'resolution': ' '}),
                ('no reason', {'text': 'room change', 'disposition': 'accepted'}),
                ('blank text', {'text': ' ', 'disposition': 'fixed', 'resolution': 'rebooked'}),
                ('no text', {'disposition': 'out_of_scope', 'resolution': 'later phase'})):
            with self.subTest(name):
                data = workshop()
                data['warnings'] = [warning]
                report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'warning-unresolved')
                self.assertEqual(report['counts']['warnings_unresolved'], 1)

    def test_unknown_disposition_is_invalid(self):
        for value in ('resolved', 'Fixed', 7, ['fixed']):
            with self.subTest(value=value):
                data = workshop()
                data['warnings'] = [{'text': 'room change', 'disposition': value,
                                     'resolution': 'rebooked'}]
                self.check(data, USAGE, 'INVALID')

    def test_each_open_warning_is_counted_once(self):
        data = workshop()
        data['warnings'] = [
            {'id': 'w1', 'text': 'room change', 'disposition': 'fixed', 'resolution': 'rebooked'},
            {'id': 'w2', 'text': 'speaker unconfirmed', 'resolution': 'unresolved'},
            {'id': 'w3', 'text': 'catering late', 'disposition': 'unresolved', 'resolution': ' '}]
        report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'warning-unresolved')
        self.assertEqual(report['counts']['warnings_unresolved'], 2)
        subjects = [f['subject'] for f in report['findings'] if f['code'] == 'warning-unresolved']
        self.assertEqual(subjects, ['w2', 'w3'])


class RequirementTally(OutcomeCase):
    """A requirement state reflects only findings raised while that requirement was judged."""

    def states(self, report):
        return {item['id']: item['state'] for item in report['requirements']}

    def test_unrelated_failed_check_named_like_a_requirement_leaves_it_met(self):
        data = video()
        data['checks'].append(check('narration', 'failed'))
        report = self.check(data, FAIL, 'FAIL', 'check-failed')
        self.assertEqual(self.states(report), {'right-film': 'met', 'narration': 'met'})
        self.assertEqual(report['counts']['met'], 2)
        self.assertEqual(report['counts']['not_met'], 0)
        self.assertEqual(report['counts']['checks_failed'], 1)
        self.assertIn('narration', [f['subject'] for f in report['findings']
                                    if f['code'] == 'check-failed'])

    def test_warning_named_like_a_requirement_leaves_it_met(self):
        data = video()
        data['warnings'] = [{'id': 'narration', 'text': 'music licence pending'}]
        report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'warning-unresolved')
        self.assertEqual(self.states(report)['narration'], 'met')
        self.assertEqual(report['counts']['unresolved'], 0)
        self.assertEqual(report['counts']['warnings_unresolved'], 1)

    def test_readiness_named_like_a_requirement_leaves_it_met(self):
        data = video()
        data['plan']['workers'].append({'id': 'right-film', 'needs': ['colour-grade']})
        data['readiness'].append({'worker': 'narration', 'observed': []})
        report = self.check(data, INCOMPLETE, 'INCOMPLETE', 'worker-unplanned')
        codes = {f['subject']: f['code'] for f in report['findings']}
        self.assertEqual(codes, {'right-film': 'worker-not-ready',
                                 'narration': 'worker-unplanned'})
        self.assertEqual(self.states(report), {'right-film': 'met', 'narration': 'met'})

    def test_declared_failed_check_still_fails_its_own_requirement(self):
        data = video()
        data['checks'][1] = check('audio-stream', 'failed')
        data['checks'].append(check('right-film', 'failed'))
        report = self.check(data, FAIL, 'FAIL', 'check-failed')
        self.assertEqual(self.states(report), {'right-film': 'met', 'narration': 'not_met'})
        self.assertEqual(report['counts']['not_met'], 1)
        self.assertEqual(report['counts']['checks_failed'], 2)
        self.assertEqual(report['counts']['checks_passed'], 1)

    def test_requirement_own_gap_stays_unresolved_beside_a_colliding_failure(self):
        data = video()
        data['assessment'][1]['verdict'] = 'unknown'
        data['checks'].append(check('right-film', 'failed'))
        report = self.check(data, FAIL, 'FAIL', 'judgment-missing')
        self.assertEqual(self.states(report), {'right-film': 'met', 'narration': 'unresolved'})


if __name__ == '__main__':
    unittest.main()
