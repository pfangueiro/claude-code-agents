# Native validation: a local pilot you can throw away

Use this guide to see the optional delivery controller work with your own Claude Code
install before you point it at a real repository. The pilot lives in one temporary
directory, changes two small Python files and publishes nothing.

Steps 1 to 4 start no model session. Step 5 does, and it uses your own account and quota.
Stop before step 5 if you only want the offline part. The full controller reference is
[PERSISTENT-DELIVERY.md](PERSISTENT-DELIVERY.md).

This guide records no results. Report only what you ran and saw.

## Prove one edit first

Step 5 needs a Claude session that can edit files without asking. Prove that before you spend
attempts on it. Keep these results apart, because none of them proves the next one.

1. **Native flags.** Step 1 below shows that the CLI lists the flags. It starts no session.
2. **Authenticated Read.** A signed-in session that completes a `Read` call shows that sign-in
   and reading work. It does not show that the session may edit.
3. **Actual edit.** A real session changes the file and you see the change on disk. A message
   that says the edit is done is not proof.

[EDIT-PILOT.md](EDIT-PILOT.md) describes the last two with `scripts/edit-pilot.py`. Its
`prepare` step builds the disposable pilot. Its probe starts a real session on your account, so
run it only after you explicitly authorize that session. Use it only in the linked worktree of
the disposable `calc.py` repository, with the controller under STOP.

A successful probe covers that profile, role and location. It gives no authority for a plan, a
commit or a real repository.

## What you need

- macOS or Linux, Python 3.11 or newer as `python3`, and Git 2.38 or newer
- a clean checkout of this repository at the commit you want to validate
- a Claude Code install that you have already signed in to, for step 5 only

Set these two values in the terminal you will use. Use canonical paths without symlinks
for `SRC`.

```bash
SRC=/absolute/path/to/this/checkout
CLAUDE_BIN=/absolute/path/to/claude
```

## 1. Check the CLI interface

```bash
python3 "$SRC/scripts/check-provider-interfaces.py" --claude "$CLAUDE_BIN"
```

Add `--codex /absolute/path/to/codex` to check Codex as well. Either option can be
repeated. The script runs `--version` and the help command only, each in an empty
disposable home. It does not look for executables, sign in or start a session. The named
file still runs with your user permissions, so name only executables you trust.

| Outcome | Exit | What it tells you |
| --- | --- | --- |
| PASS | 0 | The version equals the checked version and every flag the adapter uses is listed |
| FAIL | 1 | A flag is missing or a command failed. Leave the pilot here until that is resolved |
| INCOMPLETE | 2 | Something is unknown. Read the `gaps` line |

The checked versions are the ones listed in the controller guide. A newer or older version
gives INCOMPLETE even when all flags are present, because nobody has checked the adapter
against it. You may still choose to run the pilot, and the pilot is then your evidence for
that version. No outcome covers sign-in, quota or how a session behaves.

Use `--json` for a machine-readable report and `--keep-evidence` to keep the raw logs. If a
command could not be shown to have ended, the logs are kept and the report says where.

The pilot inherits your model settings and needs no model flag. If you plan to opt the
controller in to a version 2 model policy, add `--model-flags`. The outcome and exit code then
come from a separate check that help lists `--model` and `--effort`, with its own checked
version. The normal result is still shown and may stay INCOMPLETE. A PASS covers help text
only. It never shows that a session accepts, applies or serves a model or effort.

## 2. Prepare

This creates a repository with a deliberate bug, a private policy and the controller state.
Nothing runs yet. The policy allows local commits and local integration only.

