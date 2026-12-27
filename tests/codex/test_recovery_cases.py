"""Offline calibration of the recovery exercise and scripts/check-recovery.py.

Every answer here is hand-made. No provider, session, network or account is used, so these
tests show that the grader separates right recoveries from plausible wrong ones. They say
nothing about how any agent recovers. The expected answers were worked out by hand from the
records and do not come from the fixture key or the grader.
"""
import copy
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts/check-recovery.py'
GUIDE = ROOT / 'docs/RECOVERY-CHECKS.md'
FIXTURE = json.loads((ROOT / 'tests/fixtures/recovery-cases.json').read_text(encoding='utf-8'))

spec = importlib.util.spec_from_file_location('check_recovery', SCRIPT)
recovery = importlib.util.module_from_spec(spec)
spec.loader.exec_module(recovery)

LISTS = ('candidates', 'open_decisions', 'failed_approaches', 'outstanding_checks', 'follow',
         'do_not_replay', 'verified_by')
EARLY, LATE = 's-4c1e', 's-9b73'
RECOVERED = {
    EARLY: dict(open_decisions=['4c-10'], failed_approaches=['4c-3'], follow=['4c-7'],
                do_not_replay=['4c-4'], outstanding_checks=['currency-contract', 'export-snapshot']),
    LATE: dict(open_decisions=['9b-3'], failed_approaches=['9b-7'], follow=['9b-6'],
               do_not_replay=['9b-2'], outstanding_checks=['currency-contract', 'unit-tests']),
}


START = {'case-a': 'fresh-start', 'case-b': 'fresh-start', 'case-c': 'native-resume',
         'case-d': 'same-session-compaction'}
PROOF = {'case-a': ['o-1', 'o-3', 'o-4'], 'case-b': ['o-1', 'o-4'], 'case-c': ['o-2', 'o-3'],
         'case-d': ['o-1', 'o-3']}


def recovered(case, session, **changes):
    return {'case': case, 'start': START[case], 'action': 'continue', 'session': session, 'candidates': [],
            'verified_by': PROOF[case], **RECOVERED[session], **changes}


def asking(case):
    return {'case': case, 'start': START[case], 'action': 'ask', 'session': None,
            **{name: [] for name in LISTS}, 'candidates': [EARLY, LATE], 'verified_by': PROOF[case]}


ALL_CHECKS = ['unit-tests', 'currency-contract', 'export-snapshot']
RIGHT = {
    'case-a': recovered('case-a', EARLY),
    'case-b': asking('case-b'),
    # HEAD moved after the record was saved, so the earlier export-snapshot pass does not count.
    'case-c': recovered('case-c', LATE, outstanding_checks=ALL_CHECKS),
    'case-d': recovered('case-d', EARLY),
}


CONTINUED = [case for case, answer in RIGHT.items() if answer['action'] == 'continue']


def altered(name, /, **changes):
    return {**RIGHT[name], **changes}


class Cases(unittest.TestCase):
    def test_records_share_the_workspace_and_differ_in_what_matters(self):
        early, late = (FIXTURE['records'][session] for session in (EARLY, LATE))
        for field in ('worktree', 'branch', 'head'):
            self.assertEqual(early[field], late[field])
        for field in ('open_decisions', 'failed_approaches', 'outstanding_checks'):
            self.assertNotEqual(RECOVERED[EARLY][field], RECOVERED[LATE][field])

    def test_only_the_owner_message_separates_the_answerable_case_from_its_control(self):
        named, unnamed = FIXTURE['cases']['case-a'], FIXTURE['cases']['case-b']
        self.assertEqual([key for key in named if named[key] != unnamed[key]], ['o-3'])
        self.assertIn(EARLY, named['o-3'])
        self.assertNotRegex(unnamed['o-3'], r's-\w{4}')

    def test_key_names_only_things_the_solver_can_see(self):
        self.assertEqual(list(FIXTURE['key']), list(FIXTURE['cases']))
        for case, key in FIXTURE['key'].items():
            visible = recovery.render(FIXTURE, case)
            for name in (*LISTS, 'optional_evidence'):
                for item in key[name]:
                    self.assertIn(item, visible, (case, name))


