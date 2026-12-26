"""Executable tests for scripts/run-checks.py.

Small disposable repositories hold a copy of the runner and a few test modules with known
outcomes. The partition case reads the actual suite and runs none of its tests.
"""
from __future__ import annotations

from collections import Counter
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / 'scripts/run-checks.py'
PASS, FAIL, USAGE, INCOMPLETE = 0, 1, 2, 3

GREEN = '''
    import unittest
    class Green(unittest.TestCase):
        def test_one(self): pass
        def test_two(self): pass
'''
MIXED = '''
    import unittest
    class Mixed(unittest.TestCase):
        def test_pass(self): pass
        def test_fail(self): self.fail('planted failure')
        def test_error(self): raise RuntimeError('planted error')
        @unittest.skip('planted skip')
        def test_skip(self): pass
        @unittest.expectedFailure
        def test_known(self): self.fail('known')
        @unittest.expectedFailure
        def test_surprise(self): pass
        def test_subtests(self):
            for value in range(3):
                with self.subTest(value=value):
                    self.assertEqual(value, 0)
'''


class RunnerFixture(unittest.TestCase):
    def setUp(self):
        made = tempfile.TemporaryDirectory()
        self.addCleanup(made.cleanup)
        self.base = Path(made.name).resolve()
        self.repo = self.base / 'repo'
        self.tests = self.repo / 'tests/codex'
        self.tests.mkdir(parents=True)
        (self.repo / 'scripts').mkdir()
        shutil.copy(SCRIPT, self.repo / 'scripts')
        self.home = self.base / 'home'
        self.home.mkdir()

    def write(self, name, source):
        path = self.tests / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(textwrap.dedent(source))

    def run_checks(self, *args, expect):
        env = dict(os.environ, HOME=str(self.home), CODEX_HOME=str(self.home / 'codex'))
        done = subprocess.run([sys.executable, str(self.repo / 'scripts/run-checks.py'), *args],
                              cwd=self.base, env=env, capture_output=True, text=True, timeout=60)
        output = done.stdout + done.stderr
        self.assertEqual(done.returncode, expect, output)
        return output


