---
name: delivery
description: Provider-neutral delivery procedure for implementation outcomes. Grounds work in project rules and an exact SHA, keeps one live outcome contract, splits work into short dependency-ordered tasks with write scopes, assigns implementer and independent verifier roles, collects real check receipts, and treats review, publication, merge and deployment as separately authorized states. Use when asked to implement, fix, ship or land a change through review or merge. Not for read-only questions, explanations or lookups; answer those directly without launching workers.
---

# Delivery

Carry an implementation outcome from premise to an honestly reported state. Loading
this skill is guidance only: nothing is executed, dispatched, reviewed or published
until a real tool call or process does it and its receipt is collected.

## Scope

- Use for outcomes that change source, configuration or external state.
- Read-only questions, explanations and lookups do not launch workers.
- Keep effort proportional. A one-file fix is one task; there are no fixed task
  counts, file caps or coverage targets. Pick the level and task type in acceptance by
  task (*Execution levels*). A level never removes a required gate.
- Non-code missions (creative, research, operations and others) use the outcome evidence
  in acceptance by task (*Missions beyond code*) without engineering ceremony. Simple
  lookups and one-line answers are answered directly and need no completion record.
- A substantial delivery claims its full outcome only after its completion record passes
  `scripts/outcome.py check FILE` (format in [outcome](references/outcome.md)). A failed
  requirement is FAIL. Missing evidence is INCOMPLETE. FAIL dominates when both apply, and
  the missing evidence is still listed. No unearned assertion. A state such as met, ready,
  reviewed or passed is reported only from recorded evidence. Before relying on a provider
  or tool, follow *Capability readiness* in acceptance by task for the exact profile,
  checkout, path, launch flags and effect. A successful Read does not prove an Edit.

## Roles

```text
Codex coordinates  -->  Claude implements  -->  Codex verifies in a fresh session
contract, checks        change, receipts        source, diff, receipts, verdict
                               ^                            |
                               +---- blocker or new head ---+
```

The diagram shows the default roles and starts nothing. The verifying session authored none
of the work, and each new head needs its own checks and verdict.

- Default: Codex coordinates and independently verifies; an actual Claude
  execution implements. Only explicit owner or project instructions override it.
- The default assigns roles; it does not start a dispatcher. A role is fulfilled
  only when a real controller or CLI invocation runs it.
- Never hardcode accounts, profiles, models or paths. By default inherit configured
  CLI defaults (model and effort included) and report the model actually observed.
  Only an active owner model policy permits a per-invocation model or effort request
  (see *Model selection*). Every managed dispatch still runs *Model preflight* first.
- An unavailable provider or reviewer stays a named gap, for example
  `independent review: not performed (verifier provider unavailable)`. Same-provider
  self-review is never reported as cross-provider review.
- An existing configured controller owns dispatch and STOP (see *Optional persistent
  controller*). Without one, a direct CLI invocation is a fallback. It preserves
  identity (provider, profile, session) and every gate, and is not reported as managed
  delivery.

## Workflow

1. **Ground.** Read project instruction files and verify the request's premise
   against source. Record the base identity: exact SHA, toolchain versions and
   dirty state. For an unfamiliar repository run /repo-context first.
2. **Contract.** Write one live outcome contract
   ([task contract](references/task-contract.md)). Amend it in place when scope
   changes; do not keep parallel copies.
3. **Decompose.** Split by dependency, responsibility and acceptance into coherent
   logical slices, not administrative fragments; about 30 minutes per task is a
   planning heuristic, never a hard slicing rule. Each task has dependencies, a write
   scope and capability routing. Disjoint write scopes may run in parallel in
   separate worktrees; coupled work runs sequentially.
4. **Predeclare.** Name the checks, the one role that owns running each, and the
   expected changed-path manifest before execution starts. Select checks and map
   requirements to discriminating evidence using
   [acceptance by task](references/acceptance-by-task.md); unavailable required
   evidence means incomplete acceptance, not a successful zero. Other roles cite an
   owned check's valid receipt rather than running the same command again.
