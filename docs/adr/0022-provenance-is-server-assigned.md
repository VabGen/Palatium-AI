# 0022. Провенанс ответа назначает сервер и рисует документом, а не модель текстом

- **Статус:** accepted
- **Дата:** 2026-11-23
- **Правило-владелец:** 000 (I2, I7), 020 (fail-closed), 040 (наблюдаемость), 055 (принципиальные правки), 065 (инженерия контекста)

## Контекст

Ход, ответивший без попаданий в источники (`execution.grounding_degraded`), получал
дисклеймер строкой:

```python
disclaimer = "Ответ без подтверждения во внешних источниках.\n\n"
worker_summary = disclaimer + worker_summary  # node_inputs.py, до этой волны
```

Это не косметика, а дефект класса «гарантию пишет модель»:

1. **Текст попадал в канал модели.** `worker_summary` — это проза воркера, вход
   форматера. Баннер становился *материалом*, а не метаданными: модель могла его
   выбросить, переписать, утопить в середине, а на живом ходе — развернуть одну строку
   в страницу объяснений, которую пользователь читает как наш отказ. Детерминированные
   короткие отказы при этом уже существовали (`formatter/messages.py`,
   `GroundingPolicy.required_empty_clarification`, `grounding.py:78-92`) — то есть
   «переписать промпт форматера короче» лечило бы следствие промптом, что запрещено 055.
2. **Строка была жёстко русской.** Одиннадцать локалей и гейт паритета
   (`test_i18n_catalog_parity.py`) существовали, а гарантия шла мимо каталога.
3. **Дедуп держался на `startswith` по отрендеренному тексту.** Модель, переписавшая
   баннер, ломала дедуп; повторный проход `align_formatter_meta` мог поставить второй.
4. **Кэш ответов не различал провенанс.** Ключ L1 включал `source_content` с баннером,
   поэтому «проверенный» и «непроверенный» ответы с одинаковым телом либо делили запись,
   либо теряли признак.

Практика 2026 формулирует норму прямо. OWASP Agent Control Standard, раздел
`provenance`: «Provenance is framework-assigned (normative)… never inferred by the model,
never a content judgment, and never a producer claim»; «LLM-authored Provenance is not a
conformant producer mode». Anthropic Citations и OpenAI Citation Formatting требуют того
же разделения на другом материале: модель выдаёт ссылку на источник, а **система**
рендерит атрибуцию и локатор. Общий принцип детерминированных пайплайнов —
«schema fixes shape, not meaning; validate and render in code; deterministic fallback».

## Решение

### 1. Провенанс — типизированное поле, не строка

- `domain/content/content_document.py`: `ProvenanceState = Literal["verified", "unverified"]`
  и `DocumentMeta.provenance: SkipJsonSchema[ProvenanceState] = "verified"`.
  `SkipJsonSchema` — несущий: `ContentDocument` уходит провайдеру как strict-схема, а
  поле в схеме становится **обязательным** — модель пришлось бы объявить собственную
  достоверность. Тот же приём, что у `verbosity_budget` и `citations`.
- `domain/agents/formatter.py`: `FormatterInput.provenance`, вычисляется в
  `build_formatter_input` из измеренного `execution.grounding_degraded` (и не взводится
  для policy-refusal: отказ уже говорит, что источника нет).

### 2. Копию рисует граница документа, а не модель

`application/agents/formatter/provenance.py::ProvenanceNotice`:

- строка берётся из каталога (`provenance_unverified` в 11 локалях, ADR 0020);
- носитель — `CalloutBlock(tone="warning", icon="warning")`, первый блок документа;
- `apply()` идемпотентен: сначала снимает **ведущие** блоки, совпавшие с нашими же
  каталожными строками (`copy_template.matches_any_template`), затем рисует текущее
  состояние один раз. Поэтому эхо баннера из окна диалога и повторный проход
  `align_formatter_meta` (repair) не дают второй строки и не путают её с авторским
  callout в теле;
- вызывается в `align_formatter_meta` — это уже объявленная «последняя граница всех
  путей Formatter» (LLM, fast path, worker-owned, mechanical restructure, repair).

`worker_summary` больше не мутируется: строка `disclaimer + …` удалена. Модель пишет
**тело** (для `grounding=optional` ответ из общих знаний — продуктовая возможность), но
не гарантию о теле.

### 3. Кэш не переигрывает непроверенный ответ