```bash
umask 077
PILOT="$(cd "$(mktemp -d)" && pwd -P)"
CTL="$SRC/.claude/skills/delivery/scripts/controller.py"
export PILOT CLAUDE_BIN PYTHONDONTWRITEBYTECODE=1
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
cat > "$PILOT/check_report.py" <<'EOF'
import os
import sys

sys.path.insert(0, os.getcwd())
from report import summary

assert summary([2, 3]) == 'total 5', summary([2, 3])
EOF
git -C "$PILOT/repo" add -A
git -C "$PILOT/repo" commit -q -m "test: pilot origin with a known bug"

python3 - <<'EOF'
import json, os, sys
pilot = os.environ['PILOT']
python = os.path.realpath(sys.executable)
policy = {
    'version': 1, 'repository': f'{pilot}/repo',
    'profiles': [{'id': 'claude-1', 'provider': 'claude', 'executable': os.environ['CLAUDE_BIN'],
                  'config_dir': None, 'roles': ['implement', 'review']}],
    'auto_route': False, 'execution_enabled': True, 'background_enabled': False,
    'max_parallel': 1, 'review_reserve': 0,
    'limits': {'max_attempts': 2, 'attempt_seconds': 600, 'max_total_seconds': 3600,
               'max_no_progress': 2, 'max_cost_usd': None},
    'allowed_checks': {'calc': [python, '-B', '-m', 'unittest', '-q', 'test_calc'],
                       'report': [python, '-B', f'{pilot}/check_report.py']},
    'effects': ['commit', 'integrate'], 'delivery': None, 'instruction_paths': []}
with open(f'{pilot}/policy.json', 'x') as handle:
    json.dump(policy, handle, indent=2)
EOF
python3 "$CTL" init --policy "$PILOT/policy.json" --state "$PILOT/state"
```

`config_dir` is `null`, so the controller uses `$CLAUDE_CONFIG_DIR` or `~/.claude`, checks
that it exists and records the path. It does not read what is inside.

Confirm that the check can catch the bug before you trust it. This command must fail.

```bash
(cd "$PILOT/repo" && python3 -B -m unittest -q test_calc)
```

## 3. Plan and approve

The plan has a simple fix and a change across two files that depends on it. Read it, then
approve it. Your approval covers this exact plan through its digest. If you change the
plan, you need a new digest and a new approval.

For a plan with a material decision, get the explicit position of both Codex and Claude
first. The controller does not check that. If they still disagree after one round of
evidence, leave the plan unsubmitted and decide yourself. This pilot plan has no such
decision.

```bash
BASE="$(git -C "$PILOT/repo" rev-parse HEAD)"
export BASE
python3 - <<'EOF'
import json, os
pilot = os.environ['PILOT']
plan = {
    'version': 1, 'id': 'pilot-1', 'objective': 'Fix add and build a report on top of it.',
    'input_revision': 'pilot-guide', 'base_sha': os.environ['BASE'],
    'tasks': [
        {'id': 'fix-add', 'objective': 'Make add return the sum of its arguments.',
         'kind': 'bugfix', 'depends_on': [], 'write_scope': ['calc.py'], 'resources': [],
         'checks': ['calc'], 'acceptance': ['add(2, 3) returns 5']},
        {'id': 'add-report',
         'objective': 'Add report.py with summary(numbers), which adds the numbers with '
                      'calc.add and returns text such as "total 5". Add test_report.py '
                      'covering an empty list and several numbers.',
         'kind': 'feature', 'depends_on': ['fix-add'],
         'write_scope': ['report.py', 'test_report.py'], 'resources': [],
         'checks': ['calc', 'report'],
         'acceptance': ['summary([2, 3]) returns "total 5"', 'summary([]) returns "total 0"',
                        'test_report.py covers both cases']}]}
with open(f'{pilot}/plan.json', 'x') as handle:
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
```

## 4. Try to break the approval

Both commands must end with `FAIL` and exit 1, and neither may queue anything. The first
changes the plan after approval. The second asks to push although the policy has no
delivery target.

```bash
sed 's/Fix add and/Rewrite add and/' "$PILOT/plan.json" > "$PILOT/plan-changed.json"
python3 "$CTL" submit --state "$PILOT/state" --plan "$PILOT/plan-changed.json" --authority "$PILOT/authority.json"

sed 's/"integrate"/"integrate", "push"/' "$PILOT/authority.json" > "$PILOT/authority-push.json"
python3 "$CTL" submit --state "$PILOT/state" --plan "$PILOT/plan.json" --authority "$PILOT/authority-push.json"
```

Now queue the approved plan and look at the state. The status must show one pending request
and no attempts.

