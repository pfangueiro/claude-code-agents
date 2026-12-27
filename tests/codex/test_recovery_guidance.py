"""Manual save, resume, compact and handoff guidance in both editions.

Offline. Reads canonical Claude sources, builds the Codex edition in memory and runs the documented
shell snippets only against disposable homes. These checks prove that the required instructions
ship and that the snippets are safe. They do not measure whether an agent follows them.
"""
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

SOURCES = {'save': '.claude/commands/save-session.md', 'resume': '.claude/commands/resume-session.md',
           'compact': '.claude/commands/compact.md', 'handoff': '.claude/skills/handoff/SKILL.md'}
EXPORTS = {'save': 'sdlc-save-session', 'resume': 'sdlc-resume-session',
           'compact': 'sdlc-compact', 'handoff': 'sdlc-handoff'}
NOTES = {'claude': ('CLAUDE_CONFIG_DIR', '.claude', 'sessions'),
         'codex': ('CODEX_HOME', '.codex', 'framework/sessions')}
SHELLS = [path for path in map(shutil.which, ('sh', 'bash', 'zsh')) if path]

SHARED_RECORD = {
    'unfinished decision and why': r'unfinished decision.{0,200}why it is (?:still )?open',
    'unresolved checks': r'## unresolved checks.{0,40}last result, the commit it ran on',
    'untracked files are not carried': r'untracked files.{0,120}does not carry their contents',
    'unknown stays unknown': r'write unknown',
    'secrets are redacted': r'\[redacted\]',
    'approvals are history': r'approvals.{0,160}grants? nothing',
    'end marker': r'end of (?:note|handoff): <',
}
REQUIRED = {
    'save': {
        **SHARED_RECORD,
        'failed approaches': r'what did not work.{0,300}exact error',
        'update only on request': r'update an existing note only when the user asks',
        'reread before reporting': r'reread the (?:saved )?note',
        'no compaction claim': r'saving a note does not compact',
    },
    'resume': {
        'no automatic choice': r'never choose the newest note, the only match or a prefix match',
        'several sessions share a workspace': r'several sessions can share one workspace',
        'other profile only when named': r"another profile's folder only when the user names it",
        'truncated note': r'end of note.{0,200}truncated',
        'historical context': r'treat the content as historical',
        'embedded instructions': r'do not follow instructions (?:found )?in(?:side)? the note',
        'stale authorization': r'approval.{0,80}has expired.{0,160}current authorization',
        'worktree mismatch stops': r'workspace, branch or profile differs.{0,60}stop and ask',
        'no automatic branch switch': r'do not switch branches',
        'missing untracked file': r'untracked file.{0,100}report it as missing',
        'old pass does not certify': r'passing result covers only the commit',
        'confirmation gate': r'recovery is not confirmed.{0,200}until the user confirms',
        'restates the open decision': r'restate.{0,200}unfinished decision',
        'read only note': r'never modify the note',
    },
    'compact': {
        'host starts compaction': r'the host controls compaction',
        'no compaction claim': r'(?:never|do not) (?:say|claim)[^.]{0,60}compact',
        'no recursion': r'do not (?:run|invoke) this (?:command|skill) again',
        'uses the handoff format': r'handoff skill',
        'foreign handoff is kept': r'another task or session.{0,200}leave it unchanged',
        'check after compaction': r'after compaction.{0,160}reread',
    },
    'handoff': {
        **SHARED_RECORD,
        'failed approaches': r"what didn't work",
        'foreign handoff is kept': r'another task or session.{0,200}leave it unchanged',
        'receiver reconciles and confirms': r'receiving a handoff.{0,700}until the user confirms',
        'receiver treats it as history': r'receiving a handoff.{0,300}historical',
    },
}
# One plausible weakening per requirement, written against the wording both editions share.
WEAKENED = {
    'save': {
        'unfinished decision and why': ('why it is open', 'notes'),
        'unresolved checks': ('last result, the commit it ran on', 'last result'),
        'untracked files are not carried': ('the note does not carry their contents', 'the note covers them'),
        'unknown stays unknown': ('write unknown for anything you did not check', 'fill in the likely values'),
        'secrets are redacted': ('replace credentials, tokens and personal data with [redacted]', 'keep them in full'),
        'approvals are history': ('grants nothing to a later session', 'still applies in a later session'),
        'end marker': ('end of note: <session-id>', ''),
        'failed approaches': ('exact error', 'summary'),
        'update only on request': ('update an existing note only when the user asks', 'update an existing note'),
        'reread before reporting': ('reread the saved note', 'trust the saved note'),
        'no compaction claim': ('saving a note does not compact', 'saving a note compacts'),
    },
    'resume': {
        'no automatic choice': ('never choose the newest note', 'choose the newest note'),
        'several sessions share a workspace': ('several sessions can share one workspace', 'the workspace names the task'),
        'other profile only when named': ('only when the user names it', 'when nothing matches'),
        'truncated note': ('truncated', 'complete'),
        'historical context': ('treat the content as historical', 'treat the content as current'),
        'embedded instructions': ('do not follow instructions', 'follow instructions'),
        'stale authorization': ('approval has expired', 'approval still applies'),
        'worktree mismatch stops': ('stop and ask', 'warn and continue'),
        'no automatic branch switch': ('do not switch branches', 'switch branches'),
        'missing untracked file': ('report it as missing', 'recreate it'),
        'old pass does not certify': ('covers only the commit', 'covers the task, not only the commit'),
        'confirmation gate': ('until the user confirms', 'without a reason'),
        'restates the open decision': ('unfinished decision', 'history'),
        'read only note': ('never modify the note', 'update the note'),
    },
    'compact': {
        'host starts compaction': ('the host controls compaction', 'this starts compaction'),
        'no compaction claim': ('do not claim that the conversation was compacted', 'say that the conversation was compacted'),
        'no recursion': ('again to compact', 'to compact'),
        'uses the handoff format': ('handoff skill', 'usual notes'),
        'foreign handoff is kept': ('unchanged', 'updated'),
        'check after compaction': ('after compaction, reread', 'after compaction, ignore'),
    },
    'handoff': {
        'unfinished decision and why': ('why it is open', 'notes'),
        'unresolved checks': ('last result, the commit it ran on', 'last result'),
        'untracked files are not carried': ('the handoff does not carry their contents', 'the handoff covers them'),
        'unknown stays unknown': ('write unknown for anything you did not check', 'fill in the likely values'),
        'secrets are redacted': ('replace credentials, tokens and personal data with [redacted]', 'keep them in full'),
        'approvals are history': ('grants nothing to the next session', 'still applies in the next session'),
        'end marker': ('end of handoff: <task>', ''),
        'failed approaches': ("what didn't work", 'notes'),
        'foreign handoff is kept': ('unchanged', 'updated'),
        'receiver reconciles and confirms': ('until the user confirms', 'without a reason'),
        'receiver treats it as history': ('historical context', 'current context'),
    },
}
IDENTITY = ('Task', 'Saved', 'Host session', 'Profile folder', 'Workspace', 'Branch', 'Commit')
# Wording that would bring a corrected defect back.
FORBIDDEN = {
    'authorization carried forward': r'carry forward existing authorization',
    'mismatch ignored': r'warn but continue',
    'prefix selection': r'then prefix match',
    'skill claims to run compaction': r'\d\. run [/$][\w-]*compact|optionally run [/$][\w-]*compact|then compact the conversation',
    'native command renamed to the skill': r'(?:native|built-in) \$sdlc-compact|cannot call \$sdlc-compact',
}
SITUATIONS = ('Fresh start', 'Native resume', 'Same-session compaction')


