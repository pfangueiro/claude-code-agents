"""Behavior of the read-only Codex statusline provider (codex/statusline.py).

Snapshots follow the Codex statusline protocol; the manifest is a disposable fixture next
to nothing personal. The git-branch query is patched except in the real-repository test."""
import importlib.util
import io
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
SHA_A = '0123456789abcdef0123456789abcdef01234567'
SHA_B = 'fedcba9876543210fedcba9876543210fedcba98'
CLI_VERSION = '0.172.0'
BRANCHES = {'/work/alpha': 'main', '/work/beta': 'feature-b'}


def load_provider():
    spec = importlib.util.spec_from_file_location('sdlc_statusline', ROOT / 'codex/statusline.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


statusline = load_provider()


def thread_a(items=None):
    return {
        'config': {'statusline_items': list(items if items is not None else statusline.DEFAULT_ITEMS)},
        'app': {'cli_version': CLI_VERSION, 'display_mode': 'standard'},
        'account': {'rate_limits': [{
            'limit_id': 'codex', 'limit_name': None,
            'primary_limit': {'used_percent': 42.4, 'window_minutes': 300, 'resets_at': 1},
            'secondary_limit': {'used_percent': 7, 'window_minutes': 10080, 'resets_at': 2}}]},
        'thread': {
            'id': 'thread-a', 'name': 'Fix login', 'agent': {'state': 'working'},
            'model': {'display_name': 'model-a', 'provider': 'openai', 'reasoning_level': 'high'},
            'workspace': {'cwd': '/work/alpha'},
            'usage': {'context': {'context_window_size': 258000, 'used_tokens': 12345, 'used_percentage': 27.6},
                      'total': {'total_input_tokens': 120000, 'cache_read_input_tokens': 0,
                                'cache_write_input_tokens': 0, 'other_input_tokens': 0, 'output_tokens': 3400}}},
    }


def thread_b():
    return {
        'config': {'statusline_items': list(statusline.DEFAULT_ITEMS)},
        'app': {'cli_version': CLI_VERSION, 'display_mode': 'standard'},
        'account': {'rate_limits': []},
        'thread': {'id': 'thread-b', 'name': None, 'agent': {'state': 'ready'},
                   'model': {'display_name': 'model-b', 'provider': 'openai'},
                   'workspace': {'cwd': '/work/beta'}, 'usage': {'context': {'used_percentage': 90}}},
    }


def texts(tree):
    return [child['children'][0] for child in tree['children']]


class ProviderBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='codex-statusline-')
        self.base = Path(self.tmp.name).resolve()
        self.manifest = self.base / 'manifest.json'
        self.write_manifest(source_sha=SHA_A, framework_version='3.2.0', framework_ahead=0)
        statusline._branch_cache.clear()
        env = patch.dict(os.environ, {'HOME': '/home/tester'})
        env.start()
        self.addCleanup(env.stop)
        branch = patch.object(statusline, 'query_branch', side_effect=lambda cwd: BRANCHES.get(cwd))
        self.query_branch = branch.start()
        self.addCleanup(branch.stop)

    def tearDown(self):
        statusline._branch_cache.clear()
        self.tmp.cleanup()

    def write_manifest(self, **fields):
        self.manifest.write_text(json.dumps({'version': 1, 'files': {}, **fields}))

    def render(self, state):
        return statusline.render(state, manifest=self.manifest)

    def label(self):
        return texts(self.render({}))[0]


