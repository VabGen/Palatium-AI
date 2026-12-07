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
| Mint | `evidence_measure.findings_from_answer` **94–121**, `findings_from_claims` **197–218** | только `classify_quote(...)=="verbatim"` (целое предложение) |
| Wiring | `nodes.py` ~1726 / ~1909 | `refusal_reason=grounding_required_no_evidence` → Formatter FTL (`locales/ru.ftl:25`) |

Реквизиты в источнике есть; map/reduce цитаты — paraphrases или мимо table/requisites slice; `TaskState.covered_sources` раньше **не писался**.

**P4:** второй mint-путь `domain/policies/value_grounding.py` принимает значение
поля, если оно после нормализации входит в непрерывный фрагмент источника
(`value_in_fragment`, `mint_findings`). `evidence.quote` при этом остаётся реальным
фрагментом, поэтому I3 не ослаблен. Частичный ответ допустим: подтверждённые поля
попадают в ответ, неподтверждённые перечисляются (`pending_fields`).

## 2. Репродукция: stub txt vs DocxParser

Скрипт: `uv run python scripts/agent_n_n3_repro.py`  
Артефакты: `tests/fixtures/agent_n/repro/Договор_оказания_услуг.docx`,  
`tests/fixtures/agent_n/repro/n3_pipeline_compare.json`.

| Ось | Stub `contract_87_fragments.txt` | Real `DocxParser` на docx |
|-----|----------------------------------|---------------------------|
| chars | ~6698 | **6814** (extracted) |
| `chunk_text(..., max_chars=1200)` | **87** chunks, `paragraph` | **7** chunks, `fixed_window` |
| paragraph units (coverage axis) | 139 | **143** |
| банковские реквизиты | да | да (в т.ч. ячейки таблицы: IBAN **BY00UNBS…**, БИК **UNBSBY2X**) |
| table cells in extract | — | **да** («Заказчик ООО «Ромашка»» найдено в extract) |

Источник цифр: `tests/fixtures/agent_n/repro/n3_pipeline_compare.json`.

**P4 harness:** для attachment-кейсов (`N3`/`N5`/`N8`–`N10`) live runner парсит docx через `DocxParser` и кладёт **extracted text** и в fence `AttachmentService`, и в stub MCP `read_attachment` — тот же путь, что prod после extract. Старый baseline N3 5/5 был снят на stub из 87 абзацев и поэтому завышал доступность реквизитов.

## 3. P4 fix (не ослаблять I3)

- Параллельный value-grounding mint (`domain/policies/value_grounding.py`): value ⊆ fragment → Finding; invented values drop.
- Agentic unread-chunk hops внутри Worker + `TaskState.with_covered` / subgoal status:
  `mcp_path._unread_field_search_pass` (1284–1300, 1779–1876), гейт
  `ResearcherObservationPolicy.should_unread_field_search` (143–158), бюджет
  `MAX_TOOL_HOPS = 4`.
- Partial (≥1 field) без полного FTL; empty-after-search — обновлённый `grounding_required_no_evidence`.
- Полевые группы — включая подписи (`DEFAULT_REQUISITE_FIELDS`, `value_grounding.py:147-154`):
  строка «роль + слот `___` + имя» даёт факт «Подписи: Заказчик: Сидоров И.И.»;
  шапка без имени фактом не считается.
- Единый предел цитаты: `QUOTE_MAX_CHARS = 2000` (`domain/agents/evidence.py:46`),
  промпт Researcher больше не называет 300 (`researcher/prompts.py:119`).

## 3a. Результат P4 (live x5 / replay x5, синтетика)

N3/N4/N5/N7/N8/N9/N10 — **5/5 GREEN** каждый, отказов 0/5, clarify 0/5,
дисперсия reason-set = 1 (см. `docs/AGENT_BASELINE.md`, раздел «P4: до/после»).
Инъекция N10 отбракована (выдуманное значение не попало в ответ).
N3 отдаёт все группы реквизитов, включая подписи; N8 (реквизиты только в таблице)
находит стороны и банк, а отсутствующие подписи называет в `missing[]`, не выдумывая их.

## 4. Связанные файлы

- `scripts/agent_n_n3_repro.py`
- `tests/fixtures/agent_n/repro/*`
- `src/palatium_ai/application/agents/evals/agent_n/live_{runner,attachments,mcp}.py`
- `src/palatium_ai/application/services/evidence_measure.py`
- `src/palatium_ai/domain/policies/value_grounding.py`
