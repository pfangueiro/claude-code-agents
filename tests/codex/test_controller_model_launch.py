"""Offline checks of the optional model binding in the delivery controller's provider adapter.

Attempts run through the real shared lifecycle with a local fake provider executable in
disposable directories. No network, provider, account, credential or model is contacted.
"""
import dataclasses
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import test_controller_providers as base

providers, cp = base.providers, base.cp
MODEL, OTHER_MODEL = 'claude-test-4-1', 'claude-test-3-5'
CODEX_MODEL = 'gpt-test-5.1'
DIGESTS = {'policy_sha256': 'a' * 64, 'request_sha256': 'b' * 64,
           'capabilities_sha256': 'c' * 64, 'selection_sha256': 'd' * 64}
UNKNOWN = {'observed_model': None, 'observed_effort': None, 'executed_models': [],
           'configured_model': None, 'rerouted': False}


def binding(model=MODEL, effort=None, proof='request', **changes):
    return {'model': model, 'effort': effort, 'proof': proof, **DIGESTS, **changes}


def assistant(model):
    return {'type': 'assistant', 'session_id': 's-1',
            'message': {'model': model, 'content': [{'type': 'text', 'text': 'working'}]}}


def claude_run(*authors, configured=MODEL, **terminal):
    events = base.claude_events(**terminal)
    return [{**events[0], 'model': configured}, *map(assistant, authors), events[-1]]


class ModelCase(unittest.TestCase):
    def setUp(self):
        self.ws = base.Workspace(self)

    def invocation(self, provider='claude', model_binding=None):
        return dataclasses.replace(self.ws.invocation(provider), model_binding=model_binding)

    def attempt(self, provider='claude', model_binding=None):
        return providers.create_attempt(self.ws.attempts, self.invocation(provider, model_binding),
                                        timeout_seconds=20.0, term_grace_seconds=2.0, linger_seconds=0.5)

    def run_attempt(self, attempt, events, **plan):
        owned = self.ws.spawn(attempt, self.ws.plan(events=events, **plan)).release()
        base.run_to_settled(owned)
        return providers.finalize(attempt, owned)

    def observe(self, events, provider='claude', model_binding=None, **plan):
        attempt = self.attempt(provider, model_binding)
        self.run_attempt(attempt, events, **plan)
        return providers.model_observation(attempt)

    def assert_code(self, code, call, *args, **kwargs):
        with self.assertRaises(providers.ProviderError) as ctx:
            call(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code)
        self.assertEqual(str(ctx.exception), code)


