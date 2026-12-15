"""Opt-in Qwen Code status-line mode of codex/statusline.py (`--qwen`).

The payload fixture is the allowlisted shape captured from Qwen Code 0.30.2 against a
disposable home. Manifests and homes are disposable fixtures; no real home is read or written,
and no Git, network or Qwen configuration is used."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'codex/statusline.py'
SHA = '0123456789abcdef0123456789abcdef01234567'
BUILD = '⚙3.2.0 (0123456)'
FIXTURE = {
    'model': {'display_name': 'local-fixture'},
    'context_window': {'context_window_size': 0, 'used_percentage': 0,
                       'remaining_percentage': 100, 'current_usage': 0},
    'git': {'branch': 'example'},
}
FIXTURE_LINE = f'{BUILD} | local-fixture | 100% left | 0 tokens | example'

_spec = importlib.util.spec_from_file_location('sdlc_statusline_for_qwen', SCRIPT)
statusline = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(statusline)


def payload(**context):
    data = json.loads(json.dumps(FIXTURE))
    data['context_window'].update(context)
    return data


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()}


class QwenBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='qwen-statusline-')
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.manifest = self.base / 'manifest.json'
        self.write_manifest()
        # Qwen mode never runs Git or any other subprocess.
        for target in ('query_branch', 'git_branch'):
            patcher = patch.object(statusline, target, side_effect=AssertionError(target))
            patcher.start()
            self.addCleanup(patcher.stop)
        run = patch.object(statusline.subprocess, 'run', side_effect=AssertionError('subprocess'))
        run.start()
        self.addCleanup(run.stop)

    def write_manifest(self, **fields):
        fields = {'version': 1, 'files': {}, 'source_sha': SHA, 'framework_version': '3.2.0',
                  'framework_ahead': 0, **fields}
        self.manifest.write_text(json.dumps(fields))

    def render(self, data):
        return statusline.render_qwen(data, manifest=self.manifest)


class RenderTests(QwenBase):
    def test_captured_fixture_renders_reported_fields_and_zero(self):
        self.assertEqual(self.render(FIXTURE), FIXTURE_LINE)

    def test_numbers_are_formatted_like_the_codex_items(self):
        self.assertEqual(self.render(payload(remaining_percentage=72.4, current_usage=123456)),
                         f'{BUILD} | local-fixture | 72% left | 123.5K tokens | example')
        self.assertEqual(self.render(payload(remaining_percentage=0, current_usage=2_500_000)),
                         f'{BUILD} | local-fixture | 0% left | 2.5M tokens | example')

    def test_absent_fields_are_omitted_not_invented(self):
        self.assertEqual(self.render({}), BUILD)
        self.assertEqual(self.render({'model': {'display_name': 'm'}}), f'{BUILD} | m')
        # Only remaining_percentage is shown; it is never derived from used_percentage.
        data = payload(used_percentage=30)
        del data['context_window']['remaining_percentage']
        self.assertEqual(self.render(data), f'{BUILD} | local-fixture | 0 tokens | example')

    def test_invalid_numbers_stay_unknown(self):
        for bad in (True, False, None, '50', -1, float('nan'), float('inf'), 10 ** 400, [], {}):
            with self.subTest(bad=bad):
                self.assertEqual(self.render(payload(remaining_percentage=bad, current_usage=bad)),
                                 f'{BUILD} | local-fixture | example')
        # A percentage above 100 is out of range even though it is a valid token count.
        self.assertEqual(self.render(payload(remaining_percentage=100.5, current_usage=100.5)),
                         f'{BUILD} | local-fixture | 100 tokens | example')

    def test_wrong_container_types_render_only_the_build(self):
        for data in ({'model': 'm', 'context_window': [], 'git': 'main'},
                     {'model': {'display_name': 5}, 'context_window': {'current_usage': '1'},
                      'git': {'branch': ['main']}},
                     None, [], 'text', 42):
            with self.subTest(data=data):
                self.assertEqual(self.render(data), BUILD)

    def test_untrusted_text_is_sanitized_bounded_and_encodable(self):
        hostile = 'a\x1b]0;title\x07b\x1b[31mc\u202e\n\r\u2028\ud800' + 'x' * 10000
        data = {'model': {'display_name': hostile}, 'git': {'branch': '\x1b[2J\x00feat'}}
        line = self.render(data)
        build, model, branch = line.split(' | ')
        self.assertEqual(build, BUILD)
        self.assertTrue(model.startswith('a]0;titleb[31mcx'))
        self.assertEqual(len(model), statusline.TEXT_LIMIT)
        self.assertEqual(branch, '[2Jfeat')
        self.assertFalse(any(ord(ch) < 32 or ord(ch) == 127 or 0xD800 <= ord(ch) <= 0xDFFF
                             or ch in '\u202e\u2028' for ch in line))
        line.encode('utf-8')  # Strict: no lone surrogate survives.
        self.assertEqual(self.render({'model': {'display_name': '\x1b\n\u202e '}}), BUILD)


class PayloadTests(unittest.TestCase):
    def test_one_object_is_accepted(self):
        self.assertEqual(statusline.qwen_payload(json.dumps(FIXTURE).encode()), FIXTURE)

    def test_bad_input_becomes_empty(self):
        limit = statusline.QWEN_INPUT_LIMIT
        oversized = json.dumps({'model': {'display_name': 'x' * limit}}).encode()
        for data in (b'', b'{bad', b'\xff\xfe', b'[]', b'"text"', b'null', b'[' * 60000,
                     b'{"a":' * 20000 + b'1' + b'}' * 20000, b'1' * 5000, oversized):
            with self.subTest(data=data[:24]):
                self.assertEqual(statusline.qwen_payload(data), {})


class ManifestTests(QwenBase):
    def test_build_label_variants(self):
        self.write_manifest(framework_ahead=4)
        self.assertEqual(self.render({}), '⚙3.2.0+4 (0123456)')
        self.write_manifest(framework_ahead=None)
        self.assertEqual(self.render({}), '⚙3.2.0+? (0123456)')

    def test_unknown_manifest_cases(self):
        self.manifest.unlink()
        self.assertEqual(self.render(FIXTURE), FIXTURE_LINE.replace(BUILD, '⚙unknown'))
        for raw in ('{bad', '[]', json.dumps({'version': 2, 'source_sha': SHA, 'framework_version': '3.2.0'})):
            with self.subTest(raw=raw):
                self.manifest.write_text(raw)
                self.assertEqual(self.render({}), '⚙unknown')

    def test_oversized_manifest_is_unknown(self):
        self.write_manifest()
        with patch.object(statusline, 'MANIFEST_LIMIT', 16):
            self.assertEqual(self.render({}), '⚙unknown')

    def test_symlinked_manifest_is_not_followed(self):
        other = self.base / 'other.json'
        self.manifest.rename(other)
        self.manifest.symlink_to(other)
        self.assertEqual(self.render({}), '⚙unknown')

    def test_default_manifest_is_the_user_install_not_a_sibling(self):
        home = self.base / 'home'
        with patch.dict(os.environ, {'HOME': str(home)}):
            self.assertEqual(statusline.user_manifest(), home / '.codex/framework/manifest.json')
            self.assertEqual(statusline.render_qwen(FIXTURE), FIXTURE_LINE.replace(BUILD, '⚙unknown'))
            (home / '.codex/framework').mkdir(parents=True)
            (home / '.codex/framework/manifest.json').write_text(self.manifest.read_text())
            self.assertEqual(statusline.render_qwen(FIXTURE), FIXTURE_LINE)
            self.assertNotEqual(statusline.user_manifest(), statusline.MANIFEST)
        with patch.dict(os.environ, {'HOME': 'relative-home'}):
            self.assertIsNone(statusline.user_manifest())
            self.assertEqual(statusline.render_qwen({}), '⚙unknown')


class CommandLineTests(unittest.TestCase):
    """The real script as Qwen would run it: fixed absolute interpreter, -I -B, unrelated cwd."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='qwen-statusline-cli-')
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.home, self.cwd, planted = base / 'home', base / 'project', base / 'planted'
        for directory in (self.home / '.codex/framework', self.cwd, planted):
            directory.mkdir(parents=True)
        (self.home / '.codex/framework/manifest.json').write_text(json.dumps(
            {'version': 1, 'files': {}, 'source_sha': SHA, 'framework_version': '3.2.0', 'framework_ahead': 0}))
        # A project-planted stdlib shadow must never be imported.
        for directory in (self.cwd, planted):
            (directory / 'json.py').write_text('raise SystemExit("planted module imported")\n')
        self.env = {'HOME': str(self.home), 'PATH': os.defpath, 'PYTHONPATH': str(planted), 'LC_ALL': 'C'}
        self.base = base

    def run_script(self, data: bytes, *args):
        return subprocess.run([sys.executable, '-I', '-B', str(SCRIPT), *args], input=data,
                              capture_output=True, cwd=self.cwd, env=self.env, timeout=30, check=False)

    def test_one_shot_stdin_to_one_line(self):
        before = snapshot(self.base)
        result = self.run_script(json.dumps(FIXTURE).encode(), '--qwen')
        self.assertEqual((result.returncode, result.stderr), (0, b''))
        self.assertEqual(result.stdout.decode('utf-8'), FIXTURE_LINE + '\n')
        self.assertEqual(snapshot(self.base), before)

    def test_bad_input_degrades_to_the_build(self):
        for data in (b'', b'{bad', b'\xff', b'[' * 100000, b' ' * (statusline.QWEN_INPUT_LIMIT + 10)):
            with self.subTest(data=data[:16]):
                result = self.run_script(data, '--qwen')
                self.assertEqual((result.returncode, result.stdout), (0, (BUILD + '\n').encode()))

    def test_missing_user_manifest_is_unknown(self):
        (self.home / '.codex/framework/manifest.json').unlink()
        result = self.run_script(json.dumps(FIXTURE).encode(), '--qwen')
        self.assertEqual(result.stdout.decode('utf-8'), FIXTURE_LINE.replace(BUILD, '⚙unknown') + '\n')

    def test_default_invocation_still_speaks_codex_mcp(self):
        request = json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {}}).encode()
        result = self.run_script(request + b'\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        reply = json.loads(result.stdout)
        self.assertEqual(reply['result']['serverInfo']['name'], statusline.SERVER)


if __name__ == '__main__':
    unittest.main()
