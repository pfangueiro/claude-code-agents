# Model checks and model policy

Model and effort are separate choices. By default every edition inherits both from the
native configuration (CLI settings, agent definitions and the session), and no selection is
claimed. The static model names in the agent definition files are compatible starting points,
not a calibrated optimum and not a capability ranking.

Two separate tools build on that default.

- **Check** needs no setup. It shows which model a run would request and what is unknown.
- **Policy** is an owner opt-in. It approves one exact model and effort for one kind of work,
  and later compares the finished run with that approval.

`scripts/model_check.py` is the entry point for both (Python 3.11+, standard library only). It
starts no model turn, reads no credentials and changes no setting. It cannot see or stop a run
that someone starts by hand. In a framework source checkout `./framework models` runs the same
commands.

| Command | Question it answers | Needs a policy |
|---|---|---|
| `check` | Which model would this run request, and does anything conflict? | no |
| `scope` | Which digests describe this machine, client, profile and project? | no |
| `status` | Is an owner policy present, and is it active? | no |
| `preview` | What would the policy approve, and why were candidates passed over? | yes |
| `select` | What is the plan to keep for this run? | yes |
| `verify` | Did the finished run match its plan? | yes |
| `preferences` | Which models and efforts did the owner order, as inactive data? | version 2 |

Every command except `select`, `verify` and `preferences` prints text, or JSON with `--json`.
Those three always print JSON. The exit code is `0` for READY, PLAN_READY, INHERIT, PASS or a
known scope, `1` for FAIL, `2` for a usage error and `3` for INCOMPLETE. `status` exits `0` for a
missing, inactive or active policy and `3` for an invalid one. An active policy for another
machine or user also counts as invalid.

New policies use version 2. Version 1 files keep working and are described in
*Version 1 reference (legacy)* below. The entry point reads the version and calls the right
helper.

## Check a run

```bash
CHECK="<this skill directory>/scripts/model_check.py"
python3 "$CHECK" check --surface codex-review
python3 "$CHECK" check --surface claude-cli --cwd /path/to/project --config-dir /path/to/profile
python3 "$CHECK" check --provider codex --probe --cli /absolute/path/to/codex
```

The surface is how the run really starts. The skill's *Model preflight* step lists the surfaces
and says when a result holds a dispatch. For native Codex review a configured `review_model`
takes priority over the main model, so check `codex-review` and not `codex-cli`.

- Without `--probe` only configuration files and environment settings are read. A result without
  a model catalog is normally INCOMPLETE with `catalog-unavailable`, which is not a failure.
- `--probe` with `--cli` starts that one client for metadata. Codex returns its configuration and
  catalog. Claude returns only its version.
- `--catalog FILE` supplies a catalog you already hold, as a private file. Catalog order,
  defaults and offered upgrades are provider data, never a ranking.

READY means the visible configuration and catalog agree. It approves nothing and does not show
account access or which model answers.

### Try it without touching your setup

This uses a disposable home. It starts no client and needs no sign-in.

```bash
DEMO="$(cd "$(mktemp -d)" && pwd -P)"
mkdir -p "$DEMO/.claude" "$DEMO/project"
printf '#!/bin/sh\nexit 0\n' > "$DEMO/client" && chmod 700 "$DEMO/client"
HOME="$DEMO" python3 "$CHECK" status                       # missing, exit 0
HOME="$DEMO" python3 "$CHECK" check --surface claude-cli \
    --config-dir "$DEMO/.claude" --cwd "$DEMO/project"     # INCOMPLETE, exit 3
HOME="$DEMO" python3 "$CHECK" scope --provider claude --profile-id demo \
    --config-dir "$DEMO/.claude" --cli "$DEMO/client" --cwd "$DEMO/project"   # digests, exit 0
```

Delete the folder afterwards. The demo stops here on purpose, because a policy needs a real
evaluation and a real approval.

## Set up a version 2 policy

The policy is one private file, `~/.config/sdlc/model-policy.json`. It must be a regular file
you own with mode `0600`, reached without a symlink, in a folder that others cannot write. There
is no flag or project file that replaces it. Installers and updates never create, edit or
activate it.

1. Copy `model-routing.example.json` from this folder to that path. It is inactive, so
   everything still inherits.
2. Add each exact model as a candidate with `"status": "candidate"`. It cannot be selected yet.
3. Evaluate it on tasks you judge representative of one role and risk class (verified-handoff
   `references/agent-evaluation.md`). This runs a provider and may cost money, so it needs your
   decision. Keep `result.json` and fill `evaluation` from it. Use its top-level `ended_at` as
   `evaluated_at`.
4. Review quality and cost yourself. Then set `"status": "approved"` and add `approval`.
5. Put the candidate ID in the route for its provider, role and risk class.
6. Run `scope --json` for the profile on this machine. Copy `components.machine_sha256` into
   `activation`, add your name and the time, and set `"active": true`.

Every step is an owner edit. Nothing promotes a candidate, follows an alias to a newer model or
activates the policy.

All JSON in this section is illustrative. Text in angle brackets must be replaced with your own
values, and digests must come from the commands or files they describe.

