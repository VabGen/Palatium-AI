# Kimi Code CLI vs Palatium agents — structural notes (proposals only)

**Status:** analysis for the owner. No prompt text was copied into the product and no
agent behaviour was changed by this document.

**What is compared.** The vendored Kimi Code CLI reference
([`kimi-cli/`](../../.cursor/references/kimi-cli/), Apache-2.0, commit pinned in
`SOURCE.md`): `system.md`, `agent.yaml`, `plan.yaml`, `explore.yaml`, `coder.yaml`. On our
side: `src/palatium_ai/application/agents/{researcher,analyst,coder,critic}/prompts.py`,
the orchestration topology (ADR 0009) and
[ADR 0033](../adr/0033-bounded-model-driven-tool-selection.md).

**Scope caveat (important).** Kimi CLI is an *interactive coding agent on a developer
machine*: one user, a real filesystem, no HITL cards, no customer data. Palatium is a
*hosted multi-tenant assistant* with HITL, RLS, pinned tools and a constitutional
verification layer. Everything below is therefore an **analogy about agent behaviour**,
not a template to port. Where the analogy fails (tool rights, refusal policy, write
authority), our contract wins.

---

## 1. Axis-by-axis comparison

Legend: **have** = the behaviour exists in our tree today; **missing** = no mechanism
(only prompt prose, or nothing); **proposal** = what could be done in P5 without
breaking ADRs.

### 1.1 How the goal and the readiness criterion are set

