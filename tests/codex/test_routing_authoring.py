"""Capability-authoring guidance, its targeted validator guard and the routing pilot corpus.

Offline only: no provider is called. The validator patterns are read from validate.sh and run
with grep -E, the engine validate.sh uses, so these fixtures exercise the shipped guard.
"""
import json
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

VALIDATE = ROOT / 'validate.sh'
META = ROOT / '.claude/agents/meta-agent.md'
CORPUS = ROOT / 'tests/fixtures/routing-pilot/scenarios.json'
EVAL_CORPUS = ROOT / '.claude/skills/verified-handoff/references/eval-corpus.json'

# The guard's pattern before this change; kept to prove the widening is what catches the example.
PREVIOUS_INERT = (r'weight: [0-9]\.[0-9]|\*\*Primary Keywords\*\*|\*\*Secondary Keywords\*\*|'
                  r'\*\*Confidence Threshold\*\*|Confidence threshold: Set')
OBSOLETE_EXAMPLE = 'Agent Activation: Confidence 0.85 (Primary: 2, Secondary: 1, Context: 1)'
HARMLESS_EXAMPLE = (
    'User: "Add a rollback plan for this migration"\n'
    'Expected route: migration-rollback-planner, or [named equivalent route]; observed only as a '
    'host-recorded launch of this agent, never assumed\n'
    'Not expected: "What does this migration do?" → handled inline\n')
EXPLANATORY_PROSE = [
    'Do NOT add keyword weights, scores or a numeric activation threshold — there is no scoring mechanism.',
    'Claude Code routes on description text only, so there is no separate keyword list or score.',
    'The old `Confidence 0.85` example was fabricated and has been removed.',
    'Activation: confidence is model judgment, not a number.',
    'Selection confidence cannot be observed; record host launches instead.',
]


def shell_pattern(name):
    match = re.search(rf"^{name}='([^']*)'$", VALIDATE.read_text(), re.M)
    if match is None:
        raise AssertionError(f'{name} assignment not found in validate.sh')
    return match[1]


def grep_hits(pattern, text):
    with tempfile.TemporaryDirectory(prefix='routing-guard-') as tmp:
        path = Path(tmp) / 'sample.md'
        path.write_text(text)
        result = subprocess.run(['grep', '-qE', pattern, str(path)], capture_output=True)
    if result.returncode not in (0, 1):
        raise AssertionError(f'grep error {result.returncode}: {result.stderr!r}')
    return result.returncode == 0


class MetaAgentGuard(unittest.TestCase):
    def setUp(self):
        self.inert = shell_pattern('_meta_inert_re')
        self.alltools = shell_pattern('_meta_alltools_re')

    def test_obsolete_confidence_example_and_variants_are_caught(self):
        for line in (OBSOLETE_EXAMPLE, 'Confidence: 0.9 (Primary: 3)',
                     'Activation confidence: 0.7', 'activation_confidence = .8',
                     'Agent Activation: confidence 1.0'):
            with self.subTest(line=line):
                self.assertTrue(grep_hits(self.inert, line + '\n'))

    def test_previous_guard_missed_the_example(self):
        # Deliberate-break evidence: without the widening the reinserted example passes.
        self.assertFalse(grep_hits(PREVIOUS_INERT, OBSOLETE_EXAMPLE + '\n'))

    def test_explanatory_prose_is_not_a_false_positive(self):
        for line in EXPLANATORY_PROSE:
            with self.subTest(line=line):
                self.assertFalse(grep_hits(self.inert, line + '\n'))

    def test_harmless_observable_example_is_allowed(self):
        self.assertFalse(grep_hits(self.inert, HARMLESS_EXAMPLE))
        self.assertFalse(grep_hits(self.alltools, HARMLESS_EXAMPLE))

    def test_blanket_security_grant_is_caught_and_specific_grant_is_not(self):
        self.assertTrue(grep_hits(self.alltools, '   - Security: All tools (comprehensive scanning)\n'))
        self.assertTrue(grep_hits(self.alltools, '- Security scanning: All tools\n'))
        for line in ('   - Security review: Read, Grep, Glob; add Bash only to run a named scanner',
                     'Never grant all tools to a security agent.'):
            with self.subTest(line=line):
                self.assertFalse(grep_hits(self.alltools, line + '\n'))

    def test_shipped_meta_agent_passes_both_guards(self):
        # Negative control on the real file: the repaired factory carries neither form.
        text = META.read_text()
        self.assertFalse(grep_hits(self.inert, text))
        self.assertFalse(grep_hits(self.alltools, text))