```bash
python3 "$CTL" submit --state "$PILOT/state" --plan "$PILOT/plan.json" --authority "$PILOT/authority.json"
python3 "$CTL" status --state "$PILOT/state"
```

## 5. Run

This starts real Claude sessions with your account, one at a time. Each task gets at most
two attempts per role.

```bash
python3 "$CTL" run --state "$PILOT/state" --once
```

With `--once` the command returns when nothing more can progress. Without it, `run` keeps
waiting for new requests until you stop it.

| Outcome | Exit | Meaning here |
| --- | --- | --- |
| PASS | 0 | Both tasks and the combined result passed their checks and a fresh review |
| FAIL | 1 | A check or review failed on the combined result, or a task used up its attempts |
| INCOMPLETE | 2 | Work is waiting, held or stopped. `status` and the messages name the reason |

Claude keeps its own permission rules. If your settings do not let a non-interactive
session edit files, the attempt is recorded as a permission problem and the run ends
INCOMPLETE. The run output and `status` then name the waiting task and the attempt. They name
the denied tool only when the attempt log proves it.

Run `stop` first. Decide in your own Claude settings whether to allow edits, and prove the
change with the edit probe above. Only then queue
`refresh-profile --state "$PILOT/state" --profile claude-1 --actor owner`, resume and run again.
The refresh grants nothing by itself. The controller never adds a flag to skip permissions.

## 6. Accept the result yourself

An exit code of 0 is a claim to verify. Read the recorded candidate and test it in a
separate clone.

```bash
python3 "$CTL" status --state "$PILOT/state" --json > "$PILOT/status.json"
RESULT="$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["status"]["candidates"][-1]["result"])' "$PILOT/status.json")"
git clone -q --no-checkout "$PILOT/repo" "$PILOT/accept"
git -C "$PILOT/accept" checkout -q --detach "$RESULT"
git -C "$PILOT/accept" diff --stat "$BASE" "$RESULT"
(cd "$PILOT/accept" && python3 -B -m unittest -q test_calc test_report && python3 -B "$PILOT/check_report.py")
```

Accept only when all of these hold.

- The last candidate in `status.json` has `current` true and `stage` equal to `accepted`,
  and its `result` is the SHA you tested.
- `evidence` holds passing check and review entries for both tasks and for the candidate.
- `owned_work` lists no unresolved attempts or effects.
- The diff touches `calc.py`, `report.py` and `test_report.py` only.
- `main` in `$PILOT/repo` still points at `$BASE`.

Then ask for a fresh review by a person or a new session that wrote none of the change. Give
it the plan, `$BASE`, `$RESULT` and the diff before any summary. A review covers that exact
SHA. If the result changes, the review is stale and must be done again.

Write the verdicts in a completion record and check it. The format is in
[outcome.md](../.claude/skills/delivery/references/outcome.md). This tool uses exit 3 for
INCOMPLETE.

```bash
python3 "$SRC/.claude/skills/delivery/scripts/outcome.py" check "$PILOT/outcome.json"
```

## 7. Stop and recover

To stop a run, press Ctrl-C once and wait for it to end, or use a second terminal. In a
second terminal, set `SRC`, `CTL` and `PILOT` again with the directory printed in step 2.

```bash
python3 "$CTL" stop --state "$PILOT/state"
```

The stop is saved, so a restart does not undo it. The run settles its own work and ends
INCOMPLETE. A second Ctrl-C ends the process at once and leaves work to settle later. Use
the same sequence after a crash or a closed terminal.

```bash
python3 "$CTL" stop --state "$PILOT/state"
python3 "$CTL" recover --state "$PILOT/state"
python3 "$CTL" status --state "$PILOT/state"
```

Continue only when `recover` ends with PASS and the status shows no unresolved attempts or
effects.

```bash
python3 "$CTL" resume --state "$PILOT/state"
python3 "$CTL" run --state "$PILOT/state" --once
```

If `recover` ends INCOMPLETE, something could not be shown to have ended. Leave the pilot
directory in place and look at the named attempt or effect. Do not edit the ledger, delete
worktrees or signal processes by name.

## 8. Ten situations and how to test them

Each row names a control that needs no account. The tests use synthetic CLIs in disposable
directories. Run one from the checkout with its file and test name. The tests need the
packages in `codex/requirements.txt`, and an engine test can take a few minutes.

