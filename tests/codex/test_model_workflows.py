"""Model preflight guidance in the delivery, execute, review and orchestration workflows.

Offline. Reads canonical sources, builds the Codex edition in memory and parses every documented
model command with the real helper. The run cases use a disposable home and start no provider.
These checks prove content, packaging and command validity. They do not measure whether an agent
follows the guidance.
"""
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'codex'))
import framework as f

SCRIPT = 'scripts/model_check.py'
CLAUDE = {'delivery': '.claude/skills/delivery/SKILL.md', 'execute': '.claude/skills/execute/SKILL.md',
          'review': '.claude/commands/review-pr.md', 'checklist': '.claude/skills/code-review-checklist/SKILL.md',
          'orchestration': '.claude/skills/multi-agent-orchestration/SKILL.md', 'rule': '.claude/rules/delivery.md'}
CODEX = {'delivery': '.agents/skills/sdlc-delivery/SKILL.md', 'execute': '.agents/skills/sdlc-execute/SKILL.md',
         'review': '.agents/skills/sdlc-review-pr/SKILL.md',
         'checklist': '.agents/skills/sdlc-code-review-checklist/SKILL.md',
         'orchestration': '.agents/skills/sdlc-multi-agent-orchestration/SKILL.md',
         'rule': '.codex/framework/rules.md'}
PREFLIGHT = '## Model preflight'
SELECTION = '## Model selection (opt-in)'

# Patterns run on text with wrapping collapsed. [^.] keeps a clause inside one sentence.
PREFLIGHT_CLAUSES = {
    'before every dispatch': r'before every worker or reviewer dispatch[^.]*even when it only inherits',
    'managed scope only': r'Nothing intercepts a run started outside',
    'no background check': r'never runs at startup or in the background',
    'installed path': r'not the shell working directory',
    'source launcher': r'`\./framework models check`',
    'native review': r'\| `codex-review` \|[^|]*\|[^|]*`review_model`[^|]*wins',
    'review through exec': r'\| `codex-cli` \|[^|]*\|[^|]*`--role review`[^|]*ignores `review_model`',
    'claude agent': r'\| `claude-agent` \|[^|]*\|[^|]*`--agent`[^|]*fork ignores',
    'one profile at a time': r'`--config-dir`[^.]*each profile',
    'fail holds': r'\*\*FAIL\*\*[^*]*Hold that dispatch',
    'approved alternative': r'already approved for the same provider, profile and role[^.]*capabilit[^.]*cost limit',
    'disclosed': r'say which model changed and why',
    'inherited work continues': r'\*\*INCOMPLETE\*\*[^*]*Routine inherited work continues',
    'strict work holds': r'Hold it when the task needs a specific model or effort',
    'inherit is no check': r'INHERIT[^.]*not a compatibility check',
    'approved probe only': r'`--probe`[^.]*exact CLI the user approved',
    'no test prompt': r'Never send a test prompt',
    'no billing guess': r'Price, quota and billing stay unknown',
    'no switch': r'Never switch provider, account or billing',
    'effects first': r'reconcile its side effects before another attempt',
}
SELECTION_CLAUSES = {
    'version 1 unchanged': r'Version 1 policies keep using `scripts/model_policy\.py`',
    'version 2 strict': r'Version 2[^.]*provider, role and risk class',
    'preview is not a record': r'`preview`[^.]*keeps no record',
    'select runs nothing': r'`select`[^.]*runs nothing',
    'preferences carry no authority': r'`preferences`[^.]*no authority',
    'facts stay separate': r'planned, requested, client-adjusted and served',
    'unknown stays unknown': r'null stays unknown',
    'reroute reported': r'reroute or fallback',
    'no proof holds': r'cannot show the served model[^.]*INCOMPLETE',
    'no implicit upgrade': r'never moves to the newest, largest or highest-effort',
    'authority unchanged': r'never change roles, permissions, write scopes',
    'controller default': r'controller inherits native configuration by default',
    'controller version 1': r'version 1 policy is always `controller-unsupported`',
    'controller opt-in': r'version 2 policy[^.]*`controller\.enforce`[^.]*provider and role',
    'controller recheck': r'rechecks before release and compares the result afterwards',
}
# Every workflow that can dispatch a model run points at the step and keeps both outcomes.
POINTER_CLAUSES = {
    'command': r'model_check\.py',
    'canonical step': r'\*Model preflight\*',
    'even when inheriting': r'(?i)even when[^.]*inherit',
    'fail holds': r'FAIL holds',
    'inherited work continues': r'INCOMPLETE[^.]*does not stop routine inherited work',
}
POINTERS = ('execute', 'review', 'orchestration', 'rule')
REVIEW_CLAUSES = {
    'plain review request': r'even when the request only says "review"',
    'native review surface': r'`codex-review`',
    'exec review surface': r'`codex-cli --role review`',
    'served model separate': r'separate from the code verdict',
}
# Each edit weakens one clause of the shipped text and must be reported under that name.
WEAKENED = {
    'before every dispatch': (r'even when it\s+only\s+inherits', 'unless it inherits'),
    'fail holds': (r'Hold that dispatch', 'Dispatch and note it'),
    'inherited work continues': (r'Routine\s+inherited\s+work\s+continues', 'All work stops'),
    'strict work holds': (r'Hold it when\s+the\s+task\s+needs', 'Continue when the task needs'),
    'approved probe only': (r'exact\s+CLI\s+the\s+user\s+approved', 'first CLI on PATH'),
    'no switch': (r'Never\s+switch\s+provider,', 'Switch provider,'),
}
MODEL_NAME = re.compile(r'(?i)\b(?:gpt-\d|claude-(?:opus|sonnet|haiku|fable)-\d)')
COMMAND = re.compile(r'python3 <(?:this skill|delivery skill) directory>/scripts/model_check\.py ([^`\n]+)')
PLACEHOLDERS = {'SURFACE': 'claude-cli', 'NAME': 'code-quality'}


