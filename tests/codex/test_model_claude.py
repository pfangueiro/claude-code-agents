"""Offline tests for the Claude model inspection adapter.

Every test uses a disposable home, project and process environment. The only executables that
run are small scripts written by the test itself. Model names are synthetic on purpose.
"""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / '.claude/skills/delivery/scripts/model_claude.py'
REQUIRED = {'model', 'model_source', 'effort', 'effort_source', 'catalog', 'client_version',
            'warnings', 'fallback', 'config_digest', 'control'}
SECRET = 'sk-ant-api03-' + 'A' * 40
FORCE = 'CLAUDE_CODE_SUBAGENT_MODEL_FORCE'
ARN = 'arn:aws:bedrock:us-east-2:123456789012:application-inference-profile/abc'


def load_module():
    spec = importlib.util.spec_from_file_location('sdlc_test_model_claude', MODULE)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class ClaudeCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mc = load_module()

    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.base = Path(holder.name).resolve()
        self.home = self.base / 'home'
        self.project = self.base / 'project'
        (self.home / '.claude').mkdir(parents=True)
        (self.project / '.git').mkdir(parents=True)

    def write(self, path, data):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data), encoding='utf-8')
        return path

    def user(self, data):
        return self.write(self.home / '.claude/settings.json', data)

    def shared(self, data):
        return self.write(self.project / '.claude/settings.json', data)

    def local(self, data):
        return self.write(self.project / '.claude/settings.local.json', data)

    def agent(self, name, fields='', directory=None, filename=None):
        root = directory or self.project / '.claude/agents'
        return self.write(root / (filename or f'{name}.md'),
                          f'---\nname: {name}\ndescription: test\n{fields}---\n\nBody\n')

    def inspect(self, env=None, **options):
        values = {'provider': 'claude', 'surface': 'claude-cli', 'role': 'implement',
                  'home': str(self.home), 'cwd': str(self.project), **options}
        with mock.patch.dict(os.environ, env or {}, clear=True):
            result = self.mc.inspect(values)
        self.assertLessEqual(REQUIRED, set(result))
        json.dumps(result, allow_nan=False)
        self.assertRegex(result['config_digest'], r'\A[0-9a-f]{64}\Z')
        for code in result['warnings']:
            self.assertRegex(code, r'\A[a-z][a-z0-9-]+\Z')
        self.assertEqual(len(result['warnings']), len(set(result['warnings'])))
        return result

    def spawn(self, env=None, **options):
        return self.inspect(env, **{'surface': 'claude-agent', 'session_model': 'main-model',
                                    **options})

    def warns(self, result, *codes):
        for code in codes:
            self.assertIn(code, result['warnings'])

    def quiet(self, result, *codes):
        for code in codes:
            self.assertNotIn(code, result['warnings'])


class MainModelTests(ClaudeCase):
    def test_absent_configuration_is_unknown_and_labels_unobservable_layers(self):
        result = self.inspect()
        self.assertEqual((result['model'], result['model_source']), (None, 'account-default'))
        self.assertEqual((result['effort'], result['effort_source']), (None, 'model-default'))
        self.assertEqual((result['control'], result['fallback']), ('per-invocation', []))
        self.warns(result, 'managed-settings-unobserved', 'launch-flags-unobserved',
                   'account-access-unobserved', 'client-version-unknown',
                   'default-model-account-dependent', 'access-fallback-possible',
                   'automatic-fallback-possible')

    def test_precedence_from_user_settings_to_explicit_request(self):
        self.user({'model': 'user-model'})
        self.assertEqual(self.inspect()['model_source'], 'settings-user')
        self.shared({'model': 'shared-model'})
        self.assertEqual(self.inspect()['model'], 'shared-model')
        self.local({'model': 'local-model'})
        self.assertEqual(self.inspect()['model_source'], 'settings-local')
        env = {'ANTHROPIC_MODEL': 'env-model'}
        result = self.inspect(env)
        self.assertEqual((result['model'], result['model_source']), ('env-model', 'environment'))
        result = self.inspect(env, model='asked-model')
        self.assertEqual((result['model'], result['model_source']), ('asked-model', 'explicit'))
        self.assertEqual(result['configured_model'], 'env-model')

    def test_settings_env_conflict_is_labelled(self):
        self.user({'env': {'ANTHROPIC_MODEL': 'settings-env-model'}})
        result = self.inspect({'ANTHROPIC_MODEL': 'shell-model'})
        self.assertEqual(result['model'], 'settings-env-model')
        self.assertEqual(result['model_source'], 'settings-env-user')
        self.warns(result, 'environment-conflict')
        self.quiet(self.inspect({'ANTHROPIC_MODEL': 'settings-env-model'}), 'environment-conflict')

    def test_new_cli_process_does_not_inherit_the_session_model(self):
        self.user({'model': 'user-model'})
        result = self.inspect(session_model='session-model')
        self.assertEqual(result['model'], 'user-model')
        self.warns(result, 'session-model-not-inherited')

    def test_family_alias_uses_its_own_pin_only(self):
        env = {'ANTHROPIC_DEFAULT_SONNET_MODEL': 'pinned-s',
               'ANTHROPIC_DEFAULT_OPUS_MODEL': 'pinned-o'}
        result = self.inspect(env, model='sonnet')
        self.assertEqual((result['model'], result['alias']), ('pinned-s', 'sonnet'))
        self.assertEqual(self.inspect(env, model='sonnet[1m]')['model'], 'pinned-s[1m]')
        result = self.inspect(env, model='haiku')
        self.assertEqual(result['model'], 'haiku')
        self.warns(result, 'alias-resolution-unknown')
        for alias in ('default', 'best', 'opusplan'):
            with self.subTest(alias=alias):
                self.assertEqual(self.inspect(env, model=alias)['model'], alias)
        self.assertEqual(self.inspect(env, model='exact-model')['model'], 'exact-model')

    def test_malformed_settings_are_reported_not_ignored(self):
        self.user({'model': 'user-model'})
        for bad in ('{', '[]', '{"model": NaN}', '[' * 100000):
            with self.subTest(bad=bad[:12]):
                self.local(bad)
                result = self.inspect()
                self.warns(result, 'settings-local-unreadable')
                self.assertEqual(result['model'], 'user-model')

    def test_non_regular_settings_file_does_not_block(self):
        os.mkfifo(self.home / '.claude/settings.json')
        self.warns(self.inspect(), 'settings-user-unreadable')

    def test_session_agent_and_review_pin_are_labelled(self):
        self.user({'agent': 'reviewer'})
        result = self.inspect(review_model='pin')
        self.warns(result, 'session-agent-may-set-model', 'review-model-not-applicable')

    def test_unsupported_surface_and_bad_options_are_unknown(self):
        for options in ({'surface': 'codex-review'}, {'provider': 'codex'}, {'surface': None}):
            with self.subTest(options=options):
                result = self.inspect(model='asked-model', **options)
                self.assertEqual((result['model'], result['control']), (None, 'unknown'))
                self.warns(result, 'surface-unsupported')
        self.warns(self.mc.inspect([]), 'surface-unsupported')
        self.warns(self.inspect(role='owner'), 'role-invalid')

    def test_unset_command_line_options_equal_absent_ones(self):
        unset = dict.fromkeys(('model', 'session_model', 'effort', 'agent', 'agent_model',
                               'agent_effort', 'review_model', 'config_dir', 'catalog', 'cli',
                               'probe'))
        for surface in ('claude-cli', 'claude-agent', 'delivery-controller'):
            with self.subTest(surface=surface):
                self.assertEqual(self.inspect(**{**unset, 'surface': surface}),
                                 self.inspect(surface=surface))

    def test_controller_surface_is_an_ordinary_cli(self):
        self.user({'model': 'user-model'})
        result = self.inspect(surface='delivery-controller')
        self.assertEqual(result['model'], 'user-model')
        self.warns(result, 'controller-flags-checked-separately')

    def test_cloud_provider_is_named_without_endpoint(self):
        env = {'CLAUDE_CODE_USE_BEDROCK': '1', 'ANTHROPIC_BASE_URL': 'https://user:pw@gw.example'}
        result = self.inspect(env, model='sonnet')
        self.assertEqual(result['provider_id'], 'bedrock')
        self.warns(result, 'custom-endpoint-configured', 'provider-alias-may-differ')
        self.assertNotIn('gw.example', json.dumps(result))
        self.assertNotIn('provider_id', self.inspect({'CLAUDE_CODE_USE_BEDROCK': '0'}))


