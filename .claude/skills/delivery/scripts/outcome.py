#!/usr/bin/env python3
"""Mission outcome gate for substantive work of any kind (code, research, video, non-code).

Usage
    python3 scripts/outcome.py check FILE
    python3 scripts/outcome.py check FILE --receipts MANIFEST

Reads one mission-outcome/v1 JSON record and prints a JSON verdict (standard library only,
Python 3.11+). Exit 0 PASS, 1 FAIL, 2 usage error or invalid record, 3 INCOMPLETE. A known
failure dominates missing evidence.

The gate compares a predeclared plan with a separate assessment. Every planned requirement
needs a distinct ID, a success criterion, a plausible wrong counterexample, and a judgment by
a reviewer who is not a producer, bound to the current result identity and backed by evidence.
Machine checks are recorded apart from acceptance, so passing checks alone never pass a
requirement, and a qualitative requirement also needs manual evidence. Each declared worker
needs, per needed capability, a structured readiness observation on the current result with a
reference and an observation or a structured fallback executed on the current result with the
same proof. A capability name alone is never evidence. Expected and observed values are
compared exactly, numbers by value without float rounding and booleans only with booleans.
Each warning needs an explicit disposition, and only fixed, accepted or out_of_scope with
non-blank text and reason closes it. Unresolved warnings, open blockers and missing or stale
evidence cannot pass. The report holds counts, a state per requirement and every finding. A
requirement state reflects only the findings raised while that requirement was judged, so a
check, warning or worker that shares its ID never changes it, while the overall verdict still
counts every finding.

Limits. This checks the consistency of a record written by people or agents. It cannot
establish that an observation is true, that a reviewer really is independent, or that the
criteria are the right ones. It reads the record and any listed result files from local disk
to compare SHA-256 digests. Listed files must be regular files at relative paths below the
record directory, and symlinks, pipes and other special files are refused without blocking.
It fetches nothing, runs no command and writes no file.

Receipts. The optional --receipts MANIFEST flag is for engineering work on a commit. It names
one verified-handoff manifest, and the receipt verifier shipped in the sibling verified-handoff
skill then confirms every check the record counts as passed. Nothing is searched for and no
check or manifest command is run. Without the flag the behavior and the report are unchanged.
A verified receipt shows that a command ran on that commit with unaltered logs. It is separate
from the consistency of the record and from independent review, which stays a recorded claim.

Schema, a working example and finding codes are in references/outcome.md in this skill.
"""
from __future__ import annotations

import argparse
from decimal import Decimal
import hashlib
import json
import math
import os
import re
from pathlib import Path, PurePosixPath, PureWindowsPath
import stat
import types

SCHEMA = 'mission-outcome/v1'
EXIT = {'PASS': 0, 'FAIL': 1, 'INCOMPLETE': 3}
EXIT_USAGE = 2
MAX_RECORD_BYTES = 1_000_000
MAX_OPEN_CONTAINERS = 512
# One whole string (closed, or running to the end of the text) or one container delimiter.
_STRING_OR_DELIMITER = re.compile(r'"(?:[^"\\]|\\.)*"?|[\[\]{}]', re.DOTALL)
KINDS = ('measurable', 'qualitative')
STATUSES = ('passed', 'failed', 'not_run')
VERDICTS = ('met', 'not_met', 'unknown')
EVIDENCE_TYPES = ('manual', 'probe')
DISPOSITIONS = ('fixed', 'accepted', 'out_of_scope', 'unresolved')
CLOSED_DISPOSITIONS = ('fixed', 'accepted', 'out_of_scope')
FALLBACK_STATUSES = ('executed', 'proposed', 'untested', 'unavailable')
PROOF_FIELDS = ('result', 'reference', 'observation')
NUMBERS = (int, Decimal)
LIMITS = ('Consistency check of a human or agent written record only. It does not establish '
          'that observations are true or that reviewers are independent in fact.')
RECEIPT_SCHEMA = 'verified-handoff/evidence-receipt/v1'
COMMIT_ID = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
# The receipt verifier lives in the sibling skill, under the name each edition installs.
VERIFIER_SKILLS = {'delivery': 'verified-handoff', 'sdlc-delivery': 'sdlc-verified-handoff'}
VERIFIER_NAMES = ('load_manifest', 'verify_check', 'ManifestError')
RECEIPT_STATES = ('verified', 'rejected', 'pending', 'unbound', 'unverified')
RECEIPT_CODES = {'rejected': 'receipt-rejected', 'pending': 'receipt-missing',
                 'unbound': 'receipt-unbound', 'unverified': 'receipt-unverified'}
