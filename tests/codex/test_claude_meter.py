"""Context meter and file ages of the Claude statusline, rendered in disposable homes only.

The host computes ``used_percentage``. Its denominator can be the auto-compact window instead of
the model window, and the value can be null. The meter therefore labels the percentage as the
host's own, never pairs it with a window size, and shows an absent value as unknown, not zero.

The renderer reads file ages with ``stat``, whose options differ between BSD and GNU. Those tests
put a fake ``stat`` first on PATH, so both behaviors are covered on every host.

No real HOME, no network, no host session. The renderer keeps one small per-HOME cache file and
one per-session Git cache file in /tmp, and each test removes exactly the files it produced.
"""
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
STATUSLINE = ROOT / 'global-config/statusline.sh'
SKILL = ROOT / '.claude/skills/context-escalation/SKILL.md'
BASH = shutil.which('bash') or '/bin/bash'
HAVE_JQ = shutil.which('jq') is not None
ANSI = re.compile(r'\033\[[0-9;]*m')
BAR = re.compile('[█▄░]{10}')
WINDOW_SIZE = re.compile(r'\d+k\b|tokens|\bof\b')
GREEN, YELLOW, RED = '\033[38;5;71m', '\033[38;5;136m', '\033[38;5;167m'
UNKNOWN = '░' * 10 + ' host context unknown'
ABSENT = object()
# GNU stat reads -f as "file system status", so `stat -f %m FILE` prints this block and exits 1.
GNU_FILESYSTEM = """  File: "FILE"
    ID: 8a1f3c5d7e9b2046 Namelen: 255     Type: ext2/ext3
Block size: 4096       Fundamental block size: 4096
Blocks: Total: 18990873   Free: 11042312   Available: 11025928
Inodes: Total: 9633792    Free: 9017654"""
AGE = '"$(( $(date +%s) - age ))"'  # shell expression, the only correct answer of the fake stat
# Per host, the output and exit status of `stat -f %m FILE` and then of `stat -c %Y FILE`.
STAT_HOSTS = {'bsd': ((AGE, 0), ("''", 1)), 'gnu': ((shlex.quote(GNU_FILESYSTEM), 1), (AGE, 0))}


def known(bar, percent):
    return f'{bar.ljust(10, "░")} {percent}% host context used'


@unittest.skipUnless(HAVE_JQ, 'jq required (statusline parses its stdin with jq)')
class StatuslineCase(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix='claude-meter-')).resolve()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        checksum = subprocess.run(['cksum'], input=str(self.home), capture_output=True, text=True,
                                  check=True, timeout=30).stdout.split()[0]
        self.framework_cache = Path(f'/tmp/statusline-fw-cache-v2-{os.getuid()}-{checksum}')
        self.addCleanup(self.framework_cache.unlink, missing_ok=True)
        self.env = dict(os.environ, HOME=str(self.home), LC_ALL='C')

    def render_payload(self, **fields):
        # A cwd that does not exist keeps the renderer away from Git and its session cache.
        payload = {'model': {'display_name': 'M'}, 'cwd': '/nonexistent-meter-fixture', **fields}
        result = subprocess.run([BASH, str(STATUSLINE)], input=json.dumps(payload), capture_output=True,
                                encoding='utf-8', env=self.env, timeout=30)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        return result.stdout