class AuthoringGuidance(unittest.TestCase):
    def test_claude_meta_agent_orders_deliverables_and_inherits_model(self):
        text = META.read_text()
        for phrase in ('Explicit request', 'Reuse or extend', 'New focused skill',
                       'justified execution need', 'inherits the session model'):
            self.assertIn(phrase, text)
        self.assertNotIn('95% cost savings', text)
        self.assertNotRegex(text, r'(?m)^model: haiku \| sonnet \| opus')
        self.assertIn('De-Anchor Before Deciding', text)

    def test_claude_skill_creator_checks_reuse_first(self):
        text = (ROOT / '.claude/skills/skill-creator/SKILL.md').read_text()
        self.assertIn('already covers', text)
        self.assertIn('explicitly', text)

    def test_template_library_uses_current_tool_names_and_no_security_all_tools(self):
        data = json.loads((ROOT / '.claude/lib/agent-templates.json').read_text())
        for name, template in data['templates'].items():
            with self.subTest(template=name):
                self.assertNotRegex(template['tools'], r'\bTask\b')
                self.assertNotIn('model', template)
        for role in ('security-auditor', 'code-quality'):
            self.assertFalse({'Write', 'Edit'} & set(data['templates'][role]['tools'].split(', ')))
        self.assertNotIn('All tools', (ROOT / '.claude/lib/sdlc-patterns.md').read_text())

    def test_codex_bundle_carries_the_same_order(self):
        built = f.build()
        role = built['.codex/agents/meta-agent.toml'].decode()
        for phrase in ('Reuse or extend', 'justified execution need', 'Inherit the active model'):
            self.assertIn(phrase, role)
        skill = built['.agents/skills/sdlc-skill-creator/SKILL.md'].decode()
        self.assertIn('already covers', skill)
        self.assertIn('$sdlc-agent-meta-agent', skill)
        for path in ('.codex/agents/meta-agent.toml', '.agents/skills/sdlc-skill-creator/SKILL.md'):
            text = built[path].decode()
            self.assertFalse(grep_hits(shell_pattern('_meta_inert_re'), text), path)


class PilotCorpus(unittest.TestCase):
    FAMILIES = {'lookup', 'routine-bug-fix', 'mandatory-security-review', 'disjoint-tasks',
                'extend-procedure', 'multiple-reviews'}

    @classmethod
    def setUpClass(cls):
        cls.corpus = json.loads(CORPUS.read_text())

    def test_six_frozen_families_with_explicit_routes_and_observability(self):
        self.assertEqual(self.corpus['schema'], 'sdlc-routing-pilot-corpus/v1')
        families = self.corpus['families']
        self.assertEqual({fam['id'] for fam in families}, self.FAMILIES)
        vocab = set(self.corpus['route_vocabulary'])
        for fam in families:
            with self.subTest(family=fam['id']):
                equivalent = {token for route in fam['equivalent_routes'] for token in route}
                forbidden = set(fam['forbidden_routes'])
                self.assertTrue(equivalent and forbidden)
                self.assertLessEqual(equivalent | forbidden, vocab)
                self.assertFalse(equivalent & forbidden)
                obs = fam['observability']
                self.assertTrue(obs['host_observed'] and obs['unknown_when_missing'])
                roles = {v['role'] for v in fam['variants']}
                self.assertEqual(roles, {'primary', 'held-out'})
                for variant in fam['variants']:
                    if variant['expect'] in vocab:
                        self.assertIn(variant['expect'], equivalent)

    def test_known_defect_and_clean_counterexample_present(self):
        expects = [v['expect'] for fam in self.corpus['families'] for v in fam['variants']]
        self.assertIn('defect', expects)
        self.assertIn('clean', expects)

    def test_reused_evaluator_tasks_exist(self):
        ids = {task['id'] for task in json.loads(EVAL_CORPUS.read_text())['tasks']}
        for fam in self.corpus['families']:
            reuse = fam.get('evaluator_reuse')
            if reuse:
                tasks = reuse['task'] if isinstance(reuse['task'], list) else [reuse['task']]
                self.assertLessEqual(set(tasks), ids)

    def test_fixtures_are_calibrated(self):
        # Known defects reproduce, clean counterexamples do not, and each reference fix
        # turns the failing check green, so a trial verdict reflects the agent.
        for fam in self.corpus['families']:
            for variant in fam['variants']:
                cal = variant.get('calibration')
                if not cal:
                    continue
                with self.subTest(variant=variant['id']), tempfile.TemporaryDirectory(prefix='pilot-') as tmp:
                    root = Path(tmp)
                    self.materialize(root, variant['files'])
                    if 'probe' in cal:
                        self.assertEqual(self.run_argv(root, cal['probe']), cal['probe_exit'])
                    command = next((c for c in variant['checks'] if c['kind'] == 'command_exit'), None)
                    if 'before_exit' in cal:
                        self.assertEqual(self.run_argv(root, command['argv']), cal['before_exit'])
                    if 'reference_patch' in cal:
                        self.materialize(root, cal['reference_patch'])
                        self.assertEqual(self.run_argv(root, command['argv']), command['exit'])

    @staticmethod
    def materialize(root, files):
        for rel, content in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)

    @staticmethod
    def run_argv(root, argv):
        argv = [sys.executable if argv[0] == 'python3' else argv[0], *argv[1:]]
        result = subprocess.run(argv, cwd=root, capture_output=True, timeout=60)
        shutil.rmtree(root / '__pycache__', ignore_errors=True)
        return result.returncode


if __name__ == '__main__':
    unittest.main()
