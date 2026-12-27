"""Context meter of the Claude statusline, rendered in disposable homes only.

The host computes ``used_percentage``. Its denominator can be the auto-compact window instead of
the model window, and the value can be null. The meter therefore labels the percentage as the
host's own, never pairs it with a window size, and shows an absent value as unknown, not zero.

No real HOME, no network, no host session. The renderer keeps one small per-HOME cache file in
/tmp, and each test removes exactly the file its own disposable HOME produced.
"""
import json
import os
from pathlib import Path
import re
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


def known(bar, percent):
    return f'{bar.ljust(10, "░")} {percent}% host context used'


@unittest.skipUnless(HAVE_JQ, 'jq required (statusline parses its stdin with jq)')
class ContextMeter(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix='claude-meter-')).resolve()
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        checksum = subprocess.run(['cksum'], input=str(self.home), capture_output=True, text=True,
                                  check=True, timeout=30).stdout.split()[0]
        cache = Path(f'/tmp/statusline-fw-cache-v2-{os.getuid()}-{checksum}')
        self.addCleanup(cache.unlink, missing_ok=True)

    def render_payload(self, **fields):
        # A cwd that does not exist keeps the renderer away from Git and its session cache.
        payload = {'model': {'display_name': 'M'}, 'cwd': '/nonexistent-meter-fixture', **fields}
        result = subprocess.run([BASH, str(STATUSLINE)], input=json.dumps(payload), capture_output=True,
                                encoding='utf-8', env=dict(os.environ, HOME=str(self.home), LC_ALL='C'),
                                timeout=30)
        self.assertEqual((result.returncode, result.stderr), (0, ''))
        return result.stdout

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


class CompactionGuidance(unittest.TestCase):
    def test_skill_names_the_host_or_user_as_the_compaction_trigger(self):
        text = SKILL.read_text(encoding='utf-8')
        self.assertNotIn("that's the PreCompact hook's job", text)
        self.assertIn('The host starts automatic compaction and the user starts `/compact`.', text)
        self.assertIn('The PreCompact hook runs before either one and is not the trigger.', text)
        self.assertNotIn('the statusline shows token use', text)


if __name__ == '__main__':
    unittest.main()
