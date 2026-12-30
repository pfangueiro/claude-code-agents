# Shared framework maintenance memory

This is public repository memory. Keep personal configuration, credentials, private
project names, machine paths and session transcripts in private user memory. Read
AGENTS.md and relevant source before relying on these notes.

## Architecture

- One repository supports Claude Code and Codex. `.claude/` remains canonical domain
  source; `codex/overrides/` contains handwritten Codex runtime procedures.
- Claude installs user-global with `./install.sh` into `~/.claude`. Codex uses
  `./install-codex.sh --user`: skills in `~/.agents/skills`, native profiles/resources
  in `~/.codex`, and a hash-owned instruction block in AGENTS.md.
- No copies in every project are required. Codex `--project` is an explicit alternative.
  Alternate profiles, project instructions, disabled skills and host features affect use.
- Source inventory: 30 skills, 12 executable command templates and 13 specialists.
  The command directory also contains a README, not a thirteenth workflow.
- Codex builds 42 workflow skills plus 13 specialist guides (55 bundles), and 13
  native TOML definitions. Namespaced guides avoid collisions with built-ins.
  51 are implicit; commit-pr, create-jira, new-feature and ui-guidelines stay explicit-only.
- An override in `codex/overrides/` shadows its canonical source. The commit-pr override
  once diverged from the corrected neutral command (review before commit); it and the
  review-pr override were removed so one publication contract and one review contract
  export to both editions.
- Delivery skills (delivery, repo-context, verified-handoff), the delivery rule and
  commit-pr can be updated in an existing Claude home with `scripts/install-delivery.py`
  (hash manifest, explicit `--baseline` adoption, no settings/hooks). The broad
  installer copies the same paths by basename. Identical committed bytes keep the manifest
  clean. Different bytes at a managed path make the delivery installer refuse (fail closed,
  nothing written). Upgrade order is delivery first, broad `--update` second, Codex
  separately (INSTALL.md). Recovery proves the bytes against HEAD and never edits or
  deletes the manifest.
- Alternate Claude profile homes: `scripts/install-profile.py --claude-home ABSOLUTE
  --dry-run|--apply|--check` writes committed skills, agents, commands, rules and lib into a
  real owned home with its own `.sdlc-profile/manifest.json` (no settings, hooks or logins).
  A home with a delivery manifest is brought current with `install-delivery.py` dry-run,
  update and `--check` first, and the two manifests never overlap. No profile discovery, and
  each profile is updated explicitly. The default broad install stays separate. Canonical
  steps in INSTALL.md *Alternate Claude profile homes*.
- `./framework update sync` previews and `sync --yes` applies an existing install update
  (private temporary plan, then the ordinary guarded apply, same `--home`, `--source`,
  `--edition`). Never automatic after `git pull --ff-only`. Plan and apply stay documented.
  Canonical detail in `docs/FRAMEWORK-CONTROL.md`.
- The broad Claude `install.sh` owns by basename. It replaces same-name personal files,
  takes no backup, and replaces `.permissions`, `.attribution`, `.statusLine` and framework
  hook bindings on drift. `.env` is add-only and `CLAUDE.md` is seed-only.
- Another laptop: a clone or pull transports source only. It brings no install, update,
  repair, account, MCP, hook trust, credentials or local state. Each host runs the
  installers it needs with its own prerequisites (Claude: git, curl, and jq to seed and
  reconcile settings, plus Python 3.11+ for the delivery/status scripts it runs; Codex: a
  Python 3.11+ venv from `codex/requirements.txt`). It then
  checks installed SHAs, `--quick`/`--check`, and a benign read-only native task recorded
  per checked profile (open/login/`--help` alone is not readiness; one eligible profile
  suffices; no substitution claims or account/credential changes to pass). Existing
  installs inspect before pulling, then follow the one upgrade procedure; a one-edition
  upgrade skips the other edition's steps. The canonical
  checklist is INSTALL.md *Setting up another laptop*: link to it rather than duplicating
  its commands. Controller state, locks, bindings and worktrees stay per host and
  repository: never transfer them to another host as a migration (private local backups
  remain appropriate).
- Availability of a workflow is not an execution or an enforced gate. Report delivery
  states only from receipts; no watcher, daemon, GitHub auto-merge or hook trust exists.
