"""Execution levels, task-type routing and single-provider cases in both editions.

Offline. Reads canonical sources, builds the Codex edition in memory and installs both editions
only into disposable roots. These checks prove that the guidance is complete, that its pointers
resolve and that it ships. They do not measure whether an agent follows it.
"""
import importlib.util
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'codex'))
import framework as f

DELIVERY = '.claude/skills/delivery/SKILL.md'
ACCEPTANCE = '.claude/skills/delivery/references/acceptance-by-task.md'
CONTRACT = '.claude/skills/delivery/references/task-contract.md'
DELIVERY_RULE = '.claude/rules/delivery.md'
UX_RULE = '.claude/rules/user-experience.md'
UX_GUIDE = 'docs/USER-EXPERIENCE.md'
CODEX_DELIVERY = '.agents/skills/sdlc-delivery/SKILL.md'
CODEX_ACCEPTANCE = '.agents/skills/sdlc-delivery/references/acceptance-by-task.md'
CODEX_CONTRACT = '.agents/skills/sdlc-delivery/references/task-contract.md'
CODEX_EXECUTE = '.agents/skills/sdlc-execute/SKILL.md'
CODEX_RULES = '.codex/framework/rules.md'

LEVELS_HEADING = '## Execution levels'
AGREEMENT_HEADING = '## Material-decision agreement'
SINGLE_HEADING = '### When only one provider is available'
LEVELS = {'Simple', 'Standard', 'Complex'}
TYPES = {'Question', 'Research', 'Bug', 'Feature', 'Refactor', 'Architecture', 'Incident', 'Security',
         'Infrastructure', 'Creative'}

LEVEL_CLAUSES = {
    'advisory': r'Nothing enforces it',
    'separate from risk class': r"never sets the model policy's risk class",
    'questions stay direct': r'\| Simple \|[^\n]*Answer a question or lookup directly',
    'simple edit keeps its implementer': r'\| Simple \|[^\n]*assigned implementer makes a small change',
    'simple edit keeps its checks': r'\| Simple \|[^\n]*every check that applies still runs',
    'simple work stays light': r'\| Simple \|[^\n]*level itself adds no plan, extra worker, milestone or completion record',
    'gates kept': r'Every level keeps the gates that already apply',
    'gates named': r'Assigned\s+roles,\s+material-decision\s+agreement,\s+project\s+checks,\s+security\s+review,\s+'
                   r'independent\s+review,\s+completion\s+records\s+and\s+publication\s+authority',
    'lowering keeps gates': r'Lower it when evidence shows less,\s+and\s+keep\s+every\s+required\s+gate',
    'sensitive change is never simple': r'security, user data, a public contract or a live system is never simple',
    'urgency is not authority': r'Urgency grants no authority',
    'implementer label': r'\| Implemented \| Implementer \| Reported \|',
    'check label': r'\| Checked \|[^\n]*\| Receipt-verified, for the exact input',
    'review label': r'\| Reviewed \| Reviewer who authored none of the work \| Independently verified',
    'publication label': r'\| Published, merged or deployed \| Coordinator \| Receipt-verified',
}
# Wording that would let a level bypass a role or gate, or block a proportional adjustment.
LEVEL_CONFLICTS = {
    'edit bypasses implementer': r'(?i)\| Simple \|[^\n]*\b(?:make|edit|change|fix)\b[^.|\n]*\bdirectly',
    'blanket exemption': r'\| Simple \|[^\n]*[.|] No [^.|\n]*\b(?:plan|worker|review|check|completion record)',
    'level frozen at start': r'(?i)lower it only before',
}
SINGLE_CLAUSES = {
    'no gate removed': r'A missing provider removes no gate',
    'routine continues': r'\| Routine choice[^\n]*Decide and continue',
    'material held': r'\| Material decision \|[^\n]*Hold the dependent work INCOMPLETE and escalate to the owner',
    'review gap': r'\| Independent review \|[^\n]*named gap and acceptance stays INCOMPLETE',
    'same-provider label': r'separate session that authored none of the work and report it as same-provider',
    'publication waits': r'\| Publication \|[^\n]*wait for every gate in \*Workflow\* step 9',
    'availability is proven': r'only after \*Capability readiness\* passes',
}
REUSE_CLAUSES = {
    'unchanged premise': r'(?s)Reuse a recorded decision only while its premise, scope and input are unchanged',
    'new head': r'(?s)new\s+head.{0,80}still needs its own checks and\s+review',
    'bounded disagreement': r'(?s)at most one evidence-based reconciliation',
}


def source(rel):
    return (ROOT / rel).read_text()


def section(text, heading):
    """Body under a heading, up to the next heading of the same or a higher level."""
    depth = len(heading) - len(heading.lstrip('#'))
    match = re.search(rf'^{re.escape(heading)}\n(.*?)(?=^#{{2,{depth}}} |\Z)', text, re.M | re.S)
    return match[1] if match else ''


