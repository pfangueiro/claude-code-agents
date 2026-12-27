"""The shared role reporting contract, its pointers in both editions and the category mapping.

Offline. Reads canonical sources, builds the Codex edition in memory and installs it only into
disposable roots. These checks prove packaging, pointer resolution and required content. They do
not measure whether an agent follows the contract.
"""
import json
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
from test_documentation import heading_slugs, local_targets

RULE = ROOT / '.claude/rules/delivery.md'
COORDINATION = ROOT / '.claude/lib/agent-coordination.md'
PATTERNS = ROOT / '.claude/lib/sdlc-patterns.md'
TEMPLATES = ROOT / '.claude/lib/agent-templates.json'
RULES = '.codex/framework/rules.md'
HEADING = '## Role reporting'
MODELS = {
    'api-backend': 'sonnet', 'architecture-planner': 'sonnet', 'code-quality': 'sonnet',
    'database-architect': 'sonnet', 'devops-automation': 'sonnet', 'documentation-maintainer': 'haiku',
    'frontend-specialist': 'sonnet', 'incident-commander': 'opus', 'meta-agent': 'opus',
    'performance-optimizer': 'sonnet', 'security-auditor': 'opus', 'sre-specialist': 'sonnet',
    'test-automation': 'sonnet',
}
CONTRACT = {
    'objective and scope': r'\*\*Objective and scope\*\*',
    'artifacts and evidence': r'\*\*Artifacts and evidence\*\*',
    'limitations and handoff': r'\*\*Limitations and next handoff\*\*',
    'implementer gives no verdict': r'(?m)^\| Implementer \|.*no verdict on its own work',
    'reviewer names base and head': r'(?m)^\| Reviewer \|.*base and head SHA.*PASS, FAIL or INCOMPLETE',
    'reviewer states independence': r'(?m)^\| Reviewer \|.*independence from the author',
    'investigator': r'(?m)^\| Investigator \|.*does not authorize a fix',
    'specialist verdict only as reviewer': r'(?m)^\| Specialist \|.*only when assigned as reviewer',
    'coordinator cites the reviewer': r"(?m)^\| Coordinator \|.*Cites the reviewer's verdict",
    'reported': r'\*\*Reported\*\*',
    'receipt-verified': r'\*\*Receipt-verified\*\*',
    'independently verified': r'\*\*Independently verified\*\*',
}
# Prose that orders a model change. A static `model:` default in frontmatter is not such an order.
FORCED_MODEL = re.compile(r'(?i)\b(?:force|always use|must use|switch to|by using)\s+(?:the\s+)?(?:opus|sonnet|haiku)\b')


def section(text, heading):
    match = re.search(rf'^{re.escape(heading)}\n(.*?)(?=^## |\Z)', text, re.M | re.S)
    return match[1] if match else ''


def missing(text):
    return sorted(name for name, pattern in CONTRACT.items() if not re.search(pattern, text))


def broken_links(path):
    """Relative links whose file, or whose heading in a Markdown file, does not exist."""
    broken = []
    for target in local_targets(path.read_text()):
        rel, _, anchor = target.partition('#')
        resolved = (path.parent / rel).resolve() if rel else path
        if not resolved.exists() or (anchor and anchor not in heading_slugs(resolved.read_text())):
            broken.append(target)
    return broken


class Contract(unittest.TestCase):
    def test_canonical_contract_is_complete(self):
        self.assertEqual(missing(section(RULE.read_text(), HEADING)), [])

    def test_hollow_contract_is_detected(self):
        self.assertEqual(set(missing(section(f'{HEADING}\n\nReport your work.\n', HEADING))), set(CONTRACT))

    def test_contract_ships_in_codex_rules(self):
        self.assertEqual(missing(section(f.build()[RULES].decode(), HEADING)), [])

    def test_build_refuses_a_missing_or_empty_contract(self):
        for name, text in (('absent', '# Rule\n'), ('empty', f'# Rule\n\n{HEADING}\n\n## Next\nx\n')):
            with self.subTest(name), tempfile.TemporaryDirectory(prefix='role-src-') as tmp:
                path = Path(tmp) / 'delivery.md'
                path.write_text(text)
                with patch.object(f, 'REPORTING_SOURCE', str(path)), \
                        self.assertRaisesRegex(ValueError, 'Role reporting'):
                    f.build()


