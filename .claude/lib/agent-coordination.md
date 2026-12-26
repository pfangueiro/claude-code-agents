# Agent Coordination Protocol

Formal protocol for multi-agent collaboration in the Claude Agents system.

## Sequential Handoff Protocol

What each role reports is defined once, in the delivery rule ([Role reporting](../rules/delivery.md#role-reporting)). When one agent passes work to the next, this is the handoff form of that report:

```
### Handoff: [source-agent] ([role]) -> [target-agent]

**Objective and scope**: What was asked, covered and left out
**Artifacts and evidence**: Paths, checks and results, each material claim labelled reported, receipt-verified or independently verified
**Decisions**: Key choices made and rationale
**Limitations**: Gaps, unknowns and requirements to respect
**Next handoff**: What the receiving agent should do
```

### Example

```
### Handoff: architecture-planner (specialist) -> api-backend

**Objective and scope**: Design the REST API for user auth with JWT tokens. Rate limiting was left out
**Artifacts and evidence**: docs/api-spec.md, docs/adr-001-jwt.md. The spec covers all three flows (reported)
**Decisions**: JWT over sessions (stateless scaling), bcrypt for passwords
**Limitations**: Must use httpOnly cookies for refresh tokens, 15min access token TTL
**Next handoff**: Implement /auth/register, /auth/login, /auth/refresh endpoints
```

## Parallel Coordination

When multiple agents work concurrently, they must agree on shared contracts before starting.

### Shared Contract Format

```
### Parallel Contract: [agent-a] + [agent-b]

**Interface**: Agreed API/data format between the agents
**Boundaries**: What each agent owns (no overlap)
**Sync Points**: When agents must check in with each other
```

### Example

```
### Parallel Contract: frontend-specialist + api-backend

**Interface**: OpenAPI spec at docs/api-spec.yaml
**Boundaries**:
  - frontend-specialist: UI components, client-side validation, state management
  - api-backend: Endpoints, server-side validation, database queries
**Sync Points**: After endpoint implementation, before integration testing
```

## Review Chain

One qualified independent reviewer covers acceptance and code quality for completed work (code-quality can serve); add a specialist for a risk or capability it lacks. A stronger explicit project or owner policy (for example distinct named reviewers) overrides this default; consolidate reviews only where that policy permits. Security-relevant work always needs the independent qualified security review in delivery `references/acceptance-by-task.md` (*Security review*); a security reviewer qualified for the whole brief may be that one reviewer unless such a policy requires separate reviewers. Test coverage is judged in that review; test-automation authors tests, it is not a review stage.

Each reviewer adds findings in this format:

```
### Review: [reviewer-agent]

**Independence**: authored none of the reviewed work, or the part it authored
**Scope**: base <exact SHA> .. head <exact SHA>; paths covered
**Status**: PASS | FAIL | INCOMPLETE
**Findings** (each names its evidence class: runtime-reproduced | source-proven | unverified hypothesis | nonblocking suggestion):
  - [Blocking] Description, with evidence (file:line, command and its output)
  - [Suggestion] Description (nonblocking)
**Checks**: each required check, its input SHA and its observed result
**Missing**: required checks or reviews that did not run, each named
```

Status rules:
- **FAIL**: at least one confirmed blocking defect in the declared scope.
- **INCOMPLETE**: no confirmed blocking defect, but a required check or review is missing or could not run. Name each gap under **Missing**. Unknown is not zero.
- **PASS**: every required check and review for the declared scope ran and none found a blocking defect. Nonblocking suggestions may go with a PASS. PASS covers only the declared scope. It is not a "safe to commit" statement or an overall quality grade.
- A review and its check receipts apply only to the exact head SHA they name. A new commit is covered by neither: they stay history for that SHA, and the new head needs current checks and a verdict covering its delta, per delivery's `references/acceptance-by-task.md`.
- A process exiting 0 is not the same as a required check passing. Record what the check actually asserted, not only its exit code.

## Error Recovery

When an agent encounters a failure:

1. **Document the failure**:
   ```
   ### Failure: [agent-name]

   **What failed**: Description
   **Root cause**: If known
   **Impact**: What downstream agents are affected
   **Recovery options**: List of possible next steps
   ```

2. **Conflict resolution** - When two agents produce conflicting outputs:
   - Security concerns take precedence over convenience
   - Performance concerns take precedence over code elegance
   - Correctness takes precedence over everything except security

## Urgency, Leadership and Dependency

Answer these three questions separately, from the task itself. They advise model judgment and set no fixed order of agents. Categories and their candidate specialists are listed once, in [Category Mapping](sdlc-patterns.md#category-mapping).

| Question | Decided by | Example |
| --- | --- | --- |
| **Urgency** asks what to handle first | Current or imminent harm | An active outage, an exploited vulnerability or ongoing data loss comes before planned work |
| **Leadership** asks who coordinates | The assigned coordinator, or an explicit owner instruction | incident-commander is the usual candidate to lead an active incident. Finding an urgent defect does not make the finder the leader |
| **Dependency** asks what must finish first | The inputs a task needs and the gates that apply | A client waits for the API contract it consumes. A deployment waits for its required checks and reviews |

## Team-Based Orchestration

For persistent multi-agent work, use Claude Code's team system:

### Forming a Team (experimental)
Agent teams are experimental — enable with `CLAUDE_CODE_EXPERIMENTAL_AGENT_TEAMS`. There is no `TeamCreate`/`TeamDelete` tool (removed v2.1.178), and the Agent tool's `team_name` parameter is **deprecated and ignored** — per `sdk-tools.d.ts`, *"The session has a single implicit team."* So there is nothing to create and nothing to name: the team already exists, and spawning an agent with `name:` is what makes that teammate addressable via SendMessage. One team per session; the shared task list persists under `~/.claude/tasks/`, but the team config is removed at session end.

### Inter-Agent Messaging
```
SendMessage:
  to: "worker-name"         # a single teammate by name (or "main"); no "*" broadcast — one message per recipient
  message: "implement the login endpoint per the spec above"
  summary: "assign login endpoint"
```

### Worker Toolset Restrictions
Workers get limited tools based on their type:
- **Explore agents** — Read-only: Read, Grep, Glob, WebSearch (safe for research)
- **Background agents** — Read + Write: can edit files but can't ask user questions
- **Teammates** — Coordination: TaskCreate/Update, SendMessage, CronCreate
- **Custom agents** — Whatever is specified in the agent definition's `tools:` field

Workers NEVER get: AskUserQuestion, EnterPlanMode, ExitPlanMode, ScheduleWakeup, WaitForMcpServers

### Background Agents with Notifications
**Background is the DEFAULT — do not invert this.** Per the shipped `sdk-tools.d.ts`: *"Agents run in
the background by default; you will be notified when one completes. Set to false to run this agent
synchronously when you need its result before continuing."* Writing `run_in_background: true` merely
restates the default — it is a no-op, not the thing that makes an agent asynchronous. Pass
`run_in_background: false` to BLOCK on the result.
```
Agent:
  prompt: "research the authentication library options"
  subagent_type: "Explore"
  # background by default — no flag needed
```
Continue other work while the agent runs; a `<task-notification>` arrives on completion. Do not sleep or poll.

### Fork Subagents (Cheap Context Sharing)
**Omitting `subagent_type` does NOT fork.** Per `sdk-tools.d.ts` the field is optional and selects
*"the type of specialized agent to use for this task"*; omit it and a **general-purpose** agent runs
with a **fresh context** — silently, with no error, so you lose the context sharing you assumed.
Fork by passing the value explicitly:
```
Agent:
  description: "analyze findings"
  prompt: "based on our conversation, summarize..."
  subagent_type: "fork"   # forks the coordinator: inherits context, shares prompt cache
                          # (`model` is IGNORED for forks — they always inherit the parent model)
```
To share context with a non-fork agent, put it in the `prompt` (an agent knows only what its prompt
contains), or continue an already-spawned agent with `SendMessage` — that resumes it with its
context intact.

See `multi-agent-orchestration` skill for comprehensive patterns.

## Task-Based Coordination

Use Claude Code's built-in task tools for formal multi-agent coordination:

### TaskCreate for Work Items
Each agent's work becomes a tracked task with status and dependencies:
```
TaskCreate:
  subject: "Implement auth endpoints"
  description: "api-backend: implement /auth/register, /auth/login, /auth/refresh"
```

### TaskUpdate with Dependencies
Use `addBlockedBy` to enforce execution order:
```
TaskUpdate:
  taskId: "3"
  addBlockedBy: ["1", "2"]   # Can't start until tasks 1 and 2 complete
```

### TaskList for Visibility
Any agent can check overall progress and find unblocked work:
```
TaskList  →  shows all tasks with status, blockers, and owners
```

**When to use Task tools vs. markdown handoffs:**
- **Task tools**: Orchestrated multi-agent workflows (via `/execute`), complex dependency graphs
- **Markdown handoffs**: Simple sequential handoffs between 2-3 agents

## Anti-Patterns

- **No silent handoffs**: Always document what was done before passing work
- **No overlapping ownership**: Each file/component has one owning agent
- **No skipping reviews**: Security review is mandatory for auth/data code
- **No cascading failures**: If one agent fails, others should not proceed blindly
