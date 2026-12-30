# Persistent delivery controller: operator guide

This guide describes the controller as its source in this tree implements it: the operator
CLI (`controller.py`), input boundary, ledger, request inbox, routing, shared process
lifecycle, native provider adapters, check runner, effects library and the engine
(`controller_engine.py` with `controller_engine_io.py`) that `run`, `recover` and
`cleanup-workspaces` load. It states what the code does. It does not report test, CI,
review or native-smoke outcomes, and it makes no claim about unattended operation,
throughput, uptime or agent quality.

The controller is an optional resource inside the existing `delivery` skill. It adds no
skill, command or agent: inventory is unchanged at 30 skills, 12 command templates and 13
agents (Codex: 55 bundles). Both installers export it with the rest of the skill.

## What it is and is not

It is a local, single-host, single-repository operator CLI. It carries one owner-approved
plan through implementation, checks, independent review, sequential integration and,
when separately authorized, publication. A durable SQLite ledger records every step. Its
loop is durable across restarts of the process, but it runs only while you start and keep
running that process.

It is **not**:

- A daemon, service or scheduler. Install, update, `setup` and loading the skill create no
  launchd/systemd unit, cron entry, background session or watcher. `run` works only in the
  foreground of the process you start, and `run --background` does not daemonize.
- An account manager. It never discovers accounts, logs in, checks or renews
  authentication, reads credentials, or changes native model settings, billing, account
  policy, permissions, approval, sandbox or trust. Models are inherited unless you opt a
  provider and role in (section 8). Only an opted-in launch reads provider settings files. It
  hashes them to match your evidence. For a Claude candidate with a fixed effort it also parses
  them, including model variables in their `env` entries, and uses the values to decide whether
  to refuse the launch (*Fixed or inherited effort* in section 8). The selection record keeps
  digests and reason codes, not those values. What the controller does do is choose
  which of your owner-allowlisted profiles launches each attempt, under the routing your saved
  policy approved (section 1, Accounts and profiles).
- A sandbox or signature system. Policy, plan and authority files are same-user owner
  declarations protected by private-file checks. They are not cryptographic signatures and
  not a boundary against code running as the same OS user or as root.
- A release or deployment tool. Release and deployment are not implemented.
- A remote or multi-machine executor. Running it on other hosts, virtual machines or remote
  workers is not implemented, and this guide documents none.

The opt-in framework integrity watchdog (`./install.sh --with-watchdog`) is a different
thing. It observes drift and keeps backups, and it never executes tasks. Its default-off
status, and that of analytics and notifications, is unchanged.

## Before the first run, prove the native permissions

The controller starts native sessions that cannot answer a permission prompt. A session that
is refused an edit ends the attempt, and its profile is held. Check these four things
separately, because none of them proves the next one.

| Question | What answers it | What it leaves open |
|---|---|---|
| Does the CLI have the flags the adapter uses? | `scripts/check-provider-interfaces.py` | Sign-in, permissions and behavior |
| Can a signed-in session read a file? | One authenticated session that completes a `Read` call | Whether it may edit |
| Can that session edit a file without a prompt? | The edit probe in [EDIT-PILOT.md](EDIT-PILOT.md), confirmed by the changed file | Every other path, tool, profile and role |
| May this plan run and commit? | Your policy and plan authority (sections 1 and 2) | Whether the native CLI allows the edit |

`scripts/edit-pilot.py prepare` builds the disposable pilot. Its probe starts a real session,
so it needs your explicit authorization. It belongs only in the linked worktree of the
disposable `calc.py` repository, while the controller is under STOP. A successful probe
authorizes no plan, commit or publication, and a plan authority grants no native permission.

If a run already reports `permission_hold`, go to *When a permission is denied* in section 4.

## Requirements

- POSIX host (macOS or Linux), Python 3.11 or newer, and native `git`. The effects library
  states Git 2.38 or newer. Automatic merge also needs a `gh` whose `pr merge --help`
  documents `--match-head-commit`.
- Native CLIs for each profile you configure. Their interfaces were checked at Claude Code
  2.1.323 and Codex 0.169.0. A newer version is reported, not assumed compatible.
  In a source checkout, `python3 scripts/check-provider-interfaces.py --claude <path>
  --codex <path>` compares the executables you name with those versions and with the flags
  the adapter uses. It starts no session.
- Your own working credentials, quota and project tools. The controller supplies none of
  them.

## Where it lives

| Install | Controller path |
|---|---|
| Claude, user-global | `~/.claude/skills/delivery/scripts/controller.py` |
| Codex, user-global | `~/.agents/skills/sdlc-delivery/scripts/controller.py` |

The runtime identity covers the controller files, `model_claude.py`, `model_policy.py`,
`model_routing.py`, the delivery `SKILL.md` with its `acceptance-by-task.md` and
`task-contract.md` references, the sibling `verified-handoff` (`sdlc-verified-handoff` for Codex)
`evidence.py`, and the edition. A state directory is bound to the runtime that created it. Keep
using that same copy. Running another copy shows a context HOLD. The runtime directory must be reached
without symlinks: if the path resolves through a symlink, the runtime is refused.

The examples below use `CTL` for whichever copy you chose:

```bash
CTL="$HOME/.claude/skills/delivery/scripts/controller.py"
python3 "$CTL" --help
```

## Outcomes

Every command ends with one line on stderr: `PASS` (exit 0), `FAIL` (exit 1) or
`INCOMPLETE` (exit 2). INCOMPLETE means a required step did not run, for example a lock
held by a running controller, unsettled owned work, a hold, or an engine file that is
missing or fails to load (`runtime_missing`, `runtime_unavailable`). Absent checks are not
zero. A native CLI exiting 0 is never acceptance by itself.

## 1. Minimal setup (once per repository)

Pick a state directory **outside** the repository and outside the installed skills tree.
Its parent must exist. The controller creates the state directory itself with mode 0700.
The recommended location below, under `~/.local/state`, satisfies every placement rule.

Before it takes the repository lock or writes any binding, lock, policy or ledger file,
`init` (and therefore `setup`) refuses a `--state` that:

- equals or lies inside the selected work tree, the Git common directory, any worktree Git
  registers, or the main work tree (`inside_repository`, FAIL)
- equals, lies inside, or is an ancestor of the installer-managed skills tree that holds the
  executing `delivery` (Codex: `sdlc-delivery`) bundle and its sibling skills
  (`inside_runtime`, FAIL). A broad installer update replaces that tree wholesale.

