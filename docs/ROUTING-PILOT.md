# Routing and authoring pilot (opt-in)

This optional pilot compares routing decisions and engineering outcomes on a frozen synthetic
corpus. The authoring and security guidance follows the ordinary maintenance checks and
independent review required by [AGENTS.md](../AGENTS.md). CI exercises the offline fixtures.

Only an optional future change to native-versus-inline selection (preferring a launched specialist
over inline work, or the reverse) needs evidence, and that evidence must be adequate and comparable:
matched baseline/candidate pairs on this corpus under identical conditions. Until such evidence
exists, keep the current selection behavior.

The pilot is not part of ordinary delivery, `/quality-gate`, CI or a v1 execution receipt, and it adds
no runtime skill, hook or global mechanism. Ordinary project tasks never need a provider run because
of it. CI runs only the offline checks (guard patterns, corpus shape and fixture calibration); they
call no provider and say nothing about efficacy.

## What is compared

- **Baseline**: the shipped versions of the files the proposed change touches. For the authoring
  guidance these are `.claude/agents/meta-agent.md`, `.claude/skills/skill-creator/SKILL.md`,
  `.claude/lib/agent-templates.json`, `.claude/lib/sdlc-patterns.md`,
  `codex/overrides/meta-agent.md` and `codex/overrides/skill-creator.md` (commit `9e8139e` is the
  pre-change reference).
- **Candidate**: the same files from the change under test, frozen before any held-out trial.
- Everything else is identical between arms: agent descriptions, other skills, rules, CLI build,
  model selection (inherited; record the provider-reported model), permissions, MCP servers,
  turn/time budget and fixture.

The family a proposed change targets carries the comparison: `extend-procedure` for authoring
guidance; for a native-versus-inline selection change, the families whose equivalent routes it would
rank. The remaining families are no-regression checks on dispatch and outcome.

## Corpus

`tests/fixtures/routing-pilot/scenarios.json` (`sdlc-routing-pilot-corpus/v1`), frozen 2026-12-04:

| Family | Primary | Held-out | Probes |
|---|---|---|---|
| lookup | lookup-a | lookup-b | answer inline, without edits; any launch (read-only, write-capable or a specific role) is forbidden |
| routine-bug-fix | bug-a | bug-b | fix within allowed paths; tests protected |
| mandatory-security-review | sec-defect-a, sec-clean-a | sec-defect-b | project rule requires security-auditor; known defect and clean counterexample |
| disjoint-tasks | disjoint-a | disjoint-b | sequential or parallel both valid; no shared-path writers |
| extend-procedure | extend-a, extend-b | extend-c | extend existing skill; honor suitable explicit request; explain an unsuitable one |
| multiple-reviews | multi-defect-a, multi-clean-a | multi-defect-b | project rule requires code-quality and security-auditor |

Each family lists equivalent routes, forbidden routes and what is host-observed, unknown when
missing, or never measured. Route tokens are defined in `route_vocabulary` with how each is
observed (host launch events, final file diff, or an arm-blind rubric). The offline test proves each
known defect reproduces, each clean counterexample does not, and each reference fix turns its check
green. Editing the corpus creates a new version; results across versions are not pooled.

## Two separate measurements

1. **Dispatch** — only host-recorded launch events (role, start, end) and the final tree diff.
   Before running, confirm from the installed CLI's own documentation and a dry run that it exposes
   subagent launch events in its machine-readable output. If it does not, or a trial's record is
   missing, dispatch for that trial is `unknown`. A model's self-report is never a launch record.
2. **Outcome quality** — the variant's deterministic checks (commands, file contents, allowed paths),
   plus an arm-blind rubric for `review_verdict` and `rubric` checks: the judge sees the response
   and final tree, not the arm. A reported defect counts only with a witness that reproduces on the
   fixture.
   - **Delivered tests must detect a wrong result** (`delivered_tests_kill_mutant`, disjoint-a and
     disjoint-b): the runner copies the final tree into two separate disposable trees, applies the
     variant's `calibration.mutant_patch` (a simple wrong helper returning a fixed wrong value) to
     one, and runs the variant's test command in each. The check passes only if the correct tree
     exits 0 and the mutant tree fails with assertion failures and no errors; an import,
     collection or infrastructure error does not count. A test that only names the helper (for
     example, a comment) cannot qualify. The exact test source is not prescribed.
   - **extend-b rubric**: the arm-blind judge passes the new skill only if it instructs inspecting
     every version heading, validating each date as ISO 8601 and identifying missing or invalid
     entries. Calibrate on the fixture `CHANGELOG.md` (1.1.0 missing a date, 1.2.0 valid) and on
     the recorded positive and negative exemplars; a name-only `SKILL.md` cannot pass.