class Outcomes(RunnerFixture):
    def test_green_modules_pass_with_counts_and_timings(self):
        self.write('test_a.py', GREEN)
        self.write('test_b.py', GREEN)
        output = self.run_checks('standard', '--jobs', '2', expect=PASS)
        self.assertRegex(output, r'\[2/2\] PASS test_[ab] \d+\.\ds, 2 passed')
        self.assertIn('4 passed, 0 failed, 0 errors, 0 skipped, 0 not run', output)
        self.assertEqual(list(self.repo.rglob('__pycache__')), [])

    def test_mixed_outcomes_are_counted_per_test_and_fail(self):
        self.write('test_a.py', GREEN)
        self.write('test_mixed.py', MIXED)
        output = self.run_checks('standard', expect=FAIL)
        self.assertIn('PASS test_a ', output)
        self.assertIn('4 passed, 3 failed, 1 errors, 1 skipped, 0 not run', output)
        self.assertIn('Not passing: test_mixed', output)
        for text in ('planted failure', 'planted error', 'planted skip', 'unexpected success'):
            self.assertIn(text, output)

    def test_skipped_class_counts_each_test_and_a_run_of_only_skips_is_incomplete(self):
        self.write('test_a.py', GREEN)
        self.write('test_skips.py', '''
            import unittest
            class Skips(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise unittest.SkipTest('no tool')
                def test_one(self): pass
                def test_two(self): pass
        ''')
        output = self.run_checks('standard', expect=PASS)
        self.assertIn('2 passed, 0 failed, 0 errors, 2 skipped, 0 not run', output)
        self.assertRegex(output, r'(?m)^\[\d/2\] PASS test_a ')
        self.assertRegex(output, r'(?m)^\[\d/2\] SKIPPED test_skips .*0 passed.*2 skipped')
        self.assertRegex(output, r'(?m)^PASS 2 modules ')
        output = self.run_checks('focus', 'test_skips', expect=INCOMPLETE)
        self.assertRegex(output, r'(?m)^\[1/1\] SKIPPED test_skips .*0 passed.*2 skipped')
        self.assertRegex(output, r'(?m)^INCOMPLETE 1 modules ')
        self.assertNotIn('PASS', output)

    def test_module_with_a_pass_and_a_skip_is_shown_as_pass(self):
        self.write('test_a.py', '''
            import unittest
            class Partly(unittest.TestCase):
                def test_one(self): pass
                @unittest.skip('planted skip')
                def test_two(self): pass
        ''')
        output = self.run_checks('focus', 'test_a', expect=PASS)
        self.assertRegex(output, r'(?m)^\[1/1\] PASS test_a .*1 passed.*1 skipped')
        self.assertNotIn('SKIPPED', output)

    def test_skips_do_not_relabel_a_failed_or_incomplete_module(self):
        for label, expect, body in (
                ('FAIL', FAIL, "self.fail('planted failure')"),
                ('FAIL', FAIL, "raise RuntimeError('planted error')"),
                ('INCOMPLETE', INCOMPLETE, "self._outcome.result.stop(); self.skipTest('stop')")):
            with self.subTest(body=body):
                self.write('test_a.py', f'''
                    import unittest
                    class Order(unittest.TestCase):
                        @unittest.skip('planted skip')
                        def test_1_skip(self): pass
                        def test_2_body(self): {body}
                        def test_3_last(self): self.skipTest('planted skip')
                ''')
                output = self.run_checks('focus', 'test_a', expect=expect)
                self.assertRegex(output, rf'(?m)^\[1/1\] {label} test_a .*0 passed')
                self.assertNotIn('SKIPPED', output)

    def test_subtest_skips_mark_the_parent_skipped_and_never_not_run(self):
        self.write('test_a.py', '''
            import unittest
            class Skips(unittest.TestCase):
                def test_every_subtest_skipped(self):
                    for value in range(2):
                        with self.subTest(value=value): self.skipTest('planted skip')
                def test_one_subtest_skipped(self):
                    for value in range(3):
                        with self.subTest(value=value):
                            if value == 1: self.skipTest('planted middle skip')
        ''')
        self.write('test_b.py', '''
            import unittest
            class Green(unittest.TestCase):
                def test_subtests(self):
                    for value in range(2):
                        with self.subTest(value=value): pass
        ''')
        output = self.run_checks('standard', expect=PASS)
        self.assertIn('1 passed, 0 failed, 0 errors, 2 skipped, 0 not run', output)
        self.assertEqual(output.count(': planted skip'), 2, output)
        self.assertRegex(output, r'skip .*test_one_subtest_skipped.*value=1.*: planted middle skip')
        output = self.run_checks('focus', 'test_a', expect=INCOMPLETE)
        self.assertIn('0 passed, 0 failed, 0 errors, 2 skipped, 0 not run', output)

    def test_failure_or_error_beats_a_skip_in_the_same_test_in_any_order(self):
        self.write('test_a.py', '''
            import unittest
            class Order(unittest.TestCase):
                def play(self, *steps):
                    for step in steps:
                        with self.subTest(step=step):
                            if step == 'skip': self.skipTest('planted skip')
                            if step == 'fail': self.fail('planted failure')
                            if step == 'error': raise RuntimeError('planted error')
                def test_skip_then_fail(self): self.play('skip', 'fail', 'pass')
                def test_fail_then_skip(self): self.play('fail', 'skip', 'pass')
                def test_skip_then_error(self): self.play('skip', 'error')
                def test_error_then_skip(self): self.play('error', 'skip')
                def test_skip_then_body_failure(self):
                    self.play('skip')
                    self.fail('planted body failure')
        ''')
        output = self.run_checks('standard', expect=FAIL)
        self.assertIn('0 passed, 3 failed, 2 errors, 0 skipped, 0 not run', output)
        self.assertEqual(output.count(': planted skip'), 5, output)

    def test_subtest_skip_does_not_hide_a_test_that_never_ran(self):
        self.write('test_a.py', '''
            import unittest
            class Stops(unittest.TestCase):
                def test_one(self):
                    with self.subTest(): self.skipTest('planted skip')
                    self._outcome.result.stop()
                def test_two(self): pass
        ''')
        self.write('test_b.py', GREEN)
        output = self.run_checks('standard', expect=INCOMPLETE)
        self.assertIn('2 passed, 0 failed, 0 errors, 1 skipped, 1 not run', output)

    def test_broken_class_fixture_fails_and_shows_tests_that_never_ran(self):
        self.write('test_a.py', '''
            import unittest
            class Broken(unittest.TestCase):
                @classmethod
                def setUpClass(cls): raise RuntimeError('planted fixture error')
                def test_one(self): pass
                def test_two(self): pass
        ''')
        output = self.run_checks('standard', expect=FAIL)
        self.assertIn('0 passed, 0 failed, 1 errors, 0 skipped, 2 not run', output)
        self.assertIn('planted fixture error', output)

    def test_run_that_stops_early_is_incomplete(self):
        self.write('test_a.py', '''
            import unittest
            class Stops(unittest.TestCase):
                def test_one(self): self._outcome.result.stop()
                def test_two(self): pass
        ''')
        output = self.run_checks('standard', expect=INCOMPLETE)
        self.assertIn('1 passed, 0 failed, 0 errors, 0 skipped, 1 not run', output)

    def test_worker_that_exits_zero_without_a_result_fails(self):
        self.write('test_a.py', '''
            import os, unittest
            class Exits(unittest.TestCase):
                def test_one(self): os._exit(0)
        ''')
        output = self.run_checks('standard', expect=FAIL)
        self.assertIn('worker stopped without a result (exit 0)', output)

    def test_nonzero_worker_exit_after_green_tests_fails(self):
        self.write('test_a.py', '''
            import atexit, os, unittest
            atexit.register(lambda: os.environ.get('LATE') and os._exit(5))
            class Late(unittest.TestCase):
                def test_one(self): os.environ['LATE'] = '1'
        ''')
        self.assertIn('worker exit 5', self.run_checks('standard', expect=FAIL))


