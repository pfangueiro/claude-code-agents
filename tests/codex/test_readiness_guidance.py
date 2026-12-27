"""Exact-setup readiness, evidence by outcome and invalidation guidance in both editions.

Offline. Reads canonical sources and builds the Codex edition in memory. These checks prove that
the guidance is present, complete and packaged. They do not measure whether an agent follows it.
"""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'codex'))
import framework as f

DELIVERY = '.claude/skills/delivery/SKILL.md'
ACCEPTANCE = '.claude/skills/delivery/references/acceptance-by-task.md'
CONTRACT = '.claude/skills/delivery/references/task-contract.md'
MATRIX = '.claude/skills/execute/references/agent-selection.md'
SCAN = '.claude/skills/security-scan/SKILL.md'
META = '.claude/agents/meta-agent.md'
SHIPPED = '.agents/skills/sdlc-delivery/'

# Heading, then what its body must say. Patterns run on text with wrapping collapsed.
ACCEPTANCE_CLAUSES = {
    '### Match the exact assignment': {
        'profile': r'\| Profile \| The approved profile',
        'linked worktree': r'\| Working directory \|[^|]*linked worktree needs its own check',
        'path': r'\| Path \|[^|]*protected folder',
        'launch flags': r'\| Launch flags \|[^|]*permission mode',
        'read is not edit': r'\| Permission and effect \|[^|]*successful Read does not show that Edit',
        'authorized reversible edit': r'one benign, reversible edit that the owner authorized',
        'original restored': r'Restore the original bytes',
        'no probe without authority': r'Without that authorization run no edit probe',
        'no side effects': r'never grants a permission, changes a setting, widens scope, retries a refusal, '
                           r'changes billing or starts a worker or controller',
        'gap is actionable': r'INCOMPLETE\. Name the part that failed, who can clear it and the next step',
    },
    '### Ready is not run': {
        'planned': r'\*\*Planned\*\* means[^.]*\. PLAN_READY and an assignment are plans',
        'ready': r'\*\*Ready\*\* means the check above passed for this exact setup',
        'executed': r'\*\*Executed\*\* means the task itself ran',
        'never reported as done': r'never reported as work done',
    },
    '### Evidence by outcome': {
        'advisory': r'adds no gate',
        'commit receipts': r'\| A commit \|[^|]*--receipts MANIFEST',
        'dirty work': r'\| Uncommitted or source-only work \|[^|]*without `--receipts`',
        'manual work': r'\| Manual or non-code work \|[^|]*observation',
        'live system': r'\| A live system \|[^|]*before and after',
        'review': r'\| Independent review \|[^|]*authored none[^|]*\| Receipts never prove',
        'labels': r'\*Role reporting\* labels',
    },
    '## One plan, one owner per check': {
        'every item': r'reusable only when every item below holds',
        'result': r'- \[ \] \*\*Result\.\*\*[^[]*never reused as PASS',
        'input': r"- \[ \] \*\*Scope and input\.\*\*[^[]*no other SHA's receipt stands in",
        'command': r'- \[ \] \*\*Command\.\*\* argv and cwd',
        'setup': r'- \[ \] \*\*Setup\.\*\*[^[]*toolchain',
        'freshness': r'- \[ \] \*\*Freshness\.\*\*[^[]*live health',
    },
    '## Freezing and new heads': {
        'receipts end at A': r'\| Unit and lint receipts \| Stay valid history \| Do not carry over',
        'verdict ends at A': r'\| Review verdict \| Stays valid history \| Does not carry over',
        'B is incomplete': r'Until B has its own receipts and verdict, B is INCOMPLETE',
        'failure dominates': r'one of its checks fails, B is FAIL',
    },
    '## Execution levels': {
        'level versus risk': r'Level and risk class answer different questions',
        'one example': r'one-line change to a login check needs little planning and is critical risk',
    },
}
# Each edit weakens one clause of the real document and must be reported under that clause name.
WEAKENED = {
    'linked worktree': (r'A linked worktree needs its own check', 'A linked worktree is covered'),
    'read is not edit': (r'A successful Read does not show', 'A successful Read shows'),
    'authorized reversible edit': (r'edit that the\s+owner authorized', 'edit'),
    'no probe without authority': (r'Without that authorization run no edit probe', 'Probe anyway'),
    'no side effects': (r'retries a refusal', 'retries once'),
    'gap is actionable': (r'who can clear it and the next step', 'and continue'),
    'planned': (r'PLAN_READY and an assignment are plans', 'PLAN_READY starts the task'),
    'advisory': (r'It adds no gate', 'Every row is a gate'),
    'dirty work': (r'`check FILE` without `--receipts`', '`check FILE --receipts MANIFEST`'),
    'review': (r'Receipts never prove', 'Receipts prove'),
    'result': (r'never reused as PASS', 'reused as PASS'),
    'input': (r"no\s+other SHA's receipt stands in", 'any matching tree will do'),
    'verdict ends at A': (r'Does not carry over\. A reviewer', 'Carries over. A reviewer'),
    'level versus risk': (r'Level and risk class answer different questions', 'The level sets the risk class'),
}