```json
{
  "version": 2,
  "active": true,
  "activation": {"machine_sha256": "<components.machine_sha256 from scope>", "by": "owner",
                 "at": "<UTC time>"},
  "evidence_max_age_seconds": 3600,
  "evaluation_max_age_seconds": 2592000,
  "candidates": {
    "claude-main": {
      "provider": "claude",
      "model": "<exact model identifier>",
      "effort": null,
      "proof": "served",
      "capabilities": ["code"],
      "status": "approved",
      "evaluation": {"path": "/absolute/path/to/result.json", "sha256": "<SHA-256 of that file>",
                     "suite": "<your suite label>", "role": "implement", "risk": "complex",
                     "effort": null, "evaluated_at": "<UTC time>"},
      "approval": {"by": "owner", "at": "<UTC time>", "cost_reviewed": true,
                   "account_ref": "acct-main"}
    }
  },
  "routes": {"claude": {"implement": {"complex": ["claude-main"]}}},
  "controller": {"enforce": []}
}
```

Schemas are closed, so an extra or missing key makes the file invalid. Times are UTC and end in
`Z`.

| Field | Meaning |
|---|---|
| `role` | `coordinate`, `implement`, `review` or `verify` |
| `risk` | `routine`, `complex` or `critical`. Only the exact class is used, never a lower one. |
| `capabilities` | Your own lowercase tags. A candidate that lacks a requested tag is refused. |
| `effort` | One level, or `null` to keep the native effort. The evaluation must name the same value. |
| `proof` | What a PASS must show. See *Verify the run*. |
| `evaluation` | One `agent-eval-result/v2` file with outcome PASS in which every trial observed this model. Role, risk class and effort must match the work. |
| `approval` | Must be later than the evaluation, with `cost_reviewed` true, for one `account_ref`. |
| `routes` | Candidate IDs in your order. The first fully eligible one is used. |
| `controller.enforce` | Separate controller opt-in. See *Persistent controller*. |

The suite, role and risk class are your statements about the evaluation. A file that contradicts
the suite, role, risk class, effort or model is refused, and a silent one is not confirmed. When
the file states a top-level `ended_at` or `evaluated_at`, it must be the same instant as the
`evaluated_at` in your policy. The policy value is UTC and ends in `Z`. The file may spell that
instant with another offset, but a date without an offset is refused.

## Record what this machine offers

Capability evidence is a private file (mode `0600`) for one provider, profile and surface on one
machine. You or a trusted host probe write it. A model's own statement is never evidence.

```json
{
  "version": 2,
  "provider": "claude",
  "profile_id": "work",
  "surface": "claude-cli",
  "observed_at": "<UTC time of the check>",
  "observed_by": "owner",
  "client_version": "<version the client printed>",
  "scope_sha256": "<scope_sha256 from scope>",
  "executable_sha256": "<components.executable_sha256 from scope>",
  "account_ref": "acct-main",
  "account": "owner-confirmed",
  "billing": "owner-confirmed",
  "model_control": "per-invocation",
  "effort_control": "per-invocation",
  "models": {
    "<exact model identifier>": {"available": true, "resolves_to": "<exact model identifier>",
                                 "efforts": null}
  }
}
```

- `scope` hashes the named client without running it. The digest also covers the host name,
  user, profile folder, provider settings, project folder and known model variables.
- `account_ref` is a label you invent, such as `acct-main`. Never use an email, account number or
  key. It must equal the label in the approval, because cost was reviewed for that account only.
- `account` and `billing` are your confirmation that you checked the sign-in and who pays. No
  credential is read, so **a changed sign-in is not detected**. After signing in elsewhere, write
  new evidence with that account's label. `unknown` always stops the plan.
- `model_control` is `per-invocation` only when an explicit request wins on this surface. Use
  `role-default` or `inherit-only` otherwise. Both stop the plan.
- Record `null` for anything you did not observe. A model hidden or missing in a catalog is
  unknown, not available. An alias that resolves to another identifier does not match.
- A Claude agent call takes a family alias rather than an exact identifier. When an exact model
  matters, use a surface that accepts one, such as `claude-cli`.

### Decide `effort_control`

A client that accepts `--effort` may still send another level. In Claude Code,
`CLAUDE_CODE_EFFORT_LEVEL` wins over the flag, whether it comes from the process or from `env` in
a settings file. `maxEffortLevel` lowers a higher request. The framework's settings template
seeds `CLAUDE_CODE_EFFORT_LEVEL` as `xhigh` on a fresh install, so check for it first.

Before you record evidence, and again before launch, check the exact profile, project, model and
effort in the same environment as the run.

```bash
python3 "$CHECK" check --provider claude --surface claude-cli --model "<exact model identifier>" \
    --effort high --cwd /path/to/project --config-dir /path/to/profile
```

| What you find | What to record |
|---|---|
| Your explicit level is sent unchanged | `per-invocation`, with only the levels you confirmed for that model in `efforts` |
| A cap lowers some levels | `per-invocation`, and leave the lowered levels out of `efforts` |
| `CLAUDE_CODE_EFFORT_LEVEL` is set | `unsupported`, even when it equals the approved level, because the flag does not decide |
| You cannot tell | `unsupported` for the control, or `null` for `efforts` |

`requested-effort-not-effective` or a different *Effort after client adjustment* means the level
would not be sent as approved. The check cannot see managed device settings or prove what is
sent. READY alone does not justify `per-invocation`.

- **A fixed effort** approves that one level. Another level was neither evaluated nor covered by
  your cost review. With `unsupported` control or an unlisted level the candidate is refused, even
  though you approved it.
