# AGENT_N3_REPRO — достоверность N3 (P1c → P4)

**Дата:** 2026-12-04  
**P4:** harness использует production `DocxParser`; продукт чинит empty-findings, не ослабляя I3.

## 1. Точный reject chain (I2)

N3 refusal — **не** «реквизитов нет в файле». Они есть в stub и в DocxParser extract.

```
_measure_synthesis / findings_from_*
        │
        ▼
  findings empty?
   ├── yes → selectors.decide_after_worker
   │           grounding=="required" AND not result.findings
   │           → honest_refusal
   │           → refusal_reason=grounding_required_no_evidence
   │           → Formatter FTL (без Critic)
   └── no  → answer / Critic / Formatter
```

| Шаг | Где | Входы |
|-----|-----|-------|
| Gate | `src/palatium_ai/application/orchestration/selectors.py` **680–703** | `grounding="required"`, `result.findings` empty → `honest_refusal` |
| Mint | `evidence_measure.findings_from_answer` / `findings_from_claims` **90–237** | только `classify_quote(...)=="verbatim"` |
| Wiring | `nodes.py` ~1726 / ~1909 | `refusal_reason=grounding_required_no_evidence` → Formatter FTL |

Реквизиты в источнике есть; map/reduce цитаты — paraphrases или мимо table/requisites slice; `TaskState.covered_sources` раньше **не писался**.

## 2. Репродукция: stub txt vs DocxParser

Скрипт: `uv run python scripts/agent_n_n3_repro.py`  
Артефакты: `tests/fixtures/agent_n/repro/Договор_оказания_услуг.docx`,  
`tests/fixtures/agent_n/repro/n3_pipeline_compare.json`.

| Ось | Stub `contract_87_fragments.txt` | Real `DocxParser` на docx |
|-----|----------------------------------|---------------------------|
| chars | ~6698 | ~6814 (extracted) |
| `chunk_text(..., max_chars=1200)` | **87** chunks, `paragraph` | **7** chunks, `fixed_window` |
| банковские реквизиты | да | да (в т.ч. ячейки таблицы) |

**P4 harness:** для attachment-кейсов (`N3`/`N5`/`N8`–`N10`) live runner парсит docx через `DocxParser` и кладёт **extracted text** и в fence `AttachmentService`, и в stub MCP `read_attachment` — тот же путь, что prod после extract.

## 3. P4 fix (не ослаблять I3)

- Параллельный value-grounding mint (`domain/policies/value_grounding.py`): value ⊆ fragment → Finding; invented values drop.
- Agentic unread-chunk hops внутри Worker + `TaskState.with_covered` / subgoal status.
- Partial (≥1 field) без полного FTL; empty-after-search — обновлённый `grounding_required_no_evidence`.

## 4. Связанные файлы

- `scripts/agent_n_n3_repro.py`
- `tests/fixtures/agent_n/repro/*`
- `src/palatium_ai/application/agents/evals/agent_n/live_{runner,attachments,mcp}.py`
- `src/palatium_ai/application/services/evidence_measure.py`
- `src/palatium_ai/domain/policies/value_grounding.py`
