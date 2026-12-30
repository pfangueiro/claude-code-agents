# Acceptance evidence by task

Choose the smallest complete set of checks that can distinguish success from a
plausible wrong result. Project and owner policy selects required gates; these
profiles add relevant questions, not universal tool, coverage or review quotas.
Record each requirement, affected contract, check, input identity and receipt.
Mark a requirement unresolved when no suitable oracle exists. Keep source-proven
conclusions separate from runtime captures and unverified hypotheses.

| Work | Required questions and discriminating evidence |
| --- | --- |
| Feature | Define acceptance examples before implementation, including invalid/boundary inputs; check affected integration and consumer contracts, compatibility and failure behavior. Existing behavior remains intact. |
| Bug fix | Reproduce the trigger and obtain a failing regression test before the fix; show the test passes afterward and unaffected cases still pass. Establish root cause, not only the absence of a crash. Independently confirm consequential test oracles. |
| Refactor | Preserve observable behavior, public contracts, ordering, error semantics and data shape; exercise callers and valid alternative implementations. A smaller diff alone is not evidence. |
| Performance | Define workload, environment, baseline and target; repeat comparable measurements and report variance, input sizes and resource costs. Verify correctness alongside speed. One fast run or an asymptotic guess is insufficient. |
| Support investigation | Capture actual symptoms and authorized read-only runtime evidence; distinguish repository failure from runtime, credentials, service availability and time limits. Test competing hypotheses. Preserve unknowns and contradicting evidence; a diagnosis does not authorize live repair. |
| Deployment | Pin the artifact/source and environment, verify configured CI, preflight, health and user-journey checks, and recovery/rollback evidence. Deployment and rollback each require their own operational authority; a code-review approval grants neither. |

Formatting, lint, types/build and tests answer different questions. Discover and
honor actual project commands. Run independent checks despite an unrelated format
failure; record dependencies that genuinely prevent execution. Missing required
evidence is INCOMPLETE; an actual blocking failure is FAIL. A justified inapplicable
check is NOT_APPLICABLE, not an unavailable check renamed to obtain PASS.

Use verified-handoff for exact-input execution receipts and delivery for independent
review/publication. Receipts alone do not establish that the chosen tests cover the
requirement. For fragile guards, prove a representative defect is rejected and a
safe counterexample is accepted; avoid tests that merely mirror implementation.

When the subject under evaluation is agent or workflow guidance itself, judge the
delivered outcomes, separately from how closely instruction text was followed or
whether an installer works. No provider call or additional runtime is required for
an ordinary delivery. Repository measurements are optional context, never an
acceptance verdict; see [repository-measurements.md](repository-measurements.md).
An opt-in baseline/candidate comparison is described in verified-handoff's
`references/agent-evaluation.md`; it supplements, never replaces, the task-specific
acceptance above.

## Execution levels

A level sets how much planning and reporting a request gets. It is advice for the
coordinator. Nothing enforces it, and it never sets the model policy's risk class. Choose
by consequence, how easily the result can be undone and how many parts depend on each other.

| Level | Fits | Work and report |
| --- | --- | --- |
| Simple | A question, a lookup, or one small reversible change with an obvious check | Answer a question or lookup directly. The assigned implementer makes a small change, and every check that applies still runs. The level itself adds no plan, extra worker, milestone or completion record. |
| Standard | One outcome with a known approach | A short acceptance list, the selected checks and the milestones below. |
| Complex | Dependent tasks, an open material decision, or an effect that is sensitive or hard to undo | The outcome contract, a task split, recorded decisions and the milestones below. |

- Every level keeps the gates that already apply. Assigned roles, material-decision
  agreement, project checks, security review, independent review, completion records and
  publication authority have their own rules, and a small change can need all of them.
- A change to security, user data, a public contract or a live system is never simple.
- Level and risk class answer different questions. The level says how much planning and
  reporting the work gets. The risk class says how costly a wrong result is. For example, a
  mechanical rename across dependent components can be complex work of routine risk, while a
  one-line change to a login check needs little planning and is critical risk.
- Raise the level when evidence shows more risk or more dependent parts, and say why.
  Lower it when evidence shows less, and keep every required gate.

Classify the request by the result asked for. Row names refer to the tables in this file.
A request with two types meets the evidence for both.

