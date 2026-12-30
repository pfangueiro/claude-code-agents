---
name: execute
description: Orchestrated task execution engine. Decomposes a large goal into atomic tasks, plans their dependencies, selects an agent, tool, or MCP server per task, runs them in parallel batches, tracks progress, and reports what changed. Warranted only for genuinely multi-step work whose real task dependencies, parallelism across files, agents, or tools, or separately verifiable acceptance criteria benefit from planning, not a fixed task count — such as execute this, orchestrate this, decompose this goal, or build a feature end to end. Because it plans and batches before acting, it is not for a single edit, a one-file change, a question, a lookup, or anything one or two tool calls already resolve — do those directly.
argument-hint: "<goal description>"
---

# Execute — Orchestrated Task Engine

Decompose a goal into atomic tasks, plan dependencies, select optimal tools, and execute with maximum parallelism.

## Pre-Flight Gate

Activation is decided by the frontmatter description alone — this file is read only AFTER the skill
has been selected. Nothing here can prevent over-triggering, so this gate is a **post-selection
redirect**, not a filter.

**Before proceeding, check the ABORT condition below. If it holds, STOP, say in one line that it
fired, and just do the task.** Being invoked — including a literal `/execute` or "orchestrate this"
— does NOT override an ABORT: the phrasing that selected this skill is not evidence the goal is
multi-step.

- Run the workflow only when the goal genuinely needs orchestration — real dependencies between tasks, parallel work across disjoint write scopes, or separate acceptance checks that benefit from planning. No task count decides this.
- ABORT (do it directly): a single edit, a one-file change, a question, or anything one tool call resolves.

## Protocol

The phases below name the concerns an orchestrated goal works through: understand, decompose, plan, execute, verify, report. They are lightweight workflow, not administrative artifacts — scale each to the goal, and do not write a phase document or force a split to satisfy a heading. What stays mandatory: explicit acceptance criteria, the required checks and CI, any authorization gate, and the independent acceptance check in VERIFY before REPORT.

### Phase 1: ANALYZE

Understand the goal before decomposing it.

1. Parse `$ARGUMENTS` as the goal statement
2. Identify the task type and level (simple, standard or complex) with the delivery skill's `references/acceptance-by-task.md` (*Execution levels*), and report its milestones as states change. A simple request takes the direct path in the Pre-Flight Gate. Creative, research and operations goals use the delivery skill's `references/acceptance-by-task.md` (*Missions beyond code*) and skip engineering ceremony that does not apply
3. Explore the codebase to understand current state — use Glob, Grep, Read, or the Explore agent for broad searches
4. Check existing skills, memory files, and CLAUDE.md for relevant patterns
5. If the goal is ambiguous, use AskUserQuestion to clarify scope — do NOT guess
6. A material decision needs explicit Codex and actual Claude positions before dependent work (delivery *Material-decision agreement*); routine steps need none.

**Gate:** Proceed only when the goal, scope, and current state are clearly understood.

### Phase 2: DECOMPOSE

Break the goal into coherent, atomic tasks — each one cohesive responsibility that can be completed and verified on its own. Split a task that carries unrelated jobs; do not split it into administrative fragments.

For each task, create it with `TaskCreate` using this specification:

```
Subject: <imperative verb phrase — "Add retry logic to Bedrock calls">
Description: |
  **Input:** <what this task needs — files, data, outputs from prior tasks>
  **Tool:** <specific agent, skill, MCP server, or direct tool — see references/agent-selection.md>
  **Steps:**
  1. <concrete step>
  2. <concrete step>
  3. <concrete step>
  **Success:** <checkable acceptance criteria — the exact test/command/observable that must pass; Phase 5's independent verifier checks the produced artifact against THIS>
  **Output:** <what this task produces — modified files, data, artifacts>
ActiveForm: <present continuous — "Adding retry logic to Bedrock calls">
```

