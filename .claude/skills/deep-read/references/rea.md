# Optional REA static artifact evidence (rea-agents 7.0.0)

REA is an optional, owner-installed plugin. This framework only describes how to use an
existing, owner-approved REA connection for **static, offline, defensive** evidence. It
installs, registers, starts, updates, enables or trusts nothing, and changes no account,
profile or setting.

## When to use it, and when to skip it

- **Routine source work skips REA entirely**: no REA preflight, doctor, plugin listing or
  helper run. Reading, tracing and debugging source needs none of this.
- Consider it only for: release or package identity, a comparison of build outputs the
  owner owns, or regression/support evidence about those artifacts.
- Out of scope: executing or attaching to a target, decompilation, offensive analysis,
  installing analysis engines, autonomous workflows, new release gates and repeated
  diagnostics.

## The pin

The single source of truth is the executable helper
[`../scripts/rea_compat.py`](../scripts/rea_compat.py) (`--pin` prints it); this copy is
checked against it by tests.

| Field | Value |
|---|---|
| npm package | `rea-agents@7.0.0` ([npm page](https://www.npmjs.com/package/rea-agents/v/7.0.0)) |
| Archive | <https://registry.npmjs.org/rea-agents/-/rea-agents-7.0.0.tgz> |
| Integrity (SRI) | `sha512-aIQx6EVG94lYF0B6CR9LZY0Su+rfhekljIgEdCrAvB/YwIeL9heJYgDDXvKn/2XIbuggNLAs512JmWmAodGMng==` |
| Upstream release | tag `rea-agents-7.0.0`, commit `fc6867c5145d81031fe7637a56b75e4b720f20c9` |
| Node | `^22.23.4 \|\| ^24.22.1 \|\| >=26.12.1` (stable only; no 23.x, 25.x or prereleases) |

The upstream repository is `morluto/rea`
([7.0.0 release](https://github.com/morluto/rea/releases/tag/rea-agents-7.0.0)); use it only
at the tag and commit above. The native plugin ID is `rea@rea` (plugin `rea`, marketplace
`rea`); `rea-agents` is the npm package name only. The archive was hash-verified
on the actual tarball. It contains `package.json`, both native plugin manifests,
`.codex-plugin/mcp.json`, a version-pinned shared launcher and the generated
`skills/reverse-engineer-anything/SKILL.md`. The marketplaces live in upstream Git, not in
the npm archive. No floating references (`latest`, unpinned branches, unversioned installs).

## Read-only compatibility helper

Run it with Python 3.11 or later (the project's supported Python). It uses only the
standard library, reads only the file you pass, and never runs Node or opens the archive
contents. The check is offline and changes nothing: it needs an archive you already have
(the Archive URL above is only where it comes from). If you do not have one, downloading it
is a separate, optional step you choose; save it into a new empty folder, never over an
existing file.

An authorized agent runs the check itself. Open a terminal in the `references` folder that
holds this file, set `archive` to the path of your existing archive, and run:

```bash
(
  archive="$HOME/Downloads/rea-agents-7.0.0.tgz"    # your existing archive
  node_version=$(cd "$HOME" && node --version) || node_version=''
  python3 -I ../scripts/rea_compat.py --archive "$archive" --node-version "$node_version" --json
)
```

The parentheses keep these variables to this one run. Node is asked for its version from
your home folder, never the target or archive folder, and exactly what it printed is passed
on. If Node is missing, the empty value is reported as `invalid`, so the result is never
PASS (INCOMPLETE for a verified archive).

The Node result covers only the string passed in: a terminal `node --version` does not prove
which Node the native client launches. Static package inventory needs no analysis engine, and
no helper or static-inventory receipt establishes a native engine.

- `--pin` prints the pin only and refuses `--archive` / `--node-version` / `--scope` (usage error).
- `--scope both|archive|node` (default `both`). A requested input you did not supply is
  `not_checked` and the result is INCOMPLETE; inputs outside the scope are refused.
- Archive: `verified`, `mismatch` (corrupt or not this release — FAIL), or `missing` /
  `not_regular` (symlink, FIFO, device, directory) / `unreadable` (INCOMPLETE).
- Node: `supported`, `unsupported` (FAIL), `invalid` (INCOMPLETE; includes a component above
  2^53−1 or input over 256 characters).
- Exit: `0` PASS, `1` FAIL, `2` INCOMPLETE or usage error. Every report lists what it does
  **not** establish: plugin installed, enabled/connected, capability, analysis run, and that
  installed contents equal the verified archive. A verified archive is not the installed
  plugin.

## Read-only inventory (one owner per client)

An authorized agent performs this inventory itself, in the currently selected profile and
scope (do not switch, create or log in to profiles; do not name accounts in receipts). It is
passive: no client changes, no `rea doctor`, no connection probe and no repair. Raw plugin,
MCP, tool or config JSON never appears in command output, receipts or assistant context, so
this section gives no runnable command block.

- **Permitted fields.** Only these values leave local parsing: for the plugin, its ID,
  version, scope, enabled state and marketplace; for a `rea` MCP registration, per inspected
  layer, `present`, `absent` or `unknown` plus provenance `plugin`, `direct` or `unknown`;
  for the plugin list, `present`, `absent`, `unknown` or `conflict`.
  Command, arguments, environment, URLs, headers, paths and every other field are discarded
  in memory.
- **Native plugin inventory.** Run `codex plugin list --json` or `claude plugin list --json`
  only inside a local script that captures stdout and stderr in memory (stderr is discarded,
  never shown), parses stdout as JSON and emits only the permitted fields of every entry
  whose plugin name is `rea`, whatever its marketplace. Do not assume field names beyond
  what the parsed document shows. Zero `rea` entries in a successfully parsed list is
  `absent`; exactly one entry, `rea@rea`, is `present`. A `rea` plugin from another
  marketplace, or more than one `rea` entry, is kept and reported as `conflict` (owner
  unknown); never filter it out and report `absent`. A non-zero exit, unparsable output or a
  missing field is `unknown`, never a guess.
- **Codex direct registration.** The plugin list misses setup registrations, including a
  project-scope override. Mirroring Claude, inspect in memory only whether a `rea` key exists
  under the parsed `mcp_servers` table (the `[mcp_servers.rea]` table) of each Codex config
  TOML layer already known to be active for this selected client: the selected user
  `config.toml`, the project `.codex/config.toml` only when that project is trusted, and the
  managed configuration. Parse with a TOML parser (Python 3.11 `tomllib`) and keep only
  membership; never emit its keys or values. A table there is `present` with provenance
  `direct`, including one with `enabled = false`; preserve it. A layer file that does not
  exist contributes no entry. No table in every successfully inspected layer is `absent` for
  that scope; a layer that exists but cannot be read or parsed, or whose location or trust
  cannot be resolved, is `unknown` and the registration result is INCOMPLETE. Do not crawl
  other profiles, homes or projects.
- **Codex merged views are not ownership evidence.** Do not use `codex mcp get rea --json`
  or `codex mcp list --json` to classify direct ownership: in Codex 0.172.0 both show the
  name `rea` even in a home where only the plugin supplies it, and `get` exits non-zero when
  nothing is named `rea`. If used at all, they are optional corroboration only, captured and
  redacted in memory like the plugin list, and never attribute an owner.
- **Claude direct registration.** Do not run `claude mcp get rea` by default: it may start or
  connect to the server. Inspect in memory only the `rea` key of the MCP registration layers
  already known for the selected profile and project (project `.mcp.json`, the selected
  profile's user and local-project entries, managed MCP configuration) and emit only
  per-layer presence; a `rea` key there is a `direct` registration. If the effective layers
  of this profile cannot be established, the registration result is INCOMPLETE: do not crawl
  other profiles, accounts or homes, and never emit credential values or arguments. In a
  running Claude session `/mcp` shows connection state.
- A registration named `rea` does not by itself prove its owner; provenance not attributable
  as above is `unknown`.
- Inventory never runs `rea doctor --client` or `rea doctor --skill`. They see only the
  registrations and skill locations that REA's setup manages; they do not see plugin-owned
  state. A plugin-only install reported as missing there is expected and must not trigger a
  second registration. Do not follow their advice to run setup or to enable a suspended
  choice.

Classify each client from these fields and report — never auto-repair:

- **plugin-owned** — `rea@rea` from marketplace `rea`, no direct registration.
- **setup-managed** — a direct `rea` registration allowed by the owner outside the plugin
  manager, and no plugin. Leave it with that owner; do not modify, remove or duplicate it.
- **both present / owner unknown** — including a plugin `conflict`; hold all changes, report
  both, and ask the owner which
  single owner to keep.
- **disabled / unknown** — report as such; an unknown state is not "absent" and not "ready".

Either owned connection is usable for these workflows only after the actual installed runtime
identity is independently observed equal to the pin (`rea-agents` 7.0.0), enabled, and
connected in this session with the specific static schema. Registration presence or a helper
PASS alone does not establish that. If the identity is stale, unknown or duplicated, hold REA
activity and use the source/stdlib fallback below.

## Owner procedure: opt in, disable, update, roll back

These change client state, so the owner runs them; framework installers never do. Follow the
upstream [installation guide at the pinned commit](https://github.com/morluto/rea/blob/fc6867c5145d81031fe7637a56b75e4b720f20c9/docs/getting-started/installation.md#agent-plugins-and-marketplaces)
and the [7.0.0 release page](https://github.com/morluto/rea/releases/tag/rea-agents-7.0.0).
Keep one owner per client: if a setup registration already exists, keep it and skip the plugin.

1. **Opt in.** Run the helper (above). The marketplace definitions live in upstream Git; to
   avoid client-specific Git ref syntax, add an owner-trusted local checkout of `morluto/rea`
   at the pinned commit (simplest: a fresh clone into a new empty directory). Verify it first;
   continue only if the chain prints `REA checkout verified`:

   ```bash
   REA_SRC="$HOME/src/rea"                     # example path of the owner-selected checkout
   REA_SHA=fc6867c5145d81031fe7637a56b75e4b720f20c9
   test "$(git -C "$REA_SRC" remote get-url origin)" = https://github.com/morluto/rea.git &&
   test "$(git -C "$REA_SRC" rev-parse HEAD)" = "$REA_SHA" &&
   test -z "$(git -C "$REA_SRC" status --porcelain --ignored --untracked-files=all)" &&
   git -C "$REA_SRC" show "$REA_SHA:.claude-plugin/marketplace.json" | cmp - "$REA_SRC/.claude-plugin/marketplace.json" &&
   git -C "$REA_SRC" show "$REA_SHA:.agents/plugins/marketplace.json" | cmp - "$REA_SRC/.agents/plugins/marketplace.json" &&
   echo "REA checkout verified"
   ```

   `rev-parse HEAD` alone does not verify checkout content: the status check refuses
   tracked, untracked and ignored changes, and `cmp` confirms both marketplace manifests are
   the exact bytes at the pinned commit. Then choose **one** option per client. Each option is
   its own column and is handled separately. Each row is a conditional step: run a row only after
   the row before it succeeded, and never paste a column as a script.

   | Step | Option A: Claude only | Option B: Codex only |
   |---|---|---|
   | 1. Inspect (passive) | `claude plugin marketplace list` and the inventory above | `codex plugin marketplace list --json` (Codex 0.172.0) and the inventory above: `rea` counts as shown only when its `marketplaceSource.source` and `.root` are the chosen `$REA_SRC`, compared locally; publish no other contents. If no such view exists, the result is uncertain |
   | 2. Decide | `rea` marketplace positively shown at exactly `$REA_SRC`: use it and skip to step 4. Absent: go to step 3. A different, unreadable or uncertain location, or `rea@rea` already installed from another source: **hold**. Change nothing, keep the incumbent and report it | same rule |
   | 3. Register (only if absent) | `claude plugin marketplace add "$REA_SRC"` | `codex plugin marketplace add "$REA_SRC"` |
   | 4. Re-check | if step 3 ran, the add exited 0; in both branches the verification chain still prints `REA checkout verified`, and step 1 now shows `rea` at that same `$REA_SRC`; otherwise stop | same rule |
   | 5. Install | `claude plugin install rea@rea` | `codex plugin add rea@rea` |

   If the add fails, **stop**. Do not install, and never remove or replace an existing
   marketplace or plugin to work around the failure. Report it instead.

   Turn off marketplace auto-update where the client offers it. Reload the client, re-run
   the inventory and confirm `rea@rea` at version 7.0.0 and its enabled state.
2. **Disable.** Claude: `claude plugin disable rea@rea` (`claude plugin enable rea@rea`
   reverses it). Codex: `codex plugin remove rea@rea`. Leave setup-owned registrations alone.
   Reload and confirm the disabled or removed state.
3. **Update.** Only after this framework ships a reviewed new pin (helper constant,
   reference and tests together): verify the new archive, then re-select the marketplace at
   the new tag/commit and re-list.
4. **Roll back.** Disable the plugin, re-select the previous pinned tag/commit, reinstall
   that exact version and re-list. Never edit client settings files by hand to force it.
5. **Setup fallback.** Only if a native client cannot use the plugin, the owner may choose
   REA's own setup instead: follow the exact release docs above and preview its changes
   through the client's existing mechanism first. This guide gives no launch instructions.

## Using an existing approved connection

1. Discover the session's actual tool schema; do not assume tool names.
2. Request only static inventory or comparison of owned artifacts. Never execute a target,
   attach, decompile, install an engine or start a long-running service.
3. If the tool is unavailable, record it as `unknown` and fall back to static reading (for
   example stdlib hashing of both builds) or report INCOMPLETE. Static inventory needs no
   engine; never claim a native engine from a static receipt.
4. Run it once per input; do not loop diagnostics.

Report the evidence split explicitly. An illustrative template for one benign packaged app
built twice by its owner (every `<...>` is a placeholder, not a measured result):

```json
{
  "client": {"name": "<native client>", "version": "<observed>", "profile": "owner-selected (not named)"},
  "environment": {"os": "<observed>", "node": "v24.22.1 (terminal-observed; client PATH not established)"},
  "pin_check": "rea_compat.py PASS for scope archive,node",
  "installed": "plugin list: rea@rea 7.0.0, enabled; MCP registration rea from the plugin only (plugin-owned)",
  "connected": "REA tools visible in this session",
  "capability": "static inventory advertised by the discovered schema",
  "analysis_run": "one static inventory comparison of build A and build B",
  "result": "<observed comparison output; illustrative placeholder only>",
  "limits": "static listing only; no target executed; runtime behaviour not established"
}
```

Each field is observed, derived or unknown — never inferred readiness. The comparison
covers only the two inputs named.

## Provenance

The earlier evidence-reporting convention in deep-read and investigate was adapted in our
own words from REA's reporting practices, not its runtime. This integration leaves that
convention unchanged and adds only the optional, pinned, static use described here.