class LaunchTests(ModelCase):
    def test_flags_are_exact_and_only_added_for_a_binding(self):
        exe, work = str(self.ws.exe), str(self.ws.work)
        claude = (exe, '-p', '--output-format', 'stream-json', '--verbose')
        cases = (
            ('claude', None, claude),
            ('claude', binding(), (*claude, '--model', MODEL)),
            ('claude', binding(effort='max'), (*claude, '--model', MODEL, '--effort', 'max')),
            ('codex', None, (exe, 'exec', '--json', '-C', work, '-')),
            ('codex', binding(CODEX_MODEL), (exe, 'exec', '--json', '-C', work, '--model', CODEX_MODEL, '-')),
            ('codex', binding(CODEX_MODEL, 'high'),
             (exe, 'exec', '--json', '-C', work, '--model', CODEX_MODEL, '--effort', 'high', '-')),
            ('codex', binding(CODEX_MODEL, 'max'),
             (exe, 'exec', '--json', '-C', work, '--model', CODEX_MODEL, '--effort', 'max', '-')),
        )
        for provider, selected, argv in cases:
            with self.subTest(provider=provider, selected=selected is not None):
                default = providers.build_launch(self.invocation(provider))
                spec = providers.build_launch(self.invocation(provider, selected))
                self.assertEqual(spec.argv, argv)
                self.assertEqual((spec.cwd, spec.selector, spec.stdin),
                                 (default.cwd, default.selector, default.stdin))

    def test_binding_is_snapshotted_and_read_only(self):
        selected = binding()
        invocation = self.invocation(model_binding=selected)
        selected['model'] = '--dangerous'
        self.assertEqual(providers.build_launch(invocation).argv[-1], MODEL)
        with self.assertRaises(TypeError):
            invocation.model_binding['model'] = OTHER_MODEL

    def test_versioned_ids_are_accepted(self):
        for model in ('gpt-5.1-codex', 'claude-test-4@20250514', 'us.vendor.claude-test-4-v1:0'):
            with self.subTest(model=model):
                self.assertIn(model, providers.build_launch(self.invocation(model_binding=binding(model))).argv)

    def test_unsafe_or_moving_model_ids_are_refused_before_any_file(self):
        for model in ('', '--model', '-m4', 'opus', 'sonnet', 'opusplan', 'default', 'claude-4-latest',
                      'claude-4@default', 'opus-4[1m]', '/tmp/model-4', '../model-4', 'vendor/model-4',
                      'model 4', 'model-4\n', 'model-4;id', 'arn:aws:model-4', 'm4' * 70, 4, None):
            with self.subTest(model=model):
                self.assert_code('model-id-not-concrete', self.attempt, 'claude', binding(model))
        self.assertEqual(list(self.ws.attempts.iterdir()), [])

    def test_malformed_bindings_are_refused(self):
        incomplete = binding()
        del incomplete['request_sha256']
        cases = {
            'missing-key': incomplete, 'extra-key': binding(argv='--x'), 'empty': {},
            'list': [binding()], 'text': 'model-4', 'proof': binding(proof='verified'),
            'proof-type': binding(proof=['served']), 'digest-case': binding(policy_sha256='A' * 64),
            'digest-newline': binding(policy_sha256='a' * 64 + '\n'), 'digest-null': binding(policy_sha256=None),
        }
        for name, selected in cases.items():
            with self.subTest(name):
                self.assert_code('model-binding-invalid', self.attempt, 'claude', selected)

    def test_effort_is_a_closed_set_per_provider(self):
        # The checked Codex client sends ultra as xhigh, so a bound ultra would not be the level run.
        for provider, effort in (('claude', 'auto'), ('claude', 'minimal'), ('claude', 'ultra'),
                                 ('codex', 'ultra'), ('codex', 'none'), ('codex', 'auto'), ('codex', 'MAX'),
                                 ('codex', '--yolo'), ('claude', ''), ('claude', ['high'])):
            with self.subTest(provider=provider, effort=effort):
                self.assert_code('model-effort-unsupported', self.attempt, provider, binding(effort=effort))

    def test_proof_that_no_stream_can_give_is_refused_before_launch(self):
        for provider, selected in (('codex', binding(CODEX_MODEL, proof='served')),
                                   ('codex', binding(CODEX_MODEL, 'max', proof='served')),
                                   ('claude', binding(effort='high', proof='served'))):
            with self.subTest(provider=provider):
                self.assert_code('model-proof-unobservable', self.attempt, provider, selected)
        providers.build_launch(self.invocation(model_binding=binding(proof='served')))


