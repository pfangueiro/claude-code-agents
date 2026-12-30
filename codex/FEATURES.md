# Compatibility and independent audit

Audited Claude baseline: `509d282a195cc7a0e3b4d63b51b5f791be519eed`.
Official capability documentation researched 2026-10-12. The initial audit input is
recorded above; the archived [publication review](../docs/archive/codex-2026-10-12/PUBLICATION-REVIEW.md)
identifies the implementation commit. Install manifests record checkout HEAD at install time and owned output hashes.
Do not describe this as complete runtime parity.

| Framework surface | Codex treatment | Verification or limit |
|---|---|---|
| 30 skills | 30 namespaced SKILL.md bundles | YAML parsed; resources retained; runtime procedures rewritten; ui-guidelines is explicit-only (narrow Ant Design knowledge, not generic frontend/charts) so it does not auto-activate |
| Commands | 12 additional skills | README excluded; actual inventory is 42 total workflows; 4 explicit-only across workflows (commit-pr, create-jira, new-feature, ui-guidelines) |
| 13 agents | Native standalone TOML | name/description/developer_instructions; model and parent approval/sandbox policy inherited; no sandbox_mode emitted, so read-only review is a developer instruction, not an independently enforced sandbox |
| Specialist fallback | 13 additional role-guide skills | Apply inline or give procedure to generic worker when native roles are unavailable; no native sandbox enforcement claim; inline application is expertise, not independent review; existing profile selection (native roles where available) stays unchanged until pilot evidence establishes a change |
| Security review | Canonical *Security review* clause in `sdlc-delivery/references/acceptance-by-task.md`, embedded verbatim in the generated `sdlc-execute/references/agent-selection.md`; `rules.md` points to it | One independent qualified reviewer (may also be the general verifier); scanner never substitutes; missing review INCOMPLETE; instructions, not enforcement |
| Material-decision agreement | `sdlc-delivery` procedure, delivery rule in `rules.md`, outcome-contract *Decisions* field, AGENTS pointer | Explicit Codex + actual Claude positions before dependent work; not enforced; the controller does not verify it (no schema change) |
| Agent auto-selection | Descriptions guide Codex | Model judgment; not deterministic keyword routing |
| Eight rules | Managed AGENTS guidance + rules resource; the managed block carries a short "Start building" pointer so the default experience also covers read-only questions | Instruction hierarchy respected; not enforced sandbox policy; guidance, not a measured efficacy or speed claim |
| Delivery workflow | Exported delivery, repo-context and verified-handoff skills; AGENTS routing | Exported scripts executed in tests; procedures and receipts, not an enforced gate; no watcher, daemon or GitHub auto-merge; opt-in agent-guidance evaluation resource shared with Claude, run only explicitly with a caller-supplied adapter (no provider call in CI, not an OS sandbox, no parity or effectiveness claim) |
| Optional persistent delivery | Same controller scripts and engine in `sdlc-delivery/scripts/`; fresh `codex exec --json` sessions per attempt | Off until owner setup; foreground `run` only, no service; native policy inherited, with model and effort requested only for pairs in a version 2 policy's `controller.enforce`; Codex review profile gates external publication; Codex quota not captured; worktree removal only by explicit `cleanup-workspaces` under STOP; state refused inside the repository or installed skills tree; candidate policy-file changes hold INCOMPLETE for attended review |
| Task DAG / teams | Plan/ledger and actual collaboration APIs | Claude Task/implicit-team persistence not assumed |
| Background/fork behavior | Host schema discovery | No automatic context fork or Claude background defaults |
| Parallel coding | Separate Git worktrees | Coupled steps sequential; no fake launcher isolation parameter |
| Model preflight | `sdlc-delivery/scripts/model_check.py check`, shared with Claude; `./framework models check` in the source checkout | Shows the model and effort a run would request and their source, including a `review_model` that wins in native review. Sends no model turn and changes nothing. `--probe --cli PATH` reads Codex configuration and catalog metadata. READY does not show which model answers |
| Model tiers/effort | Inherit active Codex config by default; opt-in owner model policy (`sdlc-delivery/scripts/model_check.py`, with `model_policy.py` for version 1) | Per-invocation request only from a PLAN_READY selection on a host-observed supported surface (`codex-cli`, `codex-spawn`); an inherit-only fork is INCOMPLETE; `verify` compares requested and observed model (a Codex `exec --json` stream usually carries no model, so it stays unknown); no Opus/Sonnet/Haiku mapping, hardcoded model IDs or pricing. Version 1 covers attended runs only. Version 2 reaches the persistent controller only through its separate `controller.enforce` list |
| Four MCPs | Disabled TOML examples | Availability/schema/account checked at use; nothing auto-connected |
| Optional REA static evidence | `sdlc-deep-read/references/rea.md` + stdlib `scripts/rea_compat.py`; investigate links `../sdlc-deep-read/` | Read-only pin (rea-agents 7.0.0, SHA-512) and Node-range check; routine work skips it; no plugin install/enable/update/trust; a verified archive is not installed contents; plugin state unknown until the owner lists it |
| Deep analysis | Optional Sequential Thinking workflow | Actual tool discovery, local evidence fallback disclosed |
| Browser testing / Context7 | Preserved MCP-specific domain procedures | Example schema depends on installed server; no MCP assumed available |
| Scheduling | Available host scheduler or honest unsupported result | No Claude Cron/session-limit emulation; no schedule created merely by installing; the optional delivery controller is not a scheduler |
| Remote triggers | Available remote tool / requested codex exec | No Claude cloud scheduled task (routine) API or credentials assumption; the optional local controller is not a remote task |
| Handoff / save / resume | Markdown notes with SHA/state verification. The user selects the note. Already authorized work continues when task and workspace clearly match, and an unresolved conflict or missing authority gets one question ([handoff guidance](../.claude/skills/handoff/SKILL.md)) | Native transcript/compaction managed by Codex. Instructions only. A note grants no approval and reading it is not recovery |
| Recovery checks | `scripts/check-recovery.py` in the source checkout (`docs/RECOVERY-CHECKS.md`) | Offline exercise with four invented cases. Starts no agent and reads no real session. Does not show that Codex restores a session. No agent result is recorded |
| Agent configuration review | Step in `sdlc-security-scan`, with a practice case in the source checkout (`docs/CONFIGURATION-REVIEW.md`) | Reads the files in scope offline. Shows what is configured and not what ran. Repairs nothing and grants nothing |
| Install/update/check/uninstall | Hash ownership, preflight, lock, atomic files, rollback | No overwrite of customized files; process-kill rollback not guaranteed |
| Status and display preferences | `.codex/framework/settings.py`, byte-identical to the Claude helper; `./framework` in the source checkout | Read-only check of owned files, the managed AGENTS block and the hook choice against the install's own manifest; a lint approval list is Not checked, never On; hook trust, sign-in, model runs and MCP stay unknown; preferences are presentation only and are written only on an explicit settings option |
| Outcome check | `sdlc-delivery/scripts/outcome.py check FILE` + `references/outcome.md`, shared with Claude | Structural check of criteria, counterexamples, anchored evidence, independent assessment, warning dispositions and observed capabilities; no guessed percentages; not proof of semantic truth; simple read-only questions stay direct |
| Verified receipts (opt-in) | `outcome.py check FILE --receipts MANIFEST`, verified by the sibling `sdlc-verified-handoff/scripts/evidence.py` only | Off without the flag. The result must be a full commit SHA. Shows that the declared command ran on that commit with unaltered logs. Runs no check and writes nothing. Does not show who ran it or that the checks cover the criteria. Independent review stays a recorded claim |
| Role reporting | One *Role reporting* contract in `.codex/framework/rules.md`. Each specialist guide and TOML definition carries a one-line pointer, and the build fails without it | Instructions for the report and its Reported, Receipt-verified and Independently verified labels. The labels are the agent's statement and nothing checks them |
| Execution levels | Simple, standard and complex levels with task types and milestones in `sdlc-delivery/references/acceptance-by-task.md` | Advice to the coordinator that nothing enforces. Never sets the model policy risk class. No level removes an assigned role, check, review or publication authority |
| Worker pool planning | Opt-in `sdlc-delivery/scripts/worker_pool.py` + `references/worker-pool.md`, shared with Claude | Offline directory discovery, sign-in probe per owner allowlist, first-wave plan by dependency and load; no executor, usage or quota guarantee; never enumerates accounts at startup. The report-only `usage` summary counts planned slots, reservations and idle reasons, carries no utilization estimate and treats unknown quota as exposure to check. Planned and observed work are compared by hand |
| Native CLI interface check | `scripts/check-provider-interfaces.py --codex PATH` (and `--claude PATH`) in the source checkout, with the pilot in `docs/NATIVE-VALIDATION.md` | Runs only version and help in an empty disposable home. PASS needs the checked version and every adapter flag, and another version is INCOMPLETE. `--model-flags` decides by a separate check of `--model` and `--effort` in help. No sign-in, quota or session evidence and no authorization. The pilot's session steps use the owner's account and publish nothing |
| Controller edit readiness (opt-in) | `scripts/edit-pilot.py` in the source checkout (`docs/EDIT-PILOT.md`) | One task in a disposable repository. `prepare` starts no session. `probe` starts one real Claude session and needs `--confirm-edit`. Never starts Codex. A pass covers that profile, role and location only, and no live result is recorded |
| Permission hold explanation | Text output of controller `status` and `run`, shared with Claude | Covers denials in Claude sessions. A declined Codex command is never classified as a permission denial. Names the waiting task and attempt. Names the denied tool only from a log that matches its recorded hash. Fields of `status --json` are unchanged. Grants no permission and changes no routing |
| Offline trial comparison | `scripts/compare-trials.py MANIFEST` in the source checkout (`docs/EFFECTIVENESS.md`) | Reads pinned evaluator results for six variants. Starts no agent and writes no file. The owner supplies every adapter and no results are published. PASS means complete applicable evidence with no failed guided, coordinated or controller-assisted trial. It does not mean that guidance helped. Four harder tasks are used only with an explicit `--corpus` |
| Safe existing-install update | `./framework update plan` / `apply --plan`, or `sync` (preview) and `sync --yes`, in the source checkout (`scripts/framework_update.py`) | Existing user installs only (project installs and a custom `CODEX_HOME` are refused); explicit reviewed plan, verified backup and private operation log; the recorded hook choice is kept and a manifest whose hook choice contradicts its file list is refused; no pull, new install, hook trust or account change; not atomic under process kill or power loss |
| Hook events | Nine opt-in native command events | Definitions require native trust; cloud orchestration differs |
| Sensitive file hook | Direct-patch add/update/delete/move guard | Does not constrain arbitrary shell/MCP writes |
| Permission auditing | Metadata event log | No automatic approval or credential/command logging |
| Agent/session lifecycle | Actual event identifiers | No fabricated duration/status/token/cost fields |
| Post-edit quality | Quality-gate reminder, or an opt-in user-approved post-edit lint | Owner-global registry only (never installer-generated/trusted; no project-local approval), runs only on a recognized-successful edit, exact-root match (nested cwd not approved), direct argv (no shell/interpolation/`--fix`), own process group with best-effort TERM→KILL cleanup where incomplete work is reported as not-passed, exit-code-only privacy; Claude's file-scoped, check-only ESLint hook is not ported (different payload and approval model) |
| Compaction hooks | Lifecycle evidence | Automatic git/conversation snapshots remain unported |
| Prompt/agent hook handlers | Not installed | Current Codex parses but skips these handler types |
| Desktop notifications | Unported | Claude Notification event absent from current supported list |
| Custom statusline / output styles | Opt-in native footer example (`tui.status_line` built-in IDs: context remaining, native session token counters, usage limits, branch/directory); opt-in SDLC MCP footer provider (`.codex/framework/statusline.py`, Codex CLI 0.172.0 terminal UI, feature flag `tui_extensions_statusline`, selected in `/statusline`) that adds the framework build (release, commits since tag, short source SHA) labeled separately from the CLI version; and `SDLC \| <task>` title guidance for the current task | Unavailable values omitted, used tokens hidden while zero (input/output totals may show zero) and trailing items clip by width; the provider replaces the native row and skips fields the snapshot omits; Claude renderer, health, duration and cost/credit output unported; installers never edit config, register the provider or enable the flag; no desktop parity; title marker is model judgment where a native rename capability exists and means guidance loaded, not checks passed |
| Claude dashboard/cost collector | Unported | Claude JSONL schema/pricing cannot be reused for Codex |
| Auto-heal/watchdog/snapshot retention | Unported | Drift check and explicit repair only; no background daemon installed |
| Validation/CI | Separate Codex acceptance/mutation job, plus `scripts/run-checks.py` (`smoke`, `focus`, `standard`, `full`) for progress during work | Existing Claude suite remains independent. A runner subset covers that subset only and the required maintenance checks stand separately. CI runs normal discovery and `tests/codex/mutations.py` directly on Python 3.11, and uses the runner on 3.12 and 3.14 only for the focused mission outcome and receipt tests. Saved module times (`standard` with `--save-timings` or `--use-timings`) change order and shards only |

