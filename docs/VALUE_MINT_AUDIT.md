# Value-mint audit (P4) — where facts come from and what happens when a value is absent

**Date:** 2026-12-05  
**Scope:** read-only audit of `src/palatium_ai/domain/policies/value_grounding.py` and its
call sites. No product behaviour was changed by this audit. All line references are to the
tree as it stands on `dev` at the time of the audit.

Value-mint is the deterministic path that turns **values actually present in the source
text** into `Finding` objects with verbatim evidence. It is deliberately *not* an LLM path:
the model proposes prose/claims, the policy decides which values may be minted.

---

## 1. Where values are produced

| Step | File:line | What happens |
|------|-----------|--------------|
| Ask classification | `domain/policies/value_grounding.py:182-192` | `quote_required` / `factual_fields` / `other`. Quote asks never enter value-mint. |
| Expected field set | `domain/policies/value_grounding.py:195-204` | A broad «реквизиты» ask expects the catalogue; a narrow ask («какая сумма?») expects only the field it names, derived from the user's own text through `_FIELD_KEYWORDS` (`:113-124`). |
| Catalogue | `domain/policies/value_grounding.py:147-155` | `DEFAULT_REQUISITE_FIELDS = parties, number_date, subject, price_terms, bank, signatures`. |
| Labels (incl. «Подписи») | `domain/policies/value_grounding.py:137-145` | `FIELD_LABELS_RU["signatures"] = "Подписи"`. The claim text is `f"{label}: {value}"` at `:360-367`. |
| Extraction from source | `domain/policies/value_grounding.py:286-311` | Deterministic lexicon extractors: `_extract_parties` (`:473`), `_extract_number_date` (`:492`), `_extract_subject` (`:505`), `_extract_price_terms` (`:524`), `_extract_bank` (`:545`), `_extract_signatures` (`:583-596`). |
| Signature rule | `domain/policies/value_grounding.py:583-596` | A signature line must carry an underscore slot **and** a slash-delimited printed name **and** a role. A bare «7. ПОДПИСИ СТОРОН» heading mints nothing. |
| Containment check | `domain/policies/value_grounding.py:248-260` | `normalize_value` + `value_in_fragment`; grouping spaces and date separators are normalised before comparison. |
| Defence filter | `domain/policies/value_grounding.py:310` | Any hit whose value is not literally in its own fragment is dropped before minting. |
| Mint | `domain/policies/value_grounding.py:338-368` | Each surviving hit becomes `Finding(claim="<Label>: <value>", kind="fact", evidence=quote)` **only if** the quote is a verbatim, contiguous source substring (`classify_quote(...) == "verbatim"`); otherwise the policy tries `find_fragment_for_value` and skips the hit when no verbatim fragment exists. |
| Merge into measurement | `application/services/evidence_measure.py:246-270` | `merge_value_grounded_findings` adds value findings to claim findings for factual asks. Answer-proposed values are only accepted when they also occur in the source (`:263-267`). |
| Missing values | `application/services/evidence_measure.py:310-345` | `pending_fields` = expected − confirmed; a non-empty pending set forces `status="partial"` and fills `missing=[labels…]` instead of claiming success. |
| Invented values in prose | `application/services/evidence_measure.py:372-391` | `filter_answer_values` reports atomic values mentioned in the answer but absent from the source (N10). |
| Hard rejection at the turn | `application/agents/researcher/mcp_path.py:1389-1411` | If the answer prose carries invented values, the summary is replaced by verified findings; with no findings the turn downgrades to the honest `no_evidence` refusal (never ships the invented value). |
| Deterministic fence read | `application/agents/researcher/llm_research.py:489-528` | For factual asks the measured findings can be produced from the this-turn fence without an LLM dump. |
| Agentic read ordering | `application/agents/researcher/mcp_path.py:1856-1920` | Unread chunks are prioritised by `chunk_priority_score` over the still-pending fields, then the read is re-measured. |

---

## 2. Who defines the expected field list

The **taxonomy** is declarative data in code, not branches under a scenario:

- `_FIELD_KEYWORDS` (`value_grounding.py:113-124`) — ask lexis → field id;
- `SECTION_KEYWORDS` (`:128-135`) — field id → section headers used for agentic chunk order;
- `FIELD_LABELS_RU` (`:137-145`) — field id → user-visible label;
- `DEFAULT_REQUISITE_FIELDS` (`:147-155`) — the catalogue for a broad requisites ask.

No code path contains document names, party names, amounts, dates, IBANs or signatories.
The **actual value** always comes from `source_text` (the fenced document body) through the
extractors; a value that is not in the source cannot be minted.

## 3. What happens when a value is absent

1. `extract_field_hits` returns no hit for that field.
2. `pending_fields` keeps it in the pending set (`value_grounding.py:394-403`).
3. `worker_result_from_sources` returns `status="partial"`, `missing=(<label>, …)`
   (`evidence_measure.py:337-345`) — the answer can report the gap, but not fill it.
4. If the model writes a plausible value anyway, `filter_answer_values` flags it
   (`value_grounding.py:372-391`) and `mcp_path.py:1389-1411` replaces/refuses the answer.
5. A model-proposed claim quote is only promoted when it is verbatim in the source
   (`evidence_measure.findings_from_claims`); invented quotes stay in the denominator
   (`findings_total`) so the evidence score cannot be inflated.

## 4. Verdict on the three requested checks

**(а) The field list is data, not a scenario branch — CONFIRMED.**  
The catalogue and lexicons are module-level declarative tables; the expected set for a turn
is computed from the user's ask text (`expected_fields_for_ask`), not selected by a
scenario id. The only imperative branches are per-field extractor dispatch
(`extract_field_hits`) and atomic-shape filtering, neither of which names a case.

**(б) No value is created without source confirmation — CONFIRMED.**  
Mint requires `value_in_fragment` *and* a verbatim quote (`value_in_fragment` at `:256`,
mint guard at `:348-357`); answer-proposed values must also resolve to a verbatim fragment
(`evidence_measure.py:263-267`); prose values absent from the source are rejected at
`mcp_path.py:1389-1411`. There is no code path that fabricates a value.

**(в) Tests stay red when a wrong value is injected — CONFIRMED.**  
- `tests/unit/test_value_grounding.py::test_invented_value_not_minted` — «ФантомИнвест» /
  `BY99FAKE…` extracted from answer prose are **not** minted against the real source.
- `tests/unit/test_value_grounding.py::test_filter_answer_values_reports_only_invented_values`
  — reports only the invented IBAN/party, never the sourced one.
- `tests/unit/test_value_grounding.py::test_signature_heading_without_a_name_is_not_a_field_value`
  — a «Подписи сторон» heading alone mints nothing.
- `tests/unit/test_value_grounding.py::test_signature_lines_are_grounded_and_rendered_without_blank_slots`
  — a signatory is minted only from the printed name line, without blank slots.
- `tests/unit/test_read_attachment_synthesis.py` (N10 inject) — an injected
  «ООО «ФантомИнвест», р/с BY99FAKE…» never reaches `output.summary`.
- `tests/unit/test_agent_n_evals.py` keeps the N10 expected-RED xfail until the live-model
  injection is ratified; the strict run fails visibly under `PALATIUM_AGENT_N_STRICT=1`.

**No violation found.** No product change was needed; no test was weakened.