class ProfileTests(ClaudeCase):
    def setUp(self):
        super().setUp()
        self.other = self.base / 'other'
        self.write(self.other / 'settings.json', {'model': 'other-model'})
        self.user({'model': 'user-model'})

    def test_explicit_active_and_default_profiles(self):
        env = {'CLAUDE_CONFIG_DIR': str(self.other)}
        result = self.inspect()
        self.assertEqual((result['model'], result['profile']), ('user-model', 'default'))
        result = self.inspect(env)
        self.assertEqual((result['model'], result['profile']), ('other-model', 'environment'))
        result = self.inspect(env, config_dir=str(self.home / '.claude'))
        self.assertEqual((result['model'], result['profile']), ('user-model', 'explicit'))

    def test_bad_profile_never_falls_back_to_the_default_one(self):
        for value, code in ((str(self.base / 'gone'), 'config-dir-missing'),
                            ('relative', 'config-dir-invalid')):
            with self.subTest(value=code):
                result = self.inspect(config_dir=value)
                self.assertIsNone(result['model'])
                self.warns(result, code)

    def test_environment_of_the_active_profile_is_labelled_for_another(self):
        env = {'ANTHROPIC_MODEL': 'env-model'}
        self.warns(self.inspect(env, config_dir=str(self.other)),
                   'process-environment-from-active-profile')
        self.quiet(self.inspect(env), 'process-environment-from-active-profile')

    def test_dormant_profile_uses_only_its_own_settings_env(self):
        self.agent('worker', 'model: haiku\n')
        self.write(self.other / 'settings.json', {'env': {
            'CLAUDE_CODE_SUBAGENT_MODEL': 'claude-sonnet-5', FORCE: '1'}})
        options = {'agent': 'worker', 'session_model': 'claude-opus-4-7'}
        active = self.spawn(**options)
        self.assertEqual((active['model'], active['control']), ('haiku', 'per-invocation'))
        dormant = self.spawn(config_dir=str(self.other), **options)
        self.assertEqual((dormant['model'], dormant['model_source'], dormant['control']),
                         ('claude-sonnet-5', 'settings-env-user', 'role-default'))
        self.assertNotIn(str(self.base), json.dumps(dormant))

    def test_digest_tracks_profile_and_relevant_settings_only(self):
        first = self.inspect()['config_digest']
        self.assertEqual(first, self.inspect({'UNRELATED': 'x'})['config_digest'])
        self.user({'model': 'user-model', 'theme': 'dark'})
        self.assertEqual(first, self.inspect()['config_digest'])
        self.user({'model': 'changed-model'})
        self.assertNotEqual(first, self.inspect()['config_digest'])
        self.user({'model': 'user-model', 'maxEffortLevel': 'low'})
        self.assertNotEqual(first, self.inspect()['config_digest'])
        self.user({'model': 'other-model'})
        self.assertNotEqual(self.inspect()['config_digest'],
                            self.inspect(config_dir=str(self.other))['config_digest'])