class AssociationTests(ModelCase):
    def rewrite(self, attempt, mutate):
        path = attempt / providers.ASSOCIATION_FILE
        record = json.loads(path.read_text())
        mutate(record)
        base.write_private(path, json.dumps(record).encode())

    def test_unbound_attempt_keeps_the_v2_record_and_layout(self):
        attempt = self.attempt()
        record = json.loads((attempt / providers.ASSOCIATION_FILE).read_text())
        self.assertEqual(record['schema'], 'sdlc-controller/provider-association/v2')
        self.assertEqual(set(record), {'schema', 'attemptId', 'provider', 'executable', 'cwd', 'configDir',
                                       'prompt', 'tmpDir', 'createdAt'})
        self.assertEqual({path.name for path in attempt.iterdir()}, {'provider.json', 'tmp', 'process'})
        self.assertIsNone(providers.read_model_binding(attempt))
        self.assertTrue(self.run_attempt(attempt, base.claude_events()).execution_admitted)

    def test_bound_attempt_runs_exact_flags_and_survives_reload(self):
        for provider, selected, events in (
                ('claude', binding(effort='high'), claude_run(MODEL)),
                ('codex', binding(CODEX_MODEL, 'high'), base.codex_events()),
                ('codex', binding(CODEX_MODEL, 'max'), base.codex_events())):
            with self.subTest(provider=provider, effort=selected['effort']):
                attempt = self.attempt(provider, selected)
                record = json.loads((attempt / providers.ASSOCIATION_FILE).read_text())
                self.assertEqual(record['schema'], 'sdlc-controller/provider-association/v3')
                self.assertEqual(record['modelBinding'], selected)
                self.assertEqual(providers.read_model_binding(attempt), selected)
                seen = self.ws.root / f'{attempt.name}-seen.json'
                outcome = self.run_attempt(attempt, events, record=str(seen))
                self.assertTrue(outcome.execution_admitted, outcome.reasons)
                self.assertEqual(json.loads(seen.read_text())['argv'],
                                 list(providers.build_launch(self.invocation(provider, selected)).argv))
                self.assertEqual(providers.read_model_binding(attempt), selected)
                self.assertTrue(providers.assess(attempt).execution_admitted)

    def test_any_changed_binding_field_blocks_read_and_launch(self):
        marker = self.ws.root / 'provider-ran'
        env = self.ws.plan(events=claude_run(MODEL), marker=str(marker))
        changes = {'model': OTHER_MODEL, 'effort': 'low', 'proof': 'served', **dict.fromkeys(DIGESTS, 'e' * 64)}
        for key, value in changes.items():
            with self.subTest(key):
                attempt = self.attempt(model_binding=binding())
                self.rewrite(attempt, lambda record: record['modelBinding'].update({key: value}))
                self.assert_code('intent-association-mismatch', providers.read_model_binding, attempt)
                self.assert_code('intent-association-mismatch', providers.spawn, attempt, environment=env)
        self.assertFalse(marker.exists())

    def test_binding_cannot_be_added_removed_or_malformed(self):
        def remove(record):
            del record['modelBinding']
            record['schema'] = providers.SCHEMA_ASSOCIATION

        def add(record):
            record.update(schema=providers.SCHEMA_ASSOCIATION_MODEL, modelBinding=binding())

        mismatch, invalid = 'intent-association-mismatch', 'association-invalid'
        cases = (
            ('removed', binding(), remove, mismatch),
            ('added', None, add, mismatch),
            ('v2-with-binding', None, lambda record: record.update(modelBinding=binding()), invalid),
            ('v3-without-binding', binding(), lambda record: record.pop('modelBinding'), invalid),
            ('v3-null', binding(), lambda record: record.update(modelBinding=None), invalid),
            ('flag', binding(), lambda record: record['modelBinding'].update(model='--yolo-4'), invalid),
        )
        for name, selected, mutate, code in cases:
            with self.subTest(name):
                attempt = self.attempt(model_binding=selected)
                self.rewrite(attempt, mutate)
                self.assert_code(code, providers.read_model_binding, attempt)

    def test_altered_argv_in_the_intent_is_refused(self):
        attempt = self.attempt(model_binding=binding())
        path = providers.process_attempt(attempt) / cp.INTENT
        intent = json.loads(path.read_text())
        intent['argv'][-1] = OTHER_MODEL
        base.write_private(path, json.dumps(intent).encode())
        self.assert_code('intent-association-mismatch', providers.read_model_binding, attempt)

    def test_change_after_the_run_leaves_no_usable_identity(self):
        attempt = self.attempt(model_binding=binding())
        self.run_attempt(attempt, claude_run(MODEL))
        self.assertEqual(providers.model_observation(attempt)['observed_model'], MODEL)
        self.rewrite(attempt, lambda record: record['modelBinding'].update(selection_sha256='e' * 64))
        self.assertFalse(providers.assess(attempt).execution_admitted)
        self.assertEqual(providers.model_observation(attempt),
                         {**UNKNOWN, 'reasons': ['intent-association-mismatch']})

    def test_consistent_rewrite_of_both_files_after_the_run_is_refused(self):
        attempt = self.attempt(model_binding=binding())
        self.run_attempt(attempt, claude_run(MODEL))
        self.rewrite(attempt, lambda record: record['modelBinding'].update(selection_sha256='e' * 64))
        association = json.loads((attempt / providers.ASSOCIATION_FILE).read_text())
        directory = Path(providers._derived_launch(association)[2]['model'])
        directory.mkdir(mode=0o700)
        info = directory.stat()
        path = providers.process_attempt(attempt) / cp.INTENT
        intent = json.loads(path.read_text())
        intent['bindings']['model'] = {'path': str(directory), 'device': info.st_dev, 'inode': info.st_ino}
        base.write_private(path, json.dumps(intent).encode())
        observation = providers.model_observation(attempt)
        self.assertIsNone(observation['observed_model'])
        self.assertTrue(observation['reasons'])
        self.assertFalse(providers.assess(attempt).execution_admitted)


