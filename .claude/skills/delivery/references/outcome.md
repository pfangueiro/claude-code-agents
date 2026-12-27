# Mission outcome gate

A small offline gate for substantive missions of any kind, such as code, research, video
or a non-code deliverable. It answers one question before a mission is reported done. Does
the record show that every requirement declared up front was independently judged against
the current result, with evidence? A trivial task does not need it.

```bash
python3 scripts/outcome.py check outcome.json
```

| Verdict | Exit | Meaning |
| --- | --- | --- |
| PASS | 0 | Every planned requirement is met on the current result and nothing is open |
| FAIL | 1 | A known failure exists. It dominates any missing evidence |
| INCOMPLETE | 3 | Evidence is missing or stale, a warning is unresolved or a blocker is open |
| INVALID | 2 | Usage error, unreadable file or a record that is not `mission-outcome/v1` |

## Working example

Save this as `outcome.json` and run the command above. It prints a PASS verdict.

```json
{
  "schema": "mission-outcome/v1",
  "mission": "Two minute product explainer with narration",
  "result": {"id": "cut-3"},
  "producers": ["editor-agent"],
  "plan": {
    "requirements": [
      {
        "id": "right-subject",
        "criterion": "The film explains the agreed product from the brief",
        "counterexample": "A well made film about a different product",
        "kind": "qualitative",
        "checks": ["container"]
      },
      {
        "id": "narration",
        "criterion": "A narrator voice is audible in every scene",
        "counterexample": "An audio stream that holds only music",
        "kind": "qualitative",
        "checks": ["audio-stream"]
      },
      {
        "id": "length",
        "criterion": "Duration is between 110 and 130 seconds",
        "counterexample": "A 45 second teaser",
        "kind": "measurable",
        "checks": ["container"]
      }
    ],
    "workers": [
      {"id": "editor-agent", "needs": ["video-render", "voice-synthesis"]}
    ]
  },
  "readiness": [
    {
      "worker": "editor-agent",
      "observed": [
        {"capability": "video-render", "result": "cut-3",
         "reference": "logs/render-smoke.txt",
         "observation": "Rendered a ten second sample of this cut without errors"}
      ],
      "fallbacks": {
        "voice-synthesis": {"status": "executed", "result": "cut-3",
                            "reference": "audio/narration-take-2.wav",
                            "observation": "A person recorded narration for all seven scenes"}
      }
    }
  ],
  "checks": [
    {"id": "container", "result": "cut-3", "status": "passed", "reference": "logs/container.txt"},
    {"id": "audio-stream", "result": "cut-3", "status": "passed", "reference": "logs/audio.txt"}
  ],
  "assessment": [
    {
      "requirement": "right-subject",
      "result": "cut-3",
      "reviewer": "review-agent",
      "verdict": "met",
      "evidence": [
        {"type": "manual", "result": "cut-3", "reference": "watched 00:00 to 02:01",
         "observation": "Shows the agreed product and its three features from the brief"}
      ]
    },
    {
      "requirement": "narration",
      "result": "cut-3",
      "reviewer": "review-agent",
      "verdict": "met",
      "evidence": [
        {"type": "probe", "result": "cut-3", "check": "audio-stream"},
        {"type": "manual", "result": "cut-3", "reference": "listened to the full cut, scenes 1 to 7",
         "observation": "Narrator speaks in all seven scenes"}
      ]
    },
    {
      "requirement": "length",
      "result": "cut-3",
      "reviewer": "review-agent",
      "verdict": "met",
      "evidence": [
        {"type": "probe", "result": "cut-3", "check": "container"},
        {"type": "manual", "result": "cut-3", "reference": "logs/container.txt line 4",
         "observation": "Duration read from the probe log", "expected": 121, "observed": 121}
      ]
    }
  ],
  "warnings": [
    {"text": "Render reported a dropped frame", "disposition": "fixed",
     "resolution": "Rendered again, log is clean"}
  ],
  "blockers": []
}
```

## Record fields

| Field | Content |
| --- | --- |
| `mission` | Short title of the mission |
| `result.id` | Identity of the judged result, such as a commit SHA, a cut name or a draft version |
| `result.files` | Optional list of `path` and `sha256`. Each path is relative and stays below the record directory |
| `producers` | Everyone who produced the result |
| `plan.requirements` | Declared before the work. Each has a distinct `id`, a `criterion`, a plausible wrong `counterexample`, a `kind` of `measurable` or `qualitative` and optional planned `checks` |
| `plan.workers` | Each worker with a non-empty list of `needs`. Write an empty list for solo work |
| `readiness` | One entry per declared worker with the `observed` capabilities and optional `fallbacks` by capability. Required when workers are declared |
| `observed` | One object per capability that was seen working, with the `capability` name, the `result` it was observed on, a `reference` and an `observation`. Only an object on the current result with a non-blank reference and observation covers the capability. A bare capability name is accepted as a note and covers nothing |
| `fallbacks` | Each needed capability that was not observed maps to an object with a `status` of `executed`, `proposed`, `untested` or `unavailable`, the `result` it ran on, a `reference` and an `observation`. Only `executed` on the current result with a non-blank reference and observation covers the capability |
| `checks` | Machine check results with `id`, `result`, `status` of `passed`, `failed` or `not_run`, and a `reference` to the log |
| `assessment` | One judgment per requirement with `result`, `reviewer`, `verdict` of `met`, `not_met` or `unknown`, and `evidence` |
| `evidence` | `manual` items carry a `reference` and an `observation`. `probe` items cite the `id` of a recorded check. Optional `expected` and `observed` values come as a pair and must be equal |
| `warnings` | Each with non-blank `text`, a `disposition` of `fixed`, `accepted`, `out_of_scope` or `unresolved`, a non-blank `resolution` giving the reason and an optional distinct `id`. Write an empty list when there are none |
| `blockers` | Open blockers as text. Write an empty list when there are none |