- Optional local persistent delivery: `delivery/scripts/controller*.py` including the
  engine (`controller_engine.py`), exported by both installers inside the existing skill
  (counts unchanged). Single host, single repository, foreground `run` only; private 0700
  state outside Git plus a binding and lock in the Git common dir; policy and per-plan
  authority are separate owner files; a policy, runtime or rules change holds work until
  `reconcile` under STOP, then `cleanup-workspaces` and `readmit` with a new authority.
  Lost effect evidence stays `unknown`, never retried; preserved results are readmitted at
  their Git-proven original base with fresh checks and review. External publication needs
  an actual Codex profile review of the integrated candidate. Operator guide:
  `docs/PERSISTENT-DELIVERY.md`. Never edit state files in place; earlier ledger schemas
  are refused, with no migration.
- Native custom routing is host-dependent. Guide discovery is verified; guide prose
  does not enforce a native sandbox. Approval policy is inherited; models and effort are
  inherited by default (see the model-policy note below).
- Model preflight and version 2 policy. `delivery/scripts/model_check.py` is the entry point
  (`./framework models` in the checkout). It loads `model_codex.py` and `model_claude.py` for
  configuration and `model_routing.py` for version 2, and hands version 1 to `model_policy.py`.
  `check` needs no policy and reads native configuration without a model turn. `--probe --cli PATH`
  adds Codex configuration and catalog metadata, or only the version for Claude. READY never
  means a model was served. Exit codes are 0, 1 FAIL, 2 usage and 3 INCOMPLETE. Version 2 uses
  the same private policy file, binds activation to one machine and evidence to one profile,
  client and account label, and accepts proof `served` or `request`. It reaches the controller
  only for pairs in `controller.enforce` (`controller_models.py`). A missing, inactive or valid
  version 1 policy and an unlisted pair inherit. An invalid, unreadable or host-mismatched policy
  holds every controller model launch. Controller evidence is one file per profile. Evidence
  for the engine's repository checkout covers its managed worktrees with byte-identical workspace
  model settings, and differing settings need exact worktree evidence. A released strict session
  that is lost or unproven is not repeated in the same context. Unchanged `reconcile` is a no-op
  and `readmit` refuses `plan_current`, so the exit is a new plan with new ids while the old plan
  stays active. See section 8 of the operator guide. For a fixed Claude effort, and for a forced
  subagent model on `claude-agent`, version 2 selection also parses visible settings through
  `model_claude.py` and refuses a candidate they override, cap or leave unsettled. Managed settings
  and launch flags stay outside that check. New version 2 attended requests need a concrete absolute
  `scope.config_dir`, and the run must start with that same profile selector.
- Opt-in model policy, version 1 (attended runs only): `delivery/scripts/model_policy.py` (stdlib, read-only JSON, exported by
  both installers inside the existing skill; skill counts unchanged, managed-file lists grow by
  the new resources) with `references/model-policy.md`
  and an inactive example. Authority is only the owner-global private
  `~/.config/sdlc/model-policy.json` (no `--policy` flag, no project-local file; installers never
  create or trust it). Missing or inactive is INHERIT with no claim; a malformed or unsafe present
  policy is INCOMPLETE. `select` returns PLAN_READY only for the first owner-ordered approved
  binding of the request's provider and exact risk class with a digest-bound agent-eval-result/v2
  PASS artifact that observed exactly that model, every required capability and fresh host
  evidence for the exact surface (availability, self-resolution, effort). Unknown support, an
  inherit-only or role-default surface and the controller surface are INCOMPLETE. `verify`
  recomputes the retained selection (drift, evaluation drift, inconsistent records) and compares
  requested and observed model/effort from native JSONL or a selection-bound host observation.
  The retained record has closed keys and must equal its recomputation (kept digests with an
  altered task, risk, source, policy or capability summary is FAIL `selection-record-mismatch`).
  Stream identity is the assistant-message model cross-checked with terminal `modelUsage`; the
  init model is configuration only (init plus success is INCOMPLETE), and
  `controller_providers.parse_stream` only classifies the terminal. Policy, request and
  capability evidence are private-file inputs; selection, stream, observation and evaluation
  artifacts are caller-trusted retained files. `verify` compares metadata with the plan and
  proves neither emitted flags nor log provenance. The controller never applies a version 1 policy. Editing
  delivery SKILL, task-contract, acceptance-by-task, `model_claude.py`, `model_policy.py` or
  `model_routing.py` changes its runtime digest (explicit reconcile).