- **`effort` set to `null`** sends no effort flag. The run inherits a level from its environment,
  settings or model default. It does not mean low, automatic or free of cost. Evaluate and review
  cost under the level the profile really inherits. The plan does not name or prove that level.
- **Codex** can adjust a level too. `ultra` was sent as `xhigh` in a local check, so the
  controller refuses it. A level the controller accepts still needs your evidence.

A refusal is a correct result. Do not change managed settings, relabel the evidence or retry
automatically to get past it. Approve a candidate that matches how the profile really runs, or
let the owner of the setting decide whether to change it. Then check again and renew the evidence.

### When local settings defeat an approval

Evidence is your statement, so version 2 selection also compares each Claude candidate with the
configuration it can see. It parses the profile, project and local settings files and the listed
model variables, including those in a settings `env` block. It starts no client, and the selection
record keeps reason codes rather than the values it read. The effort reasons apply to a fixed effort
on `claude-cli`, `claude-agent` and `delivery-controller`. The model reasons apply to `claude-agent`
only, also when the effort is `null`.

| Reason under `considered` | Meaning | What the owner can do |
|---|---|---|
| `effort-overridden` | `CLAUDE_CODE_EFFORT_LEVEL` sets another level | Have the owner of that variable remove it, or approve a candidate with `effort` set to `null` that was evaluated under the inherited level |
| `effort-capped` | `maxEffortLevel` is lower than the approved level | Evaluate and approve a level within the cap, or let the owner of the cap decide |
| `effort-unresolved` | The level is `auto`, `unset`, invalid or hidden by a blank entry, a settings file or its `env` block is unusable, the cap is unclear, or two layers disagree about any listed variable | Run `check` for the same profile and project, then repair the file or make the layers agree |
| `model-overridden` | `CLAUDE_CODE_SUBAGENT_MODEL_FORCE` makes agent calls use another model | Have its owner remove the force setting, or use `claude-cli` for the exact model |
| `model-unresolved` | A subagent model is forced, or the force flag is hidden, and the resulting model cannot be settled | Remove the force setting or make it explicit in one place, or use `claude-cli` |
| `client-resolution-unavailable` | `model_claude.py` could not be loaded or its lookup failed | Check the skill installation and the paths in the request |

A changed setting or variable also changes the scope digest, so run `scope` and renew the evidence
afterwards.

A visible level equal to the approved one passes this comparison. It does not change what you
record for `effort_control`, so *Decide `effort_control`* still applies.
Passing shows neither what the client supports nor what was served. Managed settings and launch flags are not visible here.

## Plan the run

The coordinator writes one private request (mode `0600`) per slice of work. Workers do not lower
its risk class or capabilities.

```json
{
  "version": 2,
  "task_id": "slice-3",
  "source": {"kind": "git-sha", "value": "<full commit SHA>"},
  "declared_by": "coordinator",
  "provider": "claude",
  "role": "implement",
  "risk": "complex",
  "mode": "enforce",
  "profile_id": "work",
  "surface": "claude-cli",
  "capabilities": ["code"],
  "scope": {"config_dir": "/path/to/profile", "executable": "/absolute/path/to/client",
            "cwd": "/path/to/project"}
}
```

Use the same three paths and profile name that you gave to `scope`. `source.kind` can also be
`sha256` for input outside Git. The surfaces are `claude-cli`, `claude-agent`, `codex-review`,
`codex-cli`, `codex-spawn` and `codex-fork`. A request file cannot name `delivery-controller`.

**Name the profile folder and start the run with it.** A new version 2 request needs a concrete
absolute `config_dir`. `null` is not accepted, because the plan could then describe one profile
while the run uses another. The profile name is only a label and selects nothing. Start a Claude run
with `CLAUDE_CONFIG_DIR` set to exactly that folder, and a Codex run with `CODEX_HOME` set to it.
Do this for the default folder too, and confirm the sign-in with the variable set. An agent call or
spawn runs in the profile of its parent session, so name the folder that session was started with.
The tool cannot see how you start the run. Version 1 requests have no `scope` and stay supported,
as do their retained records.

`mode` is `preview` to plan beside existing behavior, or `enforce` for a plan that will be
applied. Only an `enforce` record has a `binding` and can be verified. This is separate from the
`preview` command, which explains a request of either mode and keeps no record.

```bash
python3 "$CHECK" check --surface claude-cli --model "<exact model identifier>" \
    --cwd /path/to/project --config-dir /path/to/profile
python3 "$CHECK" preview --request request.json --capabilities capabilities.json
python3 "$CHECK" select  --request request.json --capabilities capabilities.json > selection.json
```

| Decision | What to do |
|---|---|
| PLAN_READY | Start the run with exactly `binding.model` and `binding.effort` through the client's own options, and with the profile folder from the request. Nothing was started for you. |
| INHERIT | The policy is missing or inactive. Use native settings and claim no selection. An invalid policy is INCOMPLETE instead. |
| INCOMPLETE | Not approved. Read the reasons and do not start it as a selected run. |

A later route entry may be chosen when an earlier one is not eligible. The record then says
`fallback: true` and lists why each earlier candidate was refused. The tool never tries another
provider, role, risk class, surface, profile or account.

## Verify the run

```bash
python3 "$CHECK" verify --selection selection.json --request request.json \
    --capabilities capabilities.json --stream provider-events.jsonl
```

