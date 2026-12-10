# ADR — архитектурные решения

Зачем папка: часть решений не выводится из кода и не помещается в правило. Правило
(`.cursor/rules/**`) — это **норма** («делаем так»); ADR — **основание** («почему решили
так, что отвергли и чем за это платим»). Через полгода читатель кода найдёт норму, но не
найдёт причину, а причина — единственное, что защищает решение от случайного отката.

Формат и правила — правило **086-documentation**.

## Когда писать

Пишем, когда решение:

- необратимо или дорого меняется (схема БД, протокол, модель данных, граница доверия);
- влияет на много компонентов сразу (выбор транспорта, формат контракта, движок памяти);
- отвергает очевидную альтернативу — и это будет удивлять (почему **не** X).

Не пишем на каждый PR, «на всякий случай» и на решения, полностью выводимые из правила.
ADR — не бюрократия, а страховка от повторного обсуждения одного и того же.

## Как писать

- Файл: `docs/adr/NNNN-kebab-case-title.md`; номер — четыре цифры, строго по возрастанию,
  без переиспользования. Ссылки на ADR — по номеру, не по заголовку.
- Один ADR = одно решение. Если их два — это два ADR.
- Задним числом ADR **не переписывается**: решение меняется новым ADR со статусом
  `accepted`, а старый получает `superseded by NNNN`. История компромисса — часть ценности.
- **Constitution / verify-промпты:** правка → `[constitution-update]` в PR + обновление
  `constitution_sha256` / `verify_prompts_sha256` в [ADR-0010](0010-agents-audit-w1-w6-closure.md)
  + прогон behavioral evals (W7.3). Тихий drift hash ловит
  `test_w7_constitution_hash_matches_adr`.
- Статусы: `proposed` → `accepted` | `rejected`, плюс `superseded by NNNN`.
- Язык — русский; код, имена и пути — как в репозитории.

## Шаблон

```markdown
# NNNN. <Решение одной строкой>

- **Статус:** proposed | accepted | rejected | superseded by NNNN
- **Дата:** YYYY-MM-DD
- **Правило-владелец:** <номер правила, если решение нормируется>

## Контекст

Что вынудило решать: ограничение, инцидент, требование. Без контекста решение
выглядит произвольным — и будет «упрощено» первым, кто не знает причин.

## Решение

Что именно решили, в утвердительной форме и в терминах репозитория (пути, классы, порты).

## Рассмотренные альтернативы

- **<Альтернатива>** — почему отвергнута (конкретная цена, а не «сложно»).

## Последствия

- Что становится проще; что — дороже и где это почувствуется.
- Что придётся сделать отдельной задачей (миграция, обратная совместимость, долг).
```

## Реестр

<!-- Новый ADR добавляется строкой сюда и в индекс docs/README.md обязательно. -->

