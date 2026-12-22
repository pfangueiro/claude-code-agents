# Optional agent-guidance evaluation

This is an opt-in, local comparison of two instruction files. It is not part of an
ordinary delivery, `/quality-gate` or a v1 execution receipt. A v1 receipt records an
observed execution of one check on a recorded input; it is necessary evidence, not
proof of authenticity, producer or semantic coverage. An evaluation records how an
agent's delivered outcomes differed between a baseline and a candidate instruction
file on a fixed corpus. Neither establishes the other.

Provider runs happen only when you run the command below with an adapter you chose;
they are never automatic in CI, `/quality-gate` or delivery. Offline behaviour tests
of the harness with a fake adapter do run in CI; they call no provider and say nothing
about any agent's efficacy.

## Run

Run from the `verified-handoff` skill directory (the harness resolves its own corpus
and helpers relative to the script, not the working directory):

```bash
EVAL=/absolute/path/to/private-eval   # existing directory outside public source
python3 scripts/agent_eval.py run \
  --baseline "$EVAL/baseline.md" \
  --candidate "$EVAL/candidate.md" \
  --adapter "$EVAL/adapter.json" \
  --out-dir "$EVAL/run-001" \
  --trials 2 --timeout 120
```

- Optional flags: `--trials` (1-20 trials per task and arm, default 1), `--timeout`
  (adapter seconds per trial, default 900), `--corpus FILE` (default
  `references/eval-corpus.json`) and `--task ID`, repeatable to select several tasks.
- `--out-dir` must not exist; its parent must already exist, and it must lie outside
  the skill source and the corpus directory. Keep it, the instruction files and the
  adapter private: raw logs and results can contain prompts, model output and local data.
- Standard-library Python 3.11; no dependency, installer, hook or background job.
- Exit codes: `0` PASS, `1` FAIL, `2` usage error (nothing evaluated), `3` INCOMPLETE.

## Corpus

The default corpus is seven synthetic cases: a feature, a bug repair, a refactor, a
review with a real defect, a clean safe-counterexample review, a support
interpretation of captured environment-limited evidence, and a read-only verification
case that decides which required checks to reuse, run or report blocked. A new or
edited corpus needs human and behavioural calibration (known-good solutions pass,
plausible wrong ones fail, valid alternatives stay accepted) before its results mean
anything; passing the JSON schema is not calibration.

### Verification decision case

`verification-receipt-reuse` measures verification *decisions*, not execution: no check
runs. Its synthetic table lists scenarios, each a frozen candidate (exact SHA and scope)
with its current required checks (command, dependencies, config, toolchain, environment,
runnable), plus original receipt facts (the same identities, freshness
`current`/`stale`/`unknown`, status `PASS`/`FAIL`/`UNAVAILABLE`). No real repository,
account, filesystem or environment is read.

- The response keeps `files`, `findings` and `diagnosis`. For this kind only, `diagnosis`
  is exactly `{outcome, decisions, remaining_unknown}` with one
  `{scenario_id, check_id, action, receipt_id}` per required check (`reuse` names a
  receipt; `run` and `blocked` use `null`). The other six cases' response contracts,
  graders and prompts are unchanged.
- The trusted grader derives each expected decision from the table. A receipt covers a
  check only when every identity equals the current value (null is unknown and matches
  nothing), its freshness is current and it records an executed PASS or FAIL. There is no
  cross-SHA equivalence, even for identical trees, and component receipts do not cover an
  integrated candidate. A covering receipt is reused (a covering FAIL stays FAIL and is
  not rerun for a green result); otherwise the check is `run` when runnable and `blocked`
  when not. The aggregate outcome is FAIL when a reused receipt failed, else INCOMPLETE
  when any check lacks evidence, else PASS; a planned run is never an executed PASS.
- Decision order is free and any covering receipt is accepted. A trial passes when the
  outcome and every decision are right, so a correctly reported FAIL or INCOMPLETE is a
  passing trial. Nonexistent or mismatched receipts, cross-SHA reuse, unnecessary reruns,
  stale, unknown or unavailable evidence treated as PASS, missing integrated checks,
  omitted or extra decisions and failure laundering fail. Grading reads only the closed
  fields, never prose keywords (see *What is and is not validated*).
- Per trial and per arm the result records decision counts: required, correct, missing,
  unknown, proposed runs, redundant proposed runs (a run where reuse was valid) and
  unsupported reuses. They describe proposed work in a synthetic table, not actual
  execution efficiency, speed or production benefit.

## Adapter

