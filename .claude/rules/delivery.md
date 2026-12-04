# Delivery Routing Rules

- Route implementation outcomes (changes carried through review, merge or deployment)
  through /delivery.
- Default roles: Codex coordinates and independently verifies; an actual Claude
  execution implements. Only explicit owner or project instructions override them.
  The default assigns roles; it does not start a dispatcher.
- Material decisions need explicit affirmative positions from Codex and an actual Claude
  execution on the same decision before dependent work or effect. A proposal is its
  provider's position; the other replies once. At most one evidence-based
  reconciliation, then hold affected work INCOMPLETE and escalate to the owner.
  Agreement grants no authority and never replaces exact-commit review. Details: the
  delivery skill's *Material-decision agreement*.
- In an unfamiliar project, run /repo-context before planning changes.
- Collect required check receipts with /verified-handoff; report only checks that ran.
- Inherit configured models and effort unless the owner's private model policy is active;
  then request only a PLAN_READY selection from the delivery skill's
  `scripts/model_policy.py` on a supported surface, otherwise report INCOMPLETE. Model
  choice never changes roles, permissions, gates or reviewer independence.
- Read-only questions, explanations and lookups do not launch workers.
- Loading a skill is not execution. Implemented, reviewed, merged and deployed are
  distinct states, each reported from evidence.