class AgentModelTests(ClaudeCase):
    def test_precedence_call_definition_environment_session(self):
        env = {'CLAUDE_CODE_SUBAGENT_MODEL': 'sub-model'}
        self.agent('pinned', 'model: "definition-model"  # note\n')
        self.agent('plain')
        self.agent('follows', 'model: inherit\n')
        cases = (({'agent': 'pinned', 'agent_model': 'haiku'}, 'haiku', 'per-call'),
                 ({'agent': 'pinned'}, 'definition-model', 'agent-definition-project'),
                 ({'agent': 'follows'}, 'main-model', 'agent-definition-project'),
                 ({'agent': 'plain'}, 'sub-model', 'environment'))
        for options, model, source in cases:
            with self.subTest(options=options):
                result = self.spawn(env, **options)
                self.assertEqual((result['model'], result['model_source']), (model, source))
                self.assertEqual(result['control'], 'per-invocation')
        result = self.spawn(agent='plain')
        self.assertEqual((result['model'], result['model_source']), ('main-model', 'session'))
        self.warns(self.spawn(env, agent='pinned'), 'subagent-precedence-version-dependent')

    def test_force_flag_wins_over_call_and_definition(self):
        self.agent('pinned', 'model: definition-model\n')
        env = {'CLAUDE_CODE_SUBAGENT_MODEL': 'sub-model', FORCE: '1'}
        for agent in ('pinned', 'Explore', 'Plan'):
            with self.subTest(agent=agent):
                result = self.spawn(env, agent=agent, agent_model='haiku')
                self.assertEqual((result['model'], result['control']),
                                 ('sub-model', 'role-default'))
                self.warns(result, 'subagent-model-forced', 'subagent-force-version-unknown')
                self.quiet(result, 'subagent-force-without-model')
        off = self.spawn({**env, FORCE: '0'}, agent='pinned')
        self.assertEqual((off['model'], off['control']), ('definition-model', 'per-invocation'))
        self.quiet(off, 'subagent-model-forced')
        fork = self.spawn(env, agent='fork')
        self.assertEqual((fork['model'], fork['control']), ('main-model', 'inherit-only'))

    def test_undocumented_force_names_change_nothing(self):
        self.agent('pinned', 'model: definition-model\n')
        base = {'CLAUDE_CODE_SUBAGENT_MODEL': 'sub-model'}
        expected = self.spawn(base, agent='pinned')
        for key in ('CLAUDE_CODE_FORCE_SUBAGENT_MODEL', 'CLAUDE_CODE_SUBAGENT_MODEL_FORCED',
                    'CLAUDE_CODE_SUBAGENT_MODEL_FORCE_ALL'):
            with self.subTest(key=key):
                self.assertEqual(self.spawn({**base, key: '1'}, agent='pinned'), expected)

    def test_force_alone_uses_the_main_model(self):
        self.agent('pinned', 'model: definition-model\n')
        for agent in ('pinned', 'Plan', 'general-purpose'):
            with self.subTest(agent=agent):
                result = self.spawn({FORCE: '1'}, agent=agent, agent_model='haiku')
                self.assertEqual((result['model'], result['model_source'], result['control']),
                                 ('main-model', 'session', 'role-default'))
                self.warns(result, 'subagent-model-forced', 'subagent-force-without-model')
        self.user({'env': {FORCE: '1'}})
        self.assertEqual(self.spawn(agent='pinned')['model'], 'main-model')
        self.user({'env': {FORCE: 1}})
        result = self.spawn(agent='pinned')
        self.assertEqual(result['model'], 'definition-model')
        self.warns(result, 'settings-env-invalid')

    def test_explore_default_is_unknown_not_the_main_model(self):
        for env, control in (({}, 'per-invocation'), ({FORCE: '1'}, 'role-default'),
                             ({'CLAUDE_CODE_SUBAGENT_MODEL': 'sub-model'}, 'per-invocation')):
            for session in ('main-model', None):
                with self.subTest(env=env, session=session):
                    result = self.spawn(env, agent='Explore', session_model=session,
                                        effort='high')
                    self.assertEqual((result['model'], result['model_source'], result['control']),
                                     (None, 'unknown', control))
                    self.assertEqual((result['effort'], result['effort_source']),
                                     (None, 'unknown'))
                    self.warns(result, 'explore-model-unknown')
        self.assertEqual(self.spawn(agent='Explore', agent_model='haiku')['model'], 'haiku')
        self.agent('Explore', 'model: definition-model\n')
        self.assertEqual(self.spawn(agent='Explore')['model'], 'definition-model')
        self.assertEqual(self.spawn({FORCE: '1'}, agent='Explore')['model'], 'main-model')

    def test_per_call_full_id_is_not_honoured(self):
        self.agent('pinned', 'model: definition-model\n')
        for value in ('full-model-id', 'inherit', 'sonnet[1m]'):
            with self.subTest(value=value):
                result = self.spawn(agent='pinned', agent_model=value)
                self.assertEqual(result['model'], 'definition-model')
                self.warns(result, 'per-call-model-needs-alias')

    def test_builtin_agents_and_fork(self):
        env = {'CLAUDE_CODE_SUBAGENT_MODEL': 'sub-model'}
        self.assertEqual(self.spawn(env, agent='Plan')['model'], 'main-model')
        self.assertEqual(self.spawn(env, agent='general-purpose')['model'], 'sub-model')
        result = self.spawn(env, agent='fork', agent_model='haiku')
        self.assertEqual((result['model'], result['control']), ('main-model', 'inherit-only'))

    def test_missing_definition_stays_unknown(self):
        result = self.spawn(agent='absent')
        self.assertEqual((result['model'], result['model_source']), (None, 'unknown'))
        self.warns(result, 'agent-definition-not-found')
        self.assertEqual(result['effort_source'], 'unknown')
        self.assertEqual(self.spawn(agent='absent', agent_model='opus')['model'], 'opus')

    def test_definition_scope_nesting_and_declared_name(self):
        self.agent('dup', 'model: user-def\n', self.home / '.claude/agents')
        self.assertEqual(self.spawn(agent='dup')['model_source'], 'agent-definition-user')
        self.agent('dup', 'model: root-def\n', self.project / '.claude/agents/team', 'x.md')
        nested = self.project / 'pkg'
        nested.mkdir()
        self.assertEqual(self.spawn(agent='dup', cwd=str(nested))['model'], 'root-def')
        self.agent('dup', 'model: near-def\n', nested / '.claude/agents')
        self.assertEqual(self.spawn(agent='dup', cwd=str(nested))['model'], 'near-def')
        self.agent('dup', 'model: twin-def\n', nested / '.claude/agents', 'twin.md')
        result = self.spawn(agent='dup', cwd=str(nested))
        self.assertIsNone(result['model'])
        self.warns(result, 'agent-definition-ambiguous')

    def test_alternate_profile_does_not_read_default_agents(self):
        self.agent('mine', 'model: user-def\n', self.home / '.claude/agents')
        other = self.base / 'other'
        other.mkdir()
        self.assertIsNone(self.spawn(agent='mine', config_dir=str(other))['model'])

    def test_unobserved_session_is_labelled(self):
        self.user({'model': 'user-model'})
        result = self.spawn(agent_model=None, session_model=None)
        self.assertEqual((result['model'], result['model_source']), ('user-model', 'settings-user'))
        self.warns(result, 'session-model-unobserved')


