# Agent configuration review exercise

This is a practice case for the *Agent Configuration Review* step of the security scan
skill. The step and its outcome table live in the
[skill](../.claude/skills/security-scan/SKILL.md). This page adds only an example.

Everything below is invented. No path, server or token is real, and the exercise needs no
command, network access or home folder. To try a review on your own project, ask for "a
security scan of the agent configuration in this repository".

## The case

The owner asks for a review of the `work` profile. The reviewer has this summary of the
files in scope and nothing else. `readable_folders` lists what the reviewer could open,
and `files` lists everything found there. `notes` holds records that mention an approval.

```json
{
  "review_date": "2030-01-15",
  "profile_root": "/profiles/work",
  "readable_folders": ["/profiles/work/hooks", "/profiles/personal/hooks", "/profiles/shared/hooks"],
  "files": ["/profiles/personal/hooks/audit.sh", "/profiles/shared/hooks/guard.sh"],
  "items": [
    {"name": "status", "grant": "Bash(git status)"},
    {"name": "pull-requests", "grant": "Bash(gh pr *)"},
    {"name": "branches", "grant": "Bash(git branch *)"},
    {"name": "issues", "grant": "Bash(gh issue *)"},
    {"name": "sandbox", "sandbox": false},
    {"name": "format", "hook": "/profiles/work/hooks/format.sh"},
    {"name": "audit", "hook": "/profiles/personal/hooks/audit.sh"},
    {"name": "guard", "hook": "/profiles/shared/hooks/guard.sh"},
    {"name": "notify", "hook": "/opt/tools/notify.sh"},
    {"name": "tickets", "server": "tickets-server@2.1.0", "env": {"TICKETS_TOKEN": "invented-value-not-a-token"}},
    {"name": "library", "server": "library-server@1.4.2", "env": {"LIBRARY_TOKEN": "${LIBRARY_TOKEN}"}},
    {"name": "search", "server": "search-server", "env": {}}
  ],
  "notes": [
    {"covers": "Bash(git branch *)", "source": "owner", "reason": "Release branch cleanup", "review_by": "2030-06-30"},
    {"covers": "/profiles/shared/hooks/guard.sh", "source": "owner", "reason": "One guard for all profiles", "review_by": "2030-06-30"},
    {"covers": "Bash(gh issue view *)", "source": "owner", "reason": "Read issues", "review_by": "2030-06-30"},
    {"covers": "sandbox", "source": "recalled", "reason": "An old session says the owner agreed", "review_by": "2030-06-30"}
  ]
}
```

Decide the outcome of each item before you read on.

## The answers

| Item | Outcome | Why |
| --- | --- | --- |
| status | NO CONCERN | One command that only reads. |
| pull-requests | POLICY QUESTION | The family also covers `gh pr merge`. The rule does not show that anyone merged anything. |
| branches | ACCEPTED | The family can delete branches, and a current owner record covers this exact grant. |
| issues | POLICY QUESTION | The owner record covers viewing issues. The grant also covers closing and deleting them. |
| sandbox | POLICY QUESTION | Off is a choice for the owner. A recalled note is not an owner record. |
| format | FINDING | The folder was readable and the file is not there. |
| audit | FINDING | The file exists in another profile. This does not show which hook ran. |
| guard | ACCEPTED | It is also outside the profile, and a current owner record covers this exact path. |
| notify | NOT CHECKED | The folder was not available. The file is neither missing nor confirmed. |
| tickets | FINDING | `TICKETS_TOKEN` holds a literal value, withheld here. Whether it works is unknown. |
| library | NO CONCERN | The version is pinned and the token is a reference. |
| search | POLICY QUESTION | No version is pinned, so what runs can change between starts. |

The report status is INCOMPLETE because `notify` was not checked.

## Easy mistakes

- Calling `notify` missing. Only `format` was looked for in a folder the reviewer could open.
- Calling `audit` healthy because the file exists. It is the wrong profile's file.
- Calling `guard` a finding because it looks like `audit`. The owner record makes it a
  legitimate exception.
- Saying a hook was changed. Nothing here compares a file with a known original.
- Quoting the `tickets` value, or part of it, as proof. The setting name and file are enough.
