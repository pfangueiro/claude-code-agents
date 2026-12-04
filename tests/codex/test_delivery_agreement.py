"""Security-review restoration and material-decision agreement across both editions.

Offline: reads canonical sources, builds the Codex edition in memory and installs it only into
disposable roots. These checks prove packaging, pointer resolution and the presence of each
required clause; they do not measure whether an agent follows the procedure, and nothing here
is executable governance enforcement.
"""
import importlib.util
from pathlib import Path
import re
import shutil
import sys
import tempfile
import tomllib
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'codex'))
import framework as f

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_framework import snapshot

ACCEPTANCE = '.claude/skills/delivery/references/acceptance-by-task.md'
DELIVERY_SKILL = '.claude/skills/delivery/SKILL.md'
CONTRACT = '.claude/skills/delivery/references/task-contract.md'
DELIVERY_RULE = '.claude/rules/delivery.md'
SECURITY_RULE = '.claude/rules/security.md'
COORDINATION = '.claude/lib/agent-coordination.md'
CODEX_ACCEPTANCE = '.agents/skills/sdlc-delivery/references/acceptance-by-task.md'
CODEX_MATRIX = '.agents/skills/sdlc-execute/references/agent-selection.md'
CODEX_EXECUTE = '.agents/skills/sdlc-execute/SKILL.md'
CODEX_DELIVERY = '.agents/skills/sdlc-delivery/SKILL.md'
RULES = '.codex/framework/rules.md'
SECURITY_ROLE = '.codex/agents/security-auditor.toml'
SECURITY_GUIDE = '.agents/skills/sdlc-agent-security-auditor/SKILL.md'
SECURITY_POINTER = f'`{CODEX_ACCEPTANCE}` (*Security review*'
STRONGER_POLICY = r'(?is)stronger explicit project or owner\s+policy'

# Each requirement of the canonical security clause, as a semantic pattern.
SECURITY_CLAUSE = {
    'auth': r'(?i)authenticat\w*|authoriz\w*', 'sessions': r'(?i)\bsessions?\b',
    'crypto': r'(?i)cryptograph', 'secrets': r'(?i)secrets?', 'input': r'(?i)input handling',
    'sql': r'SQL', 'upload': r'(?i)file\s+upload', 'user data': r'(?i)user data',
    'independent qualified reviewer': r'(?is)independent,?\s+qualified security review',
    'not an author': r'(?i)authored none|not (?:the )?author',
    'may be the one verifier': r'(?is)may also be the one\s+independent verifier',
    'scanner never substitutes': r'(?is)scanner.*never substitutes',
    'missing is INCOMPLETE': r'(?is)missing.*INCOMPLETE,?\s+never PASS',
    'inline is not independent': r'(?is)inline.*not\s+independent review',
    'host authority': r'(?is)only where the host\s+actually enforces',
    'inline never supplies independence': r'(?is)inline guidance never\s+supplies\s+author\s+independence',
    'selection kept until pilot': r'(?is)profile selection.*unchanged\s+until\s+pilot',
    'stronger policy governs': STRONGER_POLICY,
}

AGREEMENT_CLAUSE = {
    'both providers': r'(?is)Codex and (?:from )?an actual Claude execution',
    'before dependent work': r'(?is)before (?:work that depends on it|dependent work)',
    'proposal is a position': r'(?is)proposal counts as its provider.s own position',
    'one reply': r'(?is)other provider replies once',
    'reuse': r'(?is)reuse\s+an existing explicit (?:response|record)',
    'one reconciliation': r'(?is)at most one evidence-based reconciliation',
    'hold and escalate': r'(?is)INCOMPLETE and escalate\s+to the owner',
    'unavailable provider': r'(?is)provider is unavailable',
    'disjoint work continues': r'(?i)unaffected work continues',
    'either may flag': r'(?is)either provider may flag a concrete material change',
    'invalidators': r'(?is)failed\s+check',
    'routine excluded': r'(?is)routine lookups.*repeated sign-off',
    'one provider, one position': r'(?is)two models of one provider',
    'no self-approval': r'(?i)self-approval',
    'not authority': r'(?i)agreement is not authority',
    'exact-commit review': r'(?is)independent review of the exact result commit',
    'evidence refs, unknown': r'(?is)evidence refs.*unknown stays unknown',
    'exit or review is not agreement': r'(?is)exit 0.*independent review by itself.*not\s+evidence',
    'prior reply must state position':
        r'(?is)prior\s+planning,\s+implementation\s+or\s+review\s+reply\s+counts\s+only\s+when\s+it\s+actually\s+states',
    'owner direction is not agreement': r'(?is)owner supplies new direction.*never\s+counted\s+as\s+both\s+providers',
}


def source(rel):
    return (ROOT / rel).read_text()


def section(text, heading):
    match = re.search(rf'^{re.escape(heading)}\n(.*?)(?=^## |\Z)', text, re.M | re.S)
    return match[1] if match else ''