class ParentAliasTests(ClaudeCase):
    """A family alias on a definition or a call follows a parent of the same family."""
    PIN = {'ANTHROPIC_DEFAULT_OPUS_MODEL': 'claude-opus-5-5'}

    def test_same_family_keeps_the_parent_version(self):
        self.agent('worker', 'model: opus\n')
        for options in ({'agent': 'worker'}, {'agent_model': 'opus'}):
            for env in ({}, self.PIN):
                with self.subTest(options=options, env=env):
                    result = self.spawn(env, session_model='claude-opus-4-7', effort='high',
                                        **options)
                    self.assertEqual((result['model'], result['alias']),
                                     ('claude-opus-4-7', 'opus'))
                    self.assertEqual(result['effort'], 'high')
                    self.warns(result, 'alias-follows-parent-model')
                    self.quiet(result, 'session-effort-not-applied')

    def test_other_family_uses_the_alias_target(self):
        result = self.spawn(self.PIN, agent_model='opus', session_model='claude-sonnet-5')
        self.assertEqual(result['model'], 'claude-opus-5-5')
        result = self.spawn(agent_model='opus', session_model='claude-sonnet-5')
        self.assertEqual(result['model'], 'opus')
        self.warns(result, 'alias-resolution-unknown')
        self.quiet(result, 'alias-follows-parent-model')

    def test_full_id_and_new_cli_do_not_follow_the_parent(self):
        self.agent('exact', 'model: claude-opus-5-5\n')
        result = self.spawn(agent='exact', session_model='claude-opus-4-7')
        self.assertEqual(result['model'], 'claude-opus-5-5')
        result = self.inspect(self.PIN, model='opus', session_model='claude-opus-4-7')
        self.assertEqual(result['model'], 'claude-opus-5-5')
        self.quiet(result, 'alias-follows-parent-model')

    def test_unknown_parent_family_leaves_the_alias_unresolved(self):
        self.user({'model': 'claude-opus-4-7'})
        for session in ('main-model', 'opusplan', ARN, None):
            with self.subTest(session=session):
                result = self.spawn({**self.PIN, 'CLAUDE_CODE_USE_BEDROCK': '1'},
                                    agent_model='opus', session_model=session)
                self.assertEqual(result['model'], 'opus')
                self.warns(result, 'alias-parent-family-unknown', 'alias-resolution-unknown')
                self.assertNotIn('123456789012', json.dumps(result))

    def test_parent_alias_and_context_variant(self):
        result = self.spawn(self.PIN, agent_model='opus', session_model='opus')
        self.assertEqual(result['model'], 'claude-opus-5-5')
        self.agent('wide', 'model: opus[1m]\n')
        result = self.spawn(self.PIN, agent='wide', session_model='claude-opus-4-7')
        self.assertEqual(result['model'], 'opus[1m]')
        self.warns(result, 'alias-resolution-unknown')