RECEIPT_SCOPE = ('Three separate things are reported. Consistency is what the record states '
                 'about itself. Verified execution means a receipt shows the declared command '
                 'ran on the commit named by result.id and its logs are unaltered, which does '
                 'not show who ran it, that the manifest was written before the work or that '
                 'the checks cover the criteria. Independent review remains a recorded claim '
                 'that no receipt verifies.')


class InvalidRecord(ValueError):
    """The file is not a usable mission-outcome/v1 record."""


def _text(value) -> str:
    return value.strip() if isinstance(value, str) else ''


def _strings(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [_text(item) for item in value if _text(item)]


def _finite(token: str) -> Decimal:
    """Keep a fractional number exactly. Refuse NaN, Infinity and values outside the float range.

    The decimal keeps the written digits and exponent as they are, so a huge exponent costs no
    memory and nothing is rounded before values are compared.
    """
    try:
        if not math.isfinite(float(token)):
            raise InvalidRecord('numbers must be finite')
        return Decimal(token)
    except ArithmeticError as err:
        raise InvalidRecord('numbers must stay within the supported range') from err


def _same(expected, observed) -> bool:
    """Exact equality of two JSON values, however deeply nested.

    Numbers compare by value without rounding, so 121 equals 121.0 while digits beyond float
    precision still count. A boolean equals only the same boolean, never 1 or 0. The walk is
    iterative, so every depth within the nesting limit is compared.
    """
    pending = [(expected, observed)]
    while pending:
        left, right = pending.pop()
        if isinstance(left, bool) or isinstance(right, bool):
            if left is not right:
                return False
        elif isinstance(left, NUMBERS) and isinstance(right, NUMBERS):
            if left != right:
                return False
        elif isinstance(left, dict) and isinstance(right, dict):
            if left.keys() != right.keys():
                return False
            pending.extend((value, right[key]) for key, value in left.items())
        elif isinstance(left, list) and isinstance(right, list):
            if len(left) != len(right):
                return False
            pending.extend(zip(left, right))
        elif type(left) is not type(right) or left != right:
            return False
    return True


def _check_depth(text: str) -> None:
    """Refuse text that holds more than MAX_OPEN_CONTAINERS arrays and objects open at once.

    The count covers the whole text and includes the root. Delimiters inside a quoted string
    are skipped, with escaped quotes and escaped backslashes honoured. A closing delimiter
    with nothing open is left for the parser to reject. This runs before parsing, so text
    over the limit is refused on every interpreter, also when it is malformed in other ways.
    """
    depth = 0
    for match in _STRING_OR_DELIMITER.finditer(text):
        token = match.group()
        if token in ('[', '{'):
            depth += 1
            if depth > MAX_OPEN_CONTAINERS:
                raise InvalidRecord('record is nested too deeply (more than '
                                    f'{MAX_OPEN_CONTAINERS} open arrays and objects)')
        elif token in (']', '}') and depth:
            depth -= 1


def _unique_pairs(pairs):
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise InvalidRecord('repeated object key')
    return dict(pairs)


def _objects(parent: dict, key: str, where: str) -> list[dict] | None:
    value = parent.get(key)
    if value is None:
        return None
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise InvalidRecord(f'{where}.{key} must be a list of objects')
    return value


def _distinct(items: list[dict], key: str, where: str) -> None:
    names = [_text(item.get(key)) for item in items]
    if not all(names) or len(names) != len(set(names)):
        raise InvalidRecord(f'{where} entries need distinct non-empty "{key}" values')


def _choice(item: dict, key: str, allowed: tuple[str, ...], where: str) -> None:
    if item.get(key) is not None and item[key] not in allowed:
        raise InvalidRecord(f'{where}.{key} must be one of {", ".join(allowed)}')


def _texts(item: dict, keys: tuple[str, ...], where: str) -> None:
    """Optional text fields may be absent or null, never another type."""
    for key in keys:
        if item.get(key) is not None and not isinstance(item[key], str):
            raise InvalidRecord(f'{where}.{key} must be text')


def _text_list(item: dict, key: str, where: str) -> None:
    """An optional list of text may be absent or null, never text or mixed items."""
    value = item.get(key)
    if value is not None and not (isinstance(value, list) and all(_text(entry) for entry in value)):
        raise InvalidRecord(f'{where}.{key} must be a list of non-empty text values')


def _observed(item: dict) -> None:
    """Observed capabilities are objects with text fields. A bare name is legal but proves nothing."""
    value = item.get('observed')
    if value is None:
        return
    if not isinstance(value, list) or not all(
            isinstance(entry, dict) or _text(entry) for entry in value):
        raise InvalidRecord('readiness.observed must be a list of capability objects')
    for entry in value:
        if isinstance(entry, dict):
            _texts(entry, ('capability', *PROOF_FIELDS), 'readiness.observed')


def _relative_path(text: str) -> None:
    """A listed result file is a plain relative path below the record directory."""
    parts = PurePosixPath(text).parts
    if (not parts or '\x00' in text or '\\' in text or PureWindowsPath(text).drive
            or PurePosixPath(text).is_absolute() or '..' in parts):
        raise InvalidRecord('result.files paths must name a file by a relative path that '
                            'stays below the record directory')


def _read_record(path: Path) -> bytes:
    """Read a regular file without blocking on pipes and refuse oversize before reading."""
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NONBLOCK', 0))
    with os.fdopen(descriptor, 'rb') as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise InvalidRecord('record must be a regular file')
        if info.st_size > MAX_RECORD_BYTES:
            raise InvalidRecord('record is larger than the supported size')
        raw = handle.read(MAX_RECORD_BYTES + 1)
    if len(raw) > MAX_RECORD_BYTES:
        raise InvalidRecord('record is larger than the supported size')
    return raw


def _shape(record: dict) -> None:
    """Reject wrong types so that no malformed field silently reads as empty."""
    plan, result = record['plan'], record['result']
    _texts(record, ('mission',), 'record')
    _text_list(record, 'producers', 'record')
    _text_list(record, 'blockers', 'record')
    _texts(result, ('id',), 'result')
    for item in _objects(result, 'files', 'result') or []:
        _texts(item, ('path', 'sha256'), 'result.files')
        _relative_path(item.get('path') or '')
    for item in plan['requirements']:
        _texts(item, ('criterion', 'counterexample'), 'plan.requirements')
        _text_list(item, 'checks', 'plan.requirements')
    for item in _objects(plan, 'workers', 'plan') or []:
        _text_list(item, 'needs', 'plan.workers')
    for item in _objects(record, 'readiness', 'record') or []:
        _observed(item)
        fallbacks = item.get('fallbacks')
        if fallbacks is None:
            continue
        if not (isinstance(fallbacks, dict) and all(
                isinstance(value, dict) for value in fallbacks.values())):
            raise InvalidRecord('readiness.fallbacks must map each capability to an object')
        for value in fallbacks.values():
            _choice(value, 'status', FALLBACK_STATUSES, 'readiness.fallbacks')
            _texts(value, PROOF_FIELDS, 'readiness.fallbacks')
    warnings = _objects(record, 'warnings', 'record') or []
    for item in warnings:
        _texts(item, ('id', 'text', 'resolution'), 'warnings')
        _choice(item, 'disposition', DISPOSITIONS, 'warnings')
    named = [_text(item.get('id')) for item in warnings if _text(item.get('id'))]
    if len(named) != len(set(named)):
        raise InvalidRecord('warnings entries with an "id" need distinct values')
    for item in record.get('checks') or []:
        _texts(item, ('result', 'reference'), 'checks')
    for item in record.get('assessment') or []:
        _texts(item, ('result', 'reviewer'), 'assessment')
        for evidence in item.get('evidence') or []:
            _texts(evidence, ('result', 'reference', 'observation', 'check'),
                   'assessment.evidence')


def load_record(path: Path) -> dict:
    """Parse and shape-check a record. Raises InvalidRecord or OSError."""
    raw = _read_record(path)
    try:
        text = raw.decode('utf-8')
        _check_depth(text)
        record = json.loads(text, object_pairs_hook=_unique_pairs,
                            parse_float=_finite, parse_constant=_finite)
    except InvalidRecord:
        raise
    except RecursionError as err:
        raise InvalidRecord('record is nested too deeply') from err
    except ValueError as err:
        raise InvalidRecord(f'not valid JSON ({err})') from err
    if not isinstance(record, dict) or record.get('schema') != SCHEMA:
        raise InvalidRecord(f'expected an object with "schema" set to {SCHEMA}')
    for key in ('result', 'plan'):
        if not isinstance(record.get(key), dict):
            raise InvalidRecord(f'"{key}" must be an object')
    requirements = _objects(record['plan'], 'requirements', 'plan')
    if not requirements:
        raise InvalidRecord('plan.requirements must list at least one requirement')
    _distinct(requirements, 'id', 'plan.requirements')
    for item in requirements:
        _choice(item, 'kind', KINDS, 'plan.requirements')
    _distinct(_objects(record['plan'], 'workers', 'plan') or [], 'id', 'plan.workers')
    _distinct(_objects(record, 'readiness', 'record') or [], 'worker', 'readiness')
    checks = _objects(record, 'checks', 'record') or []
    _distinct(checks, 'id', 'checks')
    for item in checks:
        _choice(item, 'status', STATUSES, 'checks')
    assessment = _objects(record, 'assessment', 'record') or []
    _distinct(assessment, 'requirement', 'assessment')
    for item in assessment:
        _choice(item, 'verdict', VERDICTS, 'assessment')
        for evidence in _objects(item, 'evidence', 'assessment') or []:
            _choice(evidence, 'type', EVIDENCE_TYPES, 'assessment.evidence')
    _shape(record)
    return record


def _sha256(base: Path, relative: str) -> str | None:
    """Digest a regular file below base. Symlinks, pipes and other special files give None."""
    parts = PurePosixPath(relative).parts
    folder = base
    try:
        for part in parts[:-1]:
            folder = folder / part
            if not stat.S_ISDIR(folder.lstat().st_mode):
                return None
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
        descriptor = os.open(folder / parts[-1], flags)
        with os.fdopen(descriptor, 'rb') as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            return hashlib.file_digest(handle, 'sha256').hexdigest()
    except (OSError, ValueError):
        return None


class VerifierUnavailable(Exception):
    """The sibling receipt verifier cannot be used. Carries a fixed reason code."""


def _load_verifier(script: Path) -> types.ModuleType:
    """Load evidence.py from the sibling verified-handoff skill of this script and nowhere else.

    The location is derived from this file alone, never from the working directory, the
    record, the manifest or the import path. The source is read from a regular file that is
    not a symlink and compiled in memory, so no cached bytecode is read or written.
    """
    skill = script.resolve().parent.parent
    sibling = VERIFIER_SKILLS.get(skill.name)
    if sibling is None:
        raise VerifierUnavailable('verifier-location-unknown')
    path = skill.parent / sibling / 'scripts' / 'evidence.py'
    try:
        flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
        with os.fdopen(os.open(path, flags), 'rb') as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise VerifierUnavailable('verifier-not-regular-file')
            source = handle.read()
    except OSError as err:
        raise VerifierUnavailable('verifier-missing') from err
    module = types.ModuleType('verified_handoff_evidence')
    module.__file__ = str(path)
    try:
        exec(compile(source, str(path), 'exec', dont_inherit=True), module.__dict__)
    except Exception as err:  # any load failure of the helper means it cannot verify
        raise VerifierUnavailable('verifier-not-loadable') from err
    if getattr(module, 'SCHEMA', None) != RECEIPT_SCHEMA or not all(
            callable(getattr(module, name, None)) for name in VERIFIER_NAMES):
        raise VerifierUnavailable('verifier-not-v1')
    return module


class _Receipts:
    """Binds recorded checks to one verified-handoff manifest and verifies their receipts.

    A recorded check is bound when its ID equals a manifest label, its reference equals that
    entry's resultFile and the entry's expectedSha equals result.id. Every entry whose
    expectedSha equals result.id is verified once per run, also when the record omits it or
    cites another reference, so neither can hide a rejected receipt. Entries for another
    commit or an unversioned source are never handed to the verifier. Reasons are fixed codes
    and never echo manifest or receipt text.
    """

    def __init__(self, manifest: Path, script: Path, result_id: str):
        self.result_id = result_id
        self.problem: tuple[str, str] | None = None
        self.entries: dict[str, dict] = {}
        self.results: dict[str, dict] = {}
        self.verifications: dict[str, tuple[str, list[str]]] = {}
        self.verify_check = None
        try:
            verifier = _load_verifier(script)
        except VerifierUnavailable as err:
            self.problem = ('receipt-verifier-unavailable', str(err))
            return
        try:
            entries = verifier.load_manifest(manifest)
        except verifier.ManifestError as err:
            self.problem = ('receipt-manifest-invalid', str(err))
            return
        except (OSError, ValueError, RecursionError):
            self.problem = ('receipt-manifest-invalid', 'manifest-unreadable')
            return
        self.entries = {entry['label']: entry for entry in entries}
        self.verify_check = verifier.verify_check

    def _verified(self, entry: dict) -> tuple[str, list[str]]:
        """Verifier answer for one manifest entry, read from disk once per run."""
        label = entry['label']
        if label not in self.verifications:
            self.verifications[label] = self._verify(entry)
        return self.verifications[label]

    def _verify(self, entry: dict) -> tuple[str, list[str]]:
        try:
            status, reasons = self.verify_check(entry)
        except (OSError, ValueError, RecursionError):
            return 'unverified', ['receipt-unreadable']
        if status not in ('verified', 'rejected', 'pending'):
            return 'unverified', ['verifier-status-unknown']
        return status, [reason for reason in reasons if isinstance(reason, str)]

    def _judge(self, check_id: str, reference: str) -> tuple[str, list[str]]:
        if self.problem:
            return 'unverified', [self.problem[1]]
        entry = self.entries.get(check_id)
        if entry is None:
            return 'unbound', ['label-not-in-manifest']
        reasons = []
        if reference != '/'.join(entry['resultParts']):
            reasons.append('reference-not-receipt-path')
        if entry['expectedSha'] is None:
            reasons.append('receipt-not-for-a-commit')
        elif entry['expectedSha'] != self.result_id:
            reasons.append('manifest-sha-not-result')
        else:
            status, found = self._verified(entry)
            if not reasons or status == 'rejected':
                return status, reasons + found
            reasons += found
        return 'unbound', reasons

    def state(self, check_id: str, reference: str) -> dict:
        """Receipt state of one recorded check, judged once."""
        if check_id not in self.results:
            status, reasons = self._judge(check_id, reference)
            self.results[check_id] = {'id': check_id, 'status': status, 'reasons': reasons}
        return self.results[check_id]

    def unrecorded(self) -> list[dict]:
        """Manifest checks on this commit that the record does not count as passed.

        A rejected or missing receipt among them still matters, so a failed check cannot be
        left out of the record to reach PASS.
        """
        found = []
        for label, entry in self.entries.items():
            if label in self.results or entry['expectedSha'] != self.result_id:
                continue
            status, reasons = self._verified(entry)
            if status != 'verified':
                found.append({'id': label, 'status': status, 'reasons': reasons})
        return found


class _Review:
    """Collects findings while one record is compared against its own plan."""

    def __init__(self, record: dict, base: Path, receipts: _Receipts | None = None):
        self.record = record
        self.base = base
        self.receipts = receipts
        self.findings: list[dict] = []
        # Findings raised while each requirement was judged. Subjects are free text shared with
        # check, warning and worker IDs, so a matching subject alone never ties a finding to one.
        self.owned: dict[str, list[dict]] = {}
        self.result_id = _text(record['result'].get('id'))
        self.checks = {_text(item['id']): item for item in record.get('checks') or []}
        self.producers = {name.casefold() for name in _strings(record.get('producers'))}

    def note(self, level: str, code: str, subject: str, detail: str) -> None:
        self.findings.append({'level': level, 'code': code, 'subject': subject, 'detail': detail})

    def missing(self, code: str, subject: str, detail: str) -> None:
        self.note('incomplete', code, subject, detail)

    def is_current(self, item: dict) -> bool:
        return bool(self.result_id) and _text(item.get('result')) == self.result_id

    def claimed(self, check_id: str) -> bool:
        """The record states that a check passed on this result and cites a log reference."""
        item = self.checks.get(check_id)
        return (bool(item) and item.get('status') == 'passed' and self.is_current(item)
                and bool(_text(item.get('reference'))))

    def receipt(self, check_id: str) -> dict | None:
        """Receipt state of a claimed check, or None when receipts were not requested."""
        if self.receipts is None:
            return None
        return self.receipts.state(check_id, _text(self.checks[check_id].get('reference')))

    def passed_now(self, check_id: str) -> bool:
        """A check counts as passed only on this result and with a log reference.

        With receipts requested it also needs a verified receipt.
        """
        if not self.claimed(check_id):
            return False
        state = self.receipt(check_id)
        return state is None or state['status'] == 'verified'

    def note_receipt(self, subject: str, state: dict) -> None:
        """A rejected receipt contradicts the record and fails. Any other gap is missing evidence."""
        status = state['status']
        if status == 'verified':
            return
        reasons = ', '.join(state['reasons']) or 'no reason given'
        self.note('fail' if status == 'rejected' else 'incomplete', RECEIPT_CODES[status],
                  subject, f'check "{state["id"]}" has no verified receipt ({reasons})')

    def receipt_mode(self) -> None:
        """Findings of the explicit receipts mode that belong to no single requirement."""
        if self.receipts is None:
            return
        if not COMMIT_ID.fullmatch(self.record['result'].get('id') or ''):
            self.missing('receipt-result-not-commit', 'result',
                         'with receipts result.id is a full lowercase commit SHA of 40 or 64 '
                         'hex digits')
        if self.receipts.problem:
            self.missing(self.receipts.problem[0], 'receipts', self.receipts.problem[1])
        planned = {name for item in self.record['plan']['requirements']
                   for name in _strings(item.get('checks'))}
        for check_id in self.checks:
            if check_id not in planned and self.claimed(check_id):
                self.note_receipt(check_id, self.receipt(check_id))
        for state in self.receipts.unrecorded():
            self.note_receipt(state['id'], state)

    def witnessed(self, item: dict) -> bool:
        """Readiness proof is bound to this result and carries a reference and an observation."""
        return (self.is_current(item) and bool(_text(item.get('reference')))
                and bool(_text(item.get('observation'))))

    def fallback_proven(self, fallback: dict | None) -> bool:
        """Only a fallback executed on this result, with a reference and an observation, counts."""
        return (isinstance(fallback, dict) and fallback.get('status') == 'executed'
                and self.witnessed(fallback))

    def capabilities_proven(self, entry: dict) -> set[str]:
        """Capabilities with a structured observation on this result. Bare names never count."""
        return {_text(item.get('capability')) for item in entry.get('observed') or []
                if isinstance(item, dict) and self.witnessed(item)}

    def result_identity(self) -> None:
        if not self.result_id:
            self.missing('result-identity-missing', 'result', 'result.id names the judged result')
        for entry in self.record['result'].get('files') or []:
            path = entry['path']
            recorded = _text(entry.get('sha256')).lower()
            if not recorded or _sha256(self.base, path) != recorded:
                self.missing('result-drift', path,
                             'file is absent, not a regular file, a symlink or differs from '
                             'the recorded sha256')

    def sections(self) -> None:
        if not _text(self.record.get('mission')):
            self.missing('mission-missing', 'mission', 'name the mission this record judges')
        if not self.producers:
            self.missing('producer-missing', 'producers', 'name who produced the result')
        if self.record['plan'].get('workers') and self.record.get('readiness') is None:
            self.missing('section-missing', 'readiness',
                         'declared workers need an explicit readiness list')
        for key in ('warnings', 'blockers'):
            if not isinstance(self.record.get(key), list):
                self.missing('section-missing', key, 'state an explicit list, empty when none')
        for index, warning in enumerate(self.record.get('warnings') or []):
            self.warning(index, warning)
        blockers = self.record.get('blockers')
        for blocker in blockers if isinstance(blockers, list) else []:
            self.missing('blocker-open', 'blockers', _text(blocker) or 'unnamed blocker')

    def warning(self, index: int, warning: dict) -> None:
        """Only an explicit closing disposition with text and a reason closes a warning."""
        disposition = warning.get('disposition')
        if disposition is None:
            problem = 'warning has no disposition'
        elif disposition not in CLOSED_DISPOSITIONS:
            problem = 'warning disposition is unresolved'
        elif not _text(warning.get('text')):
            problem = 'warning has no text'
        elif not _text(warning.get('resolution')):
            problem = f'warning disposition {disposition} gives no reason'
        else:
            return
        subject = _text(warning.get('id')) or f'warnings[{index}]'
        text = _text(warning.get('text'))
        self.missing('warning-unresolved', subject, f'{problem} ({text})' if text else problem)

    def workers(self) -> None:
        declared = self.record['plan'].get('workers')
        if declared is None:
            self.missing('workers-undeclared', 'plan.workers',
                         'declare each worker, or an empty list for solo work')
            return
        observed = {_text(item.get('worker')): item for item in self.record.get('readiness') or []}
        for worker in declared:
            name = _text(worker['id'])
            entry = observed.pop(name, None)
            if entry is None:
                self.missing('worker-not-ready', name, 'no readiness observation for this worker')
                continue
            fallbacks = entry.get('fallbacks') or {}
            proven = self.capabilities_proven(entry)
            if not _strings(worker.get('needs')):
                self.missing('worker-needs-missing', name,
                             'a declared worker lists the capabilities it needs')
            for need in _strings(worker.get('needs')):
                if need not in proven and not self.fallback_proven(fallbacks.get(need)):
                    self.missing('worker-not-ready', name,
                                 f'capability "{need}" has neither an observation nor an '
                                 'executed fallback on this result with a reference and an '
                                 'observation, and a capability name alone is not evidence')
        for name in observed:
            self.missing('worker-unplanned', name or 'readiness', 'readiness names no planned worker')

    def machine_checks(self) -> None:
        for check_id, item in self.checks.items():
            if item.get('status') == 'failed' and self.is_current(item):
                self.note('fail', 'check-failed', check_id, 'machine check failed on this result')

    def declared_checks(self, requirement: dict) -> None:
        rid = _text(requirement['id'])
        if self.receipts is not None and not _strings(requirement.get('checks')):
            self.missing('receipt-check-undeclared', rid,
                         'with receipts every requirement plans at least one check')
        for check_id in dict.fromkeys(_strings(requirement.get('checks'))):
            item = self.checks.get(check_id)
            if item is None or item.get('status') not in ('passed', 'failed'):
                self.missing('check-missing', rid, f'planned check "{check_id}" has no result')
            elif not self.is_current(item):
                self.missing('check-stale', rid, f'check "{check_id}" ran on another result')
            elif item['status'] == 'failed':
                self.note('fail', 'check-failed', rid, f'planned check "{check_id}" failed')
            elif not _text(item.get('reference')):
                self.missing('check-missing', rid, f'check "{check_id}" cites no log or reference')
            elif self.receipts is not None:
                self.note_receipt(rid, self.receipt(check_id))

    def specification(self, requirement: dict) -> None:
        criterion = _text(requirement.get('criterion'))
        counterexample = _text(requirement.get('counterexample'))
        if (not criterion or not counterexample or requirement.get('kind') not in KINDS
                or criterion.casefold() == counterexample.casefold()):
            self.missing('requirement-underspecified', _text(requirement['id']),
                         'needs a criterion, a different plausible wrong counterexample and a kind')

    def evidence(self, rid: str, item: dict) -> str | None:
        """Return the type of a usable evidence item, or None after noting why it is not."""
        if not self.is_current(item):
            self.missing('evidence-stale', rid, 'evidence is not bound to the current result')
            return None
        if ('expected' in item) != ('observed' in item):
            self.missing('evidence-incomplete', rid,
                         'expected and observed values are recorded together or not at all')
            return None
        if 'expected' in item and not _same(item['expected'], item['observed']):
            self.note('fail', 'value-mismatch', rid,
                      f'{_text(item.get("reference")) or "evidence"} records an observed value '
                      'that differs from the expected one')
            return None
        if item.get('type') == 'probe':
            check_id = _text(item.get('check'))
            if not self.passed_now(check_id):
                self.missing('evidence-incomplete', rid,
                             'probe evidence must cite a recorded check with a log reference '
                             'that passed on this result')
                return None
            return 'probe'
        if item.get('type') != 'manual' or not _text(item.get('reference')) \
                or not _text(item.get('observation')):
            self.missing('evidence-incomplete', rid,
                         'manual evidence needs a reference and an observation')
            return None
        return 'manual'

    def judgment(self, requirement: dict, judged: dict | None) -> None:
        rid = _text(requirement['id'])
        if judged is None:
            self.missing('requirement-omitted', rid, 'planned requirement has no assessment')
            return
        if not self.is_current(judged):
            self.missing('judgment-stale', rid, 'judgment is not bound to the current result')
        reviewer = _text(judged.get('reviewer')).casefold()
        if not reviewer or reviewer in self.producers:
            self.missing('reviewer-not-independent', rid,
                         'needs a named reviewer who is not a producer')
        if judged.get('verdict') == 'not_met':
            if self.is_current(judged):
                self.note('fail', 'requirement-not-met', rid,
                          'reviewer judged the criterion not met')
        elif judged.get('verdict') != 'met':
            self.missing('judgment-missing', rid, 'no met or not_met verdict')
        usable = [self.evidence(rid, item) for item in judged.get('evidence') or []]
        if not any(usable):
            self.missing('evidence-missing', rid, 'no usable evidence for this judgment')
        elif requirement.get('kind') == 'qualitative' and 'manual' not in usable:
            self.missing('manual-evidence-missing', rid,
                         'a qualitative requirement needs manual evidence besides probes')

    def run(self) -> dict:
        requirements = self.record['plan']['requirements']
        judged = {_text(item['requirement']): item for item in self.record.get('assessment') or []}
        self.result_identity()
        self.sections()
        self.workers()
        self.machine_checks()
        for requirement in requirements:
            start = len(self.findings)
            self.specification(requirement)
            self.declared_checks(requirement)
            self.judgment(requirement, judged.pop(_text(requirement['id']), None))
            self.owned[_text(requirement['id'])] = self.findings[start:]
        for rid in judged:
            self.missing('requirement-unplanned', rid, 'assessed requirement is not in the plan')
        self.receipt_mode()
        return self.report(requirements)

    def receipt_report(self) -> dict:
        states = list(self.receipts.results.values()) + self.receipts.unrecorded()
        tally = [state['status'] for state in states]
        return {'schema': RECEIPT_SCHEMA,
                **{status: tally.count(status) for status in RECEIPT_STATES},
                'checks': states, 'scope': RECEIPT_SCOPE}

    def report(self, requirements: list[dict]) -> dict:
        levels = {finding['level'] for finding in self.findings}
        verdict = 'FAIL' if 'fail' in levels else 'INCOMPLETE' if levels else 'PASS'
        states = []
        for requirement in requirements:
            rid = _text(requirement['id'])
            own = {finding['level'] for finding in self.owned.get(rid, [])}
            state = 'not_met' if 'fail' in own else 'unresolved' if own else 'met'
            states.append({'id': rid, 'state': state})
        planned = {name for item in requirements for name in _strings(item.get('checks'))}
        tally = [item['state'] for item in states]
        codes = [finding['code'] for finding in self.findings]
        counts = {
            'requirements': len(states),
            'met': tally.count('met'),
            'not_met': tally.count('not_met'),
            'unresolved': tally.count('unresolved'),
            'checks_planned': len(planned),
            'checks_passed': sum(1 for name in planned if self.passed_now(name)),
            'checks_failed': sum(1 for item in self.checks.values()
                                 if item.get('status') == 'failed' and self.is_current(item)),
            'workers': len(self.record['plan'].get('workers') or []),
            'warnings_unresolved': codes.count('warning-unresolved'),
            'blockers': codes.count('blocker-open'),
        }
        report = {'schema': 'mission-outcome-verdict/v1', 'verdict': verdict,
                  'mission': _text(self.record.get('mission')), 'result': self.result_id,
                  'counts': counts, 'requirements': states, 'findings': self.findings,
                  'limits': LIMITS}
        if self.receipts is not None:
            report['receipts'] = self.receipt_report()
        return report


def evaluate(record: dict, base: Path, manifest: Path | None = None) -> dict:
    """Judge a shape-checked record. Relative result files resolve against base.

    A manifest turns on the explicit receipts mode. Without one nothing about receipts is read.
    """
    if manifest is None:
        return _Review(record, base).run()
    result_id = record['result'].get('id') or ''
    return _Review(record, base, _Receipts(manifest, Path(__file__), result_id)).run()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog='outcome.py', description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    check = commands.add_parser('check', help='judge one mission outcome record')
    check.add_argument('file')
    check.add_argument('--receipts', metavar='MANIFEST',
                       help='also verify recorded checks against this verified-handoff manifest')
    args = parser.parse_args(argv)
    path = Path(args.file)
    manifest = None if args.receipts is None else Path(args.receipts)
    try:
        report = evaluate(load_record(path), path.resolve().parent, manifest)
    except (InvalidRecord, OSError, RecursionError) as err:
        detail = 'record is nested too deeply' if isinstance(err, RecursionError) else str(err)
        report = {'schema': 'mission-outcome-verdict/v1', 'verdict': 'INVALID',
                  'errors': [detail]}
        print(json.dumps(report, indent=2))
        return EXIT_USAGE
    print(json.dumps(report, indent=2))
    return EXIT[report['verdict']]


if __name__ == '__main__':
    raise SystemExit(main())