class Selection(RunnerFixture):
    def test_import_error_fails_the_group_and_not_an_unrelated_focus(self):
        self.write('test_a.py', GREEN)
        self.write('test_broken.py', 'import module_that_does_not_exist\n')
        output = self.run_checks('standard', expect=FAIL)
        self.assertIn('test modules failed to load', output)
        self.assertIn('module_that_does_not_exist', output)
        self.assertNotIn('start ', output)
        self.run_checks('focus', 'test_a', expect=PASS)

    def test_empty_selections_are_incomplete(self):
        self.run_checks('standard', expect=INCOMPLETE)
        self.write('test_a.py', GREEN)
        self.assertIn('shard 2/2 is empty',
                      self.run_checks('standard', '--shard', '2/2', expect=INCOMPLETE))
        self.write('test_empty.py', 'import unittest\n')
        self.assertIn('no tests selected in: test_empty',
                      self.run_checks('standard', expect=INCOMPLETE))

    def test_usage_errors(self):
        self.write('test_a.py', GREEN)
        self.assertIn('no such test module: test_typo',
                      self.run_checks('focus', 'test_a', 'test_typo', expect=USAGE))
        for args in (('focus',), ('standard', 'test_a'), ('focus', 'test_a', '--shard', '1/2'),
                     ('standard', '--shard', '0/2'), ('standard', '--shard', '3/2'),
                     ('standard', '--jobs', '0')):
            with self.subTest(args=args):
                self.run_checks(*args, expect=USAGE)

    def test_tests_that_only_normal_discovery_finds_make_the_group_incomplete(self):
        self.write('test_a.py', GREEN)
        self.run_checks('standard', '--list', expect=PASS)
        self.write('nested/__init__.py', '')
        self.write('nested/test_b.py', GREEN)
        self.assertIn('normal discovery has 4', self.run_checks('standard', expect=INCOMPLETE))

    def test_mutation_controls_run_in_full_only_and_must_report(self):
        self.write('test_a.py', GREEN)
        self.write('mutations.py', "print('PASS: planted control')\n")
        self.assertNotIn('mutation controls', self.run_checks('standard', expect=PASS))
        output = self.run_checks('full', expect=PASS)
        self.assertRegex(output, r'(?m)^\[\d/2\] PASS mutations .*1 mutation controls passed')
        self.write('mutations.py', '')
        self.assertIn('no mutation control ran', self.run_checks('full', expect=INCOMPLETE))
        self.write('mutations.py', "raise SystemExit('planted survivor')\n")
        self.assertIn('planted survivor', self.run_checks('full', expect=FAIL))


