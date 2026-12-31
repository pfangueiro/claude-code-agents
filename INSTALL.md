# Installation — Claude Code and Codex

Both integrations are user-global by default and apply across projects for that user.
Choose one or install both from the same checkout; their runtime directories are separate.
Project instructions and alternate profiles can change effective behavior.

After installing, you can describe the outcome you want in plain words. The default
"Start building" guidance (`.claude/rules/user-experience.md`, exported to Codex) needs no
extra setup and turns no optional feature on. See [Start building](docs/USER-EXPERIENCE.md).
An existing `~/.claude/CLAUDE.md` is never overwritten, so updated seed preferences reach
only fresh installs.

## Setting up another laptop

Cloning or pulling this repository gets the **source only**. Nothing installs, updates,
repairs or sets up accounts by itself. On each laptop, each user runs the installer for
every edition they want, with their own prerequisites, native CLIs, login and profiles,
and then verifies the result.

- **Source of truth.** Use reviewed `main` from GitHub. Before installing, confirm that the
  exact commit you checked out (`git rev-parse HEAD`) was reviewed and that GitHub CI passed
  at that SHA.
- **What does not travel.** Framework Git carries no local state, preferences, credentials,
  sessions, MCP connections or hook trust. Do not commit or copy credentials as a way to
  set up a laptop. A project's committed instructions come with that project's own
  repository. Syncing this framework does not bring other projects' overrides.