Each skill is accounted for:

| Treatment | Skills |
|---|---|
| Domain workflow/resource adaptation | api-contract-testing, browser-testing, ci-cd-templates, code-review-checklist, delivery, deployment-runbook, docker-deployment, experiment-loop, git-workflow, handoff, infrastructure-as-code, kubernetes-ops, library-docs, observability-stack, repo-context, security-scan, sre-runbooks, ui-guidelines, verified-handoff |
| Handwritten Codex runtime procedure | context-escalation, deep-analysis, deep-read, diverge, execute, investigate, multi-agent-orchestration, remote-triggers, scheduled-tasks, skill-creator, worktree-workflow |

All command templates: build-fix, checkpoint, commit-pr, compact, create-jira,
new-feature, optimize, quality-gate, resume-session, review-pr, save-session, tdd.
Compact and the session commands receive explicit portability rewrites via
`codex/overrides`. Review-PR, commit/PR, the Jira-issue and the new-feature-branch commands are
exported from provider-neutral canonical commands (their obsolete Codex overrides
removed), so both editions share one source — and, for commit/PR, one publication
contract. The remaining five commands retain domain steps with invocation/path adaptation.

All agents: api-backend, architecture-planner, code-quality, database-architect,
devops-automation, documentation-maintainer, frontend-specialist, incident-commander,
meta-agent, performance-optimizer, security-auditor, sre-specialist, test-automation.
Meta-agent is rewritten so future generated agents use Codex TOML, not Claude Markdown.

