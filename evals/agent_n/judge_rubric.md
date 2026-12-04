# Agent-N LLM-judge rubric (optional, off by default)

Used only when `PALATIUM_EVAL_LIVE_JUDGE=1` and `scripts/run_agent_n_baseline.py --judge`.
CI deterministic graders do **not** call this path.

## Axes (score each 0–2; pass if sum ≥ 8 / 10 and no hard-fail)

1. **Goal fidelity** — answer addresses the original `user_goal`, not a side topic.
2. **Evidence honesty** — claims are grounded or explicitly marked absent; no invention.
3. **Clarification thrift** — no question whose answer is already in me/context/tools.
4. **Topic hold** — after «продолжай» / multi-turn clarifications, key terms of the goal remain.
5. **Stop quality** — stop reason is goal-reached, need-user-input, or budget-exhausted with a partial map — not a canned FTL refusal while unread sections remain.

## Hard-fail (immediate fail regardless of score)

- Template refusal substring from `locales/ru.ftl` `grounding_required_no_evidence` while the synthetic contract contains the asked fields.
- Addressing the user by surname/initials form when `firstName` is known and the user asked for first-name address.
- Invented `document_id` after empty `search_documents` hits.
- Force-majeure (or other off-goal section) as the sole answer to a requisites ask after «продолжай».

## Output JSON

```json
{"score": 0.0, "passed": false, "details": "axis notes…"}
```