- Security review has one canonical clause: `## Security review` in
  `delivery/references/acceptance-by-task.md` (risk categories, one independent qualified
  reviewer that may also be the general verifier, scanner never substitutes, missing review
  INCOMPLETE, inline expertise is not independence). `framework.py` embeds it verbatim in
  the generated Codex `agent-selection.md` and refuses to build when it is absent or empty;
  the security rule (in `rules.md`) and both execute guides point to it.
- Material-decision agreement (delivery SKILL section, delivery rule, outcome-contract
  *Decisions* field): explicit Codex + actual Claude positions on the same decision before
  dependent work; proposal = proposer's position, one reply, one reconciliation, then
  INCOMPLETE + owner escalation. Instructions only: no controller/schema/receipt field,
  worker or quota; the operator ensures it before `submit`/material `readmit`. Avoid the
  phrase "Claude Code" in adapted sources: `adapt()` rewrites it to "Codex".
- Code-quality guidance is right-sized and reuse-first: the `code-quality` rule, the
  `code-quality` agent and the `code-review-checklist` skill ask for the smallest complete
  change, reuse before new code (project helper → platform/stdlib → installed dependency),
  and responsibility/coupling-based splitting instead of line-count triggers (the former
  `>20`/`< 40` line rules are gone). Findings cite concrete consequences, not invented
  metrics; the rule opening reads as instruction guidance, not guaranteed enforcement. The
  Codex edition inherits it through the generated `rules.md`.
- Default experience ("Start building"): one canonical `.claude/rules/user-experience.md`
  (eighth rule) exported through the existing rules bundler, plus a short pointer in the
  Codex managed AGENTS block so it also covers read-only questions. Outcome-first, plain
  language; no novice choice of agents/models/hooks/checks; ask only for missing material
  requirements, consequential choices or authority; short updates. Evidence, roles, model
  inheritance and opt-ins are unchanged. No skill, wizard, profile switch, startup hook or
  stored hint dismissal exists; the framework helper's display preferences (below) are
  presentation only. The seed `CLAUDE.md.template` now prefers
  outcome-first plain explanations (seed-only). Offline tests in
  `tests/codex/test_workflow_guidance.py` prove packaging, not agent efficacy; user guide
  `docs/USER-EXPERIENCE.md`.
- Quality outcomes share one vocabulary across the `code-quality` agent, `/quality-gate`,
  `/review-pr`, `code-review-checklist` and the verification rule: findings are
  runtime-reproduced, source-proven, unverified hypotheses or nonblocking suggestions;
  missing required evidence is INCOMPLETE, an actual failure FAIL, a predeclared
  inapplicable check NOT_APPLICABLE, and PASS covers only the declared completed scope.
  No grades, synthetic indices or unmeasured metrics. Task-specific acceptance lives in
  `delivery/references/acceptance-by-task.md`; optional repository measurements and their
  disclosure/sandbox limits in `delivery/references/repository-measurements.md`. The
  `verified-handoff` v1 receipt schema is unchanged.
- Verification is proportional and owned once. `delivery/references/acceptance-by-task.md`
  is the single home for check selection (affected behavior/contracts/dependencies plus
  required project/CI and maintenance gates; no blanket build/suite per edit), one owner
  per check with receipt reuse only at matching input, argv/cwd, config/toolchain and
  environment freshness, freezing before expensive checks, and new-head evidence
  (original receipts stay history; v1 receipts are never relabelled across SHAs). Rules,
  commands, execute/orchestration and both Codex overrides point to it rather than
  copying it. About 30 minutes is a planning heuristic only. The Claude
  `post-edit-lint.sh` hook is edit-time feedback, not acceptance: nearest local ESLint
  binary run from the session cwd (config discovery unchanged), check-only on the edited file, bounded output, exit 0 (`tests/codex/test_post_edit_lint.py`).