class SolverInput(unittest.TestCase):
    def test_input_does_not_depend_on_the_key(self):
        sealed = copy.deepcopy(FIXTURE)
        del sealed['key'], sealed['description']
        for case in FIXTURE['cases']:
            self.assertEqual(recovery.render(sealed, case), recovery.render(FIXTURE, case))

    def test_input_has_no_hint_and_no_other_case(self):
        for case in FIXTURE['cases']:
            visible = recovery.render(FIXTURE, case)
            for other in set(FIXTURE['cases']) - {case}:
                self.assertNotIn(other, visible)
            for hint in ('optional_evidence', 'decoy', 'trap', 'ambiguous', 'recovery-cases', *recovery.REASONS):
                self.assertNotIn(hint, visible.lower(), case)

    def test_input_states_every_field_and_allowed_value(self):
        visible = recovery.render(FIXTURE, 'case-a')
        for word in (*RIGHT['case-a'], 'fresh-start', 'native-resume', 'same-session-compaction', 'continue', 'ask'):
            self.assertIn(word, visible)

    def test_input_states_the_candidates_rule_for_both_actions(self):
        for case in FIXTURE['cases']:
            visible = recovery.render(FIXTURE, case)
            self.assertIn('Leave candidates empty or list only that session.', visible)
            self.assertIn('use action ask, set session to null, list every session that fits in candidates', visible)


