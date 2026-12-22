"""Packaging checks for cross-domain, outcome-first mission guidance in both editions.

Offline only. Reads canonical Claude sources and builds the Codex edition in memory with
framework.build(). Nothing is installed, no provider is called and no account is touched.
These checks catch a regressed or missing instruction. They do not measure whether an agent
follows it, so they make no efficacy claim.

Integration dependency: `OutcomeResources` requires the separately owned
`delivery/references/outcome.md`, `delivery/scripts/outcome.py` and
`delivery/scripts/worker_pool.py` to exist in the tree.
"""
from pathlib import Path
import posixpath
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'codex'))
import framework as f

DELIVERY = '.claude/skills/delivery'
ACCEPTANCE = f'{DELIVERY}/references/acceptance-by-task.md'
CONTRACT = f'{DELIVERY}/references/task-contract.md'
SKILL = f'{DELIVERY}/SKILL.md'
EXECUTE = '.claude/skills/execute/SKILL.md'
EXECUTE_CODEX = 'codex/overrides/execute.md'
QUALITY_GATE = '.claude/commands/quality-gate.md'
RULES = {name: f'.claude/rules/{name}.md' for name in ('user-experience', 'delivery', 'verification')}
MISSIONS_HEADING = '## Missions beyond code'
READINESS_HEADING = '## Capability readiness'
SHIPPED = '.agents/skills/sdlc-delivery/'
POOL_HEADING = '## Worker pool (opt-in)'


def source(rel: str) -> str:
    return (ROOT / rel).read_text()


def flat(text: str) -> str:
    """Collapse wrapping so a check does not depend on line breaks."""
    return re.sub(r'\s+', ' ', text)


def section(rel: str, heading: str) -> str:
    match = re.search(rf'^{re.escape(heading)}\n(.*?)(?=^## |\Z)', source(rel), re.M | re.S)
    return flat(match[1]) if match else ''


class MissionAcceptance(unittest.TestCase):
    """acceptance-by-task stays the one canonical home and now covers non-code missions."""

    def setUp(self):
        self.missions = section(ACCEPTANCE, MISSIONS_HEADING)

    def test_section_exists_and_covers_every_domain(self):
        self.assertTrue(self.missions, f'{MISSIONS_HEADING} missing from {ACCEPTANCE}')
        for kind in ('Creative', 'Research', 'Operations', 'Other'):
            self.assertIn(f'| {kind} |', self.missions)

    def test_existing_profiles_and_vocabulary_are_kept(self):
        text = source(ACCEPTANCE)
        for kind in ('Feature', 'Bug fix', 'Refactor', 'Performance', 'Support investigation', 'Deployment'):
            self.assertIn(f'| {kind} |', text)
        for term in ('INCOMPLETE', 'NOT_APPLICABLE', '## Security review', '## Selecting checks',
                     '## One plan, one owner per check', '## Freezing and new heads'):
            self.assertIn(term, text)

    def test_intent_substitution_examples(self):
        # Concrete intent-versus-substitution and wrong-but-plausible examples, not an abstract rule.
        self.assertRegex(self.missions, r'[Ss]ubstitut')
        self.assertRegex(self.missions, r'wrong but plausible|plausible but wrong')
        self.assertGreaterEqual(self.missions.count('→'), 3, 'needs several asked → delivered examples')

    def test_content_not_container(self):
        self.assertIn('container', self.missions)
        self.assertRegex(self.missions, r'open|read|play|render')

    def test_independent_verdict_precedes_producer_claims(self):
        self.assertRegex(self.missions, r'independent verdict.{0,80}before.{0,40}producer')

    def test_unknowns_denominators_warnings_and_taste(self):
        self.assertRegex(self.missions, r'[Uu]nknown requirements? stays? unresolved')
        self.assertIn('denominator', self.missions)
        self.assertRegex(self.missions, r'[Ww]arning.{0,60}disposition')
        self.assertRegex(self.missions, r'taste.{0,80}unknown')

    def test_subjective_slice_and_fail_not_downgraded(self):
        self.assertRegex(self.missions, r'representative slice')
        self.assertRegex(self.missions, r'actual FAIL.{0,60}never.{0,40}INCOMPLETE')

    def test_no_engineering_ceremony_for_non_code(self):
        self.assertRegex(self.missions, r'engineering ceremony')
        self.assertRegex(self.missions, r'[Rr]ead-only questions')

    def test_no_invented_efficacy(self):
        for text in (self.missions, section(ACCEPTANCE, READINESS_HEADING)):
            self.assertNotRegex(text, r'\bguarantee[sd]?\b(?! nothing)')