```bash
cd "$SRC" && python3 -m unittest discover -s tests/codex -p test_controller_engine.py -k test_crash_restart_settles_owned_work_before_retry -v
```

| Situation | What must happen | Try it in the pilot | Existing test |
| --- | --- | --- | --- |
| Simple change | Accepted only after its check and a fresh review | Task `fix-add` | `test_controller_ledger.py` `test_single_profile_implements_then_reviews_through_separate_gates` |
| Change across files | Dependent work starts from the accepted fix and the combined result gets its own review | Task `add-report` | `test_controller_engine.py` `test_parallel_disjoint_tasks_dependency_and_whole_result_gate` |
| Deliberate bad change | The defect is caught even when each part passes alone | The failing check in step 2 | `test_controller_engine.py` `test_individually_passing_tasks_with_wrong_integration_are_not_accepted` |
| Failing test | The check is recorded as FAIL | Commit a wrong value in `$PILOT/accept` and rerun its checks | `test_controller_checks.py` `test_nonzero_exit_is_fail` |
| Missing evidence | INCOMPLETE, and never a pass | Run `outcome.py` on a record with an empty `assessment` list | `test_controller_checks.py` `test_inspection_is_read_only_and_missing_receipt_never_passes` |
| Interruption | Owned work settles before any retry | Step 7 during a run | `test_controller_engine.py` `test_crash_restart_settles_owned_work_before_retry` |
| CLI or account unavailable | Recorded as availability, with no code failure counted | Step 1 with a path that does not exist gives INCOMPLETE | `test_controller_engine.py` `test_unavailable_profiles_route_to_next_useful_profile` |
| Disagreement | Dependent work waits for the owner | Leave the plan unsubmitted, as step 3 says | `test_delivery_agreement.py` `test_canonical_procedure_is_complete` |
| Stale review | A changed result needs new checks and a new review | Change `result.id` in the completion record and check it again | `test_controller_ledger.py` `test_a_changed_contribution_or_integrated_result_holds_and_supersedes_the_candidate` |
| Publication | Refused without a target, authority and a Codex review | The push request in step 4 | `test_controller_ledger.py` `test_a_claude_review_accepts_locally_but_never_publishes` |

The disagreement test checks that the written procedure is complete. No code detects a
disagreement for you.

### Budget for the ten situations

The existing tests in the last column start no model session. If you also try situations with
real sessions, decide the budget first and write it down.

- Set `max_attempts`, `attempt_seconds`, `max_total_seconds` and `max_no_progress` in the policy
  of each pilot. Step 2 uses 2 attempts, 600 seconds, 3600 seconds and 2.
- These limits apply to one plan. Nothing adds up the ten situations, so choose a total number
  of sessions and a total time yourself and stop when you reach either.
- A denied, quota or sign-in failure does not use up `max_attempts`, but each launch counts
  toward the launch limit of its role. With one profile that limit is twice `max_attempts`.
- No monetary cap is enforced. `max_cost_usd` accepts only `null` and cost is not measured, so
  watch the usage page of your own account.
- Read the `status` text after every run that is not PASS. Run `stop` when the same hold
  returns, when the cause is unknown or when the budget is spent. Do not raise a limit to get
  past a hold.

## 9. Publication is a separate decision

A passing pilot does not authorize a push, a pull request or a merge. Publishing needs a new
policy with a fixed delivery target, a new authority that names each external effect, and a
Codex review of the exact combined result. Read *Publication and merge* in the
[controller guide](PERSISTENT-DELIVERY.md#7-publication-and-merge) and get the owner's
explicit approval first. Release and deployment are outside the controller.

## 10. Clean up

```bash
python3 "$CTL" stop --state "$PILOT/state"
python3 "$CTL" cleanup-workspaces --state "$PILOT/state" --plan-id pilot-1 --actor owner
python3 "$CTL" status --state "$PILOT/state"
```

Save any logs you want to keep. When the status shows no unresolved attempts or effects,
delete the pilot directory. Check the printed path first.

```bash
echo "$PILOT"
rm -rf "$PILOT"
```
