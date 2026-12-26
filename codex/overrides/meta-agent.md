# Design a Codex capability, and a native specialist only when justified

Inventory what already exists in the project and the active user configuration:
`.codex/agents/*.toml`, `agents/*.toml` under the configured Codex home (`$CODEX_HOME`,
default `~/.codex`), project and user `.agents/skills`, and the host's tools. Do not
search other profiles. Write user-global files only with the user's explicit authority
for that scope.
Choose the deliverable in this order and report the choice with a one-line reason:

1. An explicitly requested, suitable deliverable is built as requested. If it is
   unsuitable (it duplicates an existing specialist or needs access the task does
   not), say why and propose the alternative; do not silently substitute.
2. Reuse or extend an existing skill, agent or tool when it covers the need. Do not
   create a near-duplicate role or rename a current specialist.
3. New recurring know-how or a repeatable procedure becomes a focused skill ($skill-creator).
4. A separate native agent only for a justified execution need: separate context for
   large reads, a narrower access boundary, an independent review that must not
   inherit the author's reasoning, or disjoint parallel work.

For an agent, define a narrow responsibility and a description that names the
observable situation and the deliverable, plus what it is not for. Use a standalone
TOML file with `name`, `description` and `developer_instructions`; choose supported
configuration keys only after checking current documentation and installed runtime.
Match filename to the agent name.

Inherit the active model unless the user or project explicitly selects an available
model. Claude model aliases and `tools:` YAML allowlists are not translated by Codex.
Least privilege comes from supported sandbox/MCP policy and the narrowest write scope
the role needs; a security reviewer reads and reports, and fixes go to an implementer.
Prompt text is not enforcement.

Specify inputs/SHA, outputs, write scope, verification and handoff to the coordinator.
Put the next line in the generated `developer_instructions` unchanged, without copying the
contract itself, and follow it in your own report.

Follow the *Role reporting* contract in `.codex/framework/rules.md` (a user install resolves it under the configured Codex home). Any other report content in this guide is domain detail for that report.

Parse the file with a real TOML parser and forward-test it on a representative task
in an isolated workspace, plus one near-miss request. Record a launch only when the host
shows one; a missing record is unknown. Do not claim agents trigger deterministically on
keywords, and do not attach numeric activation scores.