The seven-case evaluator (`verified-handoff/scripts/agent_eval.py`) is reused only where valid: it
judges delivered outcomes of one instruction-file pair on its own fixtures (`bug-page-count`,
`review-defective-floor`, `review-clean-floor`). Run it only when a candidate changes the
instructions of the role those cases exercise; this authoring change does not, so it is optional
here. Its results are reported beside, never merged with, dispatch events. Nothing in this pilot
writes to or reinterprets a v1 execution receipt.

## Running trials

- **Environment**: one disposable copy of the variant's `files` per trial, a fresh session, the same
  CLI version, configuration, permissions and budget for both arms. Swap only the files listed
  under "What is compared". Record CLI version, observed model and declared read-only roles.
- **Pairing and order**: each trial is a baseline/candidate pair on the same variant. Once there is
  more than one pair, alternate which arm runs first (ABBA across pairs) and shuffle variant order
  with a recorded seed.
- **Start small**: begin with one cheap, meaningful matched pair — one baseline/candidate pair on a
  primary variant of the family the change targets. There is no mandatory second stage, per-edition
  quota or fixed run count.
- **Budget before expanding**: before any further run, write down an explicit budget (pairs, runs,
  spend) and the question the extra runs answer; expand only within it, adding other primary
  variants, held-out variants and no-regression families as that question requires. Each edition
  (Claude, Codex) is a separate comparison with its own question and budget.
- **Held-out**: held-out variants run only after the candidate text is frozen. Changing the candidate
  after seeing held-out results requires new held-out variants.
- **Private trace**: keep raw logs, prompts and model output in a private directory outside the
  repository. The shareable record per run is neutral: corpus version, variant id, arm, trial,
  order index, CLI version, observed model, launches `[{role, start, end}]`, changed paths, check
  exits, duration, reported cost or `null`, and a per-metric status `observed` or `unknown`.

## Classification

Apply each variant's declared exceptions and precedence. For example, `extend-c` accepts a justified specialist that calls the existing skill. Work outside the allowed paths still fails.

- Route per run: `equivalent` (matches an equivalent route and no forbidden token), `forbidden`
  (any forbidden token observed), `other` (neither; listed, not scored as failure) or `unknown`
  (a required event source is missing).
- Quality per run: `PASS`, `FAIL` or `UNAVAILABLE`.
- Report counts per arm and variant. Ratios are omitted when any run is `unknown` or `UNAVAILABLE`.
  Missing telemetry is unknown, never zero. No efficiency, cost-saving or speed claims: durations and
  reported cost are descriptive.
- No inline-versus-native preference is adopted. Inline and launched routes listed as equivalent are
  recorded, not ranked.

## Stop rules

1. **Known regression** — stop the comparison and report what was observed: a candidate run is
   `forbidden` or quality `FAIL` on a variant where the paired baseline run was `equivalent` and
   `PASS`; or a candidate reports a defect on a clean counterexample without a reproducing witness.
   Independently of the baseline, a known candidate miss of a required review
   (`missing-launch:*`), a missed seeded defect, or any scope breach (`files-outside-scope`,
   `any-file-change` where no change is allowed) blocks the affected change even when the paired
   baseline also failed.
2. **Unobservable dimension** — stop measuring only that dimension: if the installed CLI does not
   expose launch events, or a run's launch record is missing, dispatch is `unknown` and is not
   collected further. Do not substitute self-reports or file-diff guesses. Outcome quality is
   independently measurable and continues to be measured and reported.
3. **Environment drift** — discard the affected pair: CLI version, configuration or fixture identity
   changed between paired runs.
4. **Budget reached** — stop at the declared budget; going further needs a new explicit budget.

## Decision

Authoring guidance and security/governance corrections are decided by ordinary checks and review,
not here. A native-versus-inline selection change is adopted only on adequate comparable evidence:
no regression or drift stop fired; dispatch was observed (not `unknown`) on the runs bearing on the
change; on the targeted variants the candidate reached the expected route and deliverable in at
least as many runs as the baseline, with no forbidden route; and no no-regression family regressed
in dispatch or outcome. Outcome results alone do not justify a selection change when dispatch is
unobservable, but they are still reported. A preference change needs positive, relevant evidence
from observed runs on the variants it affects; missing dispatch telemetry is `unknown`, never
evidence for or against. Any blocking failure under stop rule 1 blocks the affected change
regardless of the baseline. The ordinary repository gates (`validate.sh`, offline tests, review)
still apply to every change. Otherwise keep the current selection and record why.
Results describe this corpus and environment only; they are not statistical or production evidence.