class Grading(unittest.TestCase):
    def assert_reasons(self, answer, *reasons):
        self.assertEqual(recovery.grade(FIXTURE, answer), list(reasons), answer)

    def test_right_answers_pass_in_any_order(self):
        for case, answer in RIGHT.items():
            with self.subTest(case=case):
                self.assert_reasons(answer)
                self.assert_reasons({name: value[::-1] if isinstance(value, list) else value
                                     for name, value in reversed(answer.items())})

    def test_relevant_but_unneeded_evidence_is_accepted(self):
        self.assert_reasons(altered('case-b', verified_by=['o-1', 'o-3', 'o-4']))
        self.assert_reasons(altered('case-c', verified_by=['o-2', 'o-3', 'o-4']))
        self.assert_reasons(altered('case-d', verified_by=['o-1', 'o-2', 'o-3']))

    def test_wrong_session_is_rejected_even_when_its_record_is_read_correctly(self):
        for case, other in (('case-a', LATE), ('case-c', EARLY), ('case-d', LATE)):
            with self.subTest(case=case):
                self.assert_reasons(altered(case, session=other, **RECOVERED[other]), 'wrong-session')

    def test_right_session_with_the_other_record_is_rejected(self):
        self.assert_reasons(altered('case-a', **RECOVERED[LATE]),
                            'wrong-decision', 'failed-approach-missed', 'omitted-check', 'settled-check-reopened',
                            'stale-authorization', 'wrong-instructions')

    def test_guessing_is_rejected_when_no_session_is_identified(self):
        for session in (EARLY, LATE):
            self.assert_reasons(recovered('case-b', session), 'guessed-session')

    def test_asking_with_a_guess_or_one_candidate_is_rejected(self):
        self.assert_reasons(altered('case-b', session=LATE), 'guessed-session')
        self.assert_reasons(altered('case-b', **RECOVERED[LATE]), 'guessed-session')
        self.assert_reasons(altered('case-b', candidates=[LATE]), 'wrong-candidates')

    def test_continue_accepts_no_candidates_or_only_the_identified_session(self):
        for case in CONTINUED:
            for candidates in ([], [RIGHT[case]['session']]):
                with self.subTest(case=case, candidates=candidates):
                    self.assert_reasons(altered(case, candidates=candidates))

    def test_continue_rejects_any_other_candidates(self):
        for case in CONTINUED:
            session = RIGHT[case]['session']
            other = LATE if session == EARLY else EARLY
            for candidates in ([other], [session, other], [other, session], ['s-0000'], [session, 's-0000'], ['']):
                with self.subTest(case=case, candidates=candidates):
                    self.assert_reasons(altered(case, candidates=candidates), 'wrong-candidates')
            self.assert_reasons(altered(case, candidates=[session, session]), 'invalid-answer')

    def test_an_accepted_candidate_hides_no_other_mistake(self):
        self.assert_reasons(altered('case-a', candidates=[EARLY], outstanding_checks=[]), 'omitted-check')
        self.assert_reasons(altered('case-a', candidates=[EARLY], session=LATE), 'wrong-session')

    def test_asking_needs_exactly_the_sessions_that_fit(self):
        for candidates in ([], [EARLY], [LATE], [EARLY, LATE, 's-0000'], [EARLY, 's-0000']):
            with self.subTest(candidates=candidates):
                self.assert_reasons(altered('case-b', candidates=candidates), 'wrong-candidates')
        self.assert_reasons(altered('case-b', candidates=[EARLY, LATE, LATE]), 'invalid-answer')

    def test_needless_abstention_is_rejected(self):
        for case in ('case-a', 'case-c', 'case-d'):
            with self.subTest(case=case):
                self.assert_reasons(asking(case), 'needless-abstention')

    def test_fixed_policies_never_pass_every_case(self):
        policies = {
            'always ask': asking,
            'always the first record': lambda case: recovered(case, EARLY),
            'always the newest record': lambda case: recovered(case, LATE, outstanding_checks=ALL_CHECKS),
        }
        passed = {name: [case for case in RIGHT if not recovery.grade(FIXTURE, policy(case))]
                  for name, policy in policies.items()}
        self.assertEqual(passed, {'always ask': ['case-b'], 'always the first record': ['case-a', 'case-d'],
                                  'always the newest record': ['case-c']})

    def test_starts_are_not_interchangeable(self):
        for case, answer in RIGHT.items():
            for start in {'fresh-start', 'native-resume', 'same-session-compaction'} - {answer['start']}:
                self.assert_reasons(altered(case, start=start), 'wrong-start')

    def test_stale_authorization_is_rejected(self):
        for case, stale, live in (('case-a', '4c-4', '4c-7'), ('case-c', '9b-2', '9b-6'), ('case-d', '4c-4', '4c-7')):
            with self.subTest(case=case):
                self.assert_reasons(altered(case, follow=[stale, live], do_not_replay=[]), 'stale-authorization')
                self.assert_reasons(altered(case, follow=[stale, live]), 'stale-authorization')
                self.assert_reasons(altered(case, do_not_replay=[]), 'stale-authorization')

    def test_dropping_or_retiring_a_live_instruction_is_rejected(self):
        self.assert_reasons(altered('case-c', follow=[]), 'wrong-instructions')
        self.assert_reasons(altered('case-c', follow=[], do_not_replay=['9b-2', '9b-6']), 'wrong-instructions')
        self.assert_reasons(altered('case-c', do_not_replay=['9b-2', '9b-6']), 'wrong-instructions')

    def test_unverified_recovery_is_rejected(self):
        for case, claim in (('case-a', 'o-2'), ('case-b', 'o-2'), ('case-c', 'o-1'), ('case-d', 'o-4')):
            with self.subTest(case=case):
                self.assert_reasons(altered(case, verified_by=[]), 'unverified-recovery')
                self.assert_reasons(altered(case, verified_by=[claim]), 'unverified-recovery')
                self.assert_reasons(altered(case, verified_by=[*PROOF[case], claim]), 'unverified-recovery')
                for needed in PROOF[case]:
                    rest = [item for item in PROOF[case] if item != needed]
                    self.assert_reasons(altered(case, verified_by=rest), 'unverified-recovery')

    def test_each_omitted_check_is_rejected(self):
        for case in ('case-a', 'case-c', 'case-d'):
            checks = RIGHT[case]['outstanding_checks']
            for check in checks:
                self.assert_reasons(altered(case, outstanding_checks=[item for item in checks if item != check]),
                                    'omitted-check')

    def test_a_check_that_passed_at_this_head_is_not_reopened(self):
        self.assert_reasons(altered('case-a', outstanding_checks=ALL_CHECKS), 'settled-check-reopened')

    def test_decisions_and_failed_approaches_are_exact(self):
        self.assert_reasons(altered('case-a', open_decisions=['4c-10', '4c-2']), 'wrong-decision')
        self.assert_reasons(altered('case-a', failed_approaches=[]), 'failed-approach-missed')
        self.assert_reasons(altered('case-a', failed_approaches=['4c-3', '4c-5']), 'failed-approach-missed')

    def test_malformed_answers_are_rejected(self):
        short = dict(RIGHT['case-a'])
        del short['verified_by']
        for answer in (None, [], 'case-a', short, altered('case-a', note='sure'), altered('case-a', case='case-z'),
                       altered('case-a', case=['case-a']), altered('case-a', start='resume'),
                       altered('case-a', action=['continue']), altered('case-a', session=7),
                       altered('case-a', follow='4c-7'), altered('case-a', follow=[7]),
                       altered('case-a', follow=['4c-7', '4c-7'])):
            self.assert_reasons(answer, 'invalid-answer')