Text fields hold text and list fields hold lists of non-empty text. A field of another type,
such as a single text where a list belongs, makes the record INVALID rather than an empty list.
So do an `observed` entry that is neither an object nor non-empty text, an observed
`capability`, `result`, `reference` or `observation` that is not text, a fallback given as
bare text instead of an object, an unknown enum value such as a
warning `disposition` or a fallback `status` outside the four listed, repeated
readiness entries for one worker, repeated warning IDs and a result file path
that is absolute, climbs out of the record directory, names no file (such as `.`) or holds a
NUL character. Numbers must be finite, so `NaN`, `Infinity` and values beyond the range of a
double such as `1e999` are INVALID. Evidence should cover what the criterion claims. A
criterion about every scene needs every scene checked, not a sample.

A record may hold at most 512 arrays and objects open at the same time, counted over the
whole file with the record object itself as the first. One more makes the record INVALID
as nested too deeply. The count is taken before the file is parsed, so the answer is the
same on every supported Python version. Brackets and braces inside quoted text are not
counted, and escaped quotes and backslashes inside that text are read as JSON reads them. A
file over the limit is reported as nested too deeply even when it is also malformed in
another way. A malformed file within the limit is reported as not valid JSON.

## How values are compared

`expected` and `observed` may hold any JSON value, nested as deeply as the record limit of
512 open arrays and objects allows, and must be exactly equal.

- Numbers compare by value with every written digit kept. Nothing is rounded to a double, so
  `9007199254740992.0` and `9007199254740993.0` differ, while `121`, `121.0` and `1.21e2` are
  equal. An exponent is kept as written and is never expanded
- A boolean equals only the same boolean. `true` is not `1` and `false` is not `0`
- Text equals only identical text, so `"121"` is not `121`. `null` equals only `null`
- Lists are equal when they have the same length and equal items in the same order. Objects
  are equal when they have the same keys with equal values, in any key order

## What decides the verdict

FAIL comes from a `not_met` judgment of the current result, a failed machine check on the
current result or evidence whose observed value differs from the expected one. A `not_met`
judgment of an older result is stale and gives INCOMPLETE.

INCOMPLETE comes from any of the following.

- A planned requirement without a judgment, or a judgment for a requirement that was never planned
- A requirement without a criterion, a kind or a counterexample that differs from the criterion
- A missing or blank mission title
- A judgment or evidence bound to another result identity
- A listed result file that is absent, not a regular file, a symlink or below a symlinked folder, or whose digest changed
- A reviewer who is unnamed or is also a producer
- A judgment without usable evidence, or a qualitative requirement backed by probes alone
- Evidence with only one of `expected` and `observed`, or a probe whose check is not recorded, lacks a log reference or did not pass on this result
- A planned check that is absent, not run, without a log reference or from another result
- A declared worker without needs, without a readiness observation, or with a needed capability that has neither a usable observation nor a usable fallback. An observation is unusable when it is a bare capability name, is bound to another result or lacks a reference or observation. A fallback is unusable when it is missing, `proposed`, `untested`, `unavailable`, from another result or without a reference or observation. Observation and fallback text is never parsed for meaning
- A warning whose `disposition` is missing or `unresolved`, or whose `text` or `resolution` reason is blank. The disposition is read only from its field and never inferred from the `resolution` text
- An open blocker, or a missing `warnings`, `blockers`, `plan.workers` or (with declared workers) `readiness` section

Passing machine checks never satisfy a requirement on their own. The report gives counts
and the state of each requirement. It gives no percentage or score. A planned check counts
as passed only when it passed on the current result and cites a log reference, and a check
ID repeated within one requirement is reported once.

## Verified receipts for engineering work

This mode is optional and off unless the flag is given. Without `--receipts` the gate
behaves and reports exactly as described above, and a result identity such as `cut-3` stays
valid. Use the flag when the result is a commit and the planned checks are commands.

```bash
python3 scripts/outcome.py check outcome.json --receipts evidence/manifest.json
```

The workflow has four steps.

1. Commit the result and note its full SHA. Use it as `result.id` and as the `result` of
   every check, judgment and evidence item
2. Write the manifest in a folder outside the checkout, with one entry per planned check
3. Record each check on that commit with the verified-handoff recorder, which is
   `evidence.py run` with `--cwd`, `--out-dir`, `--label` and `--expected-sha`, followed by
   `--` and the command. Use a new folder below the manifest folder for each `--out-dir`