def source(rel):
    return (ROOT / rel).read_text()


def flat(text):
    return re.sub(r'\s+', ' ', text)


def section(text, heading):
    """Body under a heading, up to the next heading of the same or a higher level."""
    depth = len(heading) - len(heading.lstrip('#'))
    match = re.search(rf'^{re.escape(heading)}\n(.*?)(?=^#{{2,{depth}}} |\Z)', text, re.M | re.S)
    return match[1] if match else ''


def problems(document):
    return sorted(name for heading, clauses in ACCEPTANCE_CLAUSES.items()
                  for name, pattern in clauses.items()
                  if not re.search(pattern, flat(section(document, heading))))


class Acceptance(unittest.TestCase):
    def test_source_and_codex_export_are_complete(self):
        exported = f.build()[SHIPPED + 'references/acceptance-by-task.md'].decode()
        for name, text in (('source', source(ACCEPTANCE)), ('codex', exported)):
            with self.subTest(name):
                self.assertEqual(problems(text), [])

    def test_weakened_clauses_are_detected(self):
        document = source(ACCEPTANCE)
        for name, (pattern, replacement) in WEAKENED.items():
            with self.subTest(name):
                edited, count = re.subn(pattern, replacement, document, count=1)
                self.assertEqual(count, 1)
                self.assertEqual(problems(edited), [name])

    def test_harmless_rewording_is_accepted(self):
        edited, count = re.subn(r'Check with the setup the task will use\.', 'Use the same setup as the task.',
                                source(ACCEPTANCE))
        self.assertEqual(count, 1)
        self.assertEqual(problems(edited), [])


class Delivery(unittest.TestCase):
    def test_role_diagram_and_readiness_pointer_ship(self):
        for name, text in (('source', source(DELIVERY)), ('codex', f.build()[SHIPPED + 'SKILL.md'].decode())):
            with self.subTest(name):
                roles = section(text, '## Roles')
                self.assertRegex(roles, r'Codex coordinates +--> +Claude implements +--> +Codex verifies in a fresh session')
                self.assertIn('starts nothing', roles)
                self.assertIn('A successful Read does not prove an Edit', flat(section(text, '## Scope')))

    def test_contract_records_the_exact_setup(self):
        self.assertRegex(flat(source(CONTRACT)), r'\*\*Readiness:\*\*[^*]*linked worktree, path, launch flags, '
                                                 r'permission and effect[^*]*gap names its owner and next step')


class ModelAndPhaseWording(unittest.TestCase):
    def test_security_expertise_is_mandatory_rather_than_an_alias(self):
        matrix = flat(source(MATRIX))
        self.assertNotRegex(matrix, r'(?i)\((?:opus|sonnet|haiku), mandatory\)')
        self.assertIn('neither supplies that expertise nor replaces the review', matrix)
        self.assertRegex(matrix, r'### security-auditor .*?\*\*Model:\*\* Opus')
        for text in (source(SCAN), f.build()['.agents/skills/sdlc-security-scan/SKILL.md'].decode()):
            self.assertNotIn('maximum intelligence', text)
            self.assertIn('review a scan never replaces', text)

    def test_meta_agent_has_no_numbered_phases(self):
        self.assertRegex('### Phase 1: Analysis', r'(?i)\bphase \d')
        self.assertNotRegex(source(META), r'(?i)\bphase \d')


if __name__ == '__main__':
    unittest.main()