def missing(text, clauses):
    return sorted(name for name, pattern in clauses.items() if not re.search(pattern, text))


def table(text, header):
    """Rows of the first table whose first header cell matches, keyed by first cell."""
    match = re.search(rf'^\| {re.escape(header)} \|[^\n]*\n\|[ |-]+\|\n((?:\|[^\n]*\n)+)', text, re.M)
    rows = [[cell.strip() for cell in line.strip('|').split('|')] for line in match[1].splitlines()] if match else []
    return {row[0]: row[1:] for row in rows}


def level_problems(document):
    """Every way the levels section can be incomplete or point at evidence that does not exist."""
    body = section(document, LEVELS_HEADING)
    problems = missing(body, LEVEL_CLAUSES)
    problems += [name for name, pattern in LEVEL_CONFLICTS.items() if re.search(pattern, body)]
    if set(table(body, 'Level')) != LEVELS:
        problems.append('levels')
    types = table(body, 'Type')
    if set(types) != TYPES:
        problems.append('types')
    profiles = set(re.findall(r'^\| ([^|]+?) \|', document.replace(body, ''), re.M))
    for name, (level, evidence) in types.items():
        if level.split(',')[0] not in LEVELS:
            problems.append(f'{name} level')
        if not evidence:
            problems.append(f'{name} evidence')
    for row in re.findall(r'\*([^*\n]+)\*\s+row', body):
        if row not in profiles:
            problems.append(f'row {row}')
    for heading in re.findall(r'\*([^*\n]+)\* section', body):
        if not section(document, f'## {heading}').strip():
            problems.append(f'section {heading}')
    return problems


class Levels(unittest.TestCase):
    def setUp(self):
        self.document = source(ACCEPTANCE)

    def test_levels_types_and_evidence_pointers_are_complete(self):
        self.assertEqual(level_problems(self.document), [])

    def test_question_is_simple_and_risky_types_start_complex(self):
        types = table(section(self.document, LEVELS_HEADING), 'Type')
        self.assertEqual(types['Question'][0], 'Simple')
        for name in ('Architecture', 'Incident', 'Security'):
            self.assertEqual(types[name][0], 'Complex', name)

    def test_defects_are_detected(self):
        # Negative controls. Each edit is applied to the real document, which passes unedited above.
        edits = {
            'types': (r'(?m)^\| Incident \|[^\n]*\n', ''),
            'levels': (r'(?m)^\| Standard \|[^\n]*\n', ''),
            'Bug level': (r'\| Bug \| Standard', '| Bug | Urgent'),
            'row Creative': (r'(?m)^\| Creative \| Check[^\n]*\n', ''),
            'section Security review': (r'(?m)^## Security review$', '## Scanner output'),
            'gates kept': (r'Every level keeps the gates', 'Simple work skips the gates'),
            'review label': (r'Reviewer who authored none of the work', 'Implementer'),
            'questions stay direct': (r'Answer a question or lookup directly', 'Plan before answering'),
            'simple edit keeps its implementer': (r'The assigned implementer makes', 'Anyone makes'),
            'simple edit keeps its checks': (r'every check that applies still runs', 'checks are optional'),
            'simple work stays light': (r'The level itself adds no plan', 'The level itself adds a plan'),
            'gates named': (r'material-decision\s+agreement,\s+', ''),
            'lowering keeps gates': (r'keep every required gate', 'drop its gates'),
            'edit bypasses implementer': (r'Answer a question or lookup directly',
                                          'Answer or make the change directly'),
            'blanket exemption': (r'The level itself adds no plan, extra worker', 'No plan, worker'),
            'level frozen at start': (r'Lower it when evidence shows less', 'Lower it only before work starts'),
        }
        for problem, (pattern, replacement) in edits.items():
            with self.subTest(problem):
                edited, count = re.subn(pattern, replacement, self.document, count=1)
                self.assertEqual(count, 1)
                self.assertIn(problem, level_problems(edited))

    def test_safe_wording_is_accepted(self):
        # Sentences close to the conflict patterns that keep every role and gate.
        for sentence in ('Answer it directly from the source.', 'No extra ceremony is needed.',
                         'Make the change through the assigned implementer.'):
            with self.subTest(sentence):
                edited, count = re.subn(r'(?m)^(\| Simple \| A question[^\n]*) \|$', rf'\1 {sentence} |',
                                        self.document, count=1)
                self.assertEqual(count, 1)
                self.assertEqual(level_problems(edited), [])

    def test_milestone_labels_are_defined_in_the_reporting_contract(self):
        contract = section(source(DELIVERY_RULE), '## Role reporting')
        milestones = table(section(self.document, LEVELS_HEADING), 'Milestone')
        self.assertEqual(len(milestones), 4)
        for name, (_, label) in milestones.items():
            self.assertIn(f"**{label.split(',')[0]}**", contract, name)