5. **Execute and collect.** Run *Model preflight* before each worker dispatch. Freeze a
   coherent slice before running its expensive checks, so one run (or one predeclared
   set of repeated trials; see acceptance by task) serves every stage at that input. Gather actual terminal
   receipts (command, exit status, log location) with /verified-handoff. A pending, killed or timed-out run is not
   a pass. See *Provider lifecycle* for when a provider run counts as complete.
6. **Freeze and reconcile.** Freeze the result identity: the result commit SHA, or
   a digest of the exact dirty bytes when uncommitted. Worktree diff, task result,
   report and PR must agree with that result and the manifest. Explain every
   difference or treat it as a defect.
7. **Independent review.** Run *Model preflight* for the reviewer's own surface, since a
   review can use another model than the session that starts it. The reviewer sees requirements, source, diff and raw
   artifacts before any producer conclusions. Findings and the verdict are bound
   to the input revision, base identity and frozen result identity. A blocker
   states the violated requirement and a reproduction; low-impact suggestions are
   labelled as such. The reviewer assesses coverage, the diff and raw evidence
   independently, cites valid receipts at that identity and reruns a check only for
   a named unresolved risk.
8. **Remediate.** Preserve failure evidence; do not overwrite logs. Remediation,
   a new head or input drift ends the bound verdict's coverage. Earlier receipts and
   verdicts stay unmodified as history for their original input; freeze the new
   result, run the checks applicable to it and obtain a verdict covering its delta
   (see *Freezing and new heads* in acceptance by task). After repeated failure through the same mechanism, change
   strategy instead of retrying.
9. **Publish.** Required local checks pass and an independent verdict without
   unresolved blockers covers the exact result before push or PR; otherwise hold.
   Merge requires the configured CI and approval at the exact head SHA, verified
   ancestry and existing authorization. Report implemented, reviewed, merged and
   deployed as distinct states.
10. **Continue.** Proceed through remaining authorized slices while attended. Once
    acceptance and required gates are satisfied, proceed to authorized delivery or the
    report; do not invent work to fill time. Do not create watchers, schedules or
    operational authority that was not granted.

## Material-decision agreement

A material decision is a choice that changes the outcome, scope, architecture or public
contract, security or data handling, the risk class, the required checks or gates, or the
effects requested. Routine lookups, edits inside an agreed scope, check reruns and
repeated sign-off are not material decisions.

- Before work that depends on it, or any effect, record an explicit affirmative position
  on the same decision from Codex and from an actual Claude execution. Silence or a
  missing reply is not a position. Two models of one provider are one provider's position,
  and no provider records a position for the other (no self-approval).
- A proposal counts as its provider's own position; the other provider replies once. Reuse
  an existing explicit response or record for the same decision instead of asking again.
- Only a stated position counts. A child exit 0, an independent review by itself, or one
  provider's report about the other's view is not evidence that both endorsed the same
  scope, acceptance and authorized effects. A prior planning, implementation or review
  reply counts only when it actually states that provider's position on the same material
  decision.
- If the owner supplies new direction, record it as the owner's and reconcile only the
  decision it changes. A human override is the owner's decision; it is never counted as
  both providers agreeing.
- On disagreement, allow at most one evidence-based reconciliation. If disagreement
  continues or a provider is unavailable, hold the affected work INCOMPLETE and escalate
  to the owner; unaffected work continues.
- Either provider may flag a concrete material change that reopens an agreement: changed
  requirements, scope or acceptance; new evidence contradicting its premise; a new
  security, data or compatibility consequence; a changed effect or authority; or a failed
  check the decision relied on.
- Agreement is not authority. It grants no external effect, does not replace owner
  authorization, and does not replace independent review of the exact result commit.
- Record each decision in the outcome contract's *Decisions* with short real evidence refs;
  unknown stays unknown. There is no recurring worker, quota, service, logging system or
  receipt field for this.
- With the optional controller, the human operator ensures agreement before `submit` or a
  material `readmit`; the controller does not verify it.