class RenderTests(ProviderBase):
    def test_two_thread_snapshots_render_their_own_inputs(self):
        self.assertEqual(texts(self.render(thread_a())), [
            '⚙3.2.0 (0123456)', 'Fix login', 'model-a high', '72% left', '123.4K used',
            '5h 58% left', 'weekly 93% left', 'main', '/work/alpha', '258K window',
            '120K in', '3.4K out', 'Codex 0.172.0'])
        self.assertEqual(texts(self.render(thread_b())), [
            '⚙3.2.0 (0123456)', 'thread-b', 'model-b default', '10% left', 'feature-b', '/work/beta', 'Codex 0.172.0'])
        self.assertEqual([call.args[0] for call in self.query_branch.call_args_list], ['/work/alpha', '/work/beta'])

    def test_tree_shape_follows_protocol(self):
        tree = self.render(thread_a())
        self.assertEqual(tree['type'], 'row')
        self.assertEqual(tree['props'], {'gap': 2, 'wrap': 'wrap'})
        self.assertEqual(tree['children'][0]['props'], {'color': 'accent'})
        self.assertTrue(all(child['type'] == 'text' for child in tree['children']))

    def test_selected_item_order_is_unchanged_and_unselected_git_is_not_queried(self):
        items = ['codex-version', 'current-dir', 'unknown-item', 'thread-title', 'codex-version']
        self.assertEqual(texts(self.render(thread_a(items))),
                         ['⚙3.2.0 (0123456)', 'Codex 0.172.0', '/work/alpha', 'Fix login'])
        self.query_branch.assert_not_called()

    def test_empty_selection_shows_only_framework_build(self):
        self.assertEqual(texts(self.render(thread_a([]))), ['⚙3.2.0 (0123456)'])

    def test_missing_configuration_uses_documented_default_order(self):
        state = thread_a()
        del state['config']
        self.assertEqual(texts(self.render(state))[1:3], ['Fix login', 'model-a high'])

    def test_cli_version_is_separate_from_framework_build(self):
        state = thread_a(['codex-version'])
        state['app']['cli_version'] = '9.9.9'
        first, second = texts(self.render(state))
        self.assertEqual(first, '⚙3.2.0 (0123456)')
        self.assertEqual(second, 'Codex 9.9.9')
        self.write_manifest(source_sha=SHA_A, framework_version='3.3.0', framework_ahead=0)
        self.assertEqual(texts(self.render(state)), ['⚙3.3.0 (0123456)', 'Codex 9.9.9'])

    def limits(self, primary, secondary, buckets=()):
        state = thread_a(['five-hour-limit', 'weekly-limit'])
        state['account']['rate_limits'] = [*buckets, {
            'limit_id': 'codex', 'limit_name': None, 'primary_limit': primary, 'secondary_limit': secondary}]
        return texts(self.render(state))[1:]

    @staticmethod
    def window(used, minutes):
        return {'used_percent': used, 'window_minutes': minutes, 'resets_at': None}

    def test_rate_windows_follow_native_selection_and_labels(self):
        w = self.window
        cases = [
            ('non-5h primary', w(25, 60), w(75, 10080), ['usage 75% left', 'weekly 25% left']),
            ('swapped', w(7, 10080), w(42.4, 300), ['5h 58% left', 'weekly 93% left']),
            ('approximate', w(10, 286), w(20, 10583), ['5h 90% left', 'weekly 80% left']),
            ('beyond 5 percent', w(10, 284), w(20, 10585), ['usage 90% left', 'secondary usage 80% left']),
            ('daily and monthly', w(10, 1500), w(20, 43200), ['daily 90% left', 'monthly 80% left']),
            ('weekly primary', w(10, 10080), w(20, 525600), ['weekly 90% left', 'annual 80% left'][::-1]),
            ('no durations', w(25, None), w(75, None), ['usage 75% left', 'secondary usage 25% left']),
            ('weekly only', w(10, 10080), None, ['weekly 90% left']),
            ('secondary only', None, w(40, None), ['secondary usage 60% left']),
            ('clamped', w(130, 300), w(-20, 10080), ['5h 0% left', 'weekly 100% left']),
        ]
        for name, primary, secondary, expected in cases:
            with self.subTest(name):
                self.assertEqual(self.limits(primary, secondary), expected)

    def test_unreported_limits_are_not_fabricated(self):
        self.assertEqual(self.limits({'window_minutes': 300}, self.window(None, 10080)), [])
        self.assertEqual(self.limits(self.window(True, 300), self.window('5', 10080)), [])
        self.assertEqual(self.limits(None, None), [])
        # Only the core Codex bucket counts; another bucket is never borrowed.
        other = {'limit_id': 'other-model', 'limit_name': 'Other',
                 'primary_limit': self.window(99, 300), 'secondary_limit': self.window(99, 10080)}
        self.assertEqual(self.limits(self.window(10, 300), None, buckets=[other]), ['5h 90% left'])
        state = thread_a(['five-hour-limit', 'weekly-limit'])
        state['account']['rate_limits'] = [other]
        self.assertEqual(texts(self.render(state))[1:], [])
        del state['account']
        self.assertEqual(texts(self.render(state))[1:], [])

    def test_title_session_usage_and_quota_follow_native_items(self):
        state = thread_a(['thread-title', 'thread-name', 'used-tokens', 'five-hour-limit'])
        thread = state['thread']
        thread['id'], thread['name'] = 'thread-A', None
        thread['usage'] = {'context': {'used_tokens': 200},
                           'total': {'total_input_tokens': 10000, 'cache_read_input_tokens': 7000,
                                     'output_tokens': 500}}
        state['account']['rate_limits'][0]['primary_limit']['used_percent'] = 24
        rendered = texts(self.render(state))[1:]
        self.assertEqual(rendered, ['thread-A', '3.5K used', '5h 76% left'])
        self.assertNotIn('200 used', rendered)
        # A later turn: context occupancy shrinks but the session total keeps growing.
        thread['usage'] = {'context': {'used_tokens': 150},
                           'total': {'total_input_tokens': 20000, 'cache_read_input_tokens': 14000,
                                     'output_tokens': 1000}}
        self.assertEqual(texts(self.render(state))[2], '7K used')
        del thread['usage']['total']['cache_read_input_tokens']
        self.assertEqual(texts(self.render(state))[1:], ['thread-A', '5h 76% left'])

    def test_giant_integers_stay_unknown_without_overflow(self):
        items = ['used-tokens', 'context-remaining', 'context-window-size', 'total-input-tokens',
                 'total-output-tokens', 'five-hour-limit']
        state = thread_a(items)
        giant = 10 ** 400
        state['thread']['usage'] = {
            'context': {'used_percentage': giant, 'context_window_size': giant},
            'total': {'total_input_tokens': giant, 'cache_read_input_tokens': 0, 'output_tokens': giant}}
        state['account']['rate_limits'][0]['primary_limit'] = {'used_percent': giant, 'window_minutes': 300}
        self.assertEqual(texts(self.render(state))[1:], [])

    def test_model_with_reasoning_follows_native_label(self):
        state = thread_a(['model-with-reasoning'])
        model = state['thread']['model']
        model['display_name'] = '  model-a\n'
        model['service_tier_display_name'] = 'Fast'
        self.assertEqual(texts(self.render(state))[1:], ['model-a high fast'])
        del model['reasoning_level']
        self.assertEqual(texts(self.render(state))[1:], ['model-a default fast'])
        model['service_tier_display_name'] = ' '
        self.assertEqual(texts(self.render(state))[1:], ['model-a default'])
        model['display_name'] = None
        model['service_tier_display_name'] = 'Fast'
        self.assertEqual(texts(self.render(state))[1:], [])

    def test_service_tier_stays_with_its_thread(self):
        fast = thread_a(['model-with-reasoning', 'thread-id'])
        fast['thread']['model']['service_tier_display_name'] = 'Fast'
        other = thread_b()
        other['config']['statusline_items'] = ['model-with-reasoning', 'thread-id']
        self.assertEqual(texts(self.render(fast))[1:], ['model-a high fast', 'thread-a'])
        self.assertEqual(texts(self.render(other))[1:], ['model-b default', 'thread-b'])

    def test_rendered_limits_never_invent_resets(self):
        rendered = ' '.join(texts(self.render(thread_a(['five-hour-limit', 'weekly-limit']))))
        self.assertNotIn('reset', rendered)

    def test_absent_or_wrong_typed_usage_stays_absent_and_zero_is_not_fabricated(self):
        items = ['used-tokens', 'context-window-size', 'total-input-tokens', 'total-output-tokens',
                 'context-remaining', 'workspace-headline']
        state = thread_a(items)
        state['thread']['usage'] = {'context': {'used_tokens': '12', 'used_percentage': True},
                                    'total': {'total_input_tokens': None, 'output_tokens': -5}}
        self.assertEqual(texts(self.render(state))[1:], [])
        state['thread']['usage'] = {'context': {'used_tokens': 0},
                                    'total': {'total_input_tokens': 0, 'output_tokens': 0}}
        self.assertEqual(texts(self.render(state))[1:], ['0 in', '0 out'])

    def test_snapshot_native_extras_render_only_when_present(self):
        items = ['thread-id', 'provider', 'run-state', 'project-name', 'profile', 'approval-mode']
        self.assertEqual(texts(self.render(thread_a(items)))[1:], ['thread-a', 'openai', 'working'])

    def test_nested_cwd_is_never_shown_as_project_root(self):
        state = thread_a(['project-name', 'current-dir'])
        state['thread']['workspace']['cwd'] = '/work/alpha/src/nested'
        self.assertEqual(texts(self.render(state))[1:], ['/work/alpha/src/nested'])
        self.assertNotIn('project-name', statusline.ITEMS)
        self.assertFalse(hasattr(statusline, 'project_name'))

    def test_home_directory_is_abbreviated(self):
        state = thread_a(['current-dir'])
        state['thread']['workspace']['cwd'] = '/home/tester/src/app'
        self.assertEqual(texts(self.render(state))[1:], ['~/src/app'])

    def test_control_characters_are_removed_and_text_is_bounded(self):
        state = thread_a(['thread-title', 'current-dir'])
        state['thread']['name'] = 'a\x1b[31mb‮\n' + 'x' * 10000
        state['thread']['workspace']['cwd'] = '/' + 'd/' * 200
        tree = self.render(state)
        title, directory = texts(tree)[1:]
        self.assertTrue(title.startswith('a[31mbx'))
        self.assertEqual(len(title), statusline.TEXT_LIMIT)
        self.assertLessEqual(len(directory), statusline.DIR_LIMIT)
        self.assertFalse(any(ord(ch) < 32 or ch == '‮' for ch in title + directory))
        self.assertLess(len(json.dumps(tree, ensure_ascii=False).encode()), 64 * 1024)

    def test_huge_selection_is_bounded(self):
        tree = self.render(thread_a(['codex-version'] * 5000 + list(statusline.ITEMS)))
        self.assertLessEqual(len(tree['children']), 1 + statusline.ITEM_LIMIT)