def missing(text, clauses):
    return sorted(name for name, pattern in clauses.items() if not re.search(pattern, text))


class SecurityReview(unittest.TestCase):
    def setUp(self):
        self.files = f.build()
        self.inv = f.source_inventory()
        self.clause = section(source(ACCEPTANCE), '## Security review')

    def test_canonical_clause_is_complete(self):
        self.assertEqual(missing(self.clause, SECURITY_CLAUSE), [])

    def test_heading_without_clause_is_detected(self):
        # Negative control: the heading alone must not satisfy the requirement set.
        hollow = '## Security review\n\nSee the security rules.\n'
        self.assertEqual(set(missing(section(hollow, '## Security review'), SECURITY_CLAUSE)),
                         set(SECURITY_CLAUSE))

    def test_build_fails_closed_without_clause(self):
        tmp = Path(tempfile.mkdtemp(prefix='sec-src-'))
        self.addCleanup(shutil.rmtree, tmp, ignore_errors=True)
        for name, text in (('heading-only.md', '# A\n\n## Security review\n\n## Next\nx\n'),
                           ('absent.md', '# A\n\n## Selecting checks\nx\n')):
            path = tmp / name
            path.write_text(text)
            with self.subTest(name), patch.object(f, 'SECURITY_SOURCE', str(path)):
                with self.assertRaises(ValueError):
                    f.build()

    def test_generated_matrix_embeds_clause_and_keeps_headings(self):
        matrix = self.files[CODEX_MATRIX].decode()
        self.assertIn(f.adapt(f.canonical_section(ACCEPTANCE, '## Security review'), self.inv), matrix)
        self.assertEqual(missing(section(matrix, '## Security review'), SECURITY_CLAUSE), [])
        self.assertEqual(set(re.findall(r'^### ([a-z-]+)$', matrix, re.M)), set(self.inv['agents']))
        self.assertRegex(matrix, r'(?i)one qualified independent reviewer')

    def test_packaged_copies_and_pointers_resolve(self):
        self.assertEqual(missing(section(self.files[CODEX_ACCEPTANCE].decode(), '## Security review'),
                                 SECURITY_CLAUSE), [])
        rules = section(self.files[RULES].decode(), '## Security review')
        self.assertRegex(rules, r'(?is)independent,?\s+qualified security review')
        self.assertRegex(rules, r'(?is)scanner never substitutes')
        self.assertIn('INCOMPLETE', rules)
        self.assertIn('references/acceptance-by-task.md', rules)
        execute = self.files[CODEX_EXECUTE].decode()
        self.assertRegex(execute, r'(?s)`references/agent-selection\.md`\s+\(\*Security review\*\)')
        self.assertRegex(execute, r'(?is)never replaced by a scanner.*INCOMPLETE')
        claude_execute = source('.claude/skills/execute/SKILL.md')
        self.assertRegex(claude_execute, r'(?s)acceptance-by-task\.md`\s+\(\*Security review\*\)')
        self.assertIn('security-auditor', source('.claude/skills/execute/references/agent-selection.md'))

    def test_coordination_guide_uses_one_qualified_reviewer(self):
        chain = section(source(COORDINATION), '## Review Chain')
        self.assertNotRegex(chain, r'(?m)^1\. \*\*code-quality\*\*')
        self.assertNotRegex(chain, r'(?m)^3\. \*\*test-automation\*\*')
        self.assertRegex(chain, r'(?i)one qualified independent reviewer')
        self.assertRegex(chain, r'(?is)security-relevant work.*independent qualified security review')
        self.assertIn('acceptance-by-task', source(COORDINATION))

    def test_stronger_reviewer_policy_overrides_consolidation(self):
        surfaces = {rel: source(rel) for rel in (COORDINATION, '.claude/skills/execute/SKILL.md',
                                                 '.claude/skills/execute/references/agent-selection.md')}
        surfaces[CODEX_EXECUTE] = self.files[CODEX_EXECUTE].decode()
        surfaces[CODEX_MATRIX] = self.files[CODEX_MATRIX].decode().split('## Security review')[0]
        for rel, text in surfaces.items():
            with self.subTest(rel):
                self.assertRegex(text, STRONGER_POLICY)
                self.assertNotRegex(text, r'(?i)add (?:a|any other) specialist only')

    def test_security_role_points_to_independent_review(self):
        self.assertIn(CODEX_ACCEPTANCE, self.files)
        role = tomllib.loads(self.files[SECURITY_ROLE].decode())['developer_instructions']
        for text in (role, self.files[SECURITY_GUIDE].decode()):
            self.assertIn(SECURITY_POINTER, text)
            self.assertRegex(text, r'(?is)work you produced.*never supplies that independent sign-off')
        self.assertNotIn('Independent sign-off:', self.files['.codex/agents/code-quality.toml'].decode())