- Reuse a recorded decision only while its premise, scope and input are unchanged. A new
  head that leaves them unchanged keeps the decision, and it still needs its own checks and
  review (*Freezing and new heads* in acceptance by task).

### When only one provider is available

A missing provider removes no gate. The case decides what can continue.

| Case | What one provider can do |
| --- | --- |
| Routine choice inside the agreed scope | Decide and continue. No second position is needed. |
| Material decision | Record its own position and mark the other unavailable. Hold the dependent work INCOMPLETE and escalate to the owner. An owner decision is recorded as the owner's. |
| Independent review | Under the default roles Codex verifies, so a missing Codex verdict is a named gap and acceptance stays INCOMPLETE. When explicit owner or project instructions assign a same-provider reviewer, use a separate session that authored none of the work and report it as same-provider review. |
| Publication | Prepare the handoff. Push, PR, merge and deployment wait for every gate in *Workflow* step 9 and the authorization each one needs. |

Count a provider as available only after *Capability readiness* passes, and count its run
as complete only under *Provider lifecycle*.

## Provider lifecycle

- A child process exiting 0 is not completion. Completion also requires the
  provider's own terminal result to report success (not an error, permission
  denial or interruption) and no unresolved background task or later lifecycle
  event.
- Before cleanup or removing anything a run depends on, collect every predeclared
  check's actual receipt and both complete logs: the child process output and the
  provider event log.
- Record child exit code or signal separately from the admission outcome (whether
  the result is accepted as complete).
- An interrupted or incomplete run keeps its recorded outcome. A later recovery is
  a new boundary with its own receipts; it never relabels the earlier history.

## Model preflight

Run this check before every worker or reviewer dispatch in these workflows, even when it only
inherits its model. It reads configuration and sends no model turn. Nothing intercepts a run
started outside these workflows, and the check never runs at startup or in the background.

```bash
python3 <this skill directory>/scripts/model_check.py check --surface SURFACE
```

Resolve the path from this installed skill, not the shell working directory. In a framework
source checkout `./framework models check` runs the same helper. Name the surface that will
really start the run, because each one resolves its model differently.

| Surface | Use it for | What decides the model |
| --- | --- | --- |
| `codex-review` | Native Codex review | A configured `review_model` wins over the session model. Add `--session-model` when it is known. |
| `codex-cli` | `codex exec` and ordinary runs | Add `--role review` for a review through exec, which ignores `review_model`. |
| `codex-spawn`, `codex-fork` | Codex collaboration workers | Add `--agent` for a named type. Its definition can win, and a fork keeps the parent model. |
| `claude-cli` | A Claude CLI run | Flags, environment, settings and a configured fallback. |
| `claude-agent` | A Claude agent call | Add `--agent` and `--session-model`. The definition or environment can win, and a fork ignores a model request. |
| `delivery-controller` | The persistent controller | Add `--provider`. See *Model selection* for its opt-in. |

Add `--cwd` for the project of the run and `--config-dir` for each profile that will be used,
because access and settings can differ. Pass a model or effort only when you will really
request it. One result serves identical dispatches until a setting, profile, client or model
changes or a run is rejected.

- **READY** means no conflict was found. Dispatch. It does not show which model will answer.
- **FAIL** is a confirmed conflict. Hold that dispatch before anything is spent. Use an
  alternative only when the owner already approved for the same provider, profile and role a
  model with the required capabilities, supported effort and cost limit. Then say which model
  changed and why. Otherwise report the conflict and its fix, and continue independent work.
- **INCOMPLETE** means something is unknown and is common without a model catalog. Routine
  inherited work continues with the gap noted. Hold it when the task needs a specific model or
  effort, or when a listed warning shows a conflict such as `model-not-in-allowlist`. A model
  missing from a catalog is unknown, not rejected.

A policy result of INHERIT is not a compatibility check, so this step still runs. Use `--probe`
only with `--cli` and the absolute path of the exact CLI the user approved for metadata. Never
send a test prompt to find out whether a model works. Price, quota and billing stay unknown
unless the owner supplied them.

