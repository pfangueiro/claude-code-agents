---
description: "Save a manual session note that a later session can check and resume"
argument-hint: "[session-id or short description]"
---

Save this session's state to a manual note. A later session reads it with `/resume-session`.
Saving a note does not compact the conversation and does not recreate its transcript.

## Steps

1. **Choose the identifier.** Turn `$ARGUMENTS` into a slug of lowercase letters, digits, hyphens
   and underscores. Without an argument, use `YYYY-MM-DD-<project>-<task>`. The prefix `auto-` is
   reserved for automatic snapshots, so start the slug with something else.

2. **Reserve a new file** in the notes folder of the current profile.

   ```bash
   notes="${CLAUDE_CONFIG_DIR:-$HOME/.claude}/sessions"
   (umask 077 && mkdir -p "$notes" && set -C && : > "$notes/<session-id>.md") && echo "$notes/<session-id>.md"
   ```

   The command fails if the note already exists. Then add a suffix such as `-2` and try again.
   Update an existing note only when the user asks for that exact note. Read it first and stop if it
   describes another task, session or workspace.

3. **Gather evidence, not memory.** Check the workspace, branch, commit and `git status --short`
   now. Write `unknown` for anything you did not check.

4. **Write the note** to the reserved file with this format.

```markdown
# Session: <session-id>

**Task**: <one sentence that tells this task apart from others in the same workspace>
**Saved**: <date, time and time zone>
**Host session**: <identifier shown by the host, or "not exposed">
**Profile folder**: <absolute path of the profile that holds this note>
**Workspace**: <absolute path from `git rev-parse --show-toplevel`>
**Branch**: <branch, or "detached">
**Commit**: <full HEAD SHA, or "not a Git repository">

## Goal
<Result the user wants>

## Unfinished Decision
- **Decision**: <the specific choice still to make, or "none">
- **Why it is open**: <missing evidence, conflict or owner input>
- **Options and evidence**: <what is known for and against each one>
- **What would settle it**: <check to run or person to ask>

## Progress
- [x] <Completed item with file paths>
- [ ] <Incomplete item>

## What Worked
- <Approach and its evidence>

## What Did NOT Work
- **Approach**: <what was tried>
  - **Exact error**: `<message>`
  - **Cause**: <known cause, or "unknown">
  - **Why abandoned**: <reason not to retry it>

## Decisions Made
- <Decision and its rationale>

## Unresolved Checks
- <Check, its last result, the commit it ran on and what remains>

## Approvals (history only)
- <Who approved which exact action, and when. This entry grants nothing to a later session>

## Next Steps
1. <Most important remaining task>

## File States
| File | State | Content ID |
|------|-------|------------|
| <path> | staged, unstaged, untracked or deleted | <output of `git hash-object <path>`, or "unknown"> |

End of note: <session-id>
```

5. **Reread the saved note** from disk. Check the identifier, every section and the last line. Then
   report the full path and `/resume-session <session-id>`.

## Rules

- Never skip **What Did NOT Work**. Write "No failed approaches this session" if that is true.
- List untracked files by name. The note does not carry their contents, so say where they exist and
  that removing the worktree would lose them.
- Quote errors exactly, but replace credentials, tokens and personal data with `[redacted]`. Leave out
  secret files and private logs.
- Keep the note concise and put the unfinished decision and unresolved checks before general history.