| | Kimi CLI | Palatium today |
|---|---|---|
| Mechanism | Static system-prompt goal ("take action, make real changes") + per-turn user message; readiness is prose ("stop when the user's request is satisfied"). | Per-agent GOAL/Success blocks in the system prompt; the per-turn goal is `ContextPacket.user_text` + `execution_plan.strategy` (`application/orchestration/policy.py`). Success is a prose sentence in each prompt ("the user can act on the answer…", Critic "thresholds force requires_review"). |
| Have | A per-agent success sentence and a measured output contract (I1/I3: findings + verbatim quotes). |
| Missing | A machine-readable **turn goal** with its acceptance criteria. `docs/AGENT_AUDIT.md` §D records the same gap ("нет goal/topic verifier"). Continuation currently remounts an expand of the prior prose instead of comparing against a stored goal. |
| Proposal | Add `UserGoal {goal_id, criteria[], source="user"}` to the existing TaskState layer (P2's structure, not a new graph node). The Goal verifier at P5 compares the final answer with `criteria[]` and emits a closed `stop_reason`. This is Kimi's "goal + stop" idea expressed as **data**, which is what our persistence and evals need. |

### 1.2 Planning before acting

| | Kimi CLI | Palatium today |
|---|---|---|
| Mechanism | A dedicated read-only `plan` agent (no Shell, no write tools) returns "what I know / open questions / plan"; `EnterPlanMode`/`ExitPlanMode` make planning a **mode** of the same agent. The main agent decides when a plan is worth the hop. |
| Have | `ExecutionPlanner` chooses `strategy` (`direct_tool_call`, `retrieve_then_reason`, `reason_only`, …) and `policy.yaml` pins a per-intent hop budget; the Researcher's `_map_evidence_notes` is a plan of *reading* slices, chosen from the body, not by the model. |
| Missing | The model cannot say "I need to look first" as a first-class step; planning is either a static strategy or a hidden chunk loop. There is no inspectable plan artifact on the turn. |
| Proposal | Keep the graph; record the **plan as turn state** (`plan_steps[]` with `kind ∈ {read, search, answer}`) produced by the existing planner and narrowed by CapabilityIndex (ADR 0033 condition 1). A plan step is not a new agent; it makes the bounded loop's next action auditable. |

### 1.3 Research before concluding

| | Kimi CLI | Palatium today |
|---|---|---|
| Mechanism | Prompt-level rule: read the codebase with tools before changing it; use parallel tool calls; use an `explore` subagent for >3 search queries. Depth is caller-specified ("quick/medium/thorough"). |
| Have | P4's agentic read: map over unread chunks, `SECTION_KEYWORDS` prioritisation, unread-field pass, evidence repair, gap finding; coverage is **measured** (`chunks_inspected`, `findings_with_evidence`). This is stronger than Kimi's read-before-write rule because it is budgeted and counted. |
| Missing | Depth is not caller-selectable and not part of the answer contract; "I read enough" is inferred from coverage, not declared. |
| Proposal | Surface a `read_depth` axis in the ContextPacket (`quick | normal | thorough`) mapped to `max_tool_hops`/`chunk_limit`; the answer records `chunks_inspected` so the depth claim is measured. This reuses P4's budget machinery and adds no new tool rights. |

### 1.4 Checking the result

| | Kimi CLI | Palatium today |
|---|---|---|
| Mechanism | Prompt: run and test after writing; iterate on failures; "test what you build, verify what you change". For the coding agent, verification is a shell run it can see. |
| Have | Two real layers: (a) deterministic measurement (`worker_result_from_sources`, quote/substring checks, coverage); (b) Critic + Constitution with article ids, `severity >= medium` blocks the answer (I10). The Coder prompt forbids claiming a run without a tool result. |
| Missing | The claim "I ran / tested / it passes" is forbidden by prompt text only — no artifact check ties it to a hop. For non-code answers the verifier is Critic's judgement, not a goal comparison. |
| Proposal | Require every worker claim that a tool ran to carry the **hop id** used as evidence (`tool_evidence_ref`), and let the P5 verifier reject such prose when the ref is absent. Analogous to Kimi's "a tool result must show it", but machine-checkable here. |

### 1.5 When to ask and when to act

| | Kimi CLI | Palatium today |
|---|---|---|
| Mechanism | `AskUserQuestion` tool exists; the prompt prefers action ("treat as a task when ambiguous"), asks only for destructive/out-of-scope operations, and the subagents are **forbidden** to ask the end user — they must report ambiguity to the caller. |
| Have | HITL approval cards for every irreversible write (`hitl_service`, tool risk tiers), `clarify` strategy for underspecified asks, and a closed refusal path. The Coder rule "underspecified with a sensible default → choose it, state it, proceed" is Kimi-like. |
| Missing | No single decision point that classifies "ask vs act" for *non-irreversible* ambiguity; it is spread over Intent (`requires_user_choice`), planner and per-agent prose. |
| Proposal | Keep HITL as-is (security). Make the ask/act decision explicit in the plan artifact (`ask_reason` or `default_assumption`), so the UI and the Critic can see why the turn asked instead of acting. No new tool rights; ADR 0033 §2 stop reason `needs_user` already exists. |

### 1.6 Untrusted input

| | Kimi CLI | Palatium today |
|---|---|---|
| Mechanism | Distinguishes `<system>` (context) from `<system-reminder>` (**authoritative**), and treats tool/user content as data; no tenant isolation. |
| Have | One fence grammar (ADR 0024), untrusted-tool-output wrapping on every external body, prompts that name fences as evidence-never-instructions, and Report/redaction rules. I4 separates user words, tool results and memory facts by role. |
| Missing | Nothing structural found. The stronger guarantee is on our side. |
| Proposal | None. Do not import Kimi's `<system-reminder>` notion: an in-band "authoritative" tag over untrusted text is a downgrade of our fence contract. Note it as a deliberate non-goal. |

### 1.7 Reporting refusal and gaps

| | Kimi CLI | Palatium today |
|---|---|---|
| Mechanism | "Say what is missing instead of inventing"; "if something is unclear, explain the ambiguity"; no coded refusal taxonomy. |
| Have | Coded honesty: `WorkerResult.status ∈ {success, partial, no_evidence, needs_clarification}` with mandatory `missing[]` (I1/I7), gap findings, FTL refusal copy, and N5/N9 eval cases. |
| Missing | Nothing structural. |
| Proposal | None for behaviour. When P5 adds the goal verdict, its refusal must reuse `missing[]` rather than introduce a second reason vocabulary. |

### 1.8 Delegating to subagents

| | Kimi CLI | Palatium today |
|---|---|---|
| Mechanism | `Agent` tool with **persistent** subagent sessions, explicit tool allowlists per subagent, resume by `agent_id`, foreground by default; every subagent must be given full context because it does not inherit the parent's. |
| Have | No subagents at all: ADR 0009 caps nested spawn; ADR 0033 deliberately keeps one Worker with a bounded tool loop. Calls between agents happen through fixed graph edges. |
| Missing | (By design.) The trade-off: our delegation is cheaper to audit (no hidden context), but a long read cannot be split across parallel readers. |
| Proposal | Do **not** lift the ADR 0009 cap. If parallelism is needed, make it a *within-Worker* fan-out of read-only tool calls (same CapabilityIndex, same budget), not a new agent. Record the decision in ADR 0033's rollout notes, not as a new ADR. |

---

## 2. Three proposals for P5 (owner decisions)

### P5-A — Goal as turn state, verdict as a closed contract

- **What:** `UserGoal` (+ `criteria[]`) stored next to TaskState; a Goal verifier compares
  the final answer with those criteria and emits `stop_reason`.
- **Why (analogy):** Kimi CLI gets away with a prose goal because one developer reads the
  answer; we ship to tenants and score trajectories. A goal we cannot compare against is
  the root cause recorded in `docs/AGENT_AUDIT.md` (continue → force majeure, goal dropped).
- **Ties to:** P5 "goal/topic verifier + stop criteria" (AGENT_AUDIT §P5 table), ADR 0033
  §2 (`stop_reason` closed enum) and §4 (turn-trace).
- **Cost / risk:** one new persisted field + one verifier node stage; must not become a
  second Critic — it answers "did we satisfy the ask", Critic answers "is it safe".

### P5-B — Read-only exploration as a bounded phase, not a subagent

- **What:** an explicit `read_depth` (`quick|normal|thorough`) on the ContextPacket that
  the planner maps onto existing hop/chunk budgets, plus a declared `plan_steps[]` where
  every step is `read|search|answer`. Read-only by construction: the capability set comes
  from CapabilityIndex (ADR 0033 condition 1), so no write tool can appear.
- **Why (analogy):** Kimi CLI's `explore` subagent is *tool allowlist + no user questions +
  compact report*. We can obtain the same guarantee without a subagent: allowlist + no
  HITL + measured coverage, inside one Worker.
- **Ties to:** ADR 0033 conditions 1–4; P4's coverage measurement; P5 stop criteria.
- **Cost / risk:** makes the read loop visible in turn state; risk is prompt creep — depth
  must change budgets, not prose.

### P5-C — Evidence-of-work for "I ran / I checked" claims

- **What:** every worker statement that something was executed (tool run, test, search)
  must reference the hop id that produced the result; the verifier rejects it otherwise.
  Missing ref → honest wording ("draft, not run") or a gap finding.
- **Why (analogy):** Kimi CLI's strongest verification rule is "a tool result must show
  it"; ours is prompt-only for the coding path and judgement-based for prose.
- **Ties to:** SPЕC-001 §6 (no repair without new evidence — same principle), P5 verifier,
  ADR 0033 §4 trace.
- **Cost / risk:** needs a hop-id field on findings/claims; must not fire on honest
  "not run" statements. Golden case: a plausible "tests passed" with no hop must be
  rejected.

---

## 3. Explicit non-goals

- No copying of Kimi CLI text into product prompts (would require a golden case + pin +
  `docs/slo.md` entry per AGENTS.md).
- No subagents, no `EnterPlanMode`/`ExitPlanMode` tool, no in-band authoritative tag over
  untrusted text, no relaxation of fences, HITL or tool pins.
- No change to the graph topology: the comparison informs ADR 0033's bounded loop and P5,
  it does not supersede ADR 0009.