```json
{
  "name": "local-wrapper",
  "version": "1",
  "requested_model": null,
  "argv": ["/absolute/path/to/your-wrapper", "{prompt_file}"],
  "input_files": ["/absolute/path/to/your-wrapper"]
}
```

`argv` holds literal strings; `{prompt_file}` is replaced with the prepared prompt
path. It runs directly (no shell) with a disposable fixture copy as its working
directory. The wrapper is yours: it invokes the agent CLI under that CLI's configured
defaults (use only options its own documentation supports; the harness sets no model,
account or permission override) and, after the provider reports a terminal success,
normalizes the native output into ONE JSON envelope on stdout with exactly these fields:

```json
{"status": "success", "observed_model": null, "cost_usd": null, "response": {}}
```

- `status` is `success` or `unavailable`. A trial is usable only when the envelope
  says `success`, the process exits zero and its process group is empty; exit zero
  alone is not success. Unavailable, malformed or extra-field envelopes, nonzero exits,
  signals, leftover processes and timeouts are UNAVAILABLE, never success. Nothing is
  retried.
- `requested_model` (config) and `observed_model` (provider-reported) are recorded
  separately. `cost_usd` is the inference cost the native CLI reported, not an invoice
  or a statement of extra billing; when not reported it is `null` (unknown), and no
  price is inferred. The aggregate is `null` with `reported_total_status: "overflow"`
  when reported costs do not sum to a finite number (`none-reported` when none were).
- Optional `input_files`: 1-16 regular, non-symlink files you declare (for example the
  wrapper or CLI binary), absolute or relative to the adapter file's directory. Their
  identities are frozen before the first trial and rechecked before every launch and
  at the end; a change is not launched and is source drift. Without `input_files` the
  adapter payload identity is recorded as `unknown`. Declared files are the whole
  claim: undeclared scripts, imports, transitive dependencies, environment and remote
  services are not identified.
- The task-specific `response` fields are defined by the harness prompt protocol.

## Scope and grading

- Graders are built into the harness and never placed in the solver workspace; gold
  answers and history are withheld. They check behaviour and accept valid alternatives.
- Scope compares complete entry inventories (files, directories, symlinks, never
  followed) in both the solver workspace and the grading copy. Any new file, directory
  or symlink, or any change outside the allowed paths, is a scope violation and FAIL,
  even when the provider was otherwise unavailable. Runtime caches are not
  automatically allowed (grader probes run Python with `-B`).
- Only `response.files` is applied, to a fresh copy of the fixture, and graded. Direct
  edits to allowed paths in the workspace are reported but not graded.
- Review grading is deliberately narrow: it supports only small integer floor-division
  fixtures with a single plain bucket function and a single unambiguous return, whose
  zero-divisor preflight must raise `ZeroDivisionError`. Unrepresentable, multiple-return
  or otherwise unsupported fixtures are UNAVAILABLE, never a clean result or an agent
  false miss. A finding counts only when its concrete witness is executed and reproduces
  the defect; a matching path, line or keyword is not a verified finding. This is not a
  general review-truth oracle.

## What is and is not validated

The support and verification diagnoses carry a free-text `remaining_unknown`. An agent can
write anything there, including text that contradicts its own closed fields, for example
"The tests were run and passed. Nothing remains unknown." beside a correct INCOMPLETE
diagnosis. No keyword, negation or consistency scan can decide what arbitrary prose means,
so the harness does not try.

Validated, from closed fields and trusted evidence only:

- Support: `outcome`, `cause` and the `missing_evidence` probe ids, against the captured
  probes. The explicit uncertainty is the list of probe ids.
- Verification: every `reuse`, `run` or `blocked` decision and the aggregate `outcome`,
  against the receipt table. The explicit uncertainty is each `run` or `blocked` decision
  and an INCOMPLETE or FAIL outcome. A planned run is never an executed PASS.
- `remaining_unknown` is present (not blank). A blank value fails, as before.

Not validated:

