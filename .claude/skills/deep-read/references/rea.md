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
contents. An authorized agent runs these steps itself:

```bash
mkdir -m 700 "$HOME/rea-pin-check"     # fails if it exists: the directory must be new
curl -fsSL -o "$HOME/rea-pin-check/rea-agents-7.0.0.tgz" https://registry.npmjs.org/rea-agents/-/rea-agents-7.0.0.tgz
(cd "$HOME" && node --version)         # neutral directory, never the target or archive one
cd ~/.claude/skills/deep-read          # Codex: cd ~/.agents/skills/sdlc-deep-read
python3 -I scripts/rea_compat.py --archive "$HOME/rea-pin-check/rea-agents-7.0.0.tgz" \
  --node-version v24.22.1 --json       # pass the version node actually printed
```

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

An authorized agent runs these read-only checks itself, in the currently selected profile and
scope (do not switch, create or log in to profiles; do not name accounts in receipts). Report
only REA's name, version, scope, enabled state and source; never print environment values,
credentials or launch arguments, and never share a whole config file.

```bash
codex plugin list --json
codex mcp get rea --json
claude plugin list --json
claude mcp get rea
```

- The native plugin list alone misses setup registrations, including a project-scope
  override, so always check the named `rea` MCP registration in the same scope. In a running
  Claude session `/mcp` shows it. `claude mcp get rea` may connect to an approved server; when
  a connection is not wanted, use a read-only view of that registration instead.
- A registration named `rea` does not by itself prove its owner: inspect its provenance
  (provided by the plugin, or written by REA's setup).
- `rea doctor --client` and `rea doctor --skill` see only the registrations and skill locations
  that REA's setup manages; they do not see plugin-owned state. A plugin-only install reported
  as missing there is expected and must not trigger a second registration. Do not follow their
  advice to run setup or to enable a suspended choice.

Classify each client and report — never auto-repair:

- **plugin-owned** — `rea@rea` from marketplace `rea`, no separate setup registration.
  Usable only at version 7.0.0 and enabled.
- **setup-owned** — registered by REA's setup outside the plugin manager. Leave it with that
  owner; do not modify, remove or duplicate it.
- **both present / owner unknown** — hold all changes, report both, and ask the owner which
  single owner to keep.
- **disabled / unknown** — report as such; an unknown state is not "absent" and not "ready".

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
   the exact bytes at the pinned commit. Then:

   ```bash
   # run only the lines for the client you chose
   claude plugin marketplace add "$REA_SRC"
   claude plugin install rea@rea
   codex plugin marketplace add "$REA_SRC"
   codex plugin add rea@rea
   ```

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