class FrameworkBuildTests(ProviderBase):
    def test_changed_versions_are_read_fresh(self):
        self.assertEqual(self.label(), '⚙3.2.0 (0123456)')
        self.write_manifest(source_sha=SHA_B, framework_version='3.2.0', framework_ahead=4)
        self.assertEqual(self.label(), '⚙3.2.0+4 (fedcba9)')
        self.write_manifest(source_sha=SHA_B, framework_version='3.3.0-rc.1', framework_ahead=0)
        self.assertEqual(self.label(), '⚙3.3.0-rc.1 (fedcba9)')

    def test_older_manifest_shows_only_sha(self):
        self.write_manifest(source_sha=SHA_A)
        self.assertEqual(self.label(), '⚙? (0123456)')

    def test_unknown_distance_is_not_projected_as_zero(self):
        for ahead in (None, True, -1, 2.0, '3', statusline.AHEAD_LIMIT):
            with self.subTest(ahead=ahead):
                self.write_manifest(source_sha=SHA_A, framework_version='3.2.0', framework_ahead=ahead)
                self.assertEqual(self.label(), '⚙3.2.0+? (0123456)')
        self.write_manifest(source_sha=SHA_A, framework_version='3.2.0')
        self.assertEqual(self.label(), '⚙3.2.0+? (0123456)')
        self.assertEqual(self.render({})['children'][0]['props'], {'color': 'status-metadata'})

    def test_invalid_or_mismatched_metadata_is_partial(self):
        for sha in (SHA_A.upper(), SHA_A[:7], 'not-a-sha', 42):
            with self.subTest(sha=sha):
                self.write_manifest(source_sha=sha, framework_version='3.2.0', framework_ahead=0)
                self.assertEqual(self.label(), '⚙3.2.0 (?)')
        for release in ('v3; rm', '3', '', None, 3.2, '3.2.0\n'):
            with self.subTest(release=release):
                self.write_manifest(source_sha=SHA_A, framework_version=release, framework_ahead=2)
                self.assertEqual(self.label(), '⚙? (0123456)')

    def test_missing_or_malformed_manifest_is_unknown(self):
        self.manifest.unlink()
        self.assertEqual(self.label(), '⚙unknown')
        for raw in ('{bad', '[]', json.dumps({'version': 2, 'source_sha': SHA_A, 'framework_version': '3.2.0'}),
                    json.dumps({'version': True, 'source_sha': SHA_A, 'framework_version': '3.2.0'})):
            with self.subTest(raw=raw):
                self.manifest.write_text(raw)
                self.assertEqual(self.label(), '⚙unknown')
        self.write_manifest(source_sha=None, framework_version=None, framework_ahead=0)
        self.assertEqual(self.label(), '⚙unknown')

    def test_symlinked_manifest_is_not_followed(self):
        other = self.base / 'other.json'
        other.write_text(json.dumps({'version': 1, 'source_sha': SHA_B, 'framework_version': '9.9.9',
                                     'framework_ahead': 0}))
        self.manifest.unlink()
        self.manifest.symlink_to(other)
        self.assertEqual(self.label(), '⚙unknown')

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'FIFOs are unavailable')
    def test_fifo_manifest_does_not_block(self):
        self.manifest.unlink()
        os.mkfifo(self.manifest)
        self.assertEqual(self.label(), '⚙unknown')


