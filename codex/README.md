# Codex edition

This adapter is separate from the Claude installer and runtime scripts, and it never
invokes or modifies them. It builds **42 Codex workflow skills**
(30 skills and 12 executable command templates) and **13 native custom agents** from
the repository, with handwritten replacements for platform-dependent behavior.
Each native specialist also has a role-guide skill fallback, giving **55 total skill
directories: 42 workflows + 13 specialist guides**. 51 are implicitly invocable;
commit-pr, create-jira, new-feature and ui-guidelines stay explicit-only (ui-guidelines
carries narrow Ant Design knowledge, not generic frontend advice, so it does not
auto-activate).
It provides workflow portability, not complete Claude runtime parity. See
[FEATURES.md](FEATURES.md) for every feature and remaining limitation.

Requirements: Python 3.11+, PyYAML 6.0.3 and Requests 2.34.2 (for the bundled health
checker). Use the same Python environment for
installation, updates and checks. A local environment avoids changing system Python:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r codex/requirements.txt
```

On another laptop, a clone or pull gets the source only. Install, check and log in to
Codex there, following
[Setting up another laptop](../INSTALL.md#setting-up-another-laptop).

Native custom-agent support depends on the installed Codex version. Schema guidance
was checked against current official documentation; local CLI inspected: 0.162.1.

```bash
# Preview without writing anything (including no logs/lock).
./install-codex.sh --project /absolute/path/to/project --dry-run

# Install into one project. Existing config.toml/auth/MCP settings are untouched.
./install-codex.sh --project /absolute/path/to/project

# Alternatively install into default user discovery locations.
./install-codex.sh --user --dry-run
./install-codex.sh --user

