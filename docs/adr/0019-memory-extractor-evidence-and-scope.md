# 0019. Memory extractor: доказательство из реплики `user`, tier'ы `user`/`thread`, отказ ≠ success

- **Статус:** accepted
- **Дата:** 2026-11-23
- **Правило-владелец:** 060, 020; аудит плейбука 2026-11-23 (S-06)
- **Связанные:** [ADR 0004](0004-hybrid-memory-not-neo4j-only.md), [ADR 0008](0008-memory-origin-trust-ceiling.md), [ADR 0013](0013-memory-scope-and-curation.md)

## Контекст

Sleep-time extract — единственный путь, который пишет **выведенную** (`inferred`) память
из текста, который модель не контролирует: транскрипт диалога. До этого решения
`MemoryKeeperAgent` доверял собственному JSON:

- `scope` принимался любым (`org` включительно) — одна фраза в чате могла создать
  org-wide факт без HITL, хотя ADR 0013 оставляет повышение до org отдельному
  подтверждённому пути;
- у факта не было обязательного доказательства: `confidence` модели был единственным
  «подтверждением», а галлюцинация с `confidence=0.9` не отличалась от цитаты;
- при падении LLM/схемы агент возвращал `status="success"`, `confidence=1.0` и пустой
  список фактов. Очередь считала job выполненным и транскрипт терялся без retry.

Poisoning-риск ASI-06 (ADR 0008) закрывался origin/trust ceiling'ом на medium, но не
мешал самому экстрактору выдумать факт, которого пользователь не произносил.

## Решение

1. **Extractor-only tier'ы.** В `application/agents/memory_keeper/schema.py` тип scope для
   wire-схемы сужен до `Literal["user", "thread"]` (`ExtractorScope`). `MemoryScope` в
   domain не меняется: `org` остаётся валидным для `save_memory`, HITL и promote (ADR 0013).
   Парсер отбрасывает факт с `scope=org` (`reason=scope_not_allowed`), а не понижает его
   молча — иначе kind-based routing (`incident` → org) вернул бы тот же эффект.
2. **Доказательство обязательно.** `MemoryFactWire` и `MemoryFactCandidate` получают
   `evidence_quote` и `source_role` (`"user"`). После парсинга
   `filter_unsupported_facts` нормализует пробелы и требует, чтобы цитата (не короче
   `MIN_EVIDENCE_QUOTE_CHARS = 12`) дословно входила в сегмент `user:` из
   `transcript_excerpt`. Цитата, найденная только в реплике ассистента, доказательством не
   является. Отброс считается в `palatium_memory_extract_fact_dropped_total{reason}`
   (`quote_not_in_user_turn`, `sensitive_pii`, `scope_not_allowed`).
3. **Чувствительные категории.** Существующий платформенный детектор
   `application/services/pii_gate.classify_for_write` (никаких новых regex) отбрасывает
   факт с контактами/банковскими/документными данными (`reason=sensitive_pii`). TTL не
   дублируется в экстракторе: им владеет `RetentionPolicy` — `trust="inferred"` уже
   ограничен `RetentionWindows.memory_inferred_days` (ADR 0008/0003).
4. **Отказ ≠ success.** `MemoryKeeperAgent` на исключении LLM возвращает
   `AgentOutput(status="failure", confidence=0.0, error_message=LLM_STAGE_FAILURE)`;
   пустой список фактов больше не выдаётся за уверенность `1.0`. `agent_bridge` пропускает
   `failure` в `MemoryKeeperTaskResult`, а `MemoryExtractService._process_job` поднимает
   `MemoryExtractStageError` — очередь вызывает `fail()` и применяет backoff, вместо
   `complete()` на потерянном транскрипте.
5. **Пин промпта.** `memory_keeper.system` перепинен в
   `application/agents/evals/prompt_revisions.py` (LF-нормализованный sha256), потому что
   промпт теперь требует цитату из реплики `user` и запрещает `org`/PII.

## Рассмотренные альтернативы

- **Доверять `confidence` LLM** — отвергнуто: это ровно тот сигнал, который галлюцинация
  завышает; проверка должна быть детерминированной и серверной.
- **Молча понижать `org` до `thread`** — отвергнуто: меняет смысл факта без сигнала;
  парсер не знает, была ли это ошибка модели или намерение, поэтому факт отбрасывается.
- **Писать новый PII-regex в memory_keeper** — отвергнуто (дублирование политики):
  платформа уже владеет `classify_for_write`, и расхождение двух детекторов создало бы
  дыру в одной из веток.
- **Возвращать `success` с пустым списком** — отвергнуто: неотличимо от «фактов нет», из-за
  чего retry никогда не срабатывает; backoff принадлежит очереди, а не агенту.
- **Новый TTL-ключ в `memory_keeper/config.py`** — отвергнуто: второй clock разошёлся бы с
  `RetentionPolicy`; конфиг экстрактора хранит только порог доказательства
  (`MIN_EVIDENCE_QUOTE_CHARS`).

## Последствия

- Промпт и wire-схема меняются одновременно; старые кассеты/фикстуры без `evidence_quote`
  теперь дают отброшенные факты, поэтому фикстуры обновлены вместе с пином.
- Поддельные или отсутствующие цитаты не попадают в medium; цена — рост
  `memory_extract_fact_dropped_total{reason}` виден в метриках сразу.
- `failure` от экстрактора означает retry: при устойчиво-битом провайдере job уходит в
  dead-letter по политике очереди, а не «успешно» теряет транскрипт.
- Fence транскрипта (nonce между enqueue и extract, S-02) остаётся отдельной задачей:
  цитата-проверка снижает poisoning, но не доказывает, что транскрипт не подменён между
  постановкой в очередь и чтением.