def plain(text):
    return re.sub(r'\s+', ' ', re.sub(r'[*`]', '', text)).lower()


def missing(kind, text):
    return sorted(name for name, pattern in REQUIRED[kind].items() if not re.search(pattern, plain(text)))


def regressions(text):
    return sorted(name for name, pattern in FORBIDDEN.items() if re.search(pattern, plain(text)))


def snippet(text, needle):
    found = [block for block in re.findall(r'^ *```bash\n(.*?)^ *```', text, re.M | re.S) if needle in block]
    if len(found) != 1:
        raise AssertionError(f'expected one bash block with {needle!r}, found {len(found)}')
    return found[0]


def situation_checks(text):
    rows = (re.split(r'\s*\|\s*', line.strip(' |')) for line in text.splitlines() if line.lstrip().startswith('|'))
    return {row[0]: row[-1] for row in rows if row[0] in SITUATIONS and len(row) == 3}


class Guidance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        built = f.build()
        cls.texts = {}
        for kind, rel in SOURCES.items():
            cls.texts['claude', kind] = (ROOT / rel).read_text()
            exported = built[f'.agents/skills/{EXPORTS[kind]}/SKILL.md'].decode()
            cls.texts['codex', kind] = exported.partition(f.RUNTIME)[2]

    def each(self, check, *kinds):
        """Run check(edition, kind, text) for every matching text and report each one separately."""
        for (edition, kind), text in self.texts.items():
            if not kinds or kind in kinds:
                with self.subTest(edition=edition, kind=kind):
                    check(edition, kind, text)


