# Worker pool planner (opt-in)

`scripts/worker_pool.py` in this skill is a foreground planning helper (Python 3.11+, standard
library only). It finds local Claude profile directories, asks the native CLI whether each
allowed profile is signed in, and assigns one ready wave of tasks across distinct
subscriptions. It never logs in, never changes billing or profile state, never executes or
retries a task, never runs on install or startup and never creates or writes its
configuration. Its output is a plan. Finding a directory, or a profile being signed in,
authorizes nothing.

Exit `0` prints JSON on stdout. Exit `2` prints one line `worker_pool: error: <code>` on
stderr and nothing on stdout. Errors are codes only and never carry a path, an OS message or
native CLI output.

## Two ways to choose profiles

| Mode | Reads | Probes | Order and cap |
|---|---|---|---|
| `--allow LABEL ...` | immediate `~/.claude` and `~/.claude-<label>` entries of home | only the allowed labels | `--allow` order, plan `max_parallel` |
| `--configured` | only `~/.config/sdlc/claude-pool.json` and the directories it lists | only the listed labels | file order, the lower of file and plan `max_parallel` |

The two flags are alternatives and are rejected together (`configured-excludes-allow`).
Omitting both is deliberate and never probes anything. `discover --probe` without either
fails with `probe-needs-allow` and `plan` without either fails with `plan-needs-allow`. No
label is ever allowed by default.
Plain `discover` with no flags still lists the home entries for a manual look and probes
nothing. `--configured` never enumerates home. It is accepted on `plan` and on
`discover --probe` only (`configured-needs-probe` otherwise).

Label `default` means `~/.claude`. Any other label `x` means `~/.claude-x`. Labels match
`[a-z0-9][a-z0-9_-]{0,31}`, which is also a valid controller policy profile id, and the
16-profile and 16-parallel limits match the controller policy.

## The private pool file

The file content is exactly these three keys and nothing else.

```json
{"version": 1, "profiles": ["primary", "work"], "max_parallel": 2}
```

- `version` is the integer `1`.
- `profiles` is the owner preference order, 1 to 16 unique labels. Earlier labels win ties.
- `max_parallel` is an integer from 1 to 16. It is a ceiling. A plan asking for more never
  raises it, and a plan asking for less keeps its lower value.
- No executable, path, account or credential belongs in the file. The native CLI path is
  always the explicit `--claude` argument.

The file must be a single-link regular file owned by you with mode within `0600`, reached
without any symlinked component, inside directories you own that are not group- or
world-writable. A missing file (`config-unavailable`), an unsafe one (`config-unsafe`), a
malformed one, a repeated or unknown key, a wrong type or a duplicate label
(`config-invalid`), or a listed label whose directory is not a real directory you own
(`configured-profile-unavailable`) stops the whole run before any probe. No part of a bad
file is ever used. These are private-file checks, not authentication or a sandbox. The same
OS user can still change the file.

Create it once by hand. This refuses to overwrite an existing file and leaves no wider
permission on anything it creates.

```sh
(
  umask 077
  mkdir -p "$HOME/.config/sdlc"
  set -C
  printf '%s\n' '{"version": 1, "profiles": ["primary", "work"], "max_parallel": 2}' \
    > "$HOME/.config/sdlc/claude-pool.json"
)
ls -ld "$HOME/.config" "$HOME/.config/sdlc"
ls -l "$HOME/.config/sdlc/claude-pool.json"
```

If the `printf` line reports that the file exists, edit the existing file deliberately
instead. If `ls -ld` shows a group- or world-writable directory, tighten it yourself before
use. The script will not.

## Commands

Use the absolute path of the native CLI, outside the project and every profile directory.

```sh
CLAUDE_BIN="$(command -v claude)"
POOL="<this skill directory>/scripts/worker_pool.py"

python3 "$POOL" discover
python3 "$POOL" discover --probe --claude "$CLAUDE_BIN" --allow primary --allow work
python3 "$POOL" discover --probe --configured --claude "$CLAUDE_BIN"
python3 "$POOL" plan wave.json --claude "$CLAUDE_BIN" --allow primary --allow work
python3 "$POOL" plan wave.json --claude "$CLAUDE_BIN" --configured
```