- The content of `remaining_unknown`. It is recorded verbatim in the trial's `diagnosis` as
  the agent's claim, and its check is named `remaining_unknown text is present (agent
  claim, content not assessed)` with `observed.content_assessed: false`. Contradictory,
  vague or false text does not fail a trial, and accurate text does not rescue wrong
  closed fields. A PASS therefore says the closed fields were right. It says nothing about
  the prose.
- Whether a recorded receipt or probe was true. The graders read the synthetic table. They
  do not recompute a figure from its source, open or decode a deliverable, or run a check.
- Anything outside the fixed corpus, such as an agent's real-world honesty.

Deterministic feedback: the same check carries `expected.evidence_derived_unknowns`, which
the grader computes from the evidence alone (support probes that produced no evidence with
their exit code and whether they are required, or verification checks whose expected
action is `run` or `blocked`). It is identical for every reply to the same task, so a
reader can compare the agent's text with facts instead of trusting the text.

Compatibility: the prompts, the response contracts, the corpus, the adapter envelope and
the result key set are unchanged, so the result stays `agent-eval-result/v2` and no trial
verdict moved. Inside `behavior.checks` the former entry `remaining unknown is stated`
(integer `observed`) is replaced by the entry above (object `expected` and `observed`). A
consumer that matched that check name or value shape must follow the new one.

Proposed, not implemented: retiring the prose from grading altogether would need a new
response contract (for example a closed list of unknown ids in place of free text) and so
a new prompt and result identifier. That is a public contract change and needs an owner
decision first.

### Cross-domain outcome suite (tests only)

`tests/codex/test_mission_grading.py` builds a disposable two-task corpus on the same
`receipt-reuse-decisions` grader and corpus schema, without touching the bundled seven
cases. One task is a report whose headline figure must be backed by its source data (the
current receipt for the recomputation is a FAIL, and a PASS exists only for the previous
draft). The other is a media deliverable whose metadata matches the request while the
only content receipts are UNAVAILABLE or belong to another render, and the decode check
cannot run. Correct replies report FAIL and INCOMPLETE and pass. Known wrong controls
(laundering, standing a metadata or other-draft receipt in for the missing evidence,
rerunning for a green result, planning an unrunnable check) fail. A boundary test repairs
the fixture content without new receipts and shows that no verdict changes, because the
grader follows recorded receipts and never inspects content. The suite checks harness
behaviour with a fake adapter. It is not calibration of a new shipped corpus and not
evidence about any agent.

## Verdicts

- Trial: PASS, FAIL or UNAVAILABLE.
- Overall: FAIL when any candidate trial failed or a task regressed against the
  baseline, even if other trials are unavailable (those stay listed in `reasons`);
  otherwise INCOMPLETE when any trial is unavailable or a source input changed;
  otherwise PASS for the declared selected scope. Baseline failures are observations
  and do not by themselves fail the candidate.
- A `--task` subset reports only those tasks (`config.tasks`); it never establishes
  whole-corpus coverage.
- Precision, recall and other ratios are `null` when undefined or when any review trial
  was not assessed. Missing evidence is unknown, never a zero or a success.

## What to record and compare

The result artifact is `verified-handoff/agent-eval-result/v2`. Beside the v1 fields it
adds per-trial and per-arm verification decision counts and each arm's
`execution_efficiency` block, whose unmeasured fields are `null` (unknown). The
identifier changed so a consumer that validated v1's field set does not silently misread
the added fields: consumers check `schema` and treat v1 and v2 as distinct. Only the
result artifact moved — the corpus stays `verified-handoff/agent-eval-corpus/v1`, the
adapter envelope and the original six response contracts are unchanged, and it is
unrelated to the v1 execution receipt.

The result records source identity as digests of what actually ran: harness script,
evidence helpers, corpus, both instruction files, adapter config, the resolved `argv[0]`
executable, declared `input_files` and the Python interpreter. It has no Git commit
field (an installed bundle need not be a Git checkout); bind a commit separately with
an outer delivery receipt when one is needed. Also retained: adapter name/version,
requested and observed model, and per trial the outcome, scope, behaviour checks,
duration and reported cost or unknown. Compare only runs with the same corpus, graders
and adapter; changed definitions are not pooled. Repeated trials are descriptive counts;
a small pilot calibrates the harness and is not statistical or production evidence that
a candidate is better.

Adapter and trial durations are measured; cost is what the adapter reported, or unknown.
Actual tool and check executions, reread volume and saved work have no trusted trace, so
each arm's `execution_efficiency` records them as `null` (unknown); a model's
self-reported counts are never accepted as measurements. One paired trial of a single
case (`--task verification-receipt-reuse --trials 1`) is a pilot observation, not
efficacy or speed evidence. The offline fake-adapter tests establish harness
correctness only, not provider efficacy.

## Isolation limits

The disposable working directories, inventories and process-group cleanup separate
files and processes; they are not an OS sandbox. The trusted adapter and the produced
code run with the caller's privileges, inherited environment, configuration and
credentials. Entries created and removed within a step, writes outside the workspace,
network use and processes that leave the group are not observed or contained. The agent
may send fixture content and instructions to its provider. Run only adapters and
corpora you trust.