class CapabilityReadiness(unittest.TestCase):
    def setUp(self):
        self.readiness = section(ACCEPTANCE, READINESS_HEADING)

    def test_real_check_per_profile_and_capability(self):
        self.assertTrue(self.readiness, f'{READINESS_HEADING} missing from {ACCEPTANCE}')
        self.assertRegex(self.readiness, r'per profile.{0,40}per material capability')
        self.assertIn('benign', self.readiness)
        self.assertRegex(self.readiness, r'actual runtime init')

    def test_fallback_and_missing_capability(self):
        self.assertRegex(self.readiness, r'procedural fallback.{0,80}evidence')
        self.assertRegex(self.readiness, r'missing required capability.{0,40}INCOMPLETE')

    def test_cli_and_accounts(self):
        self.assertRegex(self.readiness, r'direct CLI.{0,80}not a native workflow')
        self.assertRegex(self.readiness, r'[Nn]ever auto-discover accounts')
        # The only discovery path is the owner-requested pool, and readiness still applies to it.
        self.assertRegex(self.readiness, r'[Oo]wner-requested.{0,80}worker_pool\.py')


class CompletionRecord(unittest.TestCase):
    def test_delivery_skill_requires_check_for_substantial_work(self):
        text = flat(source(SKILL))
        self.assertIn('scripts/outcome.py check', text)
        self.assertRegex(text, r'[Ss]imple lookups?')
        self.assertIn('references/outcome.md', text)

    def test_contract_and_report_record_it(self):
        text = flat(source(CONTRACT))
        for field in ('**Intent:**', '**Unknowns:**', '**Readiness:**', '**Completion record:**'):
            self.assertIn(field, text)
        self.assertIn('scripts/outcome.py check', text)

    def test_acceptance_links_outcome_resource(self):
        self.assertIn('](outcome.md)', source(ACCEPTANCE))

    def test_execute_guides_gate_report_on_record(self):
        for rel in (EXECUTE, EXECUTE_CODEX):
            with self.subTest(rel=rel):
                text = flat(source(rel))
                self.assertIn('outcome.py check', text)
                self.assertRegex(text, r'creative|research|operations')


class ProportionalDefaults(unittest.TestCase):
    """Non-code and read-only work stays light, and default roles are unchanged."""

    def test_user_experience_covers_any_mission(self):
        text = flat(source(RULES['user-experience']))
        for domain in ('code', 'creative', 'research', 'operations'):
            self.assertIn(domain, text)
        self.assertRegex(text, r'engineering ceremony')
        self.assertRegex(text, r'taste.{0,80}unknown')

    def test_default_roles_and_routine_decisions_unchanged(self):
        text = flat(source(RULES['delivery']))
        self.assertIn('Default roles: Codex coordinates and independently verifies; an actual Claude '
                      'execution implements.', text)
        self.assertIn('Read-only questions, explanations and lookups do not launch workers.', text)
        ux = flat(source(RULES['user-experience']))
        self.assertIn('Make reasonable, reversible implementation choices', ux)

    def test_verification_and_quality_gate_point_to_canonical(self):
        for rel in (RULES['verification'], QUALITY_GATE):
            with self.subTest(rel=rel):
                text = flat(source(rel))
                self.assertIn('acceptance-by-task.md', text)
                self.assertIn('denominator', text)
                self.assertRegex(text, r'[Ww]arning.{0,60}disposition')
                self.assertIn('outcome.py check', text)
                self.assertRegex(text, r'container')
                self.assertRegex(text, r'actual FAIL.{0,60}never.{0,40}INCOMPLETE')

    def test_full_completion_claims_gated_but_lookups_stay_light(self):
        for rel in (RULES['delivery'], RULES['verification'], RULES['user-experience']):
            with self.subTest(rel=rel):
                text = flat(source(rel))
                self.assertIn('outcome.py check', text)
                self.assertRegex(text, r'[Ss]imple lookups?|[Rr]ead-only (questions|answers)')