Some layouts cannot be proven. They end INCOMPLETE (exit 2) and also write nothing:

- `runtime_layout_unsupported`: the controller is not running from the `scripts/`
  directory of a known `delivery` or `sdlc-delivery` skill, so the managed tree is unknown.
- `repository_layout_unsupported`: the selected repository is a linked worktree and Git
  does not confirm its main work tree, for example a linked worktree of a repository whose
  Git directory is separated from its work tree. Select the main work tree instead. A
  separated Git directory selected at its original main work tree is supported.
- `repository_inventory`: the read-only Git layout or worktree inventory this boundary
  needs could not be obtained, parsed or established.

The boundary comes only from Git's own read-only answers and the runtime's own location.
The controller never reads or changes Git configuration for it, repairs anything, searches
the disk for a root, or migrates or resets state.

```bash
mkdir -p -m 700 "$HOME/.local/state/sdlc-controller"
python3 "$CTL" setup --repo /absolute/path/to/repo \
  --state "$HOME/.local/state/sdlc-controller/<repo-name>"
```

`setup` asks the policy questions once, prints the full policy as JSON with a summary, and
writes nothing unless you type `create`. Invalid answers are re-asked without being
echoed. It writes:

- in `--state`: the policy snapshot, the ledger and later the request inbox
  (directory 0700, files 0600)
- in the repository's **Git common directory** (not the work tree): a binding file
  (`sdlc-controller.binding`) and a lock file (`sdlc-controller.lock`). These give one
  controller authority per repository.

If `--state` already holds state, `setup` prints the recorded policy and changes nothing.
The same is true after any installer update: an update preserves the recorded policy,
asks no question and at most prints a note that setup is available. Setup never asks again
and never overwrites. To change policy, see section 6.

The non-interactive equivalent is `init --policy <file> --state <dir>`. The policy file must
be owner-only (0600), outside the repository, single-link and reached without symlinks,
under parent directories that are not group- or world-writable. On macOS, `/tmp` is a
symlink, so files under it are refused. Re-running `init` with the same policy verifies it.
A different policy is refused (`policy_changed`).

### Policy questions

| Field | Meaning |
|---|---|
| `profiles` (1-16) | Each one is `id`, `provider` (`claude`/`codex`), absolute `executable` outside the repo, `config_dir` and `roles` (`implement`, `review` or both). Every profile is explicitly owner-allowlisted. |
| `config_dir` | The account directory the native CLI uses. Blank means `$CLAUDE_CONFIG_DIR` or `~/.claude` (Codex: `$CODEX_HOME` or `~/.codex`), resolved once and frozen into the policy. Only its existence is checked. It must not be your home directory or inside the repo, and two profiles may not share one. |
| `auto_route` | Off: only the first owner-ordered profile allowed a role is considered, and a blocked pin is reported rather than replaced. On: for each attempt the router picks among the eligible profiles, with no per-task or per-profile question. |
| `max_parallel` (1-16) | Your global concurrency choice across all profiles, including local checks. |
| `review_reserve` | Slots kept for review (less than `max_parallel`; needs a review-capable profile). |
| `limits` | `max_attempts` (per task and role), `attempt_seconds`, `max_total_seconds` (per plan), `max_no_progress`. `max_cost_usd` must be `null`. |
| `allowed_checks` | Up to 64 check IDs, each an exact argv JSON array. |
| `instruction_paths` | Repository-relative instruction files whose **committed** bytes form the rules identity. |
| `effects` | Any of `commit`, `integrate` (local) and `push`, `pr`, `merge` (external). |
| `delivery` | `null` disables every external effect. Otherwise a frozen target: `remote`, credential-free `remote_url`, `github_repo`, `base_branch`, `branch_prefix` (ends in `/`), `required_checks`, `merge_method` (`merge`/`squash`). |
| `execution_enabled` | Default `n`. While false, the ledger refuses every claim. |
| `background_enabled` | Default `n`. A separate owner consent that `run --background` checks. It is stored as policy only; nothing is installed or started. |

**Monetary caps are not supported.** No cost is measured, and `max_cost_usd` accepts only
`null`. Attempts, wall-clock time and no-progress streaks bound the work. The ledger
docstring gives the per-lane dispatch bound: `max_attempts * (1 + L)`, where L is the
number of profiles allowed that role.

**Checks are literal.** `argv[0]` must be an absolute existing executable. Arguments are
literal strings with no shell parsing. Arguments that look like credentials are refused
(a heuristic only). The controller never guesses or discovers check commands. A task may
reference only declared check IDs.

**Uncommitted instruction files block identity.** If an `instruction_paths` file differs
from `HEAD`, setup, submit and run refuse (`dirty_instructions`). Commit the file first.

### Accounts and profiles

- One Claude account is enough. A single profile with `implement,review` works: every
  attempt is a **fresh native session**, so roles are sessions, not accounts. More than one
  concurrent session on the same profile is limited only by your `max_parallel`.
- More profiles are opt-in. You may configure up to 16 owner-authorized profiles. Extra
  profiles are never mandatory and never discovered: only the ones you listed exist for
  the controller.
- With `auto_route` on, the controller picks the profile for every attempt by itself.
  Each dispatch considers every listed profile allowed that role and launches a fresh
  native session on one that is usable now. A profile observed available comes first, and
  among those the one with the lowest active load. A profile whose availability is unknown
  or not yet observed is used only when no observed-available profile is usable, and that
  real bounded attempt is its probe. Held, rate-limited or cooling-down profiles are
  skipped until their evidence allows them again. Ready tasks can therefore run at once on
  different eligible profiles. Work still needs ready tasks whose dependencies are accepted
  and integrated, and it stays within `max_parallel`, the ledger's scope, resource and
  budget checks, and `review_reserve`, which keeps slots from implementation while checked
  work waits for review.
- Your saved policy and the plan authority are the approval for this routing. Choosing or
  changing the profile for a task asks no question and needs no further approval, and your
  existing authorizations stay valid.
- With `auto_route` off, each role is pinned to the first owner-ordered profile allowed
  it. When that profile is held, rate-limited or cooling down, the role waits and the
  block is reported. Another profile is never substituted.
- Routing uses actual native observations. For Claude, that is the `rate_limit_event`
  status and reset in the stream. Unknown availability is never treated as zero use or as
  available. The next real bounded task is the probe. Codex quota events have no verified
  shape and are not captured, so there is no quota parity between providers.