| ADR | Тема | Статус |
|---|---|---|
| [0001](0001-inference-gateway-latency.md) | Inference latency на corporate gateway | accepted |
| [0002](0002-global-retention-scheduler.md) | Global retention: CronJob + retention DB role | accepted |
| [0003](0003-postgres-checkpointer-session-ttl.md) | Short-term: Postgres checkpointer + retention TTL | accepted |
| [0004](0004-hybrid-memory-not-neo4j-only.md) | Hybrid memory SoT; reject Neo4j-only Cortex | accepted |
| [0005](0005-content-document-response-shapes.md) | Единый `ContentDocument` + `response_shape`; reject per-scenario schemas | accepted |
| [0006](0006-canvas-server-authoritative-documents.md) | Canvas = server-authoritative `ContentDocument`; reject Yjs CRDT | accepted |
| [0007](0007-vision-image-parts.md) | Vision как `ImagePart` сообщения, не base64 в тексте; OCR остаётся | accepted |
| [0008](0008-memory-origin-trust-ceiling.md) | Origin ceiling + staged trust (ASI-06) на medium | proposed |
| [0009](0009-langgraph-supervisor-workers.md) | LangGraph Supervisor→workers→Critic; reject Swarm/SDK rewrite | accepted (superseded in part by 0033) |
| [0010](0010-agents-audit-w1-w6-closure.md) | Audit W1–W6 closure: baselines, fail-soft PII, reserve triggers | accepted |
| [0011](0011-observability-cost-contracts.md) | Observability, cost & contracts (W7–W8) | accepted |
| [0012](0012-product-quality-evals.md) | Product-quality evals (W9): semantic / context / multi-turn / formatter | accepted |
| [0013](0013-memory-scope-and-curation.md) | Memory scope (`use_memory`) + verified fast-path promote / clear (W11) | accepted |
| [0014](0014-evidence-is-projected-not-generated.md) | Evidence проецируется из `WorkerResult`; schema-fail не меняет контракт | accepted |
| [0015](0015-answer-shape-is-server-owned.md) | Ответ первой строкой; форма ответа из измерения; каталог навыков без тихой потери | accepted |
| [0016](0016-skill-search-full-index-retrieval.md) | `skill_search`: полный индекс навыков доступен при ограниченном каталоге | accepted |
| [0017](0017-wide-table-becomes-cards-on-phone.md) | Широкая таблица на телефоне — стопка карточек с подписью колонки, а не боковой скролл | accepted |
| [0018](0018-docx-export-parity.md) | DOCX — второй носитель того же `ContentDocument`, не второй писатель | accepted |
| [0019](0019-memory-extractor-evidence-and-scope.md) | Memory extractor: цитата из реплики `user`, tier'ы `user`/`thread`, отказ ≠ success | accepted |
| [0020](0020-voice-model-owns-language.md) | Детерминированно — гарантии и системный текст; язык, тон, понимание намерения — модель (Voice) | accepted |
| [0021](0021-pending-file-choice-answered-in-words.md) | Ответ на карточку выбора файла словами: состояние на один ход, выбор по списку карточки | accepted |
| [0022](0022-provenance-is-server-assigned.md) | Провенанс назначает сервер: типизированное поле + каталожный блок, не текст модели | accepted |
| [0023](0023-assumption-is-server-assigned.md) | Допущение — вторая ось доверия: `DocumentMeta.assumption` + каталожный блок первым кадром; основание — закрытый `AssumptionBasis` → `assumption_basis_*` (11 локалей), метрика `trust_notice_total`; `legacy_markdown` deprecated | accepted |
| [0024](0024-one-fence-grammar.md) | Одна грамматика untrusted-конвертов в `core/prompting/fences.py`: билдеры/парсеры/санитайзер входа, AST-гейт на литерал `<<<` | accepted |
| [0025](0025-deterministic-emit-never-shows-envelopes.md) | Deterministic-эмит Formatter не показывает конверты: снять оболочку или уйти на LLM-путь | accepted |
| [0026](0026-memory-entry-author-column.md) | Автор записи памяти: nullable `author_user_id` + DELETE-политика для clear (черновик; миграция не входит) | proposed |
| [0027](0027-magma-lite-entity-edges.md) | MAGMA-lite entity edges: острова MemoryFact ожидаемы; typed edges — отдельная волна + HITL | accepted |
| [0028](0028-conversation-first-writer.md) | Диалог — истина писателя; шаблон social retired (I13/I20) | accepted |
| [0029](0029-server-python-code-execute.md) | Серверный Python Run: HITL-bound one-shot sandbox; coder draft-only | proposed |
| [0030](0030-edms-mcp-thin-adapter.md) | EDMS MCP тонкий адаптер Канцлер; reject fat AI MCP | accepted |
| [0031](0031-edms-embed-token-exchange.md) | Embed auth: SED exchange + server-bound bearer | accepted |
| [0032](0032-answer-source-routing.md) | Ось `answer_source` — мир ответа; reject phrase-if routing | accepted |
| [0033](0033-bounded-model-driven-tool-selection.md) | Bounded model-driven tools в Worker; граф = safety scaffold (supersedes 0009 in part) | accepted |
| [0034](0034-answer-channel-vs-turn-metadata.md) | Ответ = `blocks`, метаданные (`findings`, `confidence`) = отдельный канал `turn_meta` | proposed |
| [0035](0035-skills-catalog-single-source.md) | Каталог навыков: один источник на диске + read-only `GET /api/skills`; reject browser-mock | accepted |
| [0036](0036-skill-catalog-budget-and-russian-descriptions.md) | 81 навык: бюджет каталога 8000 + русское описание как контракт маршрутизации; скрипты паков копируются | accepted |
| [0037](0037-skill-reference-body-then-reference.md) | `skill_reference` = тело `SKILL.md`, затем `reference.md` (уточняет 0035 §3) | accepted |
| [0038](0038-vendored-skill-scripts-lint-scope.md) | Скрипты skill-паков: вендорный код вне стилевого линта, под провенанс/compile/syntax-гейтом | accepted |
| [0039](0039-runtime-dependency-closure.md) | Module-level импорт в `src/` = core-зависимость: python-docx/pyyaml/python-multipart/pillow в `dependencies`, deepeval вне lock, гейт `check_declared_deps` | accepted |
| [0040](0040-generated-document-attachments.md) | Экспортированный PDF/DOCX = вложение: `origin` (`uploaded`/`generated`/`sandbox`) + `source_task_id`; список файлов треда читается с сервера | accepted |
| [0041](0041-xlsx-export-and-chart-raster.md) | XLSX — третий носитель (`POST /api/documents/export/xlsx`), `ChartBlock` → PNG без matplotlib, `openpyxl` в core | accepted |
| [0042](0042-deterministic-general-request-routing.md) | Детерминированная маршрутизация general-запроса | proposed |
| [0043](0043-document-tools-vs-connectors.md) | Документные инструменты (PDF/Excel/Word) — наша функция; Gmail/Calendar/Drive/Outlook/Email — внешние коннекторы за OAuth и HITL | proposed |
| [0044](0044-run-click-is-consent.md) | Run-клик в Python-фенсе = согласие: `/execute` запускает сразу, без второй карточки; step-up остаётся на карточном пути | accepted |
| [0045](0045-agentic-tool-loop-in-researcher.md) | Agentic tool loop в Researcher: модель выбирает шаг (json_schema), платформа держит ворота (пины/HITL/RBAC); planner → подсказка/быстрый путь; расширяет 0033 | proposed |