class Pointers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.files = f.build()
        cls.agents = f.source_inventory()['agents']

    def test_claude_agents_point_once_and_keep_model_defaults(self):
        self.assertEqual(set(self.agents), set(MODELS))
        for name in self.agents:
            with self.subTest(name):
                meta, body = f.frontmatter(ROOT / f'.claude/agents/{name}.md')
                self.assertEqual(meta['model'], MODELS[name])
                # The factory carries its own pointer and the one its template hands on.
                self.assertEqual(body.count(f.REPORTING_POINTER_CLAUDE), 2 if name == 'meta-agent' else 1)
                self.assertNotIn('Receipt-verified', body)

    def test_claude_template_for_generated_agents_carries_the_pointer(self):
        body = (ROOT / '.claude/agents/meta-agent.md').read_text()
        template = body[body.index('## Output Format'):body.index('Add `model: <id>` to the frontmatter')]
        self.assertIn(f.REPORTING_POINTER_CLAUDE, template)

    def test_codex_profiles_and_guides_point_to_the_packaged_contract(self):
        for name in self.agents:
            role = tomllib.loads(self.files[f'.codex/agents/{name}.toml'].decode())['developer_instructions']
            guide = self.files[f'.agents/skills/sdlc-agent-{name}/SKILL.md'].decode()
            for kind, text in (('profile', role), ('guide', guide)):
                with self.subTest(name=name, kind=kind):
                    self.assertEqual(text.count(f.REPORTING_POINTER_CODEX), 1)
                    self.assertNotIn(f.REPORTING_POINTER_CLAUDE, text)
                    self.assertNotIn('Receipt-verified', text)
        self.assertIn(f'`{RULES}`', f.REPORTING_POINTER_CODEX)

    def test_codex_factory_hands_the_pointer_to_generated_profiles(self):
        role = tomllib.loads(self.files['.codex/agents/meta-agent.toml'].decode())['developer_instructions']
        instruction, _, rest = role.partition(f.REPORTING_POINTER_CODEX)
        self.assertRegex(instruction[-300:], r'(?s)next line in the generated `developer_instructions`')
        self.assertTrue(rest.strip())

    def test_role_without_pointer_is_refused(self):
        # An unpointed role stops the whole build. The same build with its real source succeeds in setUpClass.
        real = f.frontmatter

        def without_pointer(path):
            meta, body = real(path)
            return meta, body.replace(f.REPORTING_POINTER_CLAUDE, '') if path.stem == 'api-backend' else body

        with patch.object(f, 'frontmatter', without_pointer), \
                self.assertRaisesRegex(ValueError, 'missing role reporting pointer: api-backend'):
            f.build()

    def test_installed_pointers_resolve_for_user_and_project(self):
        if not shutil.which('git'):
            self.skipTest('git not available')
        for user in (True, False):
            with self.subTest(user=user), tempfile.TemporaryDirectory(prefix='role-install-') as tmp:
                root = Path(tmp).resolve()
                f.install(root, user=user)
                for name in self.agents:
                    text = (root / f'.codex/agents/{name}.toml').read_text()
                    target = re.search(r'\*Role reporting\* contract in `([^`]+)`', text)[1]
                    self.assertEqual(missing(section((root / target).read_text(), HEADING)), [], name)


class ModelLanguage(unittest.TestCase):
    def test_forced_model_wording_is_detected(self):
        for text in ('Immediately escalate and force Opus model for:', 'ALWAYS use Opus',
                     'minimizing costs by using the Haiku model'):
            self.assertRegex(text, FORCED_MODEL)
        self.assertNotRegex('The `model:` line is a static native default, such as opus.', FORCED_MODEL)

    def test_agents_and_libraries_do_not_force_a_model(self):
        for path in (*sorted((ROOT / '.claude/agents').glob('*.md')), COORDINATION, PATTERNS):
            with self.subTest(path.name):
                self.assertNotRegex(path.read_text(), FORCED_MODEL)


class CategoryMapping(unittest.TestCase):
    def test_one_mapping_covers_every_shipped_specialist(self):
        table = section(PATTERNS.read_text(), '## Category Mapping')
        rows = dict(re.findall(r'^\| ([^|]+?) \| [^|]+ \| ([a-z][a-z, -]+) \|$', table, re.M))
        self.assertLessEqual({'Planning', 'Design', 'Development', 'Testing', 'Deployment', 'Maintenance',
                              'Security', 'Quality', 'SRE'}, set(rows))
        listed = {name for cell in rows.values() for name in cell.split(', ')}
        self.assertEqual(listed, set(f.source_inventory()['agents']))
        self.assertRegex(table, r'(?i)security and quality apply from planning through maintenance')

    def test_no_second_mapping_or_fixed_order(self):
        for path in (PATTERNS, COORDINATION):
            with self.subTest(path.name):
                text = path.read_text()
                self.assertNotIn('**Recommended Agents**', text)
                self.assertNotIn('## Priority Rules', text)
                self.assertNotRegex(text, r'(?m)^Agents: ')
        with self.subTest(TEMPLATES.name):
            library = json.loads(TEMPLATES.read_text())
            # Any other top-level key could hold a second mapping under a new name.
            self.assertEqual(set(library), {'templates'})
            self.assertEqual(set(library['templates']), set(f.source_inventory()['agents']))
        with self.subTest('meta-agent template cites the mapping'):
            analyze = json.loads(TEMPLATES.read_text())['templates']['meta-agent']['instructions']['analyze']
            self.assertRegex(analyze, r'category mapping in sdlc-patterns\.md')

    def test_urgency_leadership_and_dependency_are_separate(self):
        body = section(COORDINATION.read_text(), '## Urgency, Leadership and Dependency')
        for question in ('Urgency', 'Leadership', 'Dependency'):
            self.assertRegex(body, rf'(?m)^\| \*\*{question}\*\*')

    def test_library_links_resolve(self):
        for path in (PATTERNS, COORDINATION):
            with self.subTest(path.name):
                self.assertEqual(broken_links(path), [])


if __name__ == '__main__':
    unittest.main()
