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

## Limits

The gate checks that a record written by people or agents is complete and consistent. It
cannot establish that an observation is true, that the reviewer was independent in fact or
that the criteria were the right ones. It reads only the record and the listed result files
from local disk. Both must be regular files. Pipes and other special files are refused
without blocking, and a record over 1 MB is refused before it is read. It fetches nothing, runs no command and writes no file. It is separate from
verified-handoff receipts and does not replace exact-input receipts or independent review.