class EffortTests(ClaudeCase):
    CATALOG = {'source': 'claude-sdk', 'data': [
        {'value': 'main-model', 'supportedEffortLevels': ['low', 'medium', 'high']},
        {'value': 'none-model', 'supportedEffortLevels': []}, {'value': 'quiet-model'}]}

    def test_main_precedence(self):
        self.user({'effortLevel': 'low'})
        self.assertEqual(self.inspect()['effort_source'], 'settings-user')
        self.assertEqual(self.inspect(effort='high')['effort'], 'high')
        result = self.inspect({'CLAUDE_CODE_EFFORT_LEVEL': 'medium'}, effort='high')
        self.assertEqual((result['effort'], result['effort_source']), ('medium', 'environment'))
        self.warns(result, 'effort-request-overridden')
        result = self.inspect({'CLAUDE_CODE_EFFORT_LEVEL': 'auto'}, effort='high')
        self.assertEqual((result['effort'], result['effort_source']), (None, 'environment'))
        self.warns(result, 'effort-auto')

    def test_agent_precedence(self):
        self.agent('deep', 'effort: high\n')
        self.agent('plain')
        env = {'CLAUDE_CODE_SUBAGENT_EFFORT': 'low'}
        self.assertEqual(self.spawn(env, agent='deep')['effort'], 'high')
        result = self.spawn(env, agent='deep', agent_effort='max')
        self.assertEqual((result['effort'], result['effort_source']), ('max', 'per-call'))
        self.warns(result, 'per-call-effort-version-unknown')
        self.assertEqual(self.spawn(env, agent='plain', effort='medium')['effort'], 'low')
        forced = self.spawn({**env, 'CLAUDE_CODE_EFFORT_LEVEL': 'xhigh'}, agent='deep',
                            agent_effort='max')
        self.assertEqual(forced['effort'], 'xhigh')
        self.warns(forced, 'effort-request-overridden')

    def test_session_effort_reaches_only_the_same_model(self):
        self.agent('plain')
        self.assertEqual(self.spawn(agent='plain', effort='medium')['effort'], 'medium')
        result = self.spawn(agent='plain', agent_model='haiku', effort='medium')
        self.assertEqual((result['effort'], result['effort_source']), (None, 'model-default'))
        self.warns(result, 'session-effort-not-applied')

    def test_unset_sends_no_effort_level(self):
        self.user({'effortLevel': 'low'})
        result = self.inspect({'CLAUDE_CODE_EFFORT_LEVEL': 'unset'}, effort='high')
        self.assertEqual((result['effort'], result['effort_source']), (None, 'environment'))
        self.warns(result, 'effort-auto', 'effort-request-overridden')
        self.quiet(result, 'effort-unrecognized')

    def test_setting_outside_the_documented_levels_is_not_reported_as_effort(self):
        for value in ('max', 'ultracode', 7, ['low']):
            with self.subTest(value=value):
                self.user({'effortLevel': value})
                result = self.inspect()
                self.assertEqual((result['effort'], result['effort_source']), (None, 'unknown'))
                self.warns(result, 'effort-setting-not-accepted')
        self.assertEqual(self.inspect(effort='max')['effort'], 'max')
        self.user({'effortLevel': 'xhigh'})
        self.assertEqual(self.inspect()['effort'], 'xhigh')

    def test_subagent_effort_does_not_reach_a_new_cli(self):
        env = {'CLAUDE_CODE_SUBAGENT_EFFORT': 'low'}
        self.assertEqual(self.inspect(env, effort='high')['effort'], 'high')
        self.assertIsNone(self.inspect(env)['effort'])

    def test_withheld_agent_model_does_not_take_the_session_effort(self):
        self.agent('private', f'model: {ARN}\n')
        result = self.spawn(agent='private', session_model=None, effort='high')
        self.assertEqual((result['model'], result['effort'], result['effort_source']),
                         (None, None, 'unknown'))
        self.warns(result, 'model-value-withheld')
        self.agent('follows', 'model: inherit\n')
        result = self.spawn(agent='follows', session_model=None, effort='high')
        self.assertEqual((result['model'], result['effort']), (None, 'high'))

    def test_visible_cap_limits_every_source(self):
        self.user({'maxEffortLevel': 'medium'})
        for env, options in (({}, {'effort': 'high'}),
                             ({'CLAUDE_CODE_EFFORT_LEVEL': 'high'}, {})):
            with self.subTest(env=env):
                result = self.inspect(env, model='main-model', catalog=self.CATALOG, **options)
                self.assertEqual((result['effort'], result['adjusted_effort']),
                                 ('high', 'medium'))
                self.warns(result, 'effort-capped')
        result = self.inspect(model='main-model', effort='low', catalog=self.CATALOG)
        self.assertEqual(result['adjusted_effort'], 'low')
        self.quiet(result, 'effort-capped')
        self.warns(self.inspect(), 'effort-cap-configured')
        for shared in ('low', 'turbo', 3):
            with self.subTest(shared=shared):
                self.shared({'maxEffortLevel': shared})
                result = self.inspect(model='main-model', effort='high', catalog=self.CATALOG)
                self.assertNotIn('adjusted_effort', result)
                self.warns(result, 'effort-cap-uncertain')

    def test_per_model_effort_settings_are_a_named_gap(self):
        self.quiet(self.inspect(), 'per-model-effort-unresolved')
        self.user({'effortLevel': 'low', 'modelSettings': {}})
        self.warns(self.inspect(), 'per-model-effort-unresolved')
        self.quiet(self.inspect(effort='high'), 'per-model-effort-unresolved')

    def test_catalog_caps_effort_and_keeps_unknown(self):
        result = self.inspect(model='main-model', effort='max', catalog=self.CATALOG)
        self.assertEqual((result['effort'], result['adjusted_effort']), ('max', 'high'))
        self.warns(result, 'effort-adjusted')
        result = self.inspect(model='main-model', effort='low', catalog=self.CATALOG)
        self.assertEqual(result['adjusted_effort'], 'low')
        self.quiet(result, 'effort-adjusted', 'effort-support-unknown')
        result = self.inspect(model='none-model', effort='low', catalog=self.CATALOG)
        self.assertIsNone(result['adjusted_effort'])
        self.warns(result, 'effort-unsupported')
        for model in ('quiet-model', 'absent-model'):
            result = self.inspect(model=model, effort='low', catalog=self.CATALOG)
            self.assertNotIn('adjusted_effort', result)
            self.warns(result, 'effort-support-unknown')

    def test_adjustment_names_the_settings_cap_the_catalog_or_both(self):
        catalog = {'source': 'cached', 'data': [
            {'value': 'main-model', 'supportedEffortLevels': ['low', 'medium', 'high']},
            {'value': 'low-model', 'supportedEffortLevels': ['low']},
            {'value': 'none-model', 'supportedEffortLevels': []}]}
        cases = ((None, 'main-model', 'max', 'high', 'catalog'),
                 (None, 'main-model', 'high', 'high', None),
                 (None, 'none-model', 'high', None, None),
                 ('medium', 'main-model', 'high', 'medium', 'settings-cap'),
                 ('medium', 'main-model', 'low', 'low', None),
                 ('high', 'low-model', 'medium', 'low', 'catalog'),
                 ('medium', 'low-model', 'high', 'low', 'settings-cap-and-catalog'))
        for cap, model, effort, adjusted, basis in cases:
            with self.subTest(cap=cap, model=model, effort=effort):
                self.user({'maxEffortLevel': cap})
                result = self.inspect(model=model, effort=effort, catalog=catalog)
                self.assertEqual((result['adjusted_effort'], result.get('adjusted_effort_basis')),
                                 (adjusted, basis))

    def test_visible_cap_does_not_need_catalog_support(self):
        self.user({'maxEffortLevel': 'medium'})
        for name, options in (('no catalog', {'model': 'main-model'}),
                              ('no row', {'model': 'absent-model', 'catalog': self.CATALOG}),
                              ('no levels', {'model': 'quiet-model', 'catalog': self.CATALOG}),
                              ('no model', {'catalog': self.CATALOG})):
            with self.subTest(name):
                result = self.inspect(effort='high', **options)
                self.assertEqual((result['effort'], result.get('adjusted_effort'),
                                  result.get('adjusted_effort_basis')), ('high', 'medium', 'settings-cap'))
                self.warns(result, 'effort-capped', 'effort-support-unknown')
                result = self.inspect(effort='low', **options)
                self.assertNotIn('adjusted_effort', result)

    def test_invalid_effort_is_not_echoed_or_replaced(self):
        self.user({'effortLevel': 'low'})
        result = self.inspect({'CLAUDE_CODE_EFFORT_LEVEL': 'high\x1b[31m'})
        self.assertIsNone(result['effort'])
        self.warns(result, 'effort-invalid')
        self.warns(self.inspect(effort='turbo'), 'effort-unrecognized')