def flat(text):
    return re.sub(r'\s+', ' ', text)


def section(text, heading):
    match = re.search(rf'^{re.escape(heading)}\n(.*?)(?=^## |\Z)', text, re.M | re.S)
    return match[1] if match else ''


def missing(text, clauses):
    return sorted(name for name, pattern in clauses.items() if not re.search(pattern, flat(text)))


def run_check(home, *args):
    """The real helper with a disposable home and no inherited provider setting."""
    return subprocess.run([sys.executable, '-I', '-B', str(ROOT / '.claude/skills/delivery' / SCRIPT), *args],
                          cwd=home, env={'HOME': str(home), 'PATH': '/usr/bin:/bin'},
                          capture_output=True, text=True, timeout=60)


class Guidance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = f.build()
        cls.editions = {'claude': {name: (ROOT / rel).read_text() for name, rel in CLAUDE.items()},
                        'codex': {name: cls.files[rel].decode() for name, rel in CODEX.items()}}

    def test_delivery_carries_the_whole_step(self):
        for edition, texts in self.editions.items():
            for heading, clauses in ((PREFLIGHT, PREFLIGHT_CLAUSES), (SELECTION, SELECTION_CLAUSES)):
                with self.subTest(edition, heading=heading):
                    self.assertEqual(missing(section(texts['delivery'], heading), clauses), [])

    def test_every_dispatching_workflow_points_at_the_step(self):
        for edition, texts in self.editions.items():
            for name in POINTERS:
                with self.subTest(edition, workflow=name):
                    self.assertEqual(missing(texts[name], POINTER_CLAUSES), [])

    def test_review_resolves_its_own_path(self):
        for edition, texts in self.editions.items():
            with self.subTest(edition):
                self.assertEqual(missing(texts['review'], REVIEW_CLAUSES), [])
                self.assertRegex(flat(texts['checklist']), r'\*Model preflight\*[^.]*before dispatching a reviewer')

    def test_weakened_step_is_detected(self):
        step = section(self.editions['claude']['delivery'], PREFLIGHT)
        for name, (pattern, replacement) in WEAKENED.items():
            with self.subTest(name):
                edited, count = re.subn(pattern, replacement, step, count=1)
                self.assertEqual(count, 1)
                self.assertEqual(missing(edited, PREFLIGHT_CLAUSES), [name])

    def test_vague_advice_satisfies_nothing(self):
        vague = 'Check the model first and use a good one.'
        for clauses in (PREFLIGHT_CLAUSES, SELECTION_CLAUSES, POINTER_CLAUSES, REVIEW_CLAUSES):
            self.assertEqual(set(missing(vague, clauses)), set(clauses))

    def test_no_model_is_recommended_by_name(self):
        for edition, texts in self.editions.items():
            for name, text in texts.items():
                with self.subTest(edition, workflow=name):
                    self.assertNotRegex(text, MODEL_NAME)

    def test_named_resources_ship_in_both_editions(self):
        for name in (SCRIPT, 'scripts/model_policy.py', 'references/model-policy.md'):
            with self.subTest(name):
                self.assertTrue((ROOT / '.claude/skills/delivery' / name).is_file())
                self.assertIn(f'.agents/skills/sdlc-delivery/{name}', self.files)
                self.assertIn(name, section(self.editions['claude']['delivery'], '## Resources'))


class DocumentedCommands(unittest.TestCase):
    """Each shipped command is accepted by the helper it names and runs nothing."""

    @classmethod
    def setUpClass(cls):
        built = f.build()
        texts = [(ROOT / rel).read_text() for rel in CLAUDE.values()] + [built[rel].decode() for rel in CODEX.values()]
        cls.commands = sorted({match for text in texts for match in COMMAND.findall(text)})

    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix='model-workflow-')).resolve()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)

    def test_documented_commands_are_valid(self):
        self.assertTrue(self.commands)
        for command in self.commands:
            with self.subTest(command):
                args = [PLACEHOLDERS.get(word, word) for word in shlex.split(command)]
                result = run_check(self.home, *args)
                self.assertIn(result.returncode, (0, 3), result.stderr)
        self.assertEqual(list(self.home.iterdir()), [])

    def test_inherited_run_without_evidence_is_incomplete_not_a_failure(self):
        # The guidance lets routine work continue here because this is the ordinary result.
        for surface in ('claude-cli', 'codex-cli', 'codex-review'):
            with self.subTest(surface):
                result = run_check(self.home, 'check', '--surface', surface, '--json')
                record = json.loads(result.stdout)
                self.assertEqual((result.returncode, record['result'], record['mode'], record['executed']),
                                 (3, 'INCOMPLETE', 'inherited', False))

    def test_confirmed_conflict_fails(self):
        result = run_check(self.home, 'check', '--surface', 'claude-agent', '--agent', 'fork',
                           '--session-model', 'opus', '--agent-model', 'haiku', '--json')
        self.assertEqual((result.returncode, json.loads(result.stdout)['result']), (1, 'FAIL'))

    def test_old_review_model_is_seen_by_native_review_only(self):
        config = self.home / '.codex'
        config.mkdir()
        (config / 'config.toml').write_text('model = "main-model"\nreview_model = "old-reviewer"\n')
        for surface, expected in (('codex-review', 'old-reviewer'), ('codex-cli', 'main-model')):
            with self.subTest(surface):
                result = run_check(self.home, 'check', '--surface', surface, '--role', 'review', '--json')
                self.assertEqual(json.loads(result.stdout)['effective']['model'], expected)


if __name__ == '__main__':
    unittest.main()