**Decomposition rules:**
- Size each task by one cohesive responsibility, its dependencies, its acceptance criteria, and whether it fits in a single focused session (about 30 minutes is a planning heuristic, not a hard rule) — not by a fixed task count or a file cap. A cohesive change that happens to span several files is still one task; do not fragment it to hit a number, and do not split file creation from the modification it belongs with.
- Keep genuinely independent concerns in separate tasks so each can be verified — and, where write scopes are disjoint, parallelized — on its own. Research stays inside the cohesive slice it informs; make it a separate task only when it has its own deliverable or other tasks depend on its result.
- Bug fixes are regression-first within their slice: reproduce the defect with a failing (RED) regression test BEFORE changing the code, then show it GREEN after the fix, so the fix is proven against a real reproduction. The RED test and the fix belong to one task; split them only for a real dependency or ownership reason (for example, a different owner authors the oracle). Additional coverage and the independent acceptance check come after the fix lands; general coverage still follows the implementation it exercises.
- For monitoring/polling tasks, use CronCreate instead of manual loops
- For risky or experimental tasks, record the isolation mechanism in the **Tool:** field as the `Agent` tool's `isolation: "worktree"` parameter. Do NOT plan an `EnterWorktree` step: that tool is explicit-instruction-only and switches the whole session's working directory, so it cannot isolate one task among many

**Gate:** All tasks created via TaskCreate, each sized to one cohesive responsibility. Decompose only as far as the work's dependencies and acceptance criteria require — a genuinely small goal may be a single task, while a broad one warrants many.

### Phase 3: PLAN

Establish execution order by setting dependencies and identifying parallel batches.

1. For each task, set `addBlockedBy` via `TaskUpdate` to declare which tasks must complete first
2. Identify **batches** — groups of tasks with all dependencies satisfied:
   - **Batch 1:** Tasks with zero dependencies (launch all in parallel)
   - **Batch 2:** Tasks whose dependencies are all in Batch 1
   - **Batch N:** Tasks whose dependencies are all in Batches 1..N-1
3. Display the execution plan as a table:

```
Batch 1 (parallel): #1 Research API docs, #2 Read existing code
Batch 2 (parallel): #3 Implement service [blocked by #1, #2], #4 Write types [blocked by #1]
Batch 3 (sequential): #5 Write tests [blocked by #3], #6 Integration test [blocked by #3, #4]
Batch 4: #7 Review and polish [blocked by #5, #6]
```

**Gate:** All dependencies set. Execution plan displayed. No circular dependencies.

### Phase 4: EXECUTE

Process batches in order. Within each batch, maximize parallelism.

**For each batch:**

1. Call `TaskUpdate` to set all batch tasks to `in_progress`
2. Run the delivery skill's *Model preflight* for each kind of agent or CLI run in the batch (see *Model and effort* below)
3. Launch all tasks in the batch simultaneously:
   - **Agent tasks** → use the `Agent` tool with the appropriate `subagent_type` (see references/agent-selection.md)
   - **Direct tool tasks** → use Read, Write, Edit, Grep, Glob, Bash directly
   - **MCP tasks** → use the appropriate MCP server tool
   - **Web research** → use WebSearch, WebFetch
   - **Skill tasks** → invoke via Skill tool
4. Collect results from all tasks in the batch
5. Mark completed tasks via `TaskUpdate` with `status: completed`
6. If a task fails:
   - Log the failure in the task description via `TaskUpdate`
   - Assess: is this recoverable? Create a fix task if yes
   - Assess: are downstream tasks blocked? Flag them
   - Continue with non-blocked tasks — do NOT stop the entire pipeline
7. Proceed to next batch only when ALL tasks in current batch are resolved (completed or failed-and-handled)