- **Prerequisites are local.** Install the prerequisites for the commands you will run. Claude needs `git`, `curl` and `jq` (see
  [Prerequisites](#prerequisites)). `scripts/install-delivery.py` and `scripts/framework-status.py`
  need Python 3.11+. Codex needs Python 3.11+ and a virtual environment
  built from `codex/requirements.txt`. Reuse that environment for later updates and checks.
  If a Codex install is present, `framework-status.py` also needs those declared
  dependencies for its read-only Codex check. A broad-Claude-only host with no delivery
  manifest can check with `./validate.sh --quick` and the `.framework-version` marker
  instead; it does not need Python just for this summary.
  You install and log in to only the native CLIs and profiles of the editions you selected;
  choosing one edition never requires installing the other.

**Fresh machine, or the framework is not installed yet.** Clone, then follow
[Codex user-global installation](#codex-user-global-installation) and/or
[Install (one command, user-global)](#install-one-command-user-global) for the editions
you want. Even without the framework, the native CLIs may already hold personal
configuration or files with the same names under `~/.claude`, `~/.codex` or
`~/.agents/skills`. Run each installer's `--dry-run` first and review what it would
replace ([ownership](#exactly-what-each-path-gets-and-what-happens-on-re-install)). Then
privately back up the affected files that already exist, adapting the
[backup pattern](#2-take-a-verified-private-backup) to the paths actually present. An empty
home has nothing to back up.

**The framework is already installed on this laptop.** Do not pull first. Follow
[Upgrading an existing installation](#upgrading-an-existing-installation) from step 1. It
records the installed and checkout SHAs and inspects local changes and customizations
*before* `git pull --ff-only`. Then it previews, backs up, updates the delivery manifest
(only if one exists), runs the broad Claude update, updates Codex separately, checks, and
has you restart sessions. A one-edition upgrade skips the other edition's steps. Keep your local work: commit it or move it aside. Never
`git reset --hard` or force-reset to get a clean checkout.

**Done means checked, for each edition you selected:**

- The installed SHA matches the reviewed checkout. Claude's `sha=` in
  `~/.claude/.framework-version` is abbreviated, and `python3 scripts/framework-status.py`
  reports each integration's installed source SHA.
- `./validate.sh --quick` (Claude) and `./install-codex.sh --user --check` (Codex) succeed.
  Run `python3 scripts/install-delivery.py --claude-home "$HOME/.claude" --check` only if
  `~/.claude/.sdlc-delivery/manifest.json` exists.
- `framework-status.py` exits `0` even when an integration is `not_installed`. If you asked
  for that edition, it is not ready.
- Resource integrity, `--help`, `--version`, or a CLI that opens with a cached login do
  not show that models and tools run. After the local install, give each selected profile
  you check a small, benign, read-only task in a native session (for example, summarise a
  file in this checkout without editing anything). Record the result per profile: CLI,
  tool, login, runtime, quota and task outcome, or unknown. A failure or transient quota
  makes that profile INCOMPLETE/unknown, not the whole edition; normal workflow
  availability needs one eligible profile, not every account at once. Profiles and routing
  the owner already authorized may be used, but report which profile actually passed.
  Never present a substitute as the original, enroll accounts, or change credentials,
  permissions or billing to make a check pass.
- Start new sessions of the selected CLIs so the updated files load.
- Configure MCP servers and review optional Codex hook trust on this laptop, and only if you
  need them ([MCP](#mcp-servers-are-not-auto-installed),
  [Codex hooks](codex/README.md)).

**Optional REA plugin.** Not part of readiness, and neither installer touches it. If you
want static release/package evidence from `deep-read`/`investigate`, follow the
[REA reference](.claude/skills/deep-read/references/rea.md): verify the pinned archive and
your Node version with its read-only helper, list native plugins first, and opt in with the
native clients yourself.

**Optional persistent delivery controller.** The workflows work without it, and it never
runs automatically. If you want it, set it up separately for each repository and host,
with local profiles, authority files and state. It provides no remote, fleet or task
migration. Do not copy controller ledgers, locks, Git bindings or linked worktrees to
another laptop. Requirements and setup are in the
[operator guide](docs/PERSISTENT-DELIVERY.md#requirements). Installation does not show that a
controller session may edit files on this laptop. Before the first real run, you can check
one edit in a throwaway repository with the [edit pilot](docs/EDIT-PILOT.md). Its probe
starts one real Claude session on your account, so it runs only when you approve it.

**Optional model policy.** Model and effort are inherited from each CLI's configuration unless
you opt in once with a private owner file, `~/.config/sdlc/model-policy.json`
([reference](.claude/skills/delivery/references/model-policy.md)). Installers and updates
never create, adopt or modify it, and a fresh host stays on inheritance until its owner writes
one. Updating the delivery guidance changes the persistent controller's runtime digest, so an
existing controller holds until you reconcile explicitly (step 8 of the upgrade procedure).
An existing version 1 policy keeps working for attended runs only. Version 2 can also cover
the controller, but only for the provider and role pairs you name in its `controller.enforce`
list. A version 2 policy is activated for one machine, so a copied file selects nothing on
another laptop.

**Optional worker pool planning.** `delivery/scripts/worker_pool.py` (both editions) can
look for profile directories offline, probe sign-in only for the directories on your own
allowlist, and plan a first wave of tasks by dependency and load. It executes nothing and
guarantees no usage or quota. It stays unused until you opt in, and nothing lists your
accounts at startup or during installation. See the
[worker pool reference](.claude/skills/delivery/references/worker-pool.md).

### Check the models on this laptop

After an update, run these from the source checkout. They read your configuration, send no
model turn and change nothing.

```bash
./framework models check --provider codex --surface codex-review   # the model native Codex review would use
./framework models check --provider codex                          # an ordinary codex exec run
./framework models check --provider claude                         # a Claude CLI run
./framework models status                                          # your optional policy, if you have one
```

- **An old Codex reviewer.** `review_model` in the Codex configuration wins over the session
  model in native review. An old value there stays in use after you change the main model. The
  first command shows the model and the setting it comes from.
- **A Claude alias.** A name such as `opus` or `sonnet` can point to a different model later.
  When its current target is unknown, the result is INCOMPLETE. Pass a full model name with
  `--model` to check one exact model.
- **Another profile or project.** Add `--config-dir` for each profile and `--cwd` for the
  project, because their settings can differ.

To compare with the catalog your Codex client reports, name the exact CLI yourself. The probe
asks for metadata only. Codex returns its configuration and model catalog, and Claude returns
only its version.

```bash
./framework models check --provider codex --surface codex-review --probe --cli /absolute/path/to/codex
```

READY (exit 0) means no conflict was found. FAIL (exit 1) is a confirmed conflict to fix
before that run. INCOMPLETE (exit 3) means something is unknown, which is common without a
catalog and does not stop ordinary inherited work. No result shows which model will answer,
what it costs or whether your account may use it.

The update adds these checks and leaves your models, effort, accounts and billing as they
were. You still decide whether to change an old `review_model`, whether to replace an alias
with a full name, and whether to approve a model policy or a controller opt-in.

## Codex user-global installation

Use Python 3.11+ and the same Python environment for later updates/checks:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -r codex/requirements.txt
./install-codex.sh --user --dry-run
./install-codex.sh --user
./install-codex.sh --user --check
```

Writes 55 skill bundles (42 workflows + 13 specialist guides) to `~/.agents/skills`,
13 specialist TOML definitions to `~/.codex/agents`, resources/ownership metadata to
`~/.codex/framework`, and a managed block in `~/.codex/AGENTS.md`. Existing config.toml, auth, MCP settings and personal
instruction content are preserved. User installation currently requires default CODEX_HOME.

| Operation | Codex command |
|---|---|
| Update after pulling source | `./install-codex.sh --user` |
| Check owned output/instruction state | `./install-codex.sh --user --check` |
| Remove unmodified owned output | `./install-codex.sh --user --uninstall` |
| Optional local evidence hooks | `./install-codex.sh --user --hooks`, then native `/hooks` review/trust |
| Explicit project-scoped alternative | `./install-codex.sh --project /absolute/path/to/project` |
| Read-only cross-integration status | `python3 scripts/framework-status.py [--json] [--project PATH] [--claude-home PATH]` |
| Friendly status, settings and safe update (source checkout) | `./framework --help`; see [docs/FRAMEWORK-CONTROL.md](docs/FRAMEWORK-CONTROL.md) |

Foreign/modified files, ambiguous instruction blocks and symlink destinations fail closed.
Updates do not silently heal owner customizations. MCP examples are disabled and hooks
are optional; installation does not activate either or bypass native trust. There is no
Codex watchdog/dashboard/statusline/snapshot parity claim; the opt-in Codex footer provider
(`.codex/framework/statusline.py`) is registered and selected only by the owner. See [codex/README.md](codex/README.md),
[feature coverage](codex/FEATURES.md) and the archived [global validation](docs/archive/codex-2026-10-12/GLOBAL-VALIDATION.md).

`scripts/framework-status.py` reads the framework's own ownership manifests, the owned
files the existing `--check` logic compares, and the `~/.claude/.framework-version` marker
to report the repository SHA, each integration's installed source SHA and owned-integrity
state (`not_installed`/`clean`/`drift`/`error`), native CLI presence, whether optional
Codex hooks are configured (trust reported `UNKNOWN` — grant it in native `/hooks`) and
MCP connectivity (`UNKNOWN` — runtime discovery). It reports the source SHA of its own
repository, ignoring inherited Git selectors (`GIT_DIR`, `GIT_WORK_TREE`, …) so a foreign
repository in the environment cannot misattribute it, and it honors the requested scope —
`--project` against a user-scope install (or the reverse) is reported as an `error`, never
silently relabelled clean. It writes nothing — not even a Python `.pyc` into the source
tree — takes no lock, repairs nothing and never runs the broad installer, `validate.sh`, a
project script, the network or an MCP server, and it does not read `config.toml`,
`auth.json`, `settings.json` or secrets. Exit status is `0` (clean or not installed), `1`
(drift) or `2` (error). The Codex integrity check additionally needs the declared Codex
Python dependencies.

### Optional Qwen Code status line

`statusline.py --qwen` prints one plain-text line for the Qwen Code `ui.statusLine` command:
`⚙<build>`, then the model, remaining context %, current prompt tokens and Git branch that
Qwen itself reports (each omitted when absent or invalid). The build is the locally installed
SDLC Codex manifest, `~/.codex/framework/manifest.json` (`⚙unknown` when missing or invalid),
not the revision of the script you run. It reads one bounded JSON payload from stdin, writes
nothing, and runs no Git, network or project code. Nothing installs or enables it for you.

1. Pick the script: `~/.codex/framework/statusline.py` from an install whose source includes
   `--qwen`, or `codex/statusline.py` in an exact reviewed checkout that you keep in place.
2. Build a fixed absolute command with the interpreter you will keep (not a temporary venv)
   and confirm it prints a `⚙` line:

   ```bash
   SCRIPT="$HOME/.codex/framework/statusline.py"   # or /absolute/path/to/checkout/codex/statusline.py
   CMD="$(python3 -I -c 'import shlex, sys; print(shlex.join([sys.executable, "-I", "-B", sys.argv[1], "--qwen"]))' "$SCRIPT")"
   printf '{}' | sh -c "$CMD"
   ```

   No `⚙` line means the script is not usable for Qwen. An older provider without `--qwen`
   may print no label at all, because it can ignore the `{}` input. Pick another script
   before going on.
3. Show the value to add. This prints only a JSON fragment and writes nothing:

   ```bash
   python3 -I -c 'import json, sys; print(json.dumps({"statusLine": {"type": "command", "command": sys.argv[1]}}, indent=2))' "$CMD"
   ```

4. Back up `~/.qwen/settings.json` privately first if it exists. Then, in your editor, merge
   the printed `statusLine` field into the existing `ui` object (or create `ui` if it is
   missing), so the result is `"ui": {"statusLine": {"type": "command", ...}}`. Do not nest
   the printed object under another `statusLine` key. Note any former `ui.statusLine` value
   first. Create `~/.qwen/settings.json` only when it is absent. Editing just this entry keeps your other keys, formatting and comments.
   The shape follows the
   [Qwen Code status-line docs](https://github.com/QwenLM/qwen-code/blob/v0.30.2/docs/users/features/status-line.md).
   Project `.qwen/` settings are not touched.
5. Start a fresh Qwen Code terminal and check that the footer shows the `⚙<build>` label.
   To disable, restore the former `ui.statusLine` value, or remove only that entry if there
   was none before.

If the optional Codex hooks are installed, PostToolUse can run an **opt-in, user-approved**
post-edit lint. The installer ships the runner but never creates or trusts the registry;
approval always comes from the single owner-global `~/.codex/framework/lint-projects.json`
(for both user and project installs — a project-local file is never consulted), which you
add yourself (`{"version": 1, "projects": [{"root": "<abs canonical dir>", "command":
["<abs exe>", …], "timeout": 1-30}]}`). It runs the approved command only on a
recognized-successful edit whose canonical cwd exactly matches an approved root (a nested
directory is not approved), directly without a shell or `--fix`, bounded by a timeout in
its own process group; the hook reports only a status and exit code, and a timeout or a
leader that leaves background work running is reported as incomplete, never as passed.
Until the owner-global registry exists, PostToolUse just reminds you to run the quality
gate.

The remainder describes the Claude installer and its existing runtime.

## Install (one command, user-global)

Clone the repo and run the installer:

```bash
git clone git@github.com:pfangueiro/claude-code-agents.git
cd claude-code-agents
./install.sh
```

That's it. Everything installs **once**, user-global to `~/.claude`. Claude Code natively loads `~/.claude/{agents,skills,commands,rules}`, so every project on your machine gets the agents automatically — there is no per-project step.

The **core** install includes: agents, skills, commands, rules, core hooks, statusline, output styles, and global settings. The observability dashboard, the hourly macOS watchdog daemon and desktop notifications are **opt-in**, each behind a positive flag (`--with-analytics`, `--with-watchdog`, `--with-notifications`); a bare install adds none of them. MCP servers are **not** registered — that is a manual, machine-specific step (see [MCP](#mcp-servers-are-not-auto-installed)).

**Not sure what it will touch?** `./install.sh --dry-run` prints every path it would write, resolved against your actual `$HOME`, and changes nothing.

## Commands

| Command | What it does |
|---------|-------------|
| `./install.sh` | Install core components user-global to `~/.claude` |
| `./install.sh [--with-analytics] [--with-watchdog] [--with-notifications]` | Add opt-in components (dashboard + `claude-obs` alias; macOS watchdog; notify hook). Default-off; may accompany any mode or stand alone; omitting a flag on an existing install preserves that component. |
| `./install.sh --dry-run` | Print every path **this selection** would touch. Makes no changes. |
| `./install.sh --update` | Non-interactive foreground reconcile of an existing install (the explicit repair path). Replaces every framework-named file (including a personal file at a shipped name) and drifted framework settings keys. Preserves non-colliding personal files. Follow [Upgrading an existing installation](#upgrading-an-existing-installation). |
| `./install.sh --upgrade` | One-command migration from the old per-project layout: reconcile `~/.claude`, then confirm + tear down old per-project copies (snapshot-first) and self-verify. Run from inside your checkout. See [Upgrading from the old per-project framework](#upgrading-from-the-old-per-project-framework) below. |
| `./install.sh --migrate-legacy` | Marker-gated teardown-only mode, run explicitly (the observe-only watchdog does **not** run it). |
| `./install.sh --uninstall` | Remove the framework's own components. See [Uninstallation](#uninstallation). |
| `./install.sh --help` | Show all options |

## What Gets Installed

Most of it lands under `~/.claude/` and is loaded by Claude Code in every project:

```
~/.claude/
├── agents/                # 13 specialized agents
├── commands/              # 12 executable templates + directory README
├── skills/                # 30 modular knowledge packages
├── rules/                 # 8 instruction sets; permissions/hooks are separate mechanisms
├── lib/                   # Templates, patterns, coordination protocol, MCP guide, status/settings helper
├── hooks/                 # 6 core command hooks (+ analytics/notify hooks when selected) + 2 reference configs
├── daemon/                # launchd watchdog — opt-in (--with-watchdog), macOS only
├── analytics/             # Observability dashboard (claude-obs alias) — opt-in (--with-analytics)
├── output-styles/
│   └── concise.md         # Code-first output style
├── statusline.sh          # Rich status bar — line-1 framework-status segment (⚙<version>[+N] (<short sha>) + ✓/⚠/?; no self-healing glyph)
├── settings.json          # Model, env, permissions, hook events (core wired by default), statusline
├── CLAUDE.md              # Personal coding preferences (created only if absent)
├── .framework-path        # Marker: where this checkout lives, read by the observer and installer
├── .framework-version     # Marker: installed version + source SHA
└── .watchdog-plist.sha    # Marker: sha of the loaded daemon plist
```

### Exactly what each path gets, and what happens on re-install

| Path | Contents | Re-install / `--update` behavior |
|---|---|---|
| `agents/`, `commands/`, `rules/`, `lib/` | The framework's `.md` / `.json` files; `lib/` also gets the Python status and settings helper `framework_settings.py` (listed in `install.sh` `LIB_FILES`) | Each framework-owned file is **replaced** so drift heals. Framework files deleted from source are pruned. |
| `skills/` | 30 skill directories | Each framework skill directory is `rm -rf`'d and re-copied, so files deleted *inside* a skill heal too. |
| `hooks/` | 6 core `.sh` hooks (made executable) always, plus analytics/notify hooks when their flag is set; 2 reference `.json` configs | Framework hooks replaced. **Foreign hook files are preserved** (no broad prune); a retired framework hook is removed explicitly by name. `settings.json` bindings are reconciled by exact framework command path, so foreign bindings are kept. |
| `output-styles/concise.md` | Code-first output style | Replaced on drift by a bare install, `--update` and `--upgrade` (`sync_output_styles`). Removed by `--uninstall`. |
| `statusline.sh` | Status bar script | Replaced **only when it differs from source** (byte-compare); skipped when identical. |
| `analytics/` | `collector.py`, `server.py`, `dashboard.html`, `schema.sql` | **Only with `--with-analytics`.** A customized copy is preserved, not overwritten. |
| `daemon/` | `claude-framework-watchdog.sh` | **Only with `--with-watchdog`.** Skipped entirely on non-macOS. |
| `settings.json` | See below | Seeded from the template only if the file is absent; otherwise **merged key-by-key**, never wholesale-replaced. |
| `CLAUDE.md` | Generated from `global-config/CLAUDE.md.template`, with your name and email taken from `git config` (it asks you to confirm) | **Only written if the file does not already exist.** Never overwritten, never touched by `--update`. |

### What the installer changes in `settings.json`

Only these keys are framework-owned. Everything else you have set is left untouched.

| Key | Policy |
|---|---|
| `.hooks` | Replace-on-drift, **per event**, matched by exact framework command path so **foreign bindings are preserved verbatim**. A fresh seed wires only the core events; the analytics events (`SubagentStart`/`SubagentStop`/`SessionEnd`) and the `Notification` event are added only with their flag. |
| `.permissions` | Replace-on-drift (whole block) — security-sensitive, so the framework owns it. |
| `.attribution` | Replace-on-drift. Keeps the commit trailer empty (no AI-attribution trailers) and restores the standard PR footer. |
| `.statusLine` | Replace-on-drift — points at `~/.claude/statusline.sh`. |
| `.env` | **Add-only.** Missing template keys are added and **your values are never overwritten** — with one exception: an **absent** `CLAUDE_CODE_EFFORT_LEVEL` is *not* seeded onto an existing settings object (leaving it absent keeps your native/owner effort default). The template's `xhigh` default lands only on a **fresh** settings file; an existing supported value (including empty) is preserved, and an unsupported value is reported but left unchanged. |

Want custom permissions, attribution, or a different statusline? Put them in
`~/.claude/settings.local.json`, which has higher precedence and is never reconciled.

### Written outside `~/.claude`

| Path | Why | Notes |
|---|---|---|
| `~/Library/LaunchAgents/com.claude-code-agents.framework-watchdog.plist` | Registers the hourly observe-only watchdog daemon (reports + backups, no repair) | **macOS only, `--with-watchdog`.** The source plist carries `__HOME__` placeholders; your `$HOME` is substituted at install time. |
| `~/.zshrc`, or `~/.bashrc` if no `.zshrc` exists | Appends a comment plus one line: `alias claude-obs="…"` | **Only with `--with-analytics`.** Idempotent — guarded by a `grep`, so it is added at most once. Nothing else in your shell rc is modified. |

### Created later, at runtime — not by the installer

- `~/.claude/analytics/framework-health.jsonl` — drift findings (action `manual_repair_required`), written by the observe-only checks
- `~/.claude/analytics/watchdog-alerts.jsonl`, `watchdog.log` — watchdog output (macOS, `--with-watchdog`)
- `~/.claude/analytics/agent-events.jsonl`, `session-summaries.jsonl`, `permission-audit.jsonl` — written by the analytics/permission hooks
- `~/.claude/analytics/claude-obs.db` — SQLite, built by `collector.py` when you run `claude-obs`
- `~/.claude/snapshots/` — daily repo/config/memory snapshots written by the watchdog when installed, 7-day retention
- `~/.claude/sessions/` — manual notes you save with `/save-session`. Automatic snapshots from earlier versions stay here as `auto-*` files and are never moved or removed
- `~/.claude/compaction-snapshots/` — private automatic Git evidence written before compaction. Each session keeps its newest 10 for each directory it works in. Snapshots of ended sessions stay until you delete them

With an absolute `CLAUDE_CONFIG_DIR`, notes and automatic snapshots go to that folder instead of
`~/.claude`. See [Save and resume work](README.md#save-and-resume-work) for how they differ.
The status bar shows `host context unknown` when the host sends no usable context figure. That is
not a fault and does not mean zero.

### It is framework-scoped — your own content is preserved

`~/.claude/{agents,skills,commands,rules,lib}` is shared with anything **you** have put there.
The install manages exactly the **basenames** the framework currently ships or has explicitly
listed as retired: it replaces each shipped name and is only ever *eligible* to prune a
shipped-but-removed or explicitly-retired name. A personal skill, agent, command, rule or lib file
whose name is neither shipped nor retired is never a candidate — the orphan-prune cannot even reach
it. Preservation is by non-colliding **name**, not by origin, so two name collisions are the
exception: a personal file that shares a currently-shipped basename (e.g. your own
`code-quality.md`) is **overwritten** by the shipped copy, and one left at an explicitly-retired
framework name is **eligible for pruning**.

`~/.claude/hooks/` is also framework-scoped, and **foreign hooks are preserved**. The install copies
the current source hooks (core always; the analytics/notify hooks with their flag) and makes them
executable, but runs **no** broad "prune everything not in source" sweep: a `.sh`/`.json` whose name
the framework does not currently ship has no ownership proof and is **retained**, not removed (see
the `hooks/` row above). Retiring a framework hook is handled explicitly, by name. In
`settings.json`, framework hook events are reconciled by exact command path so foreign bindings are
kept verbatim, while the `.permissions` block is replaced wholesale on drift — put custom permissions
in `settings.local.json`.

Measured, not assumed. With a personal skill, agent, command and rule planted in a throwaway `HOME`,
two consecutive `./install.sh --update` runs left all four **byte-identical**, and the skills
directory held 27 framework + 1 personal. Separately, a working machine here carries 14 personal
skills alongside the framework's 27, and all 41 are present. (Both figures were measured when the
framework shipped 27 skills; it now ships 30.)

You can run the same check yourself before trusting it:

```bash
FAKE=$(mktemp -d); mkdir -p "$FAKE/.claude/skills/mine"; echo marker > "$FAKE/.claude/skills/mine/SKILL.md"
HOME="$FAKE" ./install.sh --update >/dev/null
cat "$FAKE/.claude/skills/mine/SKILL.md"     # -> marker
```

### MCP servers are not auto-installed

The installer ships an MCP **reference guide** at `~/.claude/lib/mcp-guide.md` and an example config
(`.mcp.json.example`) in the repo, but registers nothing. MCP configuration is machine-specific.
Add the servers you want yourself with `claude mcp add …` — the four this framework's skills expect
are listed in the [README](./README.md#mcp-integration).

### Prerequisites

`git` and `curl` are required: the prerequisite check stops without them. Install `jq` as
well. The prerequisite check lists it as optional, but `jq` seeds and reconciles
`settings.json`. Without it, seeding a missing `settings.json` refuses and leaves the file
unwritten, and the hook/permission/statusline reconcile is skipped. `npx` is only used by
the MCP setup commands you run yourself.

## The background daemon (opt-in — `--with-watchdog`, macOS)

With `--with-watchdog` on macOS the install registers a `launchd` agent,
`com.claude-code-agents.framework-watchdog`, that runs **once an hour** (`StartInterval 3600`, plus
once at load). It is **observe-only**. Each cycle it:

1. runs `validate.sh --quick --json` (no `--heal`) and **records** any drift to
   `framework-health.jsonl` — it does **not** fork `install.sh`, migrate or repair;
2. runs `git fsck` on the checkout, logging corruption to `watchdog-alerts.jsonl`;
3. writes daily snapshots — a git bundle of the repo, a tarball of `~/.claude/hooks` +
   `settings.json`, and a separate tarball of project memory — to `~/.claude/snapshots/`;
4. prunes snapshots older than 7 days and caps the diagnostic JSONL logs.

It makes **no network requests** and runs as your user, not root. A bare install (no
`--with-watchdog`) registers no daemon.

```bash
launchctl list | grep claude-code-agents                                    # is it loaded?
tail -f ~/.claude/analytics/watchdog.log                                    # what is it doing?
tail -5 ~/.claude/analytics/framework-health.jsonl                          # drift findings
launchctl bootout gui/$(id -u)/com.claude-code-agents.framework-watchdog    # stop it (this boot)
rm -f ~/Library/LaunchAgents/com.claude-code-agents.framework-watchdog.plist  # stop it for good
```

Removing the plist disables the hourly checks and the daily snapshots. The SessionStart hook still
reports drift at session start, but neither path repairs it — run `./install.sh --update` yourself.

Full runbook — cadence, retention, restore commands, the settings-sync-wipe recovery mechanism:
**[SELF-HEALING.md](./SELF-HEALING.md)**.

## Platform support

| Capability | macOS | Linux / WSL |
|---|---|---|
| Agents, skills, commands, rules, lib | Yes | Yes |
| Core hooks, statusline, `settings.json` reconcile | Yes | Yes |
| Observability dashboard + `claude-obs` alias (`--with-analytics`) | Yes | Yes |
| SessionStart drift check (observe-only) | Yes | Yes |
| Hourly watchdog daemon (`--with-watchdog`) | **Yes** | **No** |
| Daily snapshots and 7-day retention (watchdog) | **Yes** | **No** |

The daemon is gated on `uname -s` being `Darwin`; on Linux and WSL `install_watchdog` prints
`Not macOS — skipping watchdog daemon` and returns. Nothing else differs.

**Nothing auto-heals on either platform.** The SessionStart check and the watchdog only **detect and
report** drift to `framework-health.jsonl`; repair is always an explicit `./install.sh --update`. The
watchdog's extra value on macOS is out-of-band visibility and backups: if something external
wholesale-rewrites `~/.claude/settings.json` and drops the `.hooks` block (which also removes the
SessionStart hook), the watchdog still runs independently of `settings.json`, records the drift and
keeps a `userconfig-*.tgz` snapshot — but you still recover by running `./install.sh --update`
yourself. Without the watchdog (Linux/WSL, or macOS without the flag) there is no out-of-band
observer at all. Symptom: the statusline disappears and hooks stop firing.

If you want a scheduled explicit reconcile, add your own cron entry (this runs the foreground
installer on your schedule — it is not background self-heal):

```cron
17 * * * * cd /path/to/claude-code-agents && ./install.sh --update >/dev/null
```

Errors stay on stderr so that cron can report them. A run that finds an
[installer lock](#installer-lock-and-recovery) exits `75` and updates nothing.

## Alternate Claude profile homes

For optional discovery, a private allowlist and balanced assignment of new work, see
[the worker pool guide](.claude/skills/delivery/references/worker-pool.md). Install and
check the workflows separately on each authorized profile.

`./install.sh` always targets `~/.claude`. To give another Claude profile home that you
already own the same committed framework content, use `scripts/install-profile.py`
(Python 3.11+). It acts only on the absolute home you name and never searches for others:

```bash
PROFILE=/absolute/path/to/profile-home
python3 scripts/install-profile.py --claude-home "$PROFILE" --dry-run   # list changes, write nothing
python3 scripts/install-profile.py --claude-home "$PROFILE" --apply     # write after review
python3 scripts/install-profile.py --claude-home "$PROFILE" --check     # nonzero on drift
```

- **What it writes.** Committed skills, agents, commands, rules and `lib` files, recorded
  by hash in that home's own `.sdlc-profile/manifest.json`. It writes no settings, hooks,
  logins or credentials, and does not make the profile signed in or ready to run models.
- **Real homes only.** The path must be absolute and a real directory you own. Use it for
  alternate homes, not as a replacement for the default broad install.
- **Delivery-only profiles first.** If the home already has `.sdlc-delivery/manifest.json`,
  bring that up to date before the profile install: run
  `python3 scripts/install-delivery.py --claude-home "$PROFILE" --dry-run`, then the update
  without `--dry-run`, then `--check`. The two manifests never own the same file.
- **Updates are per profile.** Neither `./install.sh`, `./framework update` nor a `git pull`
  updates these homes. After pulling and reviewing a commit, repeat `--dry-run`, `--apply`
  and `--check` for each profile you keep.

## Upgrading an existing installation

Updating is **explicit**. Nothing pulls, installs or repairs in the background: the SessionStart check and the opt-in watchdog only **report** drift to `framework-health.jsonl`. For the observers, settings-sync-wipe recovery and snapshot restore commands, see **[SELF-HEALING.md](./SELF-HEALING.md)**.

**Which command keeps my settings?** Run these from the source checkout.

| Command | Your settings and customized files |
|---|---|
| `./framework status` | Changes nothing. Shows what is installed and what needs attention. |
| `./framework update sync` | Changes nothing in your installation. Shows the planned update. |
| `./framework update sync --yes` | Backs up each file it replaces. Never rewrites `settings.json`. Refuses when the update would need a settings change or would overwrite a file you modified. |
| `./install.sh --update` (older broad updater) | Takes no backup. Replaces files that share a framework name and resets the framework keys in `settings.json`, including `.permissions`. |

Start with the first three. Use the broad updater only when you accept those replacements, for example to repair framework settings, and follow the numbered steps below.

**Safe update for an existing installation (recommended).** In plain words, ask the agent: *"Update the installed framework and preserve my settings."* Behind that, the source checkout's `./framework update` runs the safe updater (`scripts/framework_update.py`). It updates the integrations already installed in your home to the checked-out commit. It never pulls, checks out or newly installs anything, so first bring the checkout to a reviewed `main` revision whose CI passed using the inspect-before-pull part of step 1 below (an empty `git status --short`, the pre-pull checks, then `git pull --ff-only`). Then:

```bash
plan_dir=$(mktemp -d)                                  # new owner-only folder outside Git
./framework update plan --out "$plan_dir/plan.json"    # read-only; review what it lists
./framework update apply --plan "$plan_dir/plan.json"  # only after you agree with the plan
```

After `git pull --ff-only` and your review of the new commit, the shorter path is `./framework update sync` to preview and then `./framework update sync --yes` to apply. It makes a private temporary plan and runs the same guarded `apply`, takes the same `--home`, `--source` and `--edition` options, and never runs by itself after a pull ([sync details](docs/FRAMEWORK-CONTROL.md#update-an-existing-installation)). Alternate profile homes are updated separately, one by one ([Alternate Claude profile homes](#alternate-claude-profile-homes)).

Add `--edition claude` or `--edition codex` to `plan` to restrict it; a Codex-only update never runs the Claude installer. `apply` refuses before running any checkout code if the checkout moved off the planned commit, refuses any other difference from the plan, backs up and verifies every affected file, and keeps a private operation log. It never rewrites your settings, `CLAUDE.md`, Codex configuration, accounts or optional choices. Details, refusals and limits: [docs/FRAMEWORK-CONTROL.md](docs/FRAMEWORK-CONTROL.md#update-an-existing-installation). The manual procedure below remains available as the dangerous alternative: its broad `./install.sh --update` step still replaces same-name files with no backup.

If `plan` refuses the checkout because of untracked or ignored files in the paths it reads (for example native project settings, editor metadata or compiled caches), do not delete them to get past the check. Such a file could be copied or built into the installation, so the refusal stands. Ask the agent instead: *"Use a clean source checkout and preserve my local settings."* It uses and keeps a separate clean checkout or Git worktree at the reviewed GitHub `main` commit, leaves your original checkout unchanged, and runs the same plan and apply there. The framework does not create that checkout itself; see the guide above for keeping it.

The three installers own files differently, and that is why the order below matters:

| Installer | Owns | A same-name file it did not write |
|---|---|---|
| `scripts/install-delivery.py` (only if you use it) | `skills/{delivery,repo-context,verified-handoff}`, `rules/delivery.md` and `commands/commit-pr.md`, by SHA-256 in `.sdlc-delivery/manifest.json` | Refused before any write |
| `./install.sh --update` | Every basename the framework ships or has retired, plus the framework keys of `settings.json` | **Replaced**, with no backup |
| `./install-codex.sh --user` | Its outputs under `~/.agents/skills` and `~/.codex`, by hash in `~/.codex/framework/manifest.json` | Refused before any write |

The delivery installer and the broad update both copy the five delivery paths. If the delivery installer runs first, it records the new bytes, the broad update then writes the same bytes, and the manifest stays clean. If the broad update runs first and writes bytes that differ from the ones the manifest records, the delivery installer refuses (see [Recovering from an ownership conflict](#recovering-from-an-ownership-conflict)). If the bytes are the same, the manifest stays clean.

### 1. Preview from a clean checkout

```bash
cd claude-code-agents
git status --short                                   # both: expect no output; the installers read this checkout
# Claude only (skip if Claude is not selected):
grep '^sha=' ~/.claude/.framework-version; git rev-parse --short HEAD
./validate.sh --quick                                # before pulling, while HEAD equals the installed sha
# Codex only (skip if Codex is not selected), in the Python environment of the Codex install:
[ -f .venv/bin/activate ] && . .venv/bin/activate    # if you built it here; otherwise activate the environment you used
python3 scripts/framework-status.py                  # compare Codex installed_source_sha with the repository SHA
./install-codex.sh --user --check
# Both:
git pull --ff-only
# Claude only:
./install.sh --dry-run                               # add the same --with-* flags you will pass to --update
diff <(jq -S .permissions ~/.claude/settings.json) <(jq -S .permissions global-config/settings.json.template)
```

**One edition only.** Claude only: skip the Codex lines above and the Codex parts of steps 2, 6 and 7. Codex only: skip every Claude line above and steps 3–5 (no `.framework-version`, `validate.sh`, delivery manifest or broad installer); in step 2 run the first line and the Codex backup only; run step 6; in step 7 run only the Codex `--check` and `framework-status.py` (it still inspects the global Claude home: Claude can show as absent, or, if already installed, as drift from the new checkout; that need not make Codex not ready, but a failing Codex `--check`, a Codex `drift`/`error` or a Codex SHA mismatch does); for step 8 use the Codex bundle's `~/.agents/skills/sdlc-delivery/scripts/controller.py`; then start new Codex sessions. With both selected, the order stays: delivery (only if its manifest exists), broad Claude, then Codex.

If `git status --short` prints anything, commit that work or move it aside first. Never `git reset --hard` or force-reset the checkout to get a clean tree.

For Codex, compare the installed source SHA with the repository SHA (this checkout's HEAD). Different SHAs can produce `adapter drift` from the version difference alone, so drift is not by itself proof of a personal edit, but they do not rule one out either. `--check` first compares owned files and the `AGENTS.md` block with the hashes recorded at install, and refuses at the first `foreign or locally modified` path whatever the source version; that is not a complete list of your edits. Owned files missing locally or removed from source, and a changed manifest, show as drift. Keep any customization, investigate every refusal, and never bypass it or edit the Codex ownership metadata (see [Recovering from an ownership conflict](#recovering-from-an-ownership-conflict)).

Run `./validate.sh --quick` before pulling, while the checkout still matches the installed `sha=`. Each `shared-set drift` line names an installed file that differs from the shipped one. That is a local customization, and the broad update will overwrite it. Move that work to a non-colliding name or to project instructions first. If HEAD does not match the installed `sha=`, those lines can be version differences rather than customizations.

Before applying anything, confirm that the revision you pulled was reviewed and that its CI passed.

If the permissions diff is not empty, `--update` will replace your `.permissions` block with the template's. Decide which to keep: either move the entries you want into `~/.claude/settings.local.json` (higher precedence, never reconciled) or accept the template. `.attribution`, `.statusLine` and framework hook bindings are also replaced on drift. Foreign hook bindings and other keys are kept, and `.env` is add-only.

### 2. Take a verified private backup

The broad installer takes no backup. Keep this one outside the repository and never commit or share it: `~/.claude` holds your session transcripts and `~/.codex` holds your credentials.

```bash
umask 077; BK="$(mktemp -d)"
# Claude (skip if Claude is not selected):
tar -C "$HOME" -czf "$BK/claude.tgz" .claude \
  && tar -tzf "$BK/claude.tgz" > "$BK/claude.list" \
  && grep -qx '\.claude/settings\.json' "$BK/claude.list" \
  && echo "claude backup verified: $BK"
# Codex (skip if Codex is not selected):
tar -C "$HOME" -czf "$BK/codex.tgz" .codex .agents/skills \
  && tar -tzf "$BK/codex.tgz" > "$BK/codex.list" \
  && grep -qx '\.codex/framework/manifest\.json' "$BK/codex.list" \
  && echo "codex backup verified"
```

A `verified` line prints only if the archive was created, its complete listing succeeded, and that listing contains the required member. This proves the archive is readable and holds that member. It does not prove that every archived file matches its source. If no line prints, rerun the backup before you continue.

To roll back, run `tar -xzf "$BK/claude.tgz" -C "$HOME"`. This restores the archived files but does not delete files added since the backup.

### 3. Select the profile explicitly

`./install.sh` always writes `$HOME/.claude` and has no profile option. `scripts/install-delivery.py` defaults to `CLAUDE_CONFIG_DIR` when that is set. Pass `--claude-home` so that both installers target the same profile:

```bash
CLAUDE_HOME="$HOME/.claude"
echo "CLAUDE_CONFIG_DIR=${CLAUDE_CONFIG_DIR:-unset}"     # any other value is a different profile: decide deliberately
test -f "$CLAUDE_HOME/.sdlc-delivery/manifest.json" && echo "delivery manifest present"
```

### 4. Update the delivery manifest first (only if it exists)

```bash
python3 scripts/install-delivery.py --claude-home "$CLAUDE_HOME" --dry-run
python3 scripts/install-delivery.py --claude-home "$CLAUDE_HOME"
```

If there is no manifest, skip this step: the broad update installs the same files by basename. You can adopt them later with `--baseline <full SHA>`, but only if their bytes match that commit exactly.

### 5. Run the broad update second

```bash
./install.sh --update     # add --with-analytics / --with-watchdog / --with-notifications only to select that component now
```

Omitting an optional flag keeps an existing optional component as it is. Passing a flag installs or refreshes that component.

### 6. Update Codex separately

```bash
[ -f .venv/bin/activate ] && . .venv/bin/activate     # if not already active; otherwise activate the environment you used
./install-codex.sh --user --dry-run
./install-codex.sh --user
```

### 7. Check, then start fresh sessions

```bash
python3 scripts/install-delivery.py --claude-home "$CLAUDE_HOME" --check   # Claude, only if the delivery manifest exists
./validate.sh --quick                                                      # Claude
./install-codex.sh --user --check                                          # Codex
python3 scripts/framework-status.py --claude-home "$CLAUDE_HOME"           # both (Codex only: omit --claude-home)
```

These checks are read-only. Investigate any nonzero exit before trusting the install, and identify which integration failed. Readiness means each selected edition's own checks pass and its installed SHA matches the checkout. `framework-status.py` always inspects both global editions, so its exit code is only a summary and can reflect an edition you did not select: do not reinstall that edition just to make it `0`. It also exits `0` when an integration is absent (`not_installed`, or `present: False` for the broad Claude marker), so an edition you use that reports absent is not ready. Then start new sessions of the selected CLIs so the updated instructions, skills and hooks load. If the Codex hook definitions changed, review and trust them again in native `/hooks`.

### 8. Persistent delivery controller (only if you set one up)

No installer reads, rewrites or deletes controller state placed outside the repository and the installed skills tree (for example under `~/.local/state`), its Git-directory binding, your private policy or authority files, or STOP. No installer asks the setup questions again or discovers accounts. An update does not move or re-check existing state: a state directory left inside the skills tree by an earlier prototype can be replaced with that tree, so back it up and review it before touching it. New `setup`/`init` refuses such placements. After updating, check each state directory you use:

```bash
python3 "$CLAUDE_HOME/skills/delivery/scripts/controller.py" status --state /absolute/state/dir
```

If it reports `HOLD`, the updated runtime or rules differ from the recorded context, and new execution stays held until you reconcile explicitly under STOP. Unfinished plans then need an explicit `cleanup-workspaces`, a new authority and `readmit`; no installer removes a worktree. See [Updates](docs/PERSISTENT-DELIVERY.md#5-updates) in the operator guide. Never edit files inside the state directory.

### Installer lock and recovery

`./install.sh --update` and `./install.sh --upgrade` hold the lock directory `~/.claude/.install.lock.d` while they work. `./framework update apply` and `./framework update sync --yes` take the same lock when they write. A plain `./install.sh`, `--migrate-legacy` and `--uninstall` do not take it, so do not run them beside another installer.

| Exit status of `--update` or `--upgrade` | Meaning |
|---|---|
| `0` | The run completed. |
| `75` | A lock already exists. Nothing was updated. |
| `1` | The lock could not be created, or another error stopped the run. Read the message on stderr. |
| `129`, `130` or `143` | A hangup, Ctrl-C or termination signal stopped the run. The lock is released, but the update may be partial. Run it again. |

`./framework update` reports an existing lock as INCOMPLETE and exits `2`.

If the message names a running pid, wait for that run to finish and try again. A crash, a power loss or `kill -9` can leave a lock behind. The installer never removes such a lock for you, because it cannot prove that no other run is using it. Recover by hand.

1. Look at the lock and its recorded pid.

   ```bash
   ls -la ~/.claude/.install.lock.d
   cat ~/.claude/.install.lock.d/pid
   ```

2. Check that no installer or updater is running. If the recorded pid is alive, read its command, since the system can reuse an old number for an unrelated program.

   ```bash
   ps -p "$(cat ~/.claude/.install.lock.d/pid)" -o pid,command
   ps -axo pid,command | grep -E '[i]nstall\.sh|[f]ramework(_update\.py)? .*(update|apply|sync)'
   ```

3. Only when neither command shows an installer or updater, remove the lock and run your update again.

   ```bash
   rm -f ~/.claude/.install.lock.d/pid && rmdir ~/.claude/.install.lock.d
   ```

`rmdir` refuses a directory that holds anything else. If it refuses, or if the lock path is a file or a symbolic link, find out what created it before you move it aside.

### Recovering from an ownership conflict

A refusal writes nothing. Never delete or edit `.sdlc-delivery/manifest.json` or the Codex ownership metadata, and never bypass the refusal. First, prove what the conflicting bytes are. `<rel>` is the path in the message, relative to the Claude home:

```bash
rel='commands/commit-pr.md'     # example
: "${BK:?set BK to the backup directory from step 2}"
P="$(mktemp "$BK/shipped.XXXXXX")" \
  && git show "HEAD:.claude/$rel" > "$P" \
  && cmp -s "$P" "$CLAUDE_HOME/$rel" \
  && echo "identical to this commit's shipped bytes" \
  || echo "not proven identical: $rel"
```

- **`locally modified managed file`, and the bytes match HEAD** (usually because the broad update ran first): move the file into the backup with `mkdir -p "$BK/conflicts/$(dirname "$rel")" && mv "$CLAUDE_HOME/$rel" "$BK/conflicts/$rel"`, then rerun step 4. The delivery installer recreates a missing managed file. It reports one path per run, so repeat for each path.
- **`foreign file not owned by the delivery manifest`, and the bytes match HEAD**: adopt it with the proven baseline, `--baseline "$(git rev-parse HEAD)"`. Adoption accepts only bytes identical to that commit's shipped bytes, and `--uninstall` later restores them.
- **The bytes match neither**: this is your customization. Keep the copy in `$BK`, move the change to a non-colliding name or to project instructions, then handle the path as described above.
- **Codex `foreign or locally modified file`**: compare the file with your backup and keep any customization in `$BK`. Moving the file aside lets `./install-codex.sh --user` recreate the missing owned file. For an `AGENTS.md` block conflict, move your personal text outside the managed markers and restore the block to the text that was installed. Do not remove the markers.

**Optional — migrate old per-project `.claude/` copies.** If you previously deployed the framework into individual projects, create an opt-in marker that points the explicit migration commands at those projects:

```bash
echo 'LEGACY_PROJECTS_DIR=/absolute/path/to/your/projects' > ~/.claude/.framework-autonomy
```

With the marker set, an explicit `./install.sh --migrate-legacy` (or `--upgrade`) removes the framework's own shared-set subdirs from projects under that dir — **only when git-untracked** (never rewrites a repo's history), **framework-scoped** (your custom agents/skills are never touched), **snapshot-first** (to `~/.claude/snapshots/`), and idempotent. `--update` does **not** run legacy teardown — the marker is not a background-mutation grant, so an update leaves old project copies in place. No marker → nothing happens, and the observe-only watchdog never runs this either; you run `--migrate-legacy`/`--upgrade` yourself.

### Upgrading from the old per-project framework

If you used an **older version that copied `.claude/` into each project**, one command migrates you to the user-global layout — run it **from inside your checkout** (this is a **manual, checkout-local** command; the `curl | bash` one-liner derives its mode from the checkout and can't pass `--upgrade`):

```bash
cd ~/.claude-code-agents && ./install.sh --upgrade
```

`--upgrade` (1) reconciles `~/.claude` to the latest, then (2) finds old per-project `.claude/` copies, **shows a count and the list**, asks **once**, and — only if you confirm — removes them snapshot-first, then (3) self-verifies with `validate.sh --quick`. What it touches:

- Removes **only framework-named files** (`agents/skills/commands/rules/lib`), and **only when git-untracked**. Your **committed** repos, your **custom** agents/skills, and your personal `~/.claude/CLAUDE.md` are never touched. A snapshot is written to `~/.claude/snapshots/` first.
- It reconciles `~/.claude` **even if you decline** the teardown.
- **CI / non-interactive:** `./install.sh --upgrade --yes` or `CLAUDE_UPGRADE_ASSUME_YES=1 ./install.sh --upgrade`. Flags follow the mode (`--upgrade --yes`, not `--yes --upgrade`). With no terminal and no `--yes`, the teardown is **skipped** (nothing removed) and the exact re-run command is printed.

> **Do NOT `git reset --hard` or delete project `.claude` directories by hand to migrate.** `--upgrade` does it safely (untracked-only, snapshot-first). A manual `reset --hard` can destroy uncommitted work and is never required.

`--upgrade` (like `--update`) also resets `settings.json` `.attribution` to the framework value (empty commit trailer, standard PR footer). If you want a custom attribution, put it in `settings.local.json` (higher precedence).

## Safety properties

What the installer actually guarantees — and, just as importantly, what it does not.

- **Framework-scoped.** It only ever writes or deletes names the framework itself ships. Your own
  skills, agents, commands and rules in `~/.claude` are never candidates for deletion.
- **Idempotent.** Safe to run any number of times. Re-running is the normal way to heal drift.
- **Preview before writing.** `./install.sh --dry-run` lists every path it would touch and changes
  nothing.
- **Never clobbers your `CLAUDE.md`.** It is written once, only if absent, and never again.
- **Atomic, fail-closed settings edits.** Every `settings.json` mutation goes to a unique temp file
  and is only moved into place if it is non-empty and valid JSON — a failed edit leaves your file
  untouched rather than truncated.
- **Snapshot-first teardown.** The legacy-migration paths (`--upgrade`, `--migrate-legacy`) abort
  and remove nothing if the pre-teardown snapshot cannot be written and read back.
- **Update lock.** `--update`, `--upgrade` and the safe updater share one lock, so they do not
  write framework files at the same time. A run that finds a lock stops with exit status `75`
  and changes nothing. See [Installer lock and recovery](#installer-lock-and-recovery).
- **Verified after install.** The bare install checks that `agents/`, `skills/`, `commands/`,
  `rules/`, `hooks/` and `settings.json` are present, and reports warnings if not.

**It does not take a backup of your existing install.** Take the [verified private backup](#2-take-a-verified-private-backup) before upgrading. Framework-owned files are replaced in
place — that is how drift heals. Your own content is preserved because it is never touched, not
because it is copied somewhere first. The recovery path for the framework's own state is the
watchdog's daily snapshots under `~/.claude/snapshots/` (macOS, only when installed with
`--with-watchdog`), documented in
[SELF-HEALING.md](./SELF-HEALING.md#snapshot-restore-claudesnapshots).

## Installation Summary

After installation you'll see a component count and a quick-start block:

```
=== Installation Summary ===
┌─────────────────────────────┐
│ Components Installed:   ... │
│ Components Skipped:     ... │
└─────────────────────────────┘

Installed to: ~/.claude (user-global — active in every project)
```

Two counters only. The numbers vary with what already matched, so don't treat them as a checksum —
"skipped" means *already up to date or pruned*, not *failed*. Failures print as red `❌` lines above
the summary, and the bare install ends with an explicit verification block.

## Usage After Installation

Open any project with Claude Code and use natural language:

```
"Design a user authentication system"
"Check this code for security issues"
"Why is this query running slow?"
"Deploy this to production"
```

The model selects agents and skills by judgment from their descriptions, and activation is not guaranteed. Name a specialist or workflow explicitly when you need a specific one.

## What the observability dashboard reads

With `--with-analytics`, the install places a dashboard under `~/.claude/analytics/` and adds a
`claude-obs` alias (a bare install adds neither). Nothing runs until you invoke it.

When you do run it, `collector.py` reads **Claude Code's own session transcripts** —
`~/.claude/projects/**/*.jsonl`, across **every project on the machine**, not just this one — plus
the three JSONL streams the framework's hooks write (`agent-events.jsonl`, `session-summaries.jsonl`,
`permission-audit.jsonl`). It aggregates them into SQLite at `~/.claude/analytics/claude-obs.db`.
Those transcripts contain your prompts and Claude's responses, so treat that database as being as
sensitive as your session history.

It stays on your machine:

- `collector.py` makes **no network calls at all**.
- `server.py` binds `127.0.0.1:3141` — loopback only, not reachable from your network.
- The collector and server are Python stdlib only; they require no third-party packages and fetch nothing at runtime. Your data (the JSONL transcripts, the SQLite database, and the API that serves them) never leaves the machine.
- One browser-side exception: `dashboard.html` loads Chart.js from a CDN (`cdn.jsdelivr.net`), so rendering the charts needs your browser to reach that CDN. Offline, the page and its local API still work but the charts will not draw. No framework data is sent to the CDN.
- Nothing is uploaded, phoned home, or shared with the maintainer.

Delete `~/.claude/analytics/claude-obs.db` whenever you like; the next `claude-obs` run rebuilds it
from the transcripts. To opt out entirely, don't run `claude-obs` and delete the alias from your
shell rc.

The framework's hooks and the watchdog daemon likewise make no network requests. Threat model and
vulnerability reporting: **[SECURITY.md](./SECURITY.md)**.

## Troubleshooting

### Permission Denied
```bash
chmod +x install.sh
./install.sh
```

### Network Issues
The installer needs its adjacent source directories, so download the complete checkout:
```bash
git clone https://github.com/pfangueiro/claude-code-agents.git
cd claude-code-agents
./install.sh
```

### Verification Failed
Reconcile the install:
```bash
./install.sh --update
```

## Uninstallation

```bash
./install.sh --dry-run     # optional: see exactly what is there
./install.sh --uninstall   # remove the framework
```

This is the supported path — prefer it to removing paths by hand. `--dry-run` and `--uninstall` read
the **same source-derived enumeration** of framework-owned paths, so the preview cannot drift from
the removal, and a name the framework does not ship can never be selected.

**Do not `rm -rf ~/.claude`.** That directory also holds your personal Claude Code data: your own
`CLAUDE.md`, `projects/` (every session transcript on the machine), `settings.json`, and any skills
or agents you wrote yourself.

### What `--uninstall` does, in order

1. Counts the framework paths actually present. If none, it exits without touching anything.
2. **Asks you to confirm**, reading your answer from the controlling terminal — never from stdin, so
   a piped `curl … | bash` can never be misread as consent. No terminal and no explicit flag → it
   **aborts and removes nothing**, printing the non-interactive form
   (`CLAUDE_UNINSTALL_ASSUME_YES=1 ./install.sh --uninstall`).
3. **Snapshots first:** a full tarball of `~/.claude` to
   `~/.claude/snapshots/preuninstall-<UTC-timestamp>.tgz`. **If the snapshot fails it aborts and
   removes nothing.**
4. Unloads and deletes the launchd plist (macOS) — daemon first, so it cannot reinstall the files
   mid-removal.
5. Deletes the framework's own files and any framework directory that is now empty. A directory
   still holding your content is left alone.
6. **Surgically edits `settings.json`** rather than deleting it: strips hook bindings pointing at
   `.claude/hooks/` and the framework `statusLine`, leaving `settings.json.pre-uninstall.bak`
   beside it. Leaving those bindings would be worse than doing nothing — every event would try to
   execute a script that no longer exists. (Without `jq` this step is skipped with a warning, and
   you remove them by hand.)
7. Prints the restore command: `tar -xzf <snapshot> -C "$HOME"`.

### Deliberately left behind

| Left behind | Why |
|---|---|
| `~/.claude/CLAUDE.md` | Yours — the installer only ever created it, personalized with your name |
| `~/.claude/projects/`, `todos/`, `sessions/` | Your session history and manual notes |
| `~/.claude/compaction-snapshots/` | Automatic Git evidence. Delete it if you want it gone |
| Personal skills / agents / commands / rules | Never framework-owned; not in the enumeration |
| `~/.claude/snapshots/` | Your recovery path — delete it yourself once you're sure |
| `~/.claude/analytics/*.jsonl`, `claude-obs.db` | Your usage data; delete if you want it gone |
| The `claude-obs` alias in `~/.zshrc` / `~/.bashrc` | Editing your shell rc during removal is riskier than leaving three inert lines |
| An empty `~/.claude/output-styles/` directory | `--uninstall` removes the style file, but this directory is not in the empty-directory cleanup list |

To also clear the telemetry, snapshots and the shell alias, run this command. It leaves your manual
notes in `~/.claude/sessions/` alone.

```bash
rm -rf ~/.claude/analytics ~/.claude/snapshots ~/.claude/compaction-snapshots ~/.claude/output-styles
# then delete the "# Claude Code Observability" block from ~/.zshrc (or ~/.bashrc)
```

### Verify it is gone (macOS)

`--uninstall` already unloads and removes the daemon; this just confirms it.

```bash
launchctl list | grep claude-code-agents   # expect no output
ls ~/Library/LaunchAgents/com.claude-code-agents.framework-watchdog.plist  # expect: No such file
```

If either still shows up:

```bash
launchctl bootout gui/$(id -u)/com.claude-code-agents.framework-watchdog 2>/dev/null || true
rm -f ~/Library/LaunchAgents/com.claude-code-agents.framework-watchdog.plist
```

### Manual removal (if you cannot run the installer)

```bash
rm -rf ~/.claude/agents ~/.claude/commands ~/.claude/skills \
       ~/.claude/rules ~/.claude/lib ~/.claude/hooks ~/.claude/daemon \
       ~/.claude/output-styles ~/.claude/statusline.sh \
       ~/.claude/.framework-path ~/.claude/.framework-version ~/.claude/.watchdog-plist.sha
```

> **Careful:** unlike `--uninstall`, this removes those directories **wholesale** — including any
> personal skills, agents, commands or rules you keep alongside the framework's. Check first with
> `ls ~/.claude/skills ~/.claude/agents`, and move anything of yours out before running it.

Then edit `~/.claude/settings.json` by hand to remove the framework's `hooks` and `statusLine`
blocks, and unload the daemon as shown above.

## Support & Updates

- **Repository**: github.com/pfangueiro/claude-code-agents
- **Issues**: Report problems in GitHub Issues
- **Updates**: pull the source, then follow [Upgrading an existing installation](#upgrading-an-existing-installation)

---

*One install, user-global — the agents are available in every project on your machine.*
