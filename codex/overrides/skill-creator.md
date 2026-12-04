# Create a Codex skill

Before creating anything, check whether a project or active user skill (both
`.agents/skills` locations; no other profiles), agent or tool already covers
the need; extend it with a focused reference or step when it does. Honor an explicitly
requested suitable deliverable; if it is unsuitable, say why and propose the alternative
rather than silently substituting. A new skill fits new recurring know-how or a repeatable
procedure; it does not need a new persona.

Use the installed Codex skill-creator when available. Otherwise create a directory
in the project `.agents/skills/` (the user location only with the user's explicit
authority for that scope) containing SKILL.md with YAML `name`
and `description`. Name the folder after the skill (lowercase letters/digits/hyphens).

Define precise activation boundaries, preserve the user's scope, and keep instructions
focused on non-obvious workflow requirements. Put conditional detail in references;
include scripts only when deterministic execution adds value. Test scripts and meaningful
behavior in a temporary workspace. Do not use Claude-only `context: fork`, model aliases,
tool allowlists or slash-command argument interpolation as Codex metadata.

Skills guide the model; they do not grant external-write permission or restrict tools.
A separate native agent is justified only by an execution need (separate context, a
narrower access boundary, independent review or disjoint parallel work); for that, use
`$meta-agent` or the custom-agent documentation.