Use `--stream` for the native JSONL log, or `--observation` for a file the host wrote from native
metadata. In version 2 the observation repeats `digests.selection_sha256` from the record. It is
not the hash of `selection.json`.

```json
{"version": 2, "selection_sha256": "<digests.selection_sha256>", "provider": "claude",
 "surface": "claude-cli", "observed_by": "<host tool name>",
 "requested_model": "<exact model identifier>", "requested_effort": null,
 "adjusted_effort": null, "observed_model": "<identifier the host saw, or null>",
 "observed_effort": null, "rerouted": false, "terminal": "success"}
```

| `proof` | PASS needs | PASS claims |
|---|---|---|
| `served` | The served model, plus the served effort when the candidate names one | `served` |
| `request` | A successful run that nothing observed contradicts | `requested` only |

A Claude stream names the served model but no effort. A Codex stream names neither. For those
cases `served` needs a host observation that really shows the missing value. Without one, choose
`request` and accept the smaller claim.

FAIL means an observation contradicts the plan, such as another model, a changed effort or a
reported reroute, or that the record was altered. INCOMPLETE means something is unknown or an
input changed. Verify before you update the client, settings, policy or evidence, because
`verify` recomputes the plan from the current files. A PASS is evidence about one run. Checks and
independent review of the work are separate.

## When something changes

| Reason shown | Meaning | Next step |
|---|---|---|
| `policy-invalid` | The file is malformed, shared or incomplete | Repair it. It is never treated as absent. |
| `policy-host-mismatch` | Activated for another machine, user or host name | Review it here, then activate it here |
| `client-executable-changed` | The client was updated or replaced | Check the new client, then renew the evidence |
| `evidence-scope-mismatch` | Settings, profile, project or model variables changed | Run `scope` again and renew the evidence |
| `evidence-stale` | Older than the policy allows | Observe again and write the new time |
| `evaluation-stale` | The evaluation is older than the policy allows | Evaluate again and approve again |
| `evaluation-date-contradicted` | `evaluated_at` is not the time stated in the result file | Use the real time from that file |
| `account-reference-mismatch` | Approved for another account label | Review cost for this account |
| `no-route` | Nothing is approved for this role and risk class | Approve a candidate for it |
| `no-eligible-candidate` | Every candidate was refused | Read the reasons under `considered`. See *When local settings defeat an approval* for the Claude settings reasons. |
| `review-model-override-conflict` | The Codex profile or project sets another `review_model` | Its owner aligns or removes that setting, then renew the evidence |
| `review-model-setting-unresolved` | The effective native review model could not be settled | Run `check --surface codex-review` for the same profile and project, correct the cause, then renew the evidence |
| `review-system-config-not-read` | System Codex configuration exists on this host | See *Native Codex review on a managed host* |

Renewing evidence means checking again. Changing only a time or digest defeats its purpose.

**Native Codex review on a managed host.** `preview` and `select` notice a system Codex
configuration file but do not read it. It could set another `review_model`, so a version 2
`codex-review` plan stays INCOMPLETE while the file is present. This command shows the effective
review model.

```bash
python3 "$CHECK" check --surface codex-review --probe --cli /absolute/path/to/codex \
    --config-dir /path/to/profile --cwd /path/to/project
```

The check does not release the hold. Take its result to the administrator of the host and report
the selection as INCOMPLETE. Do not remove or edit managed configuration to clear the hold. The
hold belongs to native Codex review only. The persistent controller does not start that command
and does not look for the system file.

Some layers stay unknown even when a plan is ready. Managed device settings, endpoint settings and
model variables outside the known list are not part of the scope digest. `check` names layers it
knows it could not see. A result without such a note does not show that no other layer exists.

**A model is retired or rejected.** First reconcile any effects of the failed run. Mark the model
`"available": false` in the evidence for that profile, so that only another approved candidate in
the same route can be chosen. Set a candidate to `revoked` when you no longer want it anywhere.
Evaluate and approve a replacement like any other candidate. A retirement notice or a rejection
on one host or account does not show that another one rejects the model. Check each profile
there.

**Another laptop.** A copied policy selects nothing there until its owner activates it. Run
`check` on that laptop first, since its settings can override the model you expect.
`preferences` prints only the ordered models and efforts, with no approval, evidence or path.
Use that as a starting list, then add local evidence, an approval for the account used there and
the activation.

```bash
python3 "$CHECK" preferences > model-preferences.json
```

**Roll back.** Reorder or remove route entries, or set `"active": false` to return to native
settings. The file is read again for every decision. Old records stay as history.

## Version 1 reference (legacy)

This part describes `"version": 1` files only. They keep their behavior and are not converted.
Their limits do not apply to version 2. Version 1 covers attended runs, has no role in its routes,
no machine, profile or account binding, no `codex-review` surface and no controller use. One file
holds one version, so moving to version 2 means writing a new policy with new evidence.

`scripts/model_policy.py` in this skill is a read-only JSON tool (Python 3.11+, standard
library only). It never invokes a provider, discovers accounts, reads credentials or provider
configuration, changes models, effort, approval, sandbox or defaults, or writes a file. Results
go to stdout; keep them as artifacts. Exit codes: `0` PLAN_READY, INHERIT or PASS; `1` FAIL;
`2` usage error; `3` INCOMPLETE.

