# Edit pilot for one toy repository

Use this guide to find out whether a Claude session started by the delivery controller can
edit a file on your machine. You learn that before the controller spends its single
implementation attempt. The pilot uses one small repository that you create and delete
yourself.

It builds on the pilot in [NATIVE-VALIDATION.md](NATIVE-VALIDATION.md) and uses the same
`calc.py` with one task named `fix-add`. The controller reference is
[PERSISTENT-DELIVERY.md](PERSISTENT-DELIVERY.md).

Steps 1 to 3 start no model session. Step 4 starts one real Claude session with your
account and quota. This guide records no results. Report only what you ran and saw.

The whole pilot is meant to spend at most two Claude sessions. The probe in step 4 is one.
The single implementation attempt in step 5 is the other, if you decide to continue. Step 5
also starts real Codex review sessions with your account and quota, and explains them.

## What the helper does

`scripts/edit-pilot.py` has two commands for an operator who is present.

| Command | What it does | What it never does |
| --- | --- | --- |
| `prepare --state ABS` | Admits the one queued plan, creates the plan and task worktrees with the controller's own steps, checks what the controller checks before a launch and leaves a saved STOP | Claims an attempt, starts a session, commits or integrates |
| `probe --state ABS --evidence ABS_PARENT/edit-evidence --confirm-edit` | Starts one Claude session in the task worktree with the controller's launch command, asks it to append one marker comment to `calc.py`, checks the result and removes the marker again. It runs once for each prepared state | Writes to the ledger, runs, resumes, retries or refreshes anything |

| Outcome | Exit | Meaning |
| --- | --- | --- |
| PASS | 0 | The step did what it is for |
| FAIL | 1 | A confirmed failure, such as a proven refusal of the Edit, a changed file nobody asked for or a fixture outside the contract |
| INCOMPLETE | 2 | Nothing was proven, for example a refusal the log does not tie to the Edit, a timeout, a signal without confirmed drift, a held lock or a missing opt-in |

The helper adds no permission flag, changes no settings file and reads no credentials. It
works only on the fixture described here and is no check for a real repository.

A refused edit under your real profile can come from your own native settings or from a
workspace that Claude does not trust. Nothing in this repository may change either for you.
The helper, the controller and every agent leave your settings and your trust choices alone,
and you decide whether to grant a scoped permission.

## Workspace trust

Read this before you create the toy. Its `.claude/settings.json` asks Claude to allow one
Edit. That request may have no effect.

