# Rerank latency — what `MEMORY_EMBEDDING_RERANK=true` costs per turn

**Status: canonical run (2026-11-27T06:03:06Z).** Of the three runs kept in this folder this
is the only one whose provenance is read back from the environment (`db_target_database`,
`db_target_is_disposable`) and whose folder stamp is the measurement start. The other two are
raw evidence with a weaker chain of custody:
[`../rerank-latency-20261127T055540Z/`](../rerank-latency-20261127T055540Z/README.md) (first
run) and [`../rerank-latency-20261127T055612Z/`](../rerank-latency-20261127T055612Z/README.md)
(second run). Both earlier provenances **hardcode** the `_disposable` marker instead of
recording the database they hit.

Measured with `scripts/measure_rerank_latency.py` on the disposable pgvector cluster
(`127.0.0.1:55432`, `POSTGRES_DB=palatium_disposable`, label `palatium-disposable`), never on
the working compose database. Protocol, knobs and cache caveats live in `provenance.json`
next to this file; raw numbers in `metrics.json`.

## Protocol

| Knob | Value |
| --- | --- |
| iterations per namespace | 50 (`--iterations 50`) |
| warmup (discarded) | 5 (`--warmup 5`) |
| rows written per namespace | 24 |
| cold re-seed | every 10th iteration |
| namespaces per turn | 3 — `chat/thread/<probe>`, `user/<probe>`, `org/<probe>` |
| query text | unique uuid4 nonce per iteration (no query cache can hit) |
| backend | `memory.backend=postgres`, `hybrid_fusion=rrf`, `rrf_k=60`, `recall_min_confidence=0.7` |
| rerank side | `EmbeddingRerankMemoryPort` on top of `PostgresMemoryPort`, over-fetch ×3 |
| embedding model | `qwen3-embedding-8b` (4096 dims) via the shared HTTP transport |

Both sides build the *same* `PostgresMemoryPort(..., embeddings=client)`; the only difference
is the decorator, so the delta is the product delta of the flag, not a synthetic benchmark.
`per_turn` is the sum of the three namespaces — the actual cost of one recall call, not a
per-namespace average.

## Results (canonical run, 2026-11-27T06:03:06Z)

Per namespace, ms:

| namespace | plain p50 | plain p95 | rerank p50 | rerank p95 | ratio p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| `chat/thread/<probe>` | 172.07 | 211.43 | 920.59 | 1040.77 | 4.92× |
| `user/<probe>` | 174.48 | 200.38 | 906.52 | 1111.42 | 5.55× |
| `org/<probe>` | 169.47 | 201.69 | 902.11 | 1103.11 | 5.47× |

Per turn (sum of the three namespaces, ms):

| path | p50 | p95 | max |
| --- | ---: | ---: | ---: |
| plain search | 523.07 | 583.90 | 601.30 |
| rerank search | 2757.12 | 3035.93 | 3169.55 |

**Δ p95 = +2452.02 ms per turn, ratio p95 = 5.20×.**

Reproducibility: the two earlier runs measured `plain p95 570.78 / 624.87` and `rerank p95
3135.54 / 3064.06`, i.e. `ratio p95 5.49 / 4.90`. The spread is ~±10 %, so only the ratio and
"rerank adds ≈2.4–2.6 s to p95 per turn" are stable claims; absolute milliseconds are
gateway- and machine-bound.

## How the extra time decomposes

The decorator issues **one** embedding request per namespace containing the query plus every
over-fetched candidate (`1 + 24 = 25` texts, `embedding_rerank.py:60-65`), and it does so
**after** the inner search has already paid for its own 1-text query embedding. So:

* `t_embed(25 texts) ≈ 738 ms` p50 / `≈ 817 ms` p95 — the measured per-namespace delta
  (920.59−172.07, 906.52−174.48, 902.11−169.47; p95: 1040.77−211.43, …);
* `t_embed(1 text) ≤ 172 ms` — the whole *plain* search (embed 1 query, FTS, vector scan,
  RRF) fits in that p50, so a single-text embed cannot be slower than it;
* three sequential calls per turn ⇒ `≈ 2.23 s` p50 / `≈ 2.45 s` p95 of pure embedding wait.

That wait — not the cosine math (`_cosine` over 24 rows is microseconds) — is the whole
regression.

