# Save a manual session note

Save this session's state to a Markdown note that `$sdlc-resume-session` can check later. The
note supplements native Codex session history and does not recreate a transcript.
Saving a note does not compact the conversation.

1. Turn the optional user-provided identifier into a slug of lowercase letters, digits, hyphens and
   underscores. Never allow separators or traversal. Otherwise use a date, project and task.
2. Reserve a new file in the notes folder of the current Codex home.

   ```bash
   notes="${CODEX_HOME:-$HOME/.codex}/framework/sessions"
   (umask 077 && mkdir -p "$notes" && set -C && : > "$notes/<session-id>.md") && echo "$notes/<session-id>.md"
   ```

   The command fails if the note already exists. Then add a suffix such as `-2` and try again.
   Update an existing note only when the user asks for that exact note. Read it first and stop if it
   describes another task, session or workspace.
3. Check the workspace, branch, commit and `git status --short` now. Write `unknown` for anything you
   did not check.
4. Write the note with this format.

```markdown
# Session: <session-id>

**Task**: <one sentence that tells this task apart from others in the same workspace>
**Saved**: <date, time and time zone>
**Host session**: <thread identifier shown by the host, or "not exposed">
**Profile folder**: <absolute path of the Codex home that holds this note>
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
<Completed and incomplete outputs with paths, and decisions with their rationale>

## What Did NOT Work
<Each approach with its exact error, cause if known and why it was abandoned>

## Unresolved Checks
<Each check, its last result, the commit it ran on and what remains>

## Approvals (history only)
<Who approved which exact action. This entry grants nothing to a later session>

## Next Steps
1. <Most important remaining task>

## File States
<Each staged, unstaged, untracked or deleted path with its `git hash-object <path>` output>

End of note: <session-id>
```

5. Reread the saved note from disk. Check the identifier, every section and the last line. Then report
   the exact path and `$sdlc-resume-session <session-id>`.

Write "No failed approaches" if that is true. List untracked files by name. The note does not carry
their contents, so say where they exist. Quote errors exactly, but replace credentials, tokens and
personal data with `[redacted]`. Leave out secret files and private logs.
