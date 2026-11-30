# Rerank latency — run 2 of 3 (2026-11-27T05:56:12Z measurement start)

**Status: raw evidence, not canonical.** The canonical run is
[`../rerank-latency-20261127T060306Z/`](../rerank-latency-20261127T060306Z/README.md).
This folder exists so the run-to-run spread is inspectable; it is not the number to quote.

## What this run is

The second execution, same protocol and same disposable pgvector cluster as the other two:
50 iterations per namespace, 5 warmup, 24 rows per namespace, cold re-seed every 10th
iteration, 3 namespaces per turn, unique uuid4 query nonce per iteration. It is the run that
first closed the shared HTTP client sessions on exit (`aclose_shared_client_sessions()`),
so the process no longer ended with a noisy interpreter-shutdown trace.

## How it differs from the canonical run

| | this run (`055612Z`) | canonical (`060306Z`) |
| --- | --- | --- |
| folder name | renamed from its **finish** stamp (`…060020Z`) to the measurement start so the three runs sort by when they began; `provenance.json` was not edited | written as the start stamp by the harness |
| `db_target_marker` | **hardcoded literal** `"_disposable"` in the harness | read from `POSTGRES_DB` |
| `db_target_database` | **absent** — the provenance cannot name the database | `"palatium_disposable"` |
| `db_target_is_disposable` | **absent** — nothing cross-checks the marker against the target | `true`, computed from the actual database name |
| shutdown | closes the shared client sessions | closes the shared client sessions |

The hardcoded marker means this provenance *claims* the disposable guard rather than proving
it. The run itself still only touched `127.0.0.1:55432`; the file is just a weaker record than
the canonical one.

## Numbers

Per turn (sum of the three namespaces), ms:

| path | p50 | p95 | max |
| --- | ---: | ---: | ---: |
| plain search | 512.36 | 570.78 | 651.80 |
| rerank search | 2815.50 | 3135.54 | 3184.98 |

**Δ p95 = +2564.75 ms, ratio p95 = 5.49×.** The `org/<probe>` rerank `max` (2376.67 ms for a
single namespace) is the widest tail across the three runs; the per-turn `max` stayed at
3.18 s, so the tail did not compound across namespaces in this run.
