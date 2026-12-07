# Conversation-hold baseline (2026-12-01)

ADR: [0028](../../../docs/adr/0028-conversation-first-writer.md).  
Suite: `application/agents/evals/conversation_hold/` (writer history assembly, no LLM).

## Totals

| Metric | Value |
|---|---|
| Cases | 9 |
| Baseline OK (`expected`) | 9 / 9 |
| Ideal OK (stage-3 target) | 7 / 9 |
| Ideal pass rate | 0.7778 |
| Writer dialog budget | 2000 chars |

## Ideal gaps (what stage 3 must close)

1. **`ch_early_constraint_overflow`** — early marker `PIN-OMEGA-9` drops under the
   2000-char whole-turn budget when later assistant turns are long. Needs token
   budget + compaction that preserves early constraints.
2. **`ch_mid_dialog_correction`** — `DialogCorrectionPolicy.redact_superseded`
   collapses corrected assistant turns; ideal wants ≥2 assistant replicas so the
   correction trail stays visible. Compaction/summary must keep the corrected fact
   *and* enough trail for the writer.

## Classes covered

| Class | Fixtures | Ideal OK |
|---|---|---|
| turn_taking (×3 activities) | quiz / list / tokens | 3/3 |
| early_constraint_late_apply | retained / overflow | 1/2 |
| mid_dialog_correction | 1 | 0/1 |
| ordinal_anaphora | 1 | 1/1 |
| topic_switch_and_return | 1 | 1/1 |
| short_after_long | 1 | 1/1 |

## Refresh

```powershell
uv run python scripts/refresh_conversation_hold_pins.py --write --baseline
uv run pytest tests/unit/test_conversation_hold_fixtures.py -q
```
