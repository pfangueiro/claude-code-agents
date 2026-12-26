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

## What the report shows

| Question | Reported evidence |
|---|---|
| Quality | Passed, failed and unavailable trials with totals, results per task and paired outcomes |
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

## Outcomes

| Outcome | Exit | Meaning |
|---|---|---|
| PASS | 0 | Applicable evidence is complete and no guided, coordinated or controller-assisted trial failed |
| FAIL | 1 | One of those trials failed, or a result was altered or contradicts itself |
| Usage error | 2 | The manifest is invalid and nothing was compared |
| INCOMPLETE | 3 | A result, trial or matching condition is missing |

FAIL takes precedence and the report still lists each gap. Baseline failures are shown as
observations. PASS does not mean that guidance helped. Read the paired outcomes for that question.

Common reasons and next steps

- `stale-harness`, `stale-evidence` or `stale-corpus` means the evaluator files changed after the
  run. Repeat the run, or compare from the checkout that produced it.
- `result-sha256-mismatch` means the file differs from its pin. Recover the original or repeat the
  run. Do not replace the pin to clear the message.
- `result-totals-inconsistent` or `result-row-inconsistent` means the file contradicts itself.
  Discard it.
- `different-tasks`, `different-trial-counts`, `different-timeouts` or `different-grader-python`
  means the runs used different settings. Repeat one run with the settings of the other.
- `unavailable-trials` means some trials gave no gradable answer. Their pairs are excluded and
  counted. Fix the cause and repeat the whole run in a new directory.

## Before you draw a conclusion

- The seven tasks are small and synthetic. They do not represent your production work.
- Variant names are your declaration. A digest shows that a file stayed the same after pinning and
  cannot show who produced it.
- Report the outcome, counts and denominators together. State the unknown values.
- Use a new corpus version or fresh tasks after tuning guidance on these results.
- Keep raw logs, instructions and adapters private. The report omits file paths and prints adapter
  names, models, your reasons and your sources. Check those before you share it.