class ObservationTests(ModelCase):
    def test_one_authoring_model_is_observed(self):
        observation = self.observe(claude_run(MODEL, MODEL, modelUsage={MODEL: {}}), model_binding=binding())
        self.assertEqual(observation, {**UNKNOWN, 'observed_model': MODEL, 'executed_models': [MODEL],
                                       'configured_model': MODEL, 'reasons': []})

    def test_init_model_alone_is_never_served_identity(self):
        self.assertEqual(self.observe(claude_run()),
                         {**UNKNOWN, 'configured_model': MODEL, 'reasons': []})
        observation = self.observe(claude_run(modelUsage={OTHER_MODEL: {}}))
        self.assertIsNone(observation['observed_model'])
        self.assertEqual(observation['reasons'], ['usage-without-executed-model'])

    def test_conflicting_identity_is_reported(self):
        cases = {
            'mixed': (claude_run(MODEL, OTHER_MODEL), None, 'configured-model-differs'),
            'auxiliary-usage': (claude_run(MODEL, modelUsage={MODEL: {}, OTHER_MODEL: {}}), MODEL,
                                'observed-model-usage-differs'),
            'served-other-model': (claude_run(OTHER_MODEL), OTHER_MODEL, 'configured-model-differs'),
            'unusable-id': (claude_run(MODEL, '<synthetic>'), None, 'observed-model-unrecognized'),
        }
        for name, (events, observed, reason) in cases.items():
            with self.subTest(name):
                observation = self.observe(events)
                self.assertEqual(observation['observed_model'], observed)
                self.assertIn(reason, observation['reasons'])

    def test_codex_identity_stays_unknown_and_prose_is_ignored(self):
        claim = 'I am running as gpt-other-9. model/rerouted fallback model'
        self.assertEqual(self.observe(base.codex_events(claim), 'codex', binding(CODEX_MODEL, 'high')),
                         {**UNKNOWN, 'reasons': []})

    def test_structured_reroute_events_are_reported(self):
        codex, claude = base.codex_events(), claude_run(MODEL)
        cases = (('codex', {'type': 'model.rerouted'}, codex),
                 ('codex', {'type': 'item.completed', 'item': {'type': 'model_reroute'}}, codex),
                 ('claude', {'type': 'system', 'subtype': 'model_fallback'}, claude))
        for provider, event, events in cases:
            with self.subTest(event=event):
                observation = self.observe(base.before_terminal(events, event), provider)
                self.assertTrue(observation['rerouted'])
                self.assertEqual(observation['reasons'], ['model-rerouted'])

    def test_incomplete_or_ambiguous_streams_carry_a_reason(self):
        repeated = '{"type":"assistant","message":{"model":"%s","model":"%s"}}' % (OTHER_MODEL, MODEL)
        cases = (('missing-terminal', claude_run(MODEL)[:-1], {}),
                 ('stream-identity-malformed', base.before_terminal(claude_run(MODEL), repeated), {}),
                 ('execution-not-successful', claude_run(MODEL), {'exit': 3}),
                 ('execution-not-successful', claude_run(MODEL, subtype='error_during_execution', is_error=True), {}))
        for reason, events, plan in cases:
            with self.subTest(reason=reason):
                self.assertIn(reason, self.observe(events, **plan)['reasons'])

    def test_unfinished_or_altered_evidence_yields_no_identity(self):
        attempt = self.attempt(model_binding=binding())
        self.assertEqual(providers.model_observation(attempt), {**UNKNOWN, 'reasons': ['lifecycle-prepared']})
        self.run_attempt(attempt, claude_run(OTHER_MODEL))
        stdout = providers.process_attempt(attempt) / cp.STDOUT
        base.write_private(stdout, stdout.read_bytes().replace(OTHER_MODEL.encode(), MODEL.encode()))
        # The shared lifecycle check already refuses a log that differs from its recorded hash.
        self.assertEqual(providers.model_observation(attempt), {**UNKNOWN, 'reasons': ['lifecycle-corrupt']})


class IsolatedImportTests(unittest.TestCase):
    def test_siblings_load_by_path_and_the_policy_only_on_use(self):
        """Isolated mode, with planted look-alikes in the working directory."""
        probe = (
            'import importlib.util, sys\n'
            'spec = importlib.util.spec_from_file_location("adapter", sys.argv[1])\n'
            'module = importlib.util.module_from_spec(spec)\n'
            'sys.modules["adapter"] = module\n'
            'spec.loader.exec_module(module)\n'
            'assert module.POLICY_MODULE_NAME not in sys.modules\n'
            'policy = module._load_sibling(module.POLICY_MODULE_NAME, module.POLICY_MODULE_PATH)\n'
            'print(policy.__file__)\n')
        cwd = Path(tempfile.mkdtemp(prefix='model-launch-')).resolve()
        self.addCleanup(shutil.rmtree, cwd, True)
        for name in ('model_policy.py', 'controller_process.py', 'controller_inputs.py'):
            (cwd / name).write_text('raise SystemExit("planted")\n')
        result = subprocess.run([sys.executable, '-I', '-B', '-c', probe, str(base.MODULE_PATH)], cwd=cwd,
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), str(base.MODULE_PATH.with_name('model_policy.py')))


if __name__ == '__main__':
    unittest.main()