class BranchTests(unittest.TestCase):
    def setUp(self):
        statusline._branch_cache.clear()
        self.addCleanup(statusline._branch_cache.clear)

    def test_branch_cache_is_keyed_by_cwd_and_expires(self):
        calls = []
        with patch.object(statusline, 'query_branch', side_effect=lambda cwd: calls.append(cwd) or 'main'):
            self.assertEqual(statusline.git_branch('/work/alpha', now=lambda: 100.0), 'main')
            statusline.git_branch('/work/alpha', now=lambda: 101.0)
            statusline.git_branch('/work/beta', now=lambda: 101.0)
            statusline.git_branch('/work/alpha', now=lambda: 106.0)
        self.assertEqual(calls, ['/work/alpha', '/work/beta', '/work/alpha'])

    def test_invalid_cwd_is_never_queried(self):
        with patch.object(statusline, 'query_branch') as query:
            for cwd in (None, 'relative/dir', '/work/\0bad', 42):
                self.assertIsNone(statusline.git_branch(cwd))
            query.assert_not_called()

    def test_project_path_entries_are_never_searched_for_git(self):
        trusted = shutil.which('git', path=os.defpath)
        with tempfile.TemporaryDirectory(prefix='codex-statusline-path-') as tmp:
            fake = Path(tmp).resolve() / 'git'
            fake.write_text('#!/bin/sh\nexit 0\n')
            fake.chmod(0o755)
            for path in (str(fake.parent), os.pathsep.join([str(fake.parent), os.defpath]),
                         os.pathsep.join(['relative-bin', '.', ''])):
                with self.subTest(path=path), patch.dict(os.environ, {'PATH': path}):
                    self.assertEqual(statusline.git_executable(), trusted)

    def test_branch_query_is_bounded_and_uses_trusted_path(self):
        with tempfile.TemporaryDirectory(prefix='codex-statusline-cwd-') as tmp, \
                patch.object(statusline, 'git_executable', return_value='/usr/bin/git'), \
                patch.dict(os.environ, {'PATH': tmp}), \
                patch.object(statusline.subprocess, 'run',
                             side_effect=subprocess.TimeoutExpired('git', statusline.GIT_TIMEOUT)) as run:
            self.assertIsNone(statusline.query_branch(tmp))
        self.assertEqual(run.call_args.kwargs['timeout'], statusline.GIT_TIMEOUT)
        self.assertEqual(run.call_args.kwargs['env']['PATH'], os.defpath)

    @unittest.skipUnless(shutil.which('git'), 'git is not installed')
    def test_reads_each_repository_branch(self):
        with tempfile.TemporaryDirectory(prefix='codex-statusline-git-') as tmp:
            base = Path(tmp).resolve()
            env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
            for name, branch in (('a', 'feature-a'), ('b', 'feature-b')):
                subprocess.run(['git', 'init', '-q', str(base / name)], check=True, env=env)
                subprocess.run(['git', '-C', str(base / name), 'symbolic-ref', 'HEAD', f'refs/heads/{branch}'],
                               check=True, env=env)
            self.assertEqual(statusline.git_branch(str(base / 'a')), 'feature-a')
            self.assertEqual(statusline.git_branch(str(base / 'b')), 'feature-b')
            self.assertIsNone(statusline.git_branch(str(base / 'missing')))


