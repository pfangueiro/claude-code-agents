# Task contract

Field lists for the live outcome contract and its tasks. Fill only what applies;
omit empty sections rather than writing placeholders.

## Outcome contract

One per delivery, amended in place.

- **Outcome:** the observable result that counts as done.
- **Intent:** what was asked, in the requester's terms, and the plausible substitutions it
  rules out (acceptance by task, *Missions beyond code*).
- **Level and type:** simple, standard or complex with the reason, and the task type
  (acceptance by task, *Execution levels*).
- **Unknowns:** requirements and taste judgments not yet resolved. They stay unknown until
  resolved and are never reported as met.
- **Readiness:** per profile and material capability, the exact setup (cwd or linked
  worktree, path, launch flags, permission and effect), the benign task that ran and its
  result. Each gap names its owner and next step (acceptance by task, *Capability readiness*).
- **Worker pool:** inherited single account, or the approved routing source with
  discovered profiles, assignments, unknown or blocked profiles and the limits applied
  (SKILL.md *Worker pool*).
- **Completion record:** for substantial work, the record file and the result of
  `scripts/outcome.py check FILE`. Retain FAIL for failed criteria and INCOMPLETE for missing evidence.
  Simple lookups need none.
- **Input revision:** the requirements and instructions version this delivery serves.
- **Premise:** facts verified in source, with file and line.
- **Base identity:** repository, branch, exact SHA, toolchain versions, dirty state.
- **Roles:** coordinator, implementer, independent verifier, and where each
  assignment came from (default, explicit owner instruction, project instruction).
- **Model policy:** inherited (no or inactive owner policy) or the owner policy digest in
  use. Model choice never changes roles, authorization or checks.
- **Authorization:** effects allowed (commit, push, PR, merge, release, deploy)
  and who granted them. Unlisted effects are not authorized.
- **Decisions:** each material decision (SKILL.md *Material-decision agreement*):
  one-line statement, the premise and input it rests on, proposer, the Codex and the Claude position (agree, disagree,
  unavailable or unknown) each with a short evidence ref such as a message, commit or
  log path, any reconciliation, the state (agreed, held INCOMPLETE, escalated to the
  owner) and what would reopen it. Unknown stays unknown; never infer agreement.
- **Checks:** predeclared commands, the gate each one feeds and the one role that
  runs it; other roles cite its receipt (*Evidence by outcome* and the reuse checklist in
  `acceptance-by-task.md`).
- **Manifest:** expected changed paths.
- **Gaps:** unavailable providers, reviewers or checks, by name.

## Task card

- **ID** and one-line goal: one coherent slice by dependency, responsibility and
  acceptance; about 30 minutes is a planning heuristic, not a limit.
- **Depends on:** task IDs that must be terminal first.
- **Write scope:** paths this task may change; scopes of parallel tasks are disjoint.
- **Worktree** and base SHA.
- **Routing:** provider role and capabilities or skills the task needs.
- **Risk and model:** the coordinator's risk class (routine, complex or critical) and
  required capabilities; the model is inherited or a PLAN_READY selection record
  (binding, requested model and effort, policy, request and capability digests). One
  choice per slice (see `model-policy.md`).
- **Checks:** subset of predeclared checks this task must pass.

## Receipt

Recorded by the process that ran the check, never reconstructed from memory.
Another role cites an existing valid receipt by location instead of rerunning the
check; a receipt is never copied, edited or relabelled to another input.

- Task ID, provider, profile, session, worktree, base SHA.
- Command, start and end time, child exit code or signal.
- Provider terminal result and any unresolved background task or later event.
- Requested, selected and observed model and effort, each recorded separately; unknown
  stays null, and an agent's statement about its own model is not evidence.
- Log locations: child process output and provider event log, both complete.
- Admission outcome, recorded separately: passed, failed, timed out, killed,
  interrupted or not run.

## Result identity

- Result commit SHA, or a digest of the exact dirty bytes when uncommitted.
- When it was frozen and which receipts it was reconciled against.

## Review identity

- Reviewer, provider and session.
- Input revision, base identity and result identity the review covered.
- Verdict and findings, each bound to that result identity.
- Covers only that result identity. After remediation, a new head or input drift,
  keep the superseded verdict and its receipts unmodified as history and obtain a
  new verdict covering the delta at the new identity; prior findings may inform it,
  never approve it automatically.

## Final report

- Changed paths, compared with the manifest.
- Base, result and review identities.
- Exact commands and statuses from receipts.
- Model evidence: inherited, or the selection record and its `verify` outcome.
- State per effect: implemented, reviewed, merged, deployed — each yes or no.
- Review findings: blockers with requirement and reproduction, then suggestions.
- Remaining blockers: gate, owner, next executable step.
- Limitations and integration dependencies.
- Material decisions: state and evidence refs for each.
- Outcome evidence: completion record check result, warnings with their dispositions,
  every percentage with its denominator, and unknowns including taste.
- Worker pool, when used: observations per profile, unknown or blocked profiles and limits.