- Claude applies allow rules from a project's settings file only after you have trusted that
  workspace. Claude's guide explains this under
  [project allow rules and workspace trust](https://code.claude.com/docs/en/settings#project-allow-rules-and-workspace-trust).
- The probe uses `claude -p`, which shows no trust dialog. An untrusted toy therefore stays
  untrusted, and Claude ignores the rule.
- The task worktree uses the trust of its main checkout, which is `$PILOT/repo` here.

Every pilot uses a new directory, so do not expect trust from an earlier pilot to carry over.
You have two choices, and both are yours alone.

- Leave the toy untrusted. The probe then shows what your other native settings allow.
- Trust the toy after step 1 and before step 2. First read its four files, because trust
  covers the whole workspace and more than this one rule. Then start `claude` yourself in
  `$PILOT/repo` with the executable and config directory that the profile will use. Accept
  the dialog only if you agree with what you read, and leave without sending a prompt. Check
  that `git status` is still clean. Step 6 does not take that trust back.

Trust does not promise that the rule will work, because other settings can still refuse the
Edit. Only the probe shows the result. Never trust a real repository to make this pilot pass,
and never use a flag that skips permission checks.

## What you need

- macOS or Linux, Python 3.11 or newer as `python3`, and Git 2.38 or newer
- a clean checkout of this repository
- a Claude Code install that you have signed in to, for step 4
- a Codex executable path for the review profile. Steps 1 to 4 never start it. If you
  continue with step 5, it must be a Codex install that you have signed in to

Set these values in the terminal you will use. Use canonical paths without symlinks.

```bash
SRC=/absolute/path/to/this/checkout
CLAUDE_BIN=/absolute/path/to/claude
CODEX_BIN=/absolute/path/to/codex
```

## 1. Create the toy repository

The repository has four tracked files on branch `main` and no remote. One of them is
`.claude/settings.json`, which asks Claude to allow the Edit tool for `calc.py` and nothing
else. Claude ignores it while the workspace is untrusted, as *Workspace trust* explains. You
write that file yourself as a deliberate choice for this toy. Do not copy it into a real
project.

```bash
umask 077
PILOT="$(mktemp -d)" && PILOT="$(cd "$PILOT" && pwd -P)" \
  && printf '%s\n' "$PILOT" > "$PILOT/edit-pilot-directory"
CTL="$SRC/.claude/skills/delivery/scripts/controller.py"
TOOL="$SRC/scripts/edit-pilot.py"
export PILOT CLAUDE_BIN CODEX_BIN PYTHONDONTWRITEBYTECODE=1
echo "pilot directory $PILOT"

git init -q -b main "$PILOT/repo"
git -C "$PILOT/repo" config user.name "Pilot Owner"
git -C "$PILOT/repo" config user.email "pilot@example.invalid"
git -C "$PILOT/repo" config commit.gpgsign false
printf '__pycache__/\n' > "$PILOT/repo/.gitignore"
cat > "$PILOT/repo/calc.py" <<'EOF'
def add(left, right):
    return left - right
EOF
cat > "$PILOT/repo/test_calc.py" <<'EOF'
import unittest

from calc import add


class AddTest(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)


if __name__ == '__main__':
    unittest.main()
EOF
mkdir "$PILOT/repo/.claude"
printf '{"permissions":{"allow":["Edit(/calc.py)"]}}\n' > "$PILOT/repo/.claude/settings.json"
git -C "$PILOT/repo" add -A
git -C "$PILOT/repo" commit -q -m "test: pilot origin with a known bug"
```

The printed pilot directory must not be empty. The file `edit-pilot-directory` in it holds
its own path. Step 6 deletes a directory only when that file names it.

## 2. Create the state and queue the plan

The policy must have exactly these values. `prepare` refuses any other shape.

| Field | Value |
| --- | --- |
| `profiles` | one `claude` profile with roles `["implement"]` and one `codex` profile with roles `["review"]` |
| `auto_route` | `false` |
| `execution_enabled` | `true` |
| `background_enabled` | `false` |
| `max_parallel` | `1` |
| `review_reserve` | `0` |
| `limits.max_attempts` | `1` |
| `effects` | `["commit", "integrate"]` |
| `delivery` | `null` |

The plan has one task with id `fix-add` and `write_scope` `["calc.py"]`. Its `base_sha` is
the commit you just made. The objective tells the implementation session to use the Read and
Edit tools only. It needs no Bash, because the controller runs the `calc` check itself and
Codex reviews the result independently.

```bash
python3 - <<'EOF'
import json, os, sys
pilot = os.environ['PILOT']
python = os.path.realpath(sys.executable)
policy = {
    'version': 1, 'repository': f'{pilot}/repo',
    'profiles': [{'id': 'claude-1', 'provider': 'claude', 'executable': os.environ['CLAUDE_BIN'],
                  'config_dir': None, 'roles': ['implement']},
                 {'id': 'codex-1', 'provider': 'codex', 'executable': os.environ['CODEX_BIN'],
                  'config_dir': None, 'roles': ['review']}],
    'auto_route': False, 'execution_enabled': True, 'background_enabled': False,
    'max_parallel': 1, 'review_reserve': 0,
    'limits': {'max_attempts': 1, 'attempt_seconds': 600, 'max_total_seconds': 3600,
               'max_no_progress': 1, 'max_cost_usd': None},
    'allowed_checks': {'calc': [python, '-B', '-m', 'unittest', '-q', 'test_calc']},
    'effects': ['commit', 'integrate'], 'delivery': None, 'instruction_paths': []}
with open(f'{pilot}/policy.json', 'x') as handle:
    json.dump(policy, handle, indent=2)
EOF
python3 -B "$CTL" init --policy "$PILOT/policy.json" --state "$PILOT/state"

BASE="$(git -C "$PILOT/repo" rev-parse HEAD)"
export BASE
python3 - <<'EOF'
import json, os
plan = {
    'version': 1, 'id': 'pilot-1', 'objective': 'Fix add.',
    'input_revision': 'edit-pilot-guide', 'base_sha': os.environ['BASE'],
    'tasks': [
        {'id': 'fix-add',
         'objective': 'Make add in calc.py return the sum of its arguments. Use only the Read '
                      'tool and the Edit tool. Do not use Bash or any other tool.',
         'kind': 'bugfix', 'depends_on': [], 'write_scope': ['calc.py'], 'resources': [],
         'checks': ['calc'], 'acceptance': ['add(2, 3) returns 5']}]}
with open(f"{os.environ['PILOT']}/plan.json", 'x') as handle:
    json.dump(plan, handle, indent=2)
EOF
DIGEST="$(python3 -B "$CTL" digest --plan "$PILOT/plan.json" --policy "$PILOT/policy.json")"
export DIGEST
python3 - <<'EOF'
import datetime, json, os
now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
authority = {'version': 1, 'plan_digest': os.environ['DIGEST'],
             'effects': ['commit', 'integrate'], 'authorizer': 'pilot owner', 'approved_at': now}
with open(f"{os.environ['PILOT']}/authority.json", 'x') as handle:
    json.dump(authority, handle, indent=2)
EOF
python3 -B "$CTL" submit --state "$PILOT/state" --plan "$PILOT/plan.json" --authority "$PILOT/authority.json"
python3 -B "$CTL" status --state "$PILOT/state"
```

The status must show one pending request, no plans and no attempts. Do not start `run`.

## 3. Prepare

```bash
python3 -B "$TOOL" prepare --state "$PILOT/state"
```

`prepare` works under the controller's repository lock. It refuses with exit 1 and changes
nothing when any of these is true.

- The state already holds a plan, an attempt, an effect or a STOP.
- The policy differs from the table in step 2.
- The inbox holds anything other than one pending submit request for the current context.
- The plan has another task, another scope or a base other than the repository HEAD.
- The repository is not clean on `main`, has a remote, tracks other files, or its `calc.py`
  or `.claude/settings.json` differ from step 1.

On PASS it prints the plan, the task, the task worktree, its branch and HEAD, and the
profile with its executable and config directory. The state is now stopped, with one
pending task and no attempt.

An ordinary refusal or error after the plan was admitted also leaves the state stopped.
`prepare` has no handler for SIGTERM or SIGHUP, so `kill` or a closed terminal can end it at
once. SIGQUIT, SIGKILL, a crash or a power loss can do the same. The plan may then be admitted
while the control still says `running`. If `prepare` ended without a PASS and without one of
the refusals listed above, save the STOP yourself and read the status.

```bash
python3 -B "$CTL" stop --state "$PILOT/state"
python3 -B "$CTL" status --state "$PILOT/state"
```

Never use `resume`, `run` or `probe` on that state. Keep the directory while you need it, or
clean up with step 6. For another pilot, start again from step 1 in a new directory.

## 4. Probe

This starts one real Claude session. You must be present and you must pass
`--confirm-edit`. Without that flag nothing runs and the exit code is 2.

```bash
python3 -B "$TOOL" probe --state "$PILOT/state" --evidence "$PILOT/edit-evidence" --confirm-edit
```

`--evidence` must be exactly the directory `edit-evidence` beside the state, and it must not
exist yet. The raw session logs and `report.json` go there and nowhere else.

Before the session starts, `probe` takes the controller's repository lock and checks that
the state is still stopped, the policy and the runtime are unchanged, the single task is
pending with no attempt and no open effect, and the task worktree is the one the ledger
recorded, clean, on its branch and at the plan base. Any gap ends the probe before a launch.

### One probe for each prepared state

The helper creates `edit-evidence` right before the launch. From then on the probe of this
state is used, whatever the result. A later `probe` is refused before any launch, and so is
any other directory name. A refusal before the launch creates nothing, so you can correct
the cause and run the probe once. For another probe, start again from step 1 in a new
directory.

The directory is the only record of the used probe. The helper writes no other control
file and never changes the ledger or the state. Someone with your user account who deletes
or renames the directory by hand removes that record, and the helper cannot prevent it.

### The session

The session runs in the task worktree with the command the controller would use, the
configured Claude executable and its config directory, and the time limit from the policy.
The prompt asks for one Read and one Edit that appends a line such as
`# edit-pilot-marker 3f9c2a1b7d4e5f60` to `calc.py`. It forbids Bash and every other tool.

PASS needs all of the following.

- The session ended with a successful result and its processes are gone.
- The log is intact and shows exactly one Edit call of this `calc.py` whose new text holds
  the marker. The result with the same call id reports no error. No tool other than Read and
  Edit was called.
- `calc.py` held the original bytes followed by the exact marker line, and nothing else in
  the worktree changed.
- The marker was removed, `calc.py` again holds the original bytes, and HEAD, branch, index
  and status of the worktree and the repository equal their values before the probe.
- The ledger and the request inbox are unchanged.

| Result | Exit | What happened |
| --- | --- | --- |
| `edit_confirmed` | 0 | Edit works in this launch context |
| `no_edit` | 1 | The session ended well and the file is unchanged |
| `tool_outside_probe` | 1 | The session used a tool other than Read and Edit |
| `drift` | 1 | The session ended and a check found unknown content in the file, another change in the worktree or the repository, or a marker that could not be removed. A signal or another failed step does not change this result |
| `edit_denied` | 1 | Claude refused the Edit of `calc.py` and the log proves it. The permission is yours to decide |
| `permission_unproven` | 2 | Claude refused a permission and the log does not prove a refused Edit of `calc.py`. The tool may be another one or unknown |
| `terminal_...` | 2 | The session did not end with a clean result, for example a timeout, sign-in or quota |
| `edit_evidence_gap` | 2 | The file changed and the log does not prove the Edit, or the log has a line or a tool record the helper cannot vouch for |
| `interrupted` | 2 | A signal reached the helper and no drift was found. The check may be unfinished, and the report names a step that failed. See the next section |
| `not_launched` | 2 | No session was shown to start. The report names the failed step |
| `step_failed` | 2 | A step after the launch failed and no drift was found. The report names the step |
| `process_unsettled` | 2 | A process could not be shown to have ended. Nothing was checked or restored |
| `ledger_changed` | 2 | The Edit worked and the ledger or the request inbox is not shown to be unchanged |
| `report_unwritten` | 1 or 2 | The report could not be written. The exit is 1 after `drift` and 2 after any other result. The message names the result |

The table lists the results after the helper has created `edit-evidence`. `process_unsettled`
decides before every other result, because a running session can still change the tree.
`drift` comes next, then `interrupted`, `not_launched` and `step_failed`. A check that did not
finish counts as missing and never as drift. The report then shows `tree_restored` as `null`.

`edit_denied` needs a denial record from Claude that names the Edit tool and the id of an
Edit call of this `calc.py`. Every Edit call must have ended with an error, the file must be
unchanged and the session must have ended cleanly. A refused Read, a denial that names no
tool, an Edit of another file or a session that was cut off never counts as a refused Edit.

`edit_denied` is a failure of this probe only. Nothing that depends on the probe may
proceed. Report the delivery that waits for it as INCOMPLETE. It is no failure of an
implementation, because none ran.

The helper removes the marker only when the session is shown to have ended and the file
holds exactly the original bytes plus that marker. It does so before it reads the log. It
never overwrites other content, deletes a stray file or follows a link. After every result
other than PASS, look at the worktree and the report yourself. This includes `interrupted`,
because a signal can arrive together with a failed step.

Once the launch step begins, the helper tries to write `report.json` for every result. The
report holds the outcome, the signals, each failed step and what was restored. After
`report_unwritten`, keep the message from the terminal, because an existing `report.json` may
be empty or cut off.

The line that starts with `terminal:` in the output shows only how the session ended. It
proves no edit. Only the PASS conditions above do.

Every outcome other than PASS is a hold. Do not continue with this state. The helper does
not retry and the state stays stopped.

### The project rule line

The line that starts with `project rule:` and the field `project_rule` in `report.json` tell
you whether Claude warned that it ignored the toy's allow rule. The helper looks for the start
of one known warning in the session's error log. It does so only after the session is shown to
have ended and only while the log matches its recorded path, size and hash. It never shows
text from that log.

| Value | Meaning |
| --- | --- |
| `rule_ignored_untrusted` | Claude reported that it ignored the rule because the workspace is not trusted |
| `not_seen` | The known warning is not in the log. This does not show that the workspace is trusted, and another Claude version may word the warning differently |
| `unread` | The log was not read, is larger than 1 MiB or could not be verified. Nothing is known |

This line never changes the result or the exit code. The warning alone does not prove why a
call failed. It can also appear with a PASS when another of your settings allows the Edit.

After `edit_denied` with `rule_ignored_untrusted`, keep the evidence and leave this state
stopped, because its probe is used. Read *Workspace trust* and decide whether you want to
trust a new toy. If you do, start again from step 1 in a new directory.

### Signals and their limits

Ctrl-C, a closed terminal and `kill` send SIGINT, SIGHUP or SIGTERM. During the probe the
helper only records them, so a second or third signal cannot cut the teardown short. It then
does the following in order.

1. It asks the session to stop through the controller's own lifecycle. The session's
   supervisor ends its own process group. The helper signals no process itself.
2. It waits a bounded time until that group is shown to be empty.
3. It removes the exact marker if the file holds it, and only when step 2 succeeded.
4. It writes the report and releases the repository lock. It ends with `interrupted` and
   exit 2, or with `drift` and exit 1 when the check found drift.

If the session cannot be shown to have ended, the result is `process_unsettled` and the file
is left as it is.

A signal before the session starts has one of two effects. The directory `edit-evidence`
shows which one.

- If it is noticed before the helper creates `edit-evidence`, nothing runs and the probe stays
  unused.
- If it is noticed after that and before the session is released, no session starts and the
  probe is spent. The result is `interrupted`. Start again from step 1 in a new directory.

Some losses cannot be handled. SIGQUIT (often Ctrl-\\), SIGKILL, a crash of the helper or a
power loss end it without teardown. The session may then run until the time limit in the
policy, while the lock is free. The marker may still be in `calc.py` and there may be no
report. Treat the state as used. Run `stop` and `status` as in step 3, check for a remaining
`claude` process and look at the worktree. For another pilot, start again from step 1 in a
new directory.

## 5. After the probe

A PASS tells you that Edit works for this toy in this launch context. It says nothing about
the fix itself, sign-in for later sessions or a real repository.

Continue only after a PASS. Continuing is your own decision. The run needs both `--once` and
`--no-native-retries`. Check first that your checkout has the second flag. If the next
command prints nothing, do not resume.

```bash
python3 -B "$CTL" run --help | grep -e --no-native-retries
```

`max_attempts` of 1 is not enough on its own. It counts only attempts that gave a wrong
result. A refused permission, a quota or sign-in problem, a timeout or a failed launch puts
the task back in the queue without using it up, and the controller could then start another
Claude session. `--no-native-retries` is there to prevent that second start.

```bash
python3 -B "$CTL" resume --state "$PILOT/state"
python3 -B "$CTL" run --state "$PILOT/state" --once --no-native-retries
python3 -B "$CTL" stop --state "$PILOT/state"
python3 -B "$CTL" status --state "$PILOT/state"
```

Run `stop` and `status` after every result of `run`, PASS included. `run` does not save a
STOP when it ends by itself. Do not start `run` a second time for this pilot.

The implementation attempt is the second and last Claude session. It uses Read and Edit
only, as the objective in step 2 says. When it succeeds, two separate stages follow. Both
are required, and neither replaces the other.

| Stage | What the controller checks | What Codex reviews |
| --- | --- | --- |
| Task | The `calc` check on the commit of `fix-add` | That commit against the statement of work, in its own session |
| Candidate | The `calc` check again on the integrated result | The whole integrated result from the plan base, in a new session |

A complete run therefore starts at least two Codex sessions. An approved task does not
approve the candidate, even when the plan has one task. Without both reviews the delivery is
INCOMPLETE. Then accept the result yourself as in step 6 of
[NATIVE-VALIDATION.md](NATIVE-VALIDATION.md), for `calc.py` and `test_calc` only.

If the probe or the attempt reports a refused edit, stop there. The cause can be your native
settings or an untrusted workspace, as *Workspace trust* explains. Never let a tool or an
agent fix it automatically. Decide it yourself, then start a new pilot from step 1.

## 6. Clean up

Clean up after any result once you no longer need the evidence. Deleting the directory also
deletes `edit-evidence`, the ledger and the logs, so copy what you want to keep first.

```bash
python3 -B "$CTL" stop --state "$PILOT/state"
python3 -B "$CTL" cleanup-workspaces --state "$PILOT/state" --plan-id pilot-1 --actor owner
python3 -B "$CTL" status --state "$PILOT/state"
```

Before you run it after `process_unsettled` or a lost helper, make sure that no session of
this pilot is still running.

Go on only when `cleanup-workspaces` ended with PASS and the status shows no unresolved
attempts or effects. `cleanup-workspaces` keeps a worktree that holds a change, such as after
`drift`, and it ends without a PASS. Then stop here. Leave the state saved as STOP, keep the
whole pilot directory with its worktree and evidence, and hand it to the person responsible
for the pilot, who decides on a manual recovery. Do the same after any other refusal. Never
force the removal, skip to the next block or try the pilot again on this state.

The next block deletes the directory only when its own file from step 1 names exactly this
path. An empty, wrong or linked path is refused.

```bash
if [ -n "${PILOT:-}" ] && [ ! -L "$PILOT" ] \
  && [ "$(cat "$PILOT/edit-pilot-directory" 2>/dev/null)" = "$PILOT" ]; then
  rm -rf -- "$PILOT"
else
  echo "refused, this is not the pilot directory" >&2
fi
```

## Tests

The tests build this fixture in a temporary directory with synthetic Claude and Codex
executables and a disposable home. They start no real session.

```bash
cd "$SRC" && python3 -B -m unittest discover -s tests/codex -p test_edit_pilot.py -v
```

Each trial that starts the synthetic Claude uses its own prepared state, because a state has
one probe. The tests cover the following.

- A passing probe with a clean restore, and the refusal of every later probe.
- A proven refusal of the Edit in both record forms, which fails.
- Refusals that prove no refused Edit and stay INCOMPLETE. These are a refused Read, a denial
  without a tool, another call id, another file, a result without an error, a session cut off
  before its end, a timeout and a refusal followed by a successful Edit.
- The warning about an ignored project rule, with a refused Edit and with a PASS, and a
  refused Edit without it. No text from the error log reaches the output or the report.
- Error logs that are altered, too large, linked, missing or recorded under another path, and
  lines that only resemble the warning.
- A session that edits nothing and a forbidden tool.
- Tool records the helper cannot vouch for, such as a result for another call id, a result
  whose error flag is no boolean, an Edit without the marker and a log line that is no JSON.
- Unknown file content that is left alone, a stray file and a timeout.
- SIGTERM, SIGHUP and SIGINT sent in a row to a probe whose toy session has edited the file
  and is still running. The session must be gone, the marker removed, the report written and
  the lock free when the helper ends.
- SIGTERM sent to a probe whose toy session has written unknown content. The result is `drift`
  and the content stays.
- Overlaps of drift, signals, failed steps, unfinished checks, a process not shown to have
  ended and a session that was never released, with a synthetic launch and synthetic Git facts.
- A report that cannot be written, after `drift` and after a passing probe.
- Refusals before any launch that leave the probe unused. These are a missing opt-in, a wrong
  or existing evidence directory, a held lock, a dirty worktree and a resumed controller.
- Four fixtures that `prepare` refuses.
- The delete block of step 6, run with a recording `rm` against empty, wrong and linked paths.