class WorkerPool(unittest.TestCase):
    """Profile discovery and load balancing are owner opt-ins routed through worker_pool.py."""

    def setUp(self):
        self.pool = section(SKILL, POOL_HEADING)

    def test_default_still_forbids_self_initiated_discovery(self):
        ux = flat(source(RULES['user-experience']))
        self.assertIn('One account is enough.', ux)
        self.assertRegex(ux, r'[Dd]o not discover accounts on your own, log in, or change billing')

    def test_discovery_requires_owner_request_and_routing_authority(self):
        for rel in (RULES['user-experience'], RULES['delivery'], SKILL):
            with self.subTest(rel=rel):
                text = flat(source(rel))
                self.assertIn('worker_pool.py', text)
                self.assertRegex(text, r'owner (asks|requests?|request)')
                self.assertRegex(text, r'explicit (owner )?routing authority')

    def test_new_tasks_only_without_login_or_billing_changes(self):
        for rel in (RULES['user-experience'], RULES['delivery'], SKILL):
            with self.subTest(rel=rel):
                text = flat(source(rel))
                self.assertRegex(text, r'new tasks only')
                self.assertRegex(text, r'[Nn]ever switch(es)? a running task')
                self.assertRegex(text, r'logs? in')
                self.assertRegex(text, r'billing')

    def test_dispatch_procedure(self):
        self.assertTrue(self.pool, f'{POOL_HEADING} missing from {SKILL}')
        self.assertRegex(self.pool, r'existing approved pool routing')
        self.assertRegex(self.pool, r'planner.{0,80}approved list')
        self.assertRegex(self.pool, r'[Cc]apability readiness.{0,120}before dispatch')
        self.assertRegex(self.pool, r'actually dispatch.{0,60}disjoint worktree')
        self.assertRegex(self.pool, r'plan is not a dispatch')
        for record in ('observations', 'unknown', 'blocked', 'limits'):
            self.assertIn(record, self.pool)
        self.assertIn('worker_pool.py --help', self.pool)

    def test_no_install_or_background_scan_and_no_hardcoded_identity(self):
        self.assertRegex(self.pool, r'installation.{0,40}background|background.{0,40}installation')
        self.assertRegex(self.pool, r'[Nn]ever hardcode identities')
        for rel in (SKILL, RULES['user-experience'], RULES['delivery'], CONTRACT, EXECUTE, EXECUTE_CODEX):
            with self.subTest(rel=rel):
                text = source(rel)
                self.assertNotRegex(text, r'[\w.+-]+@[\w-]+\.[\w.]+', 'no email identity')
                self.assertNotRegex(text, r'/(Users|home)/\w', 'no personal path')

    def test_installers_and_hooks_never_invoke_the_pool(self):
        candidates = [ROOT / 'install.sh', ROOT / 'install-codex.sh', ROOT / 'scripts' / 'install-delivery.py']
        candidates += sorted((ROOT / 'global-config' / 'hooks').glob('*'))
        checked = [path for path in candidates if path.is_file()]
        self.assertTrue(checked, 'no installer or hook found to check')
        for path in checked:
            with self.subTest(path=path.name):
                self.assertNotIn('worker_pool', path.read_text(errors='replace'))

    def test_contract_execute_and_codex_block_wire_the_pool(self):
        self.assertIn('**Worker pool:**', flat(source(CONTRACT)))
        for rel in (EXECUTE, EXECUTE_CODEX):
            with self.subTest(rel=rel):
                text = flat(source(rel))
                self.assertIn('worker_pool.py', text)
                self.assertRegex(text, r'approved pool routing')
                self.assertRegex(text, r'disjoint')
        block = flat(f.instructions().decode())
        self.assertIn('worker_pool.py', block)
        self.assertRegex(block, r'routing authority')


POOL_FILE = '~/.config/sdlc/claude-pool.json'
POOL_GUIDES = (SKILL, EXECUTE, EXECUTE_CODEX)


