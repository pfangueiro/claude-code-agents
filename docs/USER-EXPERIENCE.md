# Start building — recommended defaults

"Start building" is the default way both editions are asked to work with you. You describe
the result you want in your own words, and the assistant handles the technical choices.
You do not need to know the framework's agents, workflows or checks to get started.

The guidance comes from one canonical source, `.claude/rules/user-experience.md`. Claude
receives it as an installed rule. Codex receives it in the generated `rules.md` resource,
and a short pointer in the managed AGENTS.md block makes it apply to read-only questions
too. These are instructions to the model, not a setting, a profile or an enforced
mechanism. Your own and your project's instructions take precedence.

## How to use it

- Say what you want to end up with, for example "a page where customers can book a
  slot" or "find out why the export is slow".
- Expect a question only when something important is missing, a choice is hard to undo,
  or the next step needs your permission (for example publishing, deploying or sending
  messages).
- Expect short updates, a plain summary of what was done, and how to try it. Ask for
  files, commands or check details whenever you want them.

## How much process to expect

The assistant matches its effort to the request. You do not need to choose a level.

| You say | Level | What to expect |
| --- | --- | --- |
| "What does this error mean?" | Simple | A direct answer, with anything unknown stated. |
| "Fix the typo in the page title." | Simple | The edit and a quick check of the page. |
| "The export drops the last row. Fix it." | Standard | The fault reproduced, a fix, and a test that failed before the fix and passes after it. |
| "Write a 300-word bio for the team page." | Simple | The bio, checked for length and facts. You judge whether it sounds right. |
| "Let customers pay by invoice." | Complex | A short plan, a question if a costly choice is open, then updates as each part is built, checked and reviewed. |
| "The site is down." | Complex | Findings on the cause first. A live change waits for your permission if you have not given it. |

Updates say how a result is known. "Reported" means the author said so. "Receipt-verified"
means a saved check result for that exact version shows it. "Independently verified" means
someone who did not do the work checked the result.

A saved result belongs to the version it was made for. Suppose the tests passed, a reviewer
approved the page, and you then ask for one more change. The earlier results still describe
the earlier page. The new page gets its own checks and review before it is called done.

A plan, or an assistant that is ready to work, means work can start. It does not mean the
work ran. If a tool can read your files but cannot make the change, expect INCOMPLETE with
the missing step and who can clear it.

These levels are advice to the model, and nothing in the software enforces them. A small
change can still need a full review when it touches security, customer data or a live
system. If the usual second reviewer is unavailable, expect the work to be reported as
INCOMPLETE and handed to you with the missing step named. The full rules are in
[acceptance by task](../.claude/skills/delivery/references/acceptance-by-task.md#execution-levels).

## What stays the same

- Evidence rules do not change. Checks follow the delivery skill's
  `references/acceptance-by-task.md`, missing required evidence is reported as INCOMPLETE,
  and substantial work still gets an independent review.
- Models and effort come from your configured settings unless the owner has set up the
  optional model policy. Nothing picks the most expensive model for you, and no speed or
  quality gain is claimed without a comparison.
- One account is enough. Nothing discovers accounts, logs in for you or changes billing.

## Optional features

Core workflows and checking guidance are on by default. The following features are
available when you choose to set them up, and nothing turns them on silently: analytics,
the watchdog, notifications, Codex hooks, the Codex footer and MCP examples, Codex
approved post-edit lint, the prompt/agent reference hook templates, the persistent
delivery controller, and unattended work or external effects. Each one keeps its own setup
steps in README, INSTALL or `codex/README.md`. There is no single switch that turns them
all on or off. Claude's existing core post-edit lint feedback stays as installed; it is
edit-time feedback, not acceptance evidence.

## Existing installations

- This guidance changes no personal configuration, and existing optional selections are
  preserved. Updating the framework is a separate step. Ask the assistant to "update the
  installed framework and preserve my settings": it uses the safe updater
  (`./framework update`), which shows a plan first, backs up affected files and never
  rewrites your personal settings ([details](FRAMEWORK-CONTROL.md#update-an-existing-installation)).
  The older manual procedure in [INSTALL.md](../INSTALL.md) remains, but its broad
  `install.sh --update` can replace same-name customizations and reconcile settings such as
  permissions, attribution, the status line and framework hook bindings.
- The Claude `CLAUDE.md` template is seed-only. A fresh install gets the outcome-first
  response preferences, but an existing `~/.claude/CLAUDE.md` is never overwritten. If you
  want the new preferences, edit your own file.

## Checking the framework and display preferences

When your request is about the framework itself, the assistant can use `./framework` in the
source checkout or the installed helper to show readiness and optional extras
([details](FRAMEWORK-CONTROL.md)). It is not run before every request. If you saved display
preferences (concise or full detail, reminders only about changes) or marked extras as
reviewed, they are respected where relevant, at most once per conversation; your own and
your project's instructions still win. They change presentation only: failures, blockers
and needed permissions are always shown, and saving them grants nothing.

## What is not implemented

These ideas came up as possibilities and are **not implemented**. Do not expect them:

- a setup wizard, feature menu or startup tour;
- a user profile switch, or a setting that changes these defaults (the helper's display
  preferences only change how its status is shown);
- an automatic first-use hint at session start, or a stored record that a hint was
  dismissed;
- any measured claim that these defaults make work faster or better.

The offline tests in `tests/codex/test_workflow_guidance.py`,
`tests/codex/test_execution_levels.py` and `tests/codex/test_readiness_guidance.py` check
that this guidance is present and packaged. They do not measure whether an agent follows it.
