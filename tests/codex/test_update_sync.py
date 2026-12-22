"""framework_update.py sync: one foreground plan-then-apply for an EXISTING installation.

Reuses the disposable committed sources and homes of test_framework_update.py. No test reads or
writes a real home, settings or credentials, uses the network or runs the real broad installer.
"""
import contextlib
import errno
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import test_framework_update as base

update = base.update
tree = base.tree
put = base.put


class SyncFixture(base.StagedFixture):
    def setUp(self):
        super().setUp()
        self.temp_dirs = []
        real_mkdtemp = tempfile.mkdtemp

        def recording(*args, **kwargs):
            created = real_mkdtemp(*args, **kwargs)
            self.temp_dirs.append(Path(created))
            return created

        recorder = patch.object(update.tempfile, 'mkdtemp', side_effect=recording)
        recorder.start()
        self.addCleanup(recorder.stop)

    def sync(self, *extra):
        code, output = self.cli('sync', '--source', self.source, '--home', self.home, *extra)
        return code, json.loads(output)

    def sync_plan_dirs(self):
        return [path for path in self.temp_dirs if path.name.startswith('sdlc-framework-sync-')]

    def assert_no_plan_left(self):
        for path in self.sync_plan_dirs():
            self.assertFalse(path.exists(), f'temporary plan directory left behind: {path}')


class SyncWithoutConsent(SyncFixture):
    def test_missing_yes_prints_the_plan_and_writes_nothing(self):
        before = tree(self.home)
        code, document = self.sync()
        self.assertEqual((code, document['status'], document['executed']), (0, 'PLAN_READY', False))
        self.assertEqual(set(document), update.PLAN_KEYS)
        self.assertTrue(document['operations'])
        self.assertTrue(any('--yes' in note for note in document['notes']), document['notes'])
        self.assertEqual(tree(self.home), before)
        self.assertEqual(self.sync_plan_dirs(), [])

    def test_unknown_or_apply_only_flags_are_usage_errors_with_no_write(self):
        before = tree(self.home)
        for extra in (('--force',), ('--plan', str(self.tmp / 'plan.json')), ('--out', str(self.tmp / 'o.json')),
                      ('--yes', '--with-watchdog')):
            with self.subTest(extra), contextlib.redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as caught:
                    self.cli('sync', '--source', self.source, '--home', self.home, *extra)
                self.assertEqual(caught.exception.code, 2)
        self.assertEqual(tree(self.home), before)

    def test_framework_entry_point_routes_update_sync(self):
        path = base.ROOT / 'scripts/framework_control.py'
        spec = importlib.util.spec_from_file_location('framework_control_sync_test', path)
        control = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(control)
        before = tree(self.home)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = control.main(['update', 'sync', '--source', str(self.source), '--home', str(self.home)])
        document = json.loads(output.getvalue())
        self.assertEqual((code, document['status'], document['executed']), (0, 'PLAN_READY', False))
        self.assertEqual(tree(self.home), before)