class SingleProvider(unittest.TestCase):
    def setUp(self):
        self.skill = source(DELIVERY)

    def test_cases_and_reuse_are_complete(self):
        self.assertEqual(missing(section(self.skill, SINGLE_HEADING), SINGLE_CLAUSES), [])
        self.assertEqual(missing(section(self.skill, AGREEMENT_HEADING), REUSE_CLAUSES), [])

    def test_exemption_wording_is_detected(self):
        exempt = self.skill.replace('acceptance stays INCOMPLETE', 'acceptance passes') \
                           .replace('A missing provider removes no gate', 'A missing provider waives its gates')
        self.assertEqual(missing(section(exempt, SINGLE_HEADING), SINGLE_CLAUSES), ['no gate removed', 'review gap'])

    def test_named_procedures_exist(self):
        for heading in ('## Workflow', '## Provider lifecycle'):
            self.assertTrue(section(self.skill, heading).strip(), heading)
        self.assertRegex(section(self.skill, '## Workflow'), r'(?m)^9\. \*\*Publish\.\*\*')
        self.assertTrue(section(source(ACCEPTANCE), '## Capability readiness').strip())
        self.assertTrue(section(source(ACCEPTANCE), '## Freezing and new heads').strip())


class Pointers(unittest.TestCase):
    def test_consumers_point_to_the_one_table(self):
        for rel in (DELIVERY, CONTRACT, '.claude/skills/execute/SKILL.md', 'codex/overrides/execute.md', UX_RULE):
            with self.subTest(rel):
                self.assertIn('*Execution levels*', source(rel))
                self.assertEqual(table(source(rel), 'Type'), {}, 'the type table has one home')

    def test_user_guide_examples_use_known_levels_and_state_limits(self):
        guide = section(source(UX_GUIDE), '## How much process to expect')
        examples = table(guide, 'You say')
        self.assertEqual({row[0] for row in examples.values()}, LEVELS)
        self.assertRegex(guide, r'nothing in the software enforces them')
        self.assertIn('acceptance-by-task.md#execution-levels', guide)


class ShippedEditions(unittest.TestCase):
    def assert_shipped(self, acceptance, skill, contract):
        self.assertEqual(level_problems(acceptance), [])
        self.assertEqual(missing(section(skill, SINGLE_HEADING), SINGLE_CLAUSES), [])
        self.assertEqual(missing(section(skill, AGREEMENT_HEADING), REUSE_CLAUSES), [])
        self.assertIn('**Level and type:**', contract)

    def setUp(self):
        if not shutil.which('git'):
            self.skipTest('git not available')
        self.tmp = Path(tempfile.mkdtemp(prefix='levels-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_codex_user_and_project_installs(self):
        for user in (True, False):
            with self.subTest(user=user):
                root = self.tmp / f'codex-{user}'
                root.mkdir()
                f.install(root, user=user)
                self.assert_shipped(*((root / rel).read_text()
                                      for rel in (CODEX_ACCEPTANCE, CODEX_DELIVERY, CODEX_CONTRACT)))
                for rel in (CODEX_EXECUTE, CODEX_RULES):
                    self.assertIn('*Execution levels*', (root / rel).read_text(), rel)

    def test_claude_delivery_install(self):
        spec = importlib.util.spec_from_file_location('install_delivery_levels', ROOT / 'scripts/install-delivery.py')
        installer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(installer)
        # The installer reads committed bytes, so the current sources are committed to a disposable repository.
        repo, home = self.tmp / 'source', self.tmp / 'home/.claude'
        home.mkdir(parents=True)
        for scope in installer.SCOPES:
            target = repo / scope
            target.parent.mkdir(parents=True, exist_ok=True)
            if (ROOT / scope).is_dir():
                shutil.copytree(ROOT / scope, target, ignore=shutil.ignore_patterns('__pycache__'))
            else:
                shutil.copy2(ROOT / scope, target)
        env = {'PATH': os.environ.get('PATH', os.defpath), 'HOME': str(self.tmp), 'GIT_CONFIG_NOSYSTEM': '1',
               'GIT_CONFIG_GLOBAL': os.devnull}
        for args in (('init', '-q'), ('add', '-A'), ('commit', '-q', '-m', 'fixture')):
            subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Fixture', '-c',
                            'user.email=fixture@example.invalid', *args], env=env, check=True, capture_output=True)
        installer.run(home, repo)
        skill = home / 'skills/delivery'
        self.assert_shipped((skill / 'references/acceptance-by-task.md').read_text(),
                            (skill / 'SKILL.md').read_text(), (skill / 'references/task-contract.md').read_text())


if __name__ == '__main__':
    unittest.main()
