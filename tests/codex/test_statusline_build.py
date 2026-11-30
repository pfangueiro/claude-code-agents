"""Framework build identity in both editions' status displays, in disposable fixtures only.

* codex/framework.py records ``framework_version`` (install.sh SCRIPT_VERSION at the recorded
  commit) and ``framework_ahead`` (commits since the nearest reachable tag, null when unknown)
  beside ``source_sha``, and packages the opt-in MCP footer provider verbatim.
* global-config/statusline.sh appends the short validated source SHA after version+ahead and
  before the health glyph, and never shows a cached build older than the install marker.
* install.sh write_framework_version_marker (the real function, run against disposable
  checkouts and homes) records ahead=unknown when no tag is reachable, which renders +? as the
  Codex provider does.

No real HOME, no installer run, no network, no Codex configuration.
"""
from datetime import datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'codex'))
import framework as f

_spec = importlib.util.spec_from_file_location('framework_update_for_statusline',
                                               ROOT / 'scripts/framework_update.py')
update = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(update)

_provider_spec = importlib.util.spec_from_file_location('sdlc_statusline_for_build', ROOT / 'codex/statusline.py')
provider = importlib.util.module_from_spec(_provider_spec)
_provider_spec.loader.exec_module(provider)

_settings_spec = importlib.util.spec_from_file_location('framework_settings_for_statusline',
                                                        ROOT / '.claude/lib/framework_settings.py')
settings = importlib.util.module_from_spec(_settings_spec)
_settings_spec.loader.exec_module(settings)

STATUSLINE = ROOT / 'global-config/statusline.sh'
INSTALL_SH = ROOT / 'install.sh'
BASH = shutil.which('bash') or '/bin/bash'
HAVE_JQ = shutil.which('jq') is not None
ANSI = re.compile(r'\033\[[0-9;]*m')
HERMETIC_GIT = {'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull}
MANIFEST_REL = '.codex/framework/manifest.json'


def git_env():
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update(HERMETIC_GIT)
    return env


def git(repo, *args):
    result = subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Fixture', '-c',
                             'user.email=fixture@example.invalid', '-c', 'commit.gpgsign=false',
                             '-c', 'tag.gpgsign=false', *args],
                            env=git_env(), capture_output=True, encoding='utf-8', errors='replace',
                            check=True, timeout=60)
    return result.stdout.strip()


def snapshot(root):
    return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob('*') if p.is_file()}


def write_marker(home, version='9.9.9', **fields):
    lines = [f'version={version}\n'] + [f'{key}={value}\n' for key, value in fields.items()]
    (home / '.claude').mkdir(parents=True, exist_ok=True)
    (home / '.claude/.framework-version').write_text(''.join(lines))


def render_segment(home):
    """(label, glyph) of the rendered framework segment, or None when none is rendered."""
    stdin = ('{"model":{"display_name":"M"},"cwd":"/nonexistent-statusline-fixture",'
             '"context_window":{"used_percentage":1}}')
    result = subprocess.run([BASH, str(STATUSLINE)], input=stdin, capture_output=True, text=True,
                            env=dict(os.environ, HOME=str(home)), timeout=30)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    line = ANSI.sub('', (result.stdout.splitlines() or [''])[0])
    if '⚙' not in line:
        return None
    label, _, glyph = line.split('⚙')[-1].strip().rpartition(' ')
    return label, glyph


def build_label(version, ahead, sha):
    """The shared build label convention: release, +N when N > 0, +? when the distance is
    unknown (None), then the 7-character SHA."""
    suffix = '+?' if ahead is None else (f'+{ahead}' if ahead else '')
    return f'{version}{suffix} ({sha[:7]})'


def marker_function_source():
    """The verbatim write_framework_version_marker definition from install.sh."""
    match = re.search(r'^write_framework_version_marker\(\) \{\n.*?^\}\n', INSTALL_SH.read_text(), re.M | re.S)
    if match is None:
        raise AssertionError('write_framework_version_marker not found in install.sh')
    return match[0]