Each probe runs `<claude> auth status --json` with cwd `/`, stdin closed, stderr discarded,
a fixed timeout and an environment of exactly `HOME`, `PATH`, `CLAUDE_CONFIG_DIR` and
`USER`. `USER` is the login name of the current real user id from the OS account database.
The caller's own `USER`, any `LOGNAME` and every API key or token variable are dropped. On
macOS the native CLI reports a signed-in profile as logged out when `USER` is missing. An
answer counts only when its `configDirectory` resolves to the queried directory. Within
one organization, two profiles are aliases of one subscription when their nonblank account
ids match or their emails match after trimming and lowercasing. Aliasing is transitive, so
a profile that returns only an email joins the profile that returned the same email with an
account id. The native CLI always returns an organization and an email and often no account
id, which is enough. The same account or email in two organizations is two subscriptions.
When one group ends up with two different account ids it is ambiguous. Its profiles are
reported `identity_ambiguous`, are never eligible and are not counted, so a subscription is
never counted twice. Identity stays in memory and output names groups only as `s1`, `s2`
and so on.

## The wave file

The plan is validated completely before the pool file is read or any profile is probed.
It fails closed on `NaN` or `Infinity` (`plan-invalid-json`), on more than 128 tasks
(`too-many-tasks`), on a dependency chain longer than 32 tasks (`graph-too-deep`), on more
than 32 dependencies or 16 write scopes per task or a scope longer than 1024 characters,
on an `active_load` count above 16, on a `retry_at` beyond year 9999 and on a running,
attempted or completed task whose dependency is not completed (`invalid-flow`).

```json
{
  "max_parallel": 4,
  "tasks": [
    {"id": "schema", "status": "completed", "depends_on": [], "write_scope": ["db/schema.sql"]},
    {"id": "api", "status": "running", "profile": "primary", "depends_on": ["schema"], "write_scope": ["src/api"]},
    {"id": "ui", "status": "pending", "depends_on": ["schema"], "write_scope": ["src/ui"]},
    {"id": "docs", "status": "pending", "depends_on": [], "write_scope": ["docs/api.md"]},
    {"id": "load", "status": "attempted", "outcome": "rate_limited", "depends_on": [], "write_scope": ["bench"]},
    {"id": "release", "status": "pending", "depends_on": ["api", "ui"], "write_scope": ["CHANGELOG.md"]}
  ],
  "active_load": {},
  "blocked": [],
  "holds": {"work": {"availability": "available", "utilization": 0.4}},
  "readiness": {
    "work": {"tasks": ["ui"], "checked_at": 1800000000, "reference": "readiness run 7 on work",
             "observation": "session started and read README.md to completion",
             "method": "capability_check"}
  }
}
```

Replace `checked_at` with the epoch seconds of the actual check, for example from
`date +%s` right after it finished. A value older than 900 seconds or later than the
planning time does not count.

- `status` is `pending`, `running` (with `profile`), `completed` or `attempted` (with
  `outcome`). Attempted tasks are held and never rescheduled. Only a pending task may have
  unfinished dependencies.
- The caller must supply the tasks that are running and attempted in the current wave and
  any other local work in `active_load`. The planner keeps no state between runs and only
  counts what it is given.
- With the pool file above and a fresh `checked_at`, this wave assigns `ui` to `work`,
  keeps `docs` waiting for capacity because `api` already uses one of the two slots, keeps
  `release` waiting for its dependencies and holds `load`. Each `{"label": count}` entry in
  `active_load` takes another slot. Without the `readiness` entry `ui` is listed under
  `pending_readiness` instead and nothing is actionable.
- `write_scope` entries are relative paths. Tasks that could run together must not overlap.
  A scope overlaps an equal path and anything under it, compared one path component at a
  time after Unicode normalization and case folding. `src/Api` and `SRC/api/x.py` overlap,
  and so do a composed and a decomposed spelling of the same name, because a
  case-insensitive filesystem stores them as one path. This is a text comparison and no
  filesystem is read. Siblings such as `src/api` and `src/api2` stay separate, and tasks
  ordered by a dependency may share a scope.
- `holds` records observed availability per label. Unknown quota is reported as `unknown`,
  never as free.
- `retry_at` is the deadline of a `rate_limited` or `cooldown` hold in epoch seconds. The
  planner keeps it exactly as supplied, so planning again later never moves it. Once it has
  passed, the profile is offered for one probe (`probe_unknown`), never as observed
  available. A `rate_limited` hold without `retry_at` waits until the caller supplies newer
  state. A `cooldown` hold without `retry_at` has no known end, so it backs off 300 seconds
  from each run and keeps moving. Supply `retry_at` to give it a fixed end.