### When it applies

| Owner policy at `~/.config/sdlc/model-policy.json` | `select` | Meaning |
|---|---|---|
| absent | `INHERIT` (`policy-missing`) | native configuration applies; no claim |
| valid, `"active": false` | `INHERIT` (`policy-inactive`) | same |
| present but malformed or unsafe | `INCOMPLETE` (`policy-invalid`) | never silently inherited |
| valid and active | `PLAN_READY` or `INCOMPLETE` | see *Decision rules* |

Authority is that one owner-global file: a regular file you own, mode within `0600`, no
symlinked file or parent directory, parent not group- or world-writable. There is no
`--policy` flag and no project-local policy, so a worker or a repository cannot point the
tool at a policy it wrote. These are private-file checks and digests, not authentication, a
signature or a sandbox: the same OS user can still change any file.

Set it up once per host. Installers and updates never create, adopt, rewrite or migrate it,
and updating never rediscovers accounts or asks the controller policy questions again. A new
host stays on inheritance until its owner writes a policy. Evaluation artifacts and capability
evidence are per host, so a copied policy usually needs new ones.

### Owner policy (version 1)

Start from the inactive `model-policy.example.json` beside this file; replace the example
identifiers, paths and digests with your own, then set `"active": true`.

```json
{
  "version": 1,
  "active": true,
  "evidence_max_age_seconds": 3600,
  "bindings": {
    "claude-a": {
      "provider": "claude",
      "model": "<exact model identifier>",
      "effort": "high",
      "pinned": true,
      "capabilities": ["code", "review"],
      "status": "approved",
      "evaluation": {"path": "/absolute/path/to/result.json", "sha256": "<64 hex>",
                     "model": "<exact model identifier>"},
      "approval": {"by": "owner", "at": "2026-01-15T09:00:00Z"}
    }
  },
  "routes": {"claude": {"routine": ["claude-a"], "complex": ["claude-a"], "critical": ["claude-a"]}}
}
```

- **Binding:** one provider, one exact model identifier and one effort (`null` keeps the
  native effort). Identifiers live only in this owner file; the tool hardcodes and ranks none.
- **`pinned`:** `true` when the identifier is the most specific version the provider
  accepts. `false` is allowed and reported as `version_pinned: false`. Neither promises
  immutable backend weights.
- **`capabilities`:** your own lowercase vocabulary. A request's required capabilities must
  all be present on the binding.
- **`status`:** `candidate` (never routed), `approved` (routable) or `revoked` (never
  routed). `approved` needs both `evaluation` and `approval`. A `candidate` may carry an
  evaluation but never an approval.
- **`evaluation`:** absolute path, SHA-256 of the exact bytes, and the exact observed model of
  a verified-handoff `agent-eval-result/v2` artifact (see verified-handoff
  `references/agent-evaluation.md`). Every decision rereads the bytes: the digest must match,
  `outcome` must be `PASS`, every trial must have observed exactly `model` (null is unknown),
  and every candidate-arm trial must pass. Whether those tasks cover the routed work is your
  judgment; a pass on a synthetic or offline corpus is not efficacy proof.
- **`routes`:** per provider and risk class (`routine`, `complex`, `critical`), your ordered
  binding IDs of that provider. Order is preference among fully eligible bindings, nothing more.
- **`evidence_max_age_seconds`** (60 to 604800): the maximum age of capability evidence.

The policy, the coordinator request, the capability evidence and the host observation use
closed schemas with exact types (a boolean is never an integer), bounded sizes and
collections, and reject duplicate keys, non-finite numbers and control characters. The
retained selection has closed keys. The evaluation artifact and the native provider stream
are not closed (they carry agent-eval and provider fields): they are size-bounded and parsed
strictly, with no duplicate key or non-finite number, and only the fields named here are read.

### Coordinator request

The coordinator declares each coherent slice once, in a private file (mode `0600`). Workers
do not write or lower it; a different request has a different digest, which `verify` detects.

```json
{
  "version": 1,
  "task_id": "slice-3",
  "source": {"kind": "git-sha", "value": "<40 or 64 hex commit>"},
  "declared_by": "coordinator",
  "provider": "claude",
  "role": "implement",
  "risk": "complex",
  "surface": "claude-cli",
  "capabilities": ["code"]
}
```

`source.kind` is `git-sha` or `sha256` (a content digest for source-only input). `provider`
and `role` are the already authorized ones: selection never changes the provider, account or
profile. `role` is one of `coordinate`, `implement`, `review`, `verify`.

| `surface` | Invocation |
|---|---|
| `claude-cli` | a Claude CLI invocation |
| `claude-agent` | a Claude Agent/subagent call (a fork ignores its model argument) |
| `codex-cli` | a Codex CLI invocation |
| `codex-spawn` | a Codex collaboration spawn |
| `codex-fork` | a Codex fork that may inherit the parent's model |
| `delivery-controller` | the persistent controller: always `controller-unsupported` in version 1 |

### Host capability evidence

A host-side probe or the coordinator records what this exact surface accepts, freshly, in a
private file. It is a host observation, not a model's self-report.

```json
{
  "version": 1,
  "provider": "claude",
  "surface": "claude-cli",
  "observed_at": "2026-11-21T10:00:00Z",
  "observed_by": "host probe name",
  "client_version": "<CLI version or null>",
  "model_control": "per-invocation",
  "effort_control": "per-invocation",
  "models": {
    "<exact model identifier>": {"available": true, "resolves_to": "<exact model identifier>",
                                 "efforts": ["low", "high"]}
  }
}
```

