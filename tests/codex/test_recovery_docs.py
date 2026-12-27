"""Active documentation for resuming work and for the optional cleanup after uninstall.

Offline. Reads the current guides and both editions of the resume and handoff guidance, and runs the
documented removal commands only in a disposable home. The wording check covers known ways to demand
a repeated confirmation. It does not measure what an agent does. Changelog history is not checked.
"""
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'codex'))
import framework as f

# Each pattern selects the passages of an active guide that describe resuming.
PASSAGES = {
    'README.md': (r'(?m)^\| `/resume-session` \|.*$', r'(?ms)^### Save and resume work$.*?(?=^---$)'),
    'CLAUDE.md': (r'(?m)^- \*\*`/resume-session .*$',),
    '.claude/commands/README.md': (r'(?ms)^### `/resume-session`.*?(?=^### )',),
    'codex/FEATURES.md': (r'(?m)^\| Handoff / save / resume \|.*$',),
}
CLAUDE_GUIDANCE = ('.claude/commands/resume-session.md', '.claude/skills/handoff/SKILL.md')
CODEX_GUIDANCE = ('sdlc-resume-session', 'sdlc-handoff')
AGREEMENT = r'(?:confirm|approv|agree)'
REPEATED_CONFIRMATION = (
    rf'(?<!not )(?<!never )(?<!without )\bwait(?:s|ing)?\b[^.|]{{0,60}}\b{AGREEMENT}',
    r'(?<!not )(?<!never )\bconfirms?\b[^.|]{0,40}\btask\b[^.|]{0,40}\bbefore\b',
    rf'\b(?:only after|until|unless|once) (?:you|the user)\b[^.|]{{0,30}}\b{AGREEMENT}',
    r'\bapprovals? (?:have|has) expired\b',
)
REMOVAL_TARGET = re.compile(r'~/\.claude/[\w.*-][\w./*-]*')


def plain(text):
    return re.sub(r'\s+', ' ', re.sub(r'[*`]', '', text)).lower()


def repeated_confirmation(text):
    return [match.group() for pattern in REPEATED_CONFIRMATION for match in re.finditer(pattern, plain(text))]


def removal_commands(markdown):
    """Every `rm -rf` command in the bash blocks, with continued lines joined."""
    blocks = re.findall(r'^```bash\n(.*?)^```', markdown, re.M | re.S)
    lines = '\n'.join(blocks).replace('\\\n', ' ').splitlines()
    return [line for line in lines if line.startswith('rm -rf ')]


class ResumeDocumentation(unittest.TestCase):
    def test_active_guides_do_not_demand_a_repeated_confirmation(self):
        for rel, patterns in PASSAGES.items():
            text = (ROOT / rel).read_text()
            for pattern in patterns:
                with self.subTest(guide=rel, passage=pattern):
                    passage = re.search(pattern, text)
                    self.assertIsNotNone(passage, 'resume passage not found')
                    self.assertEqual(repeated_confirmation(passage.group()), [])

    def test_shipped_guidance_of_both_editions_does_not_demand_it(self):
        texts = {rel: (ROOT / rel).read_text() for rel in CLAUDE_GUIDANCE}
        built = f.build()
        texts.update({name: built[f'.agents/skills/{name}/SKILL.md'].decode() for name in CODEX_GUIDANCE})
        for name, text in texts.items():
            with self.subTest(name):
                self.assertEqual(repeated_confirmation(text), [])

    def test_check_separates_repeated_confirmation_from_valid_guidance(self):
        for stale in ('Restates the decision, then waits for your confirmation',
                      'then confirm the task with you before continuing',
                      'The user selects the note and confirms the task before work continues',
                      'Recovery is confirmed only after you agree on the task and next step.',
                      'Do not change files until the user approves.',
                      'A note is history, so its approvals have expired'):
            with self.subTest(stale):
                self.assertEqual(len(repeated_confirmation(stale)), 1)
        for valid in ('When the task clearly matches, continue without asking for confirmation.',
                      'It does not wait for another confirmation.',
                      'Ask one question when the next step needs new authority.',
                      'A recorded approval is history, not a grant.',
                      'While a conflict is unresolved, say "note loaded, recovery is not confirmed".'):
            with self.subTest(valid):
                self.assertEqual(repeated_confirmation(valid), [])


