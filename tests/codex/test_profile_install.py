"""Profile-local workflow installer checks in disposable source and home layouts.

No test reads or writes a real user home, settings or credentials. Set PROFILE_INSTALLER
to a staged installer path to test a copy before materialization.
"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = Path(os.environ.get('PROFILE_INSTALLER') or ROOT / 'scripts/install-profile.py')
_spec = importlib.util.spec_from_file_location('install_profile', INSTALLER)
profile = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(profile)

V1 = {
    '.claude/skills/README.md': b'index\n',
    '.claude/skills/alpha/SKILL.md': b'---\nname: alpha\n---\nv1\n',
    '.claude/skills/alpha/references/notes.md': b'notes v1\n',
    '.claude/skills/beta/SKILL.md': b'---\nname: beta\n---\n',
    '.claude/commands/README.md': b'command index\n',
    '.claude/commands/go.md': b'go\n',
    '.claude/agents/helper.md': b'helper\n',
    '.claude/rules/rule.md': b'rule\n',
    '.claude/lib/util.py': b'print("util")\n',
    '.claude/settings.local.json.example': b'{}\n',
    'README.md': b'fixture\n',
}
PERSONAL = {'settings.json': b'{"model": "personal"}\n', 'CLAUDE.md': b'Personal\n',
            'skills/mine/SKILL.md': b'mine', 'commands/mine.md': b'mine', 'hooks/guard.sh': b'#!/bin/sh\n'}


def snapshot(root):
    return {p.relative_to(root).as_posix(): (p.read_bytes() if p.is_file() else None)
            for p in sorted(root.rglob('*')) if not p.is_symlink()}


class Fixture(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='profile-install-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.source = self.tmp / 'source'
        self.home = self.tmp / 'alt-home'
        self.home.mkdir()
        self.write(self.source, V1)
        self.git('init', '-q')
        self.v1 = self.commit('v1')
        self.write(self.home, PERSONAL)

    def write(self, root, files):
        for rel, data in files.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def git(self, *args):
        return subprocess.run(['git', '-C', str(self.source), *args], check=True, capture_output=True,
                              text=True).stdout.strip()

    def commit(self, message):
        self.git('add', '-A')
        self.git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                 'commit', '-q', '--no-verify', '-m', message)
        return self.git('rev-parse', 'HEAD')

    def run_mode(self, mode):
        return profile.run(self.home, self.source, mode)

    def cli(self, *args):
        env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
        env['HOME'] = str(self.tmp / 'user')
        return subprocess.run([sys.executable, '-B', str(INSTALLER), '--source', str(self.source), *args],
                              capture_output=True, text=True, env=env)


class ProfileInstall(Fixture):
    def test_first_install_is_scoped_and_recheck_is_a_noop(self):
        before = snapshot(self.home)
        changes, sha = self.run_mode('dry_run')[:2]
        self.assertEqual(snapshot(self.home), before)
        self.assertIn('skills/alpha/references/notes.md', changes)
        with self.assertRaisesRegex(profile.Incomplete, 'profile absent'):
            self.run_mode('check')
        self.run_mode('apply')
        self.assertEqual((self.home / 'lib/util.py').read_bytes(), V1['.claude/lib/util.py'])
        for skipped in ('skills/README.md', 'commands/README.md', 'settings.local.json.example'):
            self.assertFalse((self.home / skipped).exists(), skipped)
        for rel, data in PERSONAL.items():
            self.assertEqual((self.home / rel).read_bytes(), data)
        manifest = json.loads((self.home / profile.MANIFEST).read_text())
        self.assertEqual(manifest['source_sha'], sha)
        self.assertEqual(manifest['source_sha'], self.v1)
        self.assertNotIn('commands/mine.md', manifest['files'])
        installed = snapshot(self.home)
        self.assertEqual(self.run_mode('apply')[0], [])
        self.assertEqual(self.run_mode('check')[0], [])
        self.assertEqual(snapshot(self.home), installed)
        for lock in ('.sdlc-profile.lock', profile.delivery.LOCK):
            self.assertFalse((self.home / lock).exists(), lock)

    def test_drift_and_local_modification_are_refused(self):
        self.run_mode('apply')
        (self.home / 'agents/helper.md').unlink()
        with self.assertRaisesRegex(profile.Incomplete, 'profile drift: agents/helper.md'):
            self.run_mode('check')
        self.run_mode('apply')
        (self.home / 'rules/rule.md').write_bytes(b'customized\n')
        before = snapshot(self.home)
        for mode in ('check', 'dry_run', 'apply'):
            with self.assertRaisesRegex(profile.InstallError, 'locally modified managed file: rules/rule.md'):
                self.run_mode(mode)
        self.assertEqual(snapshot(self.home), before)

    def test_foreign_files_and_other_owners_are_refused_before_writes(self):
        cases = {'collision': {'commands/go.md': b'native command\n'},
                 'identical bytes stay foreign': {'agents/helper.md': V1['.claude/agents/helper.md']},
                 'extra file in managed skill': {'skills/beta/extra.md': b'user file\n'}}
        for label, files in cases.items():
            with self.subTest(label):
                home = self.tmp / label.replace(' ', '-')
                self.write(home, files)
                before = snapshot(home)
                with self.assertRaisesRegex(profile.InstallError, 'foreign'):
                    profile.run(home, self.source, 'apply')
                self.assertEqual(snapshot(home), before)
        for marker in profile.FOREIGN_OWNERS:
            with self.subTest(marker):
                home = self.tmp / f'owned{marker}'
                self.write(home, {marker: b'x\n'})
                with self.assertRaisesRegex(profile.InstallError, 'ownership marker'):
                    profile.resolve_home(home)

    def test_symlinks_and_traversal_are_refused(self):
        outside = self.tmp / 'outside'
        outside.mkdir()
        (self.home / 'rules').symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(profile.InstallError, 'symlink destination'):
            self.run_mode('apply')
        self.assertEqual(list(outside.iterdir()), [])
        (self.home / 'rules').unlink()
        self.run_mode('apply')
        (self.home / 'skills/alpha/link.md').symlink_to(outside / 'x')
        with self.assertRaisesRegex(profile.InstallError, 'foreign content.*skills/alpha/link.md'):
            self.run_mode('check')
        (self.home / 'skills/alpha/link.md').unlink()
        manifest_path = self.home / profile.MANIFEST
        manifest = json.loads(manifest_path.read_text())
        manifest['files']['skills/../../escape.md'] = '0' * 64
        manifest_path.write_text(json.dumps(manifest))
        with self.assertRaisesRegex(profile.InstallError, 'unsafe managed path'):
            self.run_mode('check')
        link_home = self.tmp / 'link-home'
        link_home.symlink_to(self.home, target_is_directory=True)
        with self.assertRaisesRegex(profile.InstallError, 'symlink in Claude home path'):
            profile.resolve_home(link_home)

    def test_update_from_older_owned_bytes_adds_changes_and_removes(self):
        self.run_mode('apply')
        self.write(self.source, {'.claude/skills/alpha/SKILL.md': b'---\nname: alpha\n---\nv2\n',
                                 '.claude/skills/gamma/SKILL.md': b'---\nname: gamma\n---\n'})
        shutil.rmtree(self.source / '.claude/skills/beta')
        (self.source / '.claude/skills/alpha/references/notes.md').unlink()
        with self.assertRaisesRegex(profile.InstallError, 'uncommitted managed changes'):
            self.run_mode('apply')
        v2 = self.commit('v2')
        with self.assertRaisesRegex(profile.Incomplete, 'profile drift'):
            self.run_mode('check')
        self.run_mode('apply')
        self.assertEqual((self.home / 'skills/alpha/SKILL.md').read_bytes(), b'---\nname: alpha\n---\nv2\n')
        self.assertTrue((self.home / 'skills/gamma/SKILL.md').is_file())
        self.assertFalse((self.home / 'skills/beta').exists())
        self.assertFalse((self.home / 'skills/alpha/references').exists())
        self.assertTrue((self.home / 'skills/mine/SKILL.md').is_file())
        self.assertEqual(json.loads((self.home / profile.MANIFEST).read_text())['source_sha'], v2)
        self.assertEqual(self.run_mode('check')[0], [])

    def test_caught_write_failure_rolls_back_install_and_update(self):
        real_write = profile.delivery.atomic_write
        calls = []

        def fail_third(path, data):
            calls.append(path)
            if len(calls) == 3:
                raise OSError('simulated disk failure')
            real_write(path, data)

        before = snapshot(self.home)
        with patch.object(profile.delivery, 'atomic_write', fail_third):
            with self.assertRaisesRegex(OSError, 'simulated'):
                self.run_mode('apply')
        self.assertEqual(snapshot(self.home), before)
        self.run_mode('apply')
        installed = snapshot(self.home)
        self.write(self.source, {'.claude/agents/helper.md': b'helper v2\n', '.claude/rules/rule.md': b'rule v2\n',
                                 '.claude/lib/util.py': b'print("v2")\n'})
        self.commit('v2')
        calls.clear()
        with patch.object(profile.delivery, 'atomic_write', fail_third):
            with self.assertRaisesRegex(OSError, 'simulated'):
                self.run_mode('apply')
        self.assertEqual(snapshot(self.home), installed)
        self.assertFalse((self.home / profile.delivery.LOCK).exists())

    def test_cli_requires_explicit_absolute_alternative_home_and_mode(self):
        self.assertEqual(self.cli('--claude-home', str(self.home)).returncode, 2)
        relative = self.cli('--claude-home', 'alt-home', '--check')
        self.assertEqual(relative.returncode, 1)
        self.assertIn('absolute', relative.stderr)
        default = self.tmp / 'user/.claude'
        default.mkdir(parents=True)
        self.assertIn('default Claude home', self.cli('--claude-home', str(default), '--apply').stderr)
        self.assertEqual(list(default.iterdir()), [])
        absent = self.cli('--claude-home', str(self.home), '--check')
        self.assertEqual(absent.returncode, profile.EXIT_INCOMPLETE)
        self.assertIn('INCOMPLETE: profile absent', absent.stderr)
        applied = self.cli('--claude-home', str(self.home), '--apply')
        self.assertEqual(applied.returncode, 0, applied.stderr)
        ready = self.cli('--claude-home', str(self.home), '--check')
        self.assertEqual(ready.returncode, 0, ready.stderr)
        self.assertIn('session activation not checked', ready.stdout)

    def test_profile_manifest_is_written_last_and_duplicates_are_refused(self):
        real_write = profile.delivery.atomic_write
        order = []

        def record(path, data):
            order.append(path.relative_to(self.home).as_posix())
            real_write(path, data)

        with patch.object(profile.delivery, 'atomic_write', record):
            self.run_mode('apply')
        self.assertEqual(order[-1], profile.MANIFEST)
        manifest_path = self.home / profile.MANIFEST
        text = manifest_path.read_text()
        manifest_path.write_text(text.replace('"version": 1', '"version": 1, "version": 1', 1))
        with self.assertRaisesRegex(profile.InstallError, 'duplicate key in profile manifest'):
            self.run_mode('check')

    def test_generated_python_caches_are_kept_but_symlinks_and_other_files_stay_foreign(self):
        self.run_mode('apply')
        cache = self.home / 'skills/alpha/scripts/__pycache__'
        cache.mkdir(parents=True)
        (cache / 'tool.cpython-311.pyc').write_bytes(b'\0cache')
        self.assertEqual(self.run_mode('check')[0], [])
        self.write(self.source, {'.claude/skills/alpha/SKILL.md': b'---\nname: alpha\n---\nv2\n'})
        self.commit('v2')
        self.run_mode('apply')
        self.assertTrue((cache / 'tool.cpython-311.pyc').is_file())
        outside = self.tmp / 'outside.pyc'
        outside.write_bytes(b'x')
        for label, make, undo in (
                ('symlink inside', lambda: (cache / 'evil.pyc').symlink_to(outside),
                 lambda: (cache / 'evil.pyc').unlink()),
                ('non-pyc inside', lambda: (cache / 'notes.md').write_bytes(b'x'),
                 lambda: (cache / 'notes.md').unlink()),
                ('symlinked cache', lambda: (self.home / 'skills/beta/__pycache__').symlink_to(
                    self.tmp, target_is_directory=True), lambda: (self.home / 'skills/beta/__pycache__').unlink())):
            with self.subTest(label):
                make()
                with self.assertRaisesRegex(profile.InstallError, 'foreign content.*__pycache__'):
                    self.run_mode('check')
                undo()
        self.assertEqual(self.run_mode('check')[0], [])


DELIVERY_SOURCE = {
    '.claude/skills/delivery/SKILL.md': b'---\nname: delivery\n---\n',
    '.claude/skills/delivery/scripts/tool.py': b'print("tool")\n',
    '.claude/skills/repo-context/SKILL.md': b'---\nname: repo-context\n---\n',
    '.claude/skills/verified-handoff/SKILL.md': b'---\nname: verified-handoff\n---\n',
    '.claude/rules/delivery.md': b'delivery rule\n',
    '.claude/commands/commit-pr.md': b'commit-pr\n',
}
DELIVERY_PATHS = sorted(rel.removeprefix('.claude/') for rel in DELIVERY_SOURCE)


class ProfileBesideDelivery(Fixture):
    """An alternative home that already holds a clean delivery-only installation."""

    def setUp(self):
        super().setUp()
        self.write(self.source, DELIVERY_SOURCE)
        self.v1 = self.commit('delivery')
        profile.delivery.run(self.home, self.source)

    def delivery_bytes(self):
        return {rel: (self.home / rel).read_bytes() for rel in [*DELIVERY_PATHS, profile.delivery.MANIFEST]}

    def test_clean_delivery_paths_are_verified_and_excluded(self):
        delivery_before = self.delivery_bytes()
        changes = self.run_mode('apply')[0]
        self.assertFalse(set(DELIVERY_PATHS) & set(changes))
        self.assertEqual(self.delivery_bytes(), delivery_before)
        manifest = json.loads((self.home / profile.MANIFEST).read_text())
        self.assertFalse(set(DELIVERY_PATHS) & set(manifest['files']))
        self.assertFalse([rel for rel in manifest['dirs'] if rel.startswith('skills/delivery')])
        self.assertIn('skills/alpha/SKILL.md', manifest['files'])
        self.assertEqual(self.run_mode('check')[0], [])
        self.assertEqual(profile.delivery.run(self.home, self.source, check=True)[0], [])

    def test_stale_or_modified_delivery_is_refused_with_update_guidance(self):
        self.write(self.source, {'.claude/skills/delivery/SKILL.md': b'---\nname: delivery\n---\nv2\n'})
        self.commit('delivery v2')
        before = snapshot(self.home)
        for mode in ('check', 'dry_run', 'apply'):
            with self.assertRaisesRegex(profile.InstallError, 'install-delivery.py --claude-home'):
                self.run_mode(mode)
        self.assertEqual(snapshot(self.home), before)
        profile.delivery.run(self.home, self.source)
        (self.home / 'rules/delivery.md').write_bytes(b'customized\n')
        before = snapshot(self.home)
        with self.assertRaisesRegex(profile.InstallError, 'locally modified managed file: rules/delivery.md'):
            self.run_mode('apply')
        self.assertEqual(snapshot(self.home), before)

    def test_delivery_changed_under_the_shared_lock_is_refused(self):
        writes, expected, prune, _, _ = profile.plan(self.home, self.source)
        (self.home / 'skills/delivery/SKILL.md').write_bytes(b'changed concurrently\n')
        with self.assertRaisesRegex(profile.InstallError, 'concurrent modification: skills/delivery/SKILL.md'):
            profile.delivery.transaction(self.home, writes, expected, prune)
        self.assertFalse((self.home / profile.MANIFEST).exists())
        (self.home / 'skills/delivery/SKILL.md').write_bytes(DELIVERY_SOURCE['.claude/skills/delivery/SKILL.md'])
        (self.home / profile.delivery.LOCK).write_bytes(b'')
        with self.assertRaisesRegex(profile.InstallError, 'another install holds'):
            self.run_mode('apply')
        self.assertFalse((self.home / profile.MANIFEST).exists())

    def test_malformed_duplicate_or_conflicting_delivery_state_is_refused(self):
        manifest_path = self.home / profile.delivery.MANIFEST
        original = manifest_path.read_text()
        cases = {'unreadable delivery manifest': '{',
                 'invalid delivery manifest': '[]',
                 'duplicate key in delivery manifest': original.replace('"version": 1', '"version": 1, "version": 1', 1)}
        for message, text in cases.items():
            with self.subTest(message):
                manifest_path.write_text(text)
                with self.assertRaisesRegex(profile.InstallError, message):
                    self.run_mode('dry_run')
        manifest_path.unlink()
        with self.assertRaisesRegex(profile.InstallError, 'delivery marker without a delivery manifest'):
            self.run_mode('check')
        manifest_path.write_text(original)
        for marker in profile.FOREIGN_OWNERS:
            with self.subTest(marker):
                (self.home / marker).write_bytes(b'x\n')
                with self.assertRaisesRegex(profile.InstallError, 'ownership marker'):
                    profile.resolve_home(self.home)
                (self.home / marker).unlink()
        self.assertFalse((self.home / profile.MANIFEST).exists())

    def test_overlapping_ownership_is_never_converted(self):
        home = self.tmp / 'profile-first'
        home.mkdir()
        profile.run(home, self.source, 'apply')
        with self.assertRaisesRegex(profile.InstallError, 'foreign file not owned by the delivery manifest'):
            profile.delivery.run(home, self.source)
        profile.delivery.run(home, self.source, baseline=self.v1)
        before = snapshot(home)
        with self.assertRaisesRegex(profile.InstallError, 'profile and delivery manifests overlap'):
            profile.run(home, self.source, 'apply')
        self.assertEqual(snapshot(home), before)

    def test_cli_reports_verified_delivery_exclusion(self):
        applied = self.cli('--claude-home', str(self.home), '--apply')
        self.assertEqual(applied.returncode, 0, applied.stderr)
        ready = self.cli('--claude-home', str(self.home), '--check')
        self.assertEqual(ready.returncode, 0, ready.stderr)
        self.assertIn(f'{len(DELIVERY_PATHS)} delivery-owned paths verified and excluded', ready.stdout)


if __name__ == '__main__':
    unittest.main()
