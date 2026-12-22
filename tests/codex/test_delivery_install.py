"""Incremental Claude delivery installer checks in disposable source and home layouts.

No test reads or writes a real user home, settings or credentials. Set
DELIVERY_INSTALLER to a staged installer path to test a copy before materialization.
"""
from datetime import datetime, timedelta, timezone
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_agent_eval as offline_eval

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = Path(os.environ.get('DELIVERY_INSTALLER') or ROOT / 'scripts/install-delivery.py')
_spec = importlib.util.spec_from_file_location('install_delivery', INSTALLER)
installer = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(installer)

OLD_COMMAND = b'---\ndescription: previously shipped publication command\n---\n\nCommit, then test.\n'
NEW_COMMAND = b'---\ndescription: neutral publication command\n---\n\nCommit, check, review, publish.\n'
CONSUMED_SCOPES = ['.claude/skills/delivery', '.claude/skills/repo-context', '.claude/skills/verified-handoff',
                   '.claude/rules/delivery.md', '.claude/commands/commit-pr.md']
PERSONAL = {'settings.json': b'{"model": "personal"}\n', 'CLAUDE.md': b'Personal instructions\n',
            'skills/personal/SKILL.md': b'personal skill', 'commands/mine.md': b'personal command',
            'rules/personal.md': b'personal rule', 'hooks/guard.sh': b'#!/bin/sh\n'}
MODEL_POLICY_SUITE = ROOT / 'tests/delivery/test_model_policy.py'