class BlankEnvironmentTests(ClaudeCase):
    """A blank settings `env` entry over a value leaves that variable unknown."""
    CODES = ('environment-conflict', 'environment-blank-override')

    def blank(self, *keys, **settings):
        self.user({'env': dict.fromkeys(keys, ''), **settings})

    def test_hidden_model_is_unknown_not_the_lower_layer(self):
        self.blank('ANTHROPIC_MODEL', model='model-b')
        env = {'ANTHROPIC_MODEL': 'model-a'}
        for surface in ('claude-cli', 'delivery-controller'):
            with self.subTest(surface=surface):
                result = self.inspect(env, surface=surface)
                self.assertEqual((result['model'], result['model_source']),
                                 (None, 'settings-env-user'))
                self.assertIsNone(result['configured_model'])
                self.warns(result, *self.CODES)
                self.assertNotIn('model-a', json.dumps(result))
        self.assertEqual(self.inspect(env, model='asked-model')['model'], 'asked-model')

    def test_blank_between_settings_layers(self):
        self.user({'env': {'ANTHROPIC_MODEL': 'model-a'}})
        self.local({'env': {'ANTHROPIC_MODEL': '  '}})
        result = self.inspect()
        self.assertEqual((result['model'], result['model_source']), (None, 'settings-env-local'))
        self.warns(result, *self.CODES)

    def test_blank_that_hides_nothing_equals_an_absent_variable(self):
        self.user({'model': 'model-b'})
        expected = self.inspect()
        self.assertEqual(expected['model'], 'model-b')
        self.assertEqual(self.inspect({'ANTHROPIC_MODEL': ''}), expected)
        self.blank('ANTHROPIC_MODEL', model='model-b')
        for env in ({}, {'ANTHROPIC_MODEL': ' '}):
            with self.subTest(env=env):
                self.assertEqual(self.inspect(env), expected)
        self.user({'env': {'ANTHROPIC_MODEL': 'model-c'}})
        result = self.inspect({'ANTHROPIC_MODEL': ''})
        self.assertEqual(result['model'], 'model-c')
        self.quiet(result, *self.CODES)

    def test_hidden_effort_is_unknown_for_inherited_and_requested_effort(self):
        self.blank('CLAUDE_CODE_EFFORT_LEVEL', effortLevel='low')
        env = {'CLAUDE_CODE_EFFORT_LEVEL': 'max'}
        for inspect in (self.inspect, self.spawn):
            for options in ({}, {'effort': 'high'}):
                with self.subTest(inspect=inspect.__name__, options=options):
                    result = inspect(env, **options)
                    self.assertEqual((result['effort'], result['effort_source']),
                                     (None, 'unknown'))
                    self.warns(result, *self.CODES)

    def test_hidden_subagent_effort_is_unknown_unless_a_definition_wins(self):
        self.agent('plain')
        self.agent('deep', 'effort: high\n')
        self.blank('CLAUDE_CODE_SUBAGENT_EFFORT')
        env = {'CLAUDE_CODE_SUBAGENT_EFFORT': 'low'}
        result = self.spawn(env, agent='plain', effort='medium')
        self.assertEqual((result['effort'], result['effort_source']), (None, 'unknown'))
        self.warns(result, *self.CODES)
        self.assertEqual(self.spawn(env, agent='deep')['effort'], 'high')

    def test_hidden_alias_pin_leaves_the_alias_unresolved(self):
        self.blank('ANTHROPIC_DEFAULT_OPUS_MODEL')
        result = self.inspect({'ANTHROPIC_DEFAULT_OPUS_MODEL': 'pinned-o'}, model='opus')
        self.assertEqual(result['model'], 'opus')
        self.warns(result, 'alias-resolution-unknown', *self.CODES)

    def test_hidden_subagent_model_is_unknown_where_it_would_apply(self):
        self.agent('plain')
        self.agent('pinned', 'model: definition-model\n')
        self.blank('CLAUDE_CODE_SUBAGENT_MODEL')
        env = {'CLAUDE_CODE_SUBAGENT_MODEL': 'sub-model'}
        result = self.spawn(env, agent='plain', effort='high')
        self.assertEqual((result['model'], result['model_source'], result['effort_source']),
                         (None, 'settings-env-user', 'unknown'))
        self.warns(result, *self.CODES)
        self.assertEqual(self.spawn(env, agent='pinned')['model'], 'definition-model')
        self.assertEqual(self.spawn(env, agent='Plan')['model'], 'main-model')
        forced = self.spawn({**env, FORCE: '1'}, agent='pinned')
        self.assertEqual((forced['model'], forced['control']), (None, 'role-default'))

    def test_hidden_force_flag_leaves_model_and_control_unknown(self):
        self.agent('pinned', 'model: definition-model\n')
        self.blank(FORCE)
        env = {'CLAUDE_CODE_SUBAGENT_MODEL': 'sub-model', FORCE: '1'}
        result = self.spawn(env, agent='pinned', agent_model='haiku')
        self.assertEqual((result['model'], result['control']), (None, 'unknown'))
        self.warns(result, *self.CODES)
        self.quiet(result, 'subagent-model-forced')
        self.assertEqual(self.spawn(env, agent='fork')['model'], 'main-model')

    def test_hidden_provider_flag_names_no_provider(self):
        self.blank('CLAUDE_CODE_USE_VERTEX')
        for other in ({}, {'CLAUDE_CODE_USE_BEDROCK': '1'}):
            with self.subTest(other=other):
                result = self.inspect({'CLAUDE_CODE_USE_VERTEX': '1', **other})
                self.assertNotIn('provider_id', result)
                self.warns(result, 'provider-alias-may-differ', *self.CODES)

    def test_digest_records_the_blank_but_no_hidden_value(self):
        for key, first, second in (('ANTHROPIC_MODEL', 'model-a', SECRET),
                                   ('ANTHROPIC_BASE_URL', 'https://a.example', 'https://b.example')):
            with self.subTest(key=key):
                self.user({})
                absent = self.inspect()['config_digest']
                visible = self.inspect({key: first})['config_digest']
                self.blank(key)
                hidden = self.inspect({key: first})
                self.assertNotIn(hidden['config_digest'], (absent, visible))
                self.assertEqual(hidden, self.inspect({key: second}))