class ProtocolTests(ProviderBase):
    def setUp(self):
        super().setUp()
        manifest = patch.object(statusline, 'MANIFEST', self.manifest)
        manifest.start()
        self.addCleanup(manifest.stop)

    def call(self, method, params=None, request_id=1):
        request = {'jsonrpc': '2.0', 'id': request_id, 'method': method}
        if params is not None:
            request['params'] = params
        return statusline.handle(json.dumps(request).encode() + b'\n')

    def read(self, state, uri=None):
        return self.call('resources/read', {'uri': uri or statusline.URI,
                                            '_meta': {statusline.STATE_KEY: state}})

    def test_initialize_and_tool_advertise_one_statusline_entrypoint(self):
        self.assertEqual(self.call('initialize', {})['result']['serverInfo']['name'], 'sdlc-statusline')
        tools = self.call('tools/list')['result']['tools']
        self.assertEqual(len(tools), 1)
        self.assertEqual((tools[0]['name'], tools[0]['title']), ('statusline', 'SDLC framework'))
        self.assertEqual(tools[0]['_meta']['openai/ui']['entrypoints'],
                         [{'type': 'statusline', 'resourceUri': 'ui://sdlc-statusline/footer'}])
        self.assertEqual(self.call('ping')['result'], {})

    def test_resource_read_returns_one_json_ui_tree(self):
        contents = self.read(thread_a(['thread-title']))['result']['contents']
        self.assertEqual(len(contents), 1)
        self.assertEqual((contents[0]['uri'], contents[0]['mimeType']), (statusline.URI, 'application/json'))
        self.assertEqual(texts(json.loads(contents[0]['text'])), ['⚙3.2.0 (0123456)', 'Fix login'])

    def test_missing_snapshot_still_renders_framework_build(self):
        result = self.call('resources/read', {'uri': statusline.URI})['result']
        self.assertEqual(texts(json.loads(result['contents'][0]['text'])), ['⚙3.2.0 (0123456)'])

    def test_malformed_requests_are_protocol_errors(self):
        cases = [
            (b'{bad\n', -32700), (b'\xff\n', -32700), (b'[' * 100000 + b'\n', -32700),
            (b'[]\n', -32600), (b'{"id": 1}\n', -32600),
            (b'{"jsonrpc": "2.0", "id": {}, "method": "ping"}\n', -32600),
            (b'{"jsonrpc": "2.0", "id": true, "method": "ping"}\n', -32600),
        ]
        for line, code in cases:
            with self.subTest(line=line[:40]):
                self.assertEqual(statusline.handle(line)['error']['code'], code)
        self.assertEqual(self.call('nope')['error']['code'], -32601)
        self.assertEqual(self.call('resources/read', ['bad'])['error']['code'], -32602)
        self.assertEqual(self.call('tools/call', {'name': 'other'})['error']['code'], -32602)
        self.assertEqual(self.read({}, uri='ui://other/footer')['error']['code'], -32602)
        self.assertEqual(self.read(['not', 'a', 'snapshot'])['error']['code'], -32602)
        bad_meta = self.call('resources/read', {'uri': statusline.URI, '_meta': 'x'})
        self.assertEqual(bad_meta['error']['code'], -32602)
        self.assertIsNone(statusline.handle(b'{"jsonrpc": "2.0", "method": "notifications/initialized"}\n'))
        self.assertIsNone(statusline.handle(b'\n'))

    def test_render_failure_is_reported_without_stopping(self):
        with patch.object(statusline, 'render', side_effect=RuntimeError('boom')):
            reply = self.read(thread_a())
        self.assertEqual(reply['error'], {'code': -32603, 'message': 'Internal error'})
        self.assertIn('result', self.read(thread_a()))

    def test_stdio_loop_survives_malformed_lines(self):
        data = b'{bad\n\xff\n{"jsonrpc": "2.0", "method": "x"}\n{"jsonrpc": "2.0", "id": 7, "method": "ping"}\n'
        output = io.StringIO()
        with patch.object(sys, 'stdin', io.TextIOWrapper(io.BytesIO(data))), patch.object(sys, 'stdout', output):
            statusline.main()
        replies = [json.loads(line) for line in output.getvalue().splitlines()]
        self.assertEqual([reply.get('error', {}).get('code') for reply in replies], [-32700, -32700, None])
        self.assertEqual(replies[-1], {'jsonrpc': '2.0', 'id': 7, 'result': {}})


if __name__ == '__main__':
    unittest.main()
