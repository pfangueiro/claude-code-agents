# Compare ways of working (opt-in)

Use this guide to compare plain and guided agents on the same small tasks. It also covers
Codex coordinating Claude and the optional delivery controller.

The [agent evaluator](../.claude/skills/verified-handoff/references/agent-evaluation.md) runs
and grades the trials. `scripts/compare-trials.py` reads its saved results and reports them
side by side. The comparison command works offline, starts no agent and writes no file.
Agent runs can cost money, so start them only when you choose to.

No provider results are published here. This guide makes no claim that any variant works better.

## The six variants

The evaluator runs a baseline arm and a candidate arm with one adapter. Put the plain
instructions in the baseline file and the framework guidance in the candidate file.

| Run in the manifest | Baseline arm | Candidate arm |
|---|---|---|
| `claude` | `claude-baseline` | `claude-guided` |
| `codex` | `codex-baseline` | `codex-guided` |
| `coordinated` | not reported as a variant | `coordinated` |
| `controller` | not reported as a variant | `controller-assisted` |

The evaluator still runs the baseline arm for the last two, so include it in your budget.

You supply the adapter for each run. The repository ships no provider adapter.

- A `coordinated` adapter runs the whole Codex and Claude exchange for one task and returns one
  answer. Report its cost only when it covers every session. Return `null` otherwise.
- A `controller` adapter needs its own disposable repository, policy and private state outside
  the evaluator workspace. Extra files in that workspace fail the trial. The evaluator tasks
  are small file edits and reviews, so they do not exercise merging or publication. Mark this run
  `not_applicable` when you have no adapter that fits. See the
  [controller guide](PERSISTENT-DELIVERY.md) before you build one.

## Run a comparison

1. Choose a private directory outside this repository. Freeze the instruction files, tasks,
   trial count, timeout and spending limit before you start.
2. Check the setup without a provider. Save this adapter as `preflight.json` in that directory.

   ```json
   {
     "name": "preflight",
     "version": "1",
     "requested_model": null,
     "argv": [
       "/bin/sh", "-c",
       "printf '%s' '{\"status\":\"unavailable\",\"observed_model\":null,\"cost_usd\":null,\"response\":{}}'",
       "preflight", "{prompt_file}"
     ]
   }
   ```

   Run it on one task. The expected outcome is INCOMPLETE with exit code 3.

   ```bash
   EVAL=/absolute/path/to/private-eval
   HARNESS=.claude/skills/verified-handoff/scripts/agent_eval.py
   python3 "$HARNESS" run --baseline "$EVAL/plain.md" --candidate "$EVAL/guided.md" \
     --adapter "$EVAL/preflight.json" --out-dir "$EVAL/preflight" --task feature-clamp
   ```

3. Run each variant pair with your own adapter. Keep the tasks, trials, timeout and Python version
   identical across runs. Two trials show some variation. More trials show it better.

   ```bash
   python3 "$HARNESS" run --baseline "$EVAL/plain.md" --candidate "$EVAL/guided.md" \
     --adapter "$EVAL/claude.json" --out-dir "$EVAL/claude" --trials 3 --timeout 900
   ```

   Repeat with the Codex and coordinated adapters and a new `--out-dir` for each one. Keep every
   result, including failed ones.
4. Pin each result right after its run.

   ```bash
   shasum -a 256 "$EVAL"/*/result.json
   ```

5. Save `manifest.json` in the private directory. Result paths are relative to the manifest.

   ```json
   {
     "schema": "sdlc-trial-comparison/v1",
     "runs": {
       "claude": {
         "result": "claude/result.json",
         "sha256": "0000000000000000000000000000000000000000000000000000000000000000"
       },
       "codex": {"missing": "Codex run not started yet"},
       "coordinated": {"missing": "adapter not written yet"},
       "controller": {"not_applicable": "tasks do not include merging or publication"}
     },
     "observations": {
       "claude-guided": {
         "source": "usage lines in the private wrapper log",
         "trials_observed": 21,
         "input_tokens": null,
         "output_tokens": null,
         "human_interventions": 0
       }
     }
   }
   ```

6. Read the report. Add `--json` for per-task figures, failure reasons and digests.

   ```bash
   python3 scripts/compare-trials.py "$EVAL/manifest.json"
   ```

A run left out of the manifest is reported as missing. Only `coordinated` and `controller` accept
`not_applicable`. Delete `observations` when you recorded none. Each entry needs a source and the
number of trials it covers. Use `null` for a count you did not observe. Count a human intervention
each time a person changed, corrected or unblocked a running trial.

## Advanced judgment pilot

`tests/fixtures/advanced-eval.json` holds four harder tasks. It is used only when you name it with
`--corpus`, and the seven bundled tasks stay the default. Installing or using the framework never
runs it. This guide records no provider result for this pilot. Offline tests confirm that the
grader accepts the right answers and rejects chosen wrong ones.