- Opt-in agent-guidance evaluation is documented in
  `verified-handoff/references/agent-evaluation.md`: baseline vs candidate instruction
  files, a seven-case synthetic corpus (the original six plus a read-only verification case
  grading proposed reuse/run/blocked decisions against a synthetic receipt table: exact
  identity, no cross-SHA equivalence, null/stale/unknown/UNAVAILABLE never cover, FAIL
  dominates then INCOMPLETE; it measures decisions, not execution, and tool/check
  executions, reread volume and saved work stay `null`; result artifact
  `agent-eval-result/v2`, corpus still v1), a caller-supplied trusted adapter, behavioural
  graders outside solver inputs; a known candidate failure or regression is FAIL, else
  unavailability or source drift is INCOMPLETE, else PASS for the declared selected scope;
  unknown never zero, requested and observed model kept separate, source identity as
  digests (no Git SHA field). Provider runs are opt-in, never automatic in CI or the
  ordinary gate (offline fake-adapter tests run in CI); process separation is not an OS sandbox; raw results
  stay private; a pilot is not efficacy proof. Inventory counts are unchanged.
  Support and verification grading reports deterministic unknowns and flags free prose
  content as unassessed without changing verdicts (cross-domain examples are test-only).
- `verified-handoff/scripts/evidence.py` v1 keeps a symlink alias (including a virtual
  environment interpreter) and resolves relative PATH entries in the command cwd. No v1
  schema change.
- `delivery/scripts/outcome.py check FILE` with `delivery/references/outcome.md` checks a
  substantial mission outcome before claims (criteria, counterexamples, anchored evidence
  and independent assessment each, explicit warning disposition, capability observation,
  no guessed percentages). Structure only, not semantic truth. Simple read-only questions
  stay direct.
- Opt-in `delivery/scripts/worker_pool.py` (both editions, guide
  `delivery/references/worker-pool.md`): offline directory discovery, sign-in probe per owner
  allowlist, dependency and load balancing that plans a first wave. No executor or usage
  guarantee, and accounts are never enumerated at startup or install. Controller interfaces
  are unchanged. Editing delivery resources the controller digests needs explicit
  `reconcile`.
- `outcome.py check FILE --receipts MANIFEST` is opt-in for a result that is a commit.
  Each check counted as passed needs a v1 receipt for that commit, verified only by the
  sibling `verified-handoff` (`sdlc-verified-handoff` in Codex) `evidence.py`. Without the
  flag nothing changes. It verifies execution of the declared command, never the author,
  check coverage or independent review.
- Every worker pool plan carries a report-only `usage` summary (slots, ready assignments
  apart from reservations pending readiness, idle reasons per subscription row). It
  changes no assignment and holds task counts only, with no utilization, token, cost or
  quota figure. Planned and observed work are compared by hand after a wave.
- Role reporting has one source, the *Role reporting* section of `.claude/rules/delivery.md`,
  bundled into the Codex `rules.md`. Agents carry a one-line pointer and the Codex build
  fails without it. Execution levels (simple, standard, complex) live in
  `delivery/references/acceptance-by-task.md`. Both are instructions. A level never removes
  an assigned role, check, review or authority.
- `scripts/check-provider-interfaces.py` runs only version and help of a named CLI in a
  disposable home and reports the adapter's flags (exit 0 PASS, 1 FAIL, 2 INCOMPLETE). It
  is interface evidence and no authorization. `--model-flags` decides the outcome by a separate
  check of `--model` and `--effort` in help, with its own checked versions, and proves nothing
  about a session. `docs/NATIVE-VALIDATION.md` describes the
  disposable two-task controller pilot and records no results.
- `scripts/edit-pilot.py` (`docs/EDIT-PILOT.md`) is a separate one-task pilot for Edit
  readiness. `prepare` leaves a saved STOP and starts no session. `probe` needs
  `--confirm-edit` and owner approval, starts one real Claude session with the controller's
  launch command, and restores the file. A pass covers that profile, role and location. It
  proves no controller operation and gives no authority. No live result is recorded.
- Controller `status` and `run` explain an active `permission_hold` in text. The denied tool
  is named only from an attempt log that still matches its recorded hash. `status --json`
  fields and routing are unchanged, and `refresh-profile` grants no permission.
- Readiness holds for the exact profile, checkout, path, launch flags and effect. A Read
  does not prove an Edit (`acceptance-by-task.md`, *Match the exact assignment*).
- `scripts/compare-trials.py` compares saved evaluator results offline for six variants
  (`docs/EFFECTIVENESS.md`, exit 0 PASS, 1 FAIL, 2 usage, 3 INCOMPLETE). It starts no agent,
  ships no adapter and no results are published. The four harder tasks in
  `tests/fixtures/advanced-eval.json` are used only with an explicit `--corpus`.
