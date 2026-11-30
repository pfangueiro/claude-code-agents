"""Optional REA 7.0.0 integration: pin, Node range, archive handling, preservation and export.

Offline only: synthetic archives in private temporary directories. The real npm archive is
never fetched, extracted or executed; node, npm and plugin clients are never run (fake
executables on PATH would record any call). Codex installs go only into disposable homes.
"""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import os
import posixpath
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'codex'))
import framework as f  # noqa: E402

HELPER = ROOT / '.claude/skills/deep-read/scripts/rea_compat.py'
REFERENCE = ROOT / '.claude/skills/deep-read/references/rea.md'
EXPECTED_PIN = 'sha512-aIQx6EVG94lYF0B6CR9LZY0Su+rfhekljIgEdCrAvB/YwIeL9heJYgDDXvKn/2XIbuggNLAs512JmWmAodGMng=='
GUIDANCE = ('.claude/skills/deep-read/SKILL.md', '.claude/skills/investigate/SKILL.md',
            'codex/overrides/deep-read.md', 'codex/overrides/investigate.md')
DOCS = (*GUIDANCE, '.claude/skills/deep-read/references/rea.md', 'README.md', 'INSTALL.md',
        'codex/FEATURES.md')
CODEX_DEEP = '.agents/skills/sdlc-deep-read'
CODEX_INV = '.agents/skills/sdlc-investigate'
LINK = re.compile(r'\]\(([^)\s]+)\)')


def load_helper():
    previous = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location('rea_compat_under_test', HELPER)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = previous
    return module


rea = load_helper()


def sri(data: bytes) -> str:
    return 'sha512-' + base64.b64encode(hashlib.sha512(data).digest()).decode()


def tree(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): p.read_bytes()
            for p in sorted(root.rglob('*')) if p.is_file() and not p.is_symlink()}


def relative_links(text: str) -> list[str]:
    links = []
    for target in LINK.findall(text):
        target = target.split('#', 1)[0]
        if target and not re.match(r'[a-z]+:', target) and '<' not in target:
            links.append(target)
    return links


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix='rea-')).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.home, self.work, self.bin = (self.root / n for n in ('home', 'work', 'bin'))
        for d in (self.home, self.work, self.bin):
            d.mkdir()
        self.marker = self.root / 'executed.log'
        for name in ('node', 'npm', 'npx', 'claude', 'codex', 'tar', 'git'):
            script = self.bin / name
            script.write_text(f'#!/bin/sh\necho "$0" >> {shlex.quote(str(self.marker))}\nexit 0\n')
            script.chmod(0o755)
        owner = {'.claude/settings.json': b'{"owner": true}\n', '.claude.json': b'{}\n',
                 '.codex/config.toml': b'model = "owner-choice"\n', '.codex/auth.json': b'{}\n',
                 '.config/sdlc/model-policy.json': b'{"active": false}\n'}
        for rel, data in owner.items():
            (self.home / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.home / rel).write_bytes(data)

    def archive(self, data: bytes, name='rea-agents-7.0.0.tgz') -> Path:
        folder = Path(tempfile.mkdtemp(dir=self.work))
        path = folder / name
        path.write_bytes(data)
        return path

    def run_helper(self, *args, helper: Path = HELPER):
        before = (tree(self.home), tree(self.work))
        proc = subprocess.run([sys.executable, '-I', str(helper), *args], cwd=self.work,
                              env={'PATH': str(self.bin), 'HOME': str(self.home), 'LC_ALL': 'C'},
                              capture_output=True, text=True, timeout=60)
        self.assertEqual((tree(self.home), tree(self.work)), before, 'helper changed files')
        self.assertFalse(self.marker.exists(), 'helper executed an external program')
        return proc

    def run_json(self, *args):
        proc = self.run_helper(*args, '--json')
        return proc.returncode, json.loads(proc.stdout)


