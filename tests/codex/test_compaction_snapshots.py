"""Behavior tests for the Claude compaction hooks
(`global-config/hooks/pre-compact.sh` and `global-config/hooks/post-compact.sh`).

Every case runs the two real scripts the way an installation does. They are copied
into a disposable `<home>/.claude/hooks/`, executed directly through their shebang
and fed the hook JSON on stdin. No real HOME, personal configuration, network or
model is used.

The cases pin that handwritten notes under `sessions/` are never cleaned up, that
snapshots live in private storage per session and worktree with bounded retention of
positively authenticated files only, that no existing file is ever replaced, that Git inspection cannot run repository-configured
programs or leak commit subjects and file contents, that PreCompact prints fixed
guidance plus one opaque marker, that PostCompact reports "verified" only for a
fresh, unreplayed pairing of the same session in the same repository and worktree, that
a rejected report uses up no record, and that neither hook can block compaction.
"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HOOK_SOURCE = ROOT / 'global-config/hooks'
HOOK_NAMES = ('pre-compact.sh', 'post-compact.sh')
GIT = shutil.which('git')
TIMEOUT = 20
STORE = 'compaction-snapshots'

MARKER = re.compile(r'compaction-event-[0-9a-f]{32}')
PRE_STDOUT = re.compile(r'\A([^\n]+)\n([^\n]*)(compaction-event-[0-9a-f]{32})\n\Z')
SNAPSHOT_NAME = re.compile(r'\A\d{8}T\d{12}Z-[0-9a-f]{32}\.(pending|done)\.json\Z')
VERIFIED = 'Compaction snapshot verified (event pairing only)\n'
UNVERIFIED = re.compile(r'\ACompaction snapshot unverified \(([a-z0-9-]+)\)\n\Z')

COMMIT_SUBJECT = 'PRIVATE-SUBJECT-do-not-store'
FILE_CONTENT = 'PRIVATE-CONTENT-do-not-store'
SUMMARY_TEXT = 'PRIVATE-SUMMARY-do-not-store'


def tree_state(root):
    """Every path below `root` with its type, link target or bytes."""
    state = {}
    for path in sorted(Path(root).rglob('*')):
        relative = str(path.relative_to(root))
        if path.is_symlink():
            state[relative] = ('link', os.readlink(path))
        elif path.is_dir():
            state[relative] = ('dir', None)
        else:
            state[relative] = ('file', path.read_bytes())
    return state


def reseal(path, **changes):
    """Rewrite a snapshot the way the hook serializes it, with optional changes.

    Used to age a snapshot. The unchanged control in `test_resealed_control_verifies`
    proves this helper produces a file the hook still authenticates.
    """
    body = json.loads(path.read_text())
    body.pop('digest')
    body.update(changes)
    canonical = json.dumps(body, sort_keys=True, separators=(',', ':')).encode('ascii')
    body['digest'] = hashlib.sha256(canonical).hexdigest()
    target = path.with_name(body['stamp'] + path.name[path.name.index('-'):])
    path.unlink()
    target.write_text(json.dumps(body, sort_keys=True, indent=1) + '\n')
    target.chmod(0o600)
    return target


def load_helper():
    """The functions of the Python program embedded in pre-compact.sh, without running it."""
    source = (HOOK_SOURCE / 'pre-compact.sh').read_text()
    program = source.split("<<'PYTHON'\n", 1)[1].split('\nPYTHON\n', 1)[0]
    body, entry_point, rest = program.rpartition('\nsys.exit(main())')
    if not entry_point or rest.strip():
        raise AssertionError('the embedded program no longer ends with its entry point')
    namespace = {'__name__': 'compaction_helper'}
    exec(compile(body, 'pre-compact.sh', 'exec'), namespace)
    return namespace


class CompactionHookCase(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='claude-compact-')).resolve()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.home = self.base / 'home'
        self.config = self.home / '.claude'
        self.hooks = self.install_hooks(self.config)
        self.env = {'HOME': str(self.home), 'PATH': os.environ.get('PATH', os.defpath), 'LC_ALL': 'C'}

    def install_hooks(self, config):
        hooks = config / 'hooks'
        hooks.mkdir(parents=True)
        for name in HOOK_NAMES:
            shutil.copyfile(HOOK_SOURCE / name, hooks / name)
            (hooks / name).chmod(0o755)
        return hooks

    def project(self, relative, git=False):
        path = self.base / relative
        path.mkdir(parents=True)
        if git:
            self.git(path, 'init', '-q')
            (path / 'tracked.txt').write_text('first\n')
            (path / 'staged.txt').write_text('first\n')
            self.git(path, 'add', '.')
            self.git(path, 'commit', '-q', '-m', COMMIT_SUBJECT)
        return path

    def git(self, cwd, *args):
        env = dict(self.env, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                   GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@example.invalid',
                   GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@example.invalid')
        return subprocess.run([GIT, *args], cwd=cwd, env=env, check=True, timeout=TIMEOUT,
                              capture_output=True, text=True)

    def run_hook(self, name, payload, env=None, hooks=None, args=()):
        data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        return subprocess.run([str((hooks or self.hooks) / name), *args], input=data,
                              env=self.env if env is None else env, cwd=self.base,
                              capture_output=True, timeout=TIMEOUT)

    def pre(self, cwd, session='session-1', trigger='auto', **options):
        payload = {'hook_event_name': 'PreCompact', 'session_id': session, 'cwd': str(cwd),
                   'trigger': trigger, 'transcript_path': str(self.base / 'transcript.jsonl')}
        return self.run_hook('pre-compact.sh', payload, **options)

    def post(self, cwd, session='session-1', summary='', trigger='auto', **options):
        payload = {'hook_event_name': 'PostCompact', 'session_id': session, 'cwd': str(cwd),
                   'trigger': trigger, 'compact_summary': summary}
        return self.run_hook('post-compact.sh', payload, **options)

    def marker(self, result):
        """The marker of a successful PreCompact run, after checking the whole stdout."""
        self.assertEqual(result.returncode, 0, result.stderr)
        match = PRE_STDOUT.match(result.stdout.decode())
        self.assertIsNotNone(match, result.stdout)
        return match.group(3)

    def assert_no_marker(self, result):
        """PreCompact must exit 0 with the fixed guidance and no marker."""
        self.assertEqual(result.returncode, 0, result.stderr)
        text = result.stdout.decode()
        self.assertIsNone(MARKER.search(text), text)
        self.assertEqual(text.count('\n'), 1, text)
        self.assertIn('unresolved', text)
        return result.stderr.decode()

    def assert_unverified(self, result, reason=None):
        self.assertEqual(result.returncode, 0, result.stderr)
        match = UNVERIFIED.match(result.stdout.decode())
        self.assertIsNotNone(match, result.stdout)
        if reason is not None:
            self.assertEqual(match.group(1), reason)
        self.assertNotIn(SUMMARY_TEXT.encode(), result.stdout + result.stderr)

    def assert_verified(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.decode(), VERIFIED)

    def snapshots(self, config=None):
        store = (config or self.config) / STORE
        if not store.is_dir():
            return []
        return sorted(path for path in store.glob('*/*') if SNAPSHOT_NAME.match(path.name))

    def only_snapshot(self):
        found = self.snapshots()
        self.assertEqual(len(found), 1, found)
        return found[0]


class SessionNotesSurviveCleanup(CompactionHookCase):
    def test_handwritten_and_other_project_notes_survive_eleven_saves(self):
        sessions = self.config / 'sessions'
        sessions.mkdir()
        (sessions / 'auto-api-planning.md').write_text('handwritten plan\n')
        os.utime(sessions / 'auto-api-planning.md', (1_000_000_000, 1_000_000_000))
        for index in range(12):
            note = sessions / f'auto-api-client-2026-01-{index + 1:02d}_120000.md'
            note.write_text(f'client snapshot {index}\n')
            os.utime(note, (1_100_000_000 + index, 1_100_000_000 + index))
        (sessions / 'auto-api-2025-01-01_000000.md').write_text('legacy automatic snapshot\n')
        os.utime(sessions / 'auto-api-2025-01-01_000000.md', (1_050_000_000, 1_050_000_000))
        (sessions / '2026-01-01-manual.md').write_text('saved session\n')
        before = tree_state(sessions)

        api = self.project('work/api')
        for _ in range(11):
            self.marker(self.pre(api))

        self.assertEqual(tree_state(sessions), before)
        self.assertEqual(len(self.snapshots()), 10)

    def test_sessions_directory_is_not_created_or_used(self):
        self.marker(self.pre(self.project('work/api')))
        self.assertFalse((self.config / 'sessions').exists())


class PreCompactOutput(CompactionHookCase):
    def test_stdout_is_fixed_guidance_plus_one_marker(self):
        plain = self.pre(self.project('plain'))
        guidance = PRE_STDOUT.match(plain.stdout.decode())
        self.assertIsNotNone(guidance, plain.stdout)
        for expected in ('unresolved decision', 'failed approach', 'outstanding check', 'historical'):
            self.assertIn(expected, guidance.group(1).lower())
        self.assertEqual(plain.stderr, b'')

    @unittest.skipUnless(GIT, 'git required')
    def test_stdout_never_carries_repository_names(self):
        repo = self.project('work/Odd name $(touch pwned)', git=True)
        self.git(repo, 'checkout', '-q', '-b', 'branch-PRIVATE-name')
        (repo / 'tracked.txt').write_text('changed\n')
        first = self.pre(repo).stdout.decode()
        second = self.pre(self.project('plain')).stdout.decode()
        self.assertEqual(MARKER.sub('M', first), MARKER.sub('M', second))
        self.assertNotEqual(MARKER.search(first).group(), MARKER.search(second).group())
        self.assertFalse((self.base / 'pwned').exists())

    def test_storage_is_private(self):
        self.marker(self.pre(self.project('work/api')))
        snapshot = self.only_snapshot()
        self.assertEqual(stat.S_IMODE(snapshot.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(snapshot.parent.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(snapshot.parent.parent.stat().st_mode), 0o700)
        self.assertEqual(snapshot.parent.parent, self.config / STORE)
        leftovers = [path.name for path in snapshot.parent.iterdir() if path != snapshot]
        self.assertEqual(leftovers, [])

    def test_marker_is_not_stored(self):
        marker = self.marker(self.pre(self.project('work/api')))
        nonce = marker.rsplit('-', 1)[1]
        self.assertNotIn(nonce, self.only_snapshot().read_text())
        self.assertNotIn(nonce, self.only_snapshot().name)


@unittest.skipUnless(GIT, 'git required')
class GitEvidence(CompactionHookCase):
    def snapshot_git(self, repo):
        self.marker(self.pre(repo))
        return json.loads(self.only_snapshot().read_text())['git']

    def test_names_only_without_subject_or_contents(self):
        repo = self.project('work/api', git=True)
        (repo / 'tracked.txt').write_text(FILE_CONTENT + '\n')
        (repo / 'staged.txt').write_text(FILE_CONTENT + '\n')
        self.git(repo, 'add', 'staged.txt')
        (repo / 'untracked-PRIVATE-name.txt').write_text(FILE_CONTENT + '\n')
        head = self.git(repo, 'rev-parse', 'HEAD').stdout.strip()
        repository_before = tree_state(repo)

        evidence = self.snapshot_git(repo)

        self.assertEqual(evidence['head'], head)
        self.assertEqual(evidence['unstaged'], ['tracked.txt'])
        self.assertEqual(evidence['staged'], ['staged.txt'])
        self.assertIs(evidence['untracked_present'], True)
        self.assertEqual(evidence['untracked_count'], 1)
        self.assertIs(evidence['truncated'], False)
        self.assertEqual(evidence['uncertain'], [])
        text = self.only_snapshot().read_text()
        for private in (COMMIT_SUBJECT, FILE_CONTENT, 'untracked-PRIVATE-name'):
            self.assertNotIn(private, text)
        self.assertEqual(tree_state(repo), repository_before)

    def test_clean_repository_reports_no_untracked(self):
        evidence = self.snapshot_git(self.project('work/api', git=True))
        self.assertIs(evidence['untracked_present'], False)
        self.assertEqual((evidence['staged'], evidence['unstaged']), ([], []))
        self.assertEqual(evidence['uncertain'], [])

    def test_many_and_long_names_are_bounded_and_flagged(self):
        repo = self.project('work/api', git=True)
        for index in range(30):
            (repo / f'file-{index:02d}.txt').write_text('x\n')
        (repo / ('long-' + 'n' * 230)).write_text('x\n')
        self.git(repo, 'add', '.')
        evidence = self.snapshot_git(repo)
        self.assertEqual(evidence['staged_count'], 31)
        self.assertLessEqual(len(evidence['staged']), 20)
        self.assertTrue(all(len(name) <= 200 for name in evidence['staged']))
        self.assertIs(evidence['truncated'], True)

    def test_directory_without_repository_is_marked_uncertain(self):
        evidence = self.snapshot_git(self.project('plain'))
        self.assertIsNone(evidence['head'])
        self.assertIsNone(evidence['untracked_present'])
        self.assertNotEqual(evidence['uncertain'], [])

    def sentinel_program(self, name):
        sentinel = self.base / f'{name}.ran'
        program = self.base / f'{name}.sh'
        program.write_text(f'#!/bin/sh\n: > "{sentinel}"\ncat\n')
        program.chmod(0o755)
        return program, sentinel

    def test_repository_fsmonitor_is_not_executed(self):
        repo = self.project('work/api', git=True)
        program, sentinel = self.sentinel_program('fsmonitor')
        self.git(repo, 'config', 'core.fsmonitor', str(program))
        subprocess.run([GIT, 'status'], cwd=repo, env=self.env, capture_output=True, timeout=TIMEOUT)
        if not sentinel.exists():
            self.skipTest('this git does not run a configured fsmonitor program')
        sentinel.unlink()

        evidence = self.snapshot_git(repo)

        self.assertFalse(sentinel.exists())
        self.assertEqual(evidence['uncertain'], [])

    def test_repository_content_filter_is_not_executed(self):
        repo = self.project('work/api', git=True)
        program, sentinel = self.sentinel_program('filter')
        (repo / '.gitattributes').write_text('*.txt filter=probe\n')
        self.git(repo, 'config', 'filter.probe.clean', str(program))
        (repo / 'tracked.txt').write_text('changed and longer\n')
        subprocess.run([GIT, 'status'], cwd=repo, env=self.env, capture_output=True, timeout=TIMEOUT)
        if not sentinel.exists():
            self.skipTest('this git did not run the configured clean filter')
        sentinel.unlink()
        head = self.git(repo, 'rev-parse', 'HEAD').stdout.strip()

        evidence = self.snapshot_git(repo)

        self.assertFalse(sentinel.exists())
        self.assertIn('content-filters-configured', evidence['uncertain'])
        self.assertIsNone(evidence['untracked_present'])
        self.assertEqual(evidence['head'], head)

    def test_inherited_git_environment_is_ignored(self):
        repo = self.project('work/api', git=True)
        other = self.project('work/other', git=True)
        (other / 'tracked.txt').write_text('changed\n')
        env = dict(self.env, GIT_DIR=str(other / '.git'), GIT_WORK_TREE=str(other))
        self.marker(self.pre(repo, env=env))
        evidence = json.loads(self.only_snapshot().read_text())['git']
        self.assertEqual(evidence['unstaged'], [])


class ScopesAndRetention(CompactionHookCase):
    def scope_of(self, project):
        before = set(self.snapshots())
        self.marker(self.pre(project))
        created = set(self.snapshots()) - before
        self.assertEqual(len(created), 1)
        return created.pop().parent

    def test_prefix_and_same_name_projects_have_separate_scopes(self):
        api = self.project('one/api')
        client = self.project('one/api-client')
        twin = self.project('two/api')
        scopes = {name: self.scope_of(path) for name, path in
                  (('api', api), ('client', client), ('twin', twin))}
        self.assertEqual(len(set(scopes.values())), 3)
        for _ in range(12):
            self.marker(self.pre(api))
        counts = {name: len(list(scope.iterdir())) for name, scope in scopes.items()}
        self.assertEqual(counts, {'api': 10, 'client': 1, 'twin': 1})

    def test_retention_keeps_latest_ten_of_one_session(self):
        api = self.project('work/api')
        created = []
        for _ in range(13):
            before = set(self.snapshots())
            self.marker(self.pre(api))
            created.extend(set(self.snapshots()) - before)
        self.assertEqual(len(set(created)), 13)
        self.assertEqual(self.snapshots(), sorted(created[3:]))

    def test_busy_session_never_removes_evidence_of_another(self):
        api = self.project('work/api')
        quiet = self.marker(self.pre(api, session='quiet'))
        evidence = self.only_snapshot()
        content = evidence.read_bytes()
        for _ in range(12):
            self.marker(self.pre(api, session='busy'))
        self.assertTrue(evidence.exists())
        self.assertEqual(evidence.read_bytes(), content)
        self.assertEqual(len(self.snapshots()), 11)
        self.assert_verified(self.post(api, session='quiet', summary=quiet))

    def test_retention_skips_everything_it_cannot_authenticate(self):
        api = self.project('work/api')
        other_scope = self.scope_of(self.project('work/other'))
        foreign_source = next(other_scope.iterdir())
        scope = self.scope_of(api)
        modified = next(scope.iterdir())
        modified.write_text(modified.read_text() + ' ')
        self.marker(self.pre(api))
        permissive = max(path for path in scope.iterdir() if path != modified)
        permissive.chmod(0o644)
        outside = self.base / 'outside.json'
        outside.write_text(foreign_source.read_text())
        old = '20200101T000000000000Z-'
        decoys = {
            'modified': modified,
            'permissive': permissive,
            'foreign': scope / foreign_source.name,
            'malformed': scope / (old + 'a' * 32 + '.done.json'),
            'symlink': scope / (old + 'b' * 32 + '.done.json'),
            'legacy': scope / 'auto-api-2025-01-01_000000.md',
            'note': scope / 'notes.md',
            'directory': scope / (old + 'c' * 32 + '.done.json'),
        }
        shutil.copyfile(foreign_source, decoys['foreign'])
        decoys['foreign'].chmod(0o600)
        decoys['malformed'].write_text('{"schema": "sdlc-compaction-snapshot/1"')
        decoys['malformed'].chmod(0o600)
        decoys['symlink'].symlink_to(outside)
        decoys['legacy'].write_text('legacy\n')
        decoys['note'].write_text('mine\n')
        decoys['directory'].mkdir()
        before = {name: tree_state(scope)[path.name] for name, path in decoys.items()}
        outside_before = outside.read_bytes()

        for _ in range(13):
            self.marker(self.pre(api))

        after = tree_state(scope)
        for name, path in decoys.items():
            self.assertEqual(after.get(path.name), before[name], name)
        self.assertEqual(outside.read_bytes(), outside_before)
        self.assertEqual(len(list(scope.iterdir())), 10 + len(decoys))
        self.assertEqual(len(list(other_scope.iterdir())), 1)

    def test_profiles_are_separate_and_home_is_not_used(self):
        profile = self.base / 'profiles/work'
        hooks = self.install_hooks(profile)
        api = self.project('work/api')
        env = dict(self.env, CLAUDE_CONFIG_DIR=str(profile))
        home_before = tree_state(self.home)

        marker = self.marker(self.pre(api, env=env, hooks=hooks))

        self.assertEqual(tree_state(self.home), home_before)
        self.assertEqual(len(self.snapshots(profile)), 1)
        self.assert_unverified(self.post(api, summary=marker), 'no-snapshot')
        self.assert_verified(self.post(api, summary=marker, env=env, hooks=hooks))

    def test_relative_config_directory_is_refused(self):
        env = dict(self.env, CLAUDE_CONFIG_DIR='relative/profile')
        home_before = tree_state(self.home)
        diagnostic = self.assert_no_marker(self.pre(self.project('work/api'), env=env))
        self.assertIn('config-dir-not-absolute', diagnostic)
        self.assertEqual(tree_state(self.home), home_before)
        self.assertFalse((self.base / 'relative').exists())


class ExistingFilesAreNeverReplaced(CompactionHookCase):
    def test_completion_name_in_use_is_preserved_and_unverified(self):
        outside = self.base / 'outside.txt'
        outside.write_text('mine\n')
        obstacles = {
            'file': lambda path: path.write_text('handwritten\n'),
            'link': lambda path: path.symlink_to(outside),
            'dangling-link': lambda path: path.symlink_to(self.base / 'missing'),
            'directory': lambda path: path.mkdir(),
        }
        for kind, create in obstacles.items():
            with self.subTest(kind=kind):
                api = self.project(f'work/{kind}')
                marker = self.marker(self.pre(api))
                pending = next(path for path in self.snapshots() if path.name.endswith('.pending.json'))
                done = pending.with_name(pending.name.replace('.pending.', '.done.'))
                create(done)
                before = tree_state(pending.parent)
                self.assert_unverified(self.post(api, summary=marker), 'completion-name-taken')
                self.assertEqual(tree_state(pending.parent), before)
                if kind == 'directory':
                    done.rmdir()
                else:
                    done.unlink()
                self.assert_verified(self.post(api, summary=marker))
        self.assertEqual(outside.read_text(), 'mine\n')
        self.assertFalse((self.base / 'missing').exists())

    def test_first_save_does_not_replace_an_existing_name(self):
        helper = load_helper()
        scope = self.base / 'scope'
        scope.mkdir()
        (scope / 'taken').write_text('mine\n')
        scope_fd = os.open(scope, os.O_RDONLY)
        self.addCleanup(os.close, scope_fd)
        with self.assertRaises(helper['Problem']):
            helper['store'](scope_fd, 'taken', b'new\n')
        helper['store'](scope_fd, 'free', b'new\n')
        self.assertEqual(tree_state(scope), {'taken': ('file', b'mine\n'), 'free': ('file', b'new\n')})


class WorktreeIdentity(CompactionHookCase):
    def kind(self):
        return json.loads(self.only_snapshot().read_text())['scope_kind']

    @unittest.skipUnless(GIT, 'git required')
    def test_repository_replaced_at_the_same_path_is_unverified(self):
        def move_aside(repo):
            (repo / '.git').rename(repo.with_name(repo.name + '-old-repository'))

        for how, displace in (('moved', move_aside), ('removed', lambda repo: shutil.rmtree(repo / '.git'))):
            for where in ('.', 'nested/deep'):
                with self.subTest(how=how, where=where):
                    repo = self.project(f'work/{how}-{len(where)}', git=True)
                    cwd = repo / where
                    cwd.mkdir(parents=True, exist_ok=True)
                    marker = self.marker(self.pre(cwd))
                    displace(repo)
                    self.git(repo, 'init', '-q')
                    self.assert_unverified(self.post(cwd, summary=marker), 'no-snapshot')

    @unittest.skipUnless(GIT, 'git required')
    def test_ordinary_repository_work_keeps_the_identity(self):
        repo = self.project('work/api', git=True)
        marker = self.marker(self.pre(repo))
        self.assertEqual(self.kind(), 'git-worktree')
        (repo / 'tracked.txt').write_text('second\n')
        self.git(repo, 'commit', '-qam', 'later')
        self.git(repo, 'checkout', '-q', '-b', 'topic')
        self.git(repo, 'config', 'user.name', 'changed')
        self.git(repo, 'gc', '-q')
        self.assert_verified(self.post(repo, summary=marker))

    @unittest.skipUnless(GIT, 'git required')
    def test_linked_worktree_pairs_until_it_is_replaced(self):
        repo = self.project('work/api', git=True)
        linked, sibling = self.base / 'work/linked', self.base / 'work/sibling'
        self.git(repo, 'worktree', 'add', '-q', '--detach', str(linked))
        self.git(repo, 'worktree', 'add', '-q', '--detach', str(sibling))
        marker = self.marker(self.pre(linked))
        self.assertEqual(self.kind(), 'git-worktree')
        self.assert_unverified(self.post(sibling, summary=marker), 'no-snapshot')
        self.assert_unverified(self.post(repo, summary=marker), 'no-snapshot')
        self.assert_verified(self.post(linked, summary=marker))

        marker = self.marker(self.pre(linked))
        self.git(repo, 'worktree', 'remove', str(linked))
        self.git(repo, 'worktree', 'add', '-q', '--detach', str(linked))
        self.assert_unverified(self.post(linked, summary=marker), 'no-snapshot')

    @unittest.skipUnless(GIT, 'git required')
    def test_linked_worktree_is_bound_to_its_common_repository(self):
        repo = self.project('work/api', git=True)
        linked = self.base / 'work/linked'
        self.git(repo, 'worktree', 'add', '-q', '--detach', str(linked))
        marker = self.marker(self.pre(linked))
        common, old = repo / '.git', self.base / 'old-repository'
        common.rename(old)
        common.mkdir()
        for entry in old.iterdir():
            entry.rename(common / entry.name)
        self.git(linked, 'status')  # still a working repository with the same worktree record
        self.assert_unverified(self.post(linked, summary=marker), 'no-snapshot')

    def test_directory_without_repository_is_uncertain_and_still_pairs(self):
        plain = self.project('plain')
        marker = self.marker(self.pre(plain))
        self.assertEqual(self.kind(), 'directory-uncertain')
        self.assert_verified(self.post(plain, summary=marker))
        marker = self.marker(self.pre(plain))
        plain.rename(self.base / 'old-plain')
        plain.mkdir()
        self.assert_unverified(self.post(plain, summary=marker), 'no-snapshot')

    def test_unusual_git_entries_do_not_break_the_hooks(self):
        entries = {
            'pipe': os.mkfifo,
            'nul-target': lambda path: path.write_bytes(b'gitdir: a\0b\n'),
            'missing-target': lambda path: path.write_text('gitdir: ../missing\n'),
            'loop': lambda path: path.symlink_to(path),
            'empty': lambda path: path.mkdir(),
        }
        for kind, create in entries.items():
            with self.subTest(kind=kind):
                project = self.project(f'work/{kind}')
                create(project / '.git')
                marker = self.marker(self.pre(project))
                self.assert_verified(self.post(project, summary=marker))


class EventPairing(CompactionHookCase):
    def setUp(self):
        super().setUp()
        self.api = self.project('work/api')

    def summary(self, marker):
        return f'{SUMMARY_TEXT} earlier work. Reference {marker}. More text.'

    def test_success_then_replay(self):
        marker = self.marker(self.pre(self.api, trigger='manual'))
        self.assertTrue(self.only_snapshot().name.endswith('.pending.json'))
        self.assert_verified(self.post(self.api, summary=self.summary(marker), trigger='manual'))
        snapshot = self.only_snapshot()
        self.assertTrue(snapshot.name.endswith('.done.json'))
        self.assertNotIn(SUMMARY_TEXT, snapshot.read_text())
        self.assertEqual(len(list((self.config / STORE).rglob('*'))), 2)
        self.assert_unverified(self.post(self.api, summary=self.summary(marker), trigger='manual'),
                               'replayed-event')

    def test_missing_empty_and_foreign_markers_are_unverified(self):
        cases = (
            ('no marker in ' + SUMMARY_TEXT, 'marker-not-returned'),
            ('', 'marker-not-returned'),
            ('compaction-event-' + '0' * 32, 'marker-not-returned'),
            (None, 'marker-not-returned'),
        )
        for summary, reason in cases:
            with self.subTest(summary=summary):
                marker = self.marker(self.pre(self.api))
                self.assert_unverified(self.post(self.api, summary=summary), reason)
                self.assert_verified(self.post(self.api, summary=marker))

    def test_late_reports_use_only_their_own_record(self):
        for order in ((0, 1), (1, 0)):
            with self.subTest(order=order):
                markers = [self.marker(self.pre(self.api)) for _ in range(2)]
                for index in order:
                    self.assert_verified(self.post(self.api, summary=markers[index]))
                for marker in markers:
                    self.assert_unverified(self.post(self.api, summary=marker), 'replayed-event')

    def test_ambiguous_summary_uses_up_no_record(self):
        first, second = (self.marker(self.pre(self.api)) for _ in range(2))
        foreign = self.marker(self.pre(self.api, session='other'))
        unknown = 'compaction-event-' + '0' * 32
        before = tree_state(self.config / STORE)
        for summary in (f'{first} {second}', f'{first} {foreign}', f'{unknown} {first}'):
            with self.subTest(summary=summary):
                self.assert_unverified(self.post(self.api, summary=summary), 'ambiguous-marker')
        self.assertEqual(tree_state(self.config / STORE), before)
        self.assert_verified(self.post(self.api, summary=first))
        self.assert_verified(self.post(self.api, summary=second))

    def test_altered_marker_is_unverified(self):
        marker = self.marker(self.pre(self.api))
        self.assert_unverified(self.post(self.api, summary=marker + 'a'), 'marker-not-returned')

    def test_trigger_mismatch_is_unverified(self):
        marker = self.marker(self.pre(self.api, trigger='auto'))
        self.assert_unverified(self.post(self.api, summary=marker, trigger='manual'), 'trigger-mismatch')
        self.assert_verified(self.post(self.api, summary=marker, trigger='auto'))

    def test_without_pre_compact_is_unverified(self):
        self.assert_unverified(self.post(self.api, summary='compaction-event-' + 'a' * 32), 'no-snapshot')

    def test_other_session_snapshot_is_never_used(self):
        marker = self.marker(self.pre(self.api, session='other'))
        self.assert_unverified(self.post(self.api, session='mine', summary=marker), 'no-snapshot')
        self.assertTrue(self.only_snapshot().name.endswith('.pending.json'))

    def test_other_directory_snapshot_is_never_used(self):
        marker = self.marker(self.pre(self.api))
        self.assert_unverified(self.post(self.project('work/elsewhere'), summary=marker), 'no-snapshot')

    def test_older_marker_carried_in_a_later_summary_is_ignored(self):
        first = self.marker(self.pre(self.api))
        self.assert_verified(self.post(self.api, summary=first))
        second = self.marker(self.pre(self.api))
        self.assert_verified(self.post(self.api, summary=f'{first} then {second}'))

    def test_previous_marker_does_not_verify_a_failed_save(self):
        marker = self.marker(self.pre(self.api))
        self.assert_verified(self.post(self.api, summary=marker))
        (self.config / STORE).chmod(0o755)
        self.assert_no_marker(self.pre(self.api))
        (self.config / STORE).chmod(0o700)
        self.assert_unverified(self.post(self.api, summary=marker), 'replayed-event')

    def test_parallel_sessions_in_one_worktree_pair_separately(self):
        sessions = [f'parallel-{index}' for index in range(6)]
        with ThreadPoolExecutor(len(sessions)) as pool:
            markers = dict(zip(sessions, pool.map(
                lambda session: self.marker(self.pre(self.api, session=session)), sessions)))
        self.assertEqual(len(set(markers.values())), len(sessions))
        self.assertEqual(len(self.snapshots()), len(sessions))

        first, second = sessions[0], sessions[1]
        self.assert_unverified(self.post(self.api, session=first, summary=markers[second]),
                               'marker-not-returned')
        self.assert_verified(self.post(self.api, session=first, summary=markers[first]))
        both = f'{markers[second]} {markers[sessions[2]]}'
        self.assert_unverified(self.post(self.api, session=second, summary=both), 'ambiguous-marker')
        self.assert_verified(self.post(self.api, session=second, summary=markers[second]))

        with ThreadPoolExecutor(4) as pool:
            racing = list(pool.map(
                lambda _: self.post(self.api, session=sessions[2], summary=markers[sessions[2]]),
                range(4)))
        outputs = sorted(result.stdout.decode() for result in racing)
        self.assertEqual(outputs.count(VERIFIED), 1, outputs)
        for result in racing:
            if result.stdout.decode() != VERIFIED:
                self.assert_unverified(result, 'replayed-event')

        for session in sessions[3:]:
            self.assert_verified(self.post(self.api, session=session, summary=markers[session]))

    def test_resealed_control_verifies(self):
        marker = self.marker(self.pre(self.api))
        reseal(self.only_snapshot())
        self.assert_verified(self.post(self.api, summary=marker))

    def test_stale_snapshot_is_unverified(self):
        marker = self.marker(self.pre(self.api))
        snapshot = self.only_snapshot()
        created = json.loads(snapshot.read_text())['created']
        reseal(snapshot, created=created - 3600)
        self.assert_unverified(self.post(self.api, summary=marker), 'stale-snapshot')
        self.assertTrue(self.only_snapshot().name.endswith('.pending.json'))

    def test_modified_snapshot_is_unverified_and_left_alone(self):
        marker = self.marker(self.pre(self.api))
        snapshot = self.only_snapshot()
        edited = snapshot.read_text().replace('"trigger": "auto"', '"trigger": "manual"')
        self.assertNotEqual(edited, snapshot.read_text())
        snapshot.write_text(edited)
        self.assert_unverified(self.post(self.api, summary=marker, trigger='manual'),
                               'no-snapshot-for-session')
        self.assertEqual(self.only_snapshot().read_text(), edited)

    def test_symlinked_snapshot_is_unverified(self):
        marker = self.marker(self.pre(self.api))
        snapshot = self.only_snapshot()
        moved = self.base / 'moved.json'
        snapshot.rename(moved)
        snapshot.symlink_to(moved)
        self.assert_unverified(self.post(self.api, summary=marker), 'no-snapshot-for-session')
        self.assertTrue(snapshot.is_symlink())


class InvalidEventsAndFailures(CompactionHookCase):
    def setUp(self):
        super().setUp()
        self.api = self.project('work/api')

    def test_invalid_events_store_nothing(self):
        valid = {'hook_event_name': 'PreCompact', 'session_id': 's', 'cwd': str(self.api)}
        payloads = (
            b'', b'not json', b'[]', b'{"session_id": "s"}',
            json.dumps(dict(valid, session_id='')).encode(),
            json.dumps(dict(valid, session_id=7)).encode(),
            json.dumps(dict(valid, cwd='relative/path')).encode(),
            json.dumps(dict(valid, cwd=str(self.base / 'missing'))).encode(),
            b'\xff\xfe',
        )
        for payload in payloads:
            with self.subTest(payload=payload):
                diagnostic = self.assert_no_marker(self.run_hook('pre-compact.sh', payload))
                self.assertIn('invalid-event', diagnostic)
                self.assert_unverified(self.run_hook('post-compact.sh', payload), 'invalid-event')
        self.assertFalse((self.config / STORE).exists())

    def test_event_for_the_other_hook_is_invalid(self):
        diagnostic = self.assert_no_marker(self.run_hook('pre-compact.sh', {
            'hook_event_name': 'PostCompact', 'session_id': 's', 'cwd': str(self.api)}))
        self.assertIn('invalid-event', diagnostic)
        self.assertFalse((self.config / STORE).exists())
        marker = self.marker(self.pre(self.api, session='s'))
        self.assert_unverified(self.run_hook('post-compact.sh', {
            'hook_event_name': 'PreCompact', 'session_id': 's', 'cwd': str(self.api),
            'compact_summary': marker}), 'invalid-event')
        self.assert_verified(self.post(self.api, session='s', summary=marker))

    def test_unexpected_arguments_do_nothing(self):
        result = self.pre(self.api, args=('post',))
        self.assertEqual((result.returncode, result.stdout), (0, b''))
        self.assertFalse((self.config / STORE).exists())

    def empty_path(self, with_python):
        tools = self.base / ('tools-python' if with_python else 'tools-empty')
        tools.mkdir()
        if with_python:
            wrapper = tools / 'python3'
            wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "$@"\n')
            wrapper.chmod(0o755)
        return dict(self.env, PATH=str(tools))

    def test_missing_python_never_blocks(self):
        env = self.empty_path(with_python=False)
        diagnostic = self.assert_no_marker(self.pre(self.api, env=env))
        self.assertIn('python3-unavailable', diagnostic)
        self.assert_unverified(self.post(self.api, summary='x', env=env), 'python3-unavailable')
        self.assertFalse((self.config / STORE).exists())

    def test_missing_git_still_saves_with_uncertainty(self):
        env = self.empty_path(with_python=True)
        marker = self.marker(self.pre(self.api, env=env))
        evidence = json.loads(self.only_snapshot().read_text())['git']
        self.assertEqual(evidence['uncertain'], ['git-unavailable'])
        self.assert_verified(self.post(self.api, summary=marker, env=env))

    def test_missing_shared_script_is_unverified(self):
        (self.hooks / 'pre-compact.sh').unlink()
        self.assert_unverified(self.post(self.api, summary='x'), 'shared-hook-missing')

    def test_symlinked_storage_is_refused(self):
        outside = self.base / 'outside'
        outside.mkdir(mode=0o700)
        (self.config / STORE).symlink_to(outside)
        diagnostic = self.assert_no_marker(self.pre(self.api))
        self.assertIn('snapshot not stored', diagnostic)
        self.assertEqual(list(outside.iterdir()), [])
        self.assert_unverified(self.post(self.api, summary='x'))

    def test_symlinked_scope_is_refused(self):
        self.marker(self.pre(self.api))
        scope = self.only_snapshot().parent
        outside = self.base / 'outside'
        scope.rename(outside)
        scope.symlink_to(outside)
        before = tree_state(outside)
        self.assert_no_marker(self.pre(self.api))
        self.assertEqual(tree_state(outside), before)

    def test_permissive_storage_is_refused_without_changing_it(self):
        store = self.config / STORE
        store.mkdir(mode=0o755)
        store.chmod(0o755)
        diagnostic = self.assert_no_marker(self.pre(self.api))
        self.assertIn('storage-not-private', diagnostic)
        self.assertEqual(list(store.iterdir()), [])
        self.assertEqual(stat.S_IMODE(store.stat().st_mode), 0o755)

    def test_storage_that_is_a_file_is_refused(self):
        (self.config / STORE).write_text('mine\n')
        self.assert_no_marker(self.pre(self.api))
        self.assertEqual((self.config / STORE).read_text(), 'mine\n')

    def test_missing_config_directory_is_not_created(self):
        missing = self.base / 'profiles/missing'
        env = dict(self.env, CLAUDE_CONFIG_DIR=str(missing))
        diagnostic = self.assert_no_marker(self.pre(self.api, env=env))
        self.assertIn('storage-unavailable', diagnostic)
        self.assertFalse(missing.exists())

    @unittest.skipIf(os.geteuid() == 0, 'root ignores directory permissions')
    def test_unwritable_scope_reports_failed_storage(self):
        self.marker(self.pre(self.api))
        scope = self.only_snapshot().parent
        scope.chmod(0o500)
        self.addCleanup(scope.chmod, 0o700)
        diagnostic = self.assert_no_marker(self.pre(self.api))
        self.assertIn('storage-write-failed', diagnostic)
        self.assertNotIn(str(self.base), diagnostic)
        self.assertEqual(len(self.snapshots()), 1)

    def test_diagnostics_do_not_echo_private_input(self):
        payload = {'hook_event_name': 'PreCompact', 'session_id': 'PRIVATE-session',
                   'cwd': str(self.base / 'PRIVATE-missing')}
        result = self.run_hook('pre-compact.sh', payload)
        self.assertNotIn(b'PRIVATE', result.stdout + result.stderr)
        result = self.run_hook('post-compact.sh', dict(payload, compact_summary=SUMMARY_TEXT))
        self.assertNotIn(b'PRIVATE', result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