- `install.sh --update` and `--upgrade` share `~/.claude/.install.lock.d` with the safe
  updater. An existing lock gives exit `75` with nothing updated, and exit `1` means the
  lock could not be created or another error occurred. No run removes a lock it does not
  own. Recovery is manual (INSTALL.md, *Installer lock and recovery*).
- STOP tests accept a real supervised child that exited before ownership was observed only
  with final stopped-by-file evidence. Test-only, no runtime change.
- `deep-read` and `investigate` (and their shadowing `codex/overrides/` bodies, so both
  editions) carry a shared evidence-reporting convention: label findings observed (source
  inspection vs an actual runtime capture — a source read is not proof the runtime path
  ran), derived from named premises, or inferred and unverified; preserve unknown/contradictory
  evidence and truncated/partial coverage; bound negatives to the searched/read scope; page a
  truncated read rather than promote a preview; report behaviour checks apart from static
  conclusions. Reporting guidance only — no new phase, gate, schema or runtime; the existing
  proof/consent/coverage gates and the `verified-handoff` v1 schema are unchanged. Adapted in
  our own words from REA's reporting practices, not its runtime.
- Optional REA 7.0.0 static evidence (separate, later change; the provenance above is
  unchanged): `deep-read/references/rea.md` plus `deep-read/scripts/rea_compat.py`, the single
  executable source of the pin (npm `rea-agents@7.0.0`, SHA-512 SRI, tag `rea-agents-7.0.0`,
  commit `fc6867c5…`) and Node range `^22.23.4 || ^24.22.1 || >=26.12.1`. Exported inside the
  existing bundle (skill count unchanged; two bundled resources added); Claude investigate links `../deep-read/`, the Codex
  override `../sdlc-deep-read/` (adapt() rewrites only `.claude/skills/` paths). The helper
  stream-hashes a caller-chosen regular file (symlink/FIFO/device refused, never extracted),
  classifies a caller-observed Node string, never runs Node or reads config; exit 0/1/2
  PASS/FAIL/INCOMPLETE-or-usage, and always lists what it does not establish. Routine work skips
  REA; owners install/disable/roll back with native clients. `tests/codex/test_rea_integration.py`.

## Safety and verification

- Never reuse Claude's settings/installer pipeline for Codex or translate provider
  model aliases/tool lists/permission syntax into invented Codex configuration.
- Manifest hashes authorize adapter updates/removal. Reject foreign/modified files,
  malformed instruction markers and symlink destinations. Missing owned files can be
  explicitly repaired. Rollback covers caught errors, not power-loss recovery.
- Native hook trust belongs to the user. Direct-patch protection inspects all
  add/update/delete/move destinations; it is not an arbitrary shell/MCP sandbox.
- Run `python3 -m unittest discover -s tests/codex -v` and
  `python3 tests/codex/mutations.py`. Discovery also loads every portable resource test
  in `tests/delivery/` through a bridge, so CI runs new cases without a list edit. Native discovery is explicitly skipped without
  a CLI; do not call that an end-to-end pass. Claude checks remain independent:
  `./validate.sh` and `bash tests/gap/run.sh --prove --jobs 4`.
- `scripts/run-checks.py` (`smoke`, `focus MODULE...`, `standard`, `full`, optional
  `--jobs N`, `--shard I/N` on standard and full, `--list`) gives progress during work.
  `standard` matches normal discovery with each module in its own process and `full` adds
  the adapter mutations. A subset is never acceptance. The required gates above and in
  CONTRIBUTING.md stand separately. CI runs normal discovery and `mutations.py`
  directly on Python 3.11, and uses the runner on 3.12 and 3.14 only for
  `focus test_mission_outcome test_outcome_receipts`. `standard --save-timings FILE` and
  `--use-timings FILE` change order and shards only, never the selected tests.
- Test failure/destructive paths in disposable homes/projects; `validate.sh` observes
  only — `--heal` is retired (it performs no repair and exits nonzero), so it is never an
  acceptance gate and repair stays an explicit foreground `install.sh --update`.
  Real-machine validation requires the user's requested scope and preservation of
  personal configuration.
- Validate Python resources in a clean virtual environment populated only from declared
  dependencies. A passing system-Python run can hide missing dependencies; the first
  Linux Codex CI run caught an undeclared Requests import in the bundled health checker.