class PinSingleSource(unittest.TestCase):
    def test_pin_value_and_shape(self):
        self.assertEqual(rea.INTEGRITY, EXPECTED_PIN)
        self.assertEqual(len(base64.b64decode(rea.INTEGRITY.removeprefix('sha512-'), validate=True)), 64)
        self.assertEqual((rea.PACKAGE, rea.VERSION, rea.UPSTREAM_TAG), ('rea-agents', '7.0.0', 'rea-agents-7.0.0'))
        self.assertRegex(rea.UPSTREAM_COMMIT, r'\A[0-9a-f]{40}\Z')
        self.assertEqual(rea.TARBALL_URL, 'https://registry.npmjs.org/rea-agents/-/rea-agents-7.0.0.tgz')

    def test_docs_show_the_code_pin_and_no_other(self):
        reference = REFERENCE.read_text()
        for value in (rea.INTEGRITY, rea.UPSTREAM_COMMIT, rea.UPSTREAM_TAG, rea.TARBALL_URL, rea.NPM_PAGE):
            self.assertIn(value, reference)
        self.assertIn(rea.NODE_RANGE.replace('|', '\\|'), reference)
        for rel in DOCS:
            text = (ROOT / rel).read_text()
            with self.subTest(rel=rel):
                for token in re.findall(r'sha512-[A-Za-z0-9+/=]+', text):
                    self.assertEqual(token, rea.INTEGRITY)
                for version in re.findall(r'rea-agents@([0-9A-Za-z.\-]+)', text):
                    self.assertEqual(version, rea.VERSION)

    def test_reference_uses_native_plugin_id_and_registration_checks(self):
        reference = REFERENCE.read_text()
        for text in ('rea@rea', 'codex plugin add rea@rea', 'claude plugin install rea@rea',
                     'codex mcp get rea --json', 'claude mcp get rea', 'rea doctor --client',
                     'git -C', 'rev-parse HEAD', 'remote get-url origin', 'status --porcelain',
                     '.claude-plugin/marketplace.json', '.agents/plugins/marketplace.json',
                     f'https://github.com/morluto/rea/blob/{rea.UPSTREAM_COMMIT}/docs/getting-started/'
                     'installation.md#agent-plugins-and-marketplaces'):
            self.assertIn(text, reference)
        self.assertNotIn('install the `rea-agents` plugin', reference)
        self.assertNotIn('The owner runs these', reference)
        marketplace = reference.index('codex plugin marketplace add "$REA_SRC"')
        self.assertLess(marketplace, reference.index('codex plugin add rea@rea'))
        flat = ' '.join(reference.split())
        self.assertIn("see only the registrations and skill locations that REA's setup manages", flat)
        self.assertIn('must not trigger a second registration', flat)
        self.assertNotIn('look only at the native plugin', flat)

    def test_no_floating_install_or_private_content(self):
        for rel in (*GUIDANCE, '.claude/skills/deep-read/references/rea.md'):
            text = (ROOT / rel).read_text()
            with self.subTest(rel=rel):
                for bad in ('@latest', 'npx ', '/Users/', '/home/', 'pfang', '| sh', '| bash'):
                    self.assertNotIn(bad, text)


class NodeRange(unittest.TestCase):
    SUPPORTED = ('22.23.4', 'v22.23.4', 'v22.99.0', '24.22.1', 'v24.30.2', '26.12.1', 'v26.13.0',
                 '27.0.0', 'v30.1.2', 'v24.22.1\n')
    UNSUPPORTED = ('22.23.3', '22.0.0', '21.99.99', '20.18.0', '23.99.99', '23.0.0', '24.22.0',
                   '25.9.9', '25.99.99', '26.12.0', '26.0.0')
    INVALID = ('24.22.1-rc.1', 'v26.12.1-nightly', '24.22.1+build', 'v24.22', '24', '', 'node',
               '024.22.1', 'v24.022.1', '٢٤.22.1', 'V24.22.1')

    def test_boundaries(self):
        for value in self.SUPPORTED:
            self.assertEqual(rea.check_node(value)['status'], 'supported', value)
        for value in self.UNSUPPORTED:
            self.assertEqual(rea.check_node(value)['status'], 'unsupported', value)
        for value in self.INVALID:
            self.assertEqual(rea.check_node(value)['status'], 'invalid', value)
        self.assertEqual(rea.check_node(None)['status'], 'not_checked')

    def test_oversized_input_is_invalid_not_an_error(self):
        for value in ('9' * 5000 + '.0.0', 'v24.22.' + '1' * 5000):
            self.assertEqual(rea.check_node(value)['status'], 'invalid')

    def test_each_component_bounded_at_npm_maximum(self):
        top = rea.MAX_SEMVER_COMPONENT
        self.assertEqual(top, 2**53 - 1)
        for value in (f'{top}.0.0', f'26.{top}.0', f'26.12.{top}', f'v{top}.{top}.{top}'):
            self.assertEqual(rea.check_node(value)['status'], 'supported', value)
        for value in (f'{top + 1}.0.0', f'26.{top + 1}.0', f'26.12.{top + 1}', '9' * 200 + '.0.0'):
            self.assertEqual(rea.check_node(value)['status'], 'invalid', value)