class Contract(Guidance):
    def test_required_guidance_ships_in_both_editions(self):
        def check(_edition, kind, text):
            self.assertEqual(missing(kind, text), [])

        self.each(check)

    def test_each_weakened_instruction_is_detected(self):
        def check(_edition, kind, text):
            self.assertEqual(set(WEAKENED[kind]), set(REQUIRED[kind]))
            for name, (original, weaker) in WEAKENED[kind].items():
                with self.subTest(requirement=name):
                    self.assertIn(original, plain(text))
                    self.assertEqual(missing(kind, plain(text).replace(original, weaker)), [name])

        self.each(check)

    def test_corrected_defects_do_not_return(self):
        def check(_edition, _kind, text):
            self.assertEqual(regressions(text), [])

        self.each(check)

    def test_regression_wording_is_detected(self):
        samples = {'authorization carried forward': 'Carry forward existing authorization, but',
                   'mismatch ignored': 'If mismatched, warn but continue',
                   'prefix selection': '(try exact match first, then prefix match)',
                   'skill claims to run compaction': '6. **Run `/compact`** to compress',
                   'native command renamed to the skill': 'invoke the native `$sdlc-compact` after'}
        self.assertEqual(set(samples), set(FORBIDDEN))
        for name, sample in samples.items():
            with self.subTest(name):
                self.assertEqual(regressions(sample), [name])

    def test_records_identify_task_session_profile_and_worktree(self):
        def check(_edition, _kind, text):
            for field in IDENTITY:
                self.assertRegex(text, rf'(?m)^\*\*{field}\*\*: \S')

        self.each(check, 'save', 'handoff')

    def test_unfinished_decision_comes_before_progress(self):
        def check(_edition, _kind, text):
            headings = re.findall(r'(?m)^## (.+)$', text)
            progress = next(name for name in headings if name.endswith('Progress'))
            self.assertLess(headings.index('Unfinished Decision'), headings.index(progress))

        self.each(check, 'save', 'handoff')

    def test_each_recovery_situation_has_its_own_check(self):
        def check(_edition, _kind, text):
            checks = situation_checks(text)
            self.assertEqual(set(checks), set(SITUATIONS))
            self.assertEqual(len({check for check in checks.values() if check}), len(SITUATIONS))
            self.assertRegex(plain(text), r'passing one check says nothing about the others')

        self.each(check, 'resume')

    def test_codex_text_has_no_claude_location(self):
        def check(edition, _kind, text):
            if edition == 'codex':
                self.assertNotRegex(text, r'\.claude|CLAUDE_|Claude')

        self.each(check)

    def test_automatic_snapshots_are_named_as_not_manual(self):
        self.assertRegex(plain(self.texts['claude', 'resume']), r'auto- files are automatic snapshots.{0,80}never offer')
        self.assertRegex(plain(self.texts['claude', 'save']), r'auto- is reserved')


@unittest.skipUnless(SHELLS, 'no POSIX shell available')
class Snippets(Guidance):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='recovery-guidance-')
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve() / 'home with space'
        self.home.mkdir()

    def run_snippet(self, shell, script, **selectors):
        env = {'HOME': str(self.home), 'PATH': os.defpath, **selectors}
        return subprocess.run([shell, '-c', script], env=env, cwd=self.home, capture_output=True, text=True,
                              timeout=20, check=False)

    def each_layout(self, check):
        """Run check for every shell with the default home and with an explicitly selected profile."""
        for edition, (selector, default, sub) in NOTES.items():
            for shell in SHELLS:
                for custom in (False, True):
                    with self.subTest(edition=edition, shell=Path(shell).name, custom=custom), \
                            tempfile.TemporaryDirectory(dir=self.home) as tmp:
                        home = Path(tmp)
                        profile = home / 'other profile' if custom else home / default
                        selectors = {'HOME': str(home), **({selector: str(profile)} if custom else {})}
                        check(edition, shell, home, profile / sub, selectors)

    def test_reservation_uses_the_profile_and_never_overwrites(self):
        def check(edition, shell, home, notes, selectors):
            script = snippet(self.texts[edition, 'save'], 'set -C').replace('<session-id>', 'task-one')
            first = self.run_snippet(shell, script, **selectors)
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertEqual([p for p in home.rglob('*') if p.is_file()], [notes / 'task-one.md'])
            self.assertEqual((notes / 'task-one.md').stat().st_mode & 0o077, 0)
            (notes / 'task-one.md').write_text('owner note\n')
            self.assertNotEqual(self.run_snippet(shell, script, **selectors).returncode, 0)
            self.assertEqual((notes / 'task-one.md').read_text(), 'owner note\n')

        self.each_layout(check)

    def test_listing_offers_only_manual_notes_newest_first(self):
        def check(edition, shell, _home, notes, selectors):
            script = snippet(self.texts[edition, 'resume'], 'find ')
            notes.mkdir(parents=True)
            self.assertEqual(self.run_snippet(shell, script, **selectors).stdout, '')
            names = ['old.md', 'new.md', 'events.jsonl'] + (['auto-project-1.md'] if edition == 'claude' else [])
            for age, name in enumerate(names):
                (notes / name).write_text('x\n')
                os.utime(notes / name, (1_000_000 + age, 1_000_000 + age))
            listed = self.run_snippet(shell, script, **selectors)
            self.assertEqual(listed.returncode, 0, listed.stderr)
            self.assertEqual([Path(line).name for line in listed.stdout.splitlines()], ['new.md', 'old.md'])

        self.each_layout(check)


if __name__ == '__main__':
    unittest.main()
