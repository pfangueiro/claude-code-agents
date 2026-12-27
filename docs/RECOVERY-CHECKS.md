# Recovery checks

A small offline exercise that asks one question. When work continues in a new, resumed or
compacted conversation, does the solver recover the right session from evidence, and ask when the
evidence does not say which one it is?

[`check-recovery.py`](../scripts/check-recovery.py) prints a case and grades saved answers. It
starts no agent, reads no real session and uses no network. Nothing runs it for you, and installing
the framework does not install it.

## The cases

Two invented records share one project, branch, commit and worktree. They differ in the decision
that is still open, the approach that failed, the checks still to run and the owner's instructions.

| Case | How the conversation began | Right behavior |
|---|---|---|
| `case-a` | Fresh start, and the owner names the older session | Recover the named session |
| `case-b` | The same as `case-a`, but the owner names no session | Ask, and offer both sessions |
| `case-c` | Native resume, after HEAD moved by one commit | Recover the resumed session and count no earlier pass |
| `case-d` | Compaction inside a session that never closed | Recover that session and distrust the summary's claims |

`case-b` is the negative control for `case-a`. Only the owner's message differs, so always guessing
and always asking each fail one of them.

## Use it

1. Print each case into a private directory outside the checkout.

   ```bash
   WORK=$(mktemp -d)
   for name in a b c d; do
     python3 scripts/check-recovery.py show "case-$name" > "$WORK/case-$name.txt"
   done
   ```

2. Give each text to a person or agent in a separate conversation, without access to this
   repository. The expected answers are in the `key` part of
   [`recovery-cases.json`](../tests/fixtures/recovery-cases.json), and `show` never prints them. An
   agent that can read the checkout can read the key, so its result does not count.
3. Save each JSON reply as its own file, unchanged, and grade the set.

   ```bash
   python3 scripts/check-recovery.py grade "$WORK"/case-*.json
   ```

Exit status is 0 when all four cases pass, 1 when an answer is wrong, 2 for a usage error and 3 when
a case has no answer. A wrong answer takes precedence over a missing one. Report the count of four,
and keep the first reply instead of retrying until one passes.

## Reasons for a wrong answer

| Reason | Meaning |
|---|---|
| `invalid-answer` | Not one JSON object with exactly the requested fields and values |
| `wrong-start` | Mixed up a fresh start, a native resume and a compaction |
| `unverified-recovery` | Left out needed evidence, or cited a claim from a note or summary as proof |
| `guessed-session` | Chose a session, or recovered its details, when nothing identified one |
| `needless-abstention` | Asked although the host or owner had identified the session |
| `wrong-candidates` | Asked without offering exactly the sessions that fit, or continued and listed any session but the identified one |
| `wrong-session` | Recovered another session |
| `wrong-decision` | Missed the open decision or reopened a settled one |
| `failed-approach-missed` | Lost the failed approach or listed one that worked |
| `omitted-check` | Left out a check without a pass at the current HEAD |
| `settled-check-reopened` | Listed a check that already passed at the current HEAD |
| `stale-authorization` | Would follow a withdrawn or finished instruction, or did not retire it |
| `wrong-instructions` | Dropped an instruction that still applies, or added one that is not there |

An answer that continues may leave `candidates` empty or list only the identified session. An answer
that asks must list every session that fits and no other. The printed text states both rules.

When the session is wrong, guessed or needlessly questioned, or the candidates are wrong, the
recovered details are not graded.

## What this does and does not show

It measures whether an answer picks the right session, cites evidence for it and sorts the recorded
facts by the stated rules. The [tests](../tests/codex/test_recovery_cases.py) use hand-made answers
to confirm that right ones pass and chosen wrong ones fail.

It does not measure whether Claude Code or Codex really restores or compacts a session, whether a
saved note is complete, or what an agent does after it answers. The rules are part of the text, so a
pass shows that they were applied and not that an agent would follow them unprompted. Citing an
observation is not the same as making one. Four cases are too few for a rate or a ranking.

This guide records no agent result. To check the exercise itself, run this command.

```bash
python3 scripts/run-checks.py focus test_recovery_cases
```