When a run is rejected or its result is unclear, reconcile its side effects before another
attempt. Never switch provider, account or billing to get past a rejection, a limit or a safety
response.

## Model selection (opt-in)

Default: with no owner model policy, or an inactive one, inherit the native configuration
and claim no selection. An owner opts in once with a private policy; see
[model policy](references/model-policy.md).

`scripts/model_check.py` is the entry point for both policy versions.

- `status` shows the policy state and version. `preview` explains what the policy would approve
  and keeps no record. `select` prints the record to keep and runs nothing. `verify` compares a
  finished run with that record. `preferences` prints portable inactive data with no authority.
  `scope` prints the machine, client and profile digests that version 2 needs.
- Version 1 policies keep using `scripts/model_policy.py` with unchanged behavior, and the entry
  point hands them over.
- Version 2 approves candidates per provider, role and risk class, and binds the evidence to
  one surface, client, profile, account label and machine. Only a request in `enforce` mode can
  be verified. A `preview` request plans beside existing behavior. Proof `served` needs the
  observed served model, while proof `request` claims only what was requested.

Rules for both versions.

- The coordinator declares each slice's risk class (routine, complex, critical) and
  required capabilities in the request, and workers cannot lower them. A candidate that lacks a
  required capability is refused.
- Only PLAN_READY permits a model or effort request, and only on the surface it names. INHERIT
  claims no selection, and anything else is INCOMPLETE. It is never a silent weaker model, and
  never a role default reported as selected.
- Selection never moves to the newest, largest or highest-effort model by itself. A new release
  is a candidate until the owner approves it.
- Model and effort never change roles, permissions, write scopes, verification gates or
  reviewer independence. Choose once per coherent slice; a model change alone is not a
  reason to rerun unchanged checks.
- Record the planned, requested, client-adjusted and served values separately, with any
  reroute or fallback. A null stays unknown. A picker, banner, exit 0 or the model's own words
  do not show what was served.
- When the task needs proof of a model or effort and the client cannot show the served model or
  effort, the selection claim is INCOMPLETE. The code verdict is reported separately.

The persistent controller inherits native configuration by default. A version 1 policy is
always `controller-unsupported` there. Only an active version 2 policy whose
`controller.enforce` list names the provider and role opts that pair in. The controller then
rechecks before release and compares the result afterwards, and missing required proof holds the task.

## Worker pool (opt-in)

Default: one Claude account and fresh sessions are enough. Nothing discovers profiles or
balances load unless the owner requests it under explicit routing authority. A stored
owner preference counts as the owner's opt-in. An owner-configured private pool file
`~/.config/sdlc/claude-pool.json` is standing routing consent within the profiles and cap
it lists. `scripts/worker_pool.py` is the helper for this. Run
`python3 <this skill directory>/scripts/worker_pool.py --help` for its commands. See the [pool guide](references/worker-pool.md).
Keep ordinary single-profile behavior when no pool is configured or requested. An
invalid configuration never authorizes other profiles.

- Honor an existing approved pool routing first. Use owner-approved profiles only, the
  ones that routing or the pool file lists.
- Discover local Claude profiles only on that owner request. Discovery never logs in
  unprompted, changes billing or reads or reports credentials. It never runs on
  installation, update or in the background, or during unrelated read-only work.
- New work eligible for parallelism follows these steps in order.
  1. Run *Capability readiness* (acceptance by task) on each owner-approved profile
     before any assignment. Sign-in or auth status alone is not readiness.
  2. Invoke the planner within the approved list. With the pool file configured use
     `plan FILE --configured --claude /absolute/path/to/claude`. Without that file, use
     only the owner's explicit routing labels as `--allow LABEL`. Give the plan the
     recent benign task references per profile and per pending task, so every
     assignment rests on a readiness check of the capability that task needs. The
     planner assigns new tasks only and never switches a running task to another
     profile.
  3. Repeat *Capability readiness* for any assigned profile whose reference is stale,
     before dispatch. Then actually dispatch each assignment in its own disjoint
     worktree. A plan is not a dispatch, and an assignment never started is reported as
     not run.
