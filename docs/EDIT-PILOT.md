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

## What the helper does

`scripts/edit-pilot.py` has two commands for an operator who is present.

| Command | What it does | What it never does |
| --- | --- | --- |
| `prepare --state ABS` | Admits the one queued plan, creates the plan and task worktrees with the controller's own steps, checks what the controller checks before a launch and leaves a saved STOP | Claims an attempt, starts a session, commits or integrates |
| `probe --state ABS --evidence NEW_ABS_DIR --confirm-edit` | Starts one Claude session in the task worktree with the controller's launch command, asks it to append one marker comment to `calc.py`, checks the result and removes the marker again | Writes to the ledger, runs, resumes, retries or refreshes anything |

| Outcome | Exit | Meaning |
| --- | --- | --- |
| PASS | 0 | The step did what it is for |
| FAIL | 1 | A confirmed failure, such as a refused edit or a fixture outside the contract |
| INCOMPLETE | 2 | Nothing was proven, for example a timeout, a held lock or a missing opt-in |

The helper adds no permission flag, changes no settings file and reads no credentials. It
works only on the fixture described here and is no check for a real repository.

## What you need

- macOS or Linux, Python 3.11 or newer as `python3`, and Git 2.38 or newer
- a clean checkout of this repository
- a Claude Code install that you have signed in to, for step 4
- a Codex executable path for the review profile. The pilot never starts it

Set these values in the terminal you will use. Use canonical paths without symlinks.

```bash
SRC=/absolute/path/to/this/checkout
CLAUDE_BIN=/absolute/path/to/claude
CODEX_BIN=/absolute/path/to/codex
```

## 1. Create the toy repository

The repository has four tracked files on branch `main` and no remote. One of them is
`.claude/settings.json`, which allows the Edit tool for `calc.py` and nothing else. You
write that file yourself as a deliberate choice for this toy. Do not copy it into a real
project.

```bash
umask 077
PILOT="$(cd "$(mktemp -d)" && pwd -P)"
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
the commit you just made.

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
python3 "$CTL" init --policy "$PILOT/policy.json" --state "$PILOT/state"

BASE="$(git -C "$PILOT/repo" rev-parse HEAD)"
export BASE
python3 - <<'EOF'
import json, os
plan = {
    'version': 1, 'id': 'pilot-1', 'objective': 'Fix add.',
    'input_revision': 'edit-pilot-guide', 'base_sha': os.environ['BASE'],
    'tasks': [
        {'id': 'fix-add', 'objective': 'Make add return the sum of its arguments.',
         'kind': 'bugfix', 'depends_on': [], 'write_scope': ['calc.py'], 'resources': [],
         'checks': ['calc'], 'acceptance': ['add(2, 3) returns 5']}]}
with open(f"{os.environ['PILOT']}/plan.json", 'x') as handle:
    json.dump(plan, handle, indent=2)
EOF
DIGEST="$(python3 "$CTL" digest --plan "$PILOT/plan.json" --policy "$PILOT/policy.json")"
export DIGEST
python3 - <<'EOF'
import datetime, json, os
now = datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
authority = {'version': 1, 'plan_digest': os.environ['DIGEST'],
             'effects': ['commit', 'integrate'], 'authorizer': 'pilot owner', 'approved_at': now}
with open(f"{os.environ['PILOT']}/authority.json", 'x') as handle:
    json.dump(authority, handle, indent=2)
EOF
python3 "$CTL" submit --state "$PILOT/state" --plan "$PILOT/plan.json" --authority "$PILOT/authority.json"
python3 "$CTL" status --state "$PILOT/state"
```

The status must show one pending request, no plans and no attempts. Do not start `run`.

## 3. Prepare

```bash
python3 "$TOOL" prepare --state "$PILOT/state"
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
pending task and no attempt. If `prepare` ends after it admitted the plan and without a
PASS, the state is stopped as well. Treat that state as used and start again from step 1
in a new directory.

## 4. Probe

This starts one real Claude session. You must be present and you must pass
`--confirm-edit`. Without that flag nothing runs and the exit code is 2.

```bash
python3 "$TOOL" probe --state "$PILOT/state" --evidence "$PILOT/edit-evidence" --confirm-edit
```

`--evidence` names a directory that does not exist yet, outside the state and the
repository. The raw session logs and `report.json` go there and nowhere else.

Before the session starts, `probe` takes the controller's repository lock and checks that
the state is still stopped, the policy and the runtime are unchanged, the single task is
pending with no attempt and no open effect, and the task worktree is the one the ledger
recorded, clean, on its branch and at the plan base. Any gap ends the probe before a launch.

The session runs in the task worktree with the command the controller would use, the
configured Claude executable and its config directory, and the time limit from the policy.
The prompt asks for one Read and one Edit that appends a line such as
`# edit-pilot-marker 3f9c2a1b7d4e5f60` to `calc.py`. It forbids Bash and every other tool.

PASS needs all of the following.

- The session ended with a successful result and its processes are gone.
- The log shows exactly one Edit of this `calc.py` that returned without an error, and no
  tool other than Read and Edit.
- `calc.py` held the original bytes followed by the exact marker line, and nothing else in
  the worktree changed.
- The marker was removed, `calc.py` again holds the original bytes, and HEAD, branch, index
  and status of the worktree and the repository equal their values before the probe.
- The ledger and the request inbox are unchanged.

| Result | Exit | What happened |
| --- | --- | --- |
| `edit_confirmed` | 0 | Edit works in this launch context |
| `edit_denied` | 1 | Claude refused the edit under its permission rules |
| `no_edit` | 1 | The session ended well and the file is unchanged |
| `tool_outside_probe` | 1 | The session used a tool other than Read and Edit |
| `drift` | 1 | The file holds unknown content, another path changed or the restore could not be verified |
| `terminal_...` | 2 | The session did not end with a clean result, for example a timeout, sign-in or quota |
| `edit_evidence_gap` | 2 | The file changed and the log does not show the Edit |
| `process_unsettled` | 2 | A process could not be shown to have ended. Nothing was restored |

The helper removes the marker only when the file holds exactly the original bytes plus that
marker. It never overwrites other content, deletes a stray file or follows a link. After
`drift` or `process_unsettled`, look at the worktree and the report yourself.

Every outcome other than PASS is a hold. Do not continue with this state. The helper does
not retry and the state stays stopped.

## 5. After the probe

A PASS tells you that Edit works for this toy in this launch context. It says nothing about
the fix itself, sign-in for later sessions or a real repository.

Continuing is your own decision and uses the controller commands in
[NATIVE-VALIDATION.md](NATIVE-VALIDATION.md). After `resume` and `run --once` the task gets
its single implementation attempt.

To end the pilot without running it, remove the worktrees and delete the directory. Check
the printed path first.

```bash
python3 "$CTL" cleanup-workspaces --state "$PILOT/state" --plan-id pilot-1 --actor owner
python3 "$CTL" status --state "$PILOT/state"
echo "$PILOT"
rm -rf "$PILOT"
```

## Tests

The tests build this fixture in a temporary directory with synthetic Claude and Codex
executables and a disposable home. They start no real session.

```bash
cd "$SRC" && python3 -B -m unittest discover -s tests/codex -p test_edit_pilot.py -v
```

They cover a passing probe with a clean restore, a refused edit, a session that edits
nothing, a forbidden tool, unknown file content that is left alone, a stray file, a
timeout, a missing opt-in, unsafe evidence paths, a dirty worktree, a resumed controller and
four fixtures that `prepare` refuses.