class ContextMeter(StatuslineCase):
    def render(self, used=ABSENT, size=1_000_000, **window):
        window['context_window_size'] = size
        if used is not ABSENT:
            window['used_percentage'] = used
        return self.render_payload(context_window=window)

    def meter(self, output):
        return ANSI.sub('', output.splitlines()[0]).split(' | ')[-1]

    def test_host_percentage_is_not_paired_with_the_model_window(self):
        # 100k tokens on a 1M model reads 50% when the host measures against a 200k window.
        output = self.render(50, current_usage={'input_tokens': 100_000})
        self.assertEqual(self.meter(output), known('█████', 50))
        for size in (1_000_000, 200_000, None):
            with self.subTest(size=size):
                self.assertNotRegex(self.meter(self.render(50, size=size)), WINDOW_SIZE)

    def test_missing_or_null_percentage_is_unknown_and_zero_stays_zero(self):
        self.assertEqual(self.meter(self.render()), UNKNOWN)
        self.assertEqual(self.meter(self.render(None)), UNKNOWN)
        self.assertEqual(self.meter(self.render_payload()), UNKNOWN)
        self.assertEqual(self.meter(self.render_payload(context_window=None)), UNKNOWN)
        self.assertEqual(self.meter(self.render(0)), known('', 0))

    def test_malformed_percentage_is_unknown_and_keeps_later_fields(self):
        for value in ('50', '', 'abc', True, False, [], [50], {}, -1):
            with self.subTest(value=value):
                output = self.render_payload(context_window={'used_percentage': value},
                                             agent={'name': 'reviewer'})
                self.assertEqual(self.meter(output), UNKNOWN)
                self.assertIn('M [reviewer] |', ANSI.sub('', output))
        for window in ('text', 7, [1]):
            with self.subTest(window=window):
                output = self.render_payload(context_window=window, agent={'name': 'reviewer'})
                self.assertEqual(self.meter(output), UNKNOWN)
                self.assertIn('M [reviewer] |', ANSI.sub('', output))

    def test_tier_colors_and_bar_at_the_thresholds(self):
        cases = ((69, GREEN, '█' * 7, 69), (69.9, GREEN, '█' * 7, 69), (70, YELLOW, '█' * 7, 70),
                 (89, YELLOW, '█' * 9, 89), (90, RED, '█' * 9, 90), (45, GREEN, '████▄', 45),
                 (100, RED, '█' * 10, 100), (140, RED, '█' * 10, 100), (1e300, RED, '█' * 10, 100))
        for value, color, bar, percent in cases:
            with self.subTest(value=value):
                output = self.render(value)
                self.assertEqual(self.meter(output), known(bar, percent))
                self.assertEqual({tier for tier in (GREEN, YELLOW, RED) if tier + '█' in output}, {color})

    def test_meter_follows_a_compaction_without_keeping_the_old_value(self):
        meters = [self.meter(self.render(value)) for value in (92, None, 8)]
        self.assertEqual(meters, [known('█' * 9, 92), UNKNOWN, known('█', 8)])

    def test_last_message_is_clipped_to_the_rendered_layout(self):
        transcript = self.home / 'transcript.jsonl'
        transcript.write_text(json.dumps({'type': 'user', 'message': {'content': 'a' * 500}}) + '\n')
        for value in (50, None):
            with self.subTest(value=value):
                first, second = self.render_payload(
                    context_window={'used_percentage': value}, transcript_path=str(transcript)).splitlines()
                plain = BAR.sub('x' * 10, ANSI.sub('', first)).replace('💰', '').replace('⏱', '')
                # LC_ALL=C makes the shell count bytes on every platform.
                width = len(plain.encode())
                self.assertEqual(second, '💬 ' + 'a' * (width - 3) + '...')