| Type | Usual level | Evidence to use |
| --- | --- | --- |
| Question | Simple | A direct answer from the source that settles it, with unknowns stated. |
| Research | Standard | *Research* row |
| Bug | Standard | *Bug fix* row, after the *Support investigation* row when the cause is unknown |
| Feature | Standard, or complex across components | *Feature* row |
| Refactor | Standard, or complex across components | *Refactor* row |
| Architecture | Complex | Options compared against the stated constraints, the reason each rejected option fails, and what would reopen the choice. Follow *Material-decision agreement* in the delivery skill. |
| Incident | Complex | *Support investigation* row for the cause and *Operations* row for the live state. Urgency grants no authority for a live change. |
| Security | Complex | *Security review* section, plus the row for the underlying change |
| Infrastructure | Standard, or complex on a live system | *Deployment* row for a release and *Operations* row for a changed system |
| Creative | Standard, or simple for a short piece | *Creative* row |

Use the *Performance* row for speed or cost work and the *Other* row for anything else.

Report a milestone when the state changes, at standard and complex levels. The labels are
the ones defined in the delivery rule's *Role reporting*.

| Milestone | Reported by | Label it can carry |
| --- | --- | --- |
| Implemented | Implementer | Reported |
| Checked | Role that owns the check | Receipt-verified, for the exact input in the receipt |
| Reviewed | Reviewer who authored none of the work | Independently verified, for the exact result reviewed |
| Published, merged or deployed | Coordinator | Receipt-verified, from the observed state of the target |

## Missions beyond code

The same outcome-first evidence applies to every mission (code, creative, research,
operations and anything else). Judge the delivered outcome against the user's stated
intent. Read-only questions, explanations and simple lookups are answered directly. Non-code
work carries no engineering ceremony (worktrees, SHAs, CI, test suites) unless the mission
actually involves a repository or a system with those gates. Routine decisions inside the
request stay the implementer's to make, and default roles do not change.

| Work | Required questions and discriminating evidence |
| --- | --- |
| Creative | Check the asked-for form, audience, length, tone and constraints in the delivered piece itself. Human taste stays explicitly unknown until the person judges it. Never report it as met. |
| Research | Answer the question asked, with traceable sources for each material claim. Separate findings, inference and gaps. A summary of the wrong topic or period is a failure, not partial credit. |
| Operations | Pin the target, observe the actual state before and after, and keep read-only diagnosis separate from authorized change. A command that ran is not a changed state. |
| Other | Write two or three concrete acceptance examples from the request before producing, then check the result against them. |

Intent versus substitution. A wrong but plausible output is the most likely failure, so
compare what was asked with what was delivered. Examples of substitution:

- asked for a playable game → delivered a design document about the game
- asked to summarise the March report → delivered a summary of the February report
- asked for a 300-word bio → delivered 900 words, or a bullet list
- asked to fix the failing test → delivered a skipped or deleted test
- asked to restart one service → restarted the whole host

Test content, not merely the container. A file that exists, parses or has the right name
is a container. Open, read, play or render it and check the substance the user asked
for. An empty slide deck, a placeholder chart or a valid JSON file with wrong values
passes a container check and fails the outcome.

- An independent verdict is recorded before the producer's claims are read. The verifier
  sees the request and the raw output first, so the producer's summary cannot anchor it.
- Unknown requirements stay unresolved. Record them, ask when material, and never fill
  them with a guess reported as met.
- Manual evidence records a reference to what was examined and the observation made
  there. A passing machine check alone never shows that a qualitative requirement is met.
  Evidence covers everything the criterion claims, so a criterion about every scene needs
  every scene checked, not a sample.
- Every percentage states its denominator (for example 18 of 20 sources checked, 90%).
  A rate without the count it is taken from is not evidence.
- Every warning gets a disposition before closure, recorded in its disposition field as
  `fixed`, `accepted` (with the reason), `out_of_scope` or `unresolved`. The disposition
  field is read as written and never inferred from the resolution text. An `unresolved`
  or missing disposition keeps the outcome INCOMPLETE. An unexamined warning is a gap, not
  a pass.
- Human taste, preference and satisfaction stay explicitly unknown until the person
  judges them. Report them as unknown, never inferred from the producer's own view.
- For subjective or large output (a long document, many generated items), check a
  representative slice in full and name the slice and its share of the whole. A slice
  supports a claim about that slice only, never a criterion stated for every item.
- No unearned assertion. Report a requirement as met, a profile as ready or a check as
  passed only when recorded evidence shows it. Anything else stays unknown or INCOMPLETE.
- An actual FAIL stays FAIL and is never downgraded to INCOMPLETE. INCOMPLETE means
  evidence is missing. When both apply, the verdict is FAIL and the missing evidence is
  still listed.

Substantial deliveries end with a completion record checked by
`scripts/outcome.py check FILE` before a full outcome is claimed (fields and format in
[outcome.md](outcome.md)). A simple lookup or one-line answer needs no record. When the
check is unavailable or the record is invalid, evidence is INCOMPLETE unless a known
failure makes it FAIL.

## Capability readiness