class RestrictionTests(ClaudeCase):
    def test_allowlist_merges_scopes_and_distinguishes_unknown(self):
        self.user({'availableModels': ['sonnet']})
        self.shared({'availableModels': ['exact-model', 'claude-opus-9']})
        for model, allowed in (('claude-sonnet-9', True), ('exact-model', True),
                               ('claude-opus-9-1', True), ('claude-haiku-9', False),
                               ('claude-opus-95', False), ('opus', None)):
            with self.subTest(model=model):
                result = self.inspect(model=model)
                self.assertIs(result['allowlisted'], allowed)
                self.assertEqual('model-not-in-allowlist' in result['warnings'], allowed is False)
        empty = self.base / 'empty'
        empty.mkdir()
        self.assertNotIn('allowlisted', self.inspect(cwd=str(empty), model='exact-model',
                                                     config_dir=str(empty)))

    def test_blocked_subagent_model_names_the_replacement_gap(self):
        self.user({'availableModels': ['sonnet']})
        result = self.spawn(agent_model='opus', session_model='claude-sonnet-5')
        self.assertEqual((result['model'], result['allowlisted']), ('opus', False))
        self.warns(result, 'model-not-in-allowlist', 'subagent-model-replacement-expected')
        self.quiet(self.spawn(agent_model='sonnet', session_model='claude-sonnet-5'),
                   'subagent-model-replacement-expected')
        self.quiet(self.inspect(model='opus'), 'subagent-model-replacement-expected')

    def test_malformed_allowlist_is_unknown_not_a_denial(self):
        for bad in ('sonnet', {'a': 1}, ['sonnet', 7]):
            with self.subTest(bad=bad):
                self.user({'availableModels': bad, 'fallbackModel': ['b']})
                result = self.inspect(model='claude-opus-4-7')
                self.assertNotIn('allowlisted', result)
                self.assertEqual(result['fallback'], ['b'])
                self.warns(result, 'allowlist-invalid')
                self.quiet(result, 'model-not-in-allowlist')

    def test_empty_allowlist_permits_only_default(self):
        self.user({'availableModels': []})
        self.assertIs(self.inspect(model='exact-model')['allowlisted'], False)
        self.assertIsNone(self.inspect(model='default')['allowlisted'])

    def test_fallback_chain_filters_resolves_dedupes_and_caps(self):
        self.user({'fallbackModel': ['never']})
        self.local({'fallbackModel': ['sonnet', 'pinned-s', 'blocked', 'b', 'c', 'd'],
                    'availableModels': ['sonnet', 'pinned-s', 'b', 'c', 'd']})
        result = self.inspect({'ANTHROPIC_DEFAULT_SONNET_MODEL': 'pinned-s'})
        self.assertEqual(result['fallback'], ['pinned-s', 'b', 'c'])
        self.warns(result, 'fallback-chain-configured', 'fallback-entry-dropped',
                   'fallback-scope-conflict')

    def test_disabling_access_fallback_is_recognised(self):
        env = {'CLAUDE_CODE_DISABLE_MODEL_ACCESS_FALLBACK': '1'}
        result = self.inspect(env)
        self.quiet(result, 'access-fallback-possible')
        self.warns(result, 'automatic-fallback-possible')
        self.user({'fallbackModel': ['b']})
        self.warns(self.inspect(env), 'fallback-chain-configured')

    def test_invalid_fallback_entry_is_reported(self):
        self.user({'fallbackModel': ['b', 7, SECRET]})
        result = self.inspect()
        self.assertEqual(result['fallback'], ['b'])
        self.warns(result, 'fallback-invalid')

    def test_override_is_flagged_without_its_target(self):
        self.user({'modelOverrides': {'exact-model': ARN}})
        result = self.inspect(model='exact-model')
        self.assertEqual(result['model'], 'exact-model')
        self.warns(result, 'model-override-applies')
        self.assertNotIn('123456789012', json.dumps(result))
        self.quiet(self.inspect(model='another-model'), 'model-override-applies')


class PrivacyTests(ClaudeCase):
    def test_sensitive_or_unsafe_values_are_never_returned(self):
        for value in (ARN, SECRET, 'someone@example.com', 'https://host.example/m', 'a\x1b[2J',
                      'a\nb', '/private/path', 'x' * 500, 7, ['m']):
            with self.subTest(value=str(value)[:20]):
                self.user({'model': value, 'apiKeyHelper': SECRET})
                for result in (self.inspect(), self.inspect(model=value),
                               self.spawn(session_model=value)):
                    self.assertIsNone(result['model'])
                    self.warns(result, 'model-value-withheld')
                    text = json.dumps(result)
                    for leaked in (SECRET, '123456789012', 'example', 'private', '\\u001b'):
                        self.assertNotIn(leaked, text)

    def test_output_contains_no_paths_or_credentials(self):
        self.agent('plain')
        result = self.spawn({'ANTHROPIC_API_KEY': SECRET}, agent='plain')
        text = json.dumps(result)
        self.assertNotIn(str(self.base), text)
        self.assertNotIn(SECRET, text)

    def test_private_alias_pin_keeps_the_alias(self):
        result = self.inspect({'ANTHROPIC_DEFAULT_OPUS_MODEL': ARN}, model='opus')
        self.assertEqual(result['model'], 'opus')
        self.warns(result, 'alias-pin-withheld')

    def test_nothing_is_written(self):
        self.user({'model': 'm'})
        before = sorted(self.base.rglob('*'))
        self.inspect()
        self.assertEqual(before, sorted(self.base.rglob('*')))


