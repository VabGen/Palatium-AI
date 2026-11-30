# 0025. Deterministic-эмит Formatter не показывает конверты

- **Статус:** accepted
- **Дата:** 2026-11-24
- **Правило-владелец:** 000 (I4, I7), 020 (границы доверия), 055 (принципиальная правка)
- **Источник:** `docs/hardening/MASTER_PLAN.md` S2; `appendix/C` V3

## Контекст

У Formatter есть пути, которые превращают уже написанный текст в `ContentDocument`
**без модели**:

- `fallback_document` — аварийный эмит после исчерпанного ремонта / сбоя LLM;
- `render_worker_document` — детерминированный GFM-рендер worker-черновика;
- `aligned_document_from_source` — общий блокификатор, которым пользуются оба выше и
  fast-path passthrough;
- предпросмотр `llm_stream.first_token_fallback_watch` — первые 200 символов черновика,
  которые рисуются, если первый токен Formatter не пришёл за 8 секунд.

Их вход — `worker_summary` / `final_text`, то есть текст, который написал worker. Worker
читает инструменты, поэтому его черновик **законно** может содержать конверт
`<<<UNTRUSTED_TOOL_OUTPUT source=…>>> … <<<END_UNTRUSTED_TOOL_OUTPUT>>>` (он цитирует
прочитанное). До S2 единственная проверка (`contains_untrusted_tool_output`) стояла в
`fast_path._passthrough_signals`, где она лишь лишала источник статуса «plain prose».

Отсюда три наблюдаемых дыры:

1. **Verbatim / policy refusal.** Эти ветки `FormatterFastPathPolicy` принимают решение
   до проверки формы текста, поэтому источник с конвертом всё равно эмитился
   детерминированно — пользователь видел заголовок конверта как свой ответ.
2. **Аварийные пути.** `fallback_document` и `render_worker_document` конверт не
   проверяли вовсе; `mechanical_cleanup` его не вырезает (он нормализует пробелы и
   закрывает ```-ограждения).
3. **Предпросмотр.** В поток уходили первые 200 символов черновика как есть, включая
   `<<<UNTRUSTED_TOOL_OUTPUT source=…>>>`.

## Решение

Один guard — `domain/policies/untrusted_envelope.py` (`UntrustedEnvelopePolicy`),
которым пользуются все четыре пути. Детекция **широкая**, снятие — **по грамматике**:

- `carries_envelope(text)` = в тексте есть `<<<`. Одна строка или незакрытая пара
  маркеров тоже считается: строгий парсер её не примет, а гейт, который по этой причине
  скажет «не конверт», нарисует открывающий маркер. Это та же асимметрия, что уже
  зафиксирована в `contains_untrusted_tool_output`.
- `unwrap(text)` = снять **полные** конверты всех видов (`core/prompting/fences
  .strip_all_envelopes`, грамматика из реестра, включая header-only виды, у которых
  заголовок кончается переводом строки, а не `>>>`), затем разбить оставшиеся прогоны
  `<<<+` (`break_envelope_tokens`). Прогоны `<<` в payload (`a << b`, heredoc) не
  трогаются: документ — не промпт, и править дословный экстракт нельзя.
- `preview(text, max_chars)` = то же плюс `escape_fence_markers` (все `<<`): предпросмотр
  транзиентный и дословность в нём не обещана.

Решения по путям:

| Путь | Что делает | Почему |
|---|---|---|
| `fast_path` | `untrusted_source` в `FormatterPassthroughSignals`, hard-stop **до** `policy_refusal` | LLM есть: он по контракту считает конверт данными, а не ответом |
| `render_worker_document` | новый `reason="untrusted_envelope"` → LLM-путь | то же |
| `fallback_document` | `unwrap`; пустой результат ⇒ `None` (честный отказ) | LLM уже нет: либо payload, либо отказ, но не протокол |
| `document_from_source_content` | `unwrap` на входе (единая точка) | ни один детерминированный эмит не обходит guard |
| `first_token_fallback_watch` | `preview` | заголовок конверта — не прогресс |

## Последствия

- Пользователь не видит `<<<…>>>` ни в документе, ни в предпросмотре, ни после сбоя
  модели; конверт без payload (пустое тело) даёт честный `failure`, а не текст
  инструмента от лица ассистента.
- Verbatim-экстракт сохраняет `<<` (C++, heredoc) — ломается только прогон `<<<`.
- Стоимость: turn с конвертом в черновике больше не экономит LLM-вызов на fast path.
  Это осознанно: детерминированный эмит не имеет контракта «конверт — данные».
- `carries_envelope` намеренно шире грамматики, поэтому `history_sanitation`-подобные
  детекторы остаются единственным местом с другим порогом (ADR 0024, открытый шов).
- Метрики: `formatter.worker_writer.fallback` теперь имеет `reason=untrusted_envelope`;
  `formatter.fast_path` — `reason=untrusted_envelope`; лог
  `formatter.fallback_envelope_only_source` фиксирует отказ по пустому payload.