def load_tests(loader, tests, pattern):
    """Also register the portable model-policy suite (tests/delivery) with tests/codex discovery,
    which CI runs; a suite that loads no cases is an error, never a silent pass."""
    spec = importlib.util.spec_from_file_location('delivery_test_model_policy', MODEL_POLICY_SUITE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    suite = loader.loadTestsFromModule(module)
    if not suite.countTestCases():
        raise RuntimeError(f'no model-policy tests loaded from {MODEL_POLICY_SUITE}')
    tests.addTests(suite)
    return tests


def utc_stamp(offset_seconds=0.0):
    moment = datetime.now(timezone.utc) + timedelta(seconds=offset_seconds)
    return moment.strftime('%Y-%m-%dT%H:%M:%S.%fZ')


def write_private_json(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'wb') as handle:
        handle.write(json.dumps(data).encode())
    os.chmod(path, 0o600)
    return path


def snapshot(root):
    return {p.relative_to(root).as_posix(): (p.read_bytes() if p.is_file() else None)
            for p in root.rglob('*') if not p.is_symlink()}


class DeliveryInstall(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='delivery-install-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.source = self.tmp / 'source'
        self.home = self.tmp / 'home/.claude'
        self.home.mkdir(parents=True)
        self.write(self.source, {'.claude/commands/commit-pr.md': OLD_COMMAND, 'README.md': b'fixture\n'})
        self.git('init', '-q')
        self.baseline = self.commit('baseline')
        self.write(self.source, {
            '.claude/commands/commit-pr.md': NEW_COMMAND,
            '.claude/rules/delivery.md': b'Route implementation outcomes through delivery.\n',
            '.claude/skills/delivery/SKILL.md': b'---\nname: delivery\ndescription: d\n---\nbody\n',
            '.claude/skills/delivery/references/task-contract.md': b'contract\n',
            '.claude/skills/repo-context/SKILL.md': b'---\nname: repo-context\ndescription: r\n---\n',
            '.claude/skills/repo-context/scripts/repo_context.py': b'print("context")\n',
            '.claude/skills/verified-handoff/SKILL.md': b'---\nname: verified-handoff\ndescription: v\n---\n',
            '.claude/skills/verified-handoff/scripts/evidence.py': b'print("evidence")\n',
            '.claude/skills/unrelated/SKILL.md': b'not managed by the delivery installer\n',
        })
        self.head = self.commit('delivery')

    def write(self, root, files):
        for rel, data in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def git(self, *args):
        env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': str(self.tmp), 'GIT_CONFIG_NOSYSTEM': '1',
               'GIT_CONFIG_GLOBAL': os.devnull}
        return subprocess.run(['git', '-C', str(self.source), '-c', 'user.name=Fixture', '-c',
                               'user.email=fixture@example.invalid', *args],
                              env=env, capture_output=True, text=True, check=True).stdout.strip()

    def commit(self, message):
        self.git('add', '-A')
        self.git('commit', '-q', '-m', message)
        return self.git('rev-parse', 'HEAD')

    def install(self, **options):
        return installer.run(self.home, self.source, **options)[0]

    def origin(self, consumed_dirty):
        return {'sha': self.head, 'consumed_source_dirty': consumed_dirty,
                'consumed_source_scopes': CONSUMED_SCOPES, 'whole_tree_state': 'not-inspected'}

    def assert_manifest_provenance(self, consumed_dirty=False):
        """The manifest records scoped provenance and never an unqualified source cleanliness flag."""
        manifest = json.loads((self.home / installer.MANIFEST).read_text())
        self.assertNotIn('source_dirty', manifest)
        self.assertNotIn('dirty', manifest)
        recorded = {key: manifest[key] for key in ('consumed_source_dirty', 'consumed_source_scopes',
                                                   'whole_tree_state')}
        self.assertEqual(dict(recorded, sha=manifest['source_sha']), self.origin(consumed_dirty))
        return manifest

    def personalize(self):
        self.write(self.home, PERSONAL)
        return snapshot(self.home)

    def cli(self, *args, env=None):
        return subprocess.run([sys.executable, str(INSTALLER), '--source', str(self.source), *args],
                              env=env or dict(os.environ, CLAUDE_CONFIG_DIR=str(self.home)),
                              capture_output=True, text=True, timeout=60)

    def test_install_is_scoped_idempotent_and_preserves_personal_files(self):
        before = self.personalize()
        changes = self.install()
        self.assertIn('commands/commit-pr.md', changes)
        self.assertEqual((self.home / 'commands/commit-pr.md').read_bytes(), NEW_COMMAND)
        self.assertFalse((self.home / 'skills/unrelated').exists())
        installed = snapshot(self.home)
        for rel, data in before.items():
            self.assertEqual(installed[rel], data, rel)
        for rel in set(installed) - set(before):
            self.assertTrue(installer.allowed(rel) or installer.allowed_dir(rel)
                            or rel.startswith(installer.STATE_DIR), rel)
        self.assert_manifest_provenance()
        self.assertEqual(self.install(), [])
        self.assertEqual(snapshot(self.home), installed)
        self.install(check=True)

    def test_dry_run_and_check_have_no_effects(self):
        before = self.personalize()
        self.assertTrue(self.install(dry_run=True))
        with self.assertRaisesRegex(installer.InstallError, 'drift'):
            self.install(check=True)
        for args, code in ((('--dry-run',), 0), (('--check',), 1)):
            result = self.cli(*args)
            self.assertEqual(result.returncode, code, result.stderr)
        self.assertEqual(snapshot(self.home), before)

    def test_update_and_uninstall_restore_adopted_baseline_and_personal_files(self):
        self.write(self.home, {'commands/commit-pr.md': OLD_COMMAND})
        before = self.personalize()
        with self.assertRaisesRegex(installer.InstallError, 'foreign'):
            self.install()
        self.assertEqual(snapshot(self.home), before)
        self.install(baseline=self.baseline)
        self.assertEqual((self.home / 'commands/commit-pr.md').read_bytes(), NEW_COMMAND)
        (self.source / '.claude/skills/delivery/references/task-contract.md').unlink()
        self.write(self.source, {'.claude/skills/delivery/SKILL.md': b'updated body\n'})
        self.commit('update')
        changes = self.install()
        self.assertEqual(set(changes), {'skills/delivery/SKILL.md', 'skills/delivery/references/task-contract.md',
                                        installer.MANIFEST})
        self.assertFalse((self.home / 'skills/delivery/references/task-contract.md').exists())
        self.install(uninstall=True)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual((self.home / 'commands/commit-pr.md').read_bytes(), OLD_COMMAND)

    def test_uninstall_without_adoption_leaves_no_created_directories(self):
        before = snapshot(self.home)
        self.install()
        self.install(uninstall=True)
        self.assertEqual(snapshot(self.home), before)

    def test_baseline_must_be_full_commit_and_match_exact_bytes(self):
        self.write(self.home, {'commands/commit-pr.md': OLD_COMMAND + b'owner edit\n'})
        before = self.personalize()
        for baseline, message in ((self.baseline, 'foreign'), (self.baseline[:12], 'full'),
                                  ('f' * 40, 'not a commit'), (self.git('rev-parse', 'HEAD^{tree}'), 'not a commit')):
            with self.subTest(baseline=baseline), self.assertRaisesRegex(installer.InstallError, message):
                self.install(baseline=baseline)
            self.assertEqual(snapshot(self.home), before)
        self.write(self.home, {'skills/delivery/SKILL.md': b'personal delivery skill'})
        (self.home / 'commands/commit-pr.md').write_bytes(OLD_COMMAND)
        before = snapshot(self.home)
        with self.assertRaisesRegex(installer.InstallError, 'foreign.*skills/delivery/SKILL.md'):
            self.install(baseline=self.baseline)
        self.assertEqual(snapshot(self.home), before)

    def test_modified_managed_file_is_never_overwritten_or_removed(self):
        self.install()
        path = self.home / 'rules/delivery.md'
        path.write_bytes(path.read_bytes() + b'owner customization\n')
        before = snapshot(self.home)
        for options in ({}, {'uninstall': True}, {'check': True}, {'dry_run': True}):
            with self.subTest(options=options), self.assertRaisesRegex(installer.InstallError, 'modified'):
                self.install(**options)
            self.assertEqual(snapshot(self.home), before)

    def test_symlinked_destinations_and_ancestors_refused_before_writes(self):
        outside = self.tmp / 'outside'
        outside.mkdir()
        (self.home / 'skills').symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(installer.InstallError, 'symlink'):
            self.install()
        self.assertEqual(snapshot(outside), {})
        self.assertFalse((self.home / 'commands').exists())
        (self.home / 'skills').unlink()
        alias = self.tmp / 'alias'
        alias.symlink_to(self.home, target_is_directory=True)
        with self.assertRaisesRegex(installer.InstallError, 'symlink'):
            installer.run(alias, self.source)
        with self.assertRaisesRegex(installer.InstallError, 'symlink'):
            installer.resolve_home(alias)
        (self.home / 'rules').mkdir()
        (self.home / 'rules/delivery.md').symlink_to(outside / 'rule.md')
        with self.assertRaisesRegex(installer.InstallError, 'symlink'):
            self.install()
        self.assertFalse((outside / 'rule.md').exists())
        self.assertEqual({p.name for p in self.home.iterdir()}, {'rules'})

    def test_caught_io_failure_rolls_back_install_and_update(self):
        before = self.personalize()
        real = installer.atomic_write
        for phase in ('install', 'update'):
            calls = 0

            def fail_third(path, data):
                nonlocal calls
                calls += 1
                if calls == 3:
                    raise OSError('simulated disk write error')
                return real(path, data)
            with self.subTest(phase=phase), patch.object(installer, 'atomic_write', fail_third):
                with self.assertRaises(OSError):
                    self.install()
                self.assertEqual(snapshot(self.home), before)
                self.assertFalse((self.home / installer.LOCK).exists())
            if phase == 'install':
                self.install()
                self.write(self.source, {'.claude/rules/delivery.md': b'changed rule\n',
                                         '.claude/commands/commit-pr.md': b'changed command\n'})
                self.commit('change')
                before = snapshot(self.home)

    def test_dirty_source_is_reported_and_refused_for_real_installation(self):
        self.write(self.source, {'.claude/skills/repo-context/scripts/repo_context.py': b'print("uncommitted")\n'})
        before = snapshot(self.home)
        changes, origin = installer.run(self.home, self.source, dry_run=True)
        self.assertTrue(changes)
        self.assertEqual(origin, self.origin(True))
        with self.assertRaisesRegex(installer.InstallError, 'uncommitted'):
            self.install()
        self.write(self.source, {'.claude/skills/delivery/untracked.md': b'new\n'})
        self.assertTrue(installer.provenance(self.source)['consumed_source_dirty'])
        self.assertEqual(snapshot(self.home), before)

    def test_unrelated_tracked_edit_is_outside_scope_and_whole_tree_is_not_claimed_clean(self):
        self.write(self.source, {'README.md': b'unrelated uncommitted edit\n'})
        self.assertIn('README.md', self.git('status', '--porcelain'))  # fixture: the whole tree really is dirty
        self.assertEqual(installer.provenance(self.source), self.origin(False))
        result = self.cli()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f'source {self.head} (consumed delivery paths match HEAD; rest of working tree not inspected)',
                      result.stdout)
        self.assertNotIn('dirty', result.stdout)
        manifest = self.assert_manifest_provenance()
        self.assertNotIn('README.md', manifest['files'])
        self.assertEqual(self.cli('--check').returncode, 0)
        # Control: altering a consumed source path is still detected and refused.
        self.write(self.source, {'.claude/rules/delivery.md': b'altered consumed rule\n'})
        self.assertEqual(installer.provenance(self.source), self.origin(True))
        self.write(self.source, {'.claude/skills/delivery/SKILL.md': b'altered consumed skill\n'})
        before = snapshot(self.home)
        refused = self.cli()
        self.assertEqual(refused.returncode, 1)
        self.assertIn('uncommitted', refused.stderr)
        self.assertIn('.claude/rules/delivery.md', refused.stderr)
        self.assertEqual(snapshot(self.home), before)
        dry = self.cli('--dry-run')
        self.assertEqual(dry.returncode, 0, dry.stderr)
        self.assertIn('consumed delivery paths deviate from HEAD; compared committed HEAD bytes; '
                      'rest of working tree not inspected', dry.stdout)
        self.assertEqual(snapshot(self.home), before)

    def test_legacy_unscoped_manifest_is_reported_then_rewritten_scoped(self):
        self.install()
        path = self.home / installer.MANIFEST
        legacy = json.loads(path.read_text())
        for key in ('consumed_source_dirty', 'consumed_source_scopes', 'whole_tree_state'):
            del legacy[key]
        path.write_text(json.dumps(dict(legacy, source_dirty=False), indent=2, sort_keys=True) + '\n')
        with self.assertRaisesRegex(installer.InstallError, f'drift: {installer.MANIFEST}$'):
            self.install(check=True)
        self.assertEqual(self.install(), [installer.MANIFEST])
        self.assert_manifest_provenance()
        self.install(check=True)

    def test_held_lock_and_corrupt_manifest_refuse_without_changes(self):
        (self.home / installer.LOCK).write_text('held')
        before = snapshot(self.home)
        with self.assertRaisesRegex(installer.InstallError, 'another install'):
            self.install()
        self.assertEqual(snapshot(self.home), before)
        (self.home / installer.LOCK).unlink()
        self.personalize()
        self.install()
        manifest = self.home / installer.MANIFEST
        valid = json.loads(manifest.read_text())
        for rel in ('settings.json', '../escape', 'skills/personal/SKILL.md', 'skills/delivery/../../CLAUDE.md'):
            manifest.write_text(json.dumps(dict(valid, files={rel: '0' * 64})))
            before = snapshot(self.home)
            with self.subTest(rel=rel), self.assertRaises(installer.InstallError):
                self.install(uninstall=True)
            self.assertEqual(snapshot(self.home), before)

    MODES = ({}, {'dry_run': True}, {'check': True}, {'uninstall': True})

    def test_target_not_owned_by_current_user_is_refused_before_reads_or_writes(self):
        before = self.personalize()
        with patch.object(installer.os, 'getuid', return_value=os.getuid() + 1), \
                patch.object(installer, 'load_manifest', side_effect=AssertionError('target read')):
            for options in self.MODES:
                with self.subTest(options=options), \
                        self.assertRaisesRegex(installer.InstallError, 'not owned by the current user'):
                    self.install(**options)
            with self.assertRaisesRegex(installer.InstallError, 'not owned by the current user'):
                installer.plan(self.home, self.source, uninstall=False, baseline=None)
        self.assertEqual(snapshot(self.home), before)
        self.install()
        (self.home / installer.PROFILE_STATE_DIR).mkdir()
        (self.home / installer.PROFILE_MANIFEST).write_text(json.dumps({'version': 1, 'files': {}, 'dirs': []}))
        self.install(check=True)
        installed = snapshot(self.home)
        real_lstat = os.lstat
        for state in (installer.STATE_DIR, installer.MANIFEST, installer.PROFILE_STATE_DIR,
                      installer.PROFILE_MANIFEST):
            foreign = str(self.home / state)

            def foreign_owner(path, *args, **kwargs):
                result = real_lstat(path, *args, **kwargs)
                if os.fspath(path) == foreign:
                    values = list(result)
                    values[stat.ST_UID] = os.getuid() + 1
                    return os.stat_result(values)
                return result
            with self.subTest(state=state), patch.object(installer.os, 'lstat', foreign_owner):
                for options in self.MODES:
                    with self.assertRaisesRegex(installer.InstallError, f'not owned by the current user.*{state}'):
                        self.install(**options)
            self.assertEqual(snapshot(self.home), installed)

    def profile_manifest(self, files, dirs=()):
        return json.dumps({'version': 1, 'source_sha': self.head, 'consumed_source_dirty': False,
                           'files': {rel: hashlib.sha256(data).hexdigest() for rel, data in files.items()},
                           'dirs': list(dirs)}, indent=2, sort_keys=True) + '\n'

    def test_profile_claims_are_never_adopted_or_overwritten(self):
        # A profile-first home holds the baseline bytes under profile ownership.
        self.write(self.home, {'commands/commit-pr.md': OLD_COMMAND})
        self.personalize()
        state = self.home / installer.PROFILE_STATE_DIR
        state.mkdir()
        manifest = state / 'manifest.json'
        for claims, dirs in (({'commands/commit-pr.md': OLD_COMMAND}, ()),
                             ({'Commands/Commit-PR.md': OLD_COMMAND}, ()),
                             ({'skills/personal/SKILL.md': b'personal skill'}, ('skills/delivery',)),
                             # Case-insensitive filesystems map these onto the same delivery targets.
                             ({}, ('skills/Delivery',)),
                             ({}, ('Skills/DELIVERY/references',)),
                             ({}, ('Rules/Delivery.md',)),
                             ({'skills/Delivery': b'file where a directory belongs'}, ()),
                             ({'SKILLS/delivery/extra.md': b'child of a delivery skill'}, ()),
                             ({'skills/repo-context/SKILL.md'.upper(): b'x'}, ())):
            manifest.write_text(self.profile_manifest(claims, dirs))
            before = snapshot(self.home)
            for options in ({'baseline': self.baseline}, {'baseline': self.baseline, 'check': True},
                            {'baseline': self.baseline, 'dry_run': True}, {}):
                with self.subTest(claims=claims, dirs=dirs, options=options), \
                        self.assertRaisesRegex(installer.InstallError, 'profile and delivery manifests overlap'):
                    self.install(**options)
            self.assertEqual(snapshot(self.home), before)
        valid = self.profile_manifest({'commands/commit-pr.md': OLD_COMMAND})
        malformed = {'unreadable profile manifest': '{', 'invalid profile manifest': '[]',
                     'duplicate key in profile manifest': valid.replace('"version": 1', '"version": 1, "version": 1'),
                     'invalid profile manifest entry': valid.replace(hashlib.sha256(OLD_COMMAND).hexdigest(), 'x'),
                     "invalid profile manifest entry: 'commands/commit-pr.md'": valid.replace(
                         f'"{hashlib.sha256(OLD_COMMAND).hexdigest()}"', 'null'),
                     'invalid profile manifest; not overwriting': valid.replace('"version": 1', '"version": true'),
                     "invalid profile manifest entry: 'skills/x/\\.\\./": json.dumps(
                         {'version': 1, 'files': {'skills/x/../delivery/SKILL.md': '0' * 64}, 'dirs': []})}
        for message, text in malformed.items():
            manifest.write_text(text)
            before = snapshot(self.home)
            for options in ({'baseline': self.baseline}, {'check': True}, {'dry_run': True}, {'uninstall': True}):
                with self.subTest(message=message, options=options), \
                        self.assertRaisesRegex(installer.InstallError, message):
                    self.install(**options)
            self.assertEqual(snapshot(self.home), before)
        manifest.unlink()
        outside = self.tmp / 'outside-manifest.json'
        outside.write_text(valid.replace('commands/commit-pr.md', 'rules/personal.md'))
        for prepare, message in ((lambda: None, 'profile marker without a profile manifest'),
                                 (lambda: manifest.symlink_to(outside), 'symlink')):
            prepare()
            before = snapshot(self.home)
            with self.subTest(message=message), self.assertRaisesRegex(installer.InstallError, message):
                self.install(baseline=self.baseline)
            self.assertEqual(snapshot(self.home), before)
        self.assertEqual((self.home / 'commands/commit-pr.md').read_bytes(), OLD_COMMAND)

    def test_complementary_profile_is_preserved_and_later_claims_block_updates(self):
        self.personalize()
        (self.home / installer.PROFILE_STATE_DIR).mkdir()
        profile_files = {'skills/personal/SKILL.md': b'personal skill', 'rules/personal.md': b'personal rule'}
        manifest = self.home / installer.PROFILE_MANIFEST
        # Shared top-level directories are complementary in any case form, as are similar names.
        manifest.write_text(self.profile_manifest(profile_files, (
            'skills', 'Skills', 'RULES', 'commands', 'skills/personal', 'skills/delivery-notes', 'rules/delivery')))
        self.install()
        self.install(check=True)
        for rel, data in profile_files.items():
            self.assertEqual((self.home / rel).read_bytes(), data)
        # A new delivery resource that no profile claims is still installed.
        self.write(self.source, {'.claude/skills/delivery/references/new.md': b'new resource\n'})
        self.commit('new delivery resource')
        self.assertIn('skills/delivery/references/new.md', self.install())
        manifest.write_text(self.profile_manifest(dict(profile_files, **{'rules/delivery.md': b'x'})))
        before = snapshot(self.home)
        for options in self.MODES:
            with self.subTest(options=options), \
                    self.assertRaisesRegex(installer.InstallError, 'overlap.*rules/delivery.md'):
                self.install(**options)
        self.assertEqual(snapshot(self.home), before)

    def committed(self, rel):
        return subprocess.run(['git', '-C', str(self.source), 'show', f'HEAD:.claude/{rel}'],
                              capture_output=True, check=True).stdout

    def test_index_flags_cannot_conceal_uncommitted_bytes(self):
        rel = 'rules/delivery.md'
        for flag in ('--assume-unchanged', '--skip-worktree'):
            with self.subTest(flag=flag):
                self.git('update-index', flag, f'.claude/{rel}')
                self.write(self.source, {f'.claude/{rel}': b'concealed uncommitted rule\n'})
                self.assertEqual(self.git('status', '--porcelain'), '')
                before = snapshot(self.home)
                try:
                    self.assertEqual(installer.run(self.home, self.source, dry_run=True)[1], self.origin(True))
                    with self.assertRaisesRegex(installer.InstallError, f'uncommitted.*{rel}'):
                        self.install()
                    self.write(self.source, {f'.claude/{rel}': self.committed(rel)})
                    with self.assertRaisesRegex(installer.InstallError, 'uncommitted.*index tag'):
                        self.install()
                    self.assertEqual(snapshot(self.home), before)
                finally:
                    self.git('update-index', flag.replace('--', '--no-'), f'.claude/{rel}')
                    self.write(self.source, {f'.claude/{rel}': self.committed(rel)})
        self.install()
        self.assertEqual((self.home / rel).read_bytes(), self.committed(rel))
        self.assert_manifest_provenance()

    def test_source_git_callbacks_never_run(self):
        markers = self.tmp / 'markers'
        markers.mkdir()
        hook = self.tmp / 'fsmonitor.sh'
        hook.write_text(f'#!/bin/sh\ntouch "{markers}/fsmonitor"\nexit 1\n')
        clean = self.tmp / 'clean.sh'
        clean.write_text(f'#!/bin/sh\ntouch "{markers}/filter"\ncat\n')
        for script in (hook, clean):
            script.chmod(0o755)
        self.git('config', 'core.fsmonitor', str(hook))
        self.git('config', 'filter.marker.clean', str(clean))
        self.git('config', 'filter.marker.smudge', str(clean))
        (self.source / '.git/info/attributes').write_text('* filter=marker\n')
        for path in (self.source / '.claude').rglob('*'):
            os.utime(path, (2_000_000_000, 2_000_000_000))
        before = snapshot(self.home)
        installer.run(self.home, self.source, dry_run=True)
        with self.assertRaisesRegex(installer.InstallError, 'drift'):
            self.install(check=True)
        installer.provenance(self.source)
        self.assertEqual(sorted(p.name for p in markers.iterdir()), [])
        self.assertEqual(snapshot(self.home), before)
        self.install()
        self.install(check=True)
        self.assertEqual(sorted(p.name for p in markers.iterdir()), [])
        # Control: the same source configuration does fire through git status.
        subprocess.run(['git', '-C', str(self.source), 'status', '--porcelain'], capture_output=True, timeout=60)
        self.assertIn('fsmonitor', {p.name for p in markers.iterdir()})

    def test_untracked_and_ignored_source_additions_are_never_copied(self):
        (self.source / '.git/info/exclude').write_text('ignored-extra.md\n')
        for extra in ('skills/delivery/untracked-extra.md', 'skills/repo-context/ignored-extra.md'):
            with self.subTest(extra=extra):
                self.write(self.source, {f'.claude/{extra}': b'not reviewed\n'})
                before = snapshot(self.home)
                try:
                    self.assertTrue(installer.run(self.home, self.source, dry_run=True)[1]['consumed_source_dirty'])
                    with self.assertRaisesRegex(installer.InstallError, f'uncommitted.*{extra}'):
                        self.install()
                    self.assertEqual(snapshot(self.home), before)
                finally:
                    (self.source / '.claude' / extra).unlink()

    def test_symlinked_source_ancestors_refused_in_every_mode(self):
        for index, rel in enumerate(('.claude/skills', '.claude/rules', '.claude/skills/verified-handoff/scripts')):
            with self.subTest(rel=rel):
                real, outside = self.source / rel, self.tmp / f'outside-source-{index}'
                shutil.copytree(real, outside)
                shutil.rmtree(real)
                real.symlink_to(outside, target_is_directory=True)
                before = snapshot(self.home)
                try:
                    for options in ({'dry_run': True}, {'check': True}, {}):
                        with self.assertRaisesRegex(installer.InstallError, 'source resource symlink'):
                            self.install(**options)
                    self.assertEqual(snapshot(self.home), before)
                finally:
                    real.unlink()
                    shutil.move(outside, real)
        self.assertEqual(installer.provenance(self.source), self.origin(False))

    def test_unsafe_committed_entries_refused_in_every_mode(self):
        (self.source / '.claude/skills/delivery/link.md').symlink_to('../../../README.md')
        self.commit('symlink entry')
        gitlink = '.claude/skills/repo-context/vendor'
        cases = (('120000', lambda: None),
                 ('160000', lambda: (self.git('rm', '-q', '--cached', '.claude/skills/delivery/link.md'),
                                     (self.source / '.claude/skills/delivery/link.md').unlink(),
                                     self.git('update-index', '--add', '--cacheinfo', f'160000,{self.head},{gitlink}'),
                                     self.git('commit', '-q', '-m', 'gitlink entry'))))
        for mode, prepare in cases:
            with self.subTest(mode=mode):
                prepare()
                before = snapshot(self.home)
                for options in ({'dry_run': True}, {'check': True}, {}):
                    with self.assertRaisesRegex(installer.InstallError, f'not a regular file \\({mode}'):
                        self.install(**options)
                self.assertEqual(snapshot(self.home), before)

    def test_committed_source_with_generated_caches_installs_committed_blobs(self):
        (self.source / '.git/info/exclude').write_text('__pycache__/\n')
        self.write(self.source, {'.claude/skills/repo-context/scripts/__pycache__/repo_context.pyc': b'cache'})
        self.assertEqual(installer.provenance(self.source), self.origin(False))
        self.install()
        self.assertFalse((self.home / 'skills/repo-context/scripts/__pycache__').exists())
        manifest = self.assert_manifest_provenance()
        scopes = ([f'.claude/skills/{name}' for name in installer.SKILLS]
                  + [f'.claude/{rel}' for rel in installer.SINGLE_FILES])
        tracked = self.git('ls-tree', '-r', '--name-only', 'HEAD', '--', *scopes).splitlines()
        self.assertEqual(sorted(manifest['files']), sorted(path.removeprefix('.claude/') for path in tracked))
        for rel, checksum in manifest['files'].items():
            self.assertEqual(installer.digest(self.committed(rel)), checksum, rel)
            self.assertEqual((self.home / rel).read_bytes(), self.committed(rel), rel)

    def test_cli_target_selection(self):
        fake_home = self.tmp / 'user'
        fake_home.mkdir()
        env = dict(os.environ, HOME=str(fake_home), CLAUDE_CONFIG_DIR=str(self.home))
        result = self.cli(env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(self.head, result.stdout)
        self.assertTrue((self.home / 'rules/delivery.md').is_file())
        self.assertEqual(list(fake_home.iterdir()), [])
        missing = self.cli('--claude-home', str(self.tmp / 'missing-profile'))
        self.assertEqual(missing.returncode, 1)
        self.assertIn('does not exist', missing.stderr)
        self.assertFalse((self.tmp / 'missing-profile').exists())


class InstalledDeliveryResources(unittest.TestCase):
    """Install the real delivery resources from a committed copy and run them in place."""

    def test_installed_resources_execute_from_claude_home(self):
        with tempfile.TemporaryDirectory(prefix='delivery-real-') as directory:
            root = Path(directory).resolve()
            source, home = root / 'source', root / 'home/.claude'
            home.mkdir(parents=True)
            for rel in [f'.claude/skills/{name}' for name in installer.SKILLS]:
                shutil.copytree(ROOT / rel, source / rel, ignore=shutil.ignore_patterns('__pycache__'))
            for rel in installer.SINGLE_FILES:
                (source / '.claude' / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / '.claude' / rel, source / '.claude' / rel)
            env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': str(root),
                   'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull, 'LC_ALL': 'C'}
            git = ['git', '-C', str(source), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid']
            subprocess.run(['git', 'init', '-q', str(source)], env=env, check=True)
            subprocess.run(git + ['add', '-A'], env=env, check=True)
            subprocess.run(git + ['commit', '-q', '-m', 'resources'], env=env, check=True)
            installer.run(home, source)
            context = subprocess.run([sys.executable, str(home / 'skills/repo-context/scripts/repo_context.py'),
                                      '--cwd', str(source)], env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(context.returncode, 0, context.stderr)
            report = json.loads(context.stdout)
            self.assertEqual(report['source']['gitRoot'], str(source))
            self.assertFalse(report['source']['dirty'])
            evidence = subprocess.run([sys.executable, str(home / 'skills/verified-handoff/scripts/evidence.py'),
                                       '--help'], env=env, capture_output=True, text=True, timeout=60)
            self.assertEqual(evidence.returncode, 0, evidence.stderr)
            # The installed evaluator grades the offline fake-adapter protocol from an unrelated
            # cwd and disposable HOME, leaves installed bytes intact and passes the drift check.
            offline_eval.check_installed_evaluator(
                self, home / 'skills/verified-handoff/scripts/agent_eval.py', root / 'agent-eval', env=env)
            self.assertEqual(installer.run(home, source, check=True)[0], [])
            for name in installer.SKILLS:
                self.assertEqual((home / f'skills/{name}/SKILL.md').read_bytes(),
                                 (ROOT / f'.claude/skills/{name}/SKILL.md').read_bytes())


class InstalledModelPolicy(unittest.TestCase):
    """Both real exports of delivery scripts/model_policy.py run from an unrelated cwd in one
    disposable HOME against a real offline agent-eval-result/v2 artifact. Installing creates no
    owner policy, so the default stays inheritance; nothing activates outside this HOME."""

    def test_both_exports_select_against_a_real_offline_evaluation_artifact(self):
        spec = importlib.util.spec_from_file_location('sdlc_codex_framework_model_policy',
                                                      ROOT / 'codex/framework.py')
        framework = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(framework)
        with tempfile.TemporaryDirectory(prefix='model-policy-export-') as directory:
            root = Path(directory).resolve()
            os.chmod(root, 0o700)
            home, source, work, cwd = root / 'home', root / 'source', root / 'work', root / 'unrelated'
            (home / '.claude').mkdir(mode=0o700, parents=True)
            os.chmod(home, 0o700)
            work.mkdir(mode=0o700)
            cwd.mkdir()
            for rel in [f'.claude/skills/{name}' for name in installer.SKILLS]:
                shutil.copytree(ROOT / rel, source / rel, ignore=shutil.ignore_patterns('__pycache__'))
            for rel in installer.SINGLE_FILES:
                (source / '.claude' / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy(ROOT / '.claude' / rel, source / '.claude' / rel)
            env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': str(home),
                   'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull, 'LC_ALL': 'C'}
            git = ['git', '-C', str(source), '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid']
            subprocess.run(['git', 'init', '-q', str(source)], env=env, check=True)
            subprocess.run(git + ['add', '-A'], env=env, check=True)
            subprocess.run(git + ['commit', '-q', '-m', 'resources'], env=env, check=True)
            installer.run(home / '.claude', source)
            framework.install(home, user=True)
            self.assertFalse((home / '.config').exists(), 'an installer created owner policy state')
            exports = {'claude': home / '.claude/skills/delivery', 'codex': home / '.agents/skills/sdlc-delivery'}
            for name, skill in exports.items():
                for rel in ('scripts/model_policy.py', 'references/model-policy.example.json'):
                    self.assertEqual((skill / rel).read_bytes(),
                                     (ROOT / '.claude/skills/delivery' / rel).read_bytes(), f'{name}: {rel}')
                self.assertTrue((skill / 'references/model-policy.md').is_file(), name)
            request = write_private_json(work / 'request.json', {
                'version': 1, 'task_id': 'slice-1', 'source': {'kind': 'git-sha', 'value': 'b' * 40},
                'declared_by': 'coordinator', 'provider': 'claude', 'role': 'implement', 'risk': 'complex',
                'surface': 'claude-cli', 'capabilities': ['code']})

            def select(skill, capabilities):
                scripts = skill / 'scripts'
                before = sorted(p.name for p in scripts.iterdir())
                proc = subprocess.run([sys.executable, '-I', str(scripts / 'model_policy.py'), 'select',
                                       '--request', str(request), '--capabilities', str(capabilities)],
                                      cwd=cwd, env=env, capture_output=True, text=True, timeout=120)
                self.assertNotIn('Traceback', proc.stderr)
                self.assertEqual(sorted(p.name for p in scripts.iterdir()), before, 'select wrote beside the export')
                return proc.returncode, json.loads(proc.stdout)

            placeholder = write_private_json(work / 'placeholder-capabilities.json', {'unused': True})
            for name, skill in exports.items():
                code, data = select(skill, placeholder)
                self.assertEqual((code, data['decision'], data['reasons']), (0, 'INHERIT', ['policy-missing']), name)
            proc, result = offline_eval.run_installed_evaluator(
                home / '.claude/skills/verified-handoff/scripts/agent_eval.py', root / 'agent-eval',
                offline_eval.RESPONSES_B, env)
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
            self.assertEqual((result['schema'], result['outcome']), ('verified-handoff/agent-eval-result/v2', 'PASS'))
            observed = {row['observed_model'] for row in result['results']}
            self.assertEqual(len(observed), 1, observed)
            model = observed.pop()
            artifact = root / 'agent-eval/out/result.json'
            evaluation = {'path': str(artifact), 'sha256': hashlib.sha256(artifact.read_bytes()).hexdigest(),
                          'model': model}
            approval = {'by': 'fixture owner', 'at': utc_stamp(-60)}

            def binding(identifier):
                return {'provider': 'claude', 'model': identifier, 'effort': None, 'pinned': True,
                        'capabilities': ['code'], 'status': 'approved',
                        'evaluation': dict(evaluation, model=identifier), 'approval': approval}

            write_private_json(home / '.config/sdlc/model-policy.json', {
                'version': 1, 'active': True, 'evidence_max_age_seconds': 3600,
                'bindings': {'mismatched': binding('fixture-other-model'), 'evaluated': binding(model)},
                'routes': {'claude': {'complex': ['mismatched', 'evaluated']}}})
            support = {identifier: {'available': True, 'resolves_to': identifier, 'efforts': None}
                       for identifier in ('fixture-other-model', model)}
            capabilities = write_private_json(work / 'capabilities.json', {
                'version': 1, 'provider': 'claude', 'surface': 'claude-cli', 'observed_at': utc_stamp(-30),
                'observed_by': 'fixture host probe', 'client_version': None, 'model_control': 'per-invocation',
                'effort_control': 'unsupported', 'models': support})
            for name, skill in exports.items():
                with self.subTest(export=name):
                    code, data = select(skill, capabilities)
                    self.assertEqual((code, data['decision']), (0, 'PLAN_READY'), data)
                    self.assertEqual((data['selected']['binding'], data['selected']['model']), ('evaluated', model))
                    self.assertEqual(data['selected']['evaluation_sha256'], evaluation['sha256'])
                    self.assertTrue(data['selected']['fallback'])
                    self.assertEqual(data['considered'][0], {'binding': 'mismatched', 'eligible': False,
                                                             'reasons': ['evaluation-model-mismatch']})
                    self.assertFalse(data['executed'])
            self.assertEqual(installer.run(home / '.claude', source, check=True)[0], [])
            self.assertEqual(framework.install(home, user=True, check=True), [])


if __name__ == '__main__':
    unittest.main()
