# Codex multi-agent orchestration

Use the collaboration tools that are actually exposed, after confirming delegation
is authorized. Custom specialists are standalone TOML files in `.codex/agents/`
or `~/.codex/agents/`; a description guides selection, not deterministic keyword routing.
If this host does not expose native custom types, use the sdlc-agent-<name> skill
as an inline role procedure or as the task instructions of an authorized generic worker.
This fallback does not enforce a native profile's sandbox or tool policy.

- Define the DAG and each task's input SHA, outputs, write scope and acceptance checks.
- Batch independent research; synthesize and independently verify reports before coding.
- Spawn with the actual host schema. CLI `spawn_agent`/`send_input`/`wait_agent`
  and hosted `collaboration.*` are different APIs; discover names and arguments.
- Do not send Claude `subagent_type`, `run_in_background`, `team_name`, `isolation`
  or model aliases to Codex. Available context-sharing and model controls depend on
  the host. Give fresh reviewers only raw evidence and the acceptance criteria.
- Workers share the filesystem. Prepare disjoint Git worktrees for parallel writes
  and pass their absolute paths to workers. Tool restrictions need supported sandbox
  or server policy; a sentence in an agent prompt is not an access-control boundary.
- Wait using the native completion mechanism; handle user steering and report progress.
- Maintain dependencies using a plan tool or an explicit task ledger. Claude's shared
  task-list persistence and implicit team lifecycle are not assumed.
- Reconcile changes sequentially, then run integration checks once at the resulting SHA;
  other workers cite those receipts instead of rerunning them (delivery
  `references/acceptance-by-task.md`).

Before each worker or reviewer dispatch, even when it inherits its model, run
`python3 <delivery skill directory>/scripts/model_check.py check --surface codex-spawn` from
the installed $sdlc-delivery skill, or name the other surface that will really start the run
(*Model preflight*). Native review uses `codex-review` and a `codex exec` review uses
`codex-cli --role review`. FAIL holds that dispatch. INCOMPLETE is noted and does not stop
routine inherited work.

Inherit the active model and reasoning effort by default. With an active owner
model policy, request only a PLAN_READY selection from $sdlc-delivery
`scripts/model_check.py select` for the exact collaboration surface (`codex-spawn`); a
fork that inherits its parent's model (`codex-fork`) is INCOMPLETE unless host
evidence shows per-invocation control. Security and incident work needs careful
verification and suitable capabilities, not an untranslated `opus` setting; security-relevant
work needs the independent qualified review in $sdlc-execute `references/agent-selection.md`
(*Security review*). Model choice never changes permissions, scope or reviewer independence.
Two models of one provider are one position under $sdlc-delivery *Material-decision agreement*.

## Clarifying one missing fact

Use this when a handoff lacks a fact the work depends on, such as a missing caller. It adds one
request to the existing handoff and is not a standing loop.

1. **Look locally.** Search the assigned input first. From the repository root,
   `git grep -n -w -F -e <name> <SHA>` lists uses of a name at one commit. Exit 1 means no match
   in that commit only. Any other failure means the source was not searched. Use a public source
   only for a relevant public fact the repository cannot answer, with access already granted.
2. **Ask.** If still blocked, ask the coordinator for one precise fact in your report. Name the
   exact input (commit SHA, or digest of uncommitted bytes), where you looked and the work it
   blocks. Ask for the source fact, not the implementer's conclusion. "Which files outside `src/`
   call `parse_total` at this SHA?" can be checked. "Is the change safe?" cannot.
3. **Answer.** The coordinator replies once through the follow-up tool this host exposes, and
   cites path and line at that input, or says it is unknown. The worker opens the cited source
   before relying on it.
4. **Stop.** Stop when evidence resolves the question, the reply adds nothing new, the input has
   changed, the next step needs authority nobody has given, or an agreed limit is reached. Never
   start another round automatically.
5. **Keep the gap.** Report an unanswered fact as a named gap under *Limitations*, with the source
   that could not be read. Required work that depends on it stays INCOMPLETE. Continue work that
   does not depend on it.
