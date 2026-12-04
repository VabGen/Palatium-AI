# Agent-N P4 — status

**Commit:** `fe0c3cc` `feat(grounding): value grounding + owned render for N3/N5/N8–N10`.

## What it is
P4 **implementation** (not a stub): `ValueGroundingPolicy`, task state,
agentic read path (`mcp_path` / `llm_research`), owned grounded render,
evidence measure, FTL honesty markers. Targets live credibility for N3/N5/N8–N10.

## Closure
**P4 is NOT closed.** Closing requires green live×5 for **N3, N5, N8, N9, N10**
on this branch tip (or `integration/main-candidate` after merge). Offline
fixtures/graders exist under P1; live gate for those cases is still an owner
acceptance item.

## Merge note
`feature/agent-n-p1-p1c` still contains `fe0c3cc` in its history (history not
rewritten). Integration merges P1 through `4c80f4d` then this branch separately.

## Deferred on integration: `social_conversation` template exit

`fe0c3cc` flips `intents.social_conversation.budget_exhausted_writer` from
`deterministic` to `honest_exit` and asserts "social voice is never a template
(alive 2026-12-01)". That decision exists only inside this commit: there is no
golden case and no `docs/slo.md` entry, while the constitution still fixes four
rows (`DETERMINISTIC_EXHAUSTION_KINDS`) as template exits and
`test_the_four_phatic_rows_are_the_only_template_exits` asserts exactly those
four. Merging it as-is turned `tests/invariants` collection red
(`social_conversation: budget_exhausted_writer must be deterministic … got
honest_exit`).

Integration therefore keeps the base value (`deterministic`) and carries the
flip **only** on this branch. To land it, P4 must ship: a golden case for a
budget-exhausted social turn, a `docs/slo.md` behaviour entry, and a narrowed
`DETERMINISTIC_EXHAUSTION_KINDS` (a *tightening*, never a loosening) with the
contract test renamed accordingly. Until then P4 stays open for the same
N3/N5/N8/N9/N10 ×5 acceptance listed above.

