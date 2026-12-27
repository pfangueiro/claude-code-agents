# Preserve context before native compaction

Read any existing HANDOFF.md. If it belongs to another task or session, or you cannot tell, leave it
unchanged and write `HANDOFF-<task>.md` instead. Never replace that file either if it already exists
for other work.

Write the handoff in the format of the `$sdlc-handoff` skill. Put the specific unfinished decision and
why it is open first, then failed approaches with their errors and unresolved checks. Add any message
from the user to the next steps. Reread the file from disk, check that it is complete and holds no
secrets, then report its path.

Codex is the host and the host controls compaction. A skill cannot start it. In a CLI with a built-in
compact command, tell the user they can run it from the slash-command menu after the handoff. Do not
invoke this skill again to compact. Do not claim that the conversation was compacted unless the host
reports it.

After compaction, reread the handoff and compare it with the host's summary. Restore any decision,
failed approach or check that the summary dropped, and recheck the workspace. This tests continuity
within the same session only. It does not show that a fresh session could resume from the file.
