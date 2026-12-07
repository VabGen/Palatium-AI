# Agent H / N — pipeline vs bounded tool loop

- pipeline arm: 100 runs, GREEN 20 (20%), model `from recorded trajectories`
- bounded arm: 100 runs, GREEN 20 (20%), flag `True`

| case | pipeline GREEN/runs | bounded GREEN/runs | pipeline tools | bounded tools | delta |
| --- | --- | --- | --- | --- | --- |
| H1 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H2 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H3 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H4 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H5 | 5/5 | 5/5 | 0.0 | 0.0 | +0 |
| H6 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H7 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H8 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H9 | 0/5 | 0/5 | 4.0 | 4.0 | +0 |
| H10 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H11 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H12 | 5/5 | 5/5 | 0.0 | 0.0 | +0 |
| H13 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H14 | 5/5 | 5/5 | 0.0 | 0.0 | +0 |
| H15 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H16 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H17 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H18 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H19 | 0/5 | 0/5 | 0.0 | 0.0 | +0 |
| H20 | 5/5 | 5/5 | 0.0 | 0.0 | +0 |

> Inclusion rule (ADR 0033): bounded must not be worse on any series, must add no invented values and must stay within the configured hop/token ceilings; otherwise the flag stays off.