class ArchiveHandling(Sandbox):
    def test_streamed_match_and_default_pin_mismatch(self):
        data = os.urandom(3 * rea.CHUNK_BYTES + 7)
        path = self.archive(data)
        matched = rea.verify_archive(str(path), expected=sri(data))
        self.assertEqual((matched['status'], matched['bytes']), ('verified', len(data)))
        self.assertEqual(rea.verify_archive(str(path))['status'], 'mismatch')

    def test_corrupted_and_truncated(self):
        data = b'synthetic archive bytes' * 100
        expected = sri(data)
        flipped = bytearray(data)
        flipped[10] ^= 1
        for bad in (bytes(flipped), data[:-1]):
            self.assertEqual(rea.verify_archive(str(self.archive(bad)), expected=expected)['status'], 'mismatch')

    def test_missing_and_nonregular_inputs(self):
        good = self.archive(b'x')
        link = good.parent / 'link.tgz'
        link.symlink_to(good)
        self.assertEqual(rea.verify_archive(str(self.work / 'absent.tgz'))['status'], 'missing')
        self.assertEqual(rea.verify_archive(str(self.work))['status'], 'not_regular')
        self.assertEqual(rea.verify_archive(str(link))['status'], 'not_regular')
        if os.path.exists('/dev/null'):
            self.assertEqual(rea.verify_archive('/dev/null')['status'], 'not_regular')


class CliContract(Sandbox):
    def test_no_input_is_incomplete_and_never_claims_readiness(self):
        code, report = self.run_json()
        self.assertEqual((code, report['result']), (2, 'INCOMPLETE'))
        self.assertEqual((report['archive']['status'], report['node']['status']), ('not_checked', 'not_checked'))
        self.assertIn('installed contents equal the verified archive', report['not_established'])
        self.assertIn('plugin installed', report['not_established'])
        self.assertEqual(report['pin'], rea.pin())

    def test_scope_and_missing_inputs_stay_explicit(self):
        code, report = self.run_json('--node-version', 'v24.22.1')
        self.assertEqual((code, report['result'], report['archive']['status']), (2, 'INCOMPLETE', 'not_checked'))
        code, report = self.run_json('--scope', 'node', '--node-version', 'v24.22.1')
        self.assertEqual((code, report['result'], report['archive']['status']), (0, 'PASS', 'not_in_scope'))
        self.assertTrue(report['not_established'])
        code, report = self.run_json('--scope', 'node', '--node-version', 'v25.1.0')
        self.assertEqual((code, report['result']), (1, 'FAIL'))
        code, report = self.run_json('--scope', 'node', '--node-version', 'v24.22.1-rc.1')
        self.assertEqual((code, report['result']), (2, 'INCOMPLETE'))

    def test_oversized_or_out_of_range_node_version_is_incomplete(self):
        for value in ('9' * 5000 + '.0.0', '9007199254740992.0.0', '9007199254740993.0.0', '9' * 200 + '.0.0'):
            code, report = self.run_json('--scope', 'node', '--node-version', value)
            self.assertEqual((code, report['result'], report['node']['status']), (2, 'INCOMPLETE', 'invalid'))

    def test_pin_refuses_check_inputs(self):
        path = self.archive(b'not the real package')
        for extra in (('--archive', str(path)), ('--node-version', 'v24.22.1'), ('--scope', 'node')):
            proc = self.run_helper('--pin', *extra, '--json')
            self.assertEqual((proc.returncode, proc.stdout), (2, ''), extra)
            self.assertIn('--pin', proc.stderr)

    def test_input_outside_scope_is_a_usage_error(self):
        proc = self.run_helper('--scope', 'node', '--archive', 'x.tgz', '--json')
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(proc.stdout, '')
        self.assertIn('outside', proc.stderr)

    def test_archive_paths(self):
        data = b'not the real package'
        path = self.archive(data)
        code, report = self.run_json('--archive', str(path), '--node-version', 'v26.12.1')
        self.assertEqual((code, report['result'], report['archive']['status']), (1, 'FAIL', 'mismatch'))
        self.assertEqual(report['archive']['observed_integrity'], sri(data))
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), [path.name], 'archive was unpacked')
        self.assertNotIn(str(path), json.dumps(report), 'report leaks a local path')
        code, report = self.run_json('--archive', str(self.work / 'absent.tgz'), '--scope', 'archive')
        self.assertEqual((code, report['archive']['status']), (2, 'missing'))

    def test_fifo_does_not_hang(self):
        if not hasattr(os, 'mkfifo'):
            self.skipTest('no FIFO support')
        fifo = self.root / 'archive.fifo'
        os.mkfifo(fifo)
        code, report = self.run_json('--archive', str(fifo), '--scope', 'archive')
        self.assertEqual((code, report['archive']['status']), (2, 'not_regular'))

    def test_pin_and_human_output(self):
        proc = self.run_helper('--pin', '--json')
        self.assertEqual((proc.returncode, json.loads(proc.stdout)), (0, rea.pin()))
        proc = self.run_helper()
        self.assertEqual(proc.returncode, 2)
        for text in ('INCOMPLETE', 'Exit: 0 PASS, 1 FAIL, 2 INCOMPLETE', 'node --version', rea.TARBALL_URL):
            self.assertIn(text, proc.stdout)