- A routing observation is recorded at the attempt's actual end: the validated `endedAt`
  of its finalized lifecycle record, kept separately from the time the engine harvested
  the result. Evidence order is that end time, never arrival order. Without a valid
  `endedAt` nothing is recorded (`lifecycle_end_unknown`) and no time is substituted, so a
  delayed result cannot pose as newer than an operator refresh.
- Profile IDs are aliases for directories you authorized. Separate profiles do not prove
  separate quota or independent accounts.
- An auth or permission failure holds that profile until you queue an explicit refresh:
  `refresh-profile --state <dir> --profile <id> --actor <name>`. A refresh does not log in
  or verify anything. It lets the next real task probe again.
- A refresh request carries whole seconds and replaces only a restriction that ended
  earlier. When the profile's recorded cooldown, quota limit or hold ended in the current
  second, the command waits once for the next second, about one second at most. If the clock
  is still not past that end, it exits INCOMPLETE and queues nothing. An outcome that ended
  after the refresh still wins. The command cannot see an outcome the controller has not
  recorded yet. If that outcome ended in the same second or later, the refresh is ignored as
  stale, so check `status` after the next run and queue another refresh if the restriction
  is still shown.
- An optional Codex review profile uses your existing Codex authentication. It is not
  another Claude account. Adding or removing a profile later is a policy change (section 6).

## 2. Statement of work and authority

Policy and approval are separate files. A **plan** (statement of work) says what to do. An
**authority** declaration approves exactly one plan digest and the effects it may use.

Plan fields (all required): `version` (1), `id`, `objective`, `input_revision`, exact
`base_sha`, and `tasks`. Each task has `id`, `objective`, `kind` (`feature`, `bugfix`,
`refactor`, `investigation`), `depends_on`, `write_scope` (repository-relative; a
directory entry ends in `/`; only `investigation` may be empty), `resources`, `checks`
(declared IDs) and `acceptance` (one or more criteria). Dependencies must exist and form no
cycle. Task IDs must be unique across every plan in the state. Tasks whose write scopes or
resources overlap are serialized.

This plan is an untested illustrative template. Replace every placeholder:

```json
{
  "version": 1,
  "id": "<plan-id>",
  "objective": "<what the whole plan must achieve>",
  "input_revision": "<issue, request or document revision>",
  "base_sha": "<full commit SHA>",
  "tasks": [
    {"id": "<task-a>", "objective": "<...>", "kind": "bugfix", "depends_on": [],
     "write_scope": ["src/<module>/"], "resources": [], "checks": ["<check-id>"],
     "acceptance": ["<observable criterion>"]},
    {"id": "<task-b>", "objective": "<...>", "kind": "feature", "depends_on": ["<task-a>"],
     "write_scope": ["tests/<module>/"], "resources": [], "checks": ["<check-id>"],
     "acceptance": ["<observable criterion>"]}
  ]
}
```

Print the canonical digest, then write the authority yourself:

```bash
python3 "$CTL" digest --plan /absolute/plan.json --policy /absolute/private/policy.json
```

The authority file is also an untested template. It must be 0600, outside the repository,
and pass the same private-file checks as the policy:

```json
{"version": 1, "plan_digest": "<digest output>", "effects": ["commit", "integrate"],
 "authorizer": "<who approves>", "approved_at": "<UTC timestamp ending in Z>"}
```

- The controller never creates or auto-approves authority, and never takes approval from
  worker output.
- `effects` cannot widen the policy effects. External effects need a policy `delivery`
  target.
- `approved_at` may not be more than 5 minutes in the future.
- A changed plan needs a new plan ID. A known ID with different content is refused.

**Material-decision agreement.** Before `submit`, and before a `readmit` that carries a
material change, you (the human operator) make sure Codex and an actual Claude execution
have both explicitly agreed on each material decision in the plan, as the delivery skill's
*Material-decision agreement* describes. The controller does not check this: the plan and
authority have no agreement field, and an accepted `submit` says nothing about agreement.
Agreement is not authority either; the authority file still approves the effects.

## 3. Submit, run and status

```bash
python3 "$CTL" submit --state <dir> --plan /absolute/plan.json --authority /absolute/private/authority.json
python3 "$CTL" run --state <dir>              # foreground; Ctrl-C requests STOP
python3 "$CTL" run --state <dir> --once       # one pass
python3 "$CTL" status --state <dir> [--json]  # read-only
```

What `run` does:

- It takes the repository lease (the lock in the Git common directory). If another
  controller holds it, it prints `another controller holds this repository; nothing ran`
  and ends INCOMPLETE.
- Before dispatching anything, it settles every unresolved attempt, effect and controller
  query left by an earlier run (section 4). A released native session that is still alive
  is re-attached; other live owned processes are stopped and settled.
- It then loops: consume pending requests, advance admitted plans, and wait
  `--poll-seconds` (default 5, range 0.5-3600) when idle. `--once` returns after a pass in
  which nothing is running and nothing changed.
- Its outcome is PASS only when every current admitted plan passed every gate, including
  the whole-candidate review and any requested publication stage. FAIL means a recorded
  failing check or review, or an exhausted attempt budget. Everything else (STOP, a hold,
  waiting, nothing admitted) is INCOMPLETE.
- If the runtime or rules identity changes while it runs, nothing new starts, running work
  settles, and it ends INCOMPLETE until a reconcile (section 5).

- `submit` and `refresh-profile` validate their input and **queue** one immutable private
  request. They take no lock, so they work while a controller runs. A request is pending
  until a controller that holds the repository lease admits it through the ledger.
  Requests stay pending under STOP.
- The states are distinct and reported separately: **queued, admitted** (recorded, not
  started), **executed** (a native attempt or check ran), **verified** (a v1 check receipt
  and a fresh independent review at the exact result SHA), **integrated, published,
  merged**.
- `run --background` is still this foreground process. The flag only asserts that the
  policy has `background_enabled`. Supervising it, for example from a terminal multiplexer
  you start yourself, is your own explicit choice. Nothing in this framework sets that up.
- `status` shows control and fence, the context epoch with any HOLD, runtime/rules identity
  match, profiles, stale plans, task and request counts, unresolved attempts (including
  `unknown`), unresolved effects, workspaces not removed, charged seconds and the last
  recorded availability of each profile. Monetary cost is shown as not measured. An active
  permission hold is explained in the text output of both `status` and `run` (section 4).
  The fields of `status --json` are unchanged.