class PoolReadinessOrder(unittest.TestCase):
    """Readiness runs before any assignment and again before dispatch when it is stale."""

    def setUp(self):
        self.pool = section(SKILL, POOL_HEADING)
        self.readiness = section(ACCEPTANCE, READINESS_HEADING)

    def test_readiness_precedes_planning_in_the_pool_procedure(self):
        ready = re.search(r'[Cc]apability readiness.{0,160}before any assignment', self.pool)
        planner = re.search(r'[Ii]nvoke the planner', self.pool)
        self.assertTrue(ready, 'pool procedure must run readiness before any assignment')
        self.assertTrue(planner, 'pool procedure must invoke the planner')
        self.assertLess(ready.start(), planner.start(), 'readiness must come before the planner step')

    def test_every_guide_orders_readiness_then_plan_then_recheck(self):
        for rel in POOL_GUIDES:
            with self.subTest(rel=rel):
                text = flat(source(rel))
                ready = re.search(r'before any assignment', text)
                plan = re.search(r'plan FILE --configured', text)
                stale = re.search(r'stale.{0,80}before dispatch', text)
                self.assertTrue(ready and plan and stale, 'readiness, configured plan and stale recheck')
                self.assertLess(ready.start(), plan.start())
                self.assertLess(plan.start(), stale.start())

    def test_plan_receives_recent_benign_references_per_profile_and_pending_task(self):
        for text in (self.pool, self.readiness):
            self.assertRegex(text, r'recent benign.{0,80}per profile.{0,40}per pending task')

    def test_auth_alone_is_not_readiness_and_only_owner_approved_profiles(self):
        for text in (self.pool, self.readiness):
            self.assertRegex(text, r'[Ss]ign-in or auth status alone is not readiness')
            self.assertRegex(text, r'owner-approved profiles only')

    def test_stale_readiness_is_defined(self):
        self.assertRegex(self.readiness, r'[Ss]tale.{0,200}(hold|auth|session)')


class ConfiguredPoolOptIn(unittest.TestCase):
    """A configured private pool file is the owner's stored opt-in; labels are the fallback."""

    def test_configured_file_and_command_named(self):
        for rel in POOL_GUIDES + (RULES['user-experience'], RULES['delivery']):
            with self.subTest(rel=rel):
                text = flat(source(rel))
                self.assertIn(POOL_FILE, text)
                self.assertIn('--configured', text)

    def test_stored_preference_counts_as_opt_in(self):
        for rel in POOL_GUIDES + (RULES['user-experience'], RULES['delivery']):
            with self.subTest(rel=rel):
                self.assertRegex(flat(source(rel)), r'stored (owner )?preference counts as (the owner.s )?opt-in')

    def test_explicit_labels_without_file(self):
        for rel in POOL_GUIDES:
            with self.subTest(rel=rel):
                self.assertRegex(flat(source(rel)), r'[Ww]ithout (that|the|a pool) file.{0,120}--allow')

    def test_no_discovery_on_install_or_unrelated_read_only_work_and_no_unprompted_login(self):
        for rel in (SKILL, RULES['user-experience'], RULES['delivery']):
            with self.subTest(rel=rel):
                text = flat(source(rel))
                self.assertRegex(text, r'installation.{0,80}unrelated read-only work')
                self.assertRegex(text, r'[Nn]ever (logs? in|prompts? a login) unprompted|no unprompted login')

    def test_new_work_only_when_eligible_for_parallelism(self):
        for rel in POOL_GUIDES:
            with self.subTest(rel=rel):
                self.assertRegex(flat(source(rel)), r'[Nn]ew work eligible for parallelism')