# Inspect integrity, update, or remove only the adapter's unmodified owned files.
./install-codex.sh --project /absolute/path/to/project --check
./install-codex.sh --project /absolute/path/to/project
./install-codex.sh --project /absolute/path/to/project --uninstall
```

Project installs write `.agents/skills/sdlc-*`, `.codex/agents/*.toml`,
`.codex/framework/*`, and one managed block in `AGENTS.md`. User installs use
`~/.agents/skills/sdlc-*`, `~/.codex/agents`, `~/.codex/framework`, and a managed
block in `~/.codex/AGENTS.md`. A custom `CODEX_HOME` other than `~/.codex` is rejected
for user installation because its discovery layout is not verified; use the default
home, or `--project` for an explicit project install. No shell aliases, daemons, model
settings, credential changes, approval changes or hook trust are installed.

Status and display preferences: the install also ships `.codex/framework/settings.py`,
byte-identical to the read-only helper the Claude edition installs. From any folder run
`python3 ~/.codex/framework/settings.py` (user install) or
`python3 /absolute/path/to/project/.codex/framework/settings.py --project /absolute/path/to/project`.
It checks owned files, the managed AGENTS block and the hook choice against this install's
own manifest only. It never runs the Claude installer, never reads `config.toml`, `auth.json`
or the lint approval entries, and reports hook trust, sign-in, model runs and MCP as not
checked. A comparison with the current source needs the checkout (`./framework status`
there). See [docs/FRAMEWORK-CONTROL.md](../docs/FRAMEWORK-CONTROL.md).

Updating an existing user install: in the source checkout, `./framework update plan
--edition codex --out FILE` (FILE inside a new private folder such as one from
`mktemp -d`) then `./framework update apply --plan FILE`. It uses this installer's own
hash-owned planner, keeps your recorded hook choice and your text outside the managed
`AGENTS.md` block, refuses a manifest whose hook choice contradicts its file list, backs up
affected files and never runs the Claude installer, pulls source or grants hook trust.
Project installs and a custom `CODEX_HOME` are refused; use `./install-codex.sh` there.
After pulling and reviewing a commit, `./framework update sync --edition codex` previews
and adding `--yes` applies through the same guarded apply. It never runs by itself after a
pull ([details](../docs/FRAMEWORK-CONTROL.md#update-an-existing-installation)).

Files with foreign ownership, user modifications, ambiguous instruction markers or
symlink destinations cause a nonzero failure before target file writes. Updates and
uninstall preserve unrelated files and instruction content. An install lock detects
concurrent installers; an abandoned lock must be investigated rather than deleted
automatically. File writes are atomic and caught I/O failures roll back; a process
kill/power loss is not guaranteed to roll back a multi-file transaction. `--check`
reports missing/drifting output nonzero. Reinstall repairs missing owned files but
refuses to overwrite customized files. No unattended self-healing is claimed.

Invoke `$sdlc-execute`, `$sdlc-deep-read`, `$sdlc-review-pr` or `$sdlc-tdd`, or
describe the task naturally. The `sdlc-` prefix avoids names colliding with Codex
system skills. The original explicit-only policy is preserved for commit-pr,
create-jira, new-feature and ui-guidelines. Skills do not automatically fork, and model judgment
does not guarantee activation. Assign native specialists only when the host exposes
their agent types. Agent models and effort inherit the active configuration by default;
Claude model names and cost assumptions are not converted into arbitrary OpenAI defaults.
An owner can opt in to per-task selection with `$sdlc-delivery`'s `scripts/model_check.py`
(one private owner policy; PLAN_READY only on a host-observed supported surface; see its
`references/model-policy.md`). Nothing activates it on install. Version 1 policies still work
through the same command, for attended runs only.
Native Codex review can use another model than the session, because a configured
`review_model` wins there. The same script's `check --surface codex-review` shows the model and
its source without a model turn, and a review through `codex exec` is checked with
`check --surface codex-cli --role review`
([laptop check](../INSTALL.md#check-the-models-on-this-laptop)).
If custom agent types are unavailable, load `$sdlc-agent-code-quality` (or the
appropriate guide) inline or pass it to an authorized generic worker. Role-guide
text does not enforce the native profile's sandbox. Local CLI prompt inspection
verified implicit skill discovery and exclusion of explicit-only workflows; native
custom-role routing was not exposed by that host and is not claimed as verified.

Default experience: the managed AGENTS.md block carries a short "Start building" pointer
(work from the described outcome in plain language, choose workflows and checks without
asking the user to pick them, ask only for missing material requirements, consequential
choices or authority). The detailed guidance is the shared
`.claude/rules/user-experience.md`, exported in `rules.md`; owner and project
instructions win. See [USER-EXPERIENCE.md](../docs/USER-EXPERIENCE.md). It is guidance,
not a setting, and nothing optional is activated by it.

Delivery: `$sdlc-delivery`, `$sdlc-repo-context` and `$sdlc-verified-handoff` are
exported from the shared portable skills with their scripts, and the managed AGENTS.md
block routes implementation outcomes through `$sdlc-delivery` with a default role pair
that explicit owner or project instructions override. `$sdlc-commit-pr` is now built
from the provider-neutral `.claude/commands/commit-pr.md`; no Codex-only override
remains, so both editions export one publication contract (commit, exact-candidate
checks and independent verdict, current-head confirmation, then authorized publication).
`$sdlc-review-pr` and `$sdlc-quality-gate` are likewise built from their canonical
commands (the former review-pr override is removed): exact base/head review with
validated, evidence-classified findings, and required-check outcomes where missing
evidence is INCOMPLETE rather than PASS. `$sdlc-delivery` also ships
`references/acceptance-by-task.md` and the optional `references/repository-measurements.md`;
`$sdlc-verified-handoff` ships the opt-in `references/agent-evaluation.md` (baseline vs
candidate instruction comparison through a local adapter you supply, including a read-only
verification case that grades proposed reuse/run/blocked decisions; provider runs are
opt-in and never automatic in ordinary delivery or CI, and it is not an OS sandbox).
`$sdlc-delivery` also ships `scripts/outcome.py check FILE` with `references/outcome.md`
(a structural check of a substantial mission outcome before claims, not proof that it is
true) and the opt-in `scripts/worker_pool.py` with `references/worker-pool.md` (offline
profile directory discovery, sign-in probes only for an owner allowlist, a first-wave plan
by dependency and load, no executor and no usage guarantee, no account listing at startup).
Each plan carries a `usage` summary of free and taken slots, ready assignments, reservations
that still need a readiness check and the reason a profile has no work. It counts planned
tasks and says nothing about tokens, cost or quota. `outcome.py check FILE --receipts
MANIFEST` is an opt-in mode for a result that is a commit. Each check counted as passed
then needs a receipt verified by the sibling `sdlc-verified-handoff` skill. Without the
flag the check behaves as before. `references/acceptance-by-task.md` adds simple, standard
and complex execution levels, which are advice and remove no gate. Every specialist guide
and native definition points to the *Role reporting* contract in `.codex/framework/rules.md`,
and the build fails when a role lacks that pointer. The agent writes the report and its
Reported, Receipt-verified and Independently verified labels, and nothing checks them.
These are workflow procedures: loading one runs nothing, and no watcher, daemon,
auto-merge, scheduler or hook trust is added. Project instructions supply the base
branch, required checks and release policy.
Material decisions need explicit Codex and actual Claude positions before dependent
work (`$sdlc-delivery` *Material-decision agreement*); it is a procedure the session
follows, not an enforced check, and the controller does not verify it. Security-relevant
work needs an independent qualified security review: the canonical clause ships in
`$sdlc-delivery`'s `references/acceptance-by-task.md` and verbatim in `$sdlc-execute`'s
`references/agent-selection.md`, and the installed `rules.md` points to it. A role guide
applied inline adds expertise but is not independent review.

Optional local persistent delivery: the exported bundle includes
`~/.agents/skills/sdlc-delivery/scripts/controller.py`, the same operator CLI as the
Claude edition. It stays off until an owner runs `setup` for one repository. It runs only
as a foreground process the owner starts. It launches fresh `codex exec --json` sessions
that inherit the native approval and sandbox policy unchanged. The model is inherited too,
unless an active version 2 model policy lists the provider and role in `controller.enforce`.
A Codex stream names no served model, so a Codex opt-in can only claim what was requested.
A Codex review
profile uses your existing Codex authentication, and its approving review of the
integrated candidate is what gates external publication. Codex quota is not captured
(no parity with Claude's rate-limit observations). Without a configured, eligible Codex
review profile, publication is held as an attended handoff. When a Claude
session is denied a native permission, `status` and `run` explain the hold. A declined
Codex command has an ambiguous cause and is never reported as a permission hold. See
`docs/PERSISTENT-DELIVERY.md` in the repository. The separate one-task
[edit pilot](../docs/EDIT-PILOT.md) checks whether the Claude implementer can edit. It
never starts Codex, so it gives no evidence about a Codex review profile.

The command adaptation fixes unsafe product assumptions: use the configured default
branch/Jira project, preserve the owner's attribution and authentication choice, and
verify required CI at the exact PR head before an authorized merge/release. Loading
a workflow does not authorize every external effect it describes.

MCP examples are in the installed `.codex/framework/mcp.example.toml` and source
[mcp.example.toml](mcp.example.toml). Entries are **disabled**. Review and merge only
the needed entries into trusted Codex configuration, verify package versions and
credentials, and inspect connected tool schemas. The installer does not download or
activate MCPs. Browser examples target ExecuteAutomation's Playwright server; other
servers can expose different APIs. Most domain examples are carried from the Claude
edition and are not an audit of every underlying library/version.

Status line (opt-in; two alternatives). Claude's bash renderer reads Claude-specific
JSON on stdin and is not ported. The first alternative uses built-in footer item IDs:
the installed `.codex/framework/statusline.example.toml` lists, in priority order,
thread title, model with reasoning, context remaining, used tokens, five-hour and
weekly limits, Git branch, current directory, context window size, total input and
output tokens and Codex version. Token items are native session counters (used tokens
is the session total and is omitted while zero); unavailable values are omitted and
trailing items clip on narrow terminals, so not every item shows at every width. Use
`/statusline` to reorder or toggle items. Merge only its
`status_line` field into your existing `[tui]` table (do not add a second `[tui]`
and keep your other settings), or choose items live with `/statusline`; start a new
terminal session if the footer does not refresh.

The second alternative, the SDLC footer provider, uses the Codex CLI 0.172.0 MCP
statusline extension in the terminal UI. The install ships it as
`.codex/framework/statusline.py`; nothing registers or enables it. On the host that runs
the Codex CLI, for a user install in the default Codex home (the shell expands `$HOME`, so
Codex stores the absolute path):

```bash
codex mcp add sdlc-statusline -- python3 -I -u "$HOME/.codex/framework/statusline.py"
```

Then enable **Custom status line** in `/experimental` (feature flag
`tui_extensions_statusline`), restart the TUI, start a new conversation, open
`/statusline`, choose **Choose a status line provider** and select the SDLC provider.
Codex saves the choice as `[tui] status_line_provider = { server = "sdlc-statusline",
tool = "statusline" }`. The provider replaces the native footer row. It renders the
supported items from Codex's snapshot of the displayed thread, skips fields the snapshot
omits, and labels the installed framework build separately from the Codex CLI version.
It renders a subset of the built-in items: the snapshot carries the working directory but
not the project root, host, pull request, branch changes or task progress, so
`project-name`, `hostname`, `pull-request-number`, `branch-changes` and `task-progress`
are omitted, as are other items it does not implement; select the built-in footer to see them.
The build reads `<release>+<commits since the nearest tag> (<short source SHA>)` from the
Codex manifest. `+N` is left out on a tagged release. When no tag was reachable at install
time (a tagless or shallow clone) the distance is unknown and shows as `+?`, never a
guessed `+0`. The same checkout shows the same build as Claude's `⚙` segment. If the
footer falls back to the built-in one, F2 shows the failed attempt. An error or timeout
stops polling until you select the provider again. To revert, switch back to the
built-in footer in `/statusline` (or delete `status_line_provider`) and optionally run
`codex mcp remove sdlc-statusline`; your `status_line` items are kept. This works in the
terminal only; no desktop or IDE parity is claimed.

Installers and updates never edit `config.toml`, register the provider or toggle the
feature. The managed instructions ask the model, when the host exposes a native
task-title rename capability, to title only the current task `SDLC | <short task>`
without replacing an owner-chosen title; this is model judgment, not a guaranteed
native event, and hosts without that capability keep their normal title. The marker
means framework guidance was loaded, not that checks, review or delivery passed.
Claude's health, duration and cost status output remains unported; no persistent
custom desktop status bar is claimed.

Optional hooks:

```bash
./install-codex.sh --project /absolute/path/to/project --hooks
# Then open native /hooks and review/trust the exact definitions in Codex.
```

This adds `.codex/hooks.json` only if foreign configuration does not occupy that path.
Nine supported events produce an allowlisted metadata log in
`.codex/framework/events.jsonl`. SessionStart checks owned file hashes; direct patches
to protected credential paths are denied; PostToolUse emits a verification reminder (on the
final input, run the shared plan's affected checks and the quality gate or cite valid evidence
for that input — not a full suite per edit) or,
when a project has opted in, runs an approved post-edit lint (below). The
hook adapter handles add/update/delete/move destinations and symlink aliases. It is
**not a shell/MCP sandbox** and does not scan arbitrary command writes. Use native
sandbox/execpolicy for that boundary. There is no automatic lint *rewrite* (`--fix` is
never added), permission auto-approval, full conversation snapshot, desktop notification
or inferred cost. Hooks are local-runtime features and may be unavailable in cloud
orchestration. Updates preserve an installed hook edition and require native re-review if
definitions change. Uninstall leaves runtime metadata and saved notes for the owner to
retain or remove.

Opt-in post-edit lint (disabled until you create the registry):

- The installer ships `.codex/framework/lint.py` beside the hook but **never creates or
  trusts** the registry. Approval always comes from the single owner-global
  `~/.codex/framework/lint-projects.json`, for both user and project installs; a
  project-local registry is never consulted, so a repository cannot carry its own
  execution approval. Until the owner-global registry exists, a recognized-successful
  supported PostToolUse edit (`apply_patch`, `Write`, `Edit`) only produces the
  verification reminder; non-edit events never run a command.
- A command runs only on a recognized positive edit result — the canonical apply_patch
  success text or a structured `{"success": true}`. An explicitly failed edit runs
  nothing and emits no feedback at all (no lint, no reminder). An unknown, missing or
  unrecognized result also runs nothing, but falls back to the verification reminder
  that states no lint ran and does not assert the edit succeeded.
- Format: a JSON object with `version` `1` and a `projects` array; each project has an
  absolute canonical `root`, a `command` argv whose first element is an absolute
  executable, and an optional `timeout` in seconds (`1`–`30`, default `10`). The single
  owner-global `~/.codex/framework/lint-projects.json` approves projects for both user and
  project installs — there is no project-local registry. A copyable example:

  ```json
  {
    "version": 1,
    "projects": [
      {
        "root": "/home/you/project",
        "command": ["/usr/local/bin/npm", "run", "lint"],
        "timeout": 10
      }
    ]
  }
  ```

  The registry must be a regular file you own, without group/world write and with no
  symlink at it or any ancestor. A malformed, duplicate, unknown-version, unsafe,
  symlinked or unreadable registry runs nothing and returns a static notice.
- A lint runs only when the event's canonical cwd exactly equals an approved `root`.
  Approval starts at that root: a nested working directory under it is **not**
  automatically approved, and there is no ancestor matching or command autodetection.
- The approved argv runs directly (`shell=False`, no filename or template interpolation),
  with cwd set to the approved root and stdin/stdout/stderr discarded, inside its own
  POSIX process group. A timeout, or a leader that exits while background processes it
  started are still running, is reported as timed-out/incomplete — **never** as a pass —
  and the group is signalled `SIGTERM` then `SIGKILL` within a bounded grace. Cleanup is
  best effort and makes no containment promise: a process that escapes the group is not
  sandboxed, so the feedback claims only that a stop was signalled. The PostToolUse event
  timeout (40 s) exceeds the maximum child plus cleanup budget.
- A user-selected command trusts that project's own code and dependencies; it is **not**
  sandboxed or read-only. No argv, output, environment or patch content appears in the
  hook output or the evidence log — only a static status and the process exit code. A
  failure, timeout or incomplete run reports the status (and exit code on a plain failure)
  and states the edit was applied and not rolled back; it never claims the edit was
  reverted, and incomplete work is never reported as passed.

Validation:

```bash
python3 -m unittest discover -s tests/codex -v
python3 tests/codex/mutations.py
```

These two commands are the required adapter checks. For progress while you work,
`python3 scripts/run-checks.py` offers `smoke` (a quick subset), `focus` followed by
module names such as `test_mission_outcome`, `standard` (the tests normal discovery
finds, with each module in its own process) and `full` (the standard set and the adapter
mutations). `--jobs N` is optional, `--shard I/N` applies to `standard` and `full`, and
`--list` shows the selection. `standard` can also save module times and use them to balance
later runs (`--save-timings FILE`, `--use-timings FILE`). A subset reports on that subset
only, and the required maintenance checks in [CONTRIBUTING.md](../CONTRIBUTING.md) stand
separately.

From the source checkout, `scripts/check-provider-interfaces.py --codex /absolute/path/to/codex`
runs only the version and help commands in an empty disposable home and reports whether
the flags the controller adapter uses are listed. PASS needs the checked version, and
another version gives INCOMPLETE. Add `--model-flags` to decide the result by a separate check
that help lists `--model` and `--effort`. It covers the interface only and never sign-in, quota,
session behavior or permission to run anything
([native validation](../docs/NATIVE-VALIDATION.md)). `scripts/compare-trials.py` reads saved
evaluator results offline and reports six variants side by side, including `codex-baseline`
and `codex-guided` ([effectiveness guide](../docs/EFFECTIVENESS.md)). Its four harder tasks
are used only when you name their file with `--corpus`. The repository ships no provider
adapter and publishes no results.

`unittest discover -s tests/codex` also loads every test in
`tests/delivery/test_resources.py` through a bridge module and runs the incremental
Claude delivery installer suite. Tests use isolated temporary projects and simulated
home layouts. They check real inventory, execution of the exported delivery scripts, YAML/TOML parsing, explicit invocation policy, resource execution, collision
and modification rejection, personal-file preservation, drift repair, symlink/traversal
rejection, rollback, native hook payloads and logging privacy. They also cover the
opt-in post-edit lint (the owner-global-only registry, recognized-success-only execution,
enabled/disabled, unapproved and nested roots, unsafe/malformed/symlinked/non-owned/
writable registries, literal shell metacharacters, failure privacy, timeout with a
grandchild, incomplete work from an early-exiting leader reported as not-passed, and
installed stdio operation) and the read-only `scripts/framework-status.py`
(not-installed/clean/drift/error states, requested-vs-installed scope mismatch,
before/after trees proving it writes nothing — including no source bytecode, and
JSON/exit-code shape). `test_quality_outcomes.py` checks that the review, quality-gate and
code-quality contracts export from their canonical sources, that delivery reference links
resolve, that a missing or failed required receipt never verifies (with a complete-manifest
control), and a score-field guard against a baseline and a safe counterexample. This is not an
authenticated end-to-end test across Codex desktop, IDE, CLI and cloud accounts.
When the Codex CLI is installed, a native prompt-input smoke test checks skill discovery
and managed instructions in an isolated home; otherwise that check is explicitly skipped.
CI runs the suite in a fresh virtual environment populated only from requirements.txt,
so undeclared resource dependencies cannot be hidden by the runner's installed packages.

The 2026-10-12 laptop deployment and read-only cross-project/CLI tests are recorded in the
archived [GLOBAL-VALIDATION.md](../docs/archive/codex-2026-10-12/GLOBAL-VALIDATION.md) (a historical
snapshot, not a current check). Maintenance rules are in `../AGENTS.md` and architecture notes in
`../MEMORY.md`. When upgrading alongside the Claude installers, follow
[Upgrading an existing installation](../INSTALL.md#upgrading-an-existing-installation).

Official references checked for this adaptation:

- [Skill discovery and invocation](https://learn.chatgpt.com/docs/build-skills)
- [Native custom agents](https://learn.chatgpt.com/docs/agent-configuration/subagents)
- [Configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference)
- [MCP configuration](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)
- [Native hook contracts and trust](https://learn.chatgpt.com/docs/hooks)
- [Claude plugin migration](https://developers.openai.com/plugins/guides/submit-claude-plugin)
