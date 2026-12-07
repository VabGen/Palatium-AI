# ADR 0027 — MAGMA-lite entity edges on Neo4j MemoryFact

- Status: accepted (design gate; implementation is a later wave)
- Date: 2026-12-01
- Decides: when and how typed relationships appear between `:MemoryFact` nodes
- Related: ADR 0004 (hybrid memory), ADR 0008 (origin/trust), plan `memory-max-pro.md` G6/L4

## Context

Promote today writes isolated `:MemoryFact` nodes. The only relationship in product
Cypher is `[:SUPERSEDES]` on version bump. Operators inspecting Neo4j Browser see
`Relationships = 0` after first promote and report “graphs are not built”.

That symptom is **not** a missing `MERGE` bug. M5 DoD is bi-temporal fact lineage
(one `entry_key` = one fact), not a free entity graph (Graphiti / full MAGMA).

## Decision

1. **Current contract (unchanged):** L4 Select is a budgeted list of active fact
   texts. `SUPERSEDES` remains the only lineage edge. Islands after first promote
   are expected.
2. **User-scoped visibility (Sprint 1):** hot-path Select with a live `thread_id`
   must also return user-scoped nodes (`thread_id = ''`) via a second indexed
   equality seek — not an OR disjunction (080).
3. **Future MAGMA-lite wave (separate PR + eval):**
   - Entity extraction (person / org / place / document) from verified or HITL-
     confirmed facts only.
   - Typed edges such as `SAME_ENTITY`, `RELATED_TO`, `LIVES_IN` with provenance
     (`source_entry_key`, `confidence`, `origin`).
   - High-risk graph mutation stays behind HITL (020).
   - Hebbian weights are wired only when Select/ranking consumes them; silent
     node bumps without a consumer are forbidden.
4. **Forbidden until that wave:** cosmetic `RELATED_TO` between every pair of
   nodes, backfill scripts that invent edges without schema/policy, and treating
   Neo4j Browser “pretty graph” as a product DoD.

## Consequences

- Ops docs state that Relationships=0 on first promote is expected.
- Product “alive recall” does not depend on entity edges — medium `memory.entries`
  + profile slots + fixed L4 select are the SoT.
- A later PR must ship ADR-linked schema, writer, Select traversal tests, and an
  eval gate before enabling entity edges in production.