class StatusAndEvidenceWording(unittest.TestCase):
    """Report status wording agrees with the outcome gate, and evidence records are explicit."""

    def test_fail_dominates_instead_of_reporting_both(self):
        text = section(ACCEPTANCE, MISSIONS_HEADING)
        self.assertNotRegex(text, r'[Ww]hen both apply, report both')
        self.assertRegex(text, r'[Ww]hen both apply.{0,40}FAIL.{0,80}missing evidence')
        self.assertRegex(flat(source(SKILL)), r'FAIL dominates')

    def test_manual_coverage_records(self):
        text = section(ACCEPTANCE, MISSIONS_HEADING)
        self.assertRegex(text, r'[Mm]anual evidence.{0,80}reference.{0,40}observation')
        self.assertRegex(text, r'cover(s)? (everything|all) the criterion claims')

    def test_structured_dispositions(self):
        text = section(ACCEPTANCE, MISSIONS_HEADING)
        for value in ('fixed', 'accepted', 'out_of_scope', 'unresolved'):
            self.assertIn(f'`{value}`', text)
        self.assertRegex(text, r'disposition field.{0,80}never inferred')

    def test_no_unearned_assertions(self):
        for rel in (ACCEPTANCE, SKILL):
            with self.subTest(rel=rel):
                self.assertRegex(flat(source(rel)), r'[Nn]o unearned assertion')


class PoolGuidanceExports(unittest.TestCase):
    """The new pool and status wording reaches the Codex runtime as well as Claude sources."""

    @classmethod
    def setUpClass(cls):
        cls.files = f.build()

    def test_codex_runtime_carries_readiness_order_and_opt_in(self):
        shipped = {
            'skill': flat(self.files[SHIPPED + 'SKILL.md'].decode()),
            'acceptance': flat(self.files[SHIPPED + 'references/acceptance-by-task.md'].decode()),
            'execute': flat(self.files['.agents/skills/sdlc-execute/SKILL.md'].decode()),
            'rules': flat(self.files['.codex/framework/rules.md'].decode()),
        }
        for name in ('skill', 'execute'):
            with self.subTest(name=name):
                self.assertIn('before any assignment', shipped[name])
                self.assertRegex(shipped[name], r'stale.{0,80}before dispatch')
                self.assertIn(POOL_FILE, shipped[name])
        self.assertRegex(shipped['acceptance'], r'recent benign.{0,80}per pending task')
        self.assertRegex(shipped['acceptance'], r'disposition field.{0,80}never inferred')
        self.assertRegex(shipped['rules'], r'stored (owner )?preference counts as (the owner.s )?opt-in')


class CodexPackaging(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inv = f.source_inventory()
        cls.files = f.build()

    def test_delivery_references_export_verbatim(self):
        for rel in ('references/acceptance-by-task.md', 'references/task-contract.md', 'SKILL.md'):
            with self.subTest(rel=rel):
                expected = f.adapt(source(f'{DELIVERY}/{rel}').split('\n---\n', 1)[-1] if rel == 'SKILL.md'
                                   else source(f'{DELIVERY}/{rel}'), self.inv)
                self.assertIn(expected.strip(), self.files[SHIPPED + rel].decode())

    def test_rules_and_execute_exported(self):
        rules = self.files['.codex/framework/rules.md'].decode()
        for rel in RULES.values():
            self.assertIn(f.adapt(source(rel), self.inv), rules)
        execute = self.files['.agents/skills/sdlc-execute/SKILL.md'].decode()
        self.assertIn(f.adapt(source(EXECUTE_CODEX), self.inv), execute)

    def test_managed_block_points_to_outcome_first_missions(self):
        block = flat(f.instructions().decode())
        self.assertRegex(block, r'creative.{0,40}research.{0,40}operations')
        self.assertRegex(block, r'engineering ceremony')


class OutcomeResources(unittest.TestCase):
    """Integration dependency: the separately owned outcome resource and helper must ship."""

    def test_linked_resources_exist_and_ship(self):
        files = f.build()
        for rel in ('references/outcome.md', 'scripts/outcome.py', 'scripts/worker_pool.py'):
            with self.subTest(rel=rel):
                self.assertTrue((ROOT / DELIVERY / rel).is_file(), f'{rel} not integrated yet')
                self.assertIn(SHIPPED + rel, files)
        for link in re.findall(r'\]\(([^)#\s]+\.md)\)', files[SHIPPED + 'references/acceptance-by-task.md'].decode()):
            self.assertIn(posixpath.normpath(posixpath.join(SHIPPED + 'references', link)), files)


if __name__ == '__main__':
    unittest.main()
