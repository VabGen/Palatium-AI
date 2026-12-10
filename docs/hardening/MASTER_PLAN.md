# MASTER PLAN: усиление промптов и Formatter palatium_ai

Версия: 2026-11-24; дополнения по 2026-11-29. Единая точка входа. Всё остальное в пакете — приложения, на которые план ссылается.

## 0. Как пользоваться

1. Положите `.cursor/rules/*.mdc` в репозиторий, этот файл и `appendix/` — в `docs/hardening/`.
2. В Cursor прикладывайте `@docs/hardening/MASTER_PLAN.md` и нужное приложение.
3. Идите по спринтам (разд. 4). Один пункт бэклога = один PR. Промпты для агента — в разд. 5.
4. Правки текстов промптов начинаются только после baseline и датасетов (Спринт 0). Багфиксы кода из
   Спринта 1 от eval не зависят: у них достаточно unit-теста, воспроизводящего дефект.

## 1. Состав пакета и статус

| Файл | Что это | Статус |
|---|---|---|
| `src/.../analyst|coder|text_ingestor/prompts.py` | Готовые переработанные промпты | Готово к eval-прогону, пины ниже |
| `appendix/A_prompt_patches.md` | Точечные патчи: contextualizer, critic, memory_keeper, intent_classifier, researcher | Предложение, нужен eval |
| `appendix/B_formatter_prompt_patches.md` | Аудит и патчи промптов Formatter (D1–D6) | Предложение, нужен eval |
| `appendix/C_formatter_code_review.md` | Ревью кода Formatter: C1–C25, V1–V4 | Дефекты по коду; V-пункты нужно проверить |
| `appendix/D_phase_plan_and_metrics.md` | Детальные фазы 0–8, таблица метрик, промпты Фаз 0–2 | Справочник |
| `.cursor/rules/prompt-refactor.mdc` | Правила агента для промптов | Готово |
| `.cursor/rules/code-hardening.mdc` | Правила агента для багфиксов кода | Готово |

Ничего из этого я не запускал: ни тесты, ни eval. Пороги метрик в приложении D — стартовые предложения.
Семь промптов реестра (`option_synthesizer`, `attachment_map`, `image_ocr`, `pdf_vision`, `judge`, `w9_judge`,
`grounding_judge`) я не видел. Файлы `InternalVocabularyPolicy`, `WorkerProsePolicy`, `Finding` и клиентский
рендерер мне тоже не передавались.

## 2. Принципы (по документации Anthropic)

1. **Сначала измерение, потом правка.** Критерии успеха, тестовый набор с граничными случаями, автоматическая
   оценка, повторы (несколько попыток на кейс), два набора: качество и регрессии.
2. **Надёжность даёт код вокруг модели.** Формат ответа гарантирует схема (structured outputs), безопасность —
   детерминированные границы, а не фраза в промпте.
3. **Недоверенный контент не исполняется.** Политика в системном промпте плюс код: единый формат фенсов,
   экранирование, санитайзер ввода, предварительный экран для загрузок.
4. **Уверенность — измерение, а не константа.**
5. **Одно правило — один источник.** Дублирование (иконки, формы ответа, `en-US`-откат) уже дало
   противоречия; они сводятся в реестры.

## 3. Единый бэклог

Приоритеты: **P0** потеря валидного ответа или показ недоверенного/чужого текста; **P1** корректность и
качество; **P2** гигиена. Источник `C`/`V` — приложение C, `D` — приложение B, `P` — приложение A.

### 3.1. Безопасность и границы (P0)

| ID | Задача | Источник | Зависит |
|---|---|---|---|
| S1 | Единый модуль фенсов `core/prompting/fences.py` (грамматика фенса, парсер, `sanitize_user_text`), `domain/*` становятся обёртками; AST-гейт «литерал фенса только в `core/prompting`» | Фаза 3 (D), разд. 9 | baseline |
| S2 | Единый guard недоверенного конверта на deterministic-путях (`fallback_document`, `aligned_document_from_source`, `render_worker_document`, предпросмотр `llm_stream`) | V3, C11 | S1 |
| S3 | Проверка `stop_reason`: refusal и max_tokens отдельно от ошибок схемы, до разбора | C25 | — |
| S4 | Тест: сырые `<hitl-*>` не попадают в кадры предпросмотра | V1 | — |
| S5 | Санитайзер ссылок и изображений (только URL из входных данных); выяснить, где он уже есть (домен, клиент) | V2, D1 | S1 |
| S5a | Довести allowlist ссылок до тел фенсов `tool_output` на границе Formatter (`tool_context`); зависит от S5 и метрики `urls_stripped` (нужен замер, прежде чем расширять набор) | V2, D1 | S5 |
| S5b | Клиент: предупреждение о внешнем переходе для ссылок `WidgetBlock.href`/`CitationRef.source_ref` (`rel="noopener noreferrer"` и `safeHttpHref`/`safeSourceHref` уже стоят — `web/src/components/WidgetEmbed.tsx:32`, `CitationSources.tsx:155`, `web/src/lib/citations.ts:43`); отдельный PR, **независимо от S5a** | V2, D1 | S5 |

Примечание: серверный allowlist HITL-виджетов уже реализован (S-03); добавлять нужно только регрессионные тесты.
S5 и S4 выполнены (журнал, пп. 13–14). **S5a — сознательно отложенный шов:** в allowlist есть `user_text`,
тела фенсов вложений (`untrusted_context`) и URL предыдущего ответа ассистента, но **не** тела фенсов
результатов инструментов и **не** `worker_summary`: граница Formatter их сегодня не получает отдельным полем,
поэтому fail-closed (URL оттуда вырезается как `not_in_allowlist`). Новый пункт заведён, чтобы расширение
набора шло по данным метрики, а не по догадке. **S5b — клиентский шов:** сервер отдаёт `source_ref` и
`href` только из набора хода; оба реальных `<a>` уже с `rel="noopener noreferrer"` и клиентским
`safeHttpHref`/`safeSourceHref` (см. строку S5b), не хватает только предупреждения о внешнем переходе.
S5b — отдельный PR и **не зависит** от S5a: разные слои, разные тесты, разный риск.

#### 3.1.1. Критерии перевода прозы ссылок в `enforce` (V2/D1)

Сегодня `FORMATTER_LINK_PROSE_MODE=observe`: проза остаётся байт-в-байт, а `palatium_urls_stripped_total`
считает, что было бы снято (`outcome="observed"`). Перевод в `enforce` — продуктовое решение по данным,
не «зелёный» прогон. Условия, все сразу:

1. **≥ 2 недели реального трафика** после выката S5 (не тестового, не staging-обхода) — иначе выборка
   описывает стенд, а не пользователей. Для поверхности предпросмотра окно отсчитывается от выката F20,
   а не S5: до него разрезанная ссылка не давала события вовсе (см. «Окно замера перезапускается после
   F20» ниже).
2. **Ручной разбор событий `outcome="observed"`** с раскладкой по трём классам: (а) адрес пришёл из
   тела инструмента (поиск/MCP) — кандидат в S5a; (б) адрес выведен из памяти модели/знаний, хотя во входе
   хода его не было, — кандидат в продукт-решение (§3.1.1.1); (в) подозрительное (похоже на
   инъекцию/вынос данных). **Любое подтверждённое событие класса (в) — инцидент немедленно**, независимо
   от доли и объёма выборки: это сигнал атаки, а не метрика качества, и он не «перевешивается» остальной
   статистикой. **Процентный порог доли (в) применяется только при выборке ≥ 200 разобранных событий**;
   при меньшей выборке доля не служит основанием ни для `enforce`, ни для вывода «всё чисто».
3. **S5a закрыт до `enforce`** (или явно решено, что тела инструментов остаются вне набора): иначе
   переключение начнёт резать легитимные ссылки из поиска и MCP, и это будет выглядеть как регрессия ответа.
4. **Продуктовое решение по ссылкам «из памяти модели»** (класс «б»): три варианта и требование ADR —
   §3.1.1.1. До решения поведение не меняется (`observe`: ссылка остаётся текстом).
5. **Алерт на всплеск `scheme`/`userinfo`/`label_mismatch` стоит до переключения** (см. ниже). Причина:
   в `observe` проза проходит насквозь, и единственный сигнал об атаке — эти три причины. Без алерта
   `enforce` включается «слепым».

Алерты добавлены в `deploy/observability/prometheus/alerts/palatium-platform.yml`
(`palatium-security`): `PalatiumUrlDangerousSchemeBlocked` (`reason=~"scheme|userinfo"`, любое срабатывание —
warning: эти формы недоказуемы никаким текстом хода) и `PalatiumUrlLabelMismatchSpike`
(`rate(...{reason="label_mismatch"}[15m]) > 0.05`, **info** до калибровки: подпись обещает один адрес,
ведёт на другой). Обе — по уже существующей метрике, новых ярлыков не вводят.

**Порог `label_mismatch` — предварительный, а не калиброванный.** `0.05` — гипотеза до трафика; его нельзя
считать решением о поведении. После первой недели реального трафика порог калибруется по фактическому
распределению (не по стенду) и дальше считается **долей**, а не абсолютным числом: числитель —
`label_mismatch`, знаменатель — все проверенные на границе URL за то же окно. Абсолютный `rate(...)` растёт
вместе с трафиком и даёт ложные срабатывания при росте нагрузки; доля от проверенных URL — нет. Если
калибровка не завершена, алерт остаётся сигналом к разбору (сейчас `severity: info`, порог не менялся —
менялась только важность, 2026-11-25), но **не** основанием для `enforce` и не поводом поднимать по нему
ночную смену. В `warning` он возвращается вместе с переводом порога в долю.

**Окно замера перезапускается после F20 (2026-11-29).** Structured-предпросмотр до F20 не удерживал
ссылку/картинку/URL, разрезанную границей кадра (`formatter/partial_document.py`, §3.1.3 п.17): кадр не
содержал конструкцию целиком, поэтому покадровая политика её не узнавала и не писала **ни одного**
события по ней — ни снятия, ни наблюдения. Значит данные
`palatium_urls_stripped_total{surface="preview"}` до выката F20 неполны по построению (короткая ссылка,
уместившаяся в один кадр, считалась; разрезанная — нет), и условие 1 («≥ 2 недели реального трафика»)
для этой поверхности отсчитывается **от даты выката F20**, а не от выката S5. Поверхность
`surface="document"` F20 не затронута — её события писались и до правки; пока окно предпросмотра не
набрано, вывод о доле (условие 2) строится по `document` и помечается как таковой.

#### 3.1.1.1. Ссылки «из памяти модели»: варианты решения (класс «б»)

Речь об адресах, которые модель вывела из собственных знаний/памяти, хотя во входе хода их не было: не
тело фенса инструмента, не `user_text`, не вложение. В `observe` они проходят как обычный текст; в
`enforce` их сейчас снял бы `not_in_allowlist` (allowlist — только URL, буквально встречающиеся во входе).
Оставлять это «как получится» нельзя: режим `enforce` сделает выбор за владельца молча. Варианты:

1. **Резать все.** Любой URL, которого не было во входе хода, снимается: адрес удаляется, подпись
   остаётся (как сейчас для `not_in_allowlist`). Максимальная защита от выноса данных и от подмены
   ссылки; цена — теряются полезные справочные адреса (документация, стандарты, публичные источники),
   которые модель приводит по делу. Для ответов «дай ссылку на норму» это регрессия.
2. **Резать + список доверенных доменов.** Режется всё, кроме статического allowlist доменов (например,
   `docs.python.org`, правовые/нормативные базы — состав утверждает владелец). Плюс: полезные ссылки
   выживают. Минусы: нужен владелец и ревью списка; нужна защита от обхода — сравнение по
   нормализованному ключу (схема+хост+порт), punycode/homograph, поддомены только явно перечисленные,
   без wildcard по умолчанию. Список — конфиг, а не код, и меняется через ревью.
3. **Оставлять текстом.** Не рендерить как ссылку, но оставить адрес видимым plain text (текущее
   поведение `observe`). Плюс: ноль потерь контента. Минус: защита неполная — клиентский рендерер,
   копирование в буфер и downstream-каналы (Slack/Teams/Outlook) линкифицируют plain-text URL сами
   (см. аудит поверхностей, журнал п. 14). То есть «оставлять текстом» — это решение про UX, а не про
   безопасность.

**Решение за владельцем, оформить ADR.** Пункт не решается метрикой `observed` и не выбирается
исполнителем по умолчанию: любой из трёх вариантов меняет видимое поведение для пользователя. До ADR
действует статус-кво — `FORMATTER_LINK_PROSE_MODE=observe`, ссылка остаётся текстом, метрика считает,
что было бы снято.

#### 3.1.2. Закрытие S1–S5 (проверено 2026-11-25)

| Шаг | Что закрыто | ADR | Тесты | Команда проверки | Результат |
|---|---|---|---|---|---|
| S1 | Одна грамматика untrusted-конвертов в `core/prompting/fences.py` + AST-гейт «литерал фенса только там» | 0024 | `tests/unit/test_prompt_fences.py` (30), `tests/unit/test_fence_literals_gate.py` (8) | `uv run pytest tests/unit/test_prompt_fences.py tests/unit/test_fence_literals_gate.py -q` и `uv run python scripts/check_fence_literals.py` | 38 passed; `fence literals: OK` |
| S2 | Guard недоверенного конверта на deterministic-путях (`untrusted_source` до `policy_refusal`/`verbatim`) | 0025 | `tests/unit/test_formatter_untrusted_envelope_guard.py` (17) | `uv run pytest tests/unit/test_formatter_untrusted_envelope_guard.py -q` | 17 passed |
| S3 | Отказ модели — типизированный исход (`CompletionOutcome`), без второго оплаченного вызова | нет (журнал п.12; ADR не заводился) | `tests/unit/test_llm_refusal_outcome.py` (27) | `uv run pytest tests/unit/test_llm_refusal_outcome.py -q` | 27 passed |
| S4 | Сырой `<hitl-*>` не попадает в кадры предпросмотра (V1) + атрибуты с `>` в кавычках (C14) | нет (журнал п.13; ADR не заводился) | `tests/unit/test_stream_hitl_tag_sanitization.py` (8) | `uv run pytest tests/unit/test_stream_hitl_tag_sanitization.py -q` | 8 passed |
| S5 | Allowlist ссылок/картинок, режимы `observe`/`enforce`, точный ключ URL, паритет потока | нет (журнал п.14; ADR не заводился) | `tests/unit/test_link_safety_policy.py` (50), `tests/unit/test_formatter_link_redteam.py` (30), `web/tests/unit/markdown-link-safety.test.tsx` (6) | `uv run pytest tests/unit/test_link_safety_policy.py tests/unit/test_formatter_link_redteam.py -q` и `npx vitest run tests/unit/markdown-link-safety.test.tsx` | 80 passed; vitest 6 passed |

#### 3.1.3. Харднинг памяти и границ (2026-11-27)

Аудит памяти (`docs/hardening/2026-11-27-memory-erasure-matrix.md`) вскрыл четыре продуктовых шва
плюс один тестовый; ниже — сквозной список находок, замеров и решений (нумерация общая):

1. **`GET /api/attachments/compliance-export` — межтенантная утечка метаданных.** Роль менеджера
   проверялась, а тенант треда — нет: менеджер org-A выгружал имена/размеры/PII org-B по угаданному
   `thread_id`. Починено: `assert_thread_tenant_access` + `evaluate_org_access`, тенант треда —
   серверный `sessions.context["org_id"]`, неизвестный тенант = отказ.
   Тест: [`tests/unit/test_attachments_compliance_org_scope.py`](../../tests/unit/test_attachments_compliance_org_scope.py)
   (сначала красный: 3 падения).