- `model_control`: `per-invocation` when an explicit model request on this surface wins;
  `inherit-only` (for example a fork) or `role-default` (a forced agent default wins) make
  every request INCOMPLETE.
- `effort_control`: `per-invocation` or `unsupported`.
- Per model: `available` true, false or null (unknown); `resolves_to` the exact identifier the
  surface resolves the request to, or null (unknown); `efforts` the supported efforts, or null.
  An alias that resolves elsewhere is a mismatch. Unknown is never treated as supported.

### Decision rules

1. Missing or inactive policy: INHERIT. Malformed or unsafe policy, request or evidence:
   INCOMPLETE.
2. The controller surface, missing evidence, evidence for another surface, evidence from the
   future (beyond five minutes of clock skew) or older than the policy allows, or a surface
   without per-invocation model control: INCOMPLETE.
3. Only the route for the request's provider and exact risk class is considered. A complex or
   critical slice never uses the routine route, and nothing moves to another provider.
4. In owner order, the first binding is selected that is `approved`, has a qualifying
   evaluation, carries every required capability, is available, resolves to itself, and whose
   effort (if not null) the surface can set and supports. Each skipped binding lists its
   reasons in `considered`.
5. A later entry is a fallback (`fallback: true`, reason `fallback-candidate`) within the same
   class only. If none qualifies: INCOMPLETE `no-eligible-candidate`, never a silent weaker
   model and never a role default reported as selected.

Binding reasons: `binding-candidate`, `binding-revoked`, `evaluation-unavailable`,
`evaluation-digest-mismatch`, `evaluation-malformed`, `evaluation-unsupported-schema`,
`evaluation-not-pass`, `evaluation-empty`, `evaluation-model-unknown`,
`evaluation-model-mismatch`, `evaluation-candidate-not-pass`, `capability-missing`,
`model-support-unknown`, `availability-unknown`, `model-unavailable`,
`model-resolution-unknown`, `model-alias-mismatch`, `effort-control-unsupported`,
`effort-support-unknown`, `effort-unsupported`.

### Commands

Run from any directory; paths may be relative to it. `scripts/model_check.py` passes `preview`,
`select` and `verify` to this helper while a version 1 policy is in place.

```bash
python3 <this skill directory>/scripts/model_policy.py status
python3 <this skill directory>/scripts/model_policy.py select \
    --request request.json --capabilities capabilities.json > selection.json
python3 <this skill directory>/scripts/model_policy.py verify --selection selection.json \
    --request request.json --capabilities capabilities.json --stream provider-events.jsonl
```

`status` prints `sdlc-model-policy-status/v1`: `policy` (`location`, `state`, `sha256`),
`detail`, `evidence_max_age_seconds`, `routes`, and per binding `provider`, `model`, `effort`,
`pinned`, `status`, `capabilities`, `approved_by`, `evaluation_sha256`, `evaluation_check`
(`verified` or a reason) and `approved_and_evaluated`. It exits 3 only for an invalid policy.

`select` prints a selection record:

```json
{
  "schema": "sdlc-model-selection/v1",
  "decided_at": "2026-11-21T10:05:00.000000Z",
  "decision": "PLAN_READY",
  "reasons": [],
  "detail": null,
  "policy": {"location": "~/.config/sdlc/model-policy.json", "state": "active", "sha256": "<64 hex>"},
  "request": {"sha256": "<64 hex>", "task_id": "slice-3", "source": {"kind": "git-sha", "value": "<sha>"},
              "declared_by": "coordinator", "provider": "claude", "role": "implement",
              "risk": "complex", "surface": "claude-cli", "capabilities": ["code"]},
  "capabilities": {"sha256": "<64 hex>", "surface": "claude-cli", "observed_at": "2026-11-21T10:00:00Z",
                   "observed_by": "host probe name", "client_version": "<version>",
                   "model_control": "per-invocation", "effort_control": "per-invocation"},
  "selected": {"binding": "claude-a", "provider": "claude", "model": "<exact model identifier>",
               "effort": "high", "version_pinned": true, "evaluation_sha256": "<64 hex>",
               "route_index": 0, "fallback": false},
  "considered": [{"binding": "claude-a", "eligible": true, "reasons": []}],
  "executed": false,
  "limitations": ["..."]
}
```

PLAN_READY is a plan, not a runtime result (`executed` is always false). Pass exactly
`selected.model` and `selected.effort` through the surface's own controls; the tool does not
render flags.

`verify` prints `sdlc-model-run-check/v1`:

```json
{
  "schema": "sdlc-model-run-check/v1",
  "checked_at": "2026-11-21T10:40:00.000000Z",
  "outcome": "PASS",
  "reasons": [],
  "detail": null,
  "selection_sha256": "<64 hex of selection.json>",
  "selection_decision": "PLAN_READY",
  "binding": "claude-a",
  "requested": {"model": "<exact model identifier>", "effort": "high"},
  "fallback_used": false,
  "observed": {"source": "host-observation", "provider": "claude", "model": "<exact model identifier>",
               "configured_model": null, "executed_models": ["<exact model identifier>"],
               "usage_models": null, "effort": "high", "terminal": "success",
               "stream_category": null, "stream_reasons": []},
  "limitations": ["..."]
}
```

