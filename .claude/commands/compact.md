---
description: "Write a verified handoff before the user starts native compaction"
argument-hint: "[message]"
---

Write a handoff that survives compaction. The host controls compaction. This command only prepares
for it and cannot start it.

## Steps

1. **Read any existing HANDOFF.md** in the project root. If it belongs to another task or session, or
   you cannot tell, leave it unchanged and write `HANDOFF-<task>.md` instead. Never replace that file
   either if it already exists for other work.

2. **Write the handoff** in the format of the `handoff` skill. Put the specific unfinished decision and
   why it is open first, then failed approaches with their errors and unresolved checks. Add
   `$ARGUMENTS` to **Next Steps** when the user gave a message.

3. **Reread the file** from disk. Check that it is complete and holds no secrets, then report its path.

4. **Hand over to the user.** Say that the handoff is ready and that they can now start the host's
   built-in compaction. Do not run this command again to compact. If typing the built-in command opens
   these instructions again, say that the names collide and suggest a fresh session with the handoff.

Do not claim that the conversation was compacted unless the host reports it.

After compaction, reread the handoff and compare it with the host's summary. Restore any decision,
failed approach or check that the summary dropped, and recheck the workspace. This tests continuity
within the same session only. It does not show that a fresh session could resume from the file.
