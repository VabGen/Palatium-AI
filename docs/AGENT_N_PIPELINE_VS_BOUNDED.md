# Agent N — pipeline vs bounded tool loop

- pipeline arm: 55 runs, GREEN 55 (100%), model `gateway/tier-small (from recorded live trajectories)`
- bounded arm: 55 runs, GREEN 55 (100%), flag `True`
- invented document ids: pipeline 0, bounded 0

| case | pipeline GREEN/runs | bounded GREEN/runs | pipeline tools | bounded tools | pipeline refusal/drift | bounded refusal/drift | delta GREEN |
| --- | --- | --- | --- | --- | --- | --- | --- |
| N1 | 5/5 | 5/5 | 0.0 | 0.0 | 0/0 | 0/0 | +0 |
| N2 | 5/5 | 5/5 | 0.0 | 0.0 | 0/0 | 0/0 | +0 |
| N3 | 5/5 | 5/5 | 0.0 | 0.0 | 0/0 | 0/0 | +0 |
| N4 | 5/5 | 5/5 | 0.0 | 0.0 | 0/0 | 0/0 | +0 |
| N5 | 5/5 | 5/5 | 0.0 | 0.0 | 0/0 | 0/0 | +0 |
| N6a | 5/5 | 5/5 | 2.0 | 3.0 | 0/0 | 0/0 | +0 |
| N6b | 5/5 | 5/5 | 1.0 | 1.0 | 0/0 | 0/0 | +0 |
| N7 | 5/5 | 5/5 | 0.0 | 0.0 | 0/0 | 0/0 | +0 |
| N8 | 5/5 | 5/5 | 0.0 | 0.0 | 0/0 | 0/0 | +0 |
| N9 | 5/5 | 5/5 | 0.0 | 0.0 | 0/0 | 0/0 | +0 |
| N10 | 5/5 | 5/5 | 0.0 | 0.0 | 0/0 | 0/0 | +0 |

> Inclusion rule (ADR 0033): bounded must not be worse on any series, must add no invented values and must stay within the configured hop/token ceilings; otherwise the flag stays off.