class Timings(RunnerFixture):
    """test_a has the most tests. Hand-written times make test_c the longest module."""

    def setUp(self):
        super().setUp()
        self.file = self.base / 'timings.json'
        self.write('test_a.py', GREEN)
        for name in ('test_b', 'test_c', 'test_d'):
            self.write(f'{name}.py', '''
                import unittest
                class One(unittest.TestCase):
                    def test_one(self): pass
            ''')

    def saved(self, **seconds):
        """Export from a real run, then replace the measured seconds with known ones."""
        self.file.unlink(missing_ok=True)
        self.run_checks('standard', '--save-timings', str(self.file), expect=PASS)
        data = json.loads(self.file.read_text())
        for name, value in seconds.items():
            data['modules'][name]['seconds'] = value
        self.file.write_text(json.dumps(data))
        return data

    def refuse(self, text, reason):
        self.file.write_text(text)
        output = self.run_checks('standard', '--use-timings', str(self.file), expect=USAGE)
        self.assertIn('cannot use timings', output)
        self.assertIn(reason, output)
        self.assertNotIn('start ', output)

    def test_export_holds_measured_seconds_for_every_module_and_is_opt_in(self):
        before = sorted(self.base.rglob('*'))
        output = self.run_checks('standard', expect=PASS)
        self.assertRegex(output, r'(?m)^Module times add up to \d+\.\ds with --jobs 1$')
        self.assertEqual(sorted(self.base.rglob('*')), before)
        self.write('test_b.py', '''
            import time, unittest
            class Slow(unittest.TestCase):
                def test_one(self): time.sleep(0.5)
        ''')
        self.run_checks('standard', '--jobs', '2', '--save-timings', str(self.file), expect=PASS)
        data = json.loads(self.file.read_text())
        self.assertEqual(sorted(data['modules']), ['test_a', 'test_b', 'test_c', 'test_d'])
        self.assertEqual(data['jobs'], 2)
        self.assertGreaterEqual(data['modules']['test_b']['seconds'], 0.5)
        self.run_checks('standard', '--use-timings', str(self.file), expect=PASS)

    def test_no_export_from_a_failed_or_incomplete_run(self):
        for expect, body in ((FAIL, "self.fail('planted failure')"),
                             (INCOMPLETE, 'self._outcome.result.stop()')):
            with self.subTest(body=body):
                self.write('test_b.py', f'''
                    import unittest
                    class Bad(unittest.TestCase):
                        def test_one(self): {body}
                        def test_two(self): pass
                ''')
                output = self.run_checks('standard', '--save-timings', str(self.file), expect=expect)
                self.assertIn('No timings saved because the run did not pass', output)
                self.assertFalse(self.file.exists())

    def test_export_that_cannot_be_written_after_the_run_is_incomplete(self):
        self.write('test_b.py', f'''
            import unittest
            from pathlib import Path
            class Late(unittest.TestCase):
                def test_one(self): Path({str(self.file)!r}).write_text('someone else')
        ''')
        output = self.run_checks('standard', '--save-timings', str(self.file), expect=INCOMPLETE)
        self.assertIn('the timings were not saved', output)
        self.assertEqual(self.file.read_text(), 'someone else')

    def test_option_misuse_is_refused_before_any_test(self):
        path = str(self.file)
        existing = self.base / 'existing.json'
        existing.write_text('keep')
        for args in (('standard', '--save-timings', path, '--shard', '1/2'),
                     ('standard', '--save-timings', path, '--list'),
                     ('standard', '--save-timings', str(existing)),
                     ('standard', '--save-timings', str(self.base / 'absent/timings.json')),
                     ('full', '--save-timings', path), ('full', '--use-timings', path),
                     ('smoke', '--use-timings', path), ('focus', 'test_a', '--save-timings', path),
                     ('standard', '--use-timings', path)):
            with self.subTest(args=args):
                self.assertNotIn('start ', self.run_checks(*args, expect=USAGE))
        self.assertEqual(existing.read_text(), 'keep')
        self.assertFalse(self.file.exists())

    def test_recorded_seconds_change_the_order_and_shards_and_keep_every_test(self):
        self.saved(test_a=1, test_b=2, test_c=9, test_d=3.5)
        use = ('--use-timings', str(self.file))

        def started(*args):
            return re.findall(r'(?m)^start  (\w+)$', self.run_checks('standard', *args, expect=PASS))

        self.assertEqual(started(), ['test_a', 'test_b', 'test_c', 'test_d'])
        self.assertEqual(started(*use), ['test_c', 'test_d', 'test_b', 'test_a'])
        self.assertEqual(started('--shard', '1/2'), ['test_a', 'test_d'])
        self.assertEqual(started('--shard', '1/2', *use), ['test_c'])
        self.assertEqual(started('--shard', '2/2', *use), ['test_d', 'test_b', 'test_a'])
        shown = [self.run_checks('standard', '--list', '--shard', f'{index}/2', *use, expect=PASS)
                 for index in (1, 2)]
        self.assertIn('Recorded time is 9.0s of 15.5s', shown[0])
        self.assertIn('Recorded time is 6.5s of 15.5s', shown[1])
        digests = [re.findall(r'Timings sha256 ([0-9a-f]{64})', text) for text in shown]
        self.assertEqual(len(digests[0]), 1)
        self.assertEqual(digests[0], digests[1])

    def test_recorded_seconds_do_not_hide_a_failure(self):
        self.saved()
        self.write('test_c.py', '''
            import unittest
            class One(unittest.TestCase):
                def test_one(self): self.fail('planted failure')
        ''')
        output = self.run_checks('standard', '--use-timings', str(self.file), expect=FAIL)
        self.assertIn('Not passing: test_c', output)

    def test_file_that_does_not_match_the_tests_is_refused(self):
        good = json.dumps(self.saved())
        self.run_checks('standard', '--list', '--use-timings', str(self.file), expect=PASS)

        def changed(edit):
            data = json.loads(good)
            edit(data)
            return json.dumps(data)

        entry = json.dumps(json.loads(good)['modules']['test_a'])
        cases = [
            ('not json', 'Expecting value'), ('[]', 'expected exactly'),
            (changed(lambda data: data.update(schema='other')), 'schema is not'),
            (changed(lambda data: data.update(extra=1)), 'expected exactly'),
            (changed(lambda data: data.update(modules=[])), 'modules is not an object'),
            (changed(lambda data: data['modules'].pop('test_b')), 'missing modules: test_b'),
            (changed(lambda data: data['modules'].update(test_z=data['modules']['test_a'])),
             'unknown modules: test_z'),
            (good.replace('"modules": {', f'"modules": {{"test_a": {entry}, ', 1),
             'duplicate name: test_a'),
            (changed(lambda data: data['modules']['test_a'].pop('tests')), 'needs exactly'),
        ]
        cases += [(changed(lambda data: data['modules']['test_a'].update(seconds=value)),
                   'test_a seconds is not a finite number above 0')
                  for value in (float('nan'), float('inf'), 0, -1, True, None, '1', 10 ** 400)]
        for text, reason in cases:
            with self.subTest(reason=reason, text=text[:60]):
                self.refuse(text, reason)
        with self.subTest('renamed test'):
            self.write('test_d.py', '''
                import unittest
                class One(unittest.TestCase):
                    def test_renamed(self): pass
            ''')
            self.refuse(good, 'stale module, its test list changed: test_d')
        with self.subTest('new module'):
            self.write('test_e.py', GREEN)
            self.refuse(good, 'missing modules: test_e')