The retained selection must be a `sdlc-model-selection/v1` record with exactly the keys shown
above; anything else is `selection-invalid`. `verify` first requires the current policy,
request and capability files to have the recorded digests (`policy-drift`, `request-drift`,
`capabilities-drift`), then recomputes the whole record at the recorded `decided_at` and
compares it with the retained one by exact JSON value:

- When the recomputed `selected` binding differs and evaluation state explains it, the result
  is INCOMPLETE `evaluation-drift`: either the selected binding's evaluation artifact no longer
  qualifies, or the retained and recomputed `considered` lists disagree on the `evaluation-*`
  reasons of some binding. The second case covers a fallback chosen while an earlier binding's
  pinned artifact was unavailable: once the identical bytes are readable again the
  recomputation selects the earlier binding. No recorded digest binds the evaluation artifacts
  as they were at selection time, so a changed artifact availability and an altered
  `considered` history cannot be told apart; this is never PASS and never a claimed mismatch.
  A decision that otherwise no longer reproduces is INCOMPLETE `selection-not-reproducible`.
- A record whose `selected` binding the inputs do not produce while the evaluation reasons of
  every considered binding are unchanged, or whose `decision`, `reasons`,
  `detail`, `policy`, `request`, `capabilities` or `executed` differ from the recomputation, is
  FAIL `selection-record-mismatch` (`detail` names the differing fields). The recorded digests
  alone are not enough: a record that keeps them but names another task, risk, source, policy
  state or capability evidence does not verify.
- A `considered` list that differs is INCOMPLETE `selection-considered-not-reproducible`: it
  depends on the evaluation artifacts of skipped bindings, which no recorded digest binds, so
  an artifact change and an altered record cannot be told apart.
- `limitations` is retained prose and is not compared. A selection that is not PLAN_READY is
  `selection-not-plan-ready`.

This is a consistency check of the record against its inputs, not authentication of who wrote
it.

Observed metadata comes from one of two caller-supplied sources:

- `--stream`: the native provider JSONL event log of the run. Its terminal is classified by
  the delivery controller's own parser (`controller_providers.parse_stream`); model identity
  is read here from structured fields only, and three things are kept apart:
  - `configured_model`: the model named by the init event. It is configuration, not proof of
    what was served, so an init event plus a successful terminal alone stays
    `observed-model-unknown`.
  - `executed_models`: the models named on the assistant messages (`message.model`). `model` is
    set only when exactly one identifier authored every assistant message. Any other model
    there is a failure: `observed-model-mismatch` when the requested model authored nothing
    (for example a provider-side fallback), `observed-model-mixed` when it authored only part
    of the run.
  - `usage_models`: the keys of the terminal result's `modelUsage`, when present. If they
    differ from the executed models the run is INCOMPLETE (`observed-model-usage-differs`):
    the stream does not show what the other model did.

  An assistant message without a usable model identifier is `observed-model-unrecognized`, and
  executed models that differ from the configured one add `configured-model-differs`; both are
  INCOMPLETE on their own. No served-model field is read from a Codex `exec --json` stream, so
  its model stays unknown; use a host observation there. Streams carry no effort, so a
  requested effort stays `observed-effort-unknown`. Message text is never read as identity.
  Provider fields beyond these are allowed, but every non-empty line must be an unambiguous
  strict JSON object: a malformed line, a non-object, a repeated key or a non-finite number
  makes the whole stream `stream-identity-malformed`, with every model field unknown.
- `--observation`: a host observation written by the harness or host from native metadata,
  naming the digest of the exact selection bytes:

```json
{"version": 1, "selection_sha256": "<64 hex of selection.json>", "provider": "claude",
 "surface": "claude-cli", "observed_by": "host harness name", "observed_model": "<id or null>",
 "observed_effort": "<effort or null>", "terminal": "success"}
```

Outcomes: FAIL for `observed-model-mismatch`, `observed-model-mixed` or
`observed-effort-mismatch`; INCOMPLETE for `terminal-not-success`, `observed-model-unknown`,
`observed-model-unrecognized`, `observed-model-usage-differs`, `configured-model-differs`,
`observed-effort-unknown`, `observation-not-bound`, `observation-surface-mismatch`,
`observation-invalid`, `stream-unreadable` or `stream-identity-malformed`; otherwise PASS. `fallback_used` reports a
fallback selection (a later route entry), which is separate from a provider-side fallback
seen in the stream.

### What the checks cover

- **Private inputs:** the owner policy, the coordinator request and the host capability
  evidence must each be a regular file owned by the current user, with mode within `0600`,
  reached without a symlink, in a parent directory that is not group- or world-writable. One
  that fails this is refused (`policy-invalid`, `request-invalid`, `capabilities-invalid`).
- **Retained artifacts:** the selection record, a provider stream, a host observation and the
  evaluation artifacts are caller-trusted retained files. They are read as regular files at an
  absolute path without a symlink, with no mode or ownership requirement, so an `0644`
  observation or stream is accepted. Keep them wherever your receipts live.
- **Neither is authentication.** File checks and digests are not a signature, a sandbox or a
  boundary against the same OS user. The `selection_sha256` inside an observation is the
  host's assertion of which plan it observed; it does not prove who wrote the observation.