4. In the record give each check the manifest label as its `id` and the manifest
   `resultFile` as its `reference`, then run the gate with the flag

A manifest for two checks looks like this. It is the `verify` manifest of verified-handoff
and can also be checked with `evidence.py verify --manifest`.

```json
{
  "checks": [
    {
      "label": "unit",
      "cwd": "/work/checkout",
      "command": {"executable": "python3", "args": ["-m", "unittest", "discover", "-s", "tests"]},
      "resultFile": "unit/result.json",
      "expectedSha": "3f2a9c1e5b7d4a6088c1e2f3a4b5c6d7e8f90a1b"
    },
    {
      "label": "lint",
      "cwd": "/work/checkout",
      "command": {"executable": "python3", "args": ["-m", "compileall", "-q", "src"]},
      "resultFile": "lint/result.json",
      "expectedSha": "3f2a9c1e5b7d4a6088c1e2f3a4b5c6d7e8f90a1b"
    }
  ]
}
```

The matching record entries are these.

```text
"result": {"id": "3f2a9c1e5b7d4a6088c1e2f3a4b5c6d7e8f90a1b"}
"checks": [
  {"id": "unit", "result": "3f2a9c1e5b7d4a6088c1e2f3a4b5c6d7e8f90a1b", "status": "passed", "reference": "unit/result.json"},
  {"id": "lint", "result": "3f2a9c1e5b7d4a6088c1e2f3a4b5c6d7e8f90a1b", "status": "passed", "reference": "lint/result.json"}
]
```

With the flag the gate adds these rules.

- `result.id` is a full commit SHA of 40 or 64 lowercase hex digits, with no surrounding space
- Every requirement plans at least one check
- Every check the record counts as passed on this result needs a verified receipt, whether
  it is planned or only recorded. Its `id` equals one manifest `label`, its `reference`
  equals that entry's `resultFile` exactly and the entry's `expectedSha` equals `result.id`
- A check counts as passed, also for probe evidence and the `checks_passed` count, only
  when its receipt is verified
- A manifest entry for this commit that the record does not count as passed is verified as
  well, so a failed check cannot be left out of the record
- A check that cites the wrong `reference` still has its manifest entry for this commit
  verified. A rejected receipt is a FAIL that lists both reasons. Otherwise the check stays
  unbound and INCOMPLETE

Verification is done by the verified-handoff verifier and is not repeated here. The gate
loads `evidence.py` from the sibling skill folder of the running script, which is
`verified-handoff` beside `delivery` in the Claude edition and `sdlc-verified-handoff`
beside `sdlc-delivery` in the Codex edition. It looks nowhere else, so the working
directory, the import path, the record and the manifest cannot supply another verifier.
The verifier checks the closed v1 receipt schema, the label, folder, command and commit, a
clean and unchanged input, a passed gate and the recorded size and SHA-256 of both logs.
No check and no manifest command is run, and nothing is written.

| Finding | Level | Meaning |
| --- | --- | --- |
| `receipt-rejected` | FAIL | A receipt exists and contradicts the record, such as an altered or missing log, another command, label or commit, or a gate that did not pass |
| `receipt-missing` | INCOMPLETE | The manifest names a receipt that is not there |
| `receipt-unbound` | INCOMPLETE | The check has no manifest label, cites another reference, or the manifest entry is for another commit or for an unversioned source |
| `receipt-unverified` | INCOMPLETE | Nothing could be verified because the verifier or the manifest is unusable |
| `receipt-verifier-unavailable` | INCOMPLETE | The sibling verifier is absent, a symlink, not loadable or not v1 |
| `receipt-manifest-invalid` | INCOMPLETE | The manifest is absent, a symlink, not valid or names no checks |
| `receipt-result-not-commit` | INCOMPLETE | `result.id` is not a full lowercase commit SHA |
| `receipt-check-undeclared` | INCOMPLETE | A requirement plans no check |

A known failure still dominates missing evidence. The report gains a `receipts` section
with the count of `verified`, `rejected`, `pending`, `unbound` and `unverified` checks,
the state and fixed reason codes of each check and a `scope` text.

The report keeps three things apart.

- Consistency is what the record states about itself. It is checked in both modes
- Verified execution means a receipt shows that the declared command ran on the commit
  named by `result.id` and that its logs are unaltered. It does not show who ran the
  command, that the manifest was written before the work or that the checks cover the criteria
- Independent review stays a recorded claim. No receipt verifies it, and a record with
  verified receipts and a reviewer who is also a producer is still INCOMPLETE

## Limits

The gate checks that a record written by people or agents is complete and consistent. It
cannot establish that an observation is true, that the reviewer was independent in fact or
that the criteria were the right ones. It reads only the record and the listed result files
from local disk. Both must be regular files. Pipes and other special files are refused
without blocking, and a record over 1 MB is refused before it is read. It fetches nothing, runs no command and writes no file. Without `--receipts` it is separate
from verified-handoff receipts. With the flag it also reads the manifest, the receipts and
their logs and loads the sibling verifier. In both modes it does not replace recording
exact-input receipts or independent review.