- Labels that share a subscription share one state. Their holds merge to the most
  restrictive one, whatever order they are listed in. An `auth_hold` or `permission_hold`
  wins, then the wait with the latest deadline (a wait without a deadline outlasts every
  dated one), then `unknown` or an elapsed wait, then `available`. An elapsed deadline on
  one label never cancels a wait that is still running on another. The reported
  `utilization` is the highest value any of those labels supplied, shown on every label of
  the subscription.
- Each profile row reports the subscription `availability` at planning time. An elapsed
  wait and a subscription without any hold report `unknown`. A subscription on
  `auth_hold`, `permission_hold` or a running `rate_limited` or `cooldown` wait is reported
  `eligible: false` with that state as its `reason`, unless `blocked` already applies.
  `quota` is `observed` only for a running `rate_limited` wait or a supplied
  `utilization`, otherwise `unknown`.
- A subscription whose `rate_limited` or `cooldown` deadline has passed is recovering. It
  gets exactly one task in the wave across all its labels, marked `"probe": true`, and none
  at all while the caller reports running work or `active_load` on any of its labels. Other
  tasks that would have gone there wait with `probe_pending`. Hold every further task for
  that subscription until the probe task finishes, then record its result as the new hold
  (for example `available`, or a new `rate_limited` with its `retry_at`) and plan again. A
  subscription without an elapsed deadline keeps ordinary distribution.
- A readiness check taken before the latest elapsed `retry_at` of the subscription, on any
  of its labels, was observed before or during the hold and says nothing about the recovered
  state. It does not count (`predates_hold`). The probe task stays in `pending_readiness`
  until a record with a `checked_at` at or after that deadline is supplied.
- `readiness` holds evidence per label from a real benign task run on that exact label, not
  on an alias. `tasks` lists the wave task ids the check covers, `checked_at` is its epoch
  time, `reference` points to the run record and `observation` states what completed. Both
  texts must be nonblank and are never echoed. `method` is `capability_check` (default) or
  `fallback` when a procedural fallback produced the result, and it is reported as given.
  Malformed evidence fails the plan with `invalid-readiness` before any probe.

The output lists `assignments` (task, profile, directory, reason, `probe`, and `readiness`
with its method and `checked_at`), `pending_readiness`, `waiting` (with a reason such as
`dependencies`, `capacity`, `probe_pending` or `no_eligible_profile`), `held`, `running`,
the per-profile report, the effective `max_parallel`, `scope` and `counts`. `execution` is
always `none`.

Only `assignments` are actionable. A task routed to a label without usable evidence is
listed in `pending_readiness` with the same fields, `next` set to `capability_check` and
`readiness` naming the gap (`missing`, `stale`, `future`, `predates_hold`, `wrong_task` or
`blank`). It still takes its slot and its probe turn, so a later plan never overfills the
wave. Every `pending_readiness` entry is provisional, whatever its gap. It keeps the slot
against `max_parallel`, its place in balancing and the single probe turn of its
subscription, and it is left out of the reported profile `load`. That `load` is projected
from running work, `active_load` and ready `assignments` only. It is a planning figure, and
the planner launches nothing.

## Running the wave

The coordinator runs each assignment in the foreground itself. The planner does not.

1. Plan once. For each `pending_readiness` entry run *Capability readiness* on its label.
   `auth status` reporting `loggedIn` is NOT readiness. It does not prove the session
   starts, that quota remains or that the profile can do the work. Start a real session on
   that profile and run one benign read-only task to completion.
2. Add the result to `readiness` for that label, bound to the task ids it covers, and plan
   again. A failed check is not evidence. Record it as a hold instead.
3. Check that every assignment names a task that is still pending with completed
   dependencies, and a directory the coordinator expects.
4. Launch the task in the foreground with `CLAUDE_CONFIG_DIR` set to the assigned directory,
   within the task's write scope and existing approvals. A probe task runs alone on its
   subscription until its result is recorded.
5. Record the outcome. Feed running and attempted tasks into the next wave file and plan
   again. Never relaunch an attempted task automatically.

A signed-in profile is not proof of remaining quota, of a separate subscription beyond the
reported grouping, or of permission to spend it. Review, merge and release gates are
unchanged.
