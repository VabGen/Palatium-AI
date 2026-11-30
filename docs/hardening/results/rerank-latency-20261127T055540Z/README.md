# Rerank latency — run 1 of 3 (2026-11-27T05:55:40Z folder stamp)

**Status: raw evidence, not canonical.** The canonical run is
[`../rerank-latency-20261127T060306Z/`](../rerank-latency-20261127T060306Z/README.md); it is
the only one whose provenance is read back from the environment. This folder is kept because
the owner asked for all three runs, and because the spread across them is the reproducibility
claim in the canonical README.

## What this run is

The first execution of `scripts/measure_rerank_latency.py` against the disposable pgvector
cluster (`127.0.0.1:55432`, `POSTGRES_DB=palatium_disposable`), same protocol as the later
runs: 50 iterations per namespace, 5 warmup, 24 rows per namespace, cold re-seed every 10th
iteration, 3 namespaces per turn, unique uuid4 query nonce per iteration.

## How it differs from the canonical run

| | this run (`055540Z`) | canonical (`060306Z`) |
| --- | --- | --- |
| folder stamp | **finish** time (`05:55:40Z`); `provenance.measured_at_utc` is the start, `05:51:28Z` | measurement **start** time, same value as `measured_at_utc` |
| `db_target_marker` | **hardcoded literal** `"_disposable"` in the harness | read from `POSTGRES_DB` |
| `db_target_database` | **absent** — the provenance could not name the database it hit | `"palatium_disposable"` |
| `db_target_is_disposable` | **absent** — nothing proved the marker matched the target | `true`, computed from the actual database name |
| shutdown | harness did not close the shared HTTP client sessions | `aclose_shared_client_sessions()` in `finally` |

The hardcoded marker is the important difference: this provenance *asserts* the disposable
guard instead of recording it, so it cannot detect a run that hit the wrong database. The
measurement itself is still valid (the run only ever queried the cluster on `55432` and the
harness deletes its probe namespaces in `finally`), but the file is evidence with a weaker
chain of custody than the canonical one.

## Numbers (unchanged by the harness fixes)

Per turn (sum of the three namespaces), ms:

| path | p50 | p95 | max |
| --- | ---: | ---: | ---: |
| plain search | 526.63 | 624.87 | 703.84 |
| rerank search | 2742.18 | 3064.06 | 4175.11 |

**Δ p95 = +2439.19 ms, ratio p95 = 4.90×.** The `max` on the rerank side is an outlier
(4.18 s) that the canonical run does not reproduce; the ratio is quoted from p95 for that
reason.