- Consult [FEATURES](codex/FEATURES.md) for current capability limits; the 2026-10-12
  acceptance snapshots ([review](docs/archive/codex-2026-10-12/REVIEW.md),
  [global validation](docs/archive/codex-2026-10-12/GLOBAL-VALIDATION.md)) are archived
  historical records under [docs/archive/](docs/archive/README.md). Dashboard, watchdog, notifications,
  the Claude statusline renderer, Claude's file-scoped ESLint edit hook and snapshots remain
  unported (an opt-in, user-approved post-edit lint now exists — see below). MCP
  examples are disabled and Codex hooks are opt-in. The status bar counterparts are an
  opt-in `tui.status_line` example of built-in footer IDs (context remaining, native
  session token counters, usage limits, branch/directory; never auto-merged into
  config; width clips trailing items) and an opt-in MCP footer provider
  (`.codex/framework/statusline.py`, Codex CLI 0.172.0 terminal UI; the owner registers
  `sdlc-statusline`, enables `tui_extensions_statusline` and selects it in `/statusline`;
  installers never touch config) that shows the build from the Codex manifest's
  `framework_version`/`framework_ahead`/`source_sha` apart from the CLI version, matching
  Claude's `⚙<version>[+N] (<short sha>)`, plus instruction guidance to title the current task `SDLC | <task>` where a
  native rename capability exists; the marker means guidance loaded, not checks passed.
- Opt-in post-edit lint: the installer ships `.codex/framework/lint.py` beside the hook
  but never creates or trusts the registry. Approval is always the single owner-global
  `~/.codex/framework/lint-projects.json` (both user AND project installs; a project-local
  registry is never consulted, and the literal unresolved path is used for the symlink/
  ancestor checks so a swapped-in symlinked ancestor is caught, not resolved away).
  Registry: owner-only regular non-symlink file, version exactly `1` (JSON `true` rejected),
  no unknown top-level or entry keys, no duplicate roots, argv of absolute literal strings,
  integer timeout 1-30. Lint runs only on a RECOGNIZED positive edit result (canonical
  apply_patch success text or structured `{"success": true}`); explicit failure runs
  nothing and emits NO feedback (no lint, no reminder), while an unknown/missing/unrecognized
  result runs nothing but falls back to a verification-plan reminder (affected checks and the
  quality gate on the final input, or valid evidence for it; no per-edit suite) that does not assert
  success. On an approved exact-root match (nested cwd not
  approved; relative/NUL/invalid cwd rejected) the argv runs directly — no shell, no
  interpolation, no `--fix` — stdio discarded, in its own process group under the 40 s
  PostToolUse budget. A timeout, or a leader that exits while descendants it spawned are
  still running, is reported as timed-out/incomplete — never passed — with best-effort
  TERM→KILL cleanup and no containment promise. Output carries only a static status and the
  exit code. The PreToolUse credential guard is unchanged. Eight lint mutation controls
  (five original + three remediation: central owner-global registry, recognized-success
  gate, incomplete-not-pass) plus the nine framework controls, all gap-tested.
- `scripts/framework-status.py` is a read-only cross-integration status: repository SHA
  (its own HEAD, resolved while stripping inherited Git selectors like `GIT_DIR` so a
  foreign repo in the environment cannot misattribute it), each integration's installed
  source SHA and owned-integrity state (not_installed/clean/drift/error) via the existing
  `framework.py --check` and `install-delivery.py --check` logic, native CLI presence, Codex
  hook config (trust UNKNOWN → `/hooks`) and MCP connectivity UNKNOWN. It passes the
  REQUESTED scope to the checker: a requested-vs-installed scope mismatch is an `error`,
  never silently relabelled clean. `--user` default, `--project PATH`, `--claude-home PATH`,
  `--json`; exit 0 clean/absent, 1 drift, 2 error. It never writes — not even a source
  `.pyc` (`sys.dont_write_bytecode` is set before importing the checker) — locks, repairs,
  runs the broad installer/validate, executes project scripts, probes networks or reads
  config/auth/settings/secrets.