### Run without repeating native sessions

`max_attempts` counts failures of the work itself. A lost session, a timeout, a quota limit
or a refused permission is excused, so even `max_attempts` 1 can start a second session. Use
this command when each session needs your own decision.

```bash
python3 "$CTL" run --state <dir> --once --no-native-retries
```

- Each task gets at most one implementation session and one review session. If the ledger
  already has an attempt for that task and role, no new one starts. Every attempt counts,
  including one from an earlier run, profile or context and one that failed to launch.
- The count is per task and role. It is not per provider or per plan. The whole candidate has
  its own review, so a plan with one task can still start three sessions.
- The run names the task, the role and the number of recorded attempts. It ends FAIL when the
  task has a recorded failure of the work and INCOMPLETE otherwise. Finished work, commits
  and check results are kept.
- Checks and reviews stay required, and an interrupted check may run again. A session that is
  still alive from an earlier run is re-attached. If it ends without a recorded commit or
  review, it counts as lost and its task is held.
- The switch applies to this one command and is not saved. Supply it every time, because a
  later `run` without it may retry. Without it, `run` behaves as before.
- It needs `--once` and refuses `--background`. It is never passed to a native CLI. Sessions
  started outside the controller, such as an edit probe, are not counted.

### How work flows

- The original checkout is never a worker workspace. Each task runs in a controller-owned
  linked worktree under `--state`, on a branch the controller creates. A dependent task's
  base includes its accepted dependencies.
- A fresh linked worktree holds committed files only. Ignored or untracked files, such as
  local secrets, `.env` or local settings, are not copied. Native project trust,
  permissions and settings for that path come from the native CLI's own rules and can differ
  from your main checkout. A missing or denied prerequisite ends the attempt as an
  availability hold or INCOMPLETE. The controller never adds a bypass flag. It never passes
  permission, approval, sandbox, resume or trust flags. It passes model and effort flags only
  for a provider and role you opted in (section 8).
