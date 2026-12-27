"""Consequential reuse records and one-fact worker clarification in both editions.

Offline. Reads canonical sources and builds the Codex edition in memory. The search cases run the
exact command each edition ships against disposable Git repositories. These checks prove required
content, export and command behavior. They do not measure whether an agent follows the guidance.
"""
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

RULE = ROOT / '.claude/rules/code-quality.md'
WORKERS = ROOT / '.claude/skills/multi-agent-orchestration/SKILL.md'
CODEX_RULES = '.codex/framework/rules.md'
CODEX_WORKERS = '.agents/skills/sdlc-multi-agent-orchestration/SKILL.md'
REUSE_HEADING = '## Right-Sized Change & Reuse'
HEADING = '## Clarifying one missing fact'
# Fixture repositories must not depend on the personal or system Git configuration.
GIT_ENV = {**f.git_env(), 'GIT_CONFIG_GLOBAL': '/dev/null', 'GIT_CONFIG_NOSYSTEM': '1'}

REUSE = {
    'consequential choices only': r'(?i)consequential reuse choice',
    'strongest candidate': r'(?i)strongest existing candidate',
    'concrete unmet requirement': r'(?i)concrete requirement it does not meet',
    'local first': r'(?i)search the repository and installed dependencies first',
    'external only for open public facts': r'(?i)look outside only for a relevant public fact they leave unanswered',
    'no install authority': r'(?i)never authorizes installing a package',
}
CLARIFICATION = {
    'local first': r'(?i)search the assigned input first',
    'external only for open public facts': r'(?i)public source only for a relevant public fact',
    'one precise fact': r'(?i)ask the coordinator for one precise fact',
    'missing caller example': r'(?i)missing caller',
    'exact input': r'(?i)exact input',
    'source, not conclusion': r"(?i)not the implementer's conclusion",
    'answer cites source': r'(?i)path and line at that input, or says it is unknown',
    'failed search is not absence': r'(?i)any other failure means the source was not searched',
    'stop when resolved': r'(?i)evidence resolves the question',
    'stop without progress': r'(?i)reply adds nothing new',
    'stop on stale context': r'(?i)input has changed',
    'stop at authority': r'(?i)authority nobody has given',
    'stop at limit': r'(?i)agreed limit',
    'no automatic rounds': r'(?i)never start another round automatically',
    'named gap': r'(?i)named gap',
    'dependent work incomplete': r'(?i)INCOMPLETE',
    'independent work continues': r'(?i)continue work that does not depend on it',
}


def section(text, heading):
    """The section body with wrapped lines joined, so patterns do not depend on line breaks."""
    match = re.search(rf'^{re.escape(heading)}\n(.*?)(?=^## |\Z)', text, re.M | re.S)
    return ' '.join(match[1].split()) if match else ''


def missing(text, clauses):
    return sorted(name for name, pattern in clauses.items() if not re.search(pattern, text))


def search_command(text):
    """The one caller search the section ships, as its literal template."""
    commands = re.findall(r'`(git grep [^`]+)`', text)
    if len(commands) != 1:
        raise AssertionError(f'expected one shipped caller search, found {commands}')
    return commands[0]


class Guidance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        files = f.build()
        cls.reuse = {'claude': section(RULE.read_text(), REUSE_HEADING),
                     'codex': section(files[CODEX_RULES].decode(), REUSE_HEADING)}
        cls.workers = {'claude': section(WORKERS.read_text(), HEADING),
                       'codex': section(files[CODEX_WORKERS].decode(), HEADING)}

    def test_reuse_record_is_complete_in_both_editions(self):
        for edition, text in self.reuse.items():
            with self.subTest(edition):
                self.assertEqual(missing(text, REUSE), [])

    def test_clarification_is_complete_in_both_editions(self):
        for edition, text in self.workers.items():
            with self.subTest(edition):
                self.assertEqual(missing(text, CLARIFICATION), [])

    def test_guidance_without_the_clauses_is_detected(self):
        # Negative control. Vague advice under the right heading, or no section, satisfies nothing.
        for heading, clauses in ((REUSE_HEADING, REUSE), (HEADING, CLARIFICATION)):
            for text in (f'{heading}\n\nReuse code and ask when something is unclear.\n', '# Other\n'):
                with self.subTest(heading=heading, text=text):
                    self.assertEqual(set(missing(section(text, heading), clauses)), set(clauses))

    def test_editions_ship_the_same_search(self):
        self.assertEqual(search_command(self.workers['claude']), search_command(self.workers['codex']))

    def test_codex_section_names_no_claude_tool(self):
        self.assertTrue(self.workers['codex'])
        self.assertNotRegex(self.workers['codex'], r'SendMessage|AskUserQuestion|subagent_type|\.claude/')


@unittest.skipUnless(shutil.which('git'), 'git not available')
class CallerSearch(unittest.TestCase):
    """The shipped search answers a missing caller locally and never turns a failure into absence."""

    @classmethod
    def setUpClass(cls):
        texts = {'claude': WORKERS.read_text(), 'codex': f.build()[CODEX_WORKERS].decode()}
        cls.templates = {edition: search_command(section(text, HEADING)) for edition, text in texts.items()}

    def setUp(self):
        self.repo = Path(tempfile.mkdtemp(prefix='clarify-')).resolve()
        self.addCleanup(shutil.rmtree, self.repo, ignore_errors=True)
        self.git('init', '-q')
        self.write('src/total.py', 'def parse_total(raw):\n    return int(raw)\n')
        self.before = self.commit()
        self.write('tools/report.py', 'from src.total import parse_total\nprint(parse_total("3"))\n')
        self.after = self.commit()

    def git(self, *args):
        return subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', *args],
                              cwd=self.repo, env=GIT_ENV, capture_output=True, text=True,
                              check=True).stdout.strip()

    def write(self, rel, text):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def commit(self):
        self.git('add', '-A')
        self.git('commit', '-qm', 'fixture')
        return self.git('rev-parse', 'HEAD')

    def search(self, template, name, sha):
        argv = shlex.split(template.replace('<name>', name).replace('<SHA>', sha))
        self.assertNotIn('<', ' '.join(argv))
        return subprocess.run(argv, cwd=self.repo, env=GIT_ENV, capture_output=True, text=True)

    def test_missing_caller_is_answered_with_path_and_line(self):
        for edition, template in self.templates.items():
            with self.subTest(edition):
                found = self.search(template, 'parse_total', self.after)
                self.assertEqual(found.returncode, 0)
                self.assertIn(f'{self.after}:tools/report.py:2:', found.stdout)

    def test_answer_belongs_to_its_exact_input(self):
        for edition, template in self.templates.items():
            with self.subTest(edition):
                stale = self.search(template, 'parse_total', self.before)
                self.assertEqual(stale.returncode, 0)
                self.assertNotIn('tools/report.py', stale.stdout)

    def test_inaccessible_source_differs_from_no_match(self):
        for edition, template in self.templates.items():
            with self.subTest(edition):
                absent = self.search(template, 'no_such_name', self.after)
                self.assertEqual((absent.returncode, absent.stdout), (1, ''))
                inaccessible = self.search(template, 'parse_total', 'f' * 40)
                self.assertNotIn(inaccessible.returncode, (0, 1))
                self.assertEqual(inaccessible.stdout, '')


if __name__ == '__main__':
    unittest.main()