def run_marker_function(home, source_dir, version='9.9.9', extra_env=None):
    """Run the real marker function (installer helpers stubbed) and return the marker fields."""
    script = ('set -e\nprint_success() { :; }\n_selection_field_value() { echo unknown; }\n'
              + marker_function_source() + 'write_framework_version_marker\n')
    env = dict(git_env(), HOME=str(home), SCRIPT_DIR=str(source_dir), SCRIPT_VERSION=version)
    env.update(extra_env or {})
    result = subprocess.run([BASH, '-c', script], env=env, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        raise AssertionError(result.stderr)
    text = (home / '.claude/.framework-version').read_text()
    return dict(line.split('=', 1) for line in text.splitlines() if '=' in line)


class SourceBuildIdentity(unittest.TestCase):
    """framework_version/framework_ahead in a disposable source repository."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='statusline-build-source-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / 'source'
        self.repo.mkdir()
        git(self.repo, 'init', '-q')
        for patcher in (patch.dict(os.environ, HERMETIC_GIT), patch.object(f, 'REPO', self.repo)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def commit(self, note, version='9.9.9', script=None):
        text = script if script is not None else f'#!/bin/bash\nSCRIPT_VERSION="{version}"\n'
        (self.repo / 'install.sh').write_text(text)
        (self.repo / 'notes.txt').write_text(note + '\n')
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', note)
        return git(self.repo, 'rev-parse', 'HEAD')

    def test_release_and_distance_come_from_the_recorded_commit(self):
        first = self.commit('one')
        git(self.repo, 'tag', 'v9.9.9')
        second = self.commit('two')
        third = self.commit('three')
        self.assertEqual(f.framework_version(first), '9.9.9')
        self.assertEqual([f.framework_ahead(sha) for sha in (first, second, third)], [0, 1, 2])
        # An uncommitted working-tree edit is not the recorded build.
        (self.repo / 'install.sh').write_text('SCRIPT_VERSION="0.0.1"\n')
        self.assertEqual(f.framework_version(third), '9.9.9')
        git(self.repo, 'checkout', '--', 'install.sh')
        git(self.repo, 'tag', '-a', 'v10.0.0', '-m', 'release', third)
        self.assertEqual(f.framework_ahead(third), 0)
        self.assertEqual(f.framework_ahead(second), 1)

    def test_missing_tags_record_unknown_distance_not_zero(self):
        sha = self.commit('untagged')
        self.assertEqual(f.framework_version(sha), '9.9.9')
        self.assertIsNone(f.framework_ahead(sha))

    def test_missing_or_malformed_version_is_unknown(self):
        for script in ('#!/bin/bash\necho no version\n', 'SCRIPT_VERSION="$(id)"\n',
                       'SCRIPT_VERSION=""\n', 'SCRIPT_VERSION="9.9.9 extra"\n'):
            with self.subTest(script=script):
                self.assertIsNone(f.framework_version(self.commit(script, script=script)))
        (self.repo / 'install.sh').unlink()
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'no installer')
        self.assertIsNone(f.framework_version(git(self.repo, 'rev-parse', 'HEAD')))

    def test_inherited_git_selectors_cannot_redirect_the_identity(self):
        sha = self.commit('source')
        other = self.tmp / 'other'
        other.mkdir()
        git(other, 'init', '-q')
        (other / 'install.sh').write_text('SCRIPT_VERSION="1.1.1"\n')
        git(other, 'add', '-A')
        git(other, 'commit', '-q', '-m', 'other')
        git(other, 'tag', 'v1.1.1')
        with patch.dict(os.environ, {'GIT_DIR': str(other / '.git'), 'GIT_WORK_TREE': str(other)}):
            self.assertEqual(f.framework_version(sha), '9.9.9')
            self.assertIsNone(f.framework_ahead(sha))

    @unittest.skipUnless(HAVE_JQ, 'jq required (statusline parses its stdin with jq)')
    def test_tagless_checkout_marker_renders_unknown_distance_like_the_provider(self):
        sha = self.commit('untagged')
        other = self.tmp / 'other'
        other.mkdir()
        git(other, 'init', '-q')
        (other / 'install.sh').write_text('SCRIPT_VERSION="1.1.1"\n')
        git(other, 'add', '-A')
        git(other, 'commit', '-q', '-m', 'other')
        git(other, 'tag', 'v1.1.1')
        home = self.tmp / 'claude-home'
        # Inherited selectors pointing at a tagged repository must not redirect the identity.
        fields = run_marker_function(home, self.repo, extra_env={
            'GIT_DIR': str(other / '.git'), 'GIT_WORK_TREE': str(other),
            'GIT_INDEX_FILE': str(other / '.git/index')})
        self.assertEqual((fields['sha'], fields['ahead']), (git(self.repo, 'rev-parse', '--short=7', sha), 'unknown'))
        self.assertEqual(len(fields['sha']), 7)
        label, glyph = render_segment(home)
        self.assertEqual((label, glyph), (f'9.9.9+? ({sha[:7]})', '?'))
        root = self.install_root()
        with self.minimal_build():
            f.install(root)
        manifest = json.loads((root / MANIFEST_REL).read_text())
        self.assertEqual(provider.framework_label(manifest)[0], label)
        self.assertEqual(build_label(manifest['framework_version'], manifest['framework_ahead'],
                                     manifest['source_sha']), label)

    @unittest.skipUnless(HAVE_JQ, 'jq required (statusline parses its stdin with jq)')
    def test_tagged_checkout_marker_keeps_known_distance(self):
        self.commit('one')
        git(self.repo, 'tag', 'v9.9.9')
        self.commit('two')
        head = self.commit('three')
        home = self.tmp / 'tagged-home'
        self.assertEqual(run_marker_function(home, self.repo)['ahead'], '2')
        self.assertEqual(render_segment(home), (f'9.9.9+2 ({head[:7]})', '?'))
        git(self.repo, 'tag', '-a', 'v9.9.10', '-m', 'release', head)
        home = self.tmp / 'release-home'
        self.assertEqual(run_marker_function(home, self.repo, version='9.9.10')['ahead'], '0')
        self.assertEqual(render_segment(home), (f'9.9.10 ({head[:7]})', '?'))

    def install_root(self):
        root = self.tmp / 'target'
        root.mkdir(exist_ok=True)
        return root

    def minimal_build(self):
        return patch.object(f, 'build', lambda: {'.codex/framework/rules.md': b'rules\n'})

    def test_manifest_records_build_beside_source_sha_without_paths(self):
        self.commit('one')
        git(self.repo, 'tag', 'v9.9.9')
        sha = self.commit('two')
        root = self.install_root()
        with self.minimal_build():
            f.install(root)
        text = (root / MANIFEST_REL).read_text()
        manifest = json.loads(text)
        self.assertEqual((manifest['source_sha'], manifest['framework_version'], manifest['framework_ahead']),
                         (sha, '9.9.9', 1))
        self.assertNotIn(str(self.repo), text)
        self.assertNotIn(str(self.tmp), text)

    def test_tagless_install_records_null_distance(self):
        self.commit('untagged')
        root = self.install_root()
        with self.minimal_build():
            f.install(root)
        manifest = json.loads((root / MANIFEST_REL).read_text())
        self.assertEqual(manifest['framework_version'], '9.9.9')
        self.assertIn('framework_ahead', manifest)
        self.assertIsNone(manifest['framework_ahead'])

    def strip_build_fields(self, root):
        path = root / MANIFEST_REL
        manifest = json.loads(path.read_text())
        del manifest['framework_version'], manifest['framework_ahead']
        path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n')

    def test_old_manifest_is_checked_upgraded_and_uninstalled(self):
        self.commit('one')
        root = self.install_root()
        with self.minimal_build():
            f.install(root)
            self.strip_build_fields(root)
            before = snapshot(root)
            with self.assertRaisesRegex(ValueError, r'^adapter drift: \.codex/framework/manifest\.json$'):
                f.install(root, check=True)
            self.assertEqual(snapshot(root), before)
            self.assertEqual(f.install(root), [MANIFEST_REL])
            self.assertEqual(f.install(root, check=True), [])
            self.assertIn('framework_version', json.loads((root / MANIFEST_REL).read_text()))
            self.strip_build_fields(root)
            f.install(root, uninstall=True)
        self.assertEqual(snapshot(root), {})


class PackagedProvider(unittest.TestCase):
    """The real build packages the provider verbatim and only as an owned framework file."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='statusline-build-package-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_provider_is_packaged_verbatim_and_admitted_by_the_safe_updater(self):
        files = f.build()
        source = (ROOT / 'codex/statusline.py').read_bytes()
        self.assertEqual(files['.codex/framework/statusline.py'], source)
        self.assertFalse([rel for rel in files if rel.endswith(('config.toml', 'hooks.json'))])
        self.assertTrue(update.codex_resource('.codex/framework/statusline.py', set()))
        for protected in ('manifest.json', 'lint-projects.json', 'events.jsonl', 'sessions'):
            self.assertFalse(update.codex_resource(f'.codex/framework/{protected}', set()), protected)
        f.install(self.tmp, user=True)
        self.assertEqual((self.tmp / '.codex/framework/statusline.py').read_bytes(), source)
        self.assertFalse((self.tmp / '.codex/config.toml').exists())
        self.assertFalse((self.tmp / '.codex/hooks.json').exists())

    def test_status_helper_verifies_the_installed_provider_as_an_owned_file(self):
        rel = '.codex/framework/statusline.py'
        f.install(self.tmp, user=True)
        manifest = json.loads((self.tmp / MANIFEST_REL).read_text())
        self.assertIn(rel, manifest['files'])
        self.assertTrue(settings.codex_allowed(rel))
        observed = settings.codex_component(self.tmp, user=True)
        self.assertEqual(observed['state'], settings.READY, observed['summary'])
        self.assertEqual(observed['problems'], [])
        with (self.tmp / rel).open('ab') as stream:
            stream.write(b'# local edit\n')
        observed = settings.codex_component(self.tmp, user=True)
        self.assertEqual(observed['state'], settings.ATTENTION)
        self.assertEqual(observed['problems'], [f'{rel}: changed since install'])

    @unittest.skipUnless(HAVE_JQ, 'jq required (statusline parses its stdin with jq)')
    def test_both_editions_report_the_same_build_for_one_checkout(self):
        f.install(self.tmp / 'codex-home', user=True)
        manifest = json.loads((self.tmp / 'codex-home' / MANIFEST_REL).read_text())
        version = re.search(r'^SCRIPT_VERSION="([^"]+)"', git(ROOT, 'cat-file', 'blob', 'HEAD:install.sh'), re.M)[1]
        self.assertEqual(manifest['framework_version'], version)
        # The real install.sh marker function for the same checkout (tagged, tagless or shallow).
        home = self.tmp / 'claude-home'
        fields = run_marker_function(home, ROOT, version=version)
        ahead = manifest['framework_ahead']
        self.assertEqual(fields['ahead'], 'unknown' if ahead is None else str(ahead))
        self.assertTrue(manifest['source_sha'].startswith(fields['sha']))
        label, _glyph = render_segment(home)
        self.assertEqual(label, build_label(manifest['framework_version'], ahead, manifest['source_sha']))
        self.assertEqual(label, provider.framework_label(manifest)[0])


@unittest.skipUnless(HAVE_JQ, 'jq required (statusline parses its stdin with jq)')
class ClaudeStatuslineBuild(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='statusline-build-claude-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.homes = 0

    def home(self, **fields):
        """A fresh HOME per render scenario, so no scenario reads another one's cache."""
        self.homes += 1
        home = self.tmp / f'home-{self.homes}'
        (home / '.claude/analytics').mkdir(parents=True)
        write_marker(home, **fields)
        return home

    def test_short_sha_follows_version_and_distance_before_the_glyph(self):
        self.assertEqual(render_segment(self.home(sha='abcdef1234', ahead=7)), ('9.9.9+7 (abcdef1)', '?'))
        self.assertEqual(render_segment(self.home(sha='abcdef1', ahead=0)), ('9.9.9 (abcdef1)', '?'))

    def test_only_explicit_unknown_distance_renders_question_mark(self):
        self.assertEqual(render_segment(self.home(sha='abcdef1', ahead='unknown')), ('9.9.9+? (abcdef1)', '?'))
        # Older markers: no ahead key, or a stored 0, keep their original label.
        self.assertEqual(render_segment(self.home(sha='abcdef1')), ('9.9.9 (abcdef1)', '?'))
        self.assertEqual(render_segment(self.home(sha='abcdef1', ahead=0)), ('9.9.9 (abcdef1)', '?'))

    def test_unknown_or_malformed_sha_is_omitted(self):
        for sha in ('unknown', '', 'ABCDEF1', 'abc12', 'abcdef1;x', 'abcdef1 (x)'):
            with self.subTest(sha=sha):
                self.assertEqual(render_segment(self.home(sha=sha, ahead=7)), ('9.9.9+7', '?'))
        self.assertEqual(render_segment(self.home(ahead=7)), ('9.9.9+7', '?'))

    def test_admitted_green_glyph_is_kept_with_the_sha(self):
        home = self.home(sha='abcdef1', ahead=2)
        stamp = (datetime.now(timezone.utc) - timedelta(seconds=60)).strftime('%Y-%m-%dT%H:%M:%SZ')
        record = {'event': 'validation_result', 'source': 'watchdog', 'status': 'healthy', 'exit_code': 0,
                  'reason': 'ok', 'complete': True, 'checks': 200, 'errors': 0, 'warnings': 3, 'ts': stamp}
        (home / '.claude/analytics/framework-health.jsonl').write_text(
            json.dumps(record, separators=(',', ':')) + '\n')
        self.assertEqual(render_segment(home), ('9.9.9+2 (abcdef1)', '✓'))

    def test_rewritten_marker_invalidates_the_cached_build(self):
        home = self.home(sha='aaaaaaa1', ahead=1)
        self.assertEqual(render_segment(home), ('9.9.9+1 (aaaaaaa)', '?'))
        write_marker(home, version='9.9.10', sha='bbbbbbb2', ahead=0)
        later = time.time() + 5
        os.utime(home / '.claude/.framework-version', (later, later))
        self.assertEqual(render_segment(home), ('9.9.10 (bbbbbbb)', '?'))

    def test_no_marker_renders_no_segment(self):
        home = self.tmp / 'plain-home'
        home.mkdir()
        self.assertIsNone(render_segment(home))


if __name__ == '__main__':
    unittest.main()