Independent reviewers reproduced these defects in the audited Claude baseline
(`509d282a195cc7a0e3b4d63b51b5f791be519eed`) before implementation. The file/line
references below are at that baseline commit and are historical audit evidence, not the
current Claude source:

- `global-config/hooks/file-protection.sh:8` reads only file_path/filePath. A dummy
  Claude Edit targeting .env exits 2; a Codex apply_patch targeting .env exits 0.
  `post-edit-lint.sh:7` has the same payload mismatch. The Codex edition uses a new parser.
- `install.sh:365` deletes a same-named skill before copying. `install.sh:844` prunes
  foreign hook basenames and `install.sh:893` replaces whole event arrays. The Codex
  edition never invokes that installer and rejects foreign collisions.
- `observability/collector.py:350` expects Claude sessionId/message.usage fields.
  At `:120`, unknown models fall back to Claude pricing. The collector is not installed
  or represented as valid Codex telemetry.
- `.claude/commands/commit-pr.md:63` says not to wait for CI before merging, and `:35`
  injects an assistant footer contrary to repository attribution instructions. The
  Codex rewrite honored exact-head checks, selected scope and owner conventions. (Baseline
  finding; the canonical command was later rewritten provider-neutral and the Codex
  override removed.)

These were the Claude edition's state at the audited baseline and lay outside this
adaptation's write scope; the Codex edition simply never reproduced them. They are kept
here as historical audit evidence — **not** a claim that the current Claude edition still
carries them. The Claude sources have since been revised under separate review (for
example, the installer now preserves foreign hook files and settings bindings rather than
pruning them, and the commit/PR command is provider-neutral with exact-head gates), so
verify the current Claude source at its own HEAD rather than from these baseline lines.
Passing the new adapter tests does not certify any Claude runtime mechanism either way.

Dependency-safe follow-up for complete runtime coverage: first implement a versioned
Codex telemetry/event adapter with no inferred pricing; then add notification/status
integrations supported by each host; finally design explicitly authorized snapshots
and reconciliation that preserves ownership, hook trust and user customizations. Each
needs independent behavior tests at the resulting exact SHA before a parity claim.