class FileAges(StatuslineCase):
    """The framework cache, the Git cache and FETCH_HEAD are the three files whose age is read."""

    def setUp(self):
        super().setUp()
        self.bin = self.home / 'bin'
        self.bin.mkdir()
        self.stat_log = self.home / 'stat.log'
        self.env = {key: value for key, value in self.env.items() if not key.startswith('GIT_')}
        self.env.update(PATH=f'{self.bin}{os.pathsep}{os.environ["PATH"]}',
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1')
        marker = self.home / '.claude/.framework-version'
        marker.parent.mkdir()
        marker.write_text('version=9.9.9\n')
        os.utime(marker, (1, 1))
        self.git_cache = Path(f'/tmp/statusline-git-cache-{self.home.name}')
        self.addCleanup(self.git_cache.unlink, missing_ok=True)
        self.repo = self.home / 'repo'
        self.repo.mkdir()
        for args in (['init', '-q'], ['checkout', '-q', '-b', 'live-branch'],
                     ['-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q',
                      '--allow-empty', '-m', 'base'],
                     ['branch', 'base'], ['branch', '-q', '--set-upstream-to=base']):
            subprocess.run(['git', *args], cwd=self.repo, env=self.env, capture_output=True,
                           check=True, timeout=30)
        (self.repo / '.git/FETCH_HEAD').write_text('')

    def install_stat(self, bsd_form, gnu_form, ages=(0, 0, 0)):
        framework, git, fetch = ages
        self.stat_log.unlink(missing_ok=True)
        shim = self.bin / 'stat'
        shim.write_text(f"""#!/bin/sh
case "$3" in
    {self.framework_cache}) name=framework age={framework} ;;
    {self.git_cache}) name=git age={git} ;;
    */.git/FETCH_HEAD) name=fetch age={fetch} ;;
    *) name=unexpected age=0 ;;
esac
echo "$name" >> {shlex.quote(str(self.stat_log))}
case "$1 $2" in
    '-f %m') printf '%s\\n' {bsd_form[0]}; status={bsd_form[1]} ;;
    '-c %Y') printf '%s\\n' {gnu_form[0]}; status={gnu_form[1]} ;;
    *) status=2 ;;
esac
[ "$status" -eq 0 ] || echo 'stat: fake failure' >&2
exit "$status"
""")
        shim.chmod(0o755)

    def render_ages(self):
        """Render over primed caches. Returns the first line and the files whose age was read."""
        self.framework_cache.write_text('cached-build\n?\n')
        self.git_cache.write_text('cached-branch\n(cached)\n')
        output = self.render_payload(cwd=str(self.repo), session_id=self.home.name)
        return ANSI.sub('', output.splitlines()[0]), set(self.stat_log.read_text().split())

    def assert_all_ages_unknown(self):
        line, reads = self.render_ages()
        self.assertEqual(reads, {'framework', 'git', 'fetch'})
        self.assertIn('⚙9.9.9 ?', line)
        # No age is invented for the last fetch.
        self.assertIn('live-branch (0 files uncommitted, synced)', line)

    def test_fresh_caches_are_reused(self):
        for host, forms in STAT_HOSTS.items():
            with self.subTest(host=host):
                self.install_stat(*forms, ages=(30, 0, 0))
                line, reads = self.render_ages()
                self.assertEqual(reads, {'framework', 'git'})
                self.assertIn('⚙cached-build ?', line)
                self.assertIn('cached-branch (cached)', line)

    def test_old_caches_are_rebuilt_and_the_fetch_age_is_shown(self):
        for host, forms in STAT_HOSTS.items():
            for fetch_age, shown in ((0, '<1m'), (330, '5m'), (9000, '2h'), (200_000, '2d')):
                with self.subTest(host=host, fetch_age=fetch_age):
                    self.install_stat(*forms, ages=(90, 30, fetch_age))
                    line, reads = self.render_ages()
                    self.assertEqual(reads, {'framework', 'git', 'fetch'})
                    self.assertIn('⚙9.9.9 ?', line)
                    self.assertIn(f'live-branch (0 files uncommitted, synced {shown} ago)', line)

    def test_failed_stat_is_unknown_even_when_it_printed_a_number(self):
        for name, output in (('silent', "''"), ('filesystem', shlex.quote(GNU_FILESYSTEM)), ('number', AGE)):
            with self.subTest(output=name):
                self.install_stat((output, 1), (output, 1))
                self.assert_all_ages_unknown()

    def test_malformed_success_is_unknown_and_never_evaluated(self):
        touched = self.home / 'evaluated'
        for value in ('', '08', '-5', '1e3', '1.5', '12 34', '1\n2', 'HOME', '9' * 20, GNU_FILESYSTEM,
                      f'x[$(touch {touched})]'):
            with self.subTest(value=value):
                self.install_stat((shlex.quote(value), 0), (shlex.quote(value), 0))
                self.assert_all_ages_unknown()
                self.assertFalse(touched.exists())

    def test_malformed_first_form_still_tries_the_second(self):
        # GNU stat exits 0 here when the working directory holds a file named "%m".
        self.install_stat((shlex.quote(GNU_FILESYSTEM), 0), (AGE, 0), ages=(90, 30, 9000))
        self.assertIn('synced 2h ago', self.render_ages()[0])


class CompactionGuidance(unittest.TestCase):
    def test_skill_names_the_host_or_user_as_the_compaction_trigger(self):
        text = SKILL.read_text(encoding='utf-8')
        self.assertNotIn("that's the PreCompact hook's job", text)
        self.assertIn('The host starts automatic compaction and the user starts `/compact`.', text)
        self.assertIn('The PreCompact hook runs before either one and is not the trigger.', text)
        self.assertNotIn('the statusline shows token use', text)


if __name__ == '__main__':
    unittest.main()
