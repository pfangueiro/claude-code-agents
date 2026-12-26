#!/usr/bin/env python3
"""Lock behavior of install.sh --update and --upgrade.

Runs the real install.sh in a disposable HOME with launchctl stubbed. A jq stub acts as a
gate inside the locked section, so contention, takeover and signal cases are deterministic.
"""

import os
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
INSTALL = REPO / 'install.sh'
MODES = ('--update', '--upgrade')
HELD = 75
WAIT_SECONDS = 60


def write_executable(path: Path, body: str) -> None:
    path.write_text('#!/bin/bash\n' + body)
    path.chmod(0o755)


def tree(root: Path) -> dict[str, tuple]:
    """Type, link target and bytes of every entry, without following links."""
    found = {}
    for path in sorted(root.rglob('*')):
        rel = str(path.relative_to(root))
        if path.is_symlink():
            found[rel] = ('link', os.readlink(path))
        elif path.is_file():
            found[rel] = ('file', path.read_bytes())
        else:
            found[rel] = ('dir',)
    return found


def finished_pid() -> int:
    process = subprocess.Popen(['true'])
    process.wait()
    return process.pid


class InstallerLock(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='installer-lock-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bin = self.root / 'bin'
        self.bin.mkdir()
        write_executable(self.bin / 'launchctl', 'exit 0\n')
        self.fresh_home()

    def fresh_home(self):
        self.home = Path(tempfile.mkdtemp(prefix='home ', dir=self.root))
        self.claude = self.home / '.claude'
        self.claude.mkdir()
        self.lock = self.claude / '.install.lock.d'
        self.version = self.claude / '.framework-version'

    def start(self, mode: str) -> subprocess.Popen:
        env = {**os.environ, 'HOME': str(self.home), 'PATH': f'{self.bin}:{os.environ["PATH"]}'}
        env.pop('CLAUDE_UPGRADE_ASSUME_YES', None)
        # A new session has no controlling terminal, so --upgrade can never prompt.
        process = subprocess.Popen(['/bin/bash', str(INSTALL), mode], cwd=REPO, env=env, text=True,
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, start_new_session=True)
        self.addCleanup(self.stop, process)
        return process

    @staticmethod
    def stop(process: subprocess.Popen) -> None:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        process.stdout.close()
        process.stderr.close()

    def finish(self, process: subprocess.Popen) -> tuple[int, str, str]:
        out, err = process.communicate(timeout=180)
        return process.returncode, out, err

    def run_mode(self, mode: str) -> tuple[int, str, str]:
        return self.finish(self.start(mode))

    def gate_jq(self) -> None:
        """Make jq, which runs only under the lock, wait until open_gate()."""
        real = shutil.which('jq')
        self.assertIsNotNone(real, 'jq is required for this test')
        self.entered, self.opened = self.root / 'entered', self.root / 'opened'
        for path in (self.entered, self.opened):
            path.unlink(missing_ok=True)
        write_executable(self.bin / 'jq', f': > "{self.entered}"\n'
                         f'while [ ! -e "{self.opened}" ]; do sleep 0.05; done\nexec "{real}" "$@"\n')
        self.addCleanup(self.open_gate)

    def open_gate(self) -> None:
        if self.root.exists():
            self.opened.touch()

    def wait_until(self, condition, what: str) -> None:
        deadline = time.monotonic() + WAIT_SECONDS
        while not condition():
            self.assertLess(time.monotonic(), deadline, f'timed out waiting for {what}')
            time.sleep(0.02)

    def start_gated(self, mode: str) -> subprocess.Popen:
        self.gate_jq()
        process = self.start(mode)
        self.wait_until(self.entered.exists, 'the locked section')
        return process

    def test_completed_run_exits_zero_and_releases_the_lock(self):
        for mode in MODES:
            with self.subTest(mode):
                self.fresh_home()
                code, _, err = self.run_mode(mode)
                self.assertEqual(code, 0, err)
                self.assertTrue(self.version.is_file())
                self.assertFalse(os.path.lexists(self.lock))

    def test_live_owner_is_reported_and_nothing_changes(self):
        for mode in MODES:
            with self.subTest(mode):
                self.fresh_home()
                self.lock.mkdir()
                (self.lock / 'pid').write_text(f'{os.getpid()}\n')
                before = tree(self.home)
                code, _, err = self.run_mode(mode)
                self.assertEqual(code, HELD, err)
                self.assertIn(f'pid {os.getpid()}', err)
                self.assertIn('Nothing was updated', err)
                self.assertEqual(tree(self.home), before)

    def test_unconfirmed_owner_is_refused_and_never_removed(self):
        def with_pid(content: str):
            def build():
                self.lock.mkdir()
                (self.lock / 'pid').write_text(content)
            return build

        def pid_link():
            self.lock.mkdir()
            (self.lock / 'pid').symlink_to(self.root / 'absent')

        def lock_link():
            target = self.home / 'elsewhere'
            target.mkdir()
            (target / 'keep').write_text('mine')
            self.lock.symlink_to(target)

        cases = {
            'missing pid': self.lock_directory, 'empty': with_pid(''), 'finished': with_pid(f'{finished_pid()}\n'),
            'zero': with_pid('0\n'), 'negative': with_pid('-1\n'), 'text': with_pid('abc\n'),
            'two pids': with_pid(f'{os.getpid()}\n{os.getpid()}\n'), 'pid link': pid_link,
            'lock link': lock_link, 'dangling lock link': lambda: self.lock.symlink_to(self.root / 'absent'),
            'lock file': lambda: self.lock.write_text('x'),
        }
        for name, build in cases.items():
            for mode in MODES:
                with self.subTest(name, mode=mode):
                    self.fresh_home()
                    build()
                    before = tree(self.home)
                    code, _, err = self.run_mode(mode)
                    self.assertEqual(code, HELD, err)
                    self.assertIn('could not be confirmed', err)
                    self.assertIn('INSTALL.md', err)
                    self.assertEqual(tree(self.home), before)

    def lock_directory(self):
        self.lock.mkdir()

    def test_acquisition_failure_exits_one(self):
        for mode in MODES:
            with self.subTest(mode):
                self.fresh_home()
                self.claude.rmdir()
                self.claude.write_text('not a directory')
                code, _, err = self.run_mode(mode)
                self.assertEqual(code, 1, err)
                self.assertIn('could not create the installer lock', err)
                self.assertEqual(self.claude.read_text(), 'not a directory')

    @unittest.skipIf(os.geteuid() == 0, 'root ignores directory permissions')
    def test_unwritable_owner_record_exits_one_and_leaves_no_lock(self):
        write_executable(self.bin / 'mkdir', 'case "${!#}" in *.install.lock.d) exec /bin/mkdir -m 555 "$@" ;; esac\n'
                         'exec /bin/mkdir "$@"\n')
        for mode in MODES:
            with self.subTest(mode):
                self.fresh_home()
                code, _, err = self.run_mode(mode)
                self.assertEqual(code, 1, err)
                self.assertIn('could not record the owner', err)
                self.assertFalse(os.path.lexists(self.lock))
                self.assertFalse(self.version.exists())

    def test_simultaneous_runs_have_exactly_one_winner(self):
        self.gate_jq()
        runs = [self.start(mode) for mode in MODES * 3]
        self.wait_until(lambda: sum(run.poll() is None for run in runs) <= 1, 'the losing runs')
        waiting = [run for run in runs if run.poll() is None]
        self.assertEqual(len(waiting), 1)
        self.assertEqual((self.lock / 'pid').read_text(), f'{waiting[0].pid}\n')
        self.open_gate()
        codes = sorted(self.finish(run)[0] for run in runs)
        self.assertEqual(codes, [0] + [HELD] * (len(runs) - 1))
        self.assertFalse(os.path.lexists(self.lock))

    def test_signal_stops_the_run_before_the_lock_is_released(self):
        for mode in MODES:
            for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                with self.subTest(mode, signal=number.name):
                    self.fresh_home()
                    process = self.start_gated(mode)
                    os.kill(process.pid, number)
                    time.sleep(0.2)
                    self.assertTrue(self.lock.is_dir(), 'released while a child was still running')
                    self.open_gate()
                    code, _, err = self.finish(process)
                    self.assertEqual(code, 128 + number, err)
                    self.assertFalse(self.version.exists(), 'kept updating after the signal')
                    self.assertFalse(os.path.lexists(self.lock))

    def test_lock_taken_over_during_a_run_is_left_in_place(self):
        for mode in MODES:
            with self.subTest(mode):
                self.fresh_home()
                process = self.start_gated(mode)
                (self.lock / 'pid').write_text('1\n')
                self.open_gate()
                code, _, err = self.finish(process)
                self.assertEqual(code, 0, err)
                self.assertEqual((self.lock / 'pid').read_text(), '1\n')
                self.assertIn('left in place', err)


if __name__ == '__main__':
    unittest.main()