Before relying on a provider, profile or tool for a material capability, run a real
readiness check per profile per material capability. That means an actual runtime init
followed by a benign tool task that exercises the capability (for example reading one
known file, or a no-op query). Opening a session, logging in or `--help` alone is not
readiness. Sign-in or auth status alone is not readiness. One eligible profile is enough.

- Use owner-approved profiles only, as listed by an existing approved routing, a
  configured owner pool file or the owner's explicit routing labels.
- Readiness comes before any assignment. A pool planner receives the recent benign task
  references per profile and per pending task, so each assignment rests on a check of the
  capability that task needs.
- A readiness reference is stale when it predates the current wave, or when the session,
  auth state, an availability hold, the task's needed capability or any part of the setup
  in *Match the exact assignment* has changed since it ran. Check a stale reference again
  before dispatch.
- Record the setup, what ran and its result for each profile and capability checked.
- When a native capability is unavailable, an explicit procedural fallback is acceptable
  only with evidence that it actually produced the needed result, and it is reported as a
  fallback.
- A missing required capability means INCOMPLETE for the work that needs it.
- A direct CLI invocation is not a native workflow unless that has been proven by such a
  check.
- Never auto-discover accounts, log in, switch profiles or change billing to pass a
  readiness check. Use only owner-authorized profiles. Owner-requested local profile
  discovery goes through `scripts/worker_pool.py` (delivery skill *Worker pool*), and
  every profile it finds still passes this check before it receives work.

### Match the exact assignment

A readiness result covers only the setup it ran in. Check with the setup the task will use.

| Part | What must match |
| --- | --- |
| Profile | The approved profile that will run the task |
| Working directory | The same cwd and checkout. A linked worktree needs its own check, since a pass in the main checkout does not cover it |
| Path | The place the task will write, including any protected folder such as `.claude/` |
| Launch flags | The same permission mode, tool lists, added directories and sandbox options |
| Permission and effect | The same tool and kind of effect. A successful Read does not show that Edit, Write or Bash works |

- Prove an edit with one benign, reversible edit that the owner authorized, inside the
  task's write scope. Restore the original bytes and confirm that no difference remains.
  Without that authorization run no edit probe and record edit readiness as unknown.
- A check never grants a permission, changes a setting, widens scope, retries a refusal,
  changes billing or starts a worker or controller. A refusal, or a prompt nobody can
  answer, is the result.
- Any gap keeps the work that needs the capability INCOMPLETE. Name the part that failed,
  who can clear it and the next step. For example, "Edit under `.claude/` was refused in the
  task worktree. The owner decides on the permission. The proposed edit is in the task log."

### Ready is not run

- **Planned** means a selection or pool plan exists. PLAN_READY and an assignment are plans.
- **Ready** means the check above passed for this exact setup.
- **Executed** means the task itself ran and its terminal result and receipts were collected.

Report the state the evidence shows. A plan or a readiness pass is never reported as work done.

## Security review

Security-relevant work touches authentication or authorization, sessions, cryptography,
secrets handling, input handling (SQL and other injection surfaces, redirects, file
upload) or user data. Besides any security checks the project requires, it needs:

- One independent, qualified security review of the exact result: a reviewer with
  security capability (for example the security-auditor role) who authored none of the
  work. A security reviewer qualified for the whole acceptance brief may also be the one
  independent verifier unless a stronger explicit project or owner policy (for example
  distinct named reviewers) requires separate reviewers; that policy governs even when one
  reviewer could cover both briefs. A security reviewer that is not that verifier is added
  beside it, never as a stacked second general review.
- A scanner (`security-scan`, dependency or pattern tools) supplies evidence to the
  reviewer. It never substitutes for the review.
- A missing, unavailable or unqualified security review, or missing evidence it needs,
  makes acceptance INCOMPLETE, never PASS.
- A role guide applied inline in the authoring session adds expertise; it is not
  independent review. Independence needs a separate actual reviewer that did not
  produce the work. A native profile's tool or sandbox limits count only where the host
  actually enforces them, and no guide grants authority. Inline guidance never supplies
  author independence. Existing profile selection (native roles where available) stays
  unchanged until pilot evidence establishes a change.

## Selecting checks

Select checks by what the change can affect and by the project's actual gates, not a
blanket build or full suite for every edit:

- Behavior: tests that exercise the changed behavior, its affected callers,
  integration/consumer contracts and security boundaries. A bug-fix regression test
  is RED before the fix and GREEN after.
- Build, type check or wider suite: when project policy or CI requires it, or when
  the change can affect what it covers (shared code, types, build configuration,
  dependencies, generated output).