class GuidanceAndExport(unittest.TestCase):
    def setUp(self):
        self.files = f.build()

    def test_routine_work_skips_rea_in_both_editions(self):
        texts = [(ROOT / rel).read_text() for rel in GUIDANCE]
        texts += [self.files[f'{CODEX_DEEP}/SKILL.md'].decode(), self.files[f'{CODEX_INV}/SKILL.md'].decode()]
        for text in texts:
            self.assertRegex(text, r'(?is)routine[^.]*skips? REA')
            self.assertRegex(text, r'(?i)static')

    def test_claude_links_resolve(self):
        self.assertIn('](../deep-read/references/rea.md)', (ROOT / GUIDANCE[1]).read_text())
        self.assertIn('](references/rea.md)', (ROOT / GUIDANCE[0]).read_text())
        for rel in (*GUIDANCE[:2], '.claude/skills/deep-read/references/rea.md'):
            for link in relative_links((ROOT / rel).read_text()):
                self.assertTrue(((ROOT / rel).parent / link).is_file(), f'{rel} -> {link}')

    def test_codex_export_carries_resources_and_links_resolve(self):
        self.assertEqual(self.files[f'{CODEX_DEEP}/scripts/rea_compat.py'], HELPER.read_bytes())
        built = self.files[f'{CODEX_DEEP}/references/rea.md']
        self.assertEqual(built, f.adapt(REFERENCE.read_text(), f.source_inventory()).encode())
        self.assertIn(rea.INTEGRITY.encode(), built)
        investigate = self.files[f'{CODEX_INV}/SKILL.md'].decode()
        self.assertIn('](../sdlc-deep-read/references/rea.md)', investigate)
        self.assertNotIn('../deep-read/', investigate)
        self.assertIn('](references/rea.md)', self.files[f'{CODEX_DEEP}/SKILL.md'].decode())
        for key in (f'{CODEX_DEEP}/SKILL.md', f'{CODEX_INV}/SKILL.md', f'{CODEX_DEEP}/references/rea.md'):
            for link in relative_links(self.files[key].decode()):
                target = posixpath.normpath(posixpath.join(posixpath.dirname(key), link))
                self.assertIn(target, self.files, f'{key} -> {link}')


class InstalledCodexParity(Sandbox):
    def test_installed_bundle_matches_source_and_preserves_owner_files(self):
        if not shutil.which('git'):
            self.skipTest('git not available')
        owner = tree(self.home)
        f.install(self.home, user=True)
        self.assertEqual(f.install(self.home, user=True, check=True), [])
        installed_helper = self.home / CODEX_DEEP / 'scripts/rea_compat.py'
        self.assertEqual(installed_helper.read_bytes(), HELPER.read_bytes())
        self.assertEqual((self.home / CODEX_DEEP / 'references/rea.md').read_bytes(),
                         f.build()[f'{CODEX_DEEP}/references/rea.md'])
        self.assertTrue((self.home / CODEX_INV / '../sdlc-deep-read/references/rea.md').resolve().is_file())
        for rel, data in owner.items():
            if rel != '.codex/AGENTS.md':
                self.assertEqual((self.home / rel).read_bytes(), data, rel)
        proc = self.run_helper('--pin', '--json', helper=installed_helper)
        self.assertEqual((proc.returncode, json.loads(proc.stdout)), (0, rea.pin()))
        f.install(self.home, user=True, uninstall=True)
        self.assertEqual(tree(self.home), owner)


if __name__ == '__main__':
    unittest.main()