class SyncApply(SyncFixture):
    def test_upgrade_from_an_older_committed_install_then_idempotent_no_op(self):
        plan = self.build()
        personal = {rel: (self.home / rel).read_bytes() for rel in base.PERSONAL}
        code, document = self.sync('--yes')
        self.assertEqual((code, document['status'], document['executed']), (0, 'PASS', True), document['error'])
        self.assertEqual(document['fingerprint'], plan.fingerprint)
        self.assertEqual(document['source'], {'path': str(self.source), 'sha': self.head})
        self.assert_published(plan)
        self.assertEqual({rel: (self.home / rel).read_bytes() for rel in base.PERSONAL}, personal)
        self.assertTrue((Path(document['backup']) / 'backup.json').is_file())
        for rel in (update.LOCK, *update.FOREIGN_LOCKS):
            self.assertIsNone(update.entry_kind(self.home / rel), rel)
        self.assertEqual(len(self.sync_plan_dirs()), 1)
        self.assert_no_plan_left()

        settled = tree(self.home)
        code, again = self.sync('--yes')
        self.assertEqual((code, again['status'], again['executed']), (0, 'PASS', False), again['error'])
        self.assertEqual(again['operations'], [])
        self.assertIsNone(again['backup'])
        self.assertEqual(tree(self.home), settled)
        self.assert_no_plan_left()

    def test_explicit_edition_must_already_be_installed(self):
        before = tree(self.home)
        code, document = self.sync('--yes', '--edition', 'codex')
        self.assertEqual((code, document['status'], document['executed']), (1, 'FAIL', False))
        self.assertIn('not installed', document['error'])
        self.assertEqual(tree(self.home), before)
        code, document = self.sync('--yes', '--edition', 'claude')
        self.assertEqual((code, document['status'], document['editions']), (0, 'PASS', ['claude']), document['error'])

    def test_missing_installation_has_an_explicit_status_and_installs_nothing(self):
        shutil.rmtree(self.home)
        self.home.mkdir(mode=0o700)
        put(self.home, '.claude/CLAUDE.md', b'Personal instructions\n')
        before = tree(self.home)
        for extra in ((), ('--yes',)):
            with self.subTest(extra):
                code, document = self.sync(*extra)
                self.assertEqual((code, document['status'], document['executed']), (1, 'FAIL', False))
                self.assertIn('no installed framework integration', document['error'])
                self.assertEqual(tree(self.home), before)
        self.assert_no_plan_left()


class SyncRefusals(SyncFixture):
    def test_locally_modified_owned_file_is_refused_with_no_write(self):
        (self.home / base.RULE).write_bytes(b'my own edits\n')
        before = tree(self.home)
        code, document = self.sync('--yes')
        self.assertNotEqual(code, 0)
        self.assertIn(document['status'], ('FAIL', 'INCOMPLETE'))
        self.assertIs(document['executed'], False)
        self.assertEqual(tree(self.home), before)
        self.assert_no_plan_left()

    def test_drift_between_its_plan_and_apply_is_refused_before_any_write(self):
        real_write = update.write_plan_file

        def drifting(path, document):
            written = real_write(path, document)
            (self.home / base.UNCHANGED).write_bytes(b'{"keep": "edited after planning"}\n')
            return written

        with patch.object(update, 'write_plan_file', side_effect=drifting):
            code, document = self.sync('--yes')
            drifted = self.live_tree()
        self.assertNotEqual(code, 0)
        self.assertIn(document['status'], ('FAIL', 'INCOMPLETE'))
        self.assertIs(document['executed'], False)
        self.assertEqual(self.live_tree(), drifted)
        self.assertFalse((self.home / update.STATE_DIR).exists())
        self.assert_no_plan_left()

    def test_failure_mid_update_rolls_back_this_runs_writes(self):
        before = self.live_tree()
        calls = []
        real_replace = os.replace

        def failing(src, dst, *args, **kwargs):
            if Path(dst).is_relative_to(self.home) and update.STATE_DIR not in Path(dst).parts:
                calls.append(dst)
                if len(calls) == 2:
                    raise OSError(errno.EIO, 'injected failure', os.fspath(dst))
            return real_replace(src, dst, *args, **kwargs)

        with patch('os.replace', failing):
            code, document = self.sync('--yes')
        self.assertGreaterEqual(len(calls), 2)   # the injected failure, then rollback's own restores
        self.assertEqual((code, document['status'], document['executed'], document['recovery']),
                         (1, 'FAIL', True, 'rolled-back'))
        self.assertEqual(document['unrecovered'], [])
        self.assertEqual(self.live_tree(), before)
        self.assertTrue((Path(document['backup']) / 'backup.json').is_file())
        self.assert_no_plan_left()

    def test_symlinked_home_is_refused(self):
        link = self.tmp / 'home-link'
        os.symlink(self.home, link)
        before = tree(self.home)
        code, output = self.cli('sync', '--yes', '--source', self.source, '--home', link)
        document = json.loads(output)
        self.assertNotEqual(code, 0)
        self.assertIs(document['executed'], False)
        self.assertIn('symbolic link', document['error'])
        self.assertEqual(tree(self.home), before)


if __name__ == '__main__':
    unittest.main()