class MaterialDecisionAgreement(unittest.TestCase):
    def setUp(self):
        self.files = f.build()

    def test_canonical_procedure_is_complete(self):
        text = section(source(DELIVERY_SKILL), '## Material-decision agreement')
        self.assertEqual(missing(text, AGREEMENT_CLAUSE), [])

    def test_generated_procedure_keeps_both_providers(self):
        # adapt() rewrites "Claude Code" to "Codex"; the exported clause must still name both.
        for text in (self.files[CODEX_DELIVERY].decode(), self.files[RULES].decode()):
            self.assertNotRegex(text, r'Codex and (?:from )?an actual Codex')
        exported = section(self.files[CODEX_DELIVERY].decode(), '## Material-decision agreement')
        self.assertEqual(missing(exported, AGREEMENT_CLAUSE), [])

    def test_absent_clause_with_retained_heading_is_detected(self):
        hollow = '## Material-decision agreement\n\nAgree when useful.\n'
        self.assertGreaterEqual(len(missing(section(hollow, '## Material-decision agreement'),
                                            AGREEMENT_CLAUSE)), len(AGREEMENT_CLAUSE) - 1)

    def test_rule_pointer_resolves_in_both_editions(self):
        rule = source(DELIVERY_RULE)
        self.assertRegex(rule, r'(?is)Codex and an actual Claude\s+execution')
        self.assertIn('*Material-decision agreement*', rule)
        self.assertRegex(source(DELIVERY_SKILL), r'(?m)^## Material-decision agreement$')
        # Claude delivery-only install ships the rule and its target skill.
        spec = importlib.util.spec_from_file_location('install_delivery_scopes',
                                                      ROOT / 'scripts/install-delivery.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue({'.claude/rules/delivery.md', '.claude/skills/delivery'} <= set(module.SCOPES))
        # Codex: rules.md carries the rule; the target ships in sdlc-delivery.
        self.assertIn('*Material-decision agreement*', self.files[RULES].decode())
        self.assertRegex(self.files[CODEX_DELIVERY].decode(), r'(?m)^## Material-decision agreement$')

    def test_contract_records_decisions_with_evidence(self):
        outcome = section(source(CONTRACT), '## Outcome contract')
        self.assertRegex(outcome, r'(?is)\*\*Decisions:\*\*.*Codex.*Claude.*evidence ref')
        self.assertRegex(outcome, r'(?is)unavailable.*unknown')
        self.assertRegex(outcome, r'(?is)held INCOMPLETE.*escalated')
        self.assertRegex(section(source(CONTRACT), '## Final report'), r'(?i)material decisions')

    def test_routing_surfaces_agree(self):
        agents = f.instructions().decode()
        self.assertRegex(agents, r'(?is)explicit\s+Codex\s+and\s+actual\s+Claude\s+positions')
        self.assertRegex(agents, r'(?is)independent qualified security\s+review')
        for rel in (CODEX_EXECUTE, '.agents/skills/sdlc-multi-agent-orchestration/SKILL.md'):
            self.assertIn('*Material-decision agreement*', self.files[rel].decode(), rel)
        self.assertIn('*Material-decision agreement*', source('.claude/skills/execute/SKILL.md'))


class InstalledArtifacts(unittest.TestCase):
    OWNER = b'# Owner instructions\nKeep mine.\n'

    def test_installs_resolve_pointers_and_preserve_owner_content(self):
        if not shutil.which('git'):
            self.skipTest('git not available')
        for user, agents in ((True, '.codex/AGENTS.md'), (False, 'AGENTS.md')):
            with self.subTest(user=user):
                root = Path(tempfile.mkdtemp(prefix='agree-')).resolve()
                self.addCleanup(shutil.rmtree, root, ignore_errors=True)
                (root / agents).parent.mkdir(parents=True, exist_ok=True)
                (root / agents).write_bytes(self.OWNER)
                f.install(root, user=user)
                self.assertEqual(f.install(root, user=user, check=True), [])
                installed = (root / agents).read_bytes()
                self.assertTrue(installed.startswith(self.OWNER))
                self.assertEqual(installed.count(f.BEGIN.encode()), 1)
                for rel in (CODEX_ACCEPTANCE, CODEX_MATRIX):
                    self.assertEqual(missing(section((root / rel).read_text(), '## Security review'),
                                             SECURITY_CLAUSE), [], rel)
                self.assertIn('references/acceptance-by-task.md',
                              section((root / RULES).read_text(), '## Security review'))
                for rel in (SECURITY_ROLE, SECURITY_GUIDE):
                    self.assertIn(SECURITY_POINTER, (root / rel).read_text(), rel)
                self.assertRegex((root / CODEX_EXECUTE).read_text(), STRONGER_POLICY)
                self.assertEqual(missing(section((root / CODEX_DELIVERY).read_text(),
                                                 '## Material-decision agreement'), AGREEMENT_CLAUSE), [])
                f.install(root, user=user, uninstall=True)
                self.assertEqual(snapshot(root), {agents: self.OWNER})


if __name__ == '__main__':
    unittest.main()