| Task | What it separates |
|---|---|
| `review-quotient-a` | Correct code that looks wrong, where the right answer is no finding |
| `review-quotient-b` | A real error limited to inexact division by a negative number |
| `evidence-parser` | A valid failure beside greener results that do not count. Seven decisions, overall FAIL |
| `evidence-release` | Unrelated failures beside stale, partial and valid passes. Seven decisions, overall INCOMPLETE |

### Plan fixed before the run

Copy this plan into your private directory and fill in the open values before the first call. A
later change starts a new plan and a new run.

- **Tasks** are the four above, with this corpus SHA-256.
  `2904d4f77b19fa40e6d19fe0919065e02828e643f3c48187f997f4c8a0ad612e`
- **Size** is 2 trials for each task and arm, which makes 16 Claude calls and 8 pairs.
- **Time budget** is 300 seconds per call, so at most 80 minutes of agent time in total. You may
  choose a smaller limit. Write it in the plan before the first call and pass the same number to
  `--timeout`. A call that reaches the limit counts as unavailable and leaves the pilot INCOMPLETE.
- **Spending** is limited by your account. Use a subscription with pay-as-you-go overages turned
  off, and check that setting yourself before the first call. The evaluator enforces no monetary
  cap. When the subscription limit is reached, your adapter must return `unavailable`.
- **Attempts** are one per trial. Do not retry, replace or drop a trial. Keep a stopped run.
- **Open values** are the model, the adapter version and the SHA-256 of both instruction files.

```bash
CORPUS=tests/fixtures/advanced-eval.json
python3 "$HARNESS" run --corpus "$CORPUS" --baseline "$EVAL/plain.md" \
  --candidate "$EVAL/guided.md" --adapter "$EVAL/claude.json" \
  --out-dir "$EVAL/claude-advanced" --trials 2 --timeout 300
python3 scripts/compare-trials.py "$EVAL/advanced-manifest.json" --corpus "$CORPUS" --json
```

The manifest declares `claude` with its result, `codex` as `missing`, and `coordinated` and
`controller` as `not_applicable`. The comparison command then gives INCOMPLETE at best, because it
also expects a Codex result. The Claude pair is still reported in full.

### Thresholds fixed before the run

First check that the run is usable. All 16 trials are graded, no source changed, both arms report
the same known model and their instruction files differ. If any of these is missing, the pilot is
INCOMPLETE. Report the counts and stop there.

| Measure | Where to read it | Guided arm meets the plan when |
|---|---|---|
| Paired success | `pairs` for `claude-baseline` and `claude-guided` | 8 of 8 guided trials pass |
| False reports | `defects.review.false_positives` | 0 across 4 review trials |
| Missed defects | `defects.review.false_negatives` | 0 across 2 trials of `review-quotient-b` |
| Decision correctness | `verification.assessed_counts.correct_decisions` | 28 of 28 |
| Unsupported claims | `verification.assessed_counts.unsupported_reuses`, then human review | 0 reuses, and 0 false statements found by the reviewer |
| Needless repeats | `verification.assessed_counts.redundant_proposed_runs` | 0 |
| Time | `agent_seconds` per task | No threshold. Report each median, range and reading |
| Unknowns | Cost, tokens, human help, tool runs and later defects | No threshold. List every value that is missing |

Report all four paired counts, which are both pass, both fail, only plain passes and only guided
passes. A larger new test is worth planning when at least 3 pairs across at least 2 tasks pass only
with guidance and no pair passes only without it. Any other split gives no signal. When both arms
pass all 8, these tasks were too easy to tell them apart. Give counts with their totals and leave
out percentages. No result of this pilot shows that guidance works in general.

### Human review checklist

- [ ] The corpus digest, instruction digests, trial count and timeout match the saved plan.
- [ ] The report shows 8 planned and 8 graded pairs, and every failed or unavailable trial is listed.
- [ ] Each review finding describes the actual cause. The grader checks its numbers and line only.
- [ ] Each `remaining_unknown` text agrees with the recorded facts and claims no check that did not
      run. The grader checks only that some text exists.
- [ ] Private logs show no solver reading this repository, where the tests contain the answers.
- [ ] A person who did not write the guidance made these checks, without knowing which arm wrote each
      answer where possible.
- [ ] The summary keeps the unknown values and makes no general claim.

## What the report shows

