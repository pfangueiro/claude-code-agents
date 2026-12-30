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
- Before each managed worker or reviewer dispatch, even when it inherits its model, run the
  delivery skill's `scripts/model_check.py check` (*Model preflight*). FAIL holds that
  dispatch. INCOMPLETE is reported and does not stop routine inherited work.
- Inherit configured models and effort unless the owner's private model policy is active;
  then request only a PLAN_READY selection from `scripts/model_check.py select` on a
  supported surface, otherwise report INCOMPLETE. Report requested and served models
  separately. Model choice never changes roles, permissions, gates or reviewer independence.
- Read-only questions, explanations and lookups do not launch workers.
- A substantial outcome in any domain (code, creative, research, operations) is claimed
  complete only after its completion record passes the delivery skill's
  `scripts/outcome.py check FILE`. Report FAIL for failed criteria and INCOMPLETE for
  missing evidence, and FAIL dominates when both apply. Simple lookups and read-only
  answers need no record.
- Worker pools are an owner opt-in. Honor an existing approved pool routing. Discover local
  Claude profiles or balance load only when the owner requests it under explicit routing
  authority, through the delivery skill's `scripts/worker_pool.py`, for new tasks only. A
  stored owner preference counts as the owner's opt-in, so a configured
  `~/.config/sdlc/claude-pool.json` is planned with `plan FILE --configured`. Capability
  readiness on owner-approved profiles runs before any assignment and again before
  dispatch when stale. Never switch a running task, change billing, or scan accounts on
  installation or during unrelated read-only work, and never log in unprompted.
- Loading a skill is not execution. Implemented, reviewed, merged and deployed are
  distinct states, each reported from evidence.

## Role reporting

End assigned work with one compact report. The assignment sets the role, whatever the
agent is named, and work that carries two roles covers both. Leave out fields that do not
apply. Read-only answers and lookups need no report.

Every role covers these fields.

- **Objective and scope** states the role, what was asked, what was covered and what was left out.
- **Artifacts and evidence** lists paths, results and checks with the input each check ran on.
- **Limitations and next handoff** names gaps, unknowns, and the next step with its owner.

| Role | Adds to the report |
| --- | --- |
| Implementer | Changed paths and the result identity. Gives no verdict on its own work. |
| Reviewer | Exact base and head SHA, or the identity of the reviewed result outside a repository. States independence from the author, findings with their evidence class, and PASS, FAIL or INCOMPLETE for the declared scope only. |
| Investigator | Cause or competing hypotheses with their evidence class, and what would settle the open ones. Gives no verdict, and a diagnosis does not authorize a fix. |
| Specialist | The domain deliverable with its decisions and assumptions. Gives a verdict only when assigned as reviewer. |
| Coordinator | State of each task and effect, with open gaps and their owners. Cites the reviewer's verdict with its base and head. |

Label how each material claim is known.

- **Reported** means its producer said so and nobody has checked it.
- **Receipt-verified** means a retained receipt for the exact input shows it.
- **Independently verified** means someone who did not author the work checked the result itself.

A stronger label needs its own evidence. Repeating a claim never upgrades it.
