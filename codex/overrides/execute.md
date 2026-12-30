# Execute a goal with Codex

Turn the requested goal into dependency-safe tasks and carry it through verification.

1. Work from the user's described outcome for any mission (code, creative, research,
   operations or other). Answer read-only questions and simple lookups directly. Pick the
   task type and level (simple, standard or complex) with the delivery skill's
   `references/acceptance-by-task.md` (*Execution levels*), and report its milestones as
   states change. Non-code
   goals use the delivery skill's `references/acceptance-by-task.md` (*Missions beyond
   code*) and skip engineering ceremony that does not apply. For code, record the exact
   input SHA, working-tree changes, acceptance criteria and existing
   authorization. Read the relevant source before designing a change. A material
   decision needs explicit Codex and actual Claude positions before dependent work
   ($sdlc-delivery *Material-decision agreement*); routine steps need none.
2. Decompose substantial work into coherent slices by dependency, responsibility and
   acceptance; about 30 minutes is a planning heuristic, not a limit. For each record inputs,
   selected skill, agent/model, tools, concrete steps, write scope, dependencies,
   success checks, outputs and logging. Use the available plan tool or a Markdown
   task ledger; do not assume Claude task-list tools exist.
3. Discover installed skills, specialist agent types, MCPs and native tools. Use
   only capabilities exposed by this session. Select specialists by task. Inherit
   the model and reasoning effort unless the owner explicitly instructs otherwise
   or an active owner model policy yields a PLAN_READY selection for the task's
   declared risk on the exact surface ($sdlc-delivery `scripts/model_check.py select`;
   an inherit-only fork or unsupported control is INCOMPLETE, never reported as
   selected). Choose once per coherent slice; a model change alone never reruns
   unchanged checks or changes permissions, scope or reviewer independence.
   If native custom types are unavailable, load the corresponding sdlc-agent-<name>
   guide and apply its procedure inline or pass it to an authorized generic worker;
   do not claim its native sandbox/tool restrictions were enforced.
   Before each worker or reviewer dispatch, even when it inherits its model, run
   `python3 <delivery skill directory>/scripts/model_check.py check --surface SURFACE`
   from the installed $sdlc-delivery skill (*Model preflight*). Use `codex-spawn` or
   `codex-fork` for collaboration, `codex-review` for native review, `codex-cli` for
   `codex exec` and `claude-cli` for a Claude worker. FAIL holds that dispatch.
   INCOMPLETE is noted and does not stop routine inherited work.
4. Launch independent read-only research together where delegation is authorized.
   Inspect every result and reconcile material claims against source or executable
   reproductions at the same SHA before assigning implementation.
5. Keep coupled work sequential. Parallel coding requires disjoint write scopes
   and separate Git worktrees. Create isolation before spawning; the launcher's
   schema, not a Claude `isolation` example, determines available parameters.
   Before dispatching Claude workers, honor an existing approved pool routing with
   owner-approved profiles only. New work eligible for parallelism uses local Claude
   profiles when the owner configured the private pool file
   `~/.config/sdlc/claude-pool.json` (a stored owner preference counts as the owner's
   opt-in) or grants explicit routing authority. Run *Capability readiness* on each
   approved profile before any assignment, since sign-in or auth status alone is not
   readiness. Then invoke the $sdlc-delivery `scripts/worker_pool.py` planner within that
   approved list with `plan FILE --configured`, or without that file with the owner's
   explicit routing labels as `--allow LABEL`, and give it the recent benign task
   references per profile and per pending task (see its `--help` and *Worker pool*).
   Repeat readiness for any assigned profile whose reference is stale before dispatch,
   then actually dispatch each new task in its own disjoint worktree and record
   observations, unknown or blocked profiles and limits. Never switch a running task,
   log in or change billing.
6. Use the session's collaboration tools for spawning, messaging and waiting.
   Native CLI names may include `spawn_agent`, `send_input`, `wait_agent`,
   `resume_agent` and `close_agent`; other hosts expose equivalent names.
   Inspect the actual schema. Send workers self-contained tasks or explicitly
   request history sharing when supported. Observe completion through native
   notifications/waits, with concise user updates during long work.
7. Freeze the candidate, then run the checks the plan selects for it, citing
   valid receipts rather than repeating them; run counts, declared repeats and reruns
   follow the delivery skill's `references/acceptance-by-task.md`. Run *Model preflight* for
   the reviewer's own surface, since a configured `review_model` can replace the session
   model in native review. A fresh reviewer receives the goal,
   acceptance criteria, exact SHA/diff and raw artifacts, without the producer's
   verdict, and reruns a check only for a named unresolved risk. One qualified
   reviewer covers acceptance and code quality unless a stronger explicit project or owner
   policy (for example distinct named reviewers) requires separate reviewers, even when
   one reviewer could cover both briefs. Security-relevant work also needs the
   independent qualified security review in `references/agent-selection.md`
   (*Security review*): mandatory, never replaced by a scanner, and INCOMPLETE when
   missing. Reproduce findings before fixing. Mutation-test fragile guards with
   both a failing input and a negative control. The reviewer records its verdict
   before reading producer claims, checks content rather than the container, checks a
   representative slice of subjective or large output, keeps unknowns and taste
   unknown, gives every warning a disposition and states every percentage's
   denominator. An actual FAIL stays FAIL and is never downgraded to INCOMPLETE.
   Before relying on a provider or tool, run the *Capability readiness* check in
   `references/acceptance-by-task.md`.
8. Once acceptance and required gates are met, a substantial goal claims its full
   outcome only after its completion record passes the delivery skill's
   `scripts/outcome.py check FILE`. Report FAIL for failed criteria and INCOMPLETE for
   missing evidence, and FAIL dominates when both apply. Simple lookups need no record. Report completed outputs, actual validation and unresolved gaps; do not
   add work to fill time. If a task fails, log its evidence and block dependents;
   continue independent work.

If delegation is unavailable, execute sequentially and disclose that verification
was local; do not label it an independent agent review. Keep the ledger current.