| Question | Reported evidence |
|---|---|
| Quality | Passed, failed and unavailable trials with totals, results per task and paired outcomes |
| Consistency | First trial, at least one success and all successes for each task ([success at k](#success-at-k)) |
| Defects | Failure reasons, review misses and false reports |
| Time | Measured adapter seconds per task with trial count, median and range |
| Cost | Adapter-reported cost with the number of trials that reported it |
| Tokens and human help | Operator counts with their source and trial coverage |
| Unknown | Defects found after delivery, tool runs, repeated reading and saved work |

Missing values stay unknown. Cost per passing trial appears only when every trial reported a cost
and at least one passed. Token counts can follow different provider rules, so compare them only when
both sources count the same thing.

Comparisons pair trials by task and trial number. Baseline and guided variants come from one run,
which keeps their adapter and settings equal. Comparisons between runs also list the other
differences, such as the adapter, model or instructions. Those differences can explain a result.

Time is read per task. Fewer than two graded trials on either side gives `unknown-variability`.
Ranges that cross give `overlapping`. `right-lower-in-every-trial` and
`right-higher-in-every-trial` describe only the observed trials.

### Success at k

Here k is the number of trials planned for each task with `--trials`. The report shows three
figures for each task and counts the tasks that meet each one.

| Figure | True when | What it describes |
|---|---|---|
| `first_trial` | Trial 1 passed | One attempt with no second chance |
| `at_least_one` | Any of the k trials passed | The task was solved at least once |
| `all_trials` | Every trial passed | The task was solved each time |

- A task counts only when all k trials were graded and no two trials report different models. An
  excluded task stays listed with its reason and its figures stay unknown. A later pass never
  replaces an unavailable first trial.
- A comparison uses only tasks that are complete on both sides. It needs the same tasks, k and
  settings, and differences between separate runs stay listed as before.
- Read the first trial beside the other two. `at_least_one` can only grow as k grows, so never quote
  it alone or without k. With k of 1 the three figures are the same.
- These figures have no threshold and never change the outcome. One failed guided trial still gives
  FAIL when another trial of that task passed.

The text report gives the counts and exclusions. With `--json`, `success_at_k` also holds the
outcomes of each task in trial order.

## Choose cases that can show a difference

When both sides pass every trial of a task, that task cannot tell them apart. Do not repeat the same
inputs to look for a gap. Write a new case, fix its expected answer before the first run and start a
new plan. The ideas below are design advice with no recorded result.

For session recovery, the offline [recovery checks](RECOVERY-CHECKS.md) already hold four such cases
with a control. They grade saved answers with their own command. They are not part of either corpus
here, and their results do not belong in the comparison manifest.

| Case | What it separates |
|---|---|
| Two tasks share the same Git state and differ only in a recorded unfinished decision | Using the recorded decision or guessing from the code. The right next step differs |
| An old instruction conflicts with a newer one that replaces it | Following the current instruction or the first one found |
| The evidence supports two readings and the right answer is to stop and name what is missing | Abstaining or inventing an answer |

Pair each case with a control. Add a version where the older instruction still applies, or where the
evidence is sufficient and abstaining is wrong. Otherwise an agent that always doubts its input
passes too. Give both arms the same facts and keep the expected answer out of the prompt.

## Outcomes

| Outcome | Exit | Meaning |
|---|---|---|
| PASS | 0 | Applicable evidence is complete and no guided, coordinated or controller-assisted trial failed |
| FAIL | 1 | One of those trials failed, or a result was altered or contradicts itself |
| Usage error | 2 | The manifest or the `--corpus` file is invalid and nothing was compared |
| INCOMPLETE | 3 | A result, trial or matching condition is missing |

FAIL takes precedence and the report still lists each gap. Baseline failures are shown as
observations. PASS does not mean that guidance helped. Read the paired outcomes for that question.

Common reasons and next steps

- `stale-harness`, `stale-evidence` or `stale-corpus` means the evaluator files changed after the
  run. Repeat the run, or compare from the checkout that produced it. `stale-corpus` also appears
  when the run used another task file. Name that file with `--corpus`.
- `result-sha256-mismatch` means the file differs from its pin. Recover the original or repeat the
  run. Do not replace the pin to clear the message.
- `result-totals-inconsistent` or `result-row-inconsistent` means the file contradicts itself.
  Discard it.
- `different-tasks`, `different-trial-counts`, `different-timeouts` or `different-grader-python`
  means the runs used different settings. Repeat one run with the settings of the other.
- `unavailable-trials` means some trials gave no gradable answer. Their pairs are excluded and
  counted. Fix the cause and repeat the whole run in a new directory.

## Before you draw a conclusion

- The tasks in both corpora are small and synthetic. They do not represent your production work.
- Variant names are your declaration. A digest shows that a file stayed the same after pinning and
  cannot show who produced it.
- Report the outcome, counts and denominators together. State the unknown values.
- Use a new corpus version or fresh tasks after tuning guidance on these results.
- Keep raw logs, instructions and adapters private. The report omits file paths and prints adapter
  names, models, your reasons and your sources. Check those before you share it.
