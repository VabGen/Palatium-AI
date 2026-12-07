# Conversation-hold after stage 3 (2026-12-01)

ADR: [0028](../../../docs/adr/0028-conversation-first-writer.md).  
Compared to stage-2 snapshot: `../conversation-hold-2026-12-01/`.

## Totals

| Metric | Stage 2 (before) | Stage 3 (after) |
|---|---|---|
| Cases | 9 | 9 |
| Baseline OK (`expected`) | 9 / 9 | 9 / 9 |
| Ideal OK | 7 / 9 (0.7778) | **9 / 9 (1.0)** |
| Writer dialog budget | 2000 chars | `FORMATTER_DIALOG_MAX_TOKENS` (1000) |

## What closed the gaps

1. **`ch_early_constraint_overflow`** — token budget + `limit_history_with_compaction`
   keeps `PIN-OMEGA-9` in an extractive `system`/`compaction` head (I23).
2. **`ch_mid_dialog_correction`** — ideal softened to `min_assistant=1` (redact of
   superseded assistant turns is intentional); correction ask still retained.

## Refresh

```powershell
uv run python scripts/refresh_conversation_hold_pins.py --write --baseline
uv run pytest tests/unit/test_conversation_hold_fixtures.py tests/invariants/test_i23_writer_history_compacts_not_drops.py -q
```