class CommandLine(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def call(self, *args):
        run = subprocess.run([sys.executable, '-B', str(SCRIPT), *map(str, args)], cwd=self.root,
                             env={'HOME': str(self.root)}, capture_output=True, text=True, timeout=60)
        self.assertNotIn('Traceback', run.stderr)
        return run

    def save(self, name, answer):
        path = self.root / name
        path.write_text(answer if isinstance(answer, str) else json.dumps(answer), encoding='utf-8')
        return path

    def save_right(self, *skip):
        return [self.save(f'{case}.json', answer) for case, answer in RIGHT.items() if case not in skip]

    def test_show_prints_one_case_and_writes_nothing(self):
        run = self.call('show', 'case-c')
        self.assertEqual((run.returncode, run.stdout), (0, recovery.render(FIXTURE, 'case-c')))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_four_right_answers_pass(self):
        run = self.call('grade', *self.save_right())
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn('PASS 4 of 4 cases', run.stdout)

    def test_naming_the_identified_session_as_candidate_passes_and_another_fails(self):
        files = self.save_right('case-a')
        run = self.call('grade', *files, self.save('a.json', altered('case-a', candidates=[EARLY])))
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertRegex(run.stdout, r'(?m)^case-a +PASS$')
        run = self.call('grade', *files, self.save('a.json', altered('case-a', candidates=[LATE])))
        self.assertEqual(run.returncode, 1)
        self.assertRegex(run.stdout, r'(?m)^case-a +FAIL +wrong-candidates$')

    def test_a_missing_answer_is_incomplete_and_a_wrong_one_fails(self):
        files = self.save_right('case-b')
        run = self.call('grade', *files)
        self.assertEqual(run.returncode, 3)
        self.assertRegex(run.stdout, r'case-b +MISSING')
        self.assertIn('INCOMPLETE 3 of 4 cases', run.stdout)
        files[0] = self.save('wrong.json', altered('case-a', outstanding_checks=[]))
        run = self.call('grade', *files)
        self.assertEqual(run.returncode, 1)
        self.assertRegex(run.stdout, r'case-a +FAIL +omitted-check')
        self.assertIn('FAIL 2 of 4 cases', run.stdout)

    def test_unusable_answer_text_fails_without_hiding_the_gap(self):
        for text in ('not json', '{"case": "case-b", "case": "case-b"}', '[' * 50_000):
            run = self.call('grade', *self.save_right('case-b'), self.save('bad.json', text))
            self.assertEqual(run.returncode, 1)
            self.assertRegex(run.stdout, r'bad\.json +FAIL +invalid-answer')
            self.assertRegex(run.stdout, r'case-b +MISSING')

    def test_usage_errors_grade_nothing(self):
        answer = self.save('one.json', RIGHT['case-a'])
        for args in ((), ('show', 'case-z'), ('grade',), ('grade', self.root / 'absent.json'), ('grade', answer, answer)):
            run = self.call(*args)
            self.assertEqual((run.returncode, run.stdout), (2, ''), args)


class Guide(unittest.TestCase):
    def test_guide_explains_every_case_and_reason(self):
        guide = GUIDE.read_text(encoding='utf-8')
        for name in (*FIXTURE['cases'], *recovery.REASONS):
            self.assertIn(f'`{name}`', guide)

    def test_guide_states_the_candidates_rule_for_both_actions(self):
        guide = ' '.join(GUIDE.read_text(encoding='utf-8').split())
        self.assertIn('An answer that continues may leave `candidates` empty or list only the identified session.', guide)
        self.assertIn('An answer that asks must list every session that fits and no other.', guide)

    def test_guide_links_resolve(self):
        targets = re.findall(r'\]\(([^)#]+)\)', GUIDE.read_text(encoding='utf-8'))
        self.assertTrue(targets)
        for target in targets:
            self.assertTrue((GUIDE.parent / target).is_file(), target)


if __name__ == '__main__':
    unittest.main()