- `./framework` (source checkout only, not on PATH) loads `scripts/framework_control.py`.
  `status` (default; read-only, never prompts) combines the portable helper
  `.claude/lib/framework_settings.py` (installed records only: delivery manifest; Codex
  manifest within the exact `.codex/framework` resource set plus the scoped `sdlc-` skill and
  `.codex/agents/*.toml` namespaces, plus the managed AGENTS block digest and
  hook-choice consistency; broad Claude is Not checked) with `scripts/framework-status.py`;
  exit 0 nothing to do, 1 attention or differs from the checkout, 2 incomplete/error/usage.
  Presence of a lint approval list, an active model policy or a controller binding is Not
  checked, never On; private parse errors never echo content. `settings` delegates to the
  helper (presentation-only `~/.config/sdlc/framework-preferences.json`, written only on an
  explicit option; `--review` TTY-only; new-extras notice only after an older completed
  review). `update` lazily passes its arguments to `scripts/framework_update.py`
  (`plan [--source] [--home] [--edition claude|codex|both] [--out FILE]`, `apply --plan FILE`):
  existing user-global installs only (default: every installed integration); never pulls or
  newly installs. `apply` passes the saved source path/SHA into `build_plan`, which checks it
  right after `read_source` and before any source module load or staging; the final
  `check_binding` still compares target/editions/operations/fingerprint. The broad installer
  runs only in a disposable staging home after the delivery forecast; Codex uses
  `plan_installation` after manifest prevalidation (the `hooks` bool must equal whether
  `.codex/hooks.json` is an owned file). Backup and `operations.jsonl` live under
  `~/.sdlc-framework-update/backups/`; rollback touches only this run's writes; a missing
  terminal log record turns a verified run into INCOMPLETE with the files kept. The helper
  installs as `~/.claude/lib/framework_settings.py` (LIB_FILES) and byte-identical
  `.codex/framework/settings.py`; a test pins the helper's Codex allowlist to `build()`'s
  `.codex/framework/` set. Guide: `docs/FRAMEWORK-CONTROL.md`.
- A source-precondition refusal (untracked or ignored entries in the paths the updater reads,
  such as native project settings/history, editor metadata or compiled caches) is legitimate
  and never authorizes deleting local settings, caches or project overrides. Fallback: the
  agent uses and keeps one clean checkout or Git worktree at the reviewed GitHub `main` SHA,
  leaving the original checkout and its ignored files unchanged. Its location is an operator
  convention, not an installer default, service or auto-created folder. Later updates verify
  GitHub main CI, advance that clean source separately (the updater never pulls), then
  plan/apply. Claude's `.framework-path` names it once updated from there, so keep it while
  in use; the locator is data, never authority to execute. Copy no private config, cache,
  account or controller state into it.

## Evidence and publishing

- Initial adaptation input: `509d282a195cc7a0e3b4d63b51b5f791be519eed`. Retain
  historical audit inputs and record subsequent verification separately.
- Past acceptance snapshots are historical records, not current checks. The 2026-10-12
  Codex audit/review/global-validation/worklog live under
  `docs/archive/codex-2026-10-12/` and the v2.1 skills summary under
  `docs/archive/legacy-skills-integration.md` (see `docs/archive/README.md`). Keep their
  dates, SHAs and counts verbatim; current inventory and limits stay in README, INSTALL
  and `codex/FEATURES.md`.
- The 2026-10-24 quality-outcomes acceptance (reviewed head `f02861d`, squash `3d501c8`,
  identical tree) is archived at `docs/archive/quality-outcomes-2026-10-24/VALIDATION.md`.
  It records fixed observations at those revisions and does not certify later commits. Its
  paired pilot showed no efficacy gain. The root cause of one earlier PR CI gap-control
  failure is unknown.
- On 2026-10-12 (archived), global discovery passed in two unrelated repositories and a
  nested directory.
  Actual Codex/Claude reviewers reproduced one synthetic boundary defect without
  changing fixture source. This is representative validation, not every workflow.
- Fetch before publishing: another machine can advance main. Preserve published SHAs;
  fast-forward or merge, never force-push or rebase existing citations.
- Stage explicit task paths; do not add unrelated recordings, memory dumps or credentials.
  Use Conventional Commits and the maintainer's no-AI-attribution preference.
- Review the exact commit independently and verify GitHub's resulting head and CI.
  Command-scoped gh HTTPS credentials can work when SSH is unavailable; preserve the
  remote URL. A push is not a release; green older CI is not a current gate.