**Execution rules:**
- Send a single message with multiple `Agent` tool calls for parallel agent launches
- Agent tasks run in the background by DEFAULT — omit `run_in_background` for concurrent launches; writing `true` is a documented no-op. Pass `run_in_background: false` only when you must block on a result before continuing
- For direct edits (Write/Edit), execute sequentially if they touch the same file
- **Fork subagents** — set `subagent_type: "fork"` explicitly when a worker needs your conversation context; it shares the prompt cache and is much cheaper. **Omitting `subagent_type` does NOT fork**: it starts a general-purpose agent with a *fresh* context and never errors, so the context you assumed was shared is silently absent. Put what the worker needs in its `prompt`, or continue an already-spawned agent with `SendMessage` (which resumes it with its context intact)
- **Coordinator synthesis**: After research agents complete, READ and SYNTHESIZE all findings before launching implementation agents — never pass raw research output
- For risky/experimental implementation tasks, pass the `Agent` tool's own `isolation: "worktree"` parameter — it gives that agent a temporary git worktree so it works on an isolated copy of the repo. This is a parameter of the `Agent` launcher, **not** `EnterWorktree`: `EnterWorktree` is explicit-instruction-only, session-scoped, and cannot be entered twice, so it is never the isolation mechanism for a batch
- For long-running monitoring, use CronCreate instead of manual polling loops
- **Model and effort** — before dispatch, even when agents inherit their model, run `python3 <delivery skill directory>/scripts/model_check.py check --surface claude-agent --agent NAME` from the installed delivery skill (its *Model preflight* lists the other surfaces). FAIL holds that dispatch. INCOMPLETE is noted and does not stop routine inherited work. Omit the `Agent` `model` parameter by default (the agent definition or session model applies). Pass a model only from a PLAN_READY selection of `scripts/model_check.py select` for this task's declared risk class (owner policy active) and only where the `Agent` call honors it. A fork ignores `model`, and a role default that wins or an effort the surface cannot set makes the request INCOMPLETE, never reported as selected. One choice per coherent slice; see the delivery skill's `references/model-policy.md`
- **Worker pool** — by default dispatch inside this session. Honor an existing approved pool routing if one is present, with owner-approved profiles only. New work eligible for parallelism uses local Claude profiles when the owner configured the private pool file `~/.config/sdlc/claude-pool.json` (a stored owner preference counts as the owner's opt-in) or requests parallelism under explicit routing authority. Run *Capability readiness* on each approved profile before any assignment, since sign-in or auth status alone is not readiness. Then invoke the delivery skill's `scripts/worker_pool.py` planner within that approved list with `plan FILE --configured`, or without that file with the owner's explicit routing labels as `--allow LABEL`, and give it the recent benign task references per profile and per pending task (see its `--help` and the delivery skill's *Worker pool*). Repeat readiness for any assigned profile whose reference is stale before dispatch, then actually dispatch each new task in its own disjoint worktree and record observations, unknown or blocked profiles and limits. Never switch a running task, log in or change billing
- Always read a file before editing it
- After code changes, run the checks the plan assigns to the task for its affected behavior; do not repeat a check another task already ran at the same input — cite its receipt

### Phase 5: VERIFY

After all batches complete, verify the overall goal with an INDEPENDENT check — not just self-assessment.