- Record observations per profile (readiness, assignment, outcome), every unknown or
  blocked profile with its reason, and the limits that applied. Unknown stays unknown, and
  a blocked profile is never reported as used.
- Never hardcode identities, profile names or paths. Pool routing never changes roles,
  permissions, gates or reviewer independence.

## Recovery

- Preserve task ID, provider, profile, session, worktree, SHA and evidence.
- Incomplete provider termination (timeout, crash, quota, kill) is never completion.
- No silent retry, profile switch or billing switch.
- Clean up only identified processes this delivery owns, and only after their
  checks are terminal.
- Revalidate drift (head SHA, base, dirty state) before resuming.
- Every blocker names the gate, its owner and the next executable step.

## Optional persistent controller

`scripts/controller.py` in this skill directory is an optional operator CLI for local
persistent delivery, for one repository on one host. It stays off until an owner runs
`setup` for one repository, or `init` from an owner-private policy. It never installs,
schedules or starts itself. Installing or loading this skill runs nothing.

- State lives in a private directory outside the repository, its worktrees and the
  installed skills tree (for example under `~/.local/state`). `setup`/`init` refuse
  other placements before writing anything; an unprovable layout is INCOMPLETE.
- A candidate's instruction or native policy changes are review material only. The plan
  is held INCOMPLETE for attended review; a changed policy is never adopted.
- Policy, plans and authority declarations are owner files, never worker text. Do not edit policy
  snapshots, the ledger or request files in place. A policy, runtime or rules change
  is recorded only by an explicit `reconcile` under STOP.
- `submit` only queues a request. A running controller admits it. Queued, admitted,
  executed, verified, integrated, published and merged are distinct states.
- `run` is a foreground process. `stop` records a durable STOP that only `resume`
  clears.
- External publication needs an actual approving review of the current integrated
  candidate from an owner-configured Codex profile. Without one, local work is kept and
  publication is INCOMPLETE with an attended handoff.
- One Claude account is enough: every attempt is a fresh session. Extra owner-configured
  profiles are used only when observed availability, dependencies and review capacity
  make them eligible.
- `recover` settles owned work and never removes a worktree. Only the explicit
  `cleanup-workspaces --plan-id <id> --actor <name>` under STOP removes confirmed clean,
  journal-bound worktrees of one plan; branches, commits and history are kept.
- Lost or unproven effect evidence stays `unknown` and is never retried. Nothing claims
  exactly-once delivery or process containment.

Before setup, run `python3 <this skill directory>/scripts/controller.py --help` and read
the repository's `docs/PERSISTENT-DELIVERY.md` operator guide.

## Project adapters

Repository-specific policy (base branch, release, issue tracking, required checks)
lives in that project's own instructions or adapter skill. Adapters add policy for
their repository; they never become universal exceptions to this procedure.

These procedures are guidance, not an enforcement engine; compliance is shown by
the receipts, not assumed.

## Resources

- `references/task-contract.md` — outcome contract, task card, receipt, review
  and final report fields.

- `references/acceptance-by-task.md` — proportional behavioral acceptance profiles,
  check selection and ownership, receipt reuse and new-head evidence.
- `references/outcome.md` — completion record format for substantial deliveries.
- `scripts/outcome.py` — local `check FILE` helper for a completion record.
- `references/repository-measurements.md` — optional measurement and task-grounding limits.
- `references/model-policy.md` — model checks, opt-in model selection and model-version
  lifecycle. Inactive examples are `references/model-routing.example.json` (version 2) and
  `references/model-policy.example.json` (version 1).
- `scripts/model_check.py` — read-only model preflight, and policy `scope`, `status`, `preview`,
  `select`, `verify` and `preferences`.
- `scripts/model_routing.py` and `scripts/model_policy.py` — the version 2 and version 1 policy
  helpers behind it.
- `scripts/controller.py` — optional local persistent-delivery operator CLI (off until
  set up).
- `scripts/worker_pool.py` — owner-requested local profile discovery and pool planning
  (see *Worker pool*; commands in its `--help`).