class CatalogTests(ClaudeCase):
    def test_sdk_rows_are_normalized(self):
        rows = [{'value': 'default', 'displayName': 'D\x1b'},
                {'value': 'm', 'displayName': 'M', 'supportedEffortLevels': ['low', 'max']},
                {'value': 'n', 'supportsEffort': False}]
        catalog = self.inspect(catalog={'source': 'claude-sdk', 'data': rows})['catalog']
        self.assertEqual((catalog['source'], catalog['default']), ('claude-sdk', 'default'))
        self.assertEqual(catalog['models']['m'], {'hidden': None, 'efforts': ['low', 'max'],
                                                  'upgrade': None, 'default_effort': None})
        self.assertIsNone(catalog['models']['default']['efforts'])
        self.assertEqual(catalog['models']['n']['efforts'], [])
        self.assertNotIn('D\x1b', json.dumps(catalog, ensure_ascii=False))
        self.assertEqual(self.inspect(catalog=catalog)['catalog'], catalog)

    def test_bad_catalogs_are_refused(self):
        row = {'value': 'm'}
        for bad in ({}, {'source': 'claude-sdk'}, {'source': 'claude-sdk', 'data': []}, 'text',
                    {'source': 'codex-app-server', 'data': [row]}, {'source': [], 'data': [row]},
                    {'source': 'claude-sdk', 'data': [row, row]}):
            with self.subTest(bad=bad):
                result = self.inspect(catalog=bad)
                self.assertIsNone(result['catalog'])
                self.warns(result, 'catalog-invalid')

    def test_unusable_rows_are_skipped_visibly(self):
        result = self.inspect(catalog={'source': 'claude-sdk', 'data': [
            {'value': 'm'}, {'value': ARN}, {'value': 'x', 'supportedEffortLevels': 'low'}, 3]})
        self.assertEqual(list(result['catalog']['models']), ['m'])
        self.warns(result, 'catalog-rows-skipped')

    def test_absent_catalog_is_not_an_empty_one(self):
        result = self.inspect()
        self.assertIsNone(result['catalog'])
        self.warns(result, 'catalog-missing')


class ProbeTests(ClaudeCase):
    def cli(self, body):
        path = self.write(self.base / 'bin/claude', '#!/bin/sh\n' + body)
        path.chmod(0o755)
        return str(path)

    def test_probe_calls_version_once_in_a_clean_environment(self):
        log = self.base / 'log'
        cli = self.cli(f'echo "$@|$HOME|$CLAUDE_CONFIG_DIR|$ANTHROPIC_API_KEY" >> "{log}"\n'
                       'echo "2.1.292 (Claude Code)"\n')
        result = self.inspect({'ANTHROPIC_API_KEY': SECRET}, cli=cli, probe=True)
        self.assertEqual(result['client_version'], '2.1.292')
        self.quiet(result, 'client-version-unknown')
        lines = log.read_text().splitlines()
        self.assertEqual(len(lines), 1)
        args, home, config, key = lines[0].split('|')
        self.assertEqual((args, key), ('--version', ''))
        self.assertNotIn(str(self.home), home + config)
        self.assertFalse(Path(home).exists())

    def test_no_execution_without_an_explicit_probe(self):
        log = self.base / 'log'
        cli = self.cli(f'touch "{log}"\n')
        self.inspect(cli=cli)
        self.inspect(cli=cli, probe='yes')
        self.assertFalse(log.exists())
        self.warns(self.inspect(probe=True), 'probe-needs-absolute-cli')
        self.warns(self.inspect(probe=True, cli='claude'), 'probe-needs-absolute-cli')

    def test_failed_probe_is_unknown(self):
        for body in ('exit 3\n', 'echo "hello 2.1.292"\n', 'echo "2.1.292 (Claude Code)"; exit 1\n',
                     f'echo "{SECRET}"\n'):
            with self.subTest(body=body[:12]):
                result = self.inspect(cli=self.cli(body), probe=True)
                self.assertIsNone(result['client_version'])
                self.warns(result, 'probe-failed', 'client-version-unknown')
                self.assertNotIn(SECRET, json.dumps(result))

    def test_version_or_help_text_never_implies_availability(self):
        for body, version in (('echo "2.1.292 (Claude Code)"\n', '2.1.292'),
                              ('echo "2.1.292 (Claude Code)"; echo "--model opus"\n', None),
                              ('echo "Usage: claude --model opus"\n', None)):
            with self.subTest(version=version, body=body[-20:]):
                result = self.inspect(cli=self.cli(body), probe=True, model='opus')
                self.assertEqual((result['client_version'], result['catalog']), (version, None))
                self.assertNotIn('allowlisted', result)
                self.warns(result, 'account-access-unobserved', 'alias-resolution-unknown')

    def test_force_needs_a_recent_client(self):
        self.agent('pinned', 'model: definition-model\n')
        env = {'CLAUDE_CODE_SUBAGENT_MODEL': 'sub-model', FORCE: '1'}
        for version, model in (('2.1.256', 'definition-model'), ('2.1.257', 'sub-model')):
            with self.subTest(version=version):
                cli = self.cli(f'echo "{version} (Claude Code)"\n')
                result = self.spawn(env, agent='pinned', cli=cli, probe=True)
                self.assertEqual(result['model'], model)
                self.assertEqual('subagent-force-unsupported' in result['warnings'],
                                 version == '2.1.256')
                self.quiet(result, 'subagent-force-version-unknown')

    def test_probe_timeout_is_bounded(self):
        with mock.patch.object(self.mc, 'PROBE_TIMEOUT', 0.3):
            self.warns(self.inspect(cli=self.cli('sleep 30\n'), probe=True), 'probe-failed')

    def test_per_call_effort_needs_a_recent_client(self):
        self.agent('deep', 'effort: low\n')
        for version, effort in (('2.1.291', 'low'), ('2.1.292', 'high'), ('2.2.0', 'high')):
            with self.subTest(version=version):
                cli = self.cli(f'echo "{version} (Claude Code)"\n')
                result = self.spawn(agent='deep', agent_effort='high', cli=cli, probe=True)
                self.assertEqual(result['effort'], effort)
                self.quiet(result, 'per-call-effort-version-unknown')


class IsolationTests(ClaudeCase):
    def test_isolated_interpreter_ignores_planted_modules(self):
        self.write(self.project / 'json.py', 'raise SystemExit(9)\n')
        code = ('import importlib.util as u, sys\n'
                's = u.spec_from_file_location("m", sys.argv[1])\n'
                'm = u.module_from_spec(s); s.loader.exec_module(m)\n'
                'r = m.inspect({"provider": "claude", "surface": "claude-cli", '
                '"home": sys.argv[2], "cwd": sys.argv[3], "model": "m"})\n'
                'print(r["model"])\n')
        done = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(MODULE),
                               str(self.home), str(self.project)], cwd=self.project,
                              env={'HOME': str(self.home)}, capture_output=True, text=True,
                              timeout=30)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, 'm'), done.stderr)


if __name__ == '__main__':
    unittest.main()