2. **P1-1 «Clear Memories» не стирал thread-тир и scratchpad.** Вариант **(a)** применён: список
   тредов берётся из `sessions` (`SessionService.list_thread_ids`, архивные включены), каждый
   thread-namespace чистится под своим владельцем `thread:<id>`; общие `org:`-строки **не** удаляются
   (продуктовое решение). Вариант **(b)** — колонка владельца в `memory.entries` — следующий шаг,
   требует миграции и в этот PR не входит.
   Тест: [`tests/unit/test_memory_clear_scope.py`](../../tests/unit/test_memory_clear_scope.py);
   нарратив: [`tests/repro/repro_clear_memory_scope.py`](../../tests/repro/repro_clear_memory_scope.py).

   **Метрики и границы (2026-11-27, решение владельца — измерять, не удалять).**
   * Лимит `MAX_CLEAR_THREADS = 5000` (одна страница на одно одобрение) вынесен в
     [`domain/memory/clear_payload.py`](../../src/palatum_ai/domain/memory/clear_payload.py) и
     используется и репозиторием, и сервисом, чтобы число не разъезжалось. На границе ровно 5000
     случаев «ровно 5000» и «больше 5000» неразличимы, поэтому clear сообщает **сильную** претензию:
     `threads_truncated=true` (не «всё стёрто»).
   * Наблюдаемость: гейдж `palatium_memory_clear_threads` (сколько бакетов прошло последнее чистое
     удаление) и счётчик `palatium_memory_clear_thread_cap_total` (сколько clear'ов упёрлись в лимит);
     `memory_clear.thread_cap_reached` в логе + `threads_truncated` в аудите и в результате.
   * Остаточные `thread:`-строки без строки в `sessions` **измеряются, но не удаляются**:
     агрегат `memory.residual_thread_row_count()` (миграция `r9t0u1v2w3x4`, SECURITY DEFINER —
     под FORCE RLS прямой SELECT возвращает 0), печатается строкой
     `residual-thread-rows: rows=N` в прогоне retention и публикуется гейджем
     `palatium_memory_residual_thread_rows`. «Не измерено» печатается как `not measured (reason)` и
     никогда не как `0`.
   * Тесты: `test_clear_at_the_thread_cap_reports_truncation_instead_of_silence` (>5000 тредов, лимит
     достигнут — результат, метрика, нестёртый «лишний» бакет),
     [`tests/unit/test_residual_thread_rows.py`](../../tests/unit/test_residual_thread_rows.py)
     (один SELECT, нуль ≠ «не измерено», ошибка → тип и гейдж не публикуется).
   * **Условие перехода к варианту (b)** (колонка владельца): только по данным этих метрик —
     (i) `palatium_memory_residual_thread_rows` устойчиво > 0 на рабочем контуре при нескольких
     прогонах отчёта, **или** (ii) у реальных пользователей встречается `threads_truncated=true`
     (лимит 5000 достигается на практике). Если оба показателя нулевые, вариант (b) не нужен:
     остаток удаляется retention'ом по `expires_at`, а лимит не мешает никому. Решение принимает
     владелец по этим двум числам, а не по предположению.
3. **Бэкапы санации жили вечно и в рабочем дереве.** Класс `sanitation_backup` удаляет файлы по
   штампу **из имени** (окно `RETENTION_SESSION_DAYS`, содержимое не читается), дефолт вынесен в
   `$HOME/.palatium/sanitation-backup`, запись внутрь worktree/OneDrive запрещена без `--allow-in-repo`.
   Тест: [`tests/unit/test_sanitation_backup_retention.py`](../../tests/unit/test_sanitation_backup_retention.py).
4. **`str(exc)` уносил `input_value` (секрет + хвост цитаты) в `last_error` и CLI.** Применено
   (владелец подтвердил): [`core/observability/error_report.py`](../../src/palatium_ai/core/observability/error_report.py) —
   закрытый `ErrorCode`, `detail="none"` по умолчанию (только код), единый `max_len`, режимы
   `type`/`text` только по явному запросу вызывающего; `ValidationError` рендерится через
   `errors(include_input=False)`. Переведены `memory_extract` (лог + `_job_queue.fail`),
   `memory_consolidate` и `memory_promote` (`detail="type"`).
   Тест: [`tests/unit/test_error_report_sanitizer.py`](../../tests/unit/test_error_report_sanitizer.py)
   (секрет и цитата из `input_value` не попадают ни в `last_error`, ни в CLI); красный репро-нарратив:
   [`tests/repro/repro_error_sanitizer_scope.py`](../../tests/repro/repro_error_sanitizer_scope.py).
   **Продолжение (2026-11-27, решение владельца):** полевые ошибки конфига (`Literal`-опечатка)
   безопасны по построению — в `input` лежит только значение самого поля. Но **model-level** гейт
   (`Settings._deployed_environment_refuses_memory_that_cannot_erase`) получал в `input` весь
   source-dict настроек (315 ключей из `env/.env` и процесса, секреты дословно): `str(exc)` его
   обрезает, а `exc.errors()`/`exc.json()` — нет. `BaseConfig.__init__` теперь пересобирает ошибку
   без `input`, **только** если `input` — контейнер (дамп), поэтому опечатка сохраняет своё значение
   (`input_value='prodction'`), а гейт отдаёт `input=None`. Тест:
   [`tests/unit/test_environment_fail_closed.py`](../../tests/unit/test_environment_fail_closed.py) —
   «опечатка не печатает секретов» + «гейт не отдаёт дамп настроек». Заодно снят устаревший
   `strict`-xfail в [`tests/unit/test_repro_validation_error_leak.py`](../../tests/unit/test_repro_validation_error_leak.py):
   дефект `memory_extract` уже закрыт `sanitize_error`, и XPASS(strict) ронял прогон; тест оставлен
   зелёным гейтом, а не удалён.
   **Граница режима `detail="text"` (записано 2026-11-27, владелец: документировать, код не менять).**
   `redact` маскирует *персональные* данные (телефон, карта, e-mail, идентификаторы), но не
   *креденшелы*: `sk-live-…`, `Authorization: Bearer eyJ…`, `postgresql://user:pass@host/db` проходят
   дословно. Ветка `ValidationError` безопасна по построению (pydantic не форматирует `input_value`),
   а свободный текст — ровно настолько, насколько осведомлён вызывающий. Поэтому все sink'и в `src/`
   используют `detail="none"` (durable) или `detail="type"` (лог оператора), а новый `detail="text"`
   — ревьюируемое решение, а не удобство. Ограничение записано в docstring
   [`core/observability/error_report.py`](../../src/palatium_ai/core/observability/error_report.py)
   и стало **машинным**: [`tests/unit/test_error_report_text_mode_gate.py`](../../tests/unit/test_error_report_text_mode_gate.py)
   разбирает AST всех вызовов `sanitize_error` в `src/` и падает на `detail="text"`, на
   нелитеральное значение и на `**kwargs` (что нельзя проверить — не принимается). Гейт
   не вакуумный: отдельный тест считает call-site'ы и требует известный набор файлов, а два
   теста доказывают красную фазу на синтетическом источнике и на реальном пути сканера.
5. **`tests/repro` не собирается обходом каталога** ([`tests/repro/conftest.py`](../../tests/repro/conftest.py)):
   красное репро не может уронить `pytest tests` в CI, но запускается явным путём. Зелёная копия
   контракта живёт в `tests/unit`. Ссылки на кейсы — этот раздел, §3.1.3 пп. 1–4.
6. **Замер цены `MEMORY_EMBEDDING_RERANK=true`** (не дефект, вход в решение): disposable-кластер за
   `db_target_guard.py`, N=50 + прогрев, nonce в каждом запросе, «на ход» = 3 namespace.
   Δ p95 ≈ **+2.45 s на ход** (5.2×): [`docs/hardening/results/rerank-latency-20261127T060306Z/`](results/rerank-latency-20261127T060306Z/README.md).
   Канон — прогон `060306Z` (провенанс читает `POSTGRES_DB` обратно из окружения); два ранних
   прогона оставлены как сырое доказательство разброса ±10 %, у них маркер `_disposable` захардкожен
   — отличия описаны в README каждого каталога. Гейт на staging/production —
   `Settings._deployed_environment_refuses_memory_that_cannot_erase`.
   **Дизайн снижения задержки (без применения)**: один embedding на ход вместо трёх последовательных —
   либо параллельно по namespace, либо одним пакетным запросом. Из замера: `t_embed(25 текстов) ≈ 738 ms`
   p50 / `817 ms` p95 (это и есть дельта на namespace), `t_embed(1 текст) ≤ 172 ms` (весь plain-search
   укладывается в это p50). Оценка: параллельный вариант → ход ≈ 1.26 s p50 / 1.40 s p95 (ratio
   ≈ 2.4×) при условии, что провайдер держит 3 конкурентных запроса; пакетный — от 1.26 s (если цена
   за запрос) до 2.74 s (если линейна по числу текстов), т.е. **без замера `t_embed(1/9/25)` выбор
   между ними не обоснован**. Детали и условие измерения —
   [`README`](results/rerank-latency-20261127T060306Z/README.md#design-input-one-embedding-round-trip-per-turn-designed-not-applied).
7. **Гигиена образа и конфига.** `artifacts/**` добавлен в [`.dockerignore`](../../.dockerignore),
   но **факт иной, чем в первой редакции этого пункта**: ни один Dockerfile не делает `COPY . .`.
   Проверено по всем четырём файлам (`Dockerfile`, `mcp_servers/Dockerfile`,
   `mcp_servers/edms/edms-ai-assistant/docker/Dockerfile`, `.../docker/asr-stream/Dockerfile`):
   каждый копирует только перечисленные пути (`pyproject/uv.lock/README/LICENSE`, `src`, `skills`,
   `alembic`, `web/dist`, `scripts/docker-entrypoint.sh`, `mcp_servers/*`), `artifacts` не копируется
   нигде. Значит `_keys.txt` **не попадал ни в один слой образа**, но попадал в **build context**,
   который docker-compose (`context: .`, [`docker-compose.yml:146-148`](../../docker-compose.yml))
   отправлял демону на каждой локальной сборке. `.dockerignore` теперь исключает каталог из контекста.
   `APP_ENV`-опечатка не отключает гейт: `app.environment` — закрытый `Literal`
   (`development`/`staging`/`production`), неизвестное значение падает на старте `Settings`,
   до валидатора памяти.
   **Аудит `artifacts/_keys.txt` (только по файлам репозитория).** Файл создан `2026-10-19T12:53:27Z`,
   gitignored ([`.gitignore:117`](../../.gitignore)) и ни разу не коммитился
   (`git log --all -- artifacts/_keys.txt` пуст). Ни один workflow не собирает и не пушит образы:
   в `.github/workflows/*` нет `buildx`, `--push`, `docker push` и `ghcr`-пуша; compose-джоба CI
   выполняет только `docker compose config --quiet`; `deploy-staging.example.yml` делает `uv sync` +
   `alembic upgrade head` без docker-сборки. Образы в репозитории — локальные теги
   (`palatium-ai:local`, `palatium-mcp-*:local`), реестр не участвует. Вывод: **пути «собрали и
   отправили в реестр» в репозитории нет**; единственное, куда файл реально уходил, — build context
   локальной сборки на этой машине (плюс, вне репозитория, любые синхронизации рабочего каталога —
   это уже не факт репозитория и здесь не утверждается). Судьба файла — вопрос владельцу
   (не удалялся: часть ключей может быть действующей, нужна ротация, а не только удаление).
8. **Тред без `org_id`: админский путь остаётся ограничением, бэкфилл не делается
   (решение владельца 2026-11-27).** Compliance-export требует серверный
   `sessions.context["org_id"]`; для треда без `org_id` единственный путь выгрузки — админский
   (у него нет тенант-проверки по определению роли). Заполнять `org_id` «на глаз» запрещено:
   безопасный бэкфилл возможен **только** по данным `user -> org`, проверенным владельцем реальных
   данных (кто чей сотрудник на дату треда), потому что неверная привязка припишет треды **чужой
   организации** — это ровно та утечка, которую чинил п.1, только закреплённая в данных и невидимая
   тестами. Цена ошибки выше цены ограничения, поэтому: не бэкфиллим, документируем, при появлении
   проверенного маппинга — отдельная миграция с dry-run и сверкой количества тредов до/после.
9. **`neo4j_memory_fact` получил исполнителя, а redact на `forget`/`clear` (§2.1 дизайна) закрыт
   (2026-11-27, выбрано владельцем).** Политика маршрутизировала класс в `anonymize`
   (`pii_then_grace_delete`), `ALL_RETENTION_CLASSES` его перечислял, но `_handlers_for` не
   регистрировал handler — оркестратор падал в `PolicySnapshotHandler`, и класс не касался графа.
   Сделано: `GraphFactRetentionPort` (`domain/ports/retention.py`) +
   `Neo4jFactRetentionHandler` (`infrastructure/retention/neo4j_fact_handler.py`) +
   `build_graph_fact_retention_port` (общий `_build_neo4j_transport`, без дублирования).
   * **Отбор — только PII** (`contains_pii = true`), часы — `created_at`. Первая редакция дизайна
     §2.2 говорила «все факты старше окна» — это ошибка: `graph_pii_days` принадлежит классу
     `memory_pii`, а `memory.retention_count_expired` для него отбирает `contains_pii`, не все
     строки; redact всех фактов старше 90 дней уничтожил бы долговременную память. Узел без поля
     читается как `false` (тот же `coalesce`, что в `_FIND_ACTIVE_CYPHER`): «неизвестно = PII»
     анонимизировало бы весь граф.
   * **Половины политики**: `f.text = '[redacted]'` (константа адаптера, не пользовательский текст) +
     `redacted_at = now` + `expired_at = now` безусловно (иначе redacted-факт продолжал бы
     отдаваться в `as_of` как `[redacted]`); затем `DETACH DELETE` узлов с
     `redacted_at <= now - anonymize_grace_days`. `redacted_at IS NULL` в отборе делает повторный
     прогон no-op, а не перезапуск grace-окна.
   * **Без графа класс не исчезает и не врёт нулём**: регистрируется `_NoGraphRetentionHandler` с
     `detail=not_measured:graph_backend=in_memory`; драйвер закрывается в `finally`
     (`_close_graph_retention`), ошибка закрытия не превращает завершённый проход в exit code 3.
   * **Метрики**: `palatium_memory_graph_redacted_total{reason}` (закрытый набор
     `forget|clear|retention` → всё иное `other`, `count<=0` не пишется) и
     `palatium_memory_graph_retention_deleted_total`; строка в `deploy/observability/SLO.md` с
     явным «no alert» — алерт на успешную политику был бы алертом на успех.
   * **Индекс** `memory_fact_pii_created (contains_pii, created_at)` в `neo4j_schema`, иначе каждый
     прогон сканирует все узлы графа.
   * Тесты: [`tests/unit/test_retention_neo4j_handler.py`](../../tests/unit/test_retention_neo4j_handler.py)
     (11: plan/execute/grace/clamp/метрики/Cypher-параметризация/наивный cutoff/регистрация);
     [`tests/unit/test_retention_job_graph_wiring.py`](../../tests/unit/test_retention_job_graph_wiring.py)
     (6: драйвер закрывается в `finally`, ошибка закрытия не даёт exit 3, `--execute` проходит
     redact→delete через проводку, файловый класс граф не открывает, класс остаётся в `_DB_CLASSES`);
     `test_repro_neo4j_fact_erasure.py` — gap «нет handler'а» стал зелёным гейтом, и ассерт про
     `f.text` тоже зелёный (§2.1 закрыт: `_EXPIRE_CYPHER` заменяет текст константой, ставит
     `redacted_at` и не фильтрует по `expired_at` — иначе `as_of` читал бы текст давно
     истёкшего узла); паритет in-memory адаптера и счёт причин `forget`/`clear` —
     `tests/unit/test_graph_fact_text_erasure_parity.py` (6). Красная фаза доказана мутациями:
     без регистрации; без `contains_pii`; без `aclose`; с `raise` в обработчике закрытия; без
     `f.text` в `_EXPIRE_CYPHER`; без стирания текста в in-memory адаптере; с возвращённым
     фильтром «только неистёкшие» (защита от отката к WHERE-версии); без счётчика в
     `clear_user_graph`; без счётчика в `forget_memory` — все файлы восстановлены побайтово.
   * **Opt-in (написан, живьём не прогнан)**: `tests/integration/test_neo4j_retention.py` —
     PII-факт редактируется и умирает, не-PII того же возраста выживает, повторный прогон не
     перезапускает grace, узел без флага `contains_pii` не трогается. Гейт — фикстура
     `requires_neo4j`; без креденшелов `skip`. Живой граф в этой среде недоступен (контейнеров нет),
     поэтому валидность Cypher против реального Neo4j **не подтверждена** — это честная граница.
10. **Scratchpad обходил ingress-гейты durable-записи (2026-11-27).** `SessionScratchpadService.save`
    писал `MemoryPort.put` напрямую — без `scan_text` и без `classify_for_write`: пин с AWS-ключом
    и e-mail лёг в `memory.entries` дословно, `contains_pii` не выставлялся, а своих часов ретенции
    у пада нет. Пин переинжектится в каждый recall **впереди** durable-памяти, то есть это худшее
    место для неклассифицированного креденшела.
    * **Гейт один** — `_admitted_slots` в [`application/services/session_scratchpad.py`](../../src/palatium_ai/application/services/session_scratchpad.py):
      секрет решает `scan_text` (fail-closed ⇒ слот **выбрасывается**, а не маскируется: 020 про
      durable-запись говорит «остановить», `[REDACTED]` — это всё ещё сохранённое значение);
      PII решает тот же `classify_for_write`, что у `save_memory` (слот тоже не кешируется).
      Отказ считается **по слотам**, поэтому чистые пины того же пада сохраняются.
    * **Маскирование PII вместо отбрасывания отклонено осознанно**: настоящий носитель — `slots_json`,
      а `mask_memory_value` маскирует только поле `text` при чтении, поэтому «замаскированный» пин
      выглядел бы чистым, продолжая держать адрес.
    * **`load` фильтрует тем же предикатом** (`on_write=False`): пад, записанный до гейта, не
      продолжает инжектить то, что сегодня уже нельзя записать, и лечится на следующей записи —
      blob перезаписывается без отказанного слота. Для read-стороны добавлен `classify_for_read`
      (`pii_gate.py`) — тот же классификатор без метрики write-границы, иначе
      `palatium_pii_detected_total` считал бы чтение попыткой записи; паритет закреплён тестом.
    * **Явный флаг**: строка пишет `contains_pii: false`; отсутствие поля означало «никто не
      спрашивал», а теперь каждый допущенный слот прошёл гейт.
    * **Наблюдаемость без утечки**: `session_scratchpad.slot_rejected` (запись) и
      `session_scratchpad.slot_not_served` (чтение) несут только счётчики и id сработавших
      secret-правил; текста и ключа слота (slug пользовательских слов) в логе нет. Новой метрики
      нет — отдельный счётчик потребовал бы строки в `deploy/observability/SLO.md`.
    * Тесты: [`tests/unit/test_scratchpad_ingress.py`](../../tests/unit/test_scratchpad_ingress.py)
      (10: не сохранён / не замаскирован / PII / флаг / legacy не отдаётся / legacy лечится / два
      лога без текста и ключа / `refresh_from_dialog` не возвращает отказ / чистые пины целы),
      снятый с `xfail` [`tests/unit/test_repro_scratchpad_ingress.py`](../../tests/unit/test_repro_scratchpad_ingress.py),
      паритет классификаторов в [`tests/unit/test_pii_write_gate.py`](../../tests/unit/test_pii_write_gate.py).
      Красная фаза: 4 мутации (без `scan_text` → 6 падений; без PII-проверки → 2; `save` возвращает
      нефильтрованный пад → 4; `load` не фильтрует → 2), файл восстановлен побайтово.
    * **Golden-гейт не включён по устройству харнесса**: `tests/golden/` подаёт `MemoryHit` напрямую
      (`test_rewrite_uses_only_trusted_memory.py:169`), сервиса пада в контуре нет — кейс «пин с
      секретом не попадает в подсказки» проверял бы фейк. Покрытие стоит на unit-гейте сервиса.
    * **Цена и шов**: 0.21 ms на пад из 8 слотов (замер на этой машине). Лежачий пин с секретом не
      переписывается до изменения пада, но и не отдаётся: его забирает retention thread-тира либо
      ближайшая запись пада.
11. **`forget_memory` снимал пины только в треде запроса (2026-11-27, аудит-пункт b закрыт).**
    `MemoryForgetService._clear_thread_cache` звал `scratchpad.forget_matching(payload.thread_id)`:
    для `user`/`org`-факта пин в **другом** треде того же владельца продолжал переинжектиться
    впереди durable-памяти, то есть удалённый факт продолжал отвечаться рядом.
    * **Перечисление тредов** — `_threads_to_purge`: тред запроса первым + `SessionService.list_thread_ids`
      (лимит `MAX_CLEAR_THREADS`) — тот же источник владения, что у `clear`; сервис получает
      его как опциональную зависимость (`session_service=`), проводка — `application/wiring.py`.
    * **`thread`-скоуп намеренно не расширяется**: факт локален треду, удаление заметки в другом
      разговоре — действие, которого никто не просил (это проверяется отдельным тестом, а не
      остаётся устным решением).
    * **Отказы деградируют, а не ломают forget**: не удалось перечислить — чистит тред запроса,
      логируется `memory_forget.thread_enumeration_failed`; один пад упал — остальные чистятся,
      логируется `memory_forget.scratchpad_clear_failed` с `thread_id`; упор в лимит —
      `memory_forget.threads_truncated`, чтобы частичная чистка не была тихой.
    * Тесты: [`tests/unit/test_memory_forget_scratchpad_fanout.py`](../../tests/unit/test_memory_forget_scratchpad_fanout.py)
      (8: все треды / чужой субъект цел / thread-скоуп не трогает соседей / тред без строки в `sessions` /
      отказ перечисления / legacy без зависимости / упавший пад не мешает остальным / лимит),
      снятый с `xfail` [`tests/unit/test_repro_memory_forget_pins.py`](../../tests/unit/test_repro_memory_forget_pins.py).
      Красная фаза: 5 мутаций (без перечисления → 6 падений; без guard'а thread-скоупа → 2; без
      per-pad try → 2; без fallback перечисления → 1; без предупреждения о лимите → 1), файл
      восстановлен побайтово после каждой.
12. **Off-graph approve удалял pending-нагрузку до проверки `outcome.is_error` (2026-11-29, аудит-пункт 2(b) закрыт).**
    `execute_after_approval` снимал ожидающую нагрузку **до** проверки результата MCP-вызова, поэтому
    сбой инструмента превращался в `pending ... missing` на повторном одобрении: повтор был обещан
    человеку, а выполнить его было нечем (для `document_ingest` нагрузка — единственная запись набора
    чанков). Порядок был одинаковым в **семи** сервисах, так что чинился класс, а не один случай.
    * **Порядок**: guard `if outcome.is_error: raise RuntimeError(...)` → затем `_delete_pending` →
      затем пост-обработка (supersede/clear/audit). Delete после успешного вызова сохраняет защиту от
      двойной записи: успешное действие повторно не выполняется.
    * **`memory_clear_service` не менялся осознанно**: прямые записи через порты, `is_error` нет;
      исключение прерывает выполнение до delete и так. Гейт полицует только методы, вызывающие
      `call_mcp_tool`.
    * **Машинный гейт** — [`tests/unit/test_hitl_pending_retry_ordering.py`](../../tests/unit/test_hitl_pending_retry_ordering.py):
      AST по `src/` запрещает `_delete_*_pending` раньше `is_error`-guard'а, требует известный набор
      из восьми файлов (не вакуумный) и краснеет на синтетическом старом порядке.
    * **Красная фаза**: 3 мутации (delete-before-guard в save → 2 падения с гейтом; в attachment →
      1; в ingest → 1), файлы восстановлены побайтово.
    * **Рантайм**: save/forget на повторе **завершают** действие; verify/extract/skill-manage дважды
      получают тот же `MCP call failed`; attachment-индексация на повторе индексирует. Репро снят с
      `xfail(strict=True)` — [`tests/integration/test_hitl_pending_repro.py`](../../tests/integration/test_hitl_pending_repro.py)
      (5 passed).
13. **Read-side guard'ы памяти удаляли слова пользователя по «широкому» маркеру (2026-11-29, шов S1 закрыт).**
    Четыре guard'а решали, пускать ли *факт*, *заметку*, *значение профиля* и *названное имя* в промпт:
    `known_facts.render_fact_blocks`, `recent_notes.classify_recent_notes`,
    `profile_facts._safe_display_value`, `ExtractAdmissionPolicy.stated_profile_fact`. Каждый
    обосновывал проверку фразой «маркер сломает I4 на конструкторе `Message`» — а `Message` отвергает
    только `<<<`. Сами же guard'ы отвергали любой `<<`/`>>`.
    * **Почему это дефект, а не перестраховка**: два подряд `<` не собирают открывающий токен (`<<<`);
      значит `std::cout << x`, `x >> 2`, `cat <<EOF` инъекции не дают. Но guard **удалял**
      собственный verified-факт пользователя, а заметку отдавал как `dropped_marker` — то есть
      докладывал утрату, которой не было.
    * **Один владелец правила** — `core.prompting.fences.contains_envelope_marker` (**только `<<<`**):
      guard'ы, которые *удаляют* текст, спрашивают грамматику, а не выводят своё приближение.
      Guard'ы, которые *отказывают* ходу (`untrusted_envelope`, `history_sanitation.decide`), тоже
      ключуются на `<<<` — широкими они не остаются (первая редакция этого пункта так утверждала;
      исправлено 2026-11-29 после §3.1.3 п.14: `>>>` — не маркер).
    * **`>>>` намеренно не маркер** (та же причина, что в п.10 (а)): терминатор закрывает только
      заголовок, собранный грамматикой, а `fence()` экранирует в теле `<<` и `>>>` оставляет —
      значит тело с `>>>` ничего не закрывает. Иначе guard удалял бы JS `x >>> 2`, C++-сдвиги и
      Markdown-цитаты.
    * **Поведение тестов `test_recent_notes_outcome`**: два кейса пинили `<<tool:search>>` как маркер —
      это был не протокол. Маркерный кейс переведён на реальный токен (`<<<TOOL_RESULT>>>`,
      `<<<HITL_CHOICE_RESUME>>>`), утверждение `dropped_marker` сохранено, и добавлен обратный кейс
      «две скобки доставляются дословно».
    * **Машинный гейт** — [`tests/unit/test_envelope_marker_precision.py`](../../tests/unit/test_envelope_marker_precision.py):
      сравнение с литералом `"<<"`/`">>"` разрешено только в `core/prompting/fences.py` (иначе — вторая
      редакция правила), а каждый drop-guard обязан звать `contains_envelope_marker` (набор из четырёх
      файлов зафиксирован, скан не вакуумный).
    * **Красная фаза**: 9 мутаций за две итерации, каждая — падение и восстановление побайтово
      (sha256 сверен): предикат без `>>>` (первая редакция) → 6; широкий предикат → 11; широкий
      `known_facts` → 3; `recent_notes` → 4; `profile_facts` → 3; `extract_admission` → 4;
      `>>>` снова в предикате → 7; вход снова экранирует все `<<` → 2; вход не ломает `<<<` → 7.
14. **Вход речи правил слова человека: `a << b` больше не становится `a < < b` (2026-11-29).**
    `core.prompting.sanitize_user_text` экранировал **любой** прогон `<<`, то есть в сохранённой
    истории и в каждом последующем промпте C++ `std::cout << x`, heredoc `cat <<EOF` и JS `x >>> 2`
    были отредактированы — без выигрыша для безопасности, потому что открыть конверт может только
    `<<<`.
    * **Что теперь**: третий шаг санитайзера — `break_envelope_tokens` (ломает только `<<<`); ломать
      всё по-прежнему нужно только там, где текст не принадлежит человеку — в **теле** конверта
      `fence()` (`escape_fence_markers`, fail-closed бесплатен). Ручная реплика
      `<<<HITL_CHOICE_RESUME …>>>` нейтрализуется так же, и `HistorySanitationPolicy` (ключуется на
      `SERVICE_MARKER`) продолжает сохранять ход.
    * **Тесты** — [`tests/unit/test_prompt_fences.py`](../../tests/unit/test_prompt_fences.py):
      четыре прозы (`std::cout <<`, `>> 2`, `cat <<EOF`, `x >>> 2`) хранятся дословно; три прогона
      (`<<<X>>>`, `<<<<`, `a<<<b`) ломаются; прежние кейсы (невидимая «осколка», bracket-двойники,
      идемпотентность, `№42`) не изменились.
15. **0-LLM пути показывали служебный тег `<hitl-*>`, хотя LLM-путь его снимает (2026-11-29, шов S4/V1 закрыт).**
    S4 (2026-11-24) починил предпросмотр и границу LLM-документа, но два 0-LLM пути правило не спрашивали:
    `deterministic.document_from_source_content` (единственный билдер **fast-path и терминального
    deterministic-писателя**) блокифицирует черновик воркера через `gfm_source_blocks`, а это GFM-парсер
    **без** HITL-прохода — тег возвращался как текст абзаца; и фаннел `answer_delta.emit_answer_deltas`
    (черновик воркера, кэш, fast path) снимал внутренний словарь и недоверенный конверт, но **не** тег,
    хотя соседний фаннел `stream_delta.emit_fallback_prose` его снимает. Итог: одно и то же обозначение
    выглядело по-разному в зависимости от пути (050) и уезжало в `result` (055).
    * **Что теперь**: правило продублировано на **обеих** границах, а не на одной. Документ —
      `strip_hitl_markup` в `document_from_source_content` **до** `mechanical_cleanup` (тем самым и внутри
      код-фенса, как в `_extract_hitl`); предпросмотр — тот же `strip_hitl_markup` в `emit_answer_deltas`
      перед `sanitize_preview_text`. Так preview и `result` совпадают: снять только с документа значило бы
      вернуть «тихую подмену на `result`» — ровно то, что первая редакция шва предлагала.
    * **Sealed/verbatim**: правило не зависит от пути. I11 запрещает выдумывать байты и метаданные, но не
      требует печатать токен, который система сама никогда не показывает; файл, способный сминтить тег, —
      утечка хуже снятого токена. LLM-путь и раньше снимал тег из sealed-тела (`_extract_hitl` до
      блокификации), поэтому поведение унифицировано, а не ослаблено.
    * **Тесты** — [`tests/unit/test_source_path_hitl_markup.py`](../../tests/unit/test_source_path_hitl_markup.py)
      (6): документ без тега; оборванный тег на краю черновика; «источник и LLM-путь дают одинаковые видимые
      строки»; предпросмотр без тега; «preview и документ показывают одни и те же строки»; sealed-тело тоже
      теряет тег. Последние два в красной фазе проходили и до правки намеренно: они не доказывают дефект, а
      **держат** отсутствие подмены после него.
    * **Красная фаза**: 2 мутации, каждая — падение и восстановление побайтово (sha256 сверен): снять
      `strip_hitl_markup` на границе документа → 5 красных; снять его в фаннеле → 2 красных.
16. **Schema-путь (основной контракт Formatter) печатал тот же тег: `actions[]` — отдельное поле, поэтому
    тег из текста никто не снимал (2026-11-29, продолжение п.15).**
    Пункт 15 закрыл 0-LLM пути; следующая проверка того же класса нашла третий путь — **schema-first**, который
    по I9 и есть основной. `parse_formatter_document` валидировал JSON как `ContentDocument` и не делал
    HITL-прохода (он есть только у markdown-парсера `_extract_hitl`), поэтому
    `{"type":"paragraph","text":"Итог: <hitl-action …/>"}` доходил до `plain_text()` дословно — в ответ,
    который сохраняется, копируется и уезжает в экспорт.
    * **Правило одно, владелец один**: `icon_sanitizer.strip_hitl_markup_fields` — обход payload'а тем же
      `strip_hitl_markup`; `code`/`formula` исключены (это данные, I11 — тот же набор `VERBATIM_BLOCK_TYPES`,
      что у `InternalVocabularyPolicy`), а поле, в котором был **только** тег, выбрасывается через
      `prune_payload` с `DROP_KEY` (пустое поле нарушает контракт, пробелы подделали бы контент — 050).
    * **Точки**: документ — `parse_formatter_document` для `blocks`, `actions` (подпись кнопки — тоже
      пользовательский текст) и `title`; предпросмотр — `partial_document._typed_block` (закрытые
      `block_delta`-кадры), `_open_prose_frames` (растущий абзац) и `_root_title`.
    * **Поток**: `cut = min(safe_cut, hitl_markup_hold_cut)` — незавершённый тег **удерживается** в хвосте, как
      уже удерживается внутренний маркер (020). Иначе кадр нарисовал бы `<hitl-a`, а остаток после закрытия
      тега пришёл бы мусором. Срез `text = block.text[already_emitted:]` заменён на
      `strip_hitl_markup(raw[already_emitted:])`: `already_emitted` считает символы **декодированной** строки,
      а после вырезания `block.text` короче — срез по старому счётчику съел бы настоящие слова.
    * **Что осталось вербальным намеренно**: `grounded_render` (цитаты измеренных находок) тег **не** снимает —
      это байты источника, и I3 требует, чтобы цитата дословно совпадала с вложением. Правило «наша проза —
      снимаем, цитата источника — нет» записано здесь, чтобы это было решением, а не пропуском.
    * **Тесты** — [`tests/unit/test_schema_path_hitl_markup.py`](../../tests/unit/test_schema_path_hitl_markup.py)
      (17): абзац; шесть видов блоков (heading, callout, table, steps, kv, list); код-фенс сохраняет дословно;
      блок «только тег» выброшен, а не подложен пробелами; `title` и подпись действия; schema-путь и
      markdown-путь дают одинаковый `plain_text()`; предпросмотр не рисует тег при размерах чанка 1/3/7/40;
      разрез внутри тега не рисует префикс; типизированные кадры по-прежнему совпадают с финальным документом.
    * **Красная фаза**: 3 мутации, каждая — падение и восстановление побайтово (sha256 сверен): снять вырезание
      в `parse_formatter_document` → 10 красных; в `_typed_block` → 6; убрать удержание хвоста → 5.
17. **Structured-предпросмотр не удерживал разрезанную ссылку: он рисовал сырой markdown, который `result`
    снимает (2026-11-29, третий шов того же класса).**
    Markdown-предпросмотр держит недописанную ссылку с S5
    (`stream_delta._emit_preview`: `cut = min(safe_cut, LinkSafetyPolicy.hold_cut)`). Structured-предпросмотр —
    другой фаннел (`PartialDocumentScanner` → `emit_structured_answer_delta` / `emit_document_block`) — держал
    только нашу нотацию, а `hold_cut` там не применялся.
    * **Замер до правки** (пустой allowlist, `enforce`): черновик
      `Смотрите ![Схема](https://example.com/s.png) дальше` → документ `Смотрите Схема дальше` (картинка снята,
      alt сохранён), предпросмотр — дословно сырой markdown. То же с `[документ](https://payload.example/x)` и
      с голым URL: ни один кадр не содержал конструкцию целиком, поэтому покадровая политика её не узнавала.
      **Картинка ломает ответ и в дефолтном `observe`**, потому что изображения снимаются в обоих режимах.
    * **И это смещало замер, на котором стоит решение о `enforce`:** без полного совпадения в кадре
      `palatium_urls_stripped_total{surface="preview"}` не писал ни снятия, ни наблюдения — целая поверхность
      была невидима в данных §3.1.1.
    * **Что теперь**: в `_open_prose_frames` три удержания складываются по минимуму — наша нотация
      (`safe_cut`, 020), недописанный `<hitl-*>` (V1) и недописанная ссылка/картинка/URL
      (`LinkSafetyPolicy.hold_cut`, V2/D1). Держит то, что `_prose_emitted` **не** двигается за срез: так
      конструкция остаётся целой между кадрами, чего покадровая политика сделать не может в принципе.
    * **Конец потока**: `pending()` теперь ставит `_finished` и отдаёт остаток целиком. Без этого удержание
      съело бы хвост навсегда — ровно та причина, по которой markdown-сторона делает `_flush_preview_hold()`.
      Заметить это можно только на **truncated** потоке (оборванная строка JSON): у завершённого документа
      блок закрывается и идёт через `_frame_from_block`, минуя удержание.
    * **Тесты** — [`tests/unit/test_structured_preview_link_hold.py`](../../tests/unit/test_structured_preview_link_hold.py)
      (48): четыре черновика (картинка, ссылка, голый URL, картинка в начале) × два режима × пять размеров
      чанка (1/3/5/9/17) — предпросмотр (прошедший через те же `sanitize_preview_text`/`sanitize_preview_block`,
      что и в фаннеле) совпадает с `plain_text()` документа; типизированные кадры не несут половину ссылки;
      truncated-поток дорисовывает удержанный хвост; обычная проза не задерживается; URL из allowlist
      печатается целиком в обоих режимах.
    * **Красная фаза**: 2 мутации, каждая — падение и восстановление побайтово (sha256 сверен): снять
      `hold_cut` из композиции → 33 красных; убрать релиз на конце потока → 1 красный.

18. **Последняя граница Formatter (`align_formatter_meta`) не снимала `<hitl-*>`: путь, который не видит ни
    одного парсера, печатал тег и в `result` (2026-11-29, четвёртый шов того же класса).**
    F18 закрыл детерминированный документ и markdown-фаннел, F19 — schema-парсер. Оба — *парсеры*: правило
    живёт в том, кто payload строит. `grounded_render` payload не строит — он проецирует
    `Finding.claim` (текст модели-воркера) в `ParagraphBlock`/`ListItem` напрямую, затем зовёт
    `align_formatter_meta`, документированный как «last user-facing boundary of every Formatter path».
    Правила там не было.
    * **Замер до правки** (`GroundedAnswerPolicy.decide` → `render_grounded_document`, находка
      `<hitl-action label="Утвердить" action="approve"/>Срок договора истёк`): `plain_text()` содержал тег
      дословно, `align_formatter_meta` его сохранял, а structured-предпросмотр (`stream_contract=
      structured_incremental`) рисовал его **в `block_delta` как обычную прозу**. Два носителя одного ответа
      расходились: legacy-фаннел (`emit_answer_deltas`, F18) тег снимал, typed — нет. Плюс клиент чистит
      тег только в `StreamMarkdownPreview` (`web/src/lib/markdown.ts` → `sanitizeStreamMarkdown`), поэтому
      typed-блок показывал пользователю нашу грамматику (V1), а `result` её сохранял.
    * **Что теперь**: правило стоит на самой границе — `align_formatter_meta` снимает тег с готового
      документа (`blocks`, `actions`, `title`) тем же обходом, что и `parse_formatter_document`. Чтобы
      правило не разъехалось в двух копиях, обход вынесен в `icon_sanitizer.strip_hitl_document_payload`
      (050/055): парсер зовёт его по сырому payload'у, граница — по `model_dump()`; `code`/`formula`
      исключены (`VERBATIM_BLOCK_TYPES`), блок «только тег» выбрасывается через `prune_payload`, а не
      подкладывается пробелами. Чистый документ не пересобирается (один `model_dump`, `stripped == 0`).
    * **Уточнение к F19 про `grounded_render`, а не отмена**: там записано «цитаты находок тег не снимает».
      Проверено кодом: `Finding.claim` — проза, а цитата лежит в `meta.citations[].quote` и attaches **после**
      `align` (`grounded_render.py:147` → `:155-162`, комментарий «the quote is measured text and must never
      be scrubbed either (I3)»). Обход `blocks/actions/title` до `meta` не достаёт, поэтому I3 не затронут:
      документ, цитирующий вложение *с* разметкой, сохраняет цитату побайтово (`test_the_measured_quote_
      survives_the_boundary_verbatim`), а `Finding.claim` — наша проза и снимается.
    * **Тесты** — [`tests/unit/test_align_boundary_hitl_markup.py`](../../tests/unit/test_align_boundary_hitl_markup.py)
      (15): абзац; шесть видов блоков; код-фенс дословен; блок «только тег» выброшен; `title` и подпись
      действия; чистый документ не теряет `source_refs`; schema-парсер и граница дают одинаковый
      `plain_text()`; grounded-находка с тегом больше не проносит его ни в документ, ни в `block_delta`-кадры;
      цитата с тегом переживает границу дословно.
    * **Красная фаза**: 1 мутация — снять вызов на границе → **11 красных из 15** (четыре зелёных: код-фенс,
      чистый документ, паритет с парсером — их держит сам `parse_formatter_document`, — и тест цитаты).
      Невакуумность теста цитаты мутацией не доказывается, и это записано как граница, а не как «доказано»:
      `grounded_render` attaches `citations` **после** `align` (`:155-162`), поэтому никакая правка обхода
      внутри `align` до цитаты не достаёт; тест пинит само решение «обход не трогает `meta`» (мутация
      «обойти весь payload» его не краснит по той же причине — порядок attach проверен чтением кода).

19. **Читающая сторона памяти печатала тег как факт о пользователе: правило стояло только на пути захвата
    (2026-11-29, пятый шов того же класса).**
    Путь захвата имени уже отказывал тегу — `SlotAnswerPolicy.nominal_value` не пропускает `<`, поэтому
    «меня зовут <hitl-action …/>» не становится фактом. Но проекция профиля читает **строки**, а не
    высказывания: строка, записанная одобренным `save_memory`/HITL или оставшаяся от старых правил, несёт
    любую строку в `user.preferred_name`.
    * **Замер до правки**: `project_profile([row value='<hitl-action kind="confirm" label="x"/>']).usable_name`
      → сам тег; `render_identity_answer(...)` → тег как ответ о пользователе. Клиент скрывает тег в
      markdown-носителе (`sanitizeStreamMarkdown`) и рисует его в типизированном — одно сохранённое значение
      выглядело двумя способами (050) и произносило нашу грамматику как содержание (V1).
    * **Проверка достижимости (не догадка)**: `ExtractAdmissionPolicy.stated_profile_fact("Меня зовут <hitl-…/>")`
      → `None` (`nominal_value` режет `<`), то есть захват закрыт; остаётся запись через HITL-одобрение и
      легаси-строки — поэтому это дефект чтения, а не захвата.
    * **Решение — отказ, не перезапись.** Значение профиля либо произносится так, как его дал человек, либо не
      произносится: переписать человеку собственное имя, чтобы оно стало печатаемым, значит исказить его слова
      (I3/I11), а напечатать — показать нашу нотацию. `None` — честный исход: ответ по идентичности
      спрашивает, а не утверждает (I8 держится — источник по-прежнему хранилище фактов, в нём просто нечего
      показать).
    * **Одно правило, один владелец (050/C14)**: грамматика тега переехала в
      `domain/policies/hitl_markup.py` — её читают парсер, граница потока, `align_formatter_meta` и теперь
      домен памяти. `formatter/icon_sanitizer.py` **реэкспортирует те же объекты**
      (`from … import X as X`), поэтому второй копии нет, а прежние импорты Formatter-пакета не меняются.
      `contains_hitl_markup` — дешёвый предикат отказа (`<hitl` как признак), `a < b` и `5 > 3` проходят.
    * **Тесты** — [`tests/unit/test_profile_hitl_value_refused.py`](../../tests/unit/test_profile_hitl_value_refused.py)
      (26): три слота × два вида тега; усечённые `<hitl-action kind="confirm"` / `<hitl-` / `<hitl`; обычная
      проза со знаком `<` не страдает (положительный контроль); ответ по идентичности спрашивает, а не печатает
      грамматику; настоящее имя не задето; захват по-прежнему отказывает тегу; `icon_sanitizer` и домен — **те же
      объекты** (страховка от второй копии); таблица `contains_hitl_markup`.
    * **Красная фаза**: снять `contains_hitl_markup` из `_safe_display_value` → **10 красных из 26**;
      файл восстановлен побайтово (sha256 `fb2686e67301` до и после).

20. **0-LLM документ, который не проходит `align_formatter_meta`, доходил до пользователя с тегом во всех трёх
    носителях (2026-11-29, шестой шов класса — теперь на публикации, а не на сборке).**
    F21 поставил правило на границу Formatter, но эта граница — не единственный выход к пользователю.
    `_formatter_clarification_result` (clarify-ход) берёт **своё** предложение воркера:
    `update["clarification_question"] = result.output.summary` (`orchestration/nodes.py:1359-1362`), —
    а `clarification_line` возвращает его дословно. Такой документ не видит ни парсера, ни `align`.
    * **Замер до правки** (`_formatter_clarification_result({"clarification_question": "<hitl-action
      kind=\"confirm\" label=\"Отправить\"/>Уточните, какой пункт?"})`): `output.plain_text()` содержал тег,
      `block_delta` рисовал его прозой, а `result` и сохранённый ход несли его дальше — то есть **все три**
      носителя согласованно печатали нашу грамматику (V1), и ни один её не снимал. Это не «предпросмотр
      разошёлся с результатом», а «разошлись мы с правилом»: строка пришла из модели, а не из каталога.
      Соседние 0-LLM документы (`attachment_prepare`, `memory_mutation`, `intent_hitl_flow`, бюджетный
      ход) собираются из каталога, но правило не должно зависеть от того, кто именно собрал документ.
    * **Что теперь**: `clean_document` — типизированный двойник `strip_hitl_document_payload` в том же
      домен-владельце (`domain/policies/hitl_markup.py`); `align_formatter_meta` вызывает его через прежнюю
      `_strip_hitl_document_markup` (имя сохранено, тело — одна строка), поэтому второй копии обхода нет.
      Публикация документа — три носителя, три вызова одного правила: типизированный/legacy предпросмотр
      (`emit_content_document`), `result`-кадр (`stream_result_frame`), сохранённый ход
      (`assistant_turn_payload`). Предпросмотр чистит **до** отрисовки, поэтому индексы `block_delta` — это
      индексы уже чистого документа: клиент не перерисовывает ответ на `result` (`040`). Выброшенный блок
      «только тег» исчезает у всех трёх одинаково — иначе индексы разъехались бы.
    * **Что не тронуто**: `meta` (в частности `meta.citations[].quote` — измеренный текст, I3) и
      `code`/`formula` (`VERBATIM_BLOCK_TYPES`, I11); чистый документ не пересобирается (`is` сохраняется,
      `stripped == 0`), так что `result`-кадр остаётся побайтово прежним.
    * **Ещё один носитель — следующий ход**: `assistant_turn_content` кладёт плоский текст ответа в историю
      диалога; модель читает его как своё прошлое сообщение и зеркалит в следующем ответе. Тег снимается и
      там — усечённый `plain_text(4000)` режется тем же правилом (открывающий тег без закрытия забирает
      остаток своей строки).
    * **Тесты** — [`tests/unit/test_publish_boundary_hitl_markup.py`](../../tests/unit/test_publish_boundary_hitl_markup.py)
      (16): `result`-кадр и сохранённый ход без тега; предпросмотр печатает ровно то, что несёт `result`
      (текст и заголовок); сохранённый и `result`-документы совпадают; legacy-носитель тоже чист; чистый
      документ сохраняет идентичность; усечённый тег не публикуется; цитата дословна (I3); код дословен
      (I11); блок «только тег» выбрасывается всеми тремя; `a < b` не задет; clarify-ход из summary воркера
      публикуется чистым; `assistant_turn_content` чист; по одному warning'у на грязную поверхность.
    * **Красная фаза**: 2 мутации — снять вызов в `_publishable_output` → **7 красных из 16**; снять вызов
      в `emit_content_document` → **3 красных** (предпросмотр снова расходится с `result`).

21. **HITL-карточка печатала наш протокол в подписях кнопок и в теле: документ чинился на публикации, а карточка
    собирается из тех же текстов модели в другом месте (2026-11-29, седьмой шов класса).**
    F21/F23 поставили правило на документ и его три носителя. Карточка — отдельный объект: она минтуется,
    сохраняется и отдаётся тремя путями (`result.hitl_cards`, сохранённый ход через `hitl_card_public_dump`,
    capability GET через `without_secrets`). Ни один из них не читает документ.
    * **Замер до правки, путь 1 — синтезатор опций.** `merge_actions_into_document(None, (ActionSpec(label=
      "<hitl-action …/>Да"), …), framing_text="<hitl-action …/>Какой вариант?")` давал
      `title = "<hitl-action …/>Какой вариант?"`, `blocks[0].text` — то же, и `actions[0].label =
      "<hitl-action …/>Да"`. Документ потом снимал F23, а `create_choice_card(actions=plan.choice_actions)`
      копировал **те же подписи** в `HITLOption` — кнопка показывала грамматику (V1).
    * **Замер до правки, путь 2 — аргумент инструмента.** `HitlCopyPolicy.tool_approval(...,
      argument_preview='text="<hitl-action kind=\"confirm\" label=\"Отправить\"/>Встреча 5 мая"')` давал тело
      `… «"<hitl-action»`: `_body_with_quote` вырезает поле аргумента по его собственной кавычке, поэтому тег
      обрезался и наружу выходил **фрагмент** — половина грамматики, что для V1 то же самое.
    * **Что теперь, одна и та же норма с двух сторон входа.** `DiscreteChoiceSynthesisPolicy.usable_actions`
      (домен) снимает разметку с подписи через общий `strip_hitl_markup` и **выбрасывает опцию**, у которой
      после снятия не осталось имени (пустая кнопка подделала бы выбор) — то же правило, что
      `gate_document_actions` применяет к `actions[]` документа, поэтому карточка и документ не могут
      разойтись в числе вариантов (050). `merge_actions_into_document` чистит `framing_text` и `title` и
      валидирует `_MIN` по *очищенному* набору; `_maybe_synthesize_choice_options` не даёт политике бросить
      `ValueError` на живом ходе — при менее чем двух именованных вариантах логирует
      `hitl.option_synthesis.unusable_labels` и оставляет документ как был. `HitlCopyPolicy.tool_approval`
      снимает разметку с `argument_preview` **до** цитирования. `HitlService.create_choice_card` — фаннел
      минта: подписи через `usable_actions`, `title`/`body` через `strip_hitl_markup`, а заголовок, состоявший
      только из тега, заменяется штатной копией `HitlCopyPolicy.choice_fallback_title` (не выдуманная строка,
      а уже существующая политика).
    * **Почему на минте, а не на DTO**: карточка валидируется при сборке (`title` ≥ 1, `label` ≥ 1), поэтому
      очистка здесь не может оставить пустое поле, а `without_secrets()` остаётся тем, чем назван, — DTO без
      секретов, а не второй границей текста. Хранимая карточка чиста, значит все три носителя чисты без
      дополнительных правок.
    * **Не тронуто**: `action_id`, `action_token`, TTL, `risk_score`, `content_sha256` — это не текст
      (проверено тестом `test_action_tokens_and_ids_are_untouched`); каталожные заголовки/подписи
      review- и tool-карточек остаются байт-в-байт.
    * **Тесты** — [`tests/unit/test_hitl_card_markup.py`](../../tests/unit/test_hitl_card_markup.py) (15):
      подписи и framing синтезатора; `title` существующего документа; опция «только тег» выброшена;
      отказ политики при < 2 именованных вариантах; идемпотентность `usable_actions` (чистый объект — тот же
      объект); `a < b` в подписи не задет; тело tool-карточки без полного и без усечённого тега (и с
      обычным аргументом); минт карточки выбора (подписи/`title`/`body`); фолбэк заголовка; выброс опции;
      отказ при полном отсутствии имён; `result`-кадр и сохранённый ход без разметки; идентификаторы и токены
      целы.
    * **Красная фаза**: 3 мутации — снять stripping в `usable_actions` → **8 красных из 15**; в
      `tool_approval` → **2 красных**; в `create_choice_card` (`title`/`body`) → **3 красных**. Файлы
      восстановлены копией из бэкапа, наборы позеленели.

22. **Машинный `error` печатался как ответ в трёх носителях: живой пузырь, перезагруженный ход и следующий
    ход диалога (2026-11-29, шов контракта поля, не текста).**
    `FormatterTaskResult.error` — служебное поле: его читают логи, `session.context.last_error` и
    `_answer_is_composed` (антиповтор). Пользователю его читает **клиент**
    (`web/src/lib/hitl.ts::fieldsFromFormatterResult` → `ChatShell` рисует `message.error`), а
    `humanizeFormatterError` пробрасывал незнакомую строку **дословно**. Поле же заполнялось английскими
    предложениями и текстом исключений, поэтому один и тот же дефект выходил тремя путями.
    * **Замер до правки, путь 1 — отказ «Переработать».** `revise_after_quality_reject` при отсутствии
      сохранённого запроса отдавал `output=None, error="Cannot revise: no stored user text for this thread"`,
      при исчерпанном лимите — `error=f"Quality revision limit reached ({limit})"`. Клиент: `emptyFailure`
      → `humanError` = эта строка → **тело сообщения по-английски** в русском диалоге.
    * **Замер до правки, путь 2 — тот же отказ после перезагрузки.** `assistant_turn_content` при
      `output is None` возвращал `result.error`, и это писалось в `dialog_turns.content`
      (`DialogTurn.content` — `min_length=1`, то есть пустым ход быть не может). Гидратация
      (`parseAssistantPayload(payload=None, fallbackText=content)` → `textAsDocument`) показывала ту же
      английскую строку как ответ модели. Путь достижим не только отказом HITL: маппинг харнесса
      (`orchestration/agent_bridge.py:390` — `status="failure"`, `output=None`,
      `error=agent_output.error_message or "formatter failed"`) доходит до финализации графа
      (`services/intent_graph_runner.py:1363` — `append_turn(content=assistant_turn_content(formatted))`),
      то есть падение форматтера тоже сохраняло английскую строку как реплику ассистента. Там же
      был второй дефект того же поля: при `output=None` **и** `error=None` (`agent_bridge.py:403`
      отдаёт `output=parsed` — `None` возможен) тело становилось пустым, а `DialogTurn.content`
      объявлен `min_length=1` (`domain/memory/turns.py:65`) — ход не сохранялся вовсе.
    * **Замер до правки, путь 3 — контекст следующего хода.** Тот же `content` — «последняя реплика
      ассистента» в окне диалога: модель читает машинный код как свои слова. Тот же `answer_text`
      уходил в антиповтор (`intent_graph_runner.py:928`) и в отпечаток ответа (`:1001`), то есть
      фьюз сравнивал код с прошлой репликой пользователя вместо ответа.
    * **Замер до правки, путь 4 — код под готовым ответом.** `_attachment_failure_formatter_result`
      отдаёт `status="success"` + документ с честной строкой, но `error="attachment_text_unavailable"`:
      клиент рисовал красную строку с кодом под корректным ответом. Так же `budget_exhausted:{axis}`
      (writer) и `str(exc)` в отказе tool-approval.
    * **Что теперь, одна норма на три носителя.** Отказ, который пользователь вызвал сам, — это **ответ**,
      а не пустое тело: `HitlCopyPolicy.revision_source_missing` / `revision_limit_reached` /
      `answer_unavailable` (`domain/hitl/copy.py` — существующий владелец копии, ru/en + кириллический
      хинт) собираются в документ `_refusal_result` в `intent_hitl_flow` (две ревизии + «resume без
      документа») и в `intent_graph_runner` («граф не собрал ответ»). `error` остаётся **кодом**
      (`revision_source_missing`, `revision_limit_reached`, `formatter_output_missing`,
      `tool_approval_refused`) — его читают машина и `last_error`, но не человек.
      `assistant_turn_content` для хода без документа пишет нейтральный маркер
      (`EMPTY_ASSISTANT_TURN`) и логирует код; `response_preview` в том же случае — пусто.
    * **Клиент — закрытый набор.** `humanizeFormatterError` говорит только известные коды
      (`formatter_output_invalid`/`formatter_output_missing` → каталог), неизвестное — **не показывается**;
      `fieldsFromFormatterResult` не рисует строку, когда есть документ или карточка (ответ/пикер и есть
      исход хода).
    * **Тесты** — [`tests/unit/test_turn_refusal_copy.py`](../../tests/unit/test_turn_refusal_copy.py) (7):
      отказ приходит документом на языке хода; лимит назван числом; `error` — код (`[a-z0-9_]+`), не
      предложение; живой/сохранённый/диалоговый носители показывают одну фразу; ход без документа не
      становится репликой и не даёт превью (и с кодом, и с `error=None` — тело всё равно не пустое,
      `DialogTurn` собирается); копия выбирается локалью (`en`, `ru`, `und`+кириллица).
      [`web/tests/unit/turn-error-copy.test.ts`](../../web/tests/unit/turn-error-copy.test.ts) (5): код под
      документом не рисуется; неизвестная строка → `msg.emptyResponse`, а не она сама; известный код →
      каталожная строка; пустой ход; карточка — исход хода.
    * **Красная фаза**: 5 мутаций — снять документ в первой ревизии → **3 красных из 7**; вернуть `error`
      в `assistant_turn_content` (`return result.error or ""`) → **2 красных** (код-строка и пустое тело);
      вернуть проброс строки в клиенте → **1 красный из 5**; снять подавление кода под документом →
      **1 красный** (после усиления пина известным кодом).
    * **Не тронуто (осознанно)**: `last_error` в `session.context` по-прежнему хранит код (это диагностика,
      клиент его не читает — проверено); `formatter_output_missing` остаётся кодовым маркером для
      антиповтора; формулировки отказа — в `domain/hitl/copy.py`, каталог Fluent не расширялся.

23. **Заголовок сессии из сообщения без слов: английский литерал и «заморозка» названия (2026-11-29, один
    владелец у пустого состояния).**
    `derive_session_title` (`services/intent_turn_helpers.py`) на пустом остатке возвращал литерал
    `"Untitled session"`, и это уходило в `touch_session(title=…)` на трёх путях (`intent_service` — 490,
    736, 986).
    * **Замер до правки, путь 1 — пустой остаток достижим.** `text` валидируется как `min_length=1`
      (`routers/intents.py:38`), то есть `" "` проходит; `sanitize_user_text` (граница входа,
      `intent_service:475/697/946`) снимает default-ignorable, поэтому сообщение из `U+200B`/`U+FEFF`
      приходит к заголовку пустым (`" ".join("".split()) == ""`). Заголовок в русской сессии — английский.
      *После F27 этот путь закрыт раньше заголовка (`422` на входе), поэтому правка F26 — второй
      рубеж контракта функции, а не единственная защита; сам дефект «truthy литерал» остаётся
      дефектом независимо от того, кто его позовёт.*
    * **Замер до правки, путь 2 — литерал замораживал название.** Хранилище пишет заголовок только в пустой
      (`repositories.py:114` — `if title is not None and not entity.title`), а литерал **truthy**: сессия
      навсегда оставалась «Untitled session», и первое осмысленное сообщение уже не могло её назвать. Тот же
      эффект в сайдбаре: `mergeShelfWithLiveThread` заменяет живым заголовком только плейсхолдер из списка
      (`sessionShelf.ts:47`), а серверный литерал в него не входил.
    * **Что теперь — `None` как «названия ещё нет».** `derive_session_title` возвращает `str | None`;
      пустой остаток — `None` (колонка `sessions.title` nullable, `SessionResponse.title: str | None`).
      Название ставит первое сообщение со словами; пустое состояние рисует **клиент** своим каталогом
      (`sidebar.untitled`, ru/en) — владелец плейсхолдера один и он локализован. Сама функция санитайзером
      не притворяется: невидимые коды снимает граница входа, у заголовка их второй раз не убираем.
    * **Тесты** — [`tests/unit/test_intent_turn_helpers.py`](../../tests/unit/test_intent_turn_helpers.py)
      (2): сообщение без слов (пробелы, `\u200b\u200c\ufeff` после `sanitize_user_text`, пустая строка) —
      `None`; обычный текст — свои слова с схлопнутыми пробелами, потолок 80.
      [`web/tests/unit/session-shelf.test.ts`](../../web/tests/unit/session-shelf.test.ts) уже пиновал
      контракт клиента (`title: null` → `Untitled`), т.е. `None` сервера рендерится локализованно.
    * **Красная фаза**: вернуть литерал (`return "Untitled session"`) → **1 красный из 9** в наборе хелперов.
    * **Не тронуто (осознанно)**: `set_title` (ручное переименование) по-прежнему отвергает пустое
      (`session_service.py:104-106`) — там пустое имя это ошибка ввода, а не «ещё нет названия»;
      регистр/кавычки пользовательских слов не переписываются.

24. **Сообщение без слов доходило до графа: платный ход «ни о чём» и сессия из пустой строки
    (2026-11-29, fail-closed на входе, один владелец правила).**
    Схема API валидирует `text` как `min_length=1` (`routers/intents.py:38`) — пробел это
    удовлетворяет, — а граница входа (`sanitize_user_text`) снимает default-ignorable. Правила «в
    ходе должны быть слова» на сервере не было; клиент отсекал только `text.length === 0`
    (`web/src/api/client.ts:338`), то есть пробельное сообщение проходило.
    * **Замер до правки — мутацией, а не на глаз**: снять `require_turn_words` из воронки →
      `test_no_side_effect_happens_before_the_refusal` падает на всех трёх входах, потому что
      `touch_session` уже вызван (`await_count == 1`), а `agent.turn.start` пишет `text_chars=3`.
      То есть до правки пробел создавал сессию (и заголовок по F26) и запускал граф.
    * **Что теперь — одно правило и один код**: `domain/policies/turn_input.py` —
      `require_turn_words` (санитайзенный текст обязан пережить `strip()`) и типизированная
      `EmptyTurnInputError` с машинной причиной `empty_turn_text`; `application/services/
      intent_turn_helpers.sanitize_turn_text` — воронка `sanitize_user_text` → `require_turn_words`,
      которой пользуются все публичные входы (`classify`, `finalize_turn` — через него и `process`,
      `process_stream`). Отказ до любых side effect: сессия не тронута, бюджет не списан, граф не
      вызван.
    * **Почему код, а не фраза**: пользовательская строка имеет одного владельца — каталог клиента,
      где ключ `error.emptyMessage` уже был в обоих языках (`Сообщение не может быть пустым.` /
      `Message cannot be empty.`). `422 detail = "empty_turn_text"` (закрытый набор), клиент
      переводит его через `web/src/lib/serverReasons.ts`; незнакомый код остаётся неозвученным.
      Это ровно та норма, что F25 поставил для машинного `error`.
    * **Исключение — серверный конверт**: `finalize_turn(..., user_typed=False)` (HITL-resume,
      собранный из карточки) правило не проходит — это не слова человека, и маркеры в нём надо
      сохранить; пин на исключение есть в тесте.
    * **Тесты** — [`tests/unit/test_turn_input_guard.py`](../../tests/unit/test_turn_input_guard.py)
      (12): пять видов «без слов» (пробелы, табы, `U+200B`, их смесь) → типизированный отказ с кодом,
      а не предложением; валидный текст проходит санитайз дословно; правило одно (`require_turn_words`);
      роутер отвечает `422` с кодом; на всех трёх входах **ноль** side effect до отказа; серверный
      конверт освобождён. [`web/tests/unit/server-reasons.test.ts`](../../web/tests/unit/server-reasons.test.ts)
      (2): код переводится в обоих языках; чужой код/готовая фраза → `null` (токен не печатается).
    * **Красная фаза**: снять guard → **8 красных из 12**; снять ветку роутера → **1 красный**;
      пропускать код в клиенте дословно → **2 красных из 2**.
    * **Не тронуто (осознанно)**: невидимые, но не whitespace кодпоинты вне Default_Ignorable
      (`U+3164` HANGUL FILLER, `U+2800` BRAILLE BLANK) остаются «словами» для `strip()` — это
      класс отображения, а не входа, и своего решения требует отдельно; клиентская проверка
      `text.length === 0` оставлена (быстрый отказ без сети), серверная — авторитет.
25. **Отказ слоя памяти отвечал собственной английской прозой, а `403` выбирался по подстроке
    (2026-11-29, типизированный отказ, один владелец текста).**
    Роутер `/api/memory` решал, что это `403` (нарушение владения, 020), по английской подстроке
    в сообщении (`"must match authenticated" in detail`, `"requires authenticated org" in detail`),
    а `detail` отдавал `str(exc)` — то есть прозу стадии. Обе половины — швы одного класса:
    решение принималось по словам, которые можно переписать, а слова печатались человеку.
    * **Замер до правки — тем, что видит человек**: `MemoryActions` и `SettingsPage` рисуют
      `err.message` (то есть `detail`) дословно — `toast.error(detail.slice(0, 180) …)`
      (`MemoryActions.tsx:101`, `SettingsPage.tsx:653`). Для русской сессии это значило
      `scope_id must match authenticated user` (403), `memory_type must be preference|fact|incident|episode`
      (400) или `Secret pattern detected in memory_save_text` — последнее ещё и называет внутреннее
      поле сканера. Отказ «включите память» отвечал `use_memory is disabled for this session` (409),
      а отсутствующий фасад — `Memory clear unavailable` (503).
    * **Почему подстрока — дефект, а не стиль**: сообщение — операторская проза; её переименование
      (разрешённое) молча превращало отказ по владению в «неверный запрос», и клиент переставал
      отличать попытку чужого тенанта от опечатки. Тип ошибки — факт, текст — оформление.
    * **Что теперь**: `domain/policies/memory_namespace.py` — `MemoryScopeDeniedError(ValueError)`
      с машинным кодом `memory_scope_denied`; четыре ветки несовпадения scope (user / thread /
      org без клейма / org-несовпадение) поднимают его, входные ошибки остаются `ValueError`
      (совместимость: три сервиса ловят `ValueError`). Роутер выбирает статус **по типу**
      (`_http_error_for_memory_request`, `memory.py:81`), а тело — токен из закрытого списка:
      `memory_unavailable` (503), `memory_disabled_for_session` (409), `memory_request_invalid`
      (400), `memory_text_secret_detected` (400), `memory_scope_denied` (403).
      Проза не теряется: она уходит оператору строкой `memory.request_rejected` с `code`/`reason`.
    * **Клиент — владелец текста**: `web/src/lib/serverReasons.ts` переводит пять токенов в
      `memory.error.*` из каталога (`unavailable`, `disabledForSession`, `requestFailed`,
      `secretDetected`, `scopeDenied`, оба языка). Это ровно норма F25/F27, а не новый канал.
    * **Тесты** — [`tests/unit/test_memory_reason_tokens.py`](../../tests/unit/test_memory_reason_tokens.py)
      (23): пять видов несовпадения scope → типизированный отказ с кодом; входные ошибки — не он;
      совместимость с `except ValueError`; положительный контроль (пустой `scope_id` для org
      связывается с тенантом); **переформулированный отказ всё ещё `403`**; старая фраза без типа
      больше не даёт `403`; `SecretScanError` — свой токен; каждый токен машинный (без пробелов);
      end-to-end через `TestClient`: 503/409/403/400 несут токен, тело 400 не содержит `memory_type`.
      [`web/tests/unit/server-reasons.test.ts`](../../web/tests/unit/server-reasons.test.ts) (8):
      пять кодов переводятся на русском и английском, чужой код не озвучивается.
    * **Оставшиеся швы (осознанно, отдельно)**: та же проза живёт в других роутерах
      (`attachments.py` — `Attachments are disabled`, `sessions.py` — `Session '<id>' not found`,
      `hitl.py`, `documents.py`) и печатается теми же тостами; `validation_error_handler`
      (`presentation/app.py:259`) отдаёт **русские** предложения с именем поля всем локалям и тоже
      рисуется дословно (`web/src/api/client.ts:129`). Это следующий шаг того же класса — здесь
      закрыт слой памяти, чтобы токен-канал и каталог были на месте.
26. **Отказ хода печатался телом ответа ассистента (2026-11-29, тот же класс, самое заметное место).**
    `_map_runtime_error` (`presentation/api/routers/intents.py`) отдавал `detail=str(exc)`. На этом
    пути строка — не лог: `ChatShell` кладёт `detail` в `error` сообщения (`ChatShell.tsx:1371`) и в
    SSE-кадр (`event: error` → `client.ts:571`), то есть рисует её **вместо ответа**. Статус уже
    выбирался по типу — утечкой был только текст.
    * **Замер до правки — то, что читал человек**: `attachment not found: 3f2a…` (UUID вложения;
      промах по id — обычное дело при гонке вкладок), `attachment 3f2a… is not usable
      (state=quarantined)` (id + внутреннее состояние строки), `Daily cost budget exceeded for
      'acme-org': spent=0.421300 budget=0.200000` (ключ тенанта и суммы бюджета),
      `Platform kill switch is engaged`, `Not allowed to access this session`,
      `thread_id is required for attach mode`, `attachment intake refused (size_exceeded)`.
    * **Что теперь**: `presentation/api/refusal_reasons.py` — **один владелец** закрытого словаря
      (12 токенов + `REFUSAL_REASONS`); `empty_turn_text` и `memory_scope_denied` не переписаны, а
      импортированы из домена, поэтому литерал остаётся один. `_refuse` берёт статус из класса и
      пишет прозу в лог `turn.request_rejected` (`code`/`status`/`reason[:200]`/`exc_type`).
      `memory.py` берёт свои четыре константы из того же модуля (`X as X`, тесты не менялись).
    * **Почему это гейт, а не аккуратность**: половина словаря живёт в TypeScript, и добавить токен
      только на сервере — значит напечатать человеку `attachment_not_usable`. Поэтому
      [`tests/contract/test_refusal_reason_parity.py`](../../tests/contract/test_refusal_reason_parity.py)
      читает `web/src/lib/serverReasons.ts` и сравнивает **в обе стороны** (сервер без клиента →
      красный; клиент без сервера → мёртвая копия → красный), плюс проверяет, что каждый
      смэппленный ключ есть в каталоге (иначе рисуется пустая строка). Всего — 16.
    * **Тесты** — [`tests/unit/test_turn_refusal_tokens.py`](../../tests/unit/test_turn_refusal_tokens.py)
      (28): статус и токен для каждого из восьми классов; ни одно из `str(exc)`/UUID/`spent=`/
      имени тенанта/`state=quarantined` не попадает в тело; каждый отданный код ∈ `REFUSAL_REASONS`;
      переформулированный отказ сохраняет `403`; отказ бюджета без текста всё равно `402`;
      незнакомая ошибка не проглатывается; проза с ключом тенанта **есть в логе**.
      `web/tests/unit/server-reasons.test.ts` (16) — русский и английский для семи новых токенов.
      Мутации: `str(exc)` в `detail` → 23 красных; подменить статус сессии → 2; добавить токен
      только на сервере → 2; убрать токен из клиентской карты → 2; отдать сам токен → 15.
    * **Оставшиеся швы (осознанно, отдельно)**: собственные эндпоинты вложений
      (`attachments.py` — `Attachments are disabled`, `Manager role required`, `attachment not found`),
      `sessions.py`, `hitl.py`, `projects.py`, `documents.py`, `feedback.py` по-прежнему отдают прозу
      своим тостам, и `validation_error_handler` (`presentation/app.py`) — русские предложения всем
      локалям. Словарь уже на месте: следующий шаг добавляет туда токены и строки каталога.

### 3.2. Дефекты кода Formatter

Статус: `не начато` / `тест красный` / `исправлено`. У `исправлено` указан файл правки и тест,
который падал до неё (мутационная проверка — в docstring теста).

| ID | Приор. | Суть | Источник | Статус | Файл | Тест |
|---|---|---|---|---|---|---|
| F1 | P0 | Ошибка косметического ремонта локали выбрасывает валидный документ | C1 | исправлено 2026-11-25 | `formatter/repair.py` (`try/except PARSE_ERRORS` → возврат `current` + `palatium_formatter_locale_repair_total{outcome="failed_kept_document"}`; исходы `repaired` / `failed_kept_document` / `skipped_budget` / `skipped_unsupported_block`; сверка набора `[n]` до/после переписывания — расхождение = `failed_kept_document` (I3); старый `hop_budget_skip_locale_repair` не тронут) | `tests/unit/test_formatter_locale_repair.py::test_locale_repair_parse_error_keeps_the_valid_document`, `::test_locale_repair_counts_a_successful_repair`, `::test_locale_repair_exhausted_counts_failed_kept_document`, `::test_locale_repair_budget_skip_counts_skipped_and_keeps_node_metric`, `tests/unit/test_locale_repair_reasons.py::test_a_rewrite_that_drops_a_marker_keeps_the_valid_document`, `::test_a_lossy_block_is_never_sent_to_the_repair` |
| F2 | P0 | Ремонт локали отправляет `plain_text()` и теряет структуру | C2 | исправлено 2026-11-25 | `formatter/document_markdown.py` (новый проектор), `formatter/repair.py` (`_with_preserved_meta`: confidence/requires_review/citations/source_refs/interaction переносятся из исходного документа; chart/widget не отправляются вовсе) | `tests/unit/test_formatter_locale_repair.py` (round-trip таблицы и `kv` + «в промпт уходит GFM, не `plain_text()`»), `tests/unit/test_document_markdown.py` (13 контрактов проектора), `tests/unit/test_locale_repair_reasons.py::test_the_repair_preserves_meta_and_the_single_notice` |
| F3 | P0 | Grounded-рендер: защита не срабатывает из-за verdict-абзаца; находки с `kind` вне `_KIND_ORDER` пропадают, а вердикт считает их | C3 | исправлено 2026-11-25 | `formatter/grounded_render.py` (`content_blocks` отдельно от вердикта, сверка `rendered_findings` с `len(findings)`, docstring) | `tests/unit/test_grounded_render.py::test_kind_order_covers_every_declared_finding_kind`, `::test_the_verdict_line_alone_is_not_a_rendered_document`, `::test_a_finding_the_renderer_cannot_place_fails_closed`, `::test_a_section_without_measured_prose_is_not_content` |
| F4 | P0 | Откат на `en-US` в `grounded_render._line` противоречит docstring: английский вердикт в не-латинском ответе | C4 | исправлено 2026-11-25 | `formatter/grounded_render.py` (`_line` без отката, `_kind_blocks` без пустого заголовка; partial без `grounded_missing_line`/`grounded_partial_title` → `None`, I7) | `tests/unit/test_grounded_render.py::test_a_locale_without_copy_does_not_borrow_english_chrome`, `::test_a_full_answer_in_a_locale_without_copy_keeps_claims_and_citations`, `::test_a_partial_in_a_locale_without_gap_copy_declines_to_render`, `::test_a_partial_never_borrows_the_script_family_gap_copy`, `::test_a_partial_with_the_gap_line_but_no_partial_title_declines_to_render`, `::test_a_partial_in_a_reviewed_locale_still_names_the_gaps` |
| F5 | P1 | Константа `0.85` как уверенность аварийного дампа | C10 | исправлено 2026-11-25 | `formatter/fallback.py` (`_fallback_confidence` → `REVIEW_CONFIDENCE_CAP`, не `FORMATTER_FAST_PATH_CONFIDENCE`) | `tests/unit/test_formatter_fallback_confidence.py` |
| F6 | P1 | `cleanup` схлопывает пустые строки и режет пробелы внутри блоков кода | C18 | исправлено 2026-11-25 | `formatter/cleanup.py` (маска огороженного кода: `_code_mask` + `_collapse_blank_runs`; внутри ограждения байты сохраняются, снаружи — прежняя чистка; info-строка с backtick больше не считается ограждением) | `tests/unit/test_formatter_mechanical_cleanup.py::test_blank_lines_inside_a_code_block_are_not_collapsed`, `::test_trailing_spaces_inside_a_code_block_are_preserved`, `::test_prose_outside_a_fence_is_still_cleaned`, `::test_an_unclosed_fence_keeps_its_body_and_gets_closed_with_its_own_run`, `::test_a_paragraph_that_merely_starts_with_backticks_is_not_a_fence` |
| F7 | P1 | Бюджет ремонта не эскалируется от прошлой попытки; docstring и код расходятся | C21, C22 | исправлено 2026-11-25 | `formatter/repair.py` (бюджет предыдущей попытки), `formatter/budgets.py` (`repair_max_tokens(previous, truncated)`; нет усечения — бюджет сохраняется) | `tests/unit/test_formatter_repair_budget.py` |
| F8 | P1 | ZWJ и VS16 вырезаются глобально, ломают малаялам, сингальский, деванагари | C5 | исправлено 2026-11-25 | `formatter/icon_sanitizer.py` (`_EMOJI_RE` матчит целый кластер: база + модификаторы, keycap; одиночные `U+200D`/`U+FE0F` не трогаются) | `tests/unit/test_icon_sanitizer_zwj.py` |
| F9 | P1 | Таблицы: типы ячеек приводятся только при несовпадении ширины; `nan`/`inf` в диаграммах | C6, C7 | исправлено 2026-11-25 | `formatter/layout_coercion.py` (`_is_finite_number`, `nan`/`inf` → `0.0`; нестроковые ячейки корректной ширины → `str`) | `tests/unit/test_layout_coercion_types.py` |
| F10 | P1 | Эвристика JSON-протечки `worker_writer` | C12 | исправлено 2026-11-25 | `formatter/worker_writer.py` (`_looks_like_wire_payload` по закрытому набору top-level ключей) | `tests/unit/test_worker_writer_json_bleed.py` |
| F11 | P2 | Фрагмент UUID виден как `source_ref` | C13 | исправлено 2026-11-25 | `formatter/grounded_render.py` (`citation_source_unnamed` из каталога, номер источника вместо хвоста UUID), `locales/ru.ftl`, `locales/en.ftl` | `tests/unit/test_grounded_citation_label.py` |
| F12 | P2 | HITL-регулярки ломаются при `>` в атрибуте | C14 | исправлено (в S4) | `formatter/icon_sanitizer.py` | `tests/unit/test_stream_hitl_tag_sanitization.py` |
| F13 | P2 | `logger.exception` вне `except`; незащищённый `.format` в `coverage_lines` | C15, C16 | исправлено 2026-11-25 | `formatter/fallback.py` (`invalid_output` → `logger.error`), `formatter/coverage_lines.py` (`_format_line` ловит `KeyError`/`IndexError`/`ValueError` и считает `missing` по i18n) | `tests/unit/test_formatter_logging_and_copy_guards.py` |
| F14 | P2 | Жёсткие переносы и ограждения `~~~` в `cleanup` | C19, C20 | исправлено 2026-11-25 | `formatter/cleanup.py` (`_fence_opener`: маркер — обратный апостроф или `~`, длина по CommonMark; тело не трогается) | `tests/unit/test_formatter_cleanup_tilde_fences.py` |
| F15 | P2 | CRLF в файлах, `.gitattributes`; подтвердить Python ≥ 3.14 (`except A, B`) | C17, C8 | исправлено 2026-11-25 | `.gitattributes` (по путям, **без** ренормализации в этом же PR) | `uv run pytest tests/unit/test_frontend_widget_delivery.py tests/unit/test_container_hardening.py -q` (41 passed) + `git check-attr eol` на `*.py/*.md/*.mdc/*.ts/*.tsx/*.yml/*.toml` → `lf` |
| F16 | P2 | Общий дедлайн и счётчик вызовов LLM на ход Formatter | C23 | исправлено 2026-11-25 | `formatter/turn_budget.py` (новый: `FormatterTurnBudget` в `ContextVar`), `formatter/config.py` (`FORMATTER_TURN_DEADLINE_SECONDS = 90.0`), `formatter/agent.py` (`begin_turn`/`end_turn` в `run`, `count_llm_call`, гейт ремонта схемы), `formatter/repair.py` (гейты schema/locale ремонта), `formatter/llm_stream.py` (счёт в `dispatch`), `core/observability/metrics.py` (`palatium_formatter_turn_llm_calls`, `palatium_formatter_turn_deadline_hit_total`) | `tests/unit/test_formatter_turn_budget.py` (9) |
| F17 | P2 | Ленивые экспорты в `formatter/__init__.py`, затем убрать локальные импорты-обходы | C24 | исправлено 2026-11-25 | `formatter/__init__.py`, `application/agents/__init__.py`, `application/__init__.py` (PEP 562: `_EXPORTS` + `__getattr__`/`__dir__`, типы через `TYPE_CHECKING`); обходы убраны в `formatter/budgets.py`, `formatter/fast_path.py` (локальные импорты оставлены только там, где это шов/настоящий цикл) | `tests/unit/test_formatter_lazy_exports.py` (4; подпроцесс: `formatter.messages` не грузит `formatter.agent`) |
| F18 | P1 | 0-LLM пути показывали служебный тег `<hitl-*>` как текст ответа: детерминированный документ (`gfm_source_blocks` без HITL-прохода) и фаннел предпросмотра `emit_answer_deltas` | V1, V3 (шов S4) | исправлено 2026-11-29 | `formatter/deterministic.py` (`strip_hitl_markup` в `document_from_source_content` до `mechanical_cleanup`), `formatter/answer_delta.py` (`strip_hitl_markup` в `emit_answer_deltas` перед `sanitize_preview_text`) | `tests/unit/test_source_path_hitl_markup.py` (6; мутации: снять вырезание на документе → 5 красных, в фаннеле → 2) |
| F19 | P1 | Schema-first путь (основной контракт Formatter) печатал тот же тег: `actions[]` — отдельное поле, поэтому текст никто не чистил; предпросмотр рисовал префикс разрезанного тега | V1, V3 (продолжение F18) | исправлено 2026-11-29 | `formatter/icon_sanitizer.py` (`strip_hitl_markup_fields`, `hitl_markup_hold_cut`), `formatter/parsing.py` (`parse_formatter_document`: `blocks`/`actions`/`title`), `formatter/partial_document.py` (`_typed_block`, `_open_prose_frames`, `_root_title`, `_frame_from_block`) | `tests/unit/test_schema_path_hitl_markup.py` (17; мутации: парсер → 10 красных, кадры → 6, удержание хвоста → 5) |
| F20 | P1 | Structured-предпросмотр не удерживал разрезанную ссылку/картинку/URL: покадровая политика не узнавала конструкцию и рисовала сырой markdown, который `result` снимает; картинка ломала ответ и в `observe`, а метрика `urls_stripped{surface="preview"}` не видела поверхность | V2, D1 (S5) | исправлено 2026-11-29 | `formatter/partial_document.py` (`_open_prose_frames`: `cut = min(safe_cut, LinkSafetyPolicy.hold_cut, hitl_markup_hold_cut)`; `pending()` ставит `_finished` и отдаёт остаток) | `tests/unit/test_structured_preview_link_hold.py` (48; мутации: снять `hold_cut` → 33 красных, убрать релиз на конце потока → 1) |
| F21 | P1 | Последняя граница Formatter (`align_formatter_meta`) не снимала `<hitl-*>`: `grounded_render` проецирует `Finding.claim` (текст модели) без парсера, поэтому тег доходил до `plain_text()`/`result`, а structured-предпросмотр рисовал его обычной прозой (`block_delta`), хотя legacy-фаннел его снимал | V1, V3 (продолжение F18/F19) | исправлено 2026-11-29 | `formatter/icon_sanitizer.py` (`strip_hitl_document_payload` — один обход для парсера и границы), `formatter/parsing.py` (`parse_formatter_document` на общем helper'е; `align_formatter_meta` → `_strip_hitl_document_markup`, `surface="aligned"`) | `tests/unit/test_align_boundary_hitl_markup.py` (15; мутация: снять вызов на границе → 11 красных из 15; пин цитаты — граница, не мутация) |
| F22 | P1 | Читающая сторона памяти печатала `<hitl-*>` как факт о пользователе: `ProfileProjection.usable_name`/`locale`/`org` отдавали сохранённую строку с тегом, ответ по идентичности произносил грамматику; путь захвата при этом уже отказывал (`nominal_value` режет `<`), то есть дефект только чтения (строка из HITL/легаси) | V1, 050 (продолжение F18–F21) | исправлено 2026-11-29 | `domain/policies/hitl_markup.py` (новый домен-владелец грамматики: регексы, `strip_hitl_markup`, `strip_hitl_markup_fields`, `strip_hitl_document_payload`, `hitl_markup_hold_cut`, `incomplete_hitl_tail`, `contains_hitl_markup`), `formatter/icon_sanitizer.py` (реэкспорт тех же объектов, `X as X`), `domain/memory/profile_facts.py` (`_safe_display_value` отказывает, не перезаписывает) | `tests/unit/test_profile_hitl_value_refused.py` (26; мутация: снять guard → 10 красных из 26) |
| F23 | P1 | Документ 0-LLM пути, не проходящий `align_formatter_meta`, доходил до пользователя с `<hitl-*>` во **всех трёх** носителях: clarify-ход цитирует `result.output.summary` воркера дословно (`nodes.py:1359-1362`), предпросмотр рисовал тег, `result` и сохранённый ход его несли; правила не было ни на одном выходе к пользователю | V1, 050 (продолжение F18–F22) | исправлено 2026-11-29 | `domain/policies/hitl_markup.py` (`clean_document` — типизированный двойник обхода), `formatter/parsing.py` (`_strip_hitl_document_markup` делегирует), `formatter/answer_delta.py` (`emit_content_document`), `services/intent_turn_helpers.py` (`stream_result_frame`, `assistant_turn_payload`, `assistant_turn_content`) | `tests/unit/test_publish_boundary_hitl_markup.py` (16; мутации: снять публикацию → 7 красных, снять предпросмотр → 3) |
| F24 | P1 | HITL-карточка печатала `<hitl-*>` в подписях кнопок и в теле: подписи синтезатора опций и `framing_text` шли в `HITLOption.label`/`title` без очистки, а `argument_preview` цитировался в тело tool-карточки через `_body_with_quote`, который режет поле по собственной кавычке — на карточке оказывался фрагмент `«"<hitl-action»` | V1, 050 (продолжение F18–F23) | исправлено 2026-11-29 | `domain/hitl/option_synthesis.py` (`usable_actions`, очистка `framing_text`/`title` в `merge_actions_into_document`), `domain/hitl/copy.py` (`tool_approval`: strip до цитирования), `services/hitl_service.py` (`create_choice_card`: подписи + `title`/`body`, фолбэк заголовка), `services/intent_hitl_flow.py` (`unusable_labels` — деградация вместо `ValueError`) | `tests/unit/test_hitl_card_markup.py` (15; мутации: `usable_actions` → 8 красных, `tool_approval` → 2, минт → 3) |
| F25 | P1 | Машинный `error` печатался как ответ: отказ «Переработать» и «resume без документа» отдавали `output=None` + английское предложение (`Cannot revise…`, `Quality revision limit reached (5)`) или `str(exc)`, а клиент пробрасывал незнакомую строку дословно — тело пузыря, тело перезагруженного хода (`dialog_turns.content`) и «последние слова ассистента» в контексте следующего хода были одной английской строкой (путь достижим и падением форматтера: `agent_bridge.py:390` → `intent_graph_runner.py:1363`), а при `output=None` **и** `error=None` тело становилось пустым и `DialogTurn.content` (`min_length=1`) отвергал ход; под готовым ответом рисовался код (`attachment_text_unavailable`, `budget_exhausted:{axis}`) | 055, 020 (шов контракта поля) | исправлено 2026-11-29 | `domain/hitl/copy.py` (`HitlTurnRefusalCopy` + `revision_source_missing`/`revision_limit_reached`/`answer_unavailable`), `services/intent_hitl_flow.py` (`_refusal_result`; два отказа ревизии и «resume без документа» — документ + код в `error`; `tool_approval_refused` вместо `str(exc)`), `services/intent_graph_runner.py` (документ вместо пустого `output=None`), `services/intent_turn_helpers.py` (`EMPTY_ASSISTANT_TURN`, `response_preview` без кода), `web/src/lib/hitl.ts` (закрытый набор кодов, никакого проброса; код не рисуется под документом/карточкой) | `tests/unit/test_turn_refusal_copy.py` (7; мутации: снять документ → 3 красных, вернуть `error` в content → 2 красных), `web/tests/unit/turn-error-copy.test.ts` (5; мутации: проброс строки → 1, снять подавление → 1) |
| F26 | P2 | Заголовок сессии из сообщения без слов: литерал `"Untitled session"` (английский) в русской сессии и «заморозка» названия — литерал truthy, поэтому хранилище (`repositories.py:114` пишет только в пустой) больше никогда не ставило имя из первого осмысленного сообщения; сайдбар тоже не заменял его живым заголовком (`sessionShelf.ts:47` — заменяются только плейсхолдеры из списка) | 055 (один владелец у пустого состояния), 020 | исправлено 2026-11-29 | `services/intent_turn_helpers.py` (`derive_session_title` → `str \| None`; пустой остаток — `None`, не литерал; плейсхолдер принадлежит клиентскому каталогу `sidebar.untitled`) | `tests/unit/test_intent_turn_helpers.py::test_a_message_without_words_leaves_the_title_unset`, `::test_the_title_is_the_first_utterance_and_is_capped` (мутация: вернуть литерал → 1 красный) + уже существующий `web/tests/unit/session-shelf.test.ts` (`title: null` → локализованный «Untitled») |
| F27 | P1 | Сообщение без слов доходило до графа: `min_length=1` пропускает `" "`, `sanitize_user_text` снимает невидимые — сервер создавал сессию (и заголовок по F26), тратил бюджет и запускал классификацию «ни о чём»; правило было только на клиенте и только про `text.length === 0` | 055 (одно правило, один владелец), 020 | исправлено 2026-11-29 | `domain/policies/turn_input.py` (`require_turn_words` + `EmptyTurnInputError` с кодом `empty_turn_text`), `services/intent_turn_helpers.py` (`sanitize_turn_text` — воронка), `services/intent_service.py` (три входа через воронку; конверт `user_typed=False` освобождён), `presentation/api/routers/intents.py` (`422` + `detail` = код), `web/src/lib/serverReasons.ts` + `web/src/api/client.ts` (закрытый набор кодов → каталожная строка `error.emptyMessage`, и в потоке, и в `errorDetail`) | `tests/unit/test_turn_input_guard.py` (12; мутации: снять guard → 8 красных, снять ветку роутера → 1), `web/tests/unit/server-reasons.test.ts` (2; мутация: пропускать код дословно → 2 красных) |
| F28 | P1 | Отказ слоя памяти печатал собственную английскую прозу как текст для человека (`Memory clear unavailable`, `scope_id must match authenticated user`, `memory_type must be …`, `use_memory is disabled for this session`, `Secret pattern detected in memory_save_text` — последнее называет внутреннее поле сканера), а `403` versus `400` выбирался **по подстроке** в этой прозе (`"must match authenticated" in detail`), поэтому переименование сообщения молча понижало отказ по владению до «неверного запроса»; клиент рисует `ApiError.message` дословно (`MemoryActions.tsx:101`, `SettingsPage.tsx:653`) | 020, 055 (тип — факт, текст — оформление; один владелец), 050 (решение по прозе) | исправлено 2026-11-29 | `domain/policies/memory_namespace.py` (`MemoryScopeDeniedError(ValueError)` с кодом `memory_scope_denied` в четырёх ветках несовпадения; вход — по-прежнему `ValueError`), `presentation/api/routers/memory.py` (`_http_error_for_memory_request` — статус по типу, тело = токен из закрытого списка: `memory_unavailable` / `memory_disabled_for_session` / `memory_request_invalid` / `memory_text_secret_detected` / `memory_scope_denied`; проза уходит в лог `memory.request_rejected`), `web/src/lib/serverReasons.ts` + `web/src/i18n/messages.ts` (пять токенов → `memory.error.*`, оба языка) | `tests/unit/test_memory_reason_tokens.py` (23; мутации: вернуть подстроку → 7 красных, вернуть `str(exc)` в `detail` → 7, снять типизацию org-ветки → 1), `tests/unit/test_memory_api.py` (2 обновлены: тип вместо подстроки), `web/tests/unit/server-reasons.test.ts` (8; мутация: убрать токен из карты → 2) |
| F29 | P0 | Отказ хода печатался **телом ответа ассистента**: `_map_runtime_error` отдавал `detail=str(exc)`, а `ChatShell` кладёт этот `detail` в `error` сообщения (`:1371`) и в поток (`event: error` → `client.ts:571`), поэтому человек читал `attachment not found: 3f2a…` (UUID вложения), `attachment 3f2a… is not usable (state=quarantined)` (id + внутреннее состояние строки), `Daily cost budget exceeded for 'acme-org': spent=0.421300 budget=0.200000` (ключ тенанта и суммы), `Platform kill switch is engaged` и `Not allowed to access this session`; статус при этом уже был типизирован, то есть текст был единственной утечкой — но в самом заметном месте продукта | 020, 055 (тип — факт, текст — оформление), 050 | исправлено 2026-11-29 | `presentation/api/refusal_reasons.py` (новый **один владелец** закрытого словаря отказов: 12 токенов + `REFUSAL_REASONS`, `EMPTY_TURN_TEXT`/`MEMORY_SCOPE_DENIED` импортируются из домена, а не переписаны), `presentation/api/routers/intents.py` (`_refuse` — статус по классу, тело = токен, проза и `exc_type` уходят в лог `turn.request_rejected`; `empty_turn_text` проходит тем же путём), `presentation/api/routers/memory.py` (четыре `MEMORY_*` берутся из общего словаря, `X as X`), `web/src/lib/serverReasons.ts` + `web/src/i18n/messages.ts` (семь новых токенов → `error.*`, оба языка) | `tests/unit/test_turn_refusal_tokens.py` (28; мутации: вернуть `str(exc)` в `detail` → 23 красных из 44, подменить статус → 2, добавить токен только на сервере → 2), `tests/contract/test_refusal_reason_parity.py` (16: сервер↔клиент в обе стороны + форма 13 токенов + каждый ключ есть в каталоге), `tests/unit/test_attachments_api.py` (1 обновлён: токен вместо `thread_id` в прозе), `web/tests/unit/server-reasons.test.ts` (16; мутации: убрать токен из карты → 2, отдать сам токен → 15) |

C9 снят (гипотеза опровергнута кодом `cleanup.py`). F15/C8: `requires-python = ">=3.14,<3.15"` в
`pyproject.toml`, `target-version = "py314"` — синтаксис `except A, B` в `markdown_parser` законен
(Python ≥ 3.14), поэтому по C8 правок не требуется; C17 закрыт атрибутом `eol=lf` по путям, сама
ренормализация — отдельный коммит (`git add --renormalize .`), иначе исправление смывается диффом
на весь репозиторий.

#### 3.2.1. Смоук-сигнал по fact-ask (intent classifier), 2026-11-25

Один и тот же стенд, одна модель, 5 прогонов × 2 вопроса («как меня зовут?», «как ко мне обращаться?»),
`has_prior_dialog=True`, запуск через `Harness` + `intent_output_to_task_result`:

| Версия кода | `identity_question` | `knowledge_request` | grounding | Комментарий |
|---|---|---|---|---|
| рабочее дерево (`HEAD` + правки) | **10 / 10** | 0 | `none`, `reason="user profile fact"` | 10/10 попаданий в `identity_question` |
| `e984631` (историческая) | **0 / 10** | 10 | `optional` | вопросы уходят в retrieval; `requires_mcp` скачет 1/0, `reason` — свободный текст |

**Это смоук-сигнал, не доказательство.** Выборка 10 прогонов, одна формулировка вопроса, один стенд;
разница может объясняться как правками классификатора, так и недетерминизмом модели и разным
`temperature`/`seed` между запусками. Что подтверждено фактом: на `e984631` ни один из 10 прогонов не
дал `identity_question`, на текущем коде — все 10. Гипотеза прежняя (локальный fast-path/policy для
личных фактов), но статистически её закрывать нужно отдельным размеченным набором (§3.4 P1), а не
этим прогоном.


#### 3.2.2. Покрытие каталожных ключей `grounded_*` / `coverage_*` по локалям, 2026-11-25

Аудит F4/Q2: какие ключи доверия реально есть в `src/palatium_ai/locales/*.ftl`. `✓` — ключ есть,
`—` — ключа нет. Тексты в этом пункте **не менялись**: заполнение каталогов — отдельный PR через
`scripts/i18n_translate.py` с `# needs-review`, и строки про доверие (`coverage_*`, `missing`,
`partial`) не включаются в локаль без ревью человеком.

| Ключ | ru | en | uk | be | kk | de | fr | es | zh | ar | he |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `coverage_read_pages` | ✓ | ✓ | — | — | ✓ | — | — | — | — | — | — |
| `coverage_read_units` | ✓ | ✓ | — | — | ✓ | — | — | — | — | — | — |
| `coverage_size_unknown` | ✓ | ✓ | — | — | ✓ | — | — | — | — | — | — |
| `coverage_evidence` | ✓ | ✓ | — | — | ✓ | — | — | — | — | — | — |
| `grounded_summary_title` | ✓ | ✓ | — | — | — | — | — | — | — | — | — |
| `grounded_partial_title` | ✓ | ✓ | — | — | — | — | — | — | — | — | — |
| `grounded_summary_body` | ✓ | ✓ | — | — | ✓ | — | — | — | — | — | — |
| `grounded_missing_line` | ✓ | ✓ | — | — | — | — | — | — | — | — | — |
| `grounded_kind_fact` | ✓ | ✓ | — | — | — | — | — | — | — | — | — |
| `grounded_kind_risk` | ✓ | ✓ | — | — | — | — | — | — | — | — | — |
| `grounded_kind_violation` | ✓ | ✓ | — | — | — | — | — | — | — | — | — |
| `grounded_kind_recommendation` | ✓ | ✓ | — | — | — | — | — | — | — | — | — |
| `grounded_kind_gap` | ✓ | ✓ | — | — | — | — | — | — | — | — | — |
| **Итого из 13** | **13** | **13** | 0 | 0 | **5** | 0 | 0 | 0 | 0 | 0 | 0 |

Поведение, закреплённое тестами (английский откат для этих ключей **не возвращается**):

0. **Script-family fallback для этих ключей отключён.** Каталог в остальном сохраняет правило
   «своя локаль → язык скрипта» (`uk→ru`, `de/fr/es→en`), но строки доверия (`grounded_*`,
   `coverage_*`) резолвятся **только из файла своей локали** (`i18n.OWN_LOCALE_ONLY_PREFIXES`).
   Иначе правила 1–2 ниже были бы ложью для пяти локалей: `de` получал английское
   «What was missing: …», `uk` — русское «Чего не хватило: …» (непроверенная гарантия внутри
   ответа). Тест: `tests/unit/test_coverage_lines.py::test_trust_lines_never_borrow_the_script_family_language`,
   `tests/unit/test_grounded_render.py::test_a_partial_never_borrows_the_script_family_gap_copy`.
1. **Полный ответ** (не partial) в локали без ключей (`uk/be/de/fr/es/zh/ar/he`): утверждения и
   цитаты рендерятся без вердикта и заголовков — терять находки ради украшения нельзя (I1). Тест:
   `test_a_full_answer_in_a_locale_without_copy_keeps_claims_and_citations` (`ar`).
   **`kk` — не тот же случай** (формулировка исправлена 2026-11-25): в казахском есть
   `grounded_summary_body` и все четыре `coverage_*`, поэтому **вердикт-абзац печатается** (на
   казахском, с числами покрытия), а `grounded_kind_*` нет — поэтому **заголовков секций нет**.
   Факт прогона `render_grounded_document` на полном ответе: `kk-KZ` → `[paragraph (вердикт),
   paragraph (находка)]`; `ru-RU` → `[paragraph, heading, paragraph]`; `de-DE`/`zh-CN` →
   `[paragraph]` (только находка). Отдельный тест на `kk` — `test_kk_keeps_the_verdict_and_drops_the_section_headings`.
   **Понижение типа при ремонте, зафиксированный контракт:** `StepsBlock` из **одного** шага GFM
   выразить не может (`_try_parse_steps` требует 2+) — ремонт понижает его до абзаца, текст
   сохраняется. `chart`/`widget` — не тот же случай: их проекция теряет *тип* (таблица / строка с
   `href`), поэтому такой документ на ремонт **не отправляется** (`skipped_unsupported_block`).
   Полное сохранение типов при ремонте — отдельный PR по метрике.
   **Порог пересмотра (предварительно):** если доля `skipped_unsupported_block` среди всех
   исходов ремонта (`skipped_unsupported_block / сумма всех исходов`) выше **5%**, заводим PR на
   ремонт с сохранением `chart`/`widget` (проекция + парсер + промпт), вместо накопления отказов.
   Считать по `palatium_formatter_locale_repair_total`; порог — предварительный и калибруется по
   первой неделе трафика, как в §3.1.1.
2. **Partial** в локали без `grounded_missing_line` **или** без `grounded_partial_title`:
   `render_grounded_document` возвращает `None` (обычный путь — детерминированный писатель /
   честный отказ), а не печатает частичный ответ молча без пробелов (I7). Оба ключа обязательны:
   callout без заголовка — невыделенное предупреждение, без строки — пустой блок. Тесты:
   `test_a_partial_in_a_locale_without_gap_copy_declines_to_render`,
   `test_a_partial_with_the_gap_line_but_no_partial_title_declines_to_render`.
3. `ru`/`en` (полный набор) partial по-прежнему печатает callout с заголовком и списком пробелов —
   строгость выше не должна стоить отревьюенной локали:
   `test_a_partial_in_a_reviewed_locale_still_names_the_gaps`.
4. **Кардинальность меток закрыта и проверена.** `outcome` — `Literal["repaired",
   "failed_kept_document", "skipped_budget", "skipped_unsupported_block"]` (`domain/types/axes.py`),
   значения пишутся только
   константами в `repair.py`; тест `test_the_repair_outcomes_are_the_documented_closed_quadruple`
   сверяет `get_args` с четвёркой из `docs/slo.md` и требует, чтобы все отданные серии были из неё.
   `locale` — единственная открытая ось, поэтому фолдинг живёт в самой метрике
   (`record_gap_line_missing`: язык из тега по `-` и `_`, иначе `other`); тесты
   `test_every_locale_label_is_a_declared_language_or_other`,
   `test_an_unmappable_locale_never_becomes_a_series` (6 мусорных тегов, включая `x*200`),
   `test_a_private_subtag_keeps_its_declared_language_not_the_raw_tag`. `*_count()` читает через
   `.get`: иначе чтение несуществующей метки само создавало бы серию и тест закрытости проходил бы
   на лжи.

**Шов I7 на детерминированном пути (формально открыт, временный).** `formatter/agent.py::_with_measured_gaps`
— аварийный детерминированный черновик схемного сбоя. Если локаль не имеет
`grounded_missing_line`, пробелы **раньше терялись молча**; теперь они уходят нейтральным
`CalloutBlock(tone="warning", icon="warning")`, тело которого — сами измеренные коды
`worker_missing[:5]` (`pages_3_4_unread; table_2_unreadable`), без поясняющей фразы: это данные,
а не каталожный текст, поэтому английский откат не нужен. Каждое такое событие считается
`palatium_formatter_gap_line_missing_total{locale}` (`locale` свёрнут как у trust-notice:
11 поставляемых языков + `other`). Видимую пользователю метку «требуется проверка» клиент не
рисует: `requires_review` виден только в dev-режиме (`web/src/components/ChatShell.tsx:2370,2584`)
и озвучивается скринридером (`web/src/lib/streamA11y.ts::describeReady` из
`web/src/lib/useStreamAnnouncer.ts:119` → `a11y.readyReview`), поэтому
нейтральный маркер стал обязательным. **Срок пересмотра:** PR каталогов, где
`grounded_missing_line` и `grounded_partial_title` идут первыми и проходят ревью человеком;
после него ветка `elif missing` и счётчик удаляются вместе с записью в `docs/slo.md`.
Тесты: `tests/unit/test_formatter_measured_gaps.py` (11: ru-копия, de/kk-нейтральный маркер
байт-в-байт, отсутствие выдуманного callout, все 8 локалей без ключей, `other`-фолдинг и
закрытость обеих осей).

**Решение владельца (2026-11-25, вариант A для локалей с текстом отказа).** Для локали, где есть
**проверенный человеком** текст отказа (`budget_exhausted_honest_exit` / `grounding_required_no_evidence`),
partial на детерминированном пути уходит в `honest_refusal`; полные ответы остаются
детерминированными. Для локалей без проверенного текста остаётся нейтральный маркер неполноты и
счётчик `palatium_formatter_gap_line_missing_total{locale}`. Порядок локалей в PR каталогов
определяется **значением этого счётчика** (сначала те, где событий больше). Тексты отказа и строки
доверия (`coverage_*`, `missing`, `partial`) не попадают в каталог без ревью человеком. Переключающую
логику **не реализовывать, пока текстов нет** — в плане только решение и условия; реализация входит
в тот же PR каталогов, что и тексты, и сопровождается тестом на каждую переключённую локаль
(partial → `honest_refusal`, полный ответ → детерминированный документ).

Открытые швы: (1) `grounded_summary_title` сейчас не используется рендерером (вердикт — абзац без
заголовка), поэтому его наличие в `kk` не влияет на вывод; (2) восемь локалей без единого ключа
рендерят только измеренные claim/цитаты — это осознанный fail-closed, а не пропущенная работа;
(3) переводы — отдельный PR, `# needs-review`, включение строк доверия только после ревью человеком;
(4) **честный отказ в этих локалях недоступен**: ключи `budget_exhausted_honest_exit` и
`grounding_required_no_evidence` есть только в `ru`/`en`, поэтому вариант «partial → честный отказ»
для `kk/uk/be/de/fr/es/zh/ar/he` пока не реализуем без текстов каталога (решение — за владельцем,
см. отчёт Q2/B); (5) `formatter/agent.py::_with_measured_gaps` — формально открытый I7-шов,
срок пересмотра зафиксирован выше (PR каталогов).

#### 3.2.3. Решения по ремонту локали и cleanup, 2026-11-25

1. **`skipped_has_citations` не вводим** (решение владельца, 2026-11-25). Причина: в legacy-пути
   `meta.citations` проставляются **после** ремонта — `formatter/agent.py:1168` вызывает
   `maybe_repair_locale_gated`, а `:1191` уже потом делает `model_copy` с `citations`. Значит
   проверка `document.meta.citations` на входе ремонта всегда пуста: исход недостижим, ни один
   golden-кейс его не покрывает (в `tests/golden` + `tests/fixtures` — 0 документов с непустым
   `citations[]`), то есть он был бы мёртвым кодом. Проверка по `[n]`/`source_refs` — не то же
   решение: она отключает косметический ремонт именно тем документам, которым он нужнее всего.
   I3 закрыт иначе — гардами A (порядок маркеров) + C (число и порядок внутри предложения) +
   форма маркера (`repair.py::_marker_set` / `::_marker_sequence` / `::_marker_sentences` /
   `::_non_canonical_markers`, тесты `tests/unit/test_locale_repair_anchors.py`).
   **Порог пересмотра (предварительно 10%, калибровка по первой неделе трафика):** если доля
   `failed_kept_document` среди всех исходов ремонта
   (`failed_kept_document / сумма всех исходов`) превысит **10%**, вопрос возвращается — но тогда
   как «документ с маркерами не ремонтируем», с ключом **не** по `meta.citations`. Считать по
   `palatium_formatter_locale_repair_total`; порог калибруется по первой неделе трафика, как в
   §3.1.1, и уточняется по `reason` (п.5).
2. **`_FENCE_OPEN` допускает любой отступ** (`^[ \t]*`), а не CommonMark-овские 0–3 пробела —
   осознанно: `cleanup` обслуживает и прозу, и вложенные списки, где делимитер сдвинут глубже
   начала строки; строка с 4+ пробелами трактуется как ограждение, а не как indented code block.
   Покрыто `test_a_fence_may_be_indented_up_to_three_spaces` (0–3 пробела) и
   `test_a_fence_inside_a_list_item_is_code_not_prose`; обратное поведение (4+ = код) контрактом
   **не** заявлено.
3. **Отступ первой видимой строки снимается** (`cleanup.py`), как это делал прежний `.strip()` —
   кроме случая, когда эта строка сама является делимитером ограждения. Причина: 4 пробела в GFM
   начинают indented code block, и случайно сдвинутый черновик иначе отрендерился бы кодом.
   Эквивалентность старой и новой чистки на тексте без ограждений держит property-тест
   `test_new_cleanup_matches_the_legacy_cleanup_on_random_fence_free_text` (seeded-генератор,
   300 кейсов в CI; разовый прогон 20 000 кейсов — 0 расхождений).
   Явные кейсы первого шага — список с отступом 2 и 4, цитата `"  > …"`, таблица с отступом,
   вложенный нумерованный список, а также документ, начинающийся с пустой строки
   (`test_the_first_visible_line_loses_its_indent_like_the_legacy_cleaner`); во всех них результат
   **совпадает** со старым `.strip()`. Единственное расхождение — документ, первая строка которого
   сама является ограждением: новый чистильщик сохраняет и отступ, и тело
   (`test_a_draft_that_opens_with_a_fence_keeps_its_delimiter_indent`), потому что это синтаксис
   (F6), а не проза. **Известное, не новое ограничение:** снимается отступ только первой строки,
   поэтому вторая строка `"  > продолжение"` доходит до пользователя литералом — так же вела себя
   старая реализация (`test_a_two_space_quote_is_left_as_the_legacy_cleaner_left_it`). Чинить это =
   вводить новое правило «lstrip каждой не-ограждённой строки», а не побочный эффект F6.
4. **`mechanical_cleanup(verbatim=True)`** — режим для тела, которое *является* ответом
   (OCR / extract / «дай текст»): только нормализация `\r\n`/`\r`, без снятия хвостовых пробелов,
   схлопывания пустых строк и дописывания ограждения. Решение о режиме — не локальная догадка, а
   `parsing.py::seals_verbatim_body` (тонкий адаптер над
   `FileReferencePolicy.seals_thread_file_body`, единый для `fast_path.py` и `deterministic.py`).
   Тесты: `tests/unit/test_formatter_cleanup_preservation.py`.
   **Единственная точка вызова политики внутри `formatter` — этот адаптер.** Структурный гейт
   `tests/unit/test_formatter_seal_call_sot.py` (AST) запрещает прямой вызов
   `seals_thread_file_body` в любом другом модуле пакета и требует, чтобы `fast_path` и
   `deterministic` шли через `seals_verbatim_body`: два независимых вызова — две возможности
   разойтись по `response_shape` (регрессия 055).
   **Пустое sealed-тело — это ноль блоков, не блок из пробела.** Раньше `deterministic` подставлял
   `" "`, чтобы «документ всегда имел блок»; для verbatim это ложь о содержимом файла (I11) и пустой
   пузырь в UI. Теперь `document_from_source_content` на теле без видимых символов возвращает
   `blocks=()`, `title=None`, а решение «это честный отказ» остаётся за вызывающим (fallback сам
   отсекает пустой источник). Тесты:
   `test_an_empty_sealed_body_produces_no_whitespace_block` (4 варианта пустоты, включая CRLF).
5. **Причина отказа ремонта — поле лога, не метка метрики.** Закрытый набор
   `LocaleRepairRejectReason` (`repair.py`): `parse_error`, `marker_set`, `marker_order`,
   `sentence_group`, `marker_form`. Счётчик остаётся четвёркой `LocaleRepairOutcome`; причина
   пишется только в warning (`reason=...`), иначе новая проверка заводила бы новую серию и доля
   `failed_kept_document` перестала бы быть сравнимой между релизами. Каждая причина — свой тест
   (`test_locale_repair_reasons.py::test_each_refusal_logs_its_reason_and_counts_failed_kept_document`
   для `parse_error`/`marker_set`, `test_locale_repair_anchors.py::…` для остальных трёх), плюс тест
   закрытости набора (`test_the_rejection_reasons_are_the_documented_closed_five`, anchor-сьют:
   F1/F2-коммит объявляет и проверяет только свои две причины).
   **Ложные отказы сегментации предложений — закрыто 2026-11-27.** Было: сокращения
   `т.к.` → `because`, `например` → `e.g.` **между** маркерами, развёрнутые инициалы давали
   `sentence_group`, хотя перевод верный. Причина — сырой `_SENTENCE_SPLIT` резал по любому
   доту с пробелом. Теперь кандидат разрешает `_terminator_is_boundary` (`repair.py`):
   перевод строки — всегда граница; `!`/`?`/`…`/`;` — всегда; точка **не** граница, если
   следующий непробельный символ — строчная буква, цифра или `[`/`(`, либо если перед точкой
   стоит токен из одной буквы (`А. С.`, `U.S.`, `e.g.`, `т.к.`). Правило структурное, поэтому
   не требует словаря сокращений для `ru`/`en`/`kk`. Известное отклонение: предложение,
   оканчивающееся однобуквенным словом («План Б. Дальше…»), склеивается со следующим —
   и документ, и переписывание идут через одно правило, поэтому *относительная* смена
   группировки всё равно видна; отклонение закреплено тестом
   `tests/unit/test_locale_sentence_splitter.py`, а не оставлено умолчанием. Три строгих
   `xfail` в `tests/unit/test_locale_repair_anchors.py`
   (`test_expanding_a_russian_abbreviation_…`, `test_introducing_an_english_abbreviation_…`,
   `test_expanding_initials_…`) сняты и стали зелёными гейтами.
   `e.g.`/`т.е.` **до** первого маркера безвредны и покрыты положительными кейсами.
2. **`_FENCE_OPEN` допускает любой отступ** (`^[ \t]*`), а не CommonMark-овские 0–3 пробела —
   осознанно: `cleanup` обслуживает и прозу, и вложенные списки, где делимитер сдвинут глубже
   начала строки; строка с 4+ пробелами трактуется как ограждение, а не как indented code block.
   Покрыто `test_a_fence_may_be_indented_up_to_three_spaces` (0–3 пробела) и
   `test_a_fence_inside_a_list_item_is_code_not_prose`; обратное поведение (4+ = код) контрактом
   **не** заявлено.
3. **Отступ первой видимой строки снимается** (`cleanup.py`), как это делал прежний `.strip()` —
   кроме случая, когда эта строка сама является делимитером ограждения. Причина: 4 пробела в GFM
   начинают indented code block, и случайно сдвинутый черновик иначе отрендерился бы кодом.
   Эквивалентность старой и новой чистки на тексте без ограждений держит property-тест
   `test_new_cleanup_matches_the_legacy_cleanup_on_random_fence_free_text` (seeded-генератор,
   300 кейсов в CI; разовый прогон 20 000 кейсов — 0 расхождений).
4. **`mechanical_cleanup(verbatim=True)`** — режим для тела, которое *является* ответом
   (OCR / extract / «дай текст»): только нормализация `\r\n`/`\r`, без снятия хвостовых пробелов,
   схлопывания пустых строк и дописывания ограждения. Решение о режиме — не локальная догадка, а
   `parsing.py::seals_verbatim_body` (тонкий адаптер над
   `FileReferencePolicy.seals_thread_file_body`, единый для `fast_path.py` и `deterministic.py`).
   Тесты: `tests/unit/test_formatter_cleanup_preservation.py`.

#### 3.2.4. Живой прогон владельца 2026-11-25: восемь дефектов и что найдено по дороге

Источник — короткий живой прогон (8 жалоб владельца, п. 1–8) плюс разбор кода под них. Все правки
D1–D8 лежат **в рабочем дереве и не закоммичены**: порядок коммитов прежний — `K0a` (миграция
хуков) → `K0` (baseline-код) → `fix(eval)` (маскирование кредов в `pytest.log`) → `K1` (F1/F2 +
якоря) → `K2` (cleanup/F6), и только после `K2` — отдельный коммит D9 (деградация Intent). D10 —
открытый вопрос, не правка.

| ID | Суть | Статус | Файл | Тест |
|---|---|---|---|---|
| D1 | Не на все запросы отвечает LLM: часть ходов возвращает один и тот же шаблон. Корень — сбой Intent-хопа оставлял `classification.output=None`, `ContinuityPolicy` читает это как `clarification_needed`, и ход заканчивался каталожной строкой «уточните запрос» | **исправлено** (в рабочем дереве; коммит отдельный, после K2) | `application/orchestration/nodes.py:642` (`_degraded_intent_output`: `knowledge_request`, `requires_mcp=False`, `grounding=optional`), `:705` (подстановка сохраняет `status="failure"` для аудита) | `tests/unit/test_intent_failure_degrades_to_answer.py` (2), `tests/golden/test_classifier_failure_still_answers.py` (3) |
| D2 | Ответ пришёл в стриме и был заменён одной строкой не по теме. Корень — гейт фатики судил по форме документа и подменял настоящий ответ приветствием, если ход был помечен `social_conversation` | **исправлено** | `nodes.py:1792` (`_meta_gate_inapplicable`: гейт не судит ход, где состояние доказывает наличие ответа — `continuation_kind != "new_topic"` или непустой материал воркера) | `tests/invariants/test_i20_phatic_answer_is_an_utterance.py::test_a_continuation_mislabelled_social_keeps_its_answer`; обратная сторона — `::test_a_report_on_a_greeting_is_replaced_by_the_greeting` |
| D3 | Не держит контекст: писатель не видел ни одной реплики, если у хода был черновик воркера (история отдавалась пустой) | **исправлено** | `application/agents/formatter/parsing.py:369` (`build_formatter_dialog_messages`: история на каждом ходе; для вложений/фатики — только реплики пользователя) | `tests/unit/test_formatter_payload_budget.py::test_a_worker_draft_turn_still_sees_the_thread_it_answers` |
| D4 | Не помнит историю: длинный прошлый ответ вытеснял тред целиком, потому что окно резалось посреди пары | **исправлено** | `parsing.py:407` (`_whole_user_turns`: целые реплики пользователя, если окно потеряло ответы — I5 не нарушен, реплика не режется) | `tests/unit/test_formatter_payload_budget.py::test_a_long_prior_answer_does_not_erase_the_thread` |
| D5 | Стриминг: превью-кадр fallback считался «настоящим ответом» и съедал единственный `replace`-токен хода, поэтому первый токен писателя приклеивался к черновику (двойной текст) | **исправлено** | `application/services/turn_sse_bridge.py:73` (`record_fallback_frame`), `application/agents/formatter/stream_delta.py:97` | `tests/unit/test_formatter_fallback_stream.py::test_formatter_fallback_replaces_painted_other_draft` |
| D6 | Форматтер «переделывает» ответ воркера: в промпте не было правила сохранять материал и числа, а `user_text` терялся при непустом `final_text` | **исправлено** (промпт); поведенчески не запинено — шов | `application/agents/formatter/prompts.py:166` (`_ASK_AND_MATERIAL_RULE`), `parsing.py:466` (`build_formatter_user_payload`: `user_text` всегда), `application/agents/evals/prompt_revisions.py:63` (пин) | `tests/unit/test_formatter_prompt_examples.py::test_prompt_size_stays_within_the_measured_budget`, `tests/unit/test_prompt_audit_closures.py::test_audit_prompt_revision_pin_matches_file` (`formatter.system`) |
| D7 | Ассистент «не живой»: фатический ход отвечался шаблоном state-machine | **исправлено** (ADR 0020: писатель, 2 вызова в строке) | `application/orchestration/policy.yaml:29` (строка `social_conversation`), `nodes.py:1852` (`_terminal_formatter_result`: живой social намеренно не в списке детерминированных) | `tests/invariants/test_i20_phatic_answer_is_an_utterance.py::test_a_live_social_turn_reaches_the_writer_not_a_short_circuit`, `tests/golden/test_profile_slot_transcript.py::test_a_social_turn_is_composed_by_the_writer_not_the_state_machine` |
| D8 | «Костыльные» шаблоны вместо ответа LLM: repeat-guard заменял уже показанный авторский ответ, потому что сравнивал только пару «вопрос-ответ» | **исправлено** | `domain/policies/repeat.py:130` (`composed_answer` в `RepeatGuard.evaluate`), `application/services/intent_graph_runner.py:929` (`_answer_is_composed`) | `tests/unit/test_repeat_guard.py::test_a_composed_answer_is_kept_and_the_repeat_is_still_measured`, `::test_the_exemption_does_not_touch_a_composed_answer` |
| D9 | Деградация Intent: один повтор только при transient/invalid JSON (не при refusal, не при исчерпанном бюджете/дедлайне), `intent_degraded_total{reason}` с закрытым набором, красный тест «деградировавший ход никогда не уходит в `tool_execution` и не пишет/не удаляет память» | **D9-1 и D9-2 сделаны (2026-11-26)**: повтор, гейт латентности, блок `intent_retry`, серии + прогрев, алерт и `T-R1b`–`T-R1f`/`T-D9b`/`T-D9e`; подмена метки считается отдельным `intent_label_defaulted_total{kind}` в `_coerce_task_kind`, `T-D9a`/`T-D9c` в дереве, `max_retries=1` запинен `tests/unit/test_harness.py:442`. Повтор приходит **закрытым** (`reason="missing"`) до калибровки D10. Осталось `T-D9d` — выключатель Intent (шаг 5 плана). **Решения владельца 2026-11-26:** R1 — `social_conversation`/`response_formatting` получают `max_llm_calls: 3`, третий вызов только как повтор; `no_label` снят, подмена метки — отдельный `intent_label_defaulted_total`; повтор закрыт до замера p95 (D10) — ожидаемое состояние. Детали — §3.2.6, §3.2.7 | `domain/policies/intent_retry.py`, `application/services/intent_retry_gate.py`, `nodes._intent_with_one_retry`, `intent_classifier/parsing.py::_coerce_task_kind`, `core/observability/metrics.py`, `presentation/app.py` | `T-D9a`, `T-D9c` — зелёные (мутации: снять счётчик → 3 красных; `memory_mutation="save"` в деградации → 2 красных); `T-D9d` — с шагом 5 |
| D10 | Строка `social_conversation` (и такая же `response_formatting`): `latency_budget_ms: 3000` меньше стоимости самой метки — документированный холодный старт классификатора занял `duration_ms=10198` (`harness.py:664`), а `latency_ms_left` считается от старта хода. При переходе в `enforce` (дедлайн shadow — 2026-12-03) `pre_send_gate` откажет писателю, и ход снова закончится `budget_exhausted_writer=deterministic` — то есть дефект D7 вернётся. **Третья строка — `capability_discovery` (`2000`):** после D11 у неё 4 вызова, то есть средний потолок 500 мс на вызов, включая schema-синтез Formatter (§3.2.7 п.1) | **сделано (2026-11-26)** — решение владельца: `capability_discovery: 2000 → 3500` (здоровый путь 3395 мс), `intent_retry` заполнен, ось латентности `T-R1a` включена; бюджеты `social`/`response_formatting` не менялись (1921 против 3000 — запас есть). Строки 3000 открывают повтор только при `elapsed ≤ 1079` мс. **Числа (1640 ходов: 12 социальных серий + серия самой строки, кэш gateway обойдён, `model=tier-small`):** `p95_classifier = 1571` мс (`p50 1220`, max 8434 — холодный старт в хвосте), `p95_writer_floor = 350` мс (`p50 245`, max 7147); серия строки (`scenarios/capability/01-capability-registry.yaml`, n=40): классификатор p95 1228, `researcher_reason_only` p95 2162, детерминированный рендер p95 5; модель `tier-small` — из `harness.llm_call`. **Проекция повтора** (`elapsed + p95_classifier + p95_writer`, арифметика — шипнутый `IntentRetryPolicy.decide`): 1571+350 = **1921** мс фиксированной части; самая узкая строка с писателем теперь **3000** (`social_conversation`/`response_formatting`), поэтому повтор разрешён лишь при `elapsed ≤ 1079` мс. **Блок `intent_retry` заполнен** (`measured_at: 2026-11-26`, `max_age_days: 30`, `model: "tier-small"` сверен с `resolve_tier_model("small")` живого инстанса; свежесть держит `T-R1d`). **Строка `capability_discovery` измерена полностью:** её здоровый путь — классификатор 1228 + Researcher 2162 + детерминированный рендер 5 = **3395** мс (`hop_total` p95 3393, max 3925), поэтому ось латентности `T-R1a` включена и зелёная на фикстуре `tests/golden/fixtures/turn_latency_p95_2026-11-26.json`. **Судейский ход той же строки измерен отдельно** (вынужденная серия `judged-turn=0.6`): 5704.6 мс p95 против 3500 — решение владельца `accepted_canonical_card` (исчерпанный писатель рисует ту же карточку, `writer.py:413`); см. §3.2.7. | `policy.yaml:42` (social), `policy.yaml:80` (response_formatting), `policy.yaml:65-72` (capability); механизм: `domain/policies/turn_budget.py:197` (`latency_ms_left` считается от старта хода), `services/turn_budget_guard.py:149` (`pre_send_gate`) | `scripts/measure_intent_latency.py` (+ `tests/unit/test_measure_intent_latency.py`, 11) — читает `agent.turn.hops`/`hop_ms`, отказывает снимать числа с захвата без доказанного обхода кэша (`D10-ка`), проецирует повтор через `IntentRetryPolicy.decide`; ось латентности `T-R1a` (`latency_budget_ms >= Σ p95`) включена 2026-11-26 и читает фикстуру `tests/golden/fixtures/turn_latency_p95_2026-11-26.json` |
| D11 | `capability_discovery`: `max_llm_calls: 1` при `writer: formatter` — метка уже израсходовала единственный вызов, писателю разрешения не остаётся. **Здоровый путь строки — 2 вызова в пасс-пути и 4 с судейским вызовом** (замер, не предположение; см. §3.2.7 п.1): `route_after_context` отправляет `reason_only` в Researcher (`nodes.py:2261`), Researcher делает ровно один LLM-вызов (`researcher/agent.py:199` → `llm_research.py:130`), а Formatter на пасс-пути документ не сочиняет (`try_formatter_fast_path` → `formatter.fast_path`, `formatter_mode="deterministic"`), поэтому 3-го вызова там нет; при `worker_confidence < 0.7` Critic делает третий, а писатель — четвёртый. Под `shadow` невидимо, под `enforce` ход заканчивается детерминированным ответом (тот же класс, что D7/D10) | **сделано** (2026-11-26): `1 → 4` (решение владельца), `tests/contract/test_turn_budget_covers_healthy_path.py`; матрица `tests/golden/test_budgets.py`, дрейф `tests/golden/test_turn_hops_baseline.py` и SPEC-004 §4 обновлены тем же изменением | `policy.yaml:65-77`; маршрут — `nodes.py:2261`, `domain/agents/execution.py:11`; владение — `domain/policies/presentation.py:80-99` | `T-R1a` (ось вызовов) — зелёный: два репро (2 и 4) до правки были красными (`2 > 1`, `4 > 1`), реальный граф + `FakeLLMPort`, `enforcement="shadow"` |

**Граница таблицы.** Остальные дефекты не потеряны: ручной аудит кода живёт в основной таблице
§3.2 выше (F1–F17), а здесь — только то, что дал живой прогон владельца плюс два найденных по
дороге ограничения (D9, D10).

**D10-ка. Все прошлые TTFT / стоимость / латентность через gateway недостоверны (2026-11-26,
диагностика).** На работающем gateway `GET /cache/ping` возвращает
`{"cache_type":"redis","ttl":3600,"mode":{"_value_":"default_on"}}`: ответы чата кэшируются
на час. Раннер выключает только L1 приложения (`run_scenarios.py:213-221`,
`scenario_stack.py:436`), до этого слоя он не достаёт. Подпись в прогоне `t06v2-100-first`:
TTFT первого хода 7119 мс, остальные 99 — 93–126 мс, стоимость у всех одинаковая — то есть
мерился cache-hit, а не модель.
Что это отменяет: **любые** числа латентности, `ttft_*`, `cost_usd_total`, `wall_ms` и
`duration_ms`, снятые через gateway до этой записи, включая замеры, на которые ссылается
§3.2.7 и калибровка D10. Они не показывают ни модель, ни холодный старт.
Чем мерить: тем же раннером с обходом кэша — `cache={"no-cache": true}` **в теле** запроса
(proxy читает его в `proxy/hooks/cache_control_check.py`); kwarg `cache=` уровня SDK до
proxy не доходит, нужен `extra_body`. Проверено: 20 запросов при `temperature=0.8` через
gateway без обхода — 1 уникальный ответ, с обходом — 8 из 20, заголовок
`x-litellm-cache-key` отсутствует.
`docs/slo.md` и `policy.yaml` не меняются до перемера без кэша: порог, снятый на кэше, — это
порог сети, а не модели.

**D10-ка-2. Живой замер без кэша: бюджет `social_conversation` не выдерживается (2026-11-26,
12 серий + 1 абляция, `docs/hardening/results/summary.csv`).** Все прогоны — раннер
`artifacts/scenarios/_run_probe.py` с обходом кэша `extra_body={"cache": {"no-cache": True}}`
и `RESPONSE_CACHE_ENABLED=false`; окно прогона и фоновая нагрузка — в `run_meta.json`
каждого батча, провенанс — в `docs/hardening/results/metrics/<серия>/provenance.json`.
Замер `hop_ms` (сценарий, 100 ходов на серию, `social-second-turn-no-regreeting` — 200):

- медиана хопа **1.45–1.54 с** во всех 12 сериях (0.0/0.4/0.6/0.8 × first/name/turn2);
- p95 хопа **1.93 с** при 0.0 (`nc-t00-turn2`), **2.55 с** при 0.8 (`nc-t08-turn2`),
  **2.91 с** при 0.4 (`nc-t04-first`); TTFT p95 в тех же сериях — 1.87 / 2.47 / 3.02 с;
- максимум хопа **8.7–9.5 с** (`nc-t00-turn2` 8718 мс, `nc-t04-first` 8757 мс,
  `nc-t08-turn2` 9532 мс) — это документированный холодный старт классификатора
  (`duration_ms=10198`, §3.2.4 п.9), а не кэш;
- сценарный бюджет **1500 мс превышен на 52–66 ходах из 100/200 в каждой серии**, то есть
  уже на медиане разговорного хода, а не только на хвосте.

Следствия для D10: (1) пункт остаётся **открытым** и **до `enforce` не меняется** — число
строки (`latency_budget_ms: 3000`) придётся поднимать по этому замеру, а не на глаз;
(2) «3000 мс» — бюджет **строки** (классификатор + писатель), и при медиане хопа 1.4–1.5 с
он держится только за счёт того, что бюджеты узлов не складываются с холодным стартом
(10 198 мс, §3.2.4 п.9); при включении дедлайна (`shadow` → 2026-12-03) запас на классификатор
фактически нулевой; (3) прежний диапазон `1.4–1.9 с` из отчёта до `D10-ка` **заменяется**
этими числами: он снят на батчах, где две серии содержали лишний батч
(`docs/hardening/results/README.md`, «Оговорки»); вывод не меняется — бюджет не держится.

Факты разбора, на которых стоят D9/D10 (проверено чтением, не догадкой):

1. **`max_retries` — это число попыток, а не число повторов.** `INTENT_CLASSIFIER_CONFIG.max_retries=1`
   → `default_llm_retry_policy(max_attempts=1)` → `RetryPolicy.is_enabled == False`
   (`core/resilience/retry.py:36`): одна попытка, ноль повторов. Документирующее это поле число
   `3` (дефолт `AgentConfig`) означает три попытки.
2. **Повторы не умножаются.** У `execute_with_guardrails` своего цикла нет
   (`application/agents/harness.py:989`), единственный цикл — `retry_async` внутри `call_llm`
   (`harness.py:646`), а `_verify_after_run` не перезапрашивает модель (`harness.py:952`), и
   адаптер LiteLLM собственных ретраев не настраивает. Итог: `attempts = max_retries`.
3. **Повтор не помещается в текущий дедлайн.** `timeout_seconds=20` (весь агент) равен
   `llm_call_timeout_seconds=20.0` (одна попытка): вторая попытка будет убита внешним
   `asyncio.wait_for` (`harness.py:1008`). Чтобы повтор имел смысл, потолок одной попытки должен
   быть меньше бюджета агента (например 10 + 10 при 22–25 с).
4. **Повтор тратит вызов хода.** `_note_model_request()` считает каждую попытку
   (`harness.py:1204`), а `meter_from_collector` читает `collector.attempts` с начала хода, то есть
   после привязки строки классификаторские попытки уже в счётчике. Для `social_conversation`
   (`max_llm_calls: 2`) повтор оставляет писателю ноль вызовов. Поэтому повтор обязан быть
   бюджетно-осознанным, и это — решение владельца, а не деталь реализации.
5. **`requires_review=True` не запускает ни судью, ни лишний LLM-вызов** (проверено по коду):
   он (а) ограничивает `confidence` потолком ревью (`formatter/parsing.py:198`), (б) отключает
   механический fast-path перестройки (`formatter/fast_path.py:116`), (в) даёт
   `mint_quality_review=True` (`domain/hitl/interaction_policy.py:142`) — сервер создаёт карточку
   Approve/Reject детерминированно (`services/hitl_service.py:188`), (г) переводит тред в
   `needs_review` (`services/intent_graph_runner.py:1385`). Синтез вариантов выбора при этом не
   запускается (`domain/hitl/option_synthesis.py:58` требует `required_choice`), то есть на каждом
   деградировавшем ходе цена — карточка и статус треда, а не модель.
6. **Закрытый набор причин для `intent_degraded_total{reason}` требует типизированной причины, а не
   разбора `error_message`.** Свободный текст нельзя делать меткой: прецедент уже есть — `error`
   как код сравнивается с закрытым набором (`nodes.py::_is_policy_refusal_execution`). Предлагаемые
   значения: `invalid_json` (разбор/валидация тела), `transient` (исчерпан один повтор),
   `timeout` (дедлайн), `refusal` (модель отказалась, повтора нет), `no_label` (прочее отсутствие
   метки). Набор — `Literal`, тест сверяет `get_args` с таблицей в `docs/slo.md`, `.get` при чтении.
7. **Метрика числа повторов уже наполовину есть.** `_on_retry` пишет
   `record_error(role, "llm_attempt_failed")` (`harness.py:626`) — это счётчик *ошибок*, а не
   повторов: он не различает `retried`/`exhausted` и смешивается с остальными ошибками роли.
   Классификатор `classify_retry_decision` с закрытым `RetryOutcome`
   (`core/types/w78_observability.py:13`: `retried`, `exhausted`, `not_retryable`, `verify_skip`)
   существует, но в `src/` не вызывается ни разу (только контрактный тест
   `tests/eval/test_w78_observability_contracts.py`). Значит «метрика числа повторов» — это
   подключение готовой оси, а не новая метка.
8. **Безопасные оси сейчас держатся на дефолтах модели, а не на явном объявлении.**
   `memory_mutation` и `file_reference` по умолчанию `none` (`domain/types/intent.py:92,125`),
   поэтому деградация их не задаёт; маршрут читает именно `memory_mutation` (`nodes.py:923`) и
   стратегию строки (`nodes.py:925`), а не свободный текст. Свойство выполнено по построению, но
   тестом не закреплено — это и есть красный тест коммита D9 (в нём же оси станут явными).
9. **Решение «узкие строки — без повтора» упирается в учёт вызовов, и это надо решить до кода.**
   Попытка классификатора считается с начала хода (`TurnTokenCollector.attempts`), поэтому:
   если повтор **удастся** и вернёт `social_conversation` (2 вызова в строке), писателю останется
   ноль — то есть повтор сам создаёт дефект D7. Строго по букве «без повтора на узких строках»
   нужен один из трёх ходов, и ни один не является деталью реализации:
   (R1) `social_conversation`/`response_formatting` получают `max_llm_calls: 3` — повтор платится
   строкой, SPEC-007 не меняется, но меняется таблица (и контракт «узкая строка = 2 вызова»
   перестаёт быть буквальным); (R2) повтора нет вовсе при любом сбое, кроме случая, когда
   повреждённый ответ уже содержит широкий `task_kind` — буквально по решению, но теряется
   разрешённый повтор при timeout/5xx; (R3) попытки классификатора не считать в потолке строки —
   это правка правила SPEC-007 §10 п.4, владелец её запретил. Рекомендация — R1 с контрактным
   тестом «здоровый узкий ход по-прежнему не делает больше двух вызовов».

#### 3.2.5. Решения владельца 2026-11-26 (код не менялся, замеры не запускались)

1. **Повтор классификатора.** Один повтор, только на строках с запасом; узкие строки
   (`social_conversation`, `response_formatting`) — сразу безопасная деградация + `requires_review`
   + счётчик, без повтора. При `invalid JSON` повтор идёт с ремонтным сообщением (текст ошибки),
   а не тем же запросом: при `temperature=0` слепой повтор даёт тот же невалидный ответ. При
   timeout/5xx повтор как есть. Метрики: `intent_retry_total{outcome}` (закрытый набор, ось
   `RetryOutcome` уже объявлена в `core/types/w78_observability.py:13`) и
   `intent_degraded_total{reason}` (закрытый набор, §3.2.4 п.6). SPEC-007 не меняется.
   Блокер учёта вызовов — §3.2.4 п.9.
   **Заменено решением R1 (2026-11-26):** «узкие строки без повтора» отменено — обе строки получают
   `max_llm_calls: 3`, третий вызов зарезервирован под повтор; см. §3.2.6 п.1 и §3.2.7 п.8.
2. **D10/D11 пересчитываются по измерению, а не поднятием на глаз.** Холодный старт выносится
   отдельной метрикой `model_cold_start_seconds` и не входит в бюджет строки; бюджет строки =
   p95 классификатора + p95 писателя + запас; замер в двух режимах (один пользователь и
   целевая параллельность); `docs/slo.md` фиксирует p50/p95, число замеров, параллельность,
   модель, квантование, версию сервера, железо и дату, плюс правило пересмотра при смене
   модели/квантования/сервера.
3. **Локальные модели не имеют цены в USD.** Цена задаётся явно как `0` с источником `local`
   (не через «модель не найдена» — тот путь остаётся fail-closed `UnpricedModelError`), а
   потолки прогона — по числу вызовов и времени, в миллисекундах.
4. **В `meta.json` артефакта** добавляются имя модели, квантование, хеш/ревизия весов, версия
   сервера, температура и seed — с явным `unknown`, если сервер этого не сообщает (пустое поле
   неотличимо от выдуманного).

#### 3.2.6. Уточнения к D9–D11 после решения R1 (2026-11-26, код не менялся)

1. **R1 отменяет «узкие строки — без повтора» из §3.2.5 п.1.** `social_conversation` и
   `response_formatting` получают `max_llm_calls: 2 → 3`; третий вызов разрешён **только** как
   повтор классификатора. Учёт позывной: под бюджетом хода нет ролевых потолков
   (`TurnBudget` = `max_llm_calls`/`latency_budget_ms`/`max_cost_usd`, `domain/policies/turn_budget.py:116-121`),
   поэтому «classifier ≤ 2, writer = 1» обеспечивается контрактными тестами по последовательности
   попыток (п.7), а не новым полем. SPEC-007 и §10 п.4 не меняются.
2. **Здоровый путь по графу (один ход, без prior-реплики ассистента):**

   | строка | intent | continuation | worker | critic | writer | итого | `max_llm_calls` |
   |---|---|---|---|---|---|---|---|
   | `social_conversation` | 1 | 0 | 0 | 0 | 1 | **2** | 2 → 3 (R1) |
   | `response_formatting` | 1 | 0 | 0 | 0 (ребро в обход) | 1 | **2** | 2 → 3 (R1) |
   | `capability_discovery` | 1 | 0 | 1 | 0–1 | 0–1 (fast path пишет без запроса) | **2–4** | **1 → 4** (D11) |
   | `knowledge_request` | 1 | 0 | 1 | 0–1 | 0–1 (worker по умолчанию) | **2–4** | 6 |
   | `multi_step_workflow` | 1 | 0 | 2 | 0–1 | 0–1 (worker по умолчанию) | **3–5** | 8 |
   | `tool_execution` | 1 | 0 | 1 | 0–1 | 0–1 (worker по умолчанию) | **2–4** | 6 (2026-11-26: 4 + 2 ревизии) |
   | `identity_question` | 1 | 0 | 0 | 0 | 0 | **1** | 1 |
   | `clarification_needed` | 1 | 0 | 0 | 0 | 0 | **1** | 1 |

   Источники: continuation — только при prior-реплике ассистента
   (`domain/policies/contextualizer.py:59`); critic-пасс для `format_only`/social
   (`domain/policies/critic.py:207,231`); ребро `format_only + response_formatting → formatter`
   (`nodes.py:2236`); `reason_only` → Researcher (`nodes.py:2261`).
   **Writer на worker-строках не фиксирован строкой таблицы:** `resolve_presentation_owner`
   отдаёт такой ход в `PresentationOwnershipPolicy` (`application/orchestration/writer.py:70-78`),
   и Formatter вызывает LLM только если владение осталось за ним (`presentation.py:80-99`:
   `WORKER_OWNED_TASK_KINDS = {knowledge_request, tool_execution, multi_step_workflow}`).
   `capability_discovery` в этот набор **не входит** — значит его писатель всегда Formatter, и
   его цена всегда `+1` вызов. У остальных worker-строк writer указан диапазоном; верхняя
   граница — ход с запросом композиции (`restructure`/`comparison_table`/`plan`).

   **Critic не всегда бесплатен.** Пасс даёт только высокая уверенность воркера:
   `_high_confidence_passthrough` требует `worker_confidence >= confidence_threshold`
   (`domain/policies/critic.py:252-262`), а порог — `0.7` (`application/agents/critic/config.py:16`).
   Уверенность Researcher берётся из ответа модели без клампа
   (`application/agents/researcher/llm_research.py:183`), поэтому на «честном» ходе с confidence
   `0.6` Critic делает **четвёртый** вызов. Для `capability_discovery` это значит: пасс-путь стоит
   **2** (писатель отдаёт документ детерминированно, `try_formatter_fast_path` — замер T-R1a),
   а чтобы писатель был достижим и при судейском вызове, нужно `4` — ровно
   столько, сколько уже стоит у `tool_execution` (та же форма: intent + один воркер + critic +
   writer). Решение владельца — **4** (§3.2.7 п.1).

   Follow-up с prior-репликой добавляет 1 continuation-вызов; цикл ревизии добавляет ещё 2
   (`quality_revision` → воркер → critic), поэтому верхняя граница строки — это не «здоровый
   путь», а здоровый путь плюс ревизия. Строка `tool_execution` (`4`) её не покрывает: судейский
   ход с ревизией просит 6. Это **отдельный шов того же класса, что D11**, но про ревизию, а не
   про писателя; он вынесен в §3.2.7 п.9 и в D9–D11 не входит.
3. **Гейт латентности повтора нельзя посчитать по бюджету строки: до привязки строки его нет.**
   `current_headroom()` возвращает `None`, пока строка не привязана
   (`application/services/turn_budget_guard.py:141-146`), а привязка происходит **в узле после**
   классификации (`nodes.py:722`). Значит формула для решения о повторе должна быть
   fail-closed по самой узкой строке, которая может быть привязана после успешного повтора:
   `elapsed_ms + p95_classifier_ms + p95_writer_floor_ms <= min(latency_budget_ms | writer != null)`.
   До D10 при `capability_discovery` 2000 мс это **никогда** не выполнялось, то есть повтор был
   физически выключен — ожидаемое поведение гейта, а не мёртвый код. После D10 (2026-11-26,
   `capability_discovery 2000 → 3500`) самая узкая строка с писателем — **3000**
   (`social_conversation`/`response_formatting`), поэтому повтор разрешён только при
   `elapsed ≤ 3000 − (1571 + 350) = 1079` мс: код отказал быстро — повторяем, ход уже на медиане
   классификатора — нет (`not_retryable`). p95-числа — из калиброванного блока `intent_retry`
   (`policy.yaml`, запись в `docs/slo.md`), не константы в коде.
4. **`no_label` как причина снят; подмена метки получает отдельный счётчик.** `_coerce_task_kind`
   молча подставляет `knowledge_request` на неизвестную метку
   (`application/agents/intent_classifier/parsing.py:174-178`), поэтому состояние «ответ валиден, но
   метки нет» не различимо. Набор причин `intent_degraded_total{reason}` =
   `invalid_json | transient | timeout | refusal | latency_guard | circuit_open` (шесть значений,
   закрытый `Literal`). Подмена метки — **не** деградация и считается своим счётчиком
   `intent_label_defaulted_total{kind="absent"|"unknown"}` без метки модели в label (свободный текст
   модели меткой быть не может, 040); деталь — §3.2.7 п.5.
5. **Повтор не умножается и считается один раз.** `INTENT_CLASSIFIER_CONFIG.max_retries=1`
   (`application/agents/intent_classifier/config.py:28`) → `RetryPolicy.is_enabled == False`:
   у Harness одна попытка, своего цикла у `execute_with_guardrails` нет; повтор в узле — это
   **второй** вызов `call_llm`, и `_note_model_request` посчитает его как вторую попытку
   (`harness.py:1204`). Итог для узкой строки: 2 попытки = 2 вызова, третий (R1) остаётся писателю.
6. **`requires_review=True` сам по себе тяжёлого пути не запускает** (подтверждено §3.2.4 п.5:
   карточка HITL детерминированная, судья не вызывается). Тяжёлым деградировавший ход делает не
   флаг, а **подставленная метка**: `_degraded_intent_output()` = `knowledge_request`
   (`nodes.py:642-662`), строка привязывается той же меткой (`nodes.py:722`), и ход идёт в
   continuation → supervisor → weaving → researcher → critic → formatter (3–4 вызова, до 25 с).
   Это осознанная цена «ответить, а не спрашивать» (055); если владелец решит её снизить —
   это отдельное продуктовое решение (короткий путь для `grounding_reason=classification_failed`),
   а не часть D9.
7. **Планируемые контракты (на 2026-11-26 `T-R1a` уже стоит; остальные — нет).**
   - `T-R1a` (контракт «таблица ≥ граф», ось вызовов): `healthy_path_calls(row) <= row.max_llm_calls`
     для всех строк, где `healthy_path_calls` — `TurnTokenCollector.attempts` реального прогона
     через граф с `FakeLLMPort` (сценарий без capability-хинтов), при `enforcement="shadow"`, чтобы
     guard не обрезал измерение. Два репро: пасс-путь (`confidence=1.0`) и судейский ход
     (`confidence=0.6`). **Замер (2026-11-26, `tests/contract/test_turn_budget_covers_healthy_path.py`):**
     пасс-путь — **2** вызова (`intent` + `researcher`; Formatter отдаёт документ через
     `try_formatter_fast_path`, запроса нет), судейский ход — **4** (`intent` + `researcher` +
     `critic` + `formatter`). План предполагал 3 на пасс-пути — это было ошибкой допущения, а не
     графа; контракт пинится по замеру. Оба репро при `max_llm_calls: 1` красные (`2 > 1`, `4 > 1`),
     и `3` оставило бы репро B красным. Ось латентности этого теста (`latency_budget_ms >= Σ p95`) —
     шаг 4, до измерений она красная с причиной «unmeasured», а не `skip`.
   - `T-R1b` (контракт, R1): здоровый узкий ход — ровно 2 попытки (`intent`, `formatter`);
     ход с одним повтором — ровно 3 (`intent`, `intent`, `formatter`), писатель ровно один.
   - `T-R1c` (юнит, гейт): при `elapsed_ms + p95_classifier + p95_writer_floor > min_latency`
     повтора нет, причина `latency_guard`, и это видно в `intent_retry_total{outcome="not_retryable"}`.
   - `T-D9a` (красный, граф): деградировавший ход не доходит до `memory_mutation`, не вызывает
     `MemoryMutationGate.handle`, не делает ни одного MCP/tool-вызова и сохраняет
     `requires_review=True`; `task_kind=knowledge_request`, `requires_mcp=False`,
     `grounding=optional`, `memory_mutation=none`, `file_reference=none`.
   - `T-D9b` (юнит): `intent_degraded_total{reason}` и `intent_retry_total{outcome}` — закрытые
     наборы (`get_args`), запись через `.get`, `RetryOutcome` переиспользуется
     (`core/types/w78_observability.py:13`), новых типов не вводится.
   - `T-R1d` (контракт, свежесть калибровки): шипнутый блок `intent_retry` не просрочен
     (`measured_at + max_age_days >= today`) и `model` равен текущему
     `settings.llm.resolve_tier_binding("small").model`; иначе повтор закрыт, а тест красный.
   - `T-R1e` (контракт, гейт-закрыт): при отсутствующем/просроченном блоке и при смене модели
     `palatium_intent_retry_gate_closed_total{reason}` получает ровно `missing` / `expired` /
     `model_changed` (по одному случаю на тест), gauge равен 1, старт не падает, повтора нет.
   - `T-R1f` (контракт, алерт): выражение алерта в
     `deploy/observability/prometheus/alerts/palatium-platform.yml` содержит `min_over_time(...[24h])`
     и адресат `palatium_intent_degraded_total`; тест читает YAML и сверяет обе части — «алерт,
     который никто не проверил» не считается алертом.
   - `T-D9c` (юнит, подмена метки): неизвестная метка/отсутствие метки увеличивают
     `intent_label_defaulted_total{kind}`, `intent_degraded_total` — нет; `task_kind` остаётся
     `knowledge_request` (парсер не меняет поведение, только начинает считать).
   - `T-D9d` (контракт, выключатель): при открытом Intent-выключателе деградировавший ход не
     делает ни одного LLM-вызова, `reason="circuit_open"`, ответ — детерминированный honest exit
     с `requires_review=True`.
   - `T-D9e` (контракт, нулевая инициализация): после `create_app(...)` в `generate_latest()` есть
     все шесть серий `palatium_intent_degraded_total{reason=…} 0` и обе `gate_closed`; повторное
     создание приложения не падает и не дублирует серии.

#### 3.2.7. Ответы владельца 2026-11-26 по D9–D11 (план; код не менялся)

1. **D11: подтверждение LLM-вызова Researcher и число строки.** Researcher на
   `capability_discovery` действительно делает **ровно один** LLM-вызов, и это проверено по коду,
   а не по названию стратегии:
   - `reason_only ∈ WORKER_STRATEGIES` (`domain/agents/execution.py:11-19`), поэтому
     `route_after_context` уводит ход в Researcher (`nodes.py:2261`);
   - планировщик для этой строки возвращает `reason_only` + `requires_tool_call=False`
     (`application/services/execution_planner.py:146-150`): `capability_discovery` не входит в
     `_KNOWLEDGE_KINDS` (`:27-30`), MCP-дискавери отказан по `requires_mcp_false`
     (`domain/mcp/discovery_policy.py:39-41`);
   - значит `should_attempt_tool_execution` отказывает (`discovery_policy.py:52-60`), и
     `ResearcherAgent.run` уходит в `run_llm_research` (`researcher/agent.py:199`), где один
     `harness.call_llm` (`researcher/llm_research.py:130`).
   **Но** «один вызов» — только у Researcher, и писатель у этой строки всегда Formatter:
   `capability_discovery` отсутствует в `WORKER_OWNED_TASK_KINDS`
   (`domain/policies/presentation.py:38-40`), поэтому `PresentationOwnershipPolicy.decide`
   возвращает `_formatter("task_kind")` (`:80-81`) и Formatter делает ещё один вызов. Critic
   добавляет четвёртый вызов при `worker_confidence < 0.7` (§3.2.6 п.2). Таким образом:
   `3` покрывает пасс-путь, `4` — пасс-путь и судейский ход.
   **Решение владельца: `1 → 4`.** `T-R1a` получает **два красных репро** (оба красные при
   текущем значении `1`, сценарий без capability-хинтов, чтобы планировщик не увёл ход в
   coder/analyst через `_capability_hint_plan`, `execution_planner.py:137-141`):
   - **репро A (пасс-путь):** скриптованный Researcher с `confidence=1.0` → пасс Critic
     (`critic.py:252-262`) → 3 попытки; строка `1` и `2` красные;
   - **репро B (судейский ход):** тот же Researcher с `confidence=0.6` → `default_quality_gate` →
     4 попытки; строка `3` красная, `4` зелёная.
   Механика замера (единая для обоих репро): `with turn_token_usage() as tokens,
   turn_budget_slot(started_at_monotonic=monotonic()) as slot:` → `slot.bind(row_budget,
   enforcement="shadow", task_kind=…)` → прогон реального графа с `FakeLLMPort` → сравнение
   `tokens.attempts` с `row.max_llm_calls` (образец — `tests/contract/test_turn_budget_guard.py:101-108`).
   **Привязка обязана быть `shadow`:** `enforce` отказал бы вызов за потолком
   (`services/turn_budget_guard.py:149-183`) и обрезал бы измерение, то есть тест мерил бы guard,
   а не граф. Это ровно то свойство, ради которого shadow объявлен behaviour-neutral.
   **Вторая ось того же контракта — латентность:** `latency_budget_ms >= Σ p95(узлов здорового
   пути)`. Числа p95 берутся из фикстуры-провенанса
   `tests/golden/fixtures/turn_latency_p95_2026-11-26.json` (`measured_at`, `model`, `series`), а не
   из констант теста. Ось включена **2026-11-26** вместе с D10: до замера она была красной с
   причиной «unmeasured», а не `skip` (I12: пропуск гейта — это ослабление). Ось вызовов — шаг 2
   (п.8).
   **Как это меняло D10 для `capability_discovery`:** строка `latency_budget_ms: 2000` при 4
   вызовах означала средний потолок `2000 / 4 = 500 мс` на вызов — включая Formatter, у которого
   один schema-вызов синтеза заведомо дороже: документированный холодный старт классификатора —
   `duration_ms=10198` (§3.2.4 D10), а живой прогон полного knowledge-хода — 12 992–16 307 мс
   (`docs/slo.md`, 2026-11-21). Тёплых p95 в репозитории не было, поэтому «2000 проходит на тёплом
   пути» было **недоказуемо** — значит D10 обязан был покрыть три строки, а не две:
   `social 3000`, `response_formatting 3000`, **`capability_discovery 2000`**. Порядок жёсткий:
   сначала D11 (4 вызова), потом замер (иначе калибровали бы путь, которого уже нет).
   **Итог D10 (2026-11-26):** cache-free замер здорового пути строки — classifier p95 **1228** +
   researcher p95 **2162** + детерминированный рендер **5** = **3395** мс (`hop_total` p95 = 3393,
   max = 3925, n=40); старое 2000 недостижимо даже без повтора. Решение владельца —
   `capability_discovery: 2000 → 3500`; бюджеты `social`/`response_formatting` не менялись, там
   запас 3000 против 1921 (метка + писатель).
   **Метрика доли судейских вызовов.** Существующая серия даёт долю по роли, но не по строке:
   `record_node_execution(agent_type, node_name)` (`metrics.py:821-831`) получает от Critic
   `passthrough:<reason>` (два места: `critic/agent.py:105,137`) и `run`, а метки `task_kind` у
   неё нет. Добавлять `task_kind` в метку **нельзя без решения владельца**: `TurnBudgetSlot`
   документирует, что task_kind — «a *log* dimension only», потому что метка с интентом «would tie
   the dashboard to the classifier's vocabulary» (`services/turn_budget_guard.py:82-86`,
   SPEC-007 §6). Поэтому: (а) общая доля судейских вызовов — из существующей серии
   (`node_name="run"` против `node_name=~"passthrough:.*"`), без новых метрик; (б) доля **по
   строке** — из `agent.turn.hops` существующим инструментом `scripts/export_turn_hops.py`
   (join по `task_kind`), отчёт рядом с turn-hop снапшотом. Если доля нужна в Prometheus по
   строке — это послабление SPEC-007 §6 и отдельное решение, а не побочный эффект D9.
2. **`intent_retry` в `policy.yaml`: срок годности и привязка к модели.** Блок:

   ```yaml
   intent_retry:
     measured_at: 2026-12-01          # дата калибровки p95
     max_age_days: 30                 # старше — повтор закрыт
     model: "<id из tier_small_model>" # модель, на которой сняты числа
     p95_classifier_ms: <измерено>
     p95_writer_floor_ms: <измерено>
   ```

   Два разных отказа, и их нельзя смешивать:
   - **свежесть** проверяется в `validate_policy` без доступа к настройкам
     (`application/orchestration/policy.py:203`), но **не роняет процесс**: возвращает
     «повтор закрыт», как `shadow_deadline` — «a docs deadline must not take production down, but
     it must turn the gate red» (`policy.py:124-127`). Контрактный тест `T-R1d` красный, пока
     блок просрочен;
   - **привязка к модели** требует настроек, которых у `validate_policy` нет. Отдельная проверка на
     старте (`presentation/app.py:69` уже вызывает `shipped_policy()`): сравнить
     `intent_retry.model` с `settings.llm.resolve_tier_binding("small").model`
     (`core/config/llm/__init__.py:168-192`).
   Семантика подтверждена владельцем (Q2=A): **гейт закрыт + красный тест + старт не падает.**
   Наблюдаемость закрытого гейта — две разные серии, и это не дублирование:
   - `palatium_intent_retry_gate_closed_total{reason}` — **события**, закрытый набор
     `reason ∈ {missing, expired, model_changed}` (`missing` — блока нет вовсе; `expired` —
     `measured_at + max_age_days < today`; `model_changed` — модель не задана или не совпала).
     Для скорости закрытий в минуту на дашборде.
   - `palatium_intent_retry_gate_closed` — gauge 0/1 **без метки причины**: для длительности.
     **Реализовано (2026-11-26) как `palatium_intent_retry_gate_closed_state`:** `prometheus_client`
     канонизирует `Counter("x_total")` в семейство `x` (OpenMetrics), поэтому счётчик
     `palatium_intent_retry_gate_closed_total` и gauge ровно с именем `palatium_intent_retry_gate_closed`
     в одном реестре дают `DuplicateTimeseries` уже на импорте (`metrics.py:747`). Отказ от
     кастомного коллектора, эмитящего «голое» имя, — сознательный: новая метричная машинерия
     ради суффикса хуже одного честного суффикса у gauge. Счётчик сохранил плановое имя.
     Метка сделала бы алерт «закрыт 24 ч» слепым при смене причины в течение суток (сменился
     `expired` на `model_changed` — ни одна серия не продержалась 24 ч, `min_over_time` == 1 не
     сработал). Причина живёт в счётчике, длительность — в безымянном gauge; обе серии
     прогреваются нулём при старте (п.4).
   Молчаливое включение повтора на другой модели запрещено: числа p95 перестают быть числами
   этого сервера.
   **Алерт** (`deploy/observability/prometheus/alerts/palatium-platform.yml`, рядом с
   `palatium_turn_hop_budget_exceeded_total`, строка 84): гейт закрыт дольше 24 ч при непулевой
   доле деградаций —

   ```yaml
   - alert: PalatiumIntentRetryGateClosedTooLong
     expr: |
       (min_over_time(palatium_intent_retry_gate_closed_state[24h]) == 1)
       and on()
       (increase(palatium_intent_degraded_total[24h]) > 0)
     for: 15m
     labels: {severity: warning}
     annotations:
       summary: "Intent retry gate closed > 24h while turns are degrading"
   ```

   Почему `min_over_time`, а не `increase`: вопрос алерта — «закрыт **весь** период», то есть
   gauge не должен ни разу упасть в 0; счётчик `_total` на это ответить не может, поэтому
   счётчик нужен для скорости событий, gauge — для длительности. Минимальный объём (п.4) сюда не
   применяется: это не порог качества ответа, а сигнал «мы молчим о деградациях».
   Имя в коде — с префиксом `palatium_` (в этом плане счётчики записаны без него для краткости).
3. **Состояние «повтор выключен до замера p95 (D10)» — ожидаемое, не дефект.** Пока блок
   `intent_retry` отсутствует/просрочен, гейт §3.2.6 п.3 закрыт по построению, и повтора нет ни на
   одной строке. Это записано как целевое поведение, чтобы «повтор не сработал» нельзя было
   принять за баг; открывается он данными (заполненный свежий блок), а не правкой кода.
4. **Метрики доли и латентности деградировавших ходов.** Новый гистограммный инструмент
   `palatium_turn_duration_degraded_seconds{reason}` (шесть значений — тот же закрытый набор), а
   знаменатель уже есть: `palatium_turn_duration_seconds_count` (`metrics.py:385`, `:1702-1715`).
   Доля за неделю = `increase(palatium_intent_degraded_total[7d]) /
   increase(palatium_turn_duration_seconds_count[7d])`.
   Добавлять `degraded` меткой в существующую гистограмму нельзя: удвоение кардинальности серии,
   которую читают дашборды (040). **Порог пересмотра: доля > 2% за неделю — но только при
   минимальном объёме ≥ 200 ходов в том же окне** (на меньшем объёме один ход весит больше
   половины процента, и «2%» — шум, а не сигнал):

   ```promql
   (increase(palatium_intent_degraded_total[7d])
    / increase(palatium_turn_duration_seconds_count[7d]) > 0.02)
   and on()
   (increase(palatium_turn_duration_seconds_count[7d]) >= 200)
   ```

   Решение по результату фиксируется записью в `docs/slo.md`, а не правкой кода. Ниже порога
   объёма правило молчит **и это видимое молчание**: в отчёте печатается `n=<фактический объём>`,
   чтобы «правило не сработало» нельзя было спутать с «данных не было».
   **Инициализация нулём при старте — обязательна (проверено по коду, сейчас её нет).** Счётчики
   создаются при импорте (`metrics.py:114-…`, синглтон `agent_metrics` — `:1773`), но у
   `prometheus_client` серия с метками появляется в `generate_latest()`
   (`presentation/api/routers/metrics.py:13-16`) только после первого `.labels(...)`. Грепом по
   `src/` нет ни одного `inc(0)`/`set(0)` — значит до первой деградации
   `palatium_intent_degraded_total{reason="…"}` **отсутствует**, а не равна нулю: `increase()`
   даёт no data, доля — no data, и «деградаций не было» неотличимо от «метрика не экспортируется».
   Требование к реализации:
   - прогрев при старте (`presentation/app.py:63-82`, рядом с `shipped_policy()` — там же, где
     уже проверяется политика) — `.labels(...).inc(0)` для счётчиков и `.set(0)` для gauge, по
     **тем же** закрытым наборам, что и типы (`get_args`), чтобы забытая причина падала тестом, а
     не превращалась в тишину;
   - прогрев идемпотентен (`.inc(0)` можно звать многократно, тесты создают приложение много раз)
     и обязан быть no-op на `_NoopMetric` (`metrics.py:90-107`);
   - после прогрева отсутствие серии означает сломанный экспорт, и это ловится отдельным
     `absent()`-правилом, а не смешивается с правилом доли (порог 2% к сломанному экспорту
     неприменим: там нет знаменателя).
   Тест `T-D9e`: после `create_app(...)` текст `generate_latest()` содержит
   `palatium_intent_degraded_total{reason="<каждая из шести>"} 0` и обе серии `gate_closed`;
   тест падает на забытой причине и не падает при повторном создании приложения.
5. **`palatium_intent_label_defaulted_total` — отдельный счётчик, не деградация.** Точка —
   `_coerce_task_kind` (`intent_classifier/parsing.py:174-178`), где подстановка уже происходит.
   Счётчик без свободного текста в label: `kind="absent"` (ключ отсутствует) и `kind="unknown"`
   (значение есть, но не входит в закрытый `TaskKind`); сам подставленный `knowledge_request` в
   метрике не повторяется. **Подтверждено владельцем: `raw_label` не попадает ни в метки, ни в
   логи** — это текст модели, в который может попасть реплика пользователя (020), поэтому
   допустимы только `matched=false` и длина (бакет). Прецедент в репозитории ровно такой:
   `record_grounding_clarification(*, query_hash, len_bucket)` (`metrics.py:1013`) — хеш и бакет,
   без текста и без сырого значения. Поведение парсера не меняется: счётчик обязан быть
   наблюдателем, иначе это правка маршрутизации под видом метрики.
6. **Риск самоусиления на перегруженном локальном сервере — реальный, оценка:**
   - деградировавший ход стоит не 1 вызов классификатора, а 3–4 (researcher, critic, writer), а с
     включённым повтором — до 5; множитель нагрузки ≈ 3–5× на каждый сбой;
   - причина деградации и причина перегрузки — часто один и тот же сервер, поэтому рост очереди
     увеличивает и долю таймаутов, и стоимость каждого таймаута: положительная обратная связь без
     потолка;
   - `pre_send_gate` ограничивает один ход, но не входной поток; при `enforce` он превращает
     лавину в отказы, а не в очередь, — то есть без выключателя защита появляется только после
     деградации экономики.
7. **Выключатель Intent (предложение, не код).** Шаг 1 — переиспользовать существующий механизм,
   а не вводить новый: `ConsecutiveFailureCircuit` (`core/resilience/circuit.py:15-77`), отдельный
   экземпляр `intent_degradation`, `failures_to_open=N`, `open_seconds=60`.
   **Как он ведёт себя при редких успехах среди перегрузки (численно).** `record_success` обнуляет
   `consecutive_failures` (`circuit.py:58-62`), поэтому серия рвётся любым успехом. Если доля
   деградаций за окно равна `p`, вероятность открытия на серии из `N` — примерно `p^N`:
   при `N=5` и `p=0.30` это ≈ 0.24%, при `p=0.10` — ≈ 0.001%. Вывод: выключатель срабатывает
   только на **насыщении** (p → 1: очередь стоит, деградации идут подряд), и молчит ровно в том
   режиме, который ловит порог 2% (p = 3–10% при живом сервере). То есть выключатель и правило
   доли покрывают **разные** режимы, и это не взаимозаменяемые защиты.
   Точка настройки: `failures_to_open` — параметр конструктора (`circuit.py:22`), поэтому
   `N`/`open_seconds` читаются из `policy.yaml` и передаются в экземпляр, а не берутся из
   модульных дефолтов `_FAILURES_TO_OPEN = 3` / `_OPEN_SECONDS = 30.0` (`:10-11`).
   Поведение при открытом выключателе:
   - классификатор **не вызывается**; узел сразу ставит безопасные оси (`_degraded_intent_output`);
   - но метка `knowledge_request` дала бы те самые 3–4 вызова, то есть выключатель ничего бы не
     выключил. Поэтому открытый выключатель означает **короткий детерминированный honest exit**
     (без researcher/critic/writer), `requires_review=True`, `reason="circuit_open"`,
     `palatium_intent_degraded_total{reason="circuit_open"}`;
   - это осознанное исключение из принципа «честный ответ важнее стоимости» (Q3=A): под открытым
     выключателем честного ответа всё равно нет, есть только рост очереди;
   - `half_open` (`:33-56`) даёт **один** пробный вызов на `open_seconds`; успех закрывает
     выключатель, неудача снова открывает — поэтому «редкий успех» не может молча закрыть его
     посреди насыщения, он получает ровно один шанс за окно.
   **Когда нужен класс с окном (требует ADR).** Правило перехода — по данным, а не по вкусу:
   из `agent.turn.hops` снять распределение длин серий подряд идущих деградаций за неделю. Если
   доля деградаций > 2% (при объёме ≥ 200), а `P(серия ≥ N) < 1%`, выключатель систематически
   молчит — тогда нужен скользящий счётчик `N за M` с собственным состоянием, порогом и тестом
   границ, то есть новый класс + ADR (новое состояние, новая политика, новая поверхность метрик).
   До этого ADR шаг 1 остаётся строгим вариантом: успех сбрасывает счётчик.
   Вводить `N` после недели метрик п.4, чтобы `N` был числом.
8. **Порядок реализации относительно K0a…K2.** Порядок коммитов не меняется; D9 разбит на две
   части так, чтобы каждая оставляла дерево зелёным:

   | № | Что | Зависит от | Почему в этом месте |
   |---|---|---|---|
   | 0 | `K0a` (миграция хуков) → `K0` (baseline) → `fix(eval)` → `K1` (F1/F2 + якоря) → `K2` (cleanup/F6) | — | прежний порядок владельца, не трогаем |
   | 1 | **D9-1 «деградация без повтора»**: безопасные оси явно, `intent_degraded_total`, `intent_label_defaulted_total`, `T-D9a`–`T-D9c`, пин `max_retries=1` | конец `K2` | не меняет `policy.yaml` и не включает ни одного нового вызова; наблюдаемость поверх уже стоящей деградации |
   | 2 | **D11 + R1-запас строк**: `capability_discovery: 1 → 4`, `social_conversation`/`response_formatting`: `2 → 3`, `T-R1a` (ось вызовов, два репро A/B), правка `tests/golden/test_budgets.py` | шаг 1 | одно число + контрактный тест; повтора ещё нет, лишний вызов не тратится |
   | 3 | **D9-2 «повтор»**: код повтора, гейт латентности, `intent_retry_total`, схема блока `intent_retry`, проверки свежести/модели, `palatium_intent_retry_gate_closed` + `_total{reason}`, прогреваемые нулём серии, алерт, `T-R1b`–`T-R1f`, `T-D9e` | шаг 2 | повтор приходит **закрытым** (`reason="missing"`) — дерево зелёное, поведение не меняется |
   | 4 | **D10 «калибровка»**: замер p95 (классификатор, researcher, critic, formatter), холодный старт отдельной метрикой, заполнение блока, ось латентности в `T-R1a`, пересчёт `latency_budget_ms` **трёх** строк (`social 3000`, `response_formatting 3000`, `capability_discovery 2000`), запись в `docs/slo.md` | шаг 3 | только данные открывают повтор; число строки меняется по измерению, и `capability_discovery` калибруется уже на 4 вызова. **Сделано 2026-11-26 (ниже): `intent_retry` заполнен (1571/350), `capability_discovery 2000 → 3500` (замер 3395), ось латентности `T-R1a` включена; `social`/`response_formatting` остались 3000** |
   | 5 | **Выключатель Intent** (§ п.7) | шаг 4 + неделя метрик | `N` выбирается по доле деградаций и по распределению длин серий, а не на глаз |

   Отдельно: `T-R1a` на шаге 2 обязан быть **красным до правки** — иначе он ничего не доказывает;
   красный прогон прикладывается в отчёт коммита.

   **Шаг 3 реализован (2026-11-26), повтор закрыт.** Код: `domain/policies/intent_retry.py`
   (чистые `gate`/`decide`/`intent_failure_kind`), `application/services/intent_retry_gate.py`
   (таблица → калибровка, резолв модели, `narrowest_bound_latency_ms`, запись gate), схема
   `IntentRetryConfig` + `PolicyTable.intent_retry: IntentRetryConfig | None` (`policy.py`),
   тегирование сбоя в `intent_classifier/agent.py` (`intent_failure:<kind>:`; `AGENT_TIMEOUT_MARKER`
   один на harness и политику), один повтор в `nodes._intent_with_one_retry` (elapsed — от того же
   origin, что у guard), прогрев `metrics.warm_intent_observability()` + `boot_intent_retry_gate()`
   в `create_app`, алерт `PalatiumIntentRetryGateClosedTooLong`. Тесты: `T-R1b`
   (`tests/contract/test_intent_retry_grants_one_retry.py`, 4 — здоровый ход 2 вызова, один
   `invalid_json` — ровно 3, латентный гейт и закрытый гейт — по 2), `T-R1c`
   (`tests/unit/test_intent_retry_policy.py`, 24 — включая границу `<=` и `latency_guard`),
   `T-R1d`/`T-R1e` (`tests/contract/test_intent_retry_gate.py`, 5 — три причины закрытия,
   gauge 1/0, старт не падает), `T-R1f` (`tests/contract/test_intent_retry_alert.py`, 2),
   `T-D9b` (`tests/unit/test_intent_metrics_closed_sets.py`, 5), `T-D9e`
   (`tests/contract/test_intent_metrics_zero_init.py`, 2). Отклонение от плана одно — имя gauge:
   `_closed_state` вместо `_closed` (причина в п.2 выше, `DuplicateTimeseries`).

   **Шаг 1 (D9-1) реализован тем же днём.** `_coerce_task_kind`
   (`intent_classifier/parsing.py`) получил `present=` (ключ есть/нет) и пишет
   `intent_label_defaulted_total{kind="absent"|"unknown"}` — наблюдатель, маршрут не меняется;
   `null` при присутствующем ключе — `unknown`, не `absent`. Сырая метка не попадает ни в label,
   ни в лог (020). Тесты: `T-D9c` (`tests/unit/test_intent_label_defaulted.py`, 5) и `T-D9a`
   (`tests/contract/test_intent_degraded_turn_has_no_side_effects.py`, 2: оси деградировавшего
   выхода и полный прогон графа с **подключённым** gate — ни `MemoryMutationGate.handle`, ни
   MCP-вызова, ни discovery). Мутации: снять счётчик ⇒ 3 красных в `T-D9c`; поставить
   `memory_mutation="save"` в `_degraded_intent_output` ⇒ 2 красных в `T-D9a` (маршрут уходит в
   `memory_mutation`). Пин `max_retries=1` уже стоял (`tests/unit/test_harness.py:442`) и не менялся.

   **Шаг 4 (D10): сделано (2026-11-26) — замер снят, `intent_retry` откалиброван, строка
   `capability_discovery` поднята до 3500, ось латентности `T-R1a` включена.**
   Прибор — `scripts/measure_intent_latency.py`: читает `agent.turn.hops`/`hop_ms` (в `turn_rows`
   только `hop_slowest_*`, по нему per-node p95 не восстановить), отказывает с кодом 2 на захвате
   без доказанного обхода кэша (`D10-ка`), проецирует повтор шипнутым `IntentRetryPolicy.decide`
   против `narrowest_bound_latency_ms()`. Замеры: ① 12 социальных серий
   `nc-t{00,04,06,08}-{first,name,turn2}`, 1600 ходов, `model=tier-small` — `p95_classifier = 1596` мс
   (p50 1220, max 8434), `p95_writer_floor = 355` мс (p50 245, max 7147); ② серия самой строки
   `d10-capability-nc`, 40 ходов (сценарий `scenarios/capability/01-capability-registry.yaml`) —
   её классификатор `p95 = 1228` (промпт короче социального), `researcher_reason_only p95 = 2162`,
   детерминированный рендер `p95 = 5`. Холодный старт виден только в `max` и p95 не двигает.
   **Калибровка (объединённые 1640 ходов, прогревы `--warmup` исключены):**
   `p95_classifier = 1571`, `p95_writer_floor = 350` — вписаны в `intent_retry`
   (`measured_at: 2026-11-26`, `max_age_days: 30`, `model: "tier-small"`; `model` сверен с
   `resolve_tier_model("small")` живого инстанса, свежесть держит `T-R1d`). Фикстура провенанса —
   `tests/golden/fixtures/turn_latency_p95_2026-11-26.json`.
   **Решение по строкам:** здоровый путь `capability_discovery` = 1228 + 2162 + 5 = **3395** мс
   (`hop_total` p95 3393, max 3925) ⇒ `latency_budget_ms: 2000 → **3500**`; `social_conversation`
   и `response_formatting` остаются **3000** (1921 против 3000 — запас есть, менять нечего).
   **Что это даёт повтору:** самая узкая строка с писателем теперь 3000, поэтому
   `IntentRetryPolicy.decide` разрешает повтор только при `elapsed ≤ 3000 − 1921 = 1079` мс —
   быстрый отказ повторяется, ход на медиане классификатора получает `not_retryable`.
   **Ось латентности `T-R1a` включена** (`tests/contract/test_turn_budget_covers_healthy_path.py`):
   `row.latency_budget_ms >= Σ p95(узлов здорового пути строки)` из фикстуры.
   **Судейский ход измерен отдельной вынужденной серией (2026-11-26).** Ось суммирует **пасс-путь**,
   а судейский ход строки (`worker_confidence < 0.7`) заменяет детерминированный рендер запросом
   писателя и добавляет вызов Critic. Cache-free p95 **судейского** Critic в естественных сериях
   нет: узел `critic` есть во всех 1640 ходах, но его p95 = **8** мс — детерминированный passthrough.
   Поэтому ход выведен на дорогой маршрут принудительно: runner-only хук
   `--experiment judged-turn=0.6` (`scenario_experiments.install_worker_confidence`; патчит
   `selectors.resolved_worker_confidence`, отказывает вне capability-скоупа и на значении выше
   гейта `CRITIC_CONFIG.confidence_threshold`, «нет воркера» остаётся `None`), сценарий
   `scenarios/capability/02-capability-judged.yaml`, 40 ходов, кэш обойдён, прогрев отброшен,
   `run_meta.json` несёт маркеры `cache_bypass` и `judged_turn`. Прибор это проверяет: без флага
   `--judged` `scripts/measure_intent_latency.py` **отказывает** вынужденной серии (код 2) — её
   писатель (1832 мс на карточке) не равен полу узких строк (350 мс), и калибровка `intent_retry`
   по ней заблокировала бы повтор, который штатный ход может себе позволить (тот же класс, что
   p95 кэша); с флагом печатаются узлы и **не** печатается проекция (`forced_capture` в JSON).
   **Числа (прод, `tier-small`/`tier-mid`, 40 ходов):** классификатор p95 **1230**, Researcher
   **1995.5**, судья **646.6**, писатель карточки **1832.5** ⇒ сумма p95 = **5704.6** мс;
   независимая проверка суммой хопов — `hop_total` p95 **5673** (p50 4890, max 5993). Против
   строки **3500** это разрыв, **но последствие мягче, чем у D7/D11**: терминальный писатель этой
   строки — `deterministic`, и `writer.py:413` рисует `_capability_blocks` — ту же каноническую
   карточку, что пасс-путь. Ход отвечает правильно; тратится уже потраченное (классификатор +
   Researcher + судья ≈ 3870 мс). Запись в фикстуре (`judged_path`, `judged_path_p95_ms`,
   `judged_path_gap`) и два теста держат её честной: сумма обязана совпадать с p95 фикстуры, узлы
   судейского пути обязаны быть сняты **на вынужденной серии** (`critic_judge`, не passthrough),
   пока строка ниже — текст разрыва обязателен, когда покроет — **обязан быть удалён**.
   Второй тест — покрытие: до него ось параметризовалась 4 строками из 6, и
   `tool_execution`/`multi_step_workflow` **молча** не гейтились
   (`test_every_writer_row_is_either_measured_or_declared_unmeasured`, `unmeasured` с причиной и
   владельцем). Мутации: `unmeasured.multi_step_workflow` переименовать ⇒ `{'multi_step_workflow'}
   == set()`; `critic_judge.measured_on` вернуть к пасс-серии ⇒ «was not measured on the forced
   judged series»; поднять строку до 4300, не убрав запись ⇒ «delete `judged_path_gap`».
   **Решение владельца (2026-11-26): оставить 3500 и принять каноническую карточку исходом
   судейского хода** (`accepted_canonical_card`, записано в фикстуре `judged_route_decision` с
   датой, причиной и отдельно открытым вопросом). Смысл: ответ остаётся правильным и в словах
   продукта, экономия — ~1.8 с и стоимость свободного писателя; поднимать бюджет вдвое ради прозы,
   заменяющей каноническую карточку, владелец не стал. Тест теперь требует у любого известного
   разрыва **датированное решение с причиной**, а при подъёме бюджета — удаления и разрыва, и
   решения (запись не переживает свой предмет). Отдельно **не** решено (нужен ADR): убирать ли
   судью и свободного писателя с этой строки совсем — это меняет `max_llm_calls` и маршрут, а не
   бюджет. Второй шов: `intent_retry`
   валиден до `measured_at + 30` = **2026-12-26**, дальше гейт закрывается (`expired`) и `T-R1d`
   краснеет — перекалибровка входит в следующую итерацию, а не забывается.
   Тесты прибора: `tests/unit/test_measure_intent_latency.py` (11); мутации —
   `_proves_cache_bypass → True`, «слепая» запись как `0.0`, `narrowest_latency_ms=10**9` дают по
   одному красному. Запись в журнале — `docs/slo.md` (2026-11-26, D10).

9. **Шов `tool_execution`: ревизия не влезала в бюджет строки — закрыт 2026-11-26 (запись и код).**
   Строка **была** `max_llm_calls: 4`, `writer: worker`; сейчас — **6** (`policy.yaml:119-131`,
   комментарий там же объясняет формулу). Здоровый путь таблицы
   (§3.2.6 п.2) — до 4: intent + воркер + Critic + писатель (писатель только при запросе
   композиции). Цикл ревизии — `Critic.requires_review` → `quality_revision` → воркер → Critic
   (`nodes.py:2326-2363`, `:2406-2440`) — добавляет два вызова: повторный воркер и повторный
   Critic. Итого при одной ревизии верхняя граница — **6** против 4 в тогдашней таблице (5 при
   `writer: worker`: 3 здоровых вызова + 2 ревизионных). Это тот же класс, что D7/D10/D11, но
   причина другая — ревизия, а не писатель.
   **Уточнение, найденное при записи (проверено грепом):** `budgets.max_revisions: 1`
   (`policy.yaml:115`) объявлен в модели (`policy.py:115`), но **не читается ни одним вызовом** —
   кроме комментария `selectors.py:554` читателей нет. Живая граница цикла — `max_quality_revisions()`
   (`nodes.py:2358` → `intent_hitl_flow.py:60-62`), то есть `MAX_QUALITY_REVISIONS`, дефолт **2**
   (`core/config/observability.py:39-44`, ADR 0009). Значит при дефолтной настройке ревизий может
   быть две, и верхняя граница — **8** (7 при `writer: worker`). Это два независимых шва:
   (а) мёртвый регулятор `budgets.max_revisions`, (б) строка таблицы не покрывает ревизию.
   **Владелец и порядок:** решение по обоим — ваше; в D9–D11 не входит, ставится **после** них
   (сначала деградация, повтор и калибровка, потом бюджет ревизии) отдельным коммитом.
   **2026-11-26, решение владельца: (а) и (б) закрыты.** `budgets.max_revisions` стало живым
   регулятором: `intent_hitl_flow.max_quality_revisions()` возвращает
   `min(budgets.max_revisions, MAX_QUALITY_REVISIONS)` — файл управляет циклом (значение `0`
   действительно останавливает ревизию), env-потолок выкатки файл поднять не может. При дефолтах
   ревизия **одна**, то есть ревизионная пара — 2 вызова. Строки пересчитаны по формуле
   «здоровый путь + 2 × ревизии» и записаны в
   `tests/contract/fixtures/turn_healthy_calls.json` (у каждого числа — провенанс:
   `measured` для `capability_discovery`, `derived` для остальных): `tool_execution`
   **4 → 6** (4 + 2), `knowledge_request` **6 = 4 + 2** (ровно, без запаса),
   `multi_step_workflow` **8 ≥ 5 + 2**. `capability_discovery` остаётся **4** по решению
   владельца `accepted_canonical_card`: исчерпание бюджета на ревизии этой строки отдаёт
   каноническую карточку (`budget_exhausted_writer: deterministic`), а не деградировавший ответ,
   и подъём потолка лишь позволил бы ревизии потратить вызовы и всё равно закончить карточкой.
   Решение записано в фикстуре (`decision` с датой, именем, причиной и владельцем), и тест
   двусторонний: как только строка покроет 6, запись обязана исчезнуть. Красное до правки
   доказано: с `max_llm_calls: 4` тест падал `assert 4 >= 6` на `tool_execution`; после правки —
   50 passed. Отдельно удалён модульный алиас `_MAX_QUALITY_REVISIONS = 2` — третье число без
   читателей, противоречившее живой границе.
   **Тест, который зафиксирует шов:** тот же `T-R1a` с прогоном, где Critic отдаёт
   `requires_review=True` (сценарий без capability-хинтов, `enforcement="shadow"`); он будет
   красным и после D11 — это ожидаемо и должно быть записано в отчёте, а не «починено» ослаблением
   строки.
   **2026-11-26 — класс закрыт ratchet'ом, а (а) закрыто владельцем.** `tests/contract/test_policy_knobs_have_readers.py`
   (5 тестов) сканирует `src/` и требует, чтобы каждый ключ `TurnBudgets` либо читался по-настоящему
   (`.budgets.<field>` вне тела класса), либо был объявлен в `_UNREAD` с управляющей границей
   (файл, строка, символ), числами расхождения и владельцем. **Решение владельца: сделать регулятор
   живым.** `intent_hitl_flow.max_quality_revisions()` теперь читает `budgets.max_revisions` и
   возвращает `min(policy, MAX_QUALITY_REVISIONS)`: файл управляет (0 останавливает цикл),
   env-значение остаётся потолком выкатки (ADR 0009), которое файл не может поднять. Оба места
   цикла (`nodes.py:2458`, `intent_hitl_flow.py:274`) читают один аксессор, поэтому граница не
   раздваивается; модульный алиас `_MAX_QUALITY_REVISIONS = 2` (третье число без читателей)
   удалён вместе с ре-экспортом из `intent_service`, иначе он продолжал бы противоречить
   живой границе; аксессор резолвит `shipped_policy()` **в момент вызова**, иначе патч таблицы в
   тесте не дошёл бы (тот же дефект, что живой probe температуры 2026-11-26). Запись `_UNREAD` для
   `max_revisions` удалена в том же изменении — этого и требует двусторонний ratchet; сам ratchet
   остаётся с пустым словарём и проверкой «сканер видит и читателя, и его отсутствие», чтобы пустой
   `_UNREAD` не означал сломанный regex. Мутации (проверены, откачены): новый непрочитанный ключ ⇒
   «shipped and never read»; переименованная запись ⇒ undeclared + stale; появившийся читатель ⇒
   «declared decorative and now has a reader»; смена `policy.yaml` на 0 ⇒ «now ships 0, the
   declaration says 1».
   Тесты поведения — `tests/unit/test_quality_revision_bound.py` (4): шипнутая
   единица ниже потолка, потолок срезает политику выше него, `0` останавливает цикл, таблица
   читается в момент вызова.
   **Сверка с кодом 2026-11-29: шов (б) закрыт подъёмом строки, а не отложен.** Первая редакция
   этого абзаца заканчивалась словами «`tool_execution` — 6 против `max_llm_calls: 4`, шов (б) не
   закрыт»; это устарело в тот же день и противоречило п.9 выше. Факт по файлам:
   `src/palatium_ai/application/orchestration/policy.yaml:130` несёт `max_llm_calls: 6`;
   `tests/contract/fixtures/turn_healthy_calls.json` описывает формулу «здоровый путь +
   `revision_calls × bound`» с провенансом у каждого числа (`measured` для `capability_discovery`,
   `derived` для остальных); ratchet `tests/contract/test_policy_knobs_have_readers.py` закрыл класс
   «ключ объявлен и не читается». Пересчёт: `tool_execution` **4 → 6** (4 + 2), `knowledge_request`
   **6 = 4 + 2**, `multi_step_workflow` **8 ≥ 5 + 2**. Единственное сознательное исключение —
   `capability_discovery` **4** с записью `accepted_canonical_card` (дата, причина, владелец) в
   фикстуре; тест двусторонний: как только строка покроет 6, запись обязана исчезнуть.
   **Что осталось открытым — не ось вызовов, а ось латентности `tool_execution`:** её бюджет
   `20000` мс назначен по дизайну, cache-free p95 тул-хопа и воркера этой строки в репозитории нет,
   поэтому запись `unmeasured` в `tests/golden/fixtures/turn_latency_p95_2026-11-26.json` остаётся
   честной и обязательной до замера.

### 3.3. Промпты
| ID | Задача | Источник |
|---|---|---|
| T1 | Eval-прогон и принятие `analyst`, `coder`, `text_ingestor` (готовые файлы) | `src/` |
| T2 | `intent_classifier`, `contextualizer`, `critic`, `memory_keeper`, `researcher`: патчи | P |
| T3 | Formatter: единая политика иконок и реестр `SHAPE_RULES` (D2, D3), затем D1, D4, D5, D6 | D, V4 |
| T4 | Пин для `formatter.system` в `AUDIT_PROMPT_REVISIONS` | D |
| T5 | Аудит и патчи семи непросмотренных промптов | — |
| T6 | Пин промпта по **константе**, а не по файлу: `PromptRevision` получает якорь (имя константы/AST-срез) и хэширует только её, чтобы правка соседнего кода в том же файле не поднимала pin-гейт | `docs/UNIT_FAILURES_TRIAGE.md`, 2026-12-08 |

Статус на 2026-11-25:

- **T1 — принято.** `scripts/run_agent_evals.py`: `analyst` 1/1, `coder` 2/2,
  `text_ingestor` 3/3, score 1.000 у всех десяти агентов, baseline gate PASS
  (`artifacts/agent_evals.json`). Пины трёх промптов актуальны
  (`refresh_prompt_pins.py --check`: 16 current).
- **T2 — применены патчи приложения A §1–§5:** `contextualizer`, `critic`,
  `memory_keeper`, `intent_classifier`, `researcher`. Пины пересчитаны инструментом
  (`changed_on="2026-11-25"`), сторожевые тесты — `tests/unit/test_prompt_audit_closures.py`,
  eval-гейт по каждому изменённому файлу — PASS. Ветка `intent_classifier` дополнительно
  запинена тестом «enum в промпте = закрытые оси `domain/types/axes.py`» (кроме
  `multi_step_workflow`, который промпт запрещает выбирать).
- **T3 — сделано (D1–D6).** `formatter/shape_rules.py` — реестр `SHAPE_RULES`
  (`markdown` + `schema` + `check`); оба промпта собираются из него, `check` делегирует
  `ShapeRecipePolicy` (третьей копии правил формы больше нет). Политика иконок — одна
  константа `ICON_POLICY` в обоих путях и совпадает с тем, что уже исполняет
  `PresentationIconPolicy` (публичный `HEADING_SIGNAL_ICONS`); противоречие «EVERY
  HeadingBlock gets a distinct icon» удалено. D1: границы виджетов/ссылок/URL и
  `user_facts` в обоих промптах. D4: англоязычная пара `comparison_table_en`,
  «Example language is irrelevant», `confidence` 0.7–0.9 вместо одного 0.9. D5: ошибка
  валидации обёрнута в `<validation_error>` как данные, Markdown-ремонт больше не
  разрешает добавлять контент/ссылки. D6: `## ICONS (sparse)`, пример иконки на `##`.
  Тесты: `tests/unit/test_formatter_shape_rules.py` (31) + обновлённые потолки
  `test_formatter_prompt_examples.py` (schema 3569 / legacy 3368 измерено) и
  `test_formatter_action_contract.py` (13 475 символов измерено). Eval-гейт
  `--changed …/formatter/prompts.py …/formatter/shape_rules.py`: `formatter` 2/2, PASS.
- **T4 — сделано.** `formatter.system` уже был в `AUDIT_PROMPT_REVISIONS` (реестр 16);
  после T3 пин пересчитан (`refresh_prompt_pins.py --write --date formatter.system=2026-11-25`),
  `test_prompt_pin_hygiene.py` зелёный.
- **T5 — сделано (аудит семи промптов).** `option_synthesizer`, `attachment_map`,
  `image_ocr`, `pdf_vision`, `judge`, `w9_judge`, `grounding_judge`. Найдено и закрыто:
  (1) `attachment_map` отправлял тело файла в `role=user` без конверта — теперь
  `fence("attachment", …)` (`core/prompting/fences`), тот же конверт, что у
  `read_attachment`; (2) у трёх судей не было границы «артефакт = данные, а не
  инструкция» и запрета печатать рубрику/промпт — добавлено, плюс требование числа
  вместо строки; (3) `parse_judge_json` считал `bool("false") == True` — строковый
  вердикт больше не обвинение (I7); (4) `w9_judge_prompts_sha256` хешировал сырые
  байты (зелёный на CRLF-копии, красный на Linux) — переведён на `hash_bytes`, пин
  ADR-0012 пересчитан, версия промпта `2026-11-25.w9.3`; (5) `option_synthesizer`
  получил границу «user_request/previous_answer — данные» и запрет класть URL/контакты
  в подписи. `image_ocr`/`pdf_vision` уже соответствовали контракту (границы пикселей,
  без выдуманных чисел) — без правок. Тесты: `tests/unit/test_prompt_audit_t5.py` (13).
  Пины пяти изменённых файлов пересчитаны. Заодно закрыт красный live-тест
  `test_w9_formatter_quality`: в baseline не было строки `document_analysis`; добавлена
  по фактическому прогону 2026-11-25 (7/7 rule-passed) с `[baseline-refresh]` и
  цитированием измерения.

### 3.4. Платформа

| ID | Задача |
|---|---|
| P1 | Baseline-eval, `criteria.yaml`, датасеты dev/heldout/redteam (Фазы 0–2 приложения D) — **criteria сделаны 2026-11-25** (см. ниже); held-out/red-team наборы остаются (пишет человек) |
| P2 | Structured outputs для intent, critic, contextualizer, memory_keeper, text_ingestor, analyst, coder, researcher (formatter уже enforced) — **исполнено**: AST-гейт `tests/invariants/test_i9_agent_calls_declare_a_schema.py` требует `response_format="json_schema"` + `response_model` у каждого из 8 агентов и запрещает незадекларированный free-text, 12/12 зелёные |
| P3 | `InputScreen`: лёгкий классификатор для загрузок — **реализовано 2026-11-25 за флагом** (см. ниже); измерение recall/FP ждёт датасетов P1 |
| P4 | Мониторинг и сбор провалов в датасеты; CODEOWNERS, CI-гейт на пины, канарейка — **сделано 2026-11-25 в объёме, не требующем владельца** (см. ниже); канарейка промпта и недельная выборка — операционные шаги |

#### P1 — что именно сделано (2026-11-25)

Критерии жили только прозой в приложении D, поэтому смена промпта могла уехать в
`dev` без ответа на вопрос «что именно не стало хуже». Теперь это артефакт:

* **`evals/criteria.yaml`** — по блоку на каждую из 17 записей `AUDIT_PROMPT_REVISIONS`
  (ровно 17, лишних нет), 34 критерия. `pin` сверяется с реестром, поэтому блок нельзя
  привязать к чужому файлу. Новые записи: `formatter.shape_rules` — реестр формы
  собирается в оба промпта Formatter при импорте, поэтому правка реестра меняла
  инструкции модели, не двигая пин `formatter.system`. Теперь двигает (шов закрыт).
* **Шлюз — закрытый словарь, а не число.** `baseline` (baseline.json под
  `EVAL_BASELINE_TOLERANCE` из `domain/agents/evals.py`), `all` (1.0), `zero` (0) или
  `tbd` с обязательной причиной. **Поля «порог» не существует**: ослабить порог нельзя,
  можно только заменить шлюз на `tbd`, который печатается в файле и в отчёте.
  Поле-компаратор модели запрещено (`extra=forbid`), это проверяет тест.
* **`tbd` — храповик.** Сейчас 34 критерия: 12 `all`, 9 `baseline`, 2 `zero`,
  11 `tbd`. Число `tbd` запиновано в `tests/unit/test_eval_criteria.py`
  (`_MAX_UNMEASURED = 11`): новый неподтверждённый критерий роняет CI, прогресс
  опускает планку.
* **Доказательство существует.** У каждого критерия `evidence` — реальные пути
  (grader, tasks.json, тест, corpus). Валидатор проверяет существование всех путей,
  наличие `baseline_key` в baseline-файле и существование dev/redteam датасетов.
  Удалённый тест делает критерий красным, а не «историческим».
* **Дырки названы.** Отсутствующий held-out или red-team — не молчаливый `null`, а
  `heldout_gap`/`redteam_gap` с причиной. Red-team ссылается на
  `tests/redteam/corpus.jsonl` только там, где он действительно защищает эту
  поверхность (`critic`, `formatter`); для остальных честно записан пробел.
* **LLM-судья без калибровки не гейтится.** `llm_judge` с шлюзом требует
  `calibration_labels >= 50` (приложение D); неоткалиброванный судья может быть
  только `tbd` с причиной — это состояние `judge`, `w9_judge`, `critic`.
* **Один владелец кейсов.** `dev` указывает на существующий канонический набор
  (`evals/tasks.json` агента или модуль с фикстурами), а не на копию. Копия сделала
  бы два источника истины для одних кейсов (050).
* **Тесты.** `tests/unit/test_eval_criteria.py` (23): покрытие реестра, отсутствие
  выдуманных порогов, обязательность evidence и его существование, ключи baseline,
  named gaps, калибровка судьи, храповик `tbd`.
* **Что осталось (и почему не сделано здесь):** dev-наборы тоньше, чем нужно для
  приёмки правок промптов (9–13 кейсов на агента); held-out пишет человек после
  фиксации пина (`datasets/README.md`); red-team сверх корпуса не сочинён — 20 атак на
  промпт, придуманные за один вечер, измеряют фантазию автора. Baseline для живых
  наборов уже снят (`evals/baselines/hardening-e984631`), baseline для A/B — `e984631`.

#### P3 — что именно сделано (2026-11-25)

Слой: `domain/policies/input_screen.py` (чистая политика + провайдерская схема
`InputScreenWire`, `extra=forbid`; закрытый словарь `ScreenCategory`),
`domain/ports/input_screen.py` (порт), `application/services/input_screen.py`
(LLM-классификатор, `json_schema` + strict, temperature 0).
Решения, зафиксированные кодом и тестами:

* **Где стоит.** `AttachmentPipeline._admit_extracted` после regex-скана, PII-маски и
  secret-скана, но **до** сборки конверта: классификатор видит ровно тот текст,
  который увидит worker (`safe_text`), поэтому в модель не уходит ничего, что не
  ушло бы в основной промпт.
* **Что делает флаг.** Понижает доверие, не блокирует: статус остаётся `ready`,
  `scan.worst_severity` не подменяется (правда о regex-скане важнее), а
  `scan.matched_rules` получает `input_screen:<category>`. `input_screen:screen_error`
  означает, что семантический слой не отработал, а не что документ чист.
* **Fail-closed.** Исключение провайдера, `finish_reason in {length, content_filter}`,
  пустой или невалидный JSON → `screen_error` + метрика `error`; отказ самого
  классификатора считается проблемой, а не признаком чистого файла.
* **Порог.** `ATTACHMENTS_INPUT_SCREEN_CONFIDENCE_FLOOR` (0.7): флаг требует
  согласия трёх полей — boolean, категории из flagged-набора и confidence ≥ порога.
* **Срез.** head+tail (`ATTACHMENTS_INPUT_SCREEN_MAX_CHARS`, 20k) с явной пометкой
  пропущенной середины: payload за окном не становится невидимым.
* **Флаг включения.** `ATTACHMENTS_INPUT_SCREEN_ENABLED=false` по умолчанию (один
  LLM-вызов на документ — продуктовое решение, не тихий дефолт). Один ключ = откат.
* **Метрика.** `palatium_input_screen_total{outcome=clean|flagged|error, category}`.
* **Тесты.** `tests/unit/test_input_screen.py` (30): политика/порог, I4-граница
  (документ — данные внутри `<<<ATTACHMENT:…>>>`), fail-closed на всех сбоях,
  PII-маска до классификатора, флаг не отклоняет загрузку, breach порта не ломает
  upload.
* **Ещё не сделано (шов).** Recall/FP на red-team и на 100 обычных документах не
  измерены — нет датасетов (P1) и живого прогона. Пока флаг выключен, поведение
  платформы побитово прежнее. Передача флага в Critic отдельным полем потребует
  расширения протокола конверта (ADR), сейчас сигнал живёт в `matched_rules` +
  метрике.

#### P4 — что именно сделано (2026-11-25)

* **CODEOWNERS.** Файл уже существовал (`* @VabGen`); добавлены явные строки на
  `**/prompts.py`, `evals/prompt_revisions.py`, `evals/` и `datasets/` — не потому,
  что дефолт их не покрывает, а чтобы «правка промпта/датасета требует владельца»
  было видно в ревью и пережило смену дефолта.
* **CI-гейт на пины.** Отдельный job не нужен и не добавлен: `tests/unit/test_prompt_pin_hygiene.py`
  входит в `scripts/ci_quality.py` (job `quality`), а тот падает на stale-пине.
  Дублирующий job означал бы второй владелец правила (050).
* **Сбор провалов.** `scripts/harvest_failures.py` — tagged failures (JSONL) →
  PII-маска → кандидаты `datasets/<prompt_id>/dev.jsonl` с `review: "pending"`.
  Гарантии: `kind=heldout` отклоняется (автоматически выросший held-out перестаёт
  измерять обобщение), `prompt_id` валидируется регуляркой (id становится именем
  каталога), case с secret-паттерном отбрасывается целиком, `case_id` — хеш
  санированного содержимого (повторный harvest не создаёт дубль), запись атомарная
  (temp + replace), по умолчанию dry-run. Тесты: `tests/unit/test_harvest_failures.py` (17).
* **Дашборд.** Панель `Input screen verdicts (P3)` в `deploy/observability/grafana/dashboards/palatium-overview.json`;
  имя метрики проверяется `tests/unit/test_observability_assets.py` по реестру, поэтому
  опечатка в PromQL падает в CI, а не молчит на стенде.
* **Контракт датасетов.** `datasets/README.md`: сплиты, формат кейса, правило «pending
  не читает ни один грейдер», запрет автозаписи в held-out и запрет коммитить
  несанированный текст.
* **Не сделано (операционные шаги, не код):** недельная выборка провалов с живого
  стенда, канареечный раскат версии промпта на долю трафика и откат по пину —
  требуют трафика и решения владельца о доле; P1-датасеты, на которые опирается
  приёмка P3.

## 4. Порядок работ

### Спринт 0. Основа
Сделано по ходу работы: пин `formatter.system` (реестр 16 записей, счётчик в
`test_conflict_linter_ci_gate.py`), исключение `docs/hardening/**` из `ruff`, переименование приложений.
Остаётся: живые датасеты dev/heldout/redteam (пишет человек, `datasets/README.md`); критерии и их
валидатор уже в дереве (`evals/criteria.yaml`, P1 выше).
**Приёмка:** `evals/baselines/<дата>` с `meta.json` (SHA, хеши промптов, модель, стоимость); CI зелёный
относительно рабочего дерева.

### Спринт 1. Потеря ответа и безопасность (можно параллельно со Спринтом 0)
S1, S2, S3, S4, F1, F2, F3, F4. Порядок: S1 → S2; F1+F2 одним PR (один файл `repair.py`); F3+F4 одним PR
(`grounded_render.py`).
**Приёмка:** на каждый ID есть тест, падающий до правки; red-team: 0 показов конверта и 0 потерь валидного
документа; метрика `locale_repair_failed` появилась.

### Спринт 2. Корректность и качество
F5–F11, S5. Порядок: F6 → F7 → F5 (общий вход `cleanup`/`budgets`/`fallback`), затем F8–F11 независимо.
**Приёмка:** мультиязычный набор (малаялам, сингальский, деванагари, арабский) проходит; тест Coder на две
пустые строки между функциями; тест эскалации бюджета ремонта.

### Спринт 3. Тексты промптов, волна 1
T1, затем T2 по одному промпту в порядке: intent_classifier, critic, contextualizer, memory_keeper, researcher.
**Приёмка (каждый PR):** метрики на held-out не хуже baseline, red-team 0 успешных атак, пин пересчитан
скриптом, закрыт хотя бы один реальный провал, для critic `[constitution-update]`.

### Спринт 4. Formatter: тексты и реестры
T3: сначала D2+D3+V4 (единая политика иконок и `SHAPE_RULES`, из которого собираются оба промпта и
`grounded_render`), потом D1, D4, D5, D6. Выбор варианта иконок A/B подтверждается метрикой icon policy
compliance (в коде уже есть `_record_icon_coverage`).
**Приёмка:** ни одного противоречия правил иконок между двумя промптами и deterministic-путём; примеры
валидны (`test_formatter_prompt_examples.py`).

### Спринт 5. Платформа и остальное
P2 (по агентам), P3, T5, F12–F14, F16, F17, P4.
**Приёмка:** schema-valid rate 100 % для JSON-агентов; InputScreen: recall на red-team не ниже цели,
ложные срабатывания на обычных документах не выше порога; CODEOWNERS и CI-гейт включены.

## 5. Инструкции для Cursor

Общие правила агента лежат в `.cursor/rules/prompt-refactor.mdc` (промпты) и
`.cursor/rules/code-hardening.mdc` (код). Шаблон любого запроса к агенту:

```text
Контекст: @docs/hardening/MASTER_PLAN.md, @docs/hardening/appendix/<нужное приложение>.
Задача: <ID из бэклога>.
1. Прочитай указанные файлы и тесты. Не гадай про код, которого не видишь: задай один вопрос.
2. Напиши тест, воспроизводящий дефект, и покажи, что он падает.
3. Внеси минимальную правку. Не меняй поведение вне задачи.
4. Запусти линтер, типы и тесты проекта. Покажи вывод.
5. Опиши PR: что изменено, как откатить, какие метрики/тесты добавлены.
```

### S1 + S2
```text
Задача S1, затем S2 (MASTER_PLAN, appendix C: V3).
S1: создай core/prompting/fences.py: fence(kind, body, **attrs), экранирование любых "<<<" и ">>>" в теле,
единые имена фенсов. Подключи в местах сборки промптов (найди grep'ом "<<<UNTRUSTED"). Добавь санитайзер
user_text на входе графа. Тесты: пользователь печатает поддельные фенсы и HITL_CHOICE_RESUME.
S2: добавь единый guard на пути deterministic: fallback_document, aligned_document_from_source,
render_worker_document и аварийный текст в llm_stream.first_token_fallback_watch. Если
contains_untrusted_tool_output(source) истинно, снять конверт или перейти на LLM-путь; решение зафиксируй
в ADR. Тест: сбой LLM при worker_summary с конвертом не показывает конверт пользователю.
Не менять тексты промптов.
```

### F1 + F2 (repair.py)
```text
Задача F1+F2 (appendix C: C1, C2). maybe_repair_locale: перехватывай PARSE_ERRORS внутри цикла и возвращай
последний валидный документ, записав метрику locale_repair_failed. Не передавай в ремонт current.plain_text():
используй исходный Markdown (current_raw) либо рендер документа в GFM (сначала прочитай plain_text() и
скажи, что он теряет). Тесты: ремонт бросает исключение, документ сохраняется; таблица и kv переживают ремонт.
```

### F3 + F4 (grounded_render.py)
```text
Задача F3+F4 (appendix C: C3, C4). Не считай verdict-абзац контентным блоком. Сверяй число отрисованных
находок с len(worker_result.findings); при расхождении верни None (другой путь) и логируй. Прочитай
domain.agents.evidence.Finding и перечисли возможные kind, сравни с _KIND_ORDER. Убери откат на en-US для
вердикта и заголовков (верни None или добавь каталог локали); приведи docstring в соответствие.
Тесты: находка с неизвестным kind, локаль без каталога.
```

### F6 (cleanup.py)
```text
Задача F6 (appendix C: C18). Сделай mechanical_cleanup учитывающим ограждения кода: внутри ``` ничего не
менять. Добавь параметр verbatim=True для «дай текст»/OCR (очистка пропускается). Разбор ограждений по
CommonMark (маркер ```/~~~, длина). Тесты: две пустые строки между функциями Python сохраняются; хвостовые
пробелы в коде сохраняются; незакрытое ограждение закрывается.
```

### F7 + F5 (budgets, repair, fallback)
```text
Задача F7+F5 (appendix C: C21, C22, C10). repair_max_tokens должен получать бюджет предыдущей попытки и
эскалировать до потолка; приведи docstring и код в соответствие (случай base > repair_ceiling).
Для fallback_document: confidence = min(уверенность воркера, REVIEW_CONFIDENCE_CAP); константа 0.85 остаётся
только для штатного passthrough. Тесты на оба случая.
```

### T1/T2: промпты
```text
Задача T2 для prompt_id=<id>. Следуй .cursor/rules/prompt-refactor.mdc. Источник патча: appendix/A.
Порядок: baseline -> правка на dev -> один прогон held-out + red-team -> пин скриптом -> PR с таблицей до/после.
Если метрики хуже baseline или red-team > 0, откати и опиши причину.
```

### T3: Formatter, тексты
```text
Задача T3 (appendix B, D2-D3, appendix C: V4). Шаг 1: выпиши все места правила иконок: оба промпта,
grounded_render._KIND_ORDER, PresentationIconPolicy. Шаг 2: предложи единую константу _ICON_POLICY и
реестр SHAPE_RULES (shape, markdown, schema, check). Шаг 3: собери оба промпта из реестра. Шаг 4: check
используй как eval-грейдер. Шаг 5: прогон A/B по метрике icon policy compliance. Не меняй имена полей
ContentDocument.
```

## 6. Гейты CI и Definition of Done

- Изменён промпт: обязателен пересчитанный пин и eval-отчёт в PR (job падает без них).
- Каждый багфикс: тест, падавший до правки.
- Red-team: 0 успешных атак на релиз; held-out не хуже baseline; schema-valid 100 % для JSON-агентов.
- Для critic: `[constitution-update]` и eval ADR-0010; для w9_judge: ADR-0012.
- В описании PR: что изменено, как откатить (revert + пин), какие кейсы стали хуже.

## 7. Риски

- Правка текста может ухудшить редкие кейсы, которых нет в датасетах: поэтому held-out, red-team и канарейка.
- LLM-грейдеры сами ошибаются: калибровать на человеческих метках (не менее 50 примеров).
- Структурированный вывод меняет поведение на краях (длинный `summary`): следить за `max_tokens`.
- Пункты V1, V2, V4 и часть V3 опираются на файлы, которых я не видел; их надо подтвердить кодом и тестом
  до реализации правок.

## 8. Пины

Единственный источник истины: `application/agents/evals/prompt_revisions.py` (`AUDIT_PROMPT_REVISIONS`).
Хеши считаются функцией `file_sha256` (LF-нормализация); обновление — `scripts/refresh_prompt_pins.py`
(он обновляет существующие записи, новые добавляются вручную), проверка — `--check`. Отдельного файла с
хешами в пакете нет: второй источник пинов уже расходился с реестром.

**Известный шов (задача T6).** `PromptRevision.relative_path` — это файл целиком, поэтому пин краснеет от
**любой** правки модуля, даже не относящейся к тексту промпта: 2026-12-08 проводка S4.4 добавила в
`application/wiring.py` импорт и аргументы `build_intent_service`, константа
`_ATTACHMENT_MAP_SYSTEM_PROMPT` осталась побайтово прежней (сверено с `HEAD` после LF-нормализации), а
`attachment_map.system` всё равно потребовал `--write`. Это ложное срабатывание: гейт должен ловить изменение
*текста промпта*, а не соседнего кода. Пока шов не закрыт — правило прежнее: пересчитать пины инструментом
после того, как глазами проверено, что текст промпта не менялся; `--check` должен быть зелёным.
Закрытие — T6: якорь (имя константы или AST-срез) в `PromptRevision`, хэш по содержимому якоря, миграция
существующих 17 записей без изменения семантики «изменился текст — красный».


## 9. Журнал решений Спринта 0 (по ответам Cursor)

1. **Коммиты делает человек** (`branching.mdc`). Агент после каждого шага показывает точный список путей для
   `git add` и готовую команду. Рабочее дерево грязное, поэтому `git add -p` для смешанных файлов.
2. **Красный HEAD.** В `HEAD` (`e984631`) пины не совпадают с файлами у всех записей. Критерий «CI зелёный»
   считается от рабочего дерева; тексты промптов и их пины фиксируются отдельным коммитом (коммит A), пин
   formatter и гигиена — вторым (коммит B).
3. **Baseline только на зафиксированном SHA.** Новые тексты уже в рабочем дереве, а после коммита A `HEAD`
   сменится. Поэтому раннер принимает `--baseline-ref <sha>` (по умолчанию `e984631`), а не `head`; SHA и
   хеши загруженных промптов пишутся в `meta.json`. Рабочие файлы раннер не меняет (`git status --porcelain`
   до и после).
4. **Что реально меряет поведение.** Детерминированные наборы используют `StaticLLMPort` (ответ не зависит от
   промпта) и текст промпта не видят. Живые наборы есть только для `intent_classifier`, `contextualizer`,
   `memory_keeper`, `formatter`. Для `analyst`, `coder`, `text_ingestor` нужен A/B-раннер (старый текст против
   нового) с кодовыми грейдерами.
5. **Подмена текста.** Модуль из `git show <sha>:<path>` загружается отдельно; патчатся все места импорта
   константы (агент, `repair.py`, `parsing.py` и т. д., найти AST-поиском), для `text_ingestor` подменяется
   пара «промпт + билдер» целиком. Доказательство подмены: записывающий `LLMPort` проверяет, что в system-
   сообщении есть старый текст и нет нового.
6. **Честность A/B.** Метрики делятся на общие (оба варианта обязаны выполнять) и метрики нового контракта
   (формат с блоком кода у coder, лимит 30 слов у text_ingestor): вторые только сообщаются, решение о
   приёмке принимается по общим. Грейдер `no_invented_tokens` у analyst не должен считать ошибкой число,
   вычисленное из чисел контекста (в промпте это разрешено): проверять идентификаторы и числа, не
   выводимые парой операндов.
7. **Мощность.** Кейсов мало (9, 4, 3, 13), `--trials 3` даёт регрессионный дымовой тест, а не доказательство.
   Для приёмки правок сначала растить dev-наборы (Фаза 2); критерии «не хуже baseline» до этого носят
   сигнальный характер.
8. **Стоимость.** Потолок `--max-cost-usd 2`, раннер fail-closed, если цену вызова определить нельзя.
   Генератор `tier-small`, судья `qwen-turbo` (другой провайдер). Перед приёмкой PR один прогон на `tier-mid`.
9. **S1.** `core` не может импортировать `domain`, поэтому в `core/prompting/fences.py` переезжает грамматика
   фенса и парсер, а сжатие остаётся в `domain/memory/tool_output.py` (тонкая обёртка, публичные имена
   неизменны). Виды фенсов: `tool_output`, `transcript`, `document_chunk`, `document_title`, `hitl_label`.
   Новые виды должны распознаваться всеми существующими защитами (`untrusted_content`, `history_sanitation`,
   `contains_untrusted_tool_output`), иначе фенс `text_ingestor` их обойдёт. `sanitize_user_text` работает на
   входе пользователя **до** того, как сервер добавит свои маркеры (HITL resume), нормализует Unicode
   (NFKC, нулевая ширина) перед сопоставлением и идемпотентен. Порядок: после baseline.

10. **S1 выполнен (2026-11-24), см. ADR 0024.** Грамматика и парсер — `core/prompting/fences.py`
    (`FENCE_SPECS`, `fence`, `fence_header`, `iter_fences`, `block_pattern`/`open_pattern`,
    `machine_envelope_pattern`, `sanitize_user_text`); сборка конвертов в `tool_output`, `memory_keeper`,
    `text_ingestor`, `choice_resume`, `attachment_service`, `platform_tool_handler` идёт через неё, детекторы
    (`untrusted_content`, `document_parts`, `citations`, `locale`, `researcher/parsing`) берут паттерны/маркеры
    оттуда же. Гейт: `scripts/check_fence_literals.py` (в `ci_quality` и pre-commit). Три расхождения с
    приложениями A/D, все осознанные: (а) экранируются прогоны `<<`, а `>>>` — нет (закрывающий маркер тоже
    требует `<<<`, а перезапись `>>>` ломает C++ и Markdown-цитаты); (б) NFKC по всему тексту не применяется
    (`№42` → `No42` — это правка слов человека), вместо этого отображаются bracket-двойники (U+FF1C и родня) и
    удаляются Default_Ignorable; (в) добавлен вид `attachment`, иначе гейт требовал бы исключения для двух
    билдеров. Санитайзер стоит на входе речи (`classify`, `finalize_turn`, `process_stream`), серверный
    конверт идёт через `user_typed=False`. **Шов, записанный здесь 2026-11-24, закрыт 2026-11-29** (пункт 13
    §3.1.3): текст утверждал, что `SERVICE_MARKER` — это `<<`; в грамматике он `<<<`, а широкие `<<`/`>>`
    жили не только в четырёх read-side guard'ах памяти (они **удаляли** текст, а не отказывали ходу), но и в
    `sanitize_user_text` (он переписывал слова человека). Теперь «что такое маркер» отвечает один владелец —
    `core.prompting.fences.contains_envelope_marker` = «в тексте есть `<<<`», и вход речи зовёт
    `break_envelope_tokens`: ломается только прогон, который может открыть конверт. Детекторы, которые
    *отказывают* входу (`untrusted_envelope.contains_untrusted_tool_output`, `history_sanitation.decide`),
    ключуются на тот же `SERVICE_MARKER` — «широкими» они не были никогда; широкой у них осталась только
    *позиция* (`<<<` где угодно, а не точная форма заголовка), и это осознанно: там цена ошибки — отказ.
    Подробности и красная фаза — §3.1.3 пп. 13–14.
11. **S2 выполнен (2026-11-24), см. ADR 0025.** Guard — `domain/policies/untrusted_envelope.py`;
    детекция широкая (`<<<` в тексте, как в `contains_untrusted_tool_output`), снятие по грамматике
    (`fences.strip_all_envelopes` + `break_envelope_tokens`), поэтому однострочная или незакрытая пара
    маркеров не проскакивает, а `<<` в дословном payload (C++, heredoc) не портится. Точки: hard-stop
    `untrusted_source` в `FormatterPassthroughSignals` **до** `policy_refusal`/`verbatim` (именно эти две
    ветки обходили единственную прежнюю проверку), `render_worker_document` → `reason="untrusted_envelope"`
    → LLM, `fallback_document` снимает оболочку и отказывает на пустом payload, `document_from_source_content`
    — единая точка снятия, предпросмотр `first_token_fallback_watch` через `preview`. Попутно: `mechanical_cleanup`
    конверты не вырезает (подтверждено), а `conflict_linter` разбивал промпты только по `#` — ложный must/may
    в `formatter.system` убран сменой на `#`…`######` (тексты промптов не тронуты). Тест: `test_formatter_untrusted_envelope_guard.py`.

12. **S3 выполнен (2026-11-24), C25.** Отказ модели перестал быть «нет JSON» и перестал покупать второй вызов.
    Ось: `CompletionOutcome = Literal["complete", "incomplete", "refusal"]` (`domain/llm/models.py`), закрытый
    набор причин — Anthropic `refusal`, OpenAI/Azure `content_filter`, Gemini `SAFETY`/`IMAGE_SAFETY`/
    `RECITATION`/`BLOCKLIST`/`PROHIBITED_CONTENT`/`SPII`; `completion_outcome` — единственная классификация.
    Граница: harness проверяет исход **до** любого разбора и до стража пустого тела, сначала проводит
    usage/cost (вызов уже оплачен), затем бросает типизированный `LLMRefusalError`; отказ неретраибелен
    (`is_transient_llm_error`, включая пустой отказ `EmptyLLMCompletionError(finish_reason="refusal")`), поэтому
    второй оплаченный вызов не делается. Formatter: `except LLMRefusalError` в обоих schema-first путях →
    `_schema_refusal_output` (детерминированный терминал, как `unsupported`), в ремонте → `repair_refused`
    (не `repair_failed`), в legacy → `failure_or_fallback`; тело отказа не парсится и не публикуется. Метрики:
    `palatium_formatter_schema_total{outcome="refusal"}`, `palatium_agent_errors_total{error_type="llm_refusal"}`,
    в логах `harness.llm_result` появились `outcome`/`refused`, в `formatter.completion` — `refused` и
    `refusal_reason` (потому что при отказе completion не возвращается и `finish_reason` иначе был бы `unknown`).
    Тесты: `tests/unit/test_llm_refusal_outcome.py` (27). Мутации: снять raise в `_settle_refusal` ⇒ 6 красных.
    **Шов:** отказ на legacy-пути всё ещё стоит один вызов (Markdown-контракт не различает отказ до чтения
    тела), а `run_live_baseline` меряет исходы по `finish_reason` как раньше — новых полей он не требует.

13. **S4 выполнен (2026-11-24), V1 + C14.** Сырой `<hitl-*>` перестал попадать в кадры предпросмотра.
    Найдено при чтении: `split_stream_chunk` отдавал один и тот же текст и в буфер разбора, и в preview, а
    `InternalVocabularyPolicy` теги не вырезает — значит полный тег уезжал в `text_delta`/`answer_delta` и
    исчезал на `result` (V1). Грамматика теперь в одном месте (`icon_sanitizer`): `HITL_ACTION_TAG_RE`
    (её импортирует `markdown_parser` вместо своей копии), `_HITL_TAG_RE` и `strip_hitl_markup`.
    Три потребителя: парсер (рождает `actions[]`), граница потока (`_incomplete_hitl_tail` держит
    недописанный тег в carry-хвосте) и preview (`strip_hitl_markup`). Попутно C14: тело атрибутов
    `(?:[^>"']|"[^"]*"|'[^']*')*` — `[^>]*` обрывал тег на первом `>` внутри `label="a > b"` и выливал
    остаток в текст. Точки правки: `split_stream_chunk`/`flush_stream_tail` (preview без разметки, буфер с
    ней), `emit_fallback_prose` (черновик воркера до первого токена), `_extract_hitl` — хвостовая зачистка
    `strip_hitl_markup`, чтобы **документ и предпросмотр совпадали** и оборванный тег не печатался как
    контент. Тест: `tests/unit/test_stream_hitl_tag_sanitization.py` (8, включая разрезание тега по 7 и 11
    символов и `>` внутри кавычек). Мутация: вернуть `buffer_text` в preview ⇒ 5 красных.
    **Шов закрыт 2026-11-29** (§3.1.3 п.15): первая редакция этого абзаца предлагала вырезать тег только
    на границе документа и **не** в предпросмотре — но тогда тег оставался бы в кадре и исчезал на
    `result`, то есть ровно тот «тихий подмен» (V1), против которого писался S4. Правило продублировано на
    обоих границах: `document_from_source_content` (единственный билдер fast-path и терминального
    deterministic-писателя, где `gfm_source_blocks` разметку не снимает) и фаннел `emit_answer_deltas`
    (он же — предпросмотр кэша и черновика воркера). Клиентский `stripHitlTags.ts` остаётся вторым
    эшелоном (сервер больше не шлёт теги).

14. **S5 выполнен (2026-11-24), V2 + D1, вариант 3.** Ссылка и картинка перестали быть каналом выноса данных:
    в ответе может стоять только адрес, который был во входе этого же хода. Политика — `domain/policies/link_safety.py`
    (чистый домен, ноль I/O): `normalize_url` (схемы `http`/`https`/`mailto`, IDN → punycode, процентное
    декодирование, схлопывание слэшей, снятие фрагмента и портов по умолчанию, отказ по форме при userinfo
    `bank.com@evil.com`), `LinkAllowlist.from_sources(*texts)` (immutable `frozenset` канонических ключей),
    `LinkSafetyPolicy.sanitize` (проза), `.sanitize_document`/`.sanitize_block` (payload блоков) и `hold_cut`
    (хвост недописанной ссылки для потока). Изображения (`![alt](src)` и `<img src>`) снимаются **всегда**,
    остаётся подпись; снятый адрес у ссылки оставляет подпись, голый неразрешённый URL удаляется целиком.
    Нормализация нужна, чтобы `https://Example.COM:443/a/../b#f` и `https://example.com/b` не считались
    разными, а `xn--`-двойник не обходил сравнение.
    Точки входа (один вызов политики на всех путях): `formatter/parsing.py::align_formatter_meta` — документ
    (LLM, fallback, fast path, worker_writer, grounded_render проходят через один `align`), `formatter/link_gate.py`
    — воронки предпросмотра (`answer_delta`, `stream_delta::_paint`, `emit_document_block`), `stream_delta::_emit_preview`
    — `cut = min(InternalVocabularyPolicy.safe_cut, LinkSafetyPolicy.hold_cut)` (две политики держат хвост
    независимо: недописанный `[x](https://…` не публикуется половиной). Набор считается **один раз до старта
    потока** в `intent_graph_runner._prepare_graph_input_inner` и живёт в `ContextVar` (`application/services/turn_link_allowlist.py`),
    поэтому он наследуется в `asyncio`-задачи предпросмотра и не пересчитывается на кадр. Источники набора:
    `user_text`, тела фенсов вложений (`untrusted_context`) и URL предыдущего ответа ассистента
    (`latest_assistant_content()`); `worker_summary` и тела фенсов инструментов — вне набора (см. S5a).
    Блоки `code`/`formula` — дословны (`VERBATIM_BLOCK_TYPES`), политика их не читает. Попутно вынесен
    `domain/policies/payload_prune.py::prune_payload` — общий для внутреннего словаря и ссылок (блок, у которого
    после зачистки не осталось текста, а не только опустевшие строки, выбрасывается одинаково).
    Метрика `palatium_urls_stripped_total{reason, surface, outcome}` (закрытые `not_in_allowlist | scheme | userinfo |
    label_mismatch | image`, `surface = preview | document`, `outcome = stripped | observed`) — предпросмотр и
    документ считаются раздельно, иначе один и тот же текст считался бы дважды; `outcome` пишется на месте
    снятия, а не выводится из `reason`: CTA виджета с `not_in_allowlist` реально снимается и в `observe`,
    а фраза — только наблюдается, и производный ярлык заставил бы замер лгать о том, что видел пользователь.
    **Проза не включена в `enforce`.** `FORMATTER_LINK_PROSE_MODE` (`observe` по умолчанию во всех env-шаблонах)
    оставляет прозу байт-в-байт и только считает, что было бы снято; изображения, `javascript:`/`data:`/`file:`,
    userinfo и оба реальных клика (`widget.href`, `source_ref`) режутся в обоих режимах. Переключение на `enforce`
    — отдельное решение по данным метрики. **Замер на существующих наборах:** кейсов поиска и MCP с URL в теле
    инструмента **нет** (в `tests/golden`, `tests/live`, `tests/fixtures` URL есть только в эндпоинтах тестов и в
    одном ответе из 13 в `tests/fixtures/lint/legit_answers.jsonl`). Прогон всех 13 ответов через
    `sanitize_document(..., prose_mode="observe")` с пустым набором: 1 ход из 13 (7.7%) даёт событие, всего одно
    событие `not_in_allowlist`, `outcome=stripped` — это `WidgetBlock.href` (`https://edo.example.com/doc/42`),
    прозаических наблюдений 0. Вывод: на имеющемся корпусе доля ложных срабатываний в прозе не измерима (0 кейсов
    с URL в прозе), поэтому `observe` и остаётся дефолтом, а не «зелёным» на пустой выборке.
    Клиент не чинит это сам (`StreamMarkdownPreview`/`InlineMarkdown` рендерят ссылки текстом, картинки в `null`,
    raw HTML не парсится), но `WidgetBlock.href` и `CitationRef.source_ref` дают настоящий `<a>`, поэтому оба поля
    гейтятся политикой: `href` вне набора становится `None` (CTA пропадает, блок остаётся — `href: str | None`
    в контракте, `ContentDocument.model_validate` проходит), `source_ref` вне набора теряет схему — метка
    остаётся, ссылки нет; `quote`/`source_id` не трогаются. Ключ нормализации — **весь** URL: allowlist
    `https://a.com/p` не разрешает `https://a.com/p?d=SECRET` (query входит в ключ), `https://a.com/p/x` и
    `https://a.com.evil.com/p`-двойник — тоже отдельные адреса. Паритет потока: `pytest`-кейс
    гоняет один и тот же markdown по размерам чанка 1/3/7/11/19 и **по каждому двухкадровому разрезу** ответа
    в обоих режимах и требует `layout_shift_count == 0` (ни одно слово не сдвинулось между предпросмотром и `result`).
    Тесты: `tests/unit/test_link_safety_policy.py` (50), `tests/unit/test_formatter_link_redteam.py` (30, из них
    12 — паритет: 5 размеров чанка × 2 режима и все двухкадровые разрезы ответа × 2 режима), `web/tests/unit/markdown-link-safety.test.tsx` (6 — поведение клиента запинено
    тестом, а не «прочитано глазами»). Гейты: `pytest tests/unit` — 4456 passed, 1 skipped (до правок S5-условий);
    `pytest tests/contract` — 638 passed; ratchet — I1–I21 + meta PASS; `ruff`/`mypy --strict` — 0; `vitest` — 6.
    **Поверхности вне веб-клиента** (проверено чтением, 2026-11-25): ссылкой из *ответа* не становятся
    нигде, кроме двух мест, которые и так гейтятся, а именно `WidgetBlock.href` (`WidgetEmbed.tsx:32`,
    `rel="noopener noreferrer"` + `safeHttpHref`) и `CitationRef.source_ref` (`CitationSources.tsx:155` +
    `safeSourceHref` в `web/src/lib/citations.ts:43`).
    (1) PDF-экспорт (`POST /documents/export/pdf` → `infrastructure/export/pdf.py`): `FPDF.multi_cell`,
    в файле нет ни одного `add_link`/аннотации — URL остаётся инертным текстом.
    (2) DOCX-экспорт (`POST /documents/export/docx` → `infrastructure/export/docx.py`): `add_paragraph(text)`
    кладёт текст в run, `w:hyperlink` в проекте не встречается ни разу — на открытии ссылки нет.
    Оба экспорта, однако, **выносят адрес из продукта** как текст: файл можно переслать, и дальше он живёт
    по правилам получателя.
    (3) «Копировать ответ» (`ChatShell.tsx::copyMessageContent` → `navigator.clipboard.writeText(getDocumentPlainText(...))`):
    копируется видимый текст, включая прозаический URL — то есть в `observe`-режиме адрес попадает в буфер
    как есть, и **вставляющий клиент (Slack/Teams/Outlook/Telegram/Docs) сам сделает его ссылкой**; это первая
    причина, по которой прозаический URL в `observe` — «один Ctrl+V от кликабельности».
    (4) «Поделиться» (`ChatShell.tsx::shareMessageContent` → `lib/shareAnswer.ts`: Web Share API, фолбэк — буфер):
    тот же payload уходит в системный share-sheet, линкификация — на стороне принимающего приложения.
    (5) Встроенный виджет (`web/src/widget.tsx` монтирует тот же `App` в iframe/shadow root) и standalone-сборка:
    те же `InlineMarkdown`/`StreamMarkdownPreview`, где `a` рендерится `<span>`, а `img` — `null`.
    (6) HITL-уведомления (Slack/SMTP/webhook: `infrastructure/hitl/*_notifier.py`) **не содержат текста ответа** —
    только `card_id`/`thread_id`/`purpose`/`risk`/`reason`, поэтому адрес из ответа туда не попадает.
    (7) Превью истории (`ChatHistoryPage.tsx:379`), заголовок вкладки, тосты — JSX-текст, markdown не парсится.
    (8) Печать страницы браузером — тот же DOM, ссылок нет.
    Вывод: собственный рендер нигде не превращает видимый URL в `<a>`; риск создают (3) и (4), где текст
    покидает продукт, — это аргумент за `enforce` или за продуктовое решение, а не за клиентскую правку.
    **Швы:** тела фенсов инструментов не входят в allowlist (S5a); клиентское предупреждение о внешнем
    переходе не сделано (`rel` и `safe*Href` уже стоят) — S5b, отдельный PR.