- **`verify` compares, it does not attest.** It compares the observed metadata with the
  retained plan. It does not prove that the planned model and effort were passed to the
  invocation, or that the stream or observation belongs to this task. The caller links the
  actual argv, the session and the raw log to the slice's exact-input execution receipt. A
  digest of the log alone would not establish that provenance either.
- **Separate gates.** A `verify` PASS is evidence about one run. Task acceptance, the
  exact-input check receipts and the independent review are unchanged and decided separately.

### Requested, selected and observed

Record the requested model and effort, the selected binding and the observed model and effort
separately. A null observation stays null; it never counts as a match. An agent's statement
about which model it is, or prose in its answer, is never evidence. A verify result is evidence
about the run, not acceptance of the work: the ordinary exact-input execution receipts and the
independent review still decide that, and their schemas are unchanged.

One model choice per coherent slice: do not switch models per tool call. A model or effort
change alone is not a reason to rerun a check whose input, argv, configuration, toolchain and
environment are unchanged. Model and effort never change roles, permissions, write scopes,
verification gates or reviewer independence.

### Evaluating, approving and rolling back a model version

1. Add the new version as a `candidate` binding with its exact identifier. It is never routed.
2. Run an opt-in agent evaluation whose adapter requests that identifier (verified-handoff
   `references/agent-evaluation.md`), with tasks you judge representative. Keep the
   `result.json`; record its SHA-256 and the observed model in the binding's `evaluation`.
3. `status` shows `evaluation_check: verified` only when the artifact qualifies.
4. Approve explicitly: set `status` to `approved` and add `approval` (`by`, `at`). Nothing
   promotes itself; an evaluation alone grants nothing.
5. Put the binding in the routes you want. Earlier selection and verify records stay unchanged
   as history; new records carry the new policy digest.
6. Roll back by reordering or removing route entries. Only a binding that is still approved,
   still qualifies and is supported now can be selected; a revoked one is refused
   (`binding-revoked`). Revoke a binding by setting `status` to `revoked`.

No expiry, reset date, price or strength ranking is inferred. Re-evaluate when you decide the
evidence is old.

## Install, update and preservation

This section covers both versions. Both installers export this skill's scripts, references and
example policies. Installing or updating never creates, reads for approval or modifies the owner
policy, request, evidence or artifacts, and never activates the policy. Updating this skill's
guidance (`SKILL.md`, `references/task-contract.md`, `references/acceptance-by-task.md`),
`model_claude.py`, `model_policy.py`, `model_routing.py` or the controller scripts changes the
persistent controller's runtime digest. An existing controller then holds new execution until its
owner reconciles explicitly under STOP. Nothing reconciles automatically.

## Persistent controller

The optional persistent controller inherits the native configuration by default. An active policy
for attended runs does not change that. A policy file that is malformed, unreadable, not private or
active for another machine or user does. It holds every controller model launch, also for a
provider and role you never listed, until you repair it or activate it for this host.

- **Version 1** never applies to it, and a valid version 1 file leaves it on inheritance. `select` for the `delivery-controller` surface is always
  INCOMPLETE (`controller-unsupported`).
- **Version 2** has a separate opt-in. Each `controller.enforce` entry names one provider and
  role (`implement` or `review`), a risk class (`null` means `critical`) and required
  capabilities. A route for that class must exist. The evidence must name the
  `delivery-controller` surface and be stored as
  `~/.config/sdlc/model-evidence/PROVIDER.PROFILE_ID.json`.
- For a controller plan, proof `served` is refused for every Codex model and for any explicit
  effort, because the native stream cannot show them. Use proof `request` there.
- A model alias (`model-id-not-concrete`) or an effort the adapter does not send as named
  (`model-effort-unsupported`) is refused before launch, whatever the evidence lists.
  `provider-constraints-unavailable` means the installed adapter file could not be read.
- Record the evidence once with `scope --cwd` set to the repository checkout that the controller
  policy names. It covers each managed worktree of that repository whose workspace model settings
  are the same bytes. Different settings need evidence for that exact worktree, which replaces the
  one file of the profile. Attended runs still match their exact working directory.
- A released session that was lost, or whose model is contradicted or unproven, is not repeated in
  the same controller context. That normally includes a session ended by STOP, a timeout, a quota
  limit or a sign-in failure. Renewing evidence or deactivating the policy does not clear it. In an
  unchanged context `reconcile` is a no-op and `readmit` refuses with `plan_current`. The exit is a
  new approved plan with new plan and task IDs. The earlier plan stays active, so do not copy work
  it can still run.

An `enforce` entry is a request to the controller, not proof that it was applied. Describe a
controller run as model-selected only when its own retained record shows the binding. The operator
guide is `docs/PERSISTENT-DELIVERY.md` in the framework repository.

## Background reading

Context, not acceptance evidence:

- OpenAI, *A practical guide to building agents*
  (https://cdn.openai.com/business-guides-and-resources/a-practical-guide-to-building-agents.pdf):
  establish a baseline with a capable model, then evaluate whether smaller models still meet
  it.
- Claude model configuration (https://code.claude.com/docs/en/model-config): aliases move to
  newer versions and can differ by provider and client; full model names pin a version.
- RouteLLM (https://github.com/lm-sys/RouteLLM): learned routers on chat benchmarks. They are
  not evidence of SDLC task efficacy, and no learned router is used here.