class InstalledCommandIndex(unittest.TestCase):
    """The command index is copied to ~/.claude/commands, where the source checkout's docs/ is missing."""

    def setUp(self):
        self.source = ROOT / '.claude/commands/README.md'
        self.text = self.source.read_text()
        self.links = re.findall(r'\]\(([^)#\s]+)', self.text)

    def test_practice_guides_are_named_as_source_checkout_paths(self):
        self.assertEqual([link for link in self.links if re.match(r'(?:\.\./)+docs/', link)], [])
        for guide in ('docs/CONFIGURATION-REVIEW.md', 'docs/RECOVERY-CHECKS.md'):
            with self.subTest(guide):
                self.assertTrue((ROOT / guide).is_file())
                line, = [line for line in self.text.splitlines() if guide in line]
                self.assertIn(f'`{guide}`', line)
                self.assertIn('framework source checkout', line)

    def test_handoff_link_works_inside_the_installed_tree(self):
        self.assertIn('../skills/handoff/SKILL.md', self.links)
        target = (self.source.parent / '../skills/handoff/SKILL.md').resolve()
        self.assertTrue(target.is_file())
        self.assertTrue(target.is_relative_to(ROOT / '.claude'))


class CleanupDocumentation(unittest.TestCase):
    def remaining_after(self, command):
        """Run one documented removal in a disposable home and return the files that are left."""
        targets = shlex.split(command, comments=True)[2:]
        for target in targets:
            # Checked before anything runs, so an edited guide cannot reach outside the home.
            self.assertRegex(target, rf'\A{REMOVAL_TARGET.pattern}\Z')
            self.assertNotIn('..', target)
        with tempfile.TemporaryDirectory(prefix='recovery-docs-') as tmp:
            profile = Path(tmp).resolve() / '.claude'
            for rel in ('sessions/my-task.md', 'sessions/auto-kept.md', 'compaction-snapshots/scope/record.json',
                        'analytics/events.jsonl', 'skills/example/SKILL.md'):
                (profile / rel).parent.mkdir(parents=True, exist_ok=True)
                (profile / rel).write_text(rel)
            result = subprocess.run(['/bin/sh', '-c', f'rm -rf {" ".join(targets)}'], cwd=tmp, timeout=20,
                                    env={'HOME': str(profile.parent), 'PATH': os.defpath},
                                    capture_output=True, text=True, check=False)
            self.assertEqual((result.returncode, result.stderr), (0, ''))
            return {path.relative_to(profile).as_posix() for path in profile.rglob('*') if path.is_file()}

    def test_documented_removals_keep_manual_notes(self):
        commands = removal_commands((ROOT / 'INSTALL.md').read_text())
        self.assertTrue(commands, 'no removal command found in INSTALL.md')
        for command in commands:
            with self.subTest(command):
                self.assertLessEqual({'sessions/my-task.md', 'sessions/auto-kept.md'}, self.remaining_after(command))

    def test_removal_of_notes_is_detected(self):
        for target in ('~/.claude/sessions', '~/.claude/sess*', '~/.claude/sessions/my-task.md'):
            with self.subTest(target):
                command, = removal_commands(f'```bash\nrm -rf ~/.claude/analytics \\\n  {target}\n```\n')
                self.assertNotIn('sessions/my-task.md', self.remaining_after(command))

    def test_unsafe_target_is_refused_before_it_runs(self):
        for target in ('~', '~/.claude', '~/.claude/', '/tmp/example', '~/.claude/../example', '"$HOME"'):
            with self.subTest(target), self.assertRaises(AssertionError):
                self.remaining_after(f'rm -rf {target}')


if __name__ == '__main__':
    unittest.main()