`try_cached_formatter_result` не читает L1 при `provenance != "verified"`;
`ResponseCacheService.put_if_cacheable` не пишет результат с `meta.provenance != "verified"`.
Это не про производительность: непроверенный ответ — не переиспользуемый факт, а
проверенный кэш-ответ не должен молча закрыть ход, у которого доказательств нет.

## Отвергнутые альтернативы

- **«Переписать промпт форматера короче».** Лечит конкретную формулировку, а не владельца
  текста; баннер по-прежнему мог бы исчезнуть или развернуться. 055 запрещает лечить
  контекстный баг промптом.
- **Оставить префикс, но в каталоге.** Локализация исправляется, дефект владельца — нет:
  строка всё равно остаётся входом модели.
- **Всегда отказывать при `grounding_degraded`.** Убивает легальный ответ из общих знаний
  при `grounding=optional`; `GroundingPolicy` уже различает `required` (детерминированный
  clarify) и `optional` (`degrade_reason`).
- **Новое поле-маркер в `CalloutBlock`.** Меняет UI-контракт блока ради служебного флага;
  `meta.provenance` — уже существующий серверный канал.

## Последствия

- Гарантия видна пользователю ровно один раз, на его языке, и не зависит от того, что
  модель решила написать.
- `DocumentMeta.provenance` — машинный факт для API/клиента; блок — его человеческая форма.
- Ответ без источников не кэшируется (стоимость: повторный ход пересчитывается).
- **Шов, названный прямо:** для стримингового LLM-пути блок добавляется на финализации
  (`align_formatter_meta`), поэтому в structured-превью он появляется в кадре `result`,
  а не в первом `block_delta`. Детерминированные пути (`fast_path`, `worker_writer`,
  mechanical restructure) рисуют его до первого кадра, `layout_shift_count` не меняется.
- **Второй экземпляр того же класса не закрыт этой волной:** структурная пометка
  предположения (`UncertaintyPolicy.ensure_assumption_mark`) всё ещё вклеивается текстом
  в тело, а `assumption_mark_preserved` не вызывается ни из прод-кода. Механизм
  `ProvenanceNotice` — готовая точка миграции: следующий шаг должен дать пометке такой же
  серверный носитель, а не новую строку в промпте.

## Тесты и гейты

- `tests/unit/test_provenance_notice.py`: один локализованный блок сверху, идемпотентность,
  снятие эха, авторский callout не трогается, отсутствие копии не превращается в
  «verified», наличие строки во всех 11 локалях, баннер не попадает в `worker_summary`,
  policy-refusal не получает вторую метку, граница рисует блок.
- `tests/unit/test_response_cache.py`: непроверенный результат не пишется, непроверенный ход
  не читает L1.
- Мутации: убрать `ProvenanceNotice.apply` из `align_formatter_meta` ⇒ красный тест
  границы; вернуть префикс в `node_inputs` ⇒ красный тест канала модели; убрать гейт
  кэша ⇒ красные оба кэш-теста.

## Обновление 2026-11-23 (не переписывает решение)

- Решение закреплено инвариантом **I21** (гарантия и метка доверия никогда не в канале
  модели) — структурная проверка в `tests/invariants/test_i21_trust_is_not_model_material.py`
  и в `scripts/check_invariant_ratchet.py` (мутации: префикс в `node_inputs`, trust-поле в
  wire-схеме, trust-ключ вне рендерера ⇒ RED).
- Оба названных шва закрыты в том же дне:
  - **шов 1** — notice рисуется **первым кадром** стрима
    (`formatter/agent.py::_paint_turn_notices_before_stream`, смещение индексов
    `index_offset`), а не на финализации; `result` ставит те же блоки на те же позиции;
  - **шов 2** — пометка допущения переехала на ту же границу: ADR 0023,
    `DocumentMeta.assumption`, `ensure_assumption_mark`/`assumption_mark_preserved`
    удалены.
- Файл `application/agents/formatter/provenance.py::ProvenanceNotice` обобщён до
  `application/agents/formatter/notices.py::TrustNotices` (две оси: `provenance_unverified`
  → `assumption_based_on`); тесты `tests/unit/test_provenance_notice.py` заменены
  `tests/unit/test_trust_notices.py` и `tests/unit/test_formatter_notice_stream.py`.
  Имена в тексте выше описывают состояние на момент решения и не переименовываются
  задним числом.
