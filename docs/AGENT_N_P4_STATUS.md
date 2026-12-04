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