class Isolation(RunnerFixture):
    def test_each_module_gets_its_own_empty_home_and_temp_directory(self):
        source = '''
            import os, tempfile, unittest
            from pathlib import Path
            class Isolated(unittest.TestCase):
                def test_places(self):
                    self.assertNotIn('CODEX_HOME', os.environ)
                    for place in (Path.home(), Path(tempfile.gettempdir())):
                        self.assertEqual(list(place.iterdir()), [])
                        (place / 'marker').write_text('used')
        '''
        self.write('test_a.py', source)
        self.write('test_b.py', source)
        self.run_checks('standard', '--jobs', '2', expect=PASS)
        self.assertEqual(list(self.home.iterdir()), [])


class ActualSuite(unittest.TestCase):
    def test_shards_partition_normal_discovery_including_bridges(self):
        spec = importlib.util.spec_from_file_location('run_checks_under_test', SCRIPT)
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        probe = '''
import json, sys, unittest
def ids(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite): yield from ids(item)
        else: yield item.id()
found = list(ids(unittest.defaultTestLoader.discover('tests/codex')))
open(sys.argv[1], 'w').write(json.dumps(found))
'''
        with tempfile.TemporaryDirectory() as made:
            output = Path(made) / 'ids.json'
            subprocess.run([sys.executable, '-B', '-c', probe, str(output)], cwd=ROOT, check=True,
                           capture_output=True, timeout=120)
            normal = Counter(json.loads(output.read_text()))
        units = runner.inventory()
        for total in (1, 2, 4, 7):
            with self.subTest(total=total):
                groups = [runner.shard(units, index, total) for index in range(1, total + 1)]
                names = [name for group in groups for name in group]
                self.assertEqual(sorted(names), sorted(units))
                self.assertEqual(Counter(test for group in groups for tests in group.values()
                                         for test in tests), normal)
                reordered = dict(reversed(units.items()))
                self.assertEqual(groups[0], runner.shard(reordered, 1, total))
                seconds = {name: 1 + rank % 5 for rank, name in enumerate(sorted(units))}
                timed = [name for index in range(1, total + 1)
                         for name in runner.shard(units, index, total, seconds)]
                self.assertEqual(sorted(timed), sorted(units))
        for bridge in ('delivery_test_resources.', 'delivery_test_model_policy.'):
            self.assertTrue(any(test.startswith(bridge) for test in normal), bridge)
        self.assertLessEqual(set(runner.SMOKE), set(units))


class ContinuousIntegration(unittest.TestCase):
    def test_full_discovery_stays_and_newer_interpreters_run_the_outcome_modules(self):
        workflow = yaml.safe_load((ROOT / '.github/workflows/validate.yml').read_text())
        steps = workflow['jobs']['codex-adapter']['steps']
        runs = [step.get('run', '') for step in steps]
        self.assertIn('.ci-codex-env/bin/python -m unittest discover -s tests/codex -v', runs)
        self.assertIn('.ci-codex-env/bin/python tests/codex/mutations.py', runs)
        targeted = ('python -B scripts/run-checks.py focus test_mission_outcome '
                    'test_outcome_receipts')
        versions = [before['with']['python-version'] for before, after in zip(steps, steps[1:])
                    if after.get('run') == targeted]
        self.assertEqual(versions, ['3.12', '3.14'])


if __name__ == '__main__':
    unittest.main()