## Decision input

Re-embedding every candidate turns a ~0.58 s p95 recall into a ~3.0 s p95 recall: 3 extra
embedding round-trips per turn at ~0.74–0.82 s each. That is why the boot gate refuses
`memory.embedding_rerank=true` in `staging`/`production`
(`Settings._deployed_environment_refuses_memory_that_cannot_erase`), and why the owner —
not an agent — flips `MEMORY_EMBEDDING_RERANK`. Nothing here changes `env/.env*`; this file
only records the measurement.

## Design input: one embedding round-trip per turn (designed, **not applied**)

The measured floor makes the shape of the fix obvious: pay for `embedding(candidates)` once
per turn instead of three times. Two designs, neither implemented in this change.

### Option B — three embed calls in parallel (`asyncio.gather` over namespaces)

The three namespaces are independent: same query text, three disjoint candidate sets. Their
decorator calls can run concurrently, so wall time is the **slowest** call instead of the sum.

* Estimated turn p50: `523.07 (plain) + 738 (one 25-text call) ≈ 1.26 s`; p95:
  `583.90 + 817 ≈ 1.40 s` — ratio drops from `5.20×` to `≈ 2.4×`, saving ≈ 1.5 s p50 /
  ≈ 1.6 s p95.
* Assumption: the provider accepts three concurrent requests without queueing them (no
  gateway concurrency limit, no per-key rate limit). Not measured — it must be, because the
  failure mode is silent: a 429 makes `embedding_rerank` swallow the error and return
  **unranked** hits (`embedding_rerank.py:63-68`), i.e. the latency win would be paid for with
  a quality regression under load.
* Also changes provider load shape: 3× instantaneous concurrency on every turn that reads
  memory, which is every turn.

### Option A — one batched embed per turn instead of three

Collect all three namespaces' texts (`3 queries + 3 × 24 candidates = 75` texts) into one
request, then split the returned vectors by namespace and rerank in place.

* The measured floor is `t_embed(25 texts) ≈ 738 ms`, so **if** the provider's cost is
  per-request dominated, the batched turn costs ≈ `523 + 738 ≈ 1.26 s` p50 — the same win as
  option B, with 1 request instead of 3 and no concurrency risk at the gateway.
* The measured **ceiling** is linear scaling in text count: `3 × 738 ≈ 2.21 s`, i.e. a turn of
  ≈ `2.74 s` p50 — no win at all. The benchmark never measured two batch sizes, so where
  between the floor and the ceiling the truth sits is **not known from this data**.
* Cheap experiment before designing further: run the same harness with `--rows` set to 8 and
  to 24 and record `t_embed(1)`, `t_embed(9)`, `t_embed(25)` from the request timings. Three
  numbers decide A vs B; without them, picking A is a guess dressed as arithmetic.
* A stronger variant of A (`A2`) also *shares* the query vectors with the three inner vector
  searches: the inner search embeds the same query text again today, so one turn issues six
  embedding round-trips (three 1-text, three 25-text). `A2` would issue one. The saving of the
  three 1-text calls is bounded by `3 × 172 ms` but its actual size is unknown for the same
  reason (`t_embed(1)` is only bounded above).

### Option C — score against the candidate vectors already in the database (out of scope)

`memory.entries.embedding` is populated by `PostgresMemoryPort.put` whenever an embedding
client is wired (`bootstrap.py:216-223`, `wiring.py:371-378`), and `search` already runs a
vector scan over it. A rerank that read the stored vectors would need **zero** candidate
embeds. This is the only option that removes the cost rather than hiding it, but it is a
different change: rows written without an embedding client have `NULL` there, so it needs a
backfill and a fallback for those rows, and the 24 × 4096-float payload becomes an extra read
cost that this benchmark did not measure. Recorded as a door, not a plan.

**Recommendation:** measure the three batch sizes, then choose B (simplest to bound) or A
(one request, but only if per-request overhead dominates). Do not enable the flag in
`staging`/`production` before either lands and is re-measured with this harness.

## Cleanup

The probe used one namespace per run (`rerank-probe-<uuid>`); rows are deleted in the
harness's `finally`. After the canonical run:
`select count(*) from memory.entries where namespace like '%rerank-probe%'` → `0`.
