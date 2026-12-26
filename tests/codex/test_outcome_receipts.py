"""Executable tests for the explicit receipts mode of the mission outcome gate.

`outcome.py check FILE --receipts MANIFEST` verifies recorded checks with the receipt verifier
of the sibling verified-handoff skill. The fixture is genuine. A disposable Git repository is
committed once, real receipts are recorded on that commit with the shipped recorder, and each
test works on its own copy of that evidence. Expected verdicts are written by hand here.
Git runs with a disposable home and no personal or system configuration.
"""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

REPO = Path(__file__).resolve().parents[2]
SKILLS = REPO / '.claude/skills'
OUTCOME = SKILLS / 'delivery/scripts/outcome.py'
EVIDENCE = SKILLS / 'verified-handoff/scripts/evidence.py'
REFERENCE = SKILLS / 'delivery/references/outcome.md'
PASS, FAIL, USAGE, INCOMPLETE = 0, 1, 2, 3
OTHER_SHA = 'a' * 40
LEGACY_KEYS = ['schema', 'verdict', 'mission', 'result', 'counts', 'requirements', 'findings',
               'limits']
PASSING = ['-c', 'print("checked")']
FAILING = ['-c', 'raise SystemExit(1)']


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2), encoding='utf-8')


class ReceiptFixture(unittest.TestCase):
    """One committed repository with real receipts, built once and copied per test."""

    root: Path | None = None

    @classmethod
    def setUpClass(cls):
        if ReceiptFixture.root is None:
            ReceiptFixture.build()

    @classmethod
    def build(cls):
        cls.root = Path(tempfile.mkdtemp(prefix='outcome-receipts-')).resolve()
        unittest.addModuleCleanup(shutil.rmtree, cls.root, True)
        home = cls.root / 'home'
        home.mkdir()
        cls.env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        cls.env.update(HOME=str(home), GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull)
        cls.repo = cls.root / 'repo'
        cls.repo.mkdir()
        (cls.repo / 'module.py').write_text('VALUE = 1\n', encoding='utf-8')
        identity = ['-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                    '-c', 'commit.gpgsign=false']
        cls.git('init', '--quiet')
        cls.git('add', 'module.py')
        cls.git(*identity, 'commit', '--quiet', '-m', 'fixture')
        cls.sha = cls.git('rev-parse', 'HEAD').strip()
        cls.evidence = cls.root / 'evidence'
        cls.evidence.mkdir()
        cls.record_receipt('unit', PASSING, 0)
        cls.record_receipt('lint', PASSING, 0)
        cls.record_receipt('broken', FAILING, 1)

    @classmethod
    def git(cls, *args: str) -> str:
        return subprocess.run(['git', '-C', str(cls.repo), *args], env=cls.env, check=True,
                              capture_output=True, text=True).stdout

    @classmethod
    def record_receipt(cls, label: str, args: list[str], expected_exit: int) -> None:
        done = subprocess.run(
            [sys.executable, '-B', str(EVIDENCE), 'run', '--cwd', str(cls.repo),
             '--out-dir', str(cls.evidence / label), '--label', label,
             '--expected-sha', cls.sha, '--', sys.executable, *args],
            env=cls.env, capture_output=True, text=True)
        if done.returncode != expected_exit:
            raise AssertionError(f'recorder exit {done.returncode}: {done.stdout}{done.stderr}')

    def setUp(self):
        self.work = Path(tempfile.mkdtemp(prefix='outcome-receipts-case-')).resolve()
        self.addCleanup(shutil.rmtree, self.work, True)
        self.evidence_dir = self.work / 'evidence'
        shutil.copytree(self.evidence, self.evidence_dir)
        self.manifest = self.evidence_dir / 'manifest.json'
        self.checks = [self.manifest_check('unit'), self.manifest_check('lint')]
        self.save_manifest()

    def manifest_check(self, label: str, args: list[str] | None = None) -> dict:
        return {'label': label, 'cwd': str(self.repo),
                'command': {'executable': sys.executable, 'args': list(args or PASSING)},
                'resultFile': f'{label}/result.json', 'expectedSha': self.sha}

    def save_manifest(self) -> None:
        write_json(self.manifest, {'checks': self.checks})

    def record(self, result: str | None = None) -> dict:
        """A complete engineering record whose two planned checks cite the receipts."""
        result = self.sha if result is None else result
        return {
            'schema': 'mission-outcome/v1',
            'mission': 'Add a constant to the module',
            'result': {'id': result},
            'producers': ['implementer-a'],
            'plan': {
                'requirements': [
                    {'id': 'behaviour', 'criterion': 'The module exposes VALUE equal to 1',
                     'counterexample': 'The module exposes VALUE equal to 2',
                     'kind': 'measurable', 'checks': ['unit']},
                    {'id': 'style', 'criterion': 'The module follows the house style',
                     'counterexample': 'The module mixes tabs and spaces',
                     'kind': 'qualitative', 'checks': ['lint']},
                ],
                'workers': [],
            },
            'checks': [
                {'id': 'unit', 'result': result, 'status': 'passed',
                 'reference': 'unit/result.json'},
                {'id': 'lint', 'result': result, 'status': 'passed',
                 'reference': 'lint/result.json'},
            ],
            'assessment': [
                {'requirement': 'behaviour', 'result': result, 'reviewer': 'reviewer-b',
                 'verdict': 'met',
                 'evidence': [{'type': 'probe', 'result': result, 'check': 'unit'}]},
                {'requirement': 'style', 'result': result, 'reviewer': 'reviewer-b',
                 'verdict': 'met',
                 'evidence': [{'type': 'probe', 'result': result, 'check': 'lint'},
                              {'type': 'manual', 'result': result,
                               'reference': 'module.py lines 1 to 1',
                               'observation': 'One constant, spaces only'}]},
            ],
            'warnings': [],
            'blockers': [],
        }

    def run_gate(self, record, receipts: bool = True, script: Path = OUTCOME,
                 manifest: Path | None = None, cwd: Path | None = None):
        path = self.work / 'outcome.json'
        if isinstance(record, str):
            path.write_text(record, encoding='utf-8')
        else:
            write_json(path, record)
        argv = [sys.executable, '-B', str(script), 'check', str(path)]
        if receipts:
            argv += ['--receipts', str(manifest or self.manifest)]
        done = subprocess.run(argv, env=self.env, cwd=cwd or self.work, capture_output=True,
                              text=True)
        self.assertEqual(done.stderr, '')
        return done.returncode, json.loads(done.stdout), done.stdout

    def install(self, delivery: str, sibling: str | None) -> Path:
        skills = self.work / 'installed'
        script = skills / delivery / 'scripts/outcome.py'
        script.parent.mkdir(parents=True)
        shutil.copyfile(OUTCOME, script)
        if sibling:
            helper = skills / sibling / 'scripts/evidence.py'
            helper.parent.mkdir(parents=True)
            shutil.copyfile(EVIDENCE, helper)
        return script

    def expect(self, record, exit_code: int, verdict: str, **options) -> dict:
        code, report, _ = self.run_gate(record, **options)
        self.assertEqual((code, report['verdict']), (exit_code, verdict), report)
        return report

    def finding(self, report: dict, code: str, subject: str) -> dict:
        matches = [item for item in report['findings']
                   if item['code'] == code and item['subject'] == subject]
        self.assertEqual(len(matches), 1, report['findings'])
        return matches[0]

    def receipt_state(self, report: dict, check_id: str) -> dict:
        return next(item for item in report['receipts']['checks'] if item['id'] == check_id)

    def states(self, report: dict) -> dict:
        return {item['id']: item['state'] for item in report['requirements']}


class PositiveWorkflow(ReceiptFixture):

    def test_genuine_receipts_on_the_recorded_commit_pass(self):
        report = self.expect(self.record(), PASS, 'PASS')
        self.assertEqual(report['findings'], [])
        self.assertEqual(report['result'], self.sha)
        self.assertEqual(report['counts']['checks_passed'], 2)
        receipts = report['receipts']
        self.assertEqual(receipts['schema'], 'verified-handoff/evidence-receipt/v1')
        self.assertEqual([receipts[key] for key in
                          ('verified', 'rejected', 'pending', 'unbound', 'unverified')],
                         [2, 0, 0, 0, 0])
        self.assertEqual(receipts['checks'],
                         [{'id': 'unit', 'status': 'verified', 'reasons': []},
                          {'id': 'lint', 'status': 'verified', 'reasons': []}])

    def test_report_separates_consistency_execution_and_review(self):
        report = self.expect(self.record(), PASS, 'PASS')
        scope = report['receipts']['scope']
        for term in ('Consistency', 'Verified execution', 'Independent review',
                     'recorded claim'):
            self.assertIn(term, scope)
        self.assertIn('reviewers are independent in fact', report['limits'])

    def test_the_shipped_verifier_agrees_with_the_fixture(self):
        done = subprocess.run([sys.executable, '-B', str(EVIDENCE), 'verify', '--manifest',
                               str(self.manifest)], env=self.env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_sha256_object_names_are_accepted_as_commit_identity(self):
        record = self.record('b' * 64)
        report = self.expect(record, INCOMPLETE, 'INCOMPLETE')
        codes = {item['code'] for item in report['findings']}
        self.assertNotIn('receipt-result-not-commit', codes)
        self.assertIn('receipt-unbound', codes)

    def test_reference_documents_a_copyable_manifest(self):
        text = REFERENCE.read_text(encoding='utf-8')
        self.assertTrue('--receipts' in text, 'reference does not document --receipts')
        blocks = [json.loads(block) for block in re.findall(r'```json\n(.*?)```', text, re.S)]
        manifests = [block for block in blocks if 'checks' in block and 'schema' not in block]
        self.assertEqual(len(manifests), 1)
        for check in manifests[0]['checks']:
            self.assertEqual(set(check), {'label', 'cwd', 'command', 'resultFile',
                                          'expectedSha'})
            self.assertRegex(check['expectedSha'], r'\A[0-9a-f]{40}\Z')


class LegacyBehaviour(ReceiptFixture):
    """Without the flag nothing about receipts is read or reported."""

    def test_no_flag_keeps_the_legacy_report_even_when_evidence_is_broken(self):
        _, _, before = self.run_gate(self.record(), receipts=False)
        (self.evidence_dir / 'unit/stdout.log').write_text('edited\n', encoding='utf-8')
        self.manifest.unlink()
        code, report, after = self.run_gate(self.record(), receipts=False)
        self.assertEqual((code, report['verdict']), (PASS, 'PASS'))
        self.assertEqual(before, after)
        self.assertEqual(list(report), LEGACY_KEYS)

    def test_generic_result_identity_passes_without_the_flag_only(self):
        example = re.findall(r'```json\n(.*?)```', REFERENCE.read_text(encoding='utf-8'),
                             re.S)[0]
        self.assertEqual(json.loads(example)['result']['id'], 'cut-3')
        report = self.expect(example, PASS, 'PASS', receipts=False)
        self.assertEqual(list(report), LEGACY_KEYS)
        report = self.expect(example, INCOMPLETE, 'INCOMPLETE')
        self.finding(report, 'receipt-result-not-commit', 'result')

    def test_legacy_findings_are_unchanged_by_the_flag(self):
        record = self.record()
        record['checks'][0]['status'] = 'failed'
        legacy = self.expect(record, FAIL, 'FAIL', receipts=False)
        explicit = self.expect(record, FAIL, 'FAIL')
        self.assertEqual(legacy['findings'],
                         [item for item in explicit['findings']
                          if not item['code'].startswith('receipt-')])


class RejectedReceipts(ReceiptFixture):
    """A receipt that exists and contradicts the record is a known failure."""

    def rejected(self, reason: str, check_id: str = 'unit', requirement: str = 'behaviour'):
        report = self.expect(self.record(), FAIL, 'FAIL')
        found = self.finding(report, 'receipt-rejected', requirement)
        self.assertEqual(found['level'], 'fail')
        state = self.receipt_state(report, check_id)
        self.assertEqual(state['status'], 'rejected')
        self.assertIn(reason, state['reasons'])
        self.assertEqual(self.states(report)[requirement], 'not_met')
        return report

    def test_altered_log(self):
        with open(self.evidence_dir / 'unit/stdout.log', 'a', encoding='utf-8') as handle:
            handle.write('appended later\n')
        report = self.rejected('stdout-log-altered')
        self.assertEqual(self.states(report)['style'], 'met')
        self.assertEqual(report['counts']['checks_passed'], 1)

    def test_missing_log(self):
        (self.evidence_dir / 'lint/stderr.log').unlink()
        self.rejected('stderr-log-missing', 'lint', 'style')

    def test_manifest_claims_a_commit_the_receipt_did_not_run_on(self):
        for check in self.checks:
            check['expectedSha'] = OTHER_SHA
        self.save_manifest()
        code, report, _ = self.run_gate(self.record(OTHER_SHA))
        self.assertEqual((code, report['verdict']), (FAIL, 'FAIL'))
        state = self.receipt_state(report, 'unit')
        self.assertEqual(state['status'], 'rejected')
        self.assertIn('wrong-source-identity', state['reasons'])
        self.assertIn('wrong-commit', state['reasons'])

    def test_wrong_command(self):
        self.checks[0]['command']['args'] = ['-c', 'print("something else")']
        self.save_manifest()
        self.rejected('wrong-command')

    def test_manifest_command_is_never_executed(self):
        marker = self.work / 'executed.marker'
        self.checks[0]['command'] = {
            'executable': sys.executable,
            'args': ['-c', f'open({str(marker)!r}, "w").close()']}
        self.save_manifest()
        self.rejected('wrong-command')
        self.assertFalse(marker.exists())

    def test_receipt_recorded_under_another_label(self):
        shutil.copytree(self.evidence_dir / 'unit', self.evidence_dir / 'units')
        self.checks[0] = self.manifest_check('units')
        self.save_manifest()
        record = self.record()
        text = json.dumps(record).replace('"unit"', '"units"').replace('unit/result', 'units/result')
        code, report, _ = self.run_gate(text)
        self.assertEqual((code, report['verdict']), (FAIL, 'FAIL'))
        self.assertIn('wrong-label', self.receipt_state(report, 'units')['reasons'])

    def test_failed_check_left_out_of_the_record_still_fails(self):
        self.checks.append(self.manifest_check('broken', FAILING))
        self.save_manifest()
        report = self.expect(self.record(), FAIL, 'FAIL')
        self.finding(report, 'receipt-rejected', 'broken')
        self.assertIn('gate-not-passed', self.receipt_state(report, 'broken')['reasons'])
        self.assertEqual(self.states(report), {'behaviour': 'met', 'style': 'met'})

    def test_failure_dominates_missing_evidence(self):
        (self.evidence_dir / 'unit/stdout.log').write_text('edited\n', encoding='utf-8')
        shutil.rmtree(self.evidence_dir / 'lint')
        report = self.expect(self.record(), FAIL, 'FAIL')
        self.finding(report, 'receipt-rejected', 'behaviour')
        self.finding(report, 'receipt-missing', 'style')
        self.assertEqual(self.states(report), {'behaviour': 'not_met', 'style': 'unresolved'})

    def test_wrong_reference_does_not_hide_a_rejected_receipt(self):
        log = self.evidence_dir / 'unit/stdout.log'
        original = log.read_bytes()
        log.write_text('edited\n', encoding='utf-8')
        record = self.record()
        record['checks'][0]['reference'] = 'logs/unit.log'
        report = self.expect(record, FAIL, 'FAIL')
        found = self.finding(report, 'receipt-rejected', 'behaviour')
        state = self.receipt_state(report, 'unit')
        self.assertEqual(state['status'], 'rejected')
        for reason in ('reference-not-receipt-path', 'stdout-log-altered'):
            self.assertEqual(state['reasons'].count(reason), 1)
            self.assertIn(reason, found['detail'])
        self.assertEqual([item['id'] for item in report['receipts']['checks']], ['unit', 'lint'])
        self.assertEqual((report['receipts']['rejected'], report['receipts']['unbound']), (1, 0))
        self.assertEqual(self.states(report), {'behaviour': 'not_met', 'style': 'met'})
        log.write_bytes(original)
        self.expect(record, INCOMPLETE, 'INCOMPLETE')
        self.expect(self.record(), PASS, 'PASS')


class MissingEvidence(ReceiptFixture):
    """Anything absent or not bound to the manifest is missing evidence, never PASS."""

    def incomplete(self, record, code: str, subject: str, **options) -> dict:
        report = self.expect(record, INCOMPLETE, 'INCOMPLETE', **options)
        self.assertEqual(self.finding(report, code, subject)['level'], 'incomplete')
        return report

    def test_missing_receipt(self):
        (self.evidence_dir / 'unit/result.json').unlink()
        report = self.incomplete(self.record(), 'receipt-missing', 'behaviour')
        self.assertEqual(self.receipt_state(report, 'unit'),
                         {'id': 'unit', 'status': 'pending', 'reasons': ['receipt-missing']})
        self.assertEqual(self.states(report), {'behaviour': 'unresolved', 'style': 'met'})

    def test_stale_receipts_from_an_earlier_commit(self):
        report = self.incomplete(self.record(OTHER_SHA), 'receipt-unbound', 'behaviour')
        self.assertEqual(self.receipt_state(report, 'unit')['reasons'],
                         ['manifest-sha-not-result'])
        self.assertEqual(report['counts']['checks_passed'], 0)
        self.assertEqual(report['receipts']['unbound'], 2)

    def test_check_id_without_a_manifest_label(self):
        text = json.dumps(self.record()).replace('"unit"', '"unit-tests"')
        report = self.incomplete(text, 'receipt-unbound', 'behaviour')
        self.assertEqual(self.receipt_state(report, 'unit-tests')['reasons'],
                         ['label-not-in-manifest'])

    def test_reference_that_is_not_the_receipt_path(self):
        for reference in ('logs/unit.log', 'lint/result.json', './unit/result.json',
                          str(self.evidence_dir / 'unit/result.json')):
            with self.subTest(reference=reference):
                record = self.record()
                record['checks'][0]['reference'] = reference
                report = self.incomplete(record, 'receipt-unbound', 'behaviour')
                self.assertEqual(self.receipt_state(report, 'unit')['reasons'],
                                 ['reference-not-receipt-path'])

    def test_wrong_reference_to_a_missing_receipt_keeps_both_reasons(self):
        (self.evidence_dir / 'unit/result.json').unlink()
        record = self.record()
        record['checks'][0]['reference'] = 'logs/unit.log'
        report = self.incomplete(record, 'receipt-unbound', 'behaviour')
        self.assertEqual(self.receipt_state(report, 'unit')['reasons'],
                         ['reference-not-receipt-path', 'receipt-missing'])

    def test_altered_receipts_from_an_earlier_commit_stay_unbound(self):
        (self.evidence_dir / 'unit/stdout.log').write_text('edited\n', encoding='utf-8')
        record = self.record(OTHER_SHA)
        record['checks'][0]['reference'] = 'logs/unit.log'
        report = self.incomplete(record, 'receipt-unbound', 'behaviour')
        self.assertEqual(self.receipt_state(report, 'unit')['reasons'],
                         ['reference-not-receipt-path', 'manifest-sha-not-result'])

    def test_source_only_manifest_entry_is_not_a_commit_receipt(self):
        del self.checks[0]['expectedSha']
        self.checks[0]['sourceOnly'] = 'unpacked archive'
        self.save_manifest()
        report = self.incomplete(self.record(), 'receipt-unbound', 'behaviour')
        self.assertEqual(self.receipt_state(report, 'unit')['reasons'],
                         ['receipt-not-for-a-commit'])

    def test_requirement_without_a_planned_check(self):
        record = self.record()
        record['plan']['requirements'][1]['checks'] = []
        report = self.incomplete(record, 'receipt-check-undeclared', 'style')
        self.assertEqual(self.states(report), {'behaviour': 'met', 'style': 'unresolved'})
        self.expect(record, PASS, 'PASS', receipts=False)

    def test_planned_check_without_a_recorded_result(self):
        record = self.record()
        del record['checks'][1]
        report = self.incomplete(record, 'check-missing', 'style')
        self.assertEqual(self.states(report)['style'], 'unresolved')

    def test_unplanned_passed_check_also_needs_a_receipt(self):
        record = self.record()
        record['checks'].append({'id': 'smoke', 'result': self.sha, 'status': 'passed',
                                 'reference': 'smoke/result.json'})
        self.incomplete(record, 'receipt-unbound', 'smoke')

    def test_result_identity_must_be_a_full_lowercase_commit(self):
        for value in (self.sha[:12], self.sha.upper(), f' {self.sha}', 'candidate-2'):
            with self.subTest(value=value):
                report = self.incomplete(self.record(value), 'receipt-result-not-commit',
                                         'result')
                self.assertEqual(report['receipts']['verified'], 0)

    def test_unusable_manifest(self):
        cases = {'absent': lambda path: path.unlink(),
                 'not json': lambda path: path.write_text('{', encoding='utf-8'),
                 'no checks': lambda path: write_json(path, {'checks': []}),
                 'escaping path': lambda path: write_json(path, {'checks': [
                     dict(self.manifest_check('unit'), resultFile='../unit/result.json')]})}
        for name, damage in cases.items():
            with self.subTest(name=name):
                self.save_manifest()
                damage(self.manifest)
                report = self.incomplete(self.record(), 'receipt-manifest-invalid', 'receipts')
                self.assertEqual(report['receipts']['unverified'], 2)
                self.assertEqual(report['counts']['checks_passed'], 0)
                self.assertEqual(self.states(report),
                                 {'behaviour': 'unresolved', 'style': 'unresolved'})

    def test_symlinked_manifest_is_refused(self):
        link = self.work / 'manifest-link.json'
        link.symlink_to(self.manifest)
        report = self.incomplete(self.record(), 'receipt-manifest-invalid', 'receipts',
                                 manifest=link)
        self.assertEqual(self.finding(report, 'receipt-manifest-invalid', 'receipts')['detail'],
                         'manifest-symlink')


class VerifierLocation(ReceiptFixture):
    """The verifier comes only from the sibling skill of the running script."""

    def plant_decoys(self, *folders: Path) -> Path:
        marker = self.work / 'decoy.marker'
        for folder in folders:
            (folder / 'evidence.py').write_text(
                f'open({str(marker)!r}, "w").close()\n', encoding='utf-8')
        return marker

    def test_codex_bundle_layout_verifies_and_writes_no_bytecode(self):
        script = self.install('sdlc-delivery', 'sdlc-verified-handoff')
        report = self.expect(self.record(), PASS, 'PASS', script=script)
        self.assertEqual(report['receipts']['verified'], 2)
        self.assertEqual(list((self.work / 'installed').rglob('__pycache__')), [])

    def test_absent_helper_is_incomplete_and_no_other_file_is_loaded(self):
        script = self.install('sdlc-delivery', None)
        marker = self.plant_decoys(self.work, self.evidence_dir, script.parent)
        report = self.expect(self.record(), INCOMPLETE, 'INCOMPLETE', script=script,
                             cwd=self.work)
        found = self.finding(report, 'receipt-verifier-unavailable', 'receipts')
        self.assertEqual(found['detail'], 'verifier-missing')
        self.assertEqual(self.receipt_state(report, 'unit'),
                         {'id': 'unit', 'status': 'unverified', 'reasons': ['verifier-missing']})
        self.assertEqual(report['counts']['checks_passed'], 0)
        self.assertFalse(marker.exists())
        self.expect(self.record(), PASS, 'PASS', script=script, receipts=False)

    def test_mismatched_or_unknown_skill_names_are_not_used(self):
        for delivery, sibling, reason in (
                ('sdlc-delivery', 'verified-handoff', 'verifier-missing'),
                ('delivery', 'sdlc-verified-handoff', 'verifier-missing'),
                ('renamed', 'verified-handoff', 'verifier-location-unknown')):
            with self.subTest(delivery=delivery, sibling=sibling):
                shutil.rmtree(self.work / 'installed', ignore_errors=True)
                script = self.install(delivery, sibling)
                report = self.expect(self.record(), INCOMPLETE, 'INCOMPLETE', script=script)
                found = self.finding(report, 'receipt-verifier-unavailable', 'receipts')
                self.assertEqual(found['detail'], reason)

    def test_symlinked_or_foreign_helper_is_refused(self):
        script = self.install('delivery', 'verified-handoff')
        helper = script.parents[2] / 'verified-handoff/scripts/evidence.py'
        real = self.work / 'real-evidence.py'
        helper.rename(real)
        helper.symlink_to(real)
        report = self.expect(self.record(), INCOMPLETE, 'INCOMPLETE', script=script)
        self.assertEqual(self.finding(report, 'receipt-verifier-unavailable',
                                      'receipts')['detail'], 'verifier-missing')
        helper.unlink()
        helper.write_text('SCHEMA = "something-else/v9"\n', encoding='utf-8')
        report = self.expect(self.record(), INCOMPLETE, 'INCOMPLETE', script=script)
        self.assertEqual(self.finding(report, 'receipt-verifier-unavailable',
                                      'receipts')['detail'], 'verifier-not-v1')
        helper.write_text('raise RuntimeError("broken helper")\n', encoding='utf-8')
        report = self.expect(self.record(), INCOMPLETE, 'INCOMPLETE', script=script)
        self.assertEqual(self.finding(report, 'receipt-verifier-unavailable',
                                      'receipts')['detail'], 'verifier-not-loadable')


class VerificationCount(ReceiptFixture):
    """Each manifest entry on the judged commit is verified exactly once per run."""

    def setUp(self):
        super().setUp()
        self.script = self.install('delivery', 'verified-handoff')
        self.calls = self.work / 'calls.log'
        helper = self.script.parents[2] / 'verified-handoff/scripts/evidence.py'
        source = helper.read_text(encoding='utf-8')
        main_guard = "\nif __name__ == '__main__':"
        self.assertEqual(source.count(main_guard), 1)
        helper.write_text(source.replace(main_guard, (
            '\n_real_verify_check = verify_check\n\n\n'
            'def verify_check(check):\n'
            f'    with open({str(self.calls)!r}, "a", encoding="utf-8") as handle:\n'
            '        handle.write(check["label"] + "\\n")\n'
            '    return _real_verify_check(check)\n\n' + main_guard)), encoding='utf-8')

    def verified_labels(self) -> list[str]:
        if not self.calls.exists():
            return []
        labels = sorted(self.calls.read_text(encoding='utf-8').split())
        self.calls.unlink()
        return labels

    def test_recorded_receipts_are_verified_once(self):
        self.expect(self.record(), PASS, 'PASS', script=self.script)
        self.assertEqual(self.verified_labels(), ['lint', 'unit'])

    def test_omitted_and_misreferenced_receipts_are_verified_once(self):
        self.checks.append(self.manifest_check('broken', FAILING))
        self.save_manifest()
        record = self.record()
        record['checks'][0]['reference'] = 'logs/unit.log'
        report = self.expect(record, FAIL, 'FAIL', script=self.script)
        self.assertEqual(self.verified_labels(), ['broken', 'lint', 'unit'])
        self.finding(report, 'receipt-rejected', 'broken')
        self.finding(report, 'receipt-unbound', 'behaviour')
        self.assertEqual([item['id'] for item in report['receipts']['checks']],
                         ['unit', 'lint', 'broken'])

    def test_receipts_for_another_commit_are_not_verified(self):
        self.expect(self.record(OTHER_SHA), INCOMPLETE, 'INCOMPLETE', script=self.script)
        self.assertEqual(self.verified_labels(), [])


class RecordStillGoverns(ReceiptFixture):
    """Verified receipts never replace the record's own requirements."""

    def test_verified_receipts_do_not_replace_independent_review(self):
        record = copy.deepcopy(self.record())
        for judged in record['assessment']:
            judged['reviewer'] = 'implementer-a'
        report = self.expect(record, INCOMPLETE, 'INCOMPLETE')
        self.assertEqual(report['receipts']['verified'], 2)
        self.finding(report, 'reviewer-not-independent', 'behaviour')

    def test_invalid_record_stays_invalid(self):
        code, report, _ = self.run_gate('{"schema": "other"}')
        self.assertEqual((code, report['verdict']), (USAGE, 'INVALID'))
        self.assertNotIn('receipts', report)


if __name__ == '__main__':
    unittest.main()