- Prose: a trivial, reversible, nonbehavioral wording change needs no new test. Text
  that a checker, installer, exporter or consumer reads is behavior for that reader
  and keeps its check.
- Required gates: project-required CI and a repository's own maintenance checks stay
  required; a faster delivery never drops or weakens them.
- Model or effort: a different model or effort is not by itself a reason to rerun a check
  whose input, argv, configuration, toolchain and environment are unchanged. A check whose
  result depends on the model, such as an agent evaluation, records the model as part of
  its identity. A claim about which model ran needs a `model_check.py verify` result (see
  [model-policy.md](model-policy.md)) that shows the served model; it is evidence about the
  run, not acceptance of the work.
- Edit-time feedback, such as a post-edit lint hook, is not an acceptance check.

### Evidence by outcome

Advice for choosing evidence that fits the result. It adds no gate.

| Result | Evidence that fits | What it leaves open |
| --- | --- | --- |
| A commit | verified-handoff receipts for the full SHA. When the planned checks are commands, `scripts/outcome.py check FILE --receipts MANIFEST` can verify them ([outcome.md](outcome.md)) | Whether the checks cover the criteria, and independent review |
| Uncommitted or source-only work | A digest or snapshot of the exact bytes with a source-only receipt. Use `check FILE` without `--receipts`, which accepts commits only | Any claim about a commit |
| Manual or non-code work | A reference to what was examined and the observation made there (*Missions beyond code*) | Taste, until the person judges it |
| A live system | The named target, its observed state before and after, and the time of each observation | Its state after the last observation |
| Independent review | A verdict from a reviewer who authored none of the work, naming the exact result covered | Receipts never prove the review or its independence |

Label each claim with the *Role reporting* labels in the delivery rule.

## One plan, one owner per check

The delivery's predeclared plan lists each check once with the role that runs it.
Other roles cite that receipt instead of running the same command. A receipt is
reusable only when every item below holds for the current need.

- [ ] **Result.** It passed. A failed, unavailable, pending, unknown or stale result is
      never reused as PASS.
- [ ] **Scope and input.** Both are the same. For a commit that is the exact SHA, and no
      other SHA's receipt stands in. For source-only work it is the recorded content
      fingerprint or snapshot of the relevant bytes plus a description, compared with the
      current bytes and context. A label or description alone never establishes identity.
- [ ] **Command.** argv and cwd are the same.
- [ ] **Setup.** The check's configuration, dependencies and toolchain are the same.
- [ ] **Freshness.** Any environment the result depends on still holds, such as live
      health, authentication, services or time-sensitive data.

One valid receipt can feed several stages at the same input (task acceptance, quality
gate, review, pre-push) without repeating the command.

Verifying a receipt checks its structure and recorded input; it executes nothing and
does not show that the current source or environment still match. That verification
checks history and logs, not current applicability: whoever reuses a receipt compares
its recorded identity with the current input. Reviewers
independently assess requirement coverage, the diff and the raw logs. Rerun a check
only for a concrete unresolved risk — a missing or contradictory log, suspected
flakiness, an input or environment the receipt does not cover, or a check that does
not exercise the change — and state that reason first. A changed role or session is
not a reason.

Declared repetition is not a rerun. When the check design itself requires repeats —
benchmark samples (see Performance above), sampling, a reliability or flakiness
investigation, or a freshness probe of live state — predeclare the reason and the
required trials, record each trial's identity and keep every actual receipt, failures
included. Never rerun until a failure happens to turn green, and never report one
sample in place of the agreed set. This adds no receipt field, form or service.

## Freezing and new heads

Freeze a coherent slice, and later the final candidate, before running its expensive
checks. A receipt or verdict covers only the exact input it names. After a new head,
the original receipts, logs and verdicts stay unmodified as truthful history for
their original input. A v1 receipt cannot be relabelled to another SHA, even when the
trees match, and no cross-SHA equivalence reuse is defined, so the new head needs a
current receipt for every applicable check and a new independent verdict covering its
delta. That includes checks whose result depends on Git metadata (for example an
installer that embeds the source SHA) and live health, authentication or environment
probes. A delta review may use prior findings and evidence, but it is an explicit
decision at the current head, never automatic approval or a CI bypass.

Example. Commit A passes its unit and lint checks, and a reviewer approves A. A late fix to
one file creates commit B.

| Evidence | For A | For B |
| --- | --- | --- |
| Unit and lint receipts | Stay valid history | Do not carry over. Record every applicable check again on B |
| Review verdict | Stays valid history | Does not carry over. A reviewer covers the change from A to B |
| Material decision | Stands | Stands while its premise, scope and input are unchanged |

Until B has its own receipts and verdict, B is INCOMPLETE. If one of its checks fails, B is FAIL.