- Overrides a worktree would silently lose block execution. If the repository has an
  untracked `CLAUDE.local.md`, `.claude/settings.local.json` or `AGENTS.override.md`, or a
  directory above the repository (and not above the state's worktrees) holds `CLAUDE.md`,
  `CLAUDE.local.md`, `AGENTS.md` or `AGENTS.override.md`, every plan is held INCOMPLETE
  (`native_override_unsupported`). No weaker defaults are substituted.
- A candidate's policy changes are review material, never acceptance authority. Before any
  implement or review claim, and again after a reviewer's terminal event and before its
  review is recorded, the engine compares the session worktree with the trusted committed
  policy of the frozen context: the original repository HEAD, whose configured
  `instruction_paths` must still match the frozen rules digest. It compares every configured
  instruction path, every `AGENTS*.md` and `CLAUDE*.md` at any depth, everything under a
  `.claude`, `.codex` or `.agents` directory, `.mcp.json` and every symlink, as identical
  Git tree entries. Added, deleted and changed entries count, as do modified, untracked and
  ignored policy paths, including ignored ones created during a review.
- A difference holds the plan INCOMPLETE with an attended Codex handoff:
  `base_policy_changed` at the execution base, `review_policy_changed` at the result under
  review, or `review_policy_changed_after_review` when it appears during the review turn.
  In the last case that review attempt closes as an execution failure and its verdict is
  not recorded. Results, commits, checks and history are kept.
- Automated tasks that edit policy files are therefore intentionally unsupported. They need
  a separately attended review against the trusted base, or a new approved context. The
  controller imports no approval and never adopts a changed policy by itself. Tasks that
  change ordinary source and leave policy unchanged stay eligible.
- This comparison detects policy changes. It does not prevent every filesystem write and
  is not sandbox isolation. Native user or global configuration, ancestor files and
  submodule contents are outside it.
- The worker leaves its changes uncommitted. The controller checks the branch, HEAD and
  `write_scope`, then commits through its `task.commit` effect. Changes outside the scope
  hold the task for the owner (`scope_violation`).
- An `investigation` task that changes nothing succeeds with its execution base as the
  result. Integration then observes that result as already contained in the checkpoint and
  records a confirmed, journalled `integrate` effect without running a command or creating
  an empty commit. Its contribution is recorded like any other, and the whole candidate
  still needs fresh union checks and a fresh whole-result review.
- A task whose earlier result was not accepted is rebound at the current checkpoint. Its
  old worktree and commit are kept; unexpected changes in that worktree hold the task.
- Declared checks run as owned local processes and are recorded as `verified-handoff` v1
  receipts bound to the exact SHA. A finished process is not a verdict.
- Accepted tasks integrate **sequentially** into one plan-owned private integration
  worktree per context epoch, using a normal `git merge --ff-only` or `--no-ff` with hooks
  running. A stopped merge is preserved for you to resolve. Reset, clean, stash and
  checkout of your work are never used.
- After every accepted task is integrated, a derived whole candidate is recorded. It needs
  its own run of the union of all declared checks and a fresh review of plan
  origin..result. Task reviews never approve the combined tree.
- An earlier `integrate` or candidate effect is reused only when it belongs to the current
  plan workspace and checkpoint. Anything else is never adopted: foreign or drifted state
  is held.

## 4. Pause, STOP and recovery

```bash
python3 "$CTL" pause  --state <dir>   # block new claims (refused while stopped)
python3 "$CTL" stop   --state <dir>   # durable STOP: blocks claims, releases and effects
python3 "$CTL" resume --state <dir>   # explicit owner action; the only way to clear STOP
python3 "$CTL" recover --state <dir>  # settle positively owned work only
```

- The first SIGINT, SIGTERM or SIGHUP to `run` records a durable STOP. A second signal
  exits immediately.
- On STOP, `run` asks its owned work to stop, waits for it to settle and ends INCOMPLETE.
  Nothing is rolled back, and nothing new starts until an explicit `resume`.
- STOP also reaches an effect that is running synchronously. While an effect command
  settles, the engine polls the durable control about every quarter second, so a STOP
  written by another CLI process cancels it within that interval plus the helper's bounded
  drain. An unreadable control or an identity change also cancels it (fail closed). An
  interrupted mutation settles `unknown` and is never replayed.
- A control change clears no unresolved attempt or effect. The command prints what is still
  held.
- `recover` works under a context HOLD. It stops live owned processes (it does not
  re-attach them), settles what it can, and ends PASS only when no owned attempt, effect or
  query remains unresolved; otherwise INCOMPLETE. It never executes tasks, admits
  requests, clears STOP, reconciles or removes a workspace.

What recovery records:

- Every effect journals its intent with a random token naming a private evidence root
  that is created before the intent is recorded. If that root is missing, the token is
  missing or invalid, the root is unsafe, unreadable or empty, holds anything other than
  the effect's own call directories, or a call directory lacks its first record, the
  effect is held `unknown`. Lost evidence is never read as "nothing ran", never observed as
  a fresh start and never retried.
- For a remote effect whose provider reads can lag (`pr.create`, `pr.merge`), or an
  external mutation that may already have run, absence proves nothing: only a fresh
  positive observation resolves it.
- An attempt whose process cannot be finalized stays `unknown` and is never blindly
  retried. An implementation attempt whose `task.commit` is still unresolved stays open
  until that commit is observed; it is never re-implemented.
- Effects are at-least-once attempts with observation-based deduplication, not
  exactly-once. Cleanup acts only on processes, commands and effects the controller can
  prove it owns.
- New process evidence (raw exit `process-exit/v2`, lifecycle record
  `process-lifecycle/v4`) keeps the historical count of descendants observed leaving the
  process group separate from a typed settlement proof for each of them. Escaped
  descendants, for example MCP server children, that were demonstrably observed as settled
  can pass. A live or unknown escapee, an incomplete group observation, or an escape history
  that overflowed its cap does not.
- Every other gate still applies: the raw proof, identity counts, binding of the settlement
  to the raw exit's escape history, and the terminal-event, exit, log, empty-group and
  review gates. Earlier records keep their meaning (a v3 record with any escape fails) and
  are not relabelled. The `verified-handoff` v1 receipt schema is unchanged.
- An attempt with a live or unknown escapee keeps its scope and capacity and is held for
  your reconciliation. It is never retried automatically, and nothing outside its process
  group is signalled. Settlement covers only processes the supervisor observed by polling:
  there is no OS process containment guarantee.

### When a permission is denied

`status` and `run` print a block for each profile with an active `permission_hold`. It names
the waiting tasks, the denied attempt and its role, what that role needs, and the attempt
counts.

- The hold is active when the latest admitted observation of a configured profile says so. An
  older denial is listed as history, and a hold of a profile that your policy no longer lists
  is called stale.
- A denied tool is named only when the attempt log still matches its recorded hash and the
  denial event names the tool. Otherwise the tool is reported as unknown. Tools that completed
  a call are listed for that attempt only. No log text, file content or tool input is printed.
- `auth_hold` is a sign-in problem and `rate_limited` is a quota limit. `unknown` and
  `not observed` prove neither access nor denial.
- A denied attempt does not count toward `max_attempts`. It does count toward the launch limit
  of its role, and its time counts toward `max_total_seconds`.
- A denied attempt earns no check result and no review approval.

Recover in this order.

1. Run `stop`, then read the `status` text.
2. Decide in your own native settings which scoped permission the role may have. The
   controller never changes them.
3. Verify it for the same profile and role. For edits, follow [EDIT-PILOT.md](EDIT-PILOT.md).
4. As the owner, queue `refresh-profile`, then `resume` and `run`. The refresh grants no
   permission. The next real attempt tests it again, so a refresh before step 3 can spend
   another launch on the same denial.

### Removing managed worktrees

```bash
python3 "$CTL" stop --state <dir>
python3 "$CTL" cleanup-workspaces --state <dir> --plan-id <id> --actor <name>
```

`cleanup-workspaces` is the only command that removes a worktree. `recover`, STOP, idle
polling and every other path never do.

- It needs a durable STOP (otherwise FAIL `control_required`, nothing removed) and one
  explicit plan ID. It works under a context HOLD and never clears STOP, resumes or
  reconciles. If STOP is cleared while it runs, it stops with INCOMPLETE.
- It first settles owned work, then refuses while any attempt or effect of that plan is
  unsettled.
- It selects only worktrees whose creation the ledger journal confirmed for that plan, with
  the branch, path, common directory and expected HEAD the journal records (the creation,
  the last confirmed `task.commit`, or the recorded integration checkpoint), never the
  current HEAD. Each removal is its own journalled, strict `worktree.remove` effect.
- A worktree is retained, with a named reason, when it is dirty, has untracked or ignored
  content, holds a controller review-evidence bundle, is foreign-owned, symlinked or
  unreadable, has a moved HEAD or unknown ref, or its journal does not match. Nothing is
  forced, cleaned, reset or rebased.
- Branches, commits, raw logs, receipts and ledger history are always kept.
- It ends PASS only when every selected worktree of the plan is confirmed removed;
  otherwise INCOMPLETE with the retained paths.
- Removing a plan's integration worktree is final for that plan in that context epoch.
  Do not run it on an unfinished plan of the current context and expect `resume` to
  continue it: that plan can continue only after a later reconcile records a new context
  (an unchanged policy and identity append none) and you readmit it.

## 5. Updates

Ordinary source updates are `./install.sh --update`, `scripts/install-delivery.py` and
`./install-codex.sh --user`. They replace the skill files, including the controller
scripts. They never touch a `--state` placed as section 1 requires, the Git-directory
binding, your private policy or authority files, history or STOP. They ask no policy
questions, discover or enable no accounts, and install no service or schedule. A completed
`./install.sh --update` prints a short informational note about the controller; a run that
backs off because another install holds the lock prints none.

An update neither moves nor re-checks existing state. A state directory created by an
earlier prototype in a location that `init` now refuses stays where it is, and one inside
the skills tree can be replaced along with that tree. Back such a directory up and review
it yourself before touching it; there is no automatic relocation, migration or reset. This
guide does not promise that an arbitrary state path survives an installer replacement.

If the update changed the runtime bytes, or you changed committed instruction files or
the policy, the recorded context no longer matches. `status` shows `HOLD`, and `submit`,
`run` and `readmit` refuse (`identity_changed`). Only `recover`, `cleanup-workspaces` and
read-only commands work until you reconcile.

Preferred sequence for an update or policy change with an unfinished plan:

```bash
python3 "$CTL" stop --state <dir>
python3 "$CTL" recover --state <dir>                        # settle live owned attempts and effects
# install the update now, or prepare the new policy file (section 6)
python3 "$CTL" reconcile --state <dir> --actor <name>       # or add --policy /absolute/new-policy.json
python3 "$CTL" cleanup-workspaces --state <dir> --plan-id <id> --actor <name>
python3 "$CTL" digest --plan /absolute/plan.json --policy /absolute/private/policy.json
# write a NEW authority for that unchanged digest, approved after the reconcile
python3 "$CTL" readmit --state <dir> --plan-id <id> --authority /absolute/private/new-authority.json --actor <name>
python3 "$CTL" resume --state <dir>
python3 "$CTL" run --state <dir>
```

- `reconcile` needs STOP and no unresolved attempts or effects. It appends a new context
  epoch, keeps STOP and all earlier history, and makes every earlier plan stale. An
  unchanged policy and identity append nothing.
- `readmit` holds (`held: attempts N, effects N, workspaces N`, INCOMPLETE) while the plan
  has unsettled attempts or effects or any controller-created worktree without a confirmed
  removal. That is why the scoped cleanup comes first. A retained worktree keeps the hold
  until you resolve its named reason yourself; never delete worktrees or edit the ledger
  to work around it.
- Readmission needs a **new** authority for the unchanged plan digest, approved no earlier
  than the new epoch (`authority_stale` otherwise). A changed scope or objective needs a
  new plan ID.
- After readmission, every unpublished task loses its binding and acceptance; counters,
  results, receipts, effects and history are kept. Checks and a fresh review must be earned
  again in the new context, and an unpublished candidate of the earlier context is
  superseded.
- A task whose result was preserved (implemented or checked) is rebound at its **original**
  execution base and dependencies, never at a newer checkpoint, and only when Git proves
  that base still exists and contains the plan origin and every dependency result, every
  dependency is accepted and integrated with exactly that result, and the journal proves
  the result is the single-parent `task.commit` of that binding inside `write_scope` (or
  the base itself for a no-change investigation). A new worktree is created at that exact
  result, and its checks and a fresh review rerun. Nothing is re-implemented, rebased,
  cherry-picked or reset. If the proof fails, the task is held with a named reason
  (`preserved_result_unproven`, `preserved_result_dependency_changed`,
  `preserved_result_base_missing`, `preserved_result_base_unproven`).
- `resume` is a separate explicit owner action; neither `reconcile` nor `readmit` clears
  STOP.

## 6. Changing policy

1. Copy your policy to a **new** private file (0600, outside the repository) and edit the
   copy.
2. Follow the section 5 sequence, passing `reconcile --policy /absolute/new-policy.json`.

Never edit the policy snapshots, `ledger.sqlite3` or request files inside `--state`, and
never edit the binding in the Git directory. Re-running `setup` does not change policy.

The current ledger schema is the only supported one. State written by an earlier
pre-release ledger schema is refused (`unsupported_schema`). There is no migration or reset
path, and none is documented here. Keep such a directory as evidence.

## 7. Publication and merge

Automatic external publication (`push`, `pr`, `merge`) needs all of the following:

- the effect allowed in policy **and** in the plan authority, against the frozen
  `delivery` target. Branches must sit inside `branch_prefix`, and a worker-supplied remote,
  repository or base that differs is refused.
- a current, accepted, **integrated whole candidate**
- an approving review of that frozen candidate by an **owner-configured Codex profile**,
  from a released, successful attempt in the current context. This is an actual Codex
  decision, not a Python check, and no local check substitutes for it. One fresh Codex
  whole-candidate review can also serve as the independent review. A Claude review never
  substitutes. The ledger records which configured profile reviewed and cannot prove that
  a native Codex ran.

Without a configured, eligible Codex profile, local acceptance and integration still work
and are kept. Publication ends INCOMPLETE (`codex_review_required` or another named
block), and the controller writes an attended handoff record in the state's `handoffs`
directory. No cross-provider review is faked. This executor does not support role
overrides.

`merge` is conservative:

- It needs non-empty `required_checks` passing at the exact head, plus fresh reads of the
  base and head.
- It also needs readable **classic** branch protection with strict status checks and
  enforced admins, and the merge queue proven off.
- Ruleset-only governance, a merge queue, or unreadable or loose protection holds as
  INCOMPLETE without mutating anything.
- There is no `--admin`, `--auto`, rebase, force or hook skip. After the merge, the merged
  commit's parents and tree are verified.
- GitHub has no compare-and-swap on the base. A foreign push or a governance change inside
  that window shows up as an identity mismatch and is not rolled back. Upstream governance
  is assumed to stay stable.

Merge, release and deployment remain separately authorized states. The controller
implements neither release nor deployment.

## 8. Owner-approved models (optional)

By default every session inherits the model and effort of its native configuration. You can
approve an exact model for one provider and role instead. This uses the version 2 model policy,
which is separate from the controller policy. The skill's `references/model-policy.md` explains
how to evaluate, approve and activate a candidate.

### Which launches are affected

| Your `~/.config/sdlc/model-policy.json` | What the controller does |
|---|---|
| Missing, valid but inactive, or a valid version 1 file | Inherits for every role |
| Active version 2, pair not in `controller.enforce` | Inherits for that pair |
| Active version 2, pair in `controller.enforce` | Launches that pair only with an approved selection |
| Malformed, unreadable or not private, in either version | Holds every native launch (`policy-invalid`), also for pairs you never listed |
| Active version 2 for another machine, user or host name | Holds every native launch (`policy-host-mismatch`) |

A profile `config_dir` that equals or contains your home directory also holds its launches
(`home-unsafe`). Checks and integration start no model session and are not affected.

Each `controller.enforce` entry names one provider (`claude` or `codex`) and one role
(`implement` or `review`). It covers every profile of that pair, and the whole-candidate review
counts as `review`. A `risk` of `null` means `critical`. The file needs a route for that provider,
role and risk class. An attended approval alone never reaches the controller.

### Prepare and run

Record the evidence once for the repository checkout your controller policy names. You can do this
before the controller creates any worktree. A launch without matching evidence is refused. That
refusal starts no session and uses no attempt.

1. Check that the client help lists the needed options. This starts no session.

   ```bash
   python3 scripts/check-provider-interfaces.py --claude /absolute/path/to/claude --model-flags
   ```

   The model options were checked in help text at Claude Code 2.1.355 and Codex 0.180.0. A PASS
   does not show that a session accepts, applies or serves a model. Only a live run that you
   authorize can test that, and this guide records none.
2. Activate the policy with the `controller.enforce` entry.
3. Compute the digests for the repository checkout. Use the same user, `HOME` and model environment
   variables as the run, and copy `id`, `config_dir` and `executable` exactly from the controller
   policy.

   ```bash
   CHECK="$(dirname "$CTL")/model_check.py"
   python3 "$CHECK" scope --provider claude --profile-id <profile-id> \
     --config-dir <config_dir> --cli <executable> --cwd <repository checkout> --json
   ```

4. Check the client version, model, sign-in and billing yourself. Then write the evidence file
   `~/.config/sdlc/model-evidence/PROVIDER.PROFILE_ID.json` with mode 0600, in a folder that only
   you can write. Its format is in `references/model-policy.md`, with `surface` set to
   `delivery-controller`. For a fixed effort, first check that the client would send that level.
   Use the environment of the run.

   ```bash
   python3 "$CHECK" check --provider claude --surface delivery-controller --role <implement|review> \
     --model <exact model> --effort <level> --config-dir <config_dir> --cwd <repository checkout>
   ```

   Repeat this check before you launch. See *Fixed or inherited effort* below.
5. Submit the plan as in section 3 and run one pass. The output names the selected model, effort
   and proof.

   ```bash
   python3 "$CTL" run --state <dir> --once
   ```

6. If the launch is refused, read the `model_selection_refused` message. It names the task, the
   profile, the worktree, the reasons and where evidence is read. Correct the reason and run again.

**One evidence file can serve every worktree of one profile.** Repository evidence covers a managed
worktree of the same repository while its workspace model settings match the checkout byte for byte.
For Claude these are `.claude/settings.json` and `.claude/settings.local.json`. For Codex it is
`.codex/config.toml`. A file that is missing on both sides matches. A file on one side only, a
symlink or an unreadable file does not. Parallel tasks, a readmitted task and the whole-candidate
review can then share the evidence while it stays fresh.

If only the settings differ, the refusal names `evidence-scope-mismatch`. First look for an
unintended change, such as an uncommitted edit in the checkout. For an intended difference, repeat
step 3 with the worktree from the message as `--cwd`. A profile has only one evidence file, so exact
worktree evidence replaces the repository evidence and covers that worktree alone. Launches of that
pair in other worktrees on the same profile are refused until matching evidence is back.

The controller chooses the profile first and never tries another one after a refusal. With
`auto_route` on, every profile that could be chosen needs its own evidence.

### Request and served proof

| `proof` | Can be used for | What PASS claims |
|---|---|---|
| `served` | Claude with `effort` set to `null` | The verified stream named only the approved model as author |
| `request` | Claude or Codex, with or without an effort | The approved model and effort were requested and nothing observed contradicts that |

No native stream reports the effort, and a Codex stream names no served model. A `served`
candidate that needs either is refused before launch. An alias is refused with
`model-id-not-concrete`, and an effort the adapter does not send as named is refused with
`model-effort-unsupported`. `provider-constraints-unavailable` means the installed adapter file
could not be read, so check the installation.

The controller adds only `--model` and, when an effort is approved, `--effort`. It checks the
selection again just before the session is released. After the session it checks the verified log
before it commits or records a review verdict. Another configured or served model, a reported
reroute, an unreadable log or an unsuccessful run is never accepted. The attempt directory keeps
`model-selection.json` and, once the model was judged, `model-verification.json`. `status --json`
shows the binding in the attempt's `launch` record.

### Fixed or inherited effort

A fixed effort adds `--effort`, but the client can still send another level. In Claude Code,
`CLAUDE_CODE_EFFORT_LEVEL` wins over the flag and `maxEffortLevel` lowers a higher request. With
Claude Code 2.1.355 and a local endpoint that rejected every request, `--effort high` was sent as
`xhigh` when that variable was `xhigh`, set in the process or in settings `env`. It was sent as
`low` when `maxEffortLevel` was `low`. No model answered. The framework's settings template seeds
the variable as `xhigh` on a fresh install.

Record `effort_control` as `per-invocation` only when your explicit level decides, and list in
`efforts` only levels that are sent unchanged. Otherwise record `unsupported`. The controller then
refuses a fixed effort even if you approved it, because another level was neither evaluated nor
covered by your cost review.

For a fixed Claude effort the controller also compares the approved level with the visible settings
and listed variables, even when your evidence matches. It does this at selection and again before
release, and it starts no client for it. The refusal names one of these reasons.

- `effort-overridden` means `CLAUDE_CODE_EFFORT_LEVEL` sets another level. A fresh install that
  seeds `xhigh` meets this refusal for every other approved level.
- `effort-capped` means `maxEffortLevel` is lower than the approved level.
- `effort-unresolved` means the visible configuration does not settle the level.
- `client-resolution-unavailable` means the comparison itself could not run.

*When local settings defeat an approval* in `references/model-policy.md` gives the owner action for
each. It also covers `model-overridden` and `model-unresolved`, which concern attended Claude agent
calls and never a controller launch. Passing this comparison does not show which level was served.
Managed settings are outside it.

An `effort` of `null` adds no flag and skips this comparison. The session inherits its level from
the environment, settings or model default, and the binding does not name that level. Review cost
for the level the profile really inherits.

Codex can adjust levels too. The controller does not accept `ultra` for Codex, because a local
check showed the client sending it as `xhigh`. An accepted level is still not proof of what is sent.

Do not change managed settings or loop on `run` to get past a refusal. Approve a candidate that
matches the profile, or let the owner of the setting decide. The full decision table is under
*Decide `effort_control`* in `references/model-policy.md`.

### When something changes

Evidence stops matching when the client file or path, profile, profile settings, repository path,
project settings, listed model variables, host name or user changes. It also expires at the age your
policy sets. Repeat steps 3 and 4, really check again and then run. Changing only the date or
digest defeats the purpose. A changed machine, user or host name also needs a new activation in the policy.

**A changed sign-in is not detected.** The controller reads no credential. `account`, `billing` and
`account_ref` are your own statement. After signing in elsewhere, confirm the account and billing,
review the cost for it, and record its label in both the approval and the evidence. Managed device
settings, endpoint settings and unlisted variables are also outside the digest.

A change to the model policy or its evidence is read at the next launch. It needs no `reconcile`
and does not judge a session that was already released.

### When a task is held

A hold keeps the outcome INCOMPLETE and lasts as long as that `run` process. A new run decides
again.

| Hold | What happened | What to do |
|---|---|---|
| `model_selection_refused` | No attempt was used | Correct the named reason, then run again |
| `model_selection_drift` | Policy or evidence changed before release. The session never started work. The closed attempt still counts as a launch and for `--no-native-retries` | Correct the reason, then run again |
| `model_identity_unverified` | The session ran, but its model was contradicted or not proven. Nothing from it was committed or accepted | Do not repeat it. Continue below |
| `model_attempt_unresolved` | An earlier released session was lost, stopped or not proven | Continue below |

**Opting in gives up the inherited retry.** If a released strict session ends through STOP, a crash,
a timeout, a quota limit or a sign-in failure, that role of the task normally cannot run again in
this plan. The same applies to a session that was re-attached and ended without a recorded commit,
even when it looks finished. Resuming, rerunning, renewing evidence or making the policy inactive
does not clear the last two holds. The earlier session may have used quota, changed files in its
worktree or acted outside it, and the controller undoes none of that.

1. Run `stop`, then `recover`. Read the message, the attempt's `model-verification.json` if it
   exists, and the worktree. Settle any outside effect yourself.
2. Correct the cause. If the model was rejected or replaced, approve another candidate.
3. Choose the exit that fits the controller context.

**The context has not changed.** This is the usual case. `reconcile` is then a no-op that records no
new context, and `readmit` refuses with `plan_current`. A change to the model policy or its evidence
does not count as a new context. Continue with a new plan.

1. Read `status` and note what the old plan has finished, what it can still run and what is held.
2. Write a **new plan** with a new plan ID, new task IDs and its own authority. Cover the held work
   and the unfinished tasks that depend on it. Accepted results of the old plan are not carried over.
3. Run `resume`, then `submit`, then `run`. A request submitted under STOP only waits.

**The old plan stays active.** The new plan does not replace or cancel it, and no command retires it.
After `resume`, `run` also continues every old task that is ready and not held. Do not copy those
unfinished tasks into the new plan, or the same work can run twice. The old plan stays unfinished,
so `run` cannot end PASS while it is current, even when the new plan has passed.

**The context really changed.** The runtime, the committed rules or the controller policy changed
for its own reason and left the plan stale. Use the section 5 sequence with `reconcile`,
`cleanup-workspaces`, a new authority and `readmit`, then `resume` and `run`. Every earlier plan
becomes stale, not only the held one. Cleanup keeps a worktree with uncommitted changes, and
`readmit` waits until you resolve it. Never change a setting only to get past a hold.

Either way the task gets a new worktree. It needs no new evidence while the repository evidence is
fresh and still matches.

STOP always wins. A strict selection never releases a session under STOP, and no model setting
clears it.

### Models and publication

An approved model grants no permission, commit, review approval or publication. A model hold on the
whole-candidate review leaves publication INCOMPLETE. An enforced Codex review can claim only that
the model was requested. All conditions of section 7 still apply.

### Update, older attempts and downgrade

- The runtime identity now includes `model_claude.py`, `model_policy.py` and `model_routing.py`.
  After this update an existing state shows HOLD until you follow section 5. The update changes no
  state, plan or policy, and `reconcile` enables no model choice.
- The listed Claude model variables now include `CLAUDE_CODE_SUBAGENT_MODEL_FORCE`. Claude evidence
  recorded before that change no longer matches (`evidence-scope-mismatch`), even when the variable
  is not set. Repeat steps 3 and 4 of *Prepare and run*.
- An inherited launch still writes the `provider-association/v2` record. A strict launch writes
  `provider-association/v3`, which adds the binding. This version reads and recovers both. An older
  attempt has no binding, so a policy you activate later does not judge it.
- An older controller cannot read a v3 record and ignores `controller.enforce`. Before a downgrade,
  run `stop` and `recover` with this version until no attempt is unresolved, and keep STOP while
  you replace the files. After the downgrade and `reconcile`, a version without this feature
  inherits for every launch and does not know the two holds for unproven sessions.
- To return to inherited models without a downgrade, remove the `controller.enforce` entry or set
  the policy to `"active": false`. Existing holds of the last two kinds stay.

## Verification for maintainers

The engine's black-box scenarios live in `tests/codex/test_controller_engine.py` and drive
only the operator CLI against disposable repositories, state and synthetic native
executables. The model opt-in scenarios are in `tests/codex/test_controller_model_policy.py` and
use synthetic models only. Before a controller change is published, maintainers run the repository
checks at the exact commit (`python3 -m unittest discover -s tests/codex -v`,
`python3 tests/codex/mutations.py`, `./validate.sh`, `bash tests/gap/run.sh`), an
independent review of that commit and, for runtime claims, a native smoke run with real
CLIs in a disposable repository. This guide records none of those outcomes; report only
checks that actually ran. [NATIVE-VALIDATION.md](NATIVE-VALIDATION.md) gives the steps for
such a local smoke run, with its approval, acceptance, recovery and cleanup.

## Limits

- Same-user private files give integrity against accidents, not authenticity or tamper
  resistance. The controller is not an OS sandbox. Declared checks and native CLIs execute
  project code with your permissions.
- There is no exactly-once delivery, no process containment guarantee, no network or shared
  SQLite, and no distributed or SLO guarantee. Agent quality, throughput and uptime have
  not been benchmarked.
- Cost: `max_cost_usd` is `null` only. Native cost and quota are recorded only where the
  native stream provides them.
- Retention: worktrees, branches, commits, raw logs, receipts, handoff records and ledger
  history are kept. Nothing is pruned automatically; the only removal is the explicit
  `cleanup-workspaces` of section 4.
- Results depend on available machines, credentials, quota and project tools.
- Scheduling is separate. The controller is not a session cron, a Desktop scheduled task
  or a cloud scheduled task (formerly routines). See the `scheduled-tasks` and
  `remote-triggers` skills and the official
  [scheduled tasks](https://code.claude.com/docs/en/scheduled-tasks) and
  [cloud scheduled tasks](https://code.claude.com/docs/en/routines) documentation. A cloud
  scheduled task in the default Anthropic-managed environment works on a fresh clone and
  cannot reach this machine's files or this controller state. A self-hosted environment
  reaches only what that environment provides, so discover it rather than assume.