1. Call `TaskList` to confirm all tasks are `completed`
2. For code changes: freeze the candidate, then run the plan's selected checks at it — build/tests where the project or the change requires them; run counts, declared repeats and reruns follow the delivery skill's `references/acceptance-by-task.md`. Cite valid receipts already recorded at that input instead of repeating them
3. **Independent acceptance check (blocking):** run *Model preflight* for the verifier's own agent type, then spawn ONE isolated verifier sub-agent via `Agent` with an explicit `subagent_type` — NOT a fork (a fork shares this context and would merely re-confirm your own reasoning). Give it ONLY: (a) the original goal + each task's Phase-2 `Success:` criteria, and (b) the produced diff/artifacts (`git diff`, new files, command output). It must NOT see your TaskList self-assessment or reasoning. It returns PASS/FAIL per criterion, anchored on objective oracles (build/test output) where one exists, read from the existing receipts and logs; it reruns a check only for a named unresolved risk.
4. For research: verify all questions in the original goal are answered. For any mission the verifier records its verdict before reading producer claims, checks content rather than the container, checks a representative slice of subjective or large output, keeps unknowns and taste unknown, gives every warning a disposition and states the denominator of every percentage. An actual FAIL stays FAIL and is never downgraded to INCOMPLETE
5. If any criterion is FAIL (or build/tests fail): create remediation tasks and loop back to Phase 4. Do NOT advance to Phase 6 REPORT while any acceptance criterion is unmet.
6. The one qualified independent verifier covers code quality as well as acceptance: include the code-review criteria (`code-review-checklist`) in its brief rather than launching a second `code-quality` pass. Security-relevant work additionally needs the independent qualified security review in the delivery skill's `references/acceptance-by-task.md` (*Security review*): mandatory, never replaced by a scanner, INCOMPLETE when missing; a qualified security reviewer may also be the one verifier unless a stronger explicit project or owner policy (for example distinct named reviewers) requires separate reviewers, which governs even when one reviewer could cover both briefs. Add any other specialist when the change's risk, a capability the verifier lacks, or such a policy requires it.

**Gate:** All tasks completed, build/tests pass (if applicable), AND the independent verifier returns PASS on every Phase-2 `Success:` criterion. Only then proceed to REPORT — and once these hold, proceed without inventing further work.

### Phase 6: REPORT

Summarize execution results. A substantial goal reports its full outcome only after its completion record passes the delivery skill's `scripts/outcome.py check FILE` (format in its `references/outcome.md`). Report known failures as FAIL and missing evidence as INCOMPLETE, and FAIL dominates when both apply. Simple lookups need no record.

```
## Execution Report

**Goal:** <original goal>
**Outcome check:** <outcome.py check verdict (PASS, FAIL or INCOMPLETE), or INCOMPLETE and why it did not run>
**Tasks:** <completed>/<total> completed
**Batches:** <N> batches, <M> parallel launches

### Completed
- #1 ✓ <subject> — <key output>
- #2 ✓ <subject> — <key output>

### Failed (if any)
- #X ✗ <subject> — <reason>

### Files Modified
- path/to/file.swift — <what changed>

### Next Steps (if any)
- <remaining work or follow-ups>
```

## Agent & Tool Selection

See [references/agent-selection.md](references/agent-selection.md) for the complete selection matrix.

**Quick reference:**
| Task Type | Tool/Agent |
|-----------|-----------|
| Find files by pattern | Glob (direct) |
| Search code content | Grep (direct) |
| Read specific files | Read (direct) |
| Broad codebase exploration | Explore agent |
| Architecture/design decisions | architecture-planner agent + deep-analysis skill |
| Write/modify code | Write/Edit (direct) or api-backend/frontend-specialist agent |
| Code review | code-quality agent |
| Write tests | test-automation agent |
| Database work | database-architect agent |
| Performance analysis | performance-optimizer agent |
| Security audit / auth / OWASP | security-auditor agent (Opus) — the security-scan skill is a scanner, not a substitute |
| Library documentation | library-docs skill (context7 MCP) |
| Complex reasoning | deep-analysis skill (sequential-thinking MCP) |
| Web research | WebSearch + WebFetch |
| GitHub operations | Bash (gh CLI) or GitHub MCP |
| Git operations | Bash (git CLI) |
| Build/run commands | Bash |
| Browser testing | Playwright MCP |

## Error Recovery

When a task fails:

1. **Transient failure** (network, timeout) → retry once
2. **Validation failure** (wrong format, missing input) → fix input, create fix task
3. **Dependency failure** (upstream task produced bad output) → fix upstream first
4. **Unrecoverable** (missing access, unsupported operation) → mark failed, skip dependents, notify user
5. **Ambiguity discovered** (unclear requirements mid-execution) → pause, AskUserQuestion, resume

Never silently skip a failed task. Always log what happened and why.
