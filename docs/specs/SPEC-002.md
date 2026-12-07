# SPEC-002 · Состояние хода и разрешение вложений

| | |
|---|---|
| Инвариант | I6 (`grounding=required ⇒ rehydrate обязателен`) |
| Волна | P0-2 |
| Зависит от | — |
| ADR | 0003 (checkpointer/TTL), 0006 (server-authoritative documents) |
| Статус | I6 закрыт (Wave 6, 2026-11-18): `TurnState`/порт/сервис + удалённая ветка skip. Скоринг резолвера и адаптер checkpointer — следующая волна |

## 1. Проблема и что ломается сейчас

```
attachment.sticky_decision attachment_count=0 rehydrate_source=none                 # 18/18 ходов
rehydrate_reason=grounding_required_skip_rehydrate                                  # инверсия логики
resolve status=ambiguous reason=several_thread_files thread_file_count=3
resolve status=resolved reason=name_in_turn_text                                    # механика имени уже есть
attachment_read.ocr_cached chars=16873  — трижды в одном ходу                       # нет дедупа чтения
```

Две отдельные поломки: (а) при `grounding=required` перечитывание вложения **пропускается**
явной ветвью, поэтому модель отвечает без текста файла; (б) при нескольких файлах в треде
резолвер не выбирает и не спрашивает — ход заканчивается ничем.

## 2. Scope

- `src/palatium_ai/domain/turn/state.py` (новый) — `Requirement`, `TurnState`.
- `src/palatium_ai/domain/ports/turn_state.py` (новый) — `TurnStateRepo` (Protocol).
- `src/palatium_ai/application/services/turn_state_service.py` (новый) — загрузка/атомарная запись.
- `src/palatium_ai/application/services/attachment_reference_resolver.py` — скоринг + `resolve`.
- `src/palatium_ai/application/services/turn_attachment_context.py` — удаление ветки skip.
- `src/palatium_ai/application/orchestration/policy.yaml` — секция `resolver` (см. SPEC-004).

## 3. Вне scope

- Новая таблица под состояние хода (см. §6 — решение).
- UI-карточка выбора файла (существующий `option_synthesizer` / `attach_hitl_cards`).
- Изменение схемы `palatium_ai.attachments`.

## 4. Контракты

```python
# src/palatium_ai/domain/turn/state.py
from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class Requirement(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str  # "recs", "brief", "table"
    text: str
    source_turn_id: UUID
    met: bool = False


class TurnState(BaseModel):
    model_config = ConfigDict(frozen=True)

    thread_id: str
    version: int = 0  # оптимистичная блокировка
    active_document_id: UUID | None = None
    resolved_attachments: tuple[UUID, ...] = ()
    requirements: tuple[Requirement, ...] = ()
    pending_hitl: str | None = None
    locale: str = "ru-RU"
    facts_version: str | None = None
    policy_version: str
    revisions_count: int = 0
```

```python
# src/palatium_ai/domain/ports/turn_state.py
from typing import Protocol


class TurnStateRepo(Protocol):
    async def load(self, thread_id: str) -> TurnState: ...
    async def save(self, state: TurnState, *, expected_version: int) -> TurnState: ...
```

```python
# РЕАЛИЗОВАНО иначе (Wave 20, 2026-11-19): чекпоинта-состояния здесь нет и не нужно.
# Скоринг живёт в domain рядом с единственным владельцем identity, а не в сервисе:
# второго resolve и второго мнения «какой файл» не появилось.
# src/palatium_ai/domain/policies/file_reference.py
class ResolverWeights(BaseModel):  # как сильно каждая улика говорит за файл
    name_exact: float  # полное имя в тексте просьбы
    name_token_overlap: float  # доля слов имени, найденных в просьбе
    content_overlap: float  # доля topical-токенов ask в derived/OCR search_text (sprint E; лексика, не embeddings)
    active_document: float  # файл хода — удобство, не доказательство


class ResolverConfig(BaseModel):
    weights: ResolverWeights
    match_threshold: float  # «улика достаточна», НЕ «файл выбран»
    ambiguity_margin: float  # отступ, ниже которого лидер — почти ничья
    recency_decay_days: int  # горизонт, за которым свежесть = 0 (tie-break)


def score_candidates(
    candidates: Sequence[FileRefCandidate],
    *,
    cfg: ResolverConfig,
    mention: str = "",
    active_document_id: UUID | None = None,
) -> tuple[CandidateScore, ...]: ...


# FileReferencePolicy.resolve(..., cfg=..., active_document_id=...) — cfg только ПЕРЕСТАВЛЯЕТ
# имена у ambiguous; status/reason/attachment_id остаются структурными.
```

Порог и отступ неоднозначности — только из конфигурации:

```yaml
# orchestration/policy.yaml — РЕАЛИЗОВАНО (Wave 20). Числа = черновик §2 без max_candidates_in_card:
# потолок карточки уже задан FileChoiceCardPolicy.MAX_FILE_CHOICE_OPTIONS (один владелец лимита).
# recency_decay_days вынесен из weights: это горизонт в днях, а не вес (см. §12 п.3).
resolver:
  weights:
    name_exact: 1.0
    name_token_overlap: 0.6
    content_overlap: 0.65
    active_document: 0.35
  match_threshold: 0.55
  ambiguity_margin: 0.15
  recency_decay_days: 7
```

`ResolverConfig` fail-closed на старте: `weights.active_document < match_threshold` (файл хода не
может «решить»), `match_threshold <= weights.name_exact` (точное имя обязано проходить),
`ambiguity_margin <= name_exact - name_token_overlap` (иначе любая пара «точное/частичное»
читалась бы как ничья).

```python
# services/turn_attachment_context.py
async def rehydrate(state: TurnState, grounding: GroundingMode, repo: AttachmentRepo) -> AttachmentContext:
    """I6: grounding="required" → попытка перечитывания ОБЯЗАТЕЛЬНА.
    Ветка grounding_required_skip_rehydrate удаляется, а не отключается флагом."""
```

Реализовано (Wave 6, 2026-11-18) иначе, и это осознанное отклонение от черновика:

- **Ось grounding удалена из решения, а не инвертирована.** `decide_rehydrate` больше не
  принимает `grounding`/`adaptive_grounding_enabled`: решение связывает *диалоговый ход*,
  принёсший upload, а вызывающий перечитывает эти id из хранилища
  (`turn_attachment_context.rehydrate`) — во fence попадает свежий текст, а не session-pending
  OCR. Инверсия оставила бы ось в сигнатуре, то есть оставила бы готовый способ вернуть дефект.
- **Числовой скоринг — реализован как *порядок*, а не как второе решение** (Wave 20,
  2026-11-19). `ResolverConfig` (`policy.yaml` → `resolver`) и `score_candidates`
  (`domain/policies/file_reference.py`) живут рядом с `FileReferencePolicy`, а не в сервисе:
  `resolve(cfg=..., active_document_id=...)` принимает конфиг только ради перестановки имён у
  `ambiguous`. Второго `resolve` нет, `status/reason/attachment_id` остались структурными, и это
  закреплено матрицей `tests/contract/test_resolver_ranking.py` (0/1/2/3 файла × mention × active:
  идентичность совпадает с конфигом и без него). См. §12 п.3.
- **Сервис состояния — за портом; адаптер реализован, к живому ходу не подключён.** `TurnStateService`
  реализует «читать в начале, писать один раз в конце, конфликт версий не затирать».
  Эксперимент Wave 9 (`tests/integration/test_turn_state_checkpoint_scope.py`) показал: чекпоинтер
  держит состояние только внутри хода — ключ потока `{thread_id}:{task_id}`
  (`application/orchestration/run_config.py:31-37`). Между ходами то же состояние уже durable в
  `sessions.context["pending_attachment_ids"]` (`intent_service.py:232-236`, `266-272`), поэтому
  `TurnState` стал **типизированной проекцией** этого ключа:
  `SessionContextTurnStateRepo` (`application/services/turn_state_session_repo.py`). Разбор — §12 п.1.

Дедуп чтения: ключ кэша — `att:read:{attachment_id}:{seal}`. `seal` — существующая
неизменяемая метка содержимого вложения (`content_sha256`, `tests/unit/test_attachment_seal_sot.py`);
нового `content_version` не вводим. Область — один ход (per-turn memo), не глобальный кэш.

Реализовано (Wave 8, 2026-11-18):

- `application/services/attachment_read_memo.py` — `TurnReadMemo` + `ContextVar`, ключ
  `read_memo_key(id, seal)`, область открывается `turn_attachment_read_memo()` рядом с
  `turn_attachment_context` в обоих входах хода (`_run_turn`, `_stream_turn`).
- `AttachmentReadService` проверяет memo **после** owner-scope/статус/размера и до чтения
  блоба: три шага воркера дают одно чтение и один вызов парсера. Нарезка (`offset`,
  `max_chars`) считается заново под каждый запрос, поэтому memo хранит *тело*, а не результат.
- Fail-closed границы: строка без `content_sha256` не мемоизируется (идентичность содержимого
  не подтверждена), `force_ocr=True` минует memo (это явный запрос перечитать), пустой разбор
  запоминается как `None` — иначе OCR перезапускался бы на каждом шаге того же хода.
- Телеметрия: `palatium_attachment_read_total{kind="memo"}`, лог `attachment_read.memo_hit`
  (только `attachment_id` и `chars` — текста в логах нет, 020).
- Граница: memo снимает **последовательные** повторы (дефект из лога). Два одновременных
  запроса в одном ходу могут прочитать тело дважды — single-flight не вводится (future в
  `ContextVar` изменил бы семантику ошибок чтения); шаги воркера в графе последовательны.

## 5. Изменения в существующем коде

Реализовано в Wave 19 (2026-11-19):

- `resolve` вызывается один раз в начале хода: в `IntentGraphRunner._prepare_graph_input`
  он идёт в общем `asyncio.gather` с загрузкой окна диалога/сессии/картинок
  (`resolve_thread_reference`), исход попадает в канал `AgentGraphState.file_reference_resolution`
  (для бандла) и в `TurnState` через `resolution_to_documents` + `TurnStateService.apply_resolution`.
  `thread_file_named` теперь **производная** того же вызова — второго чтения реестра нет.
- Запись — одна на ход: `IntentService._commit_turn_state` после постановки ответа, в обоих
  входах (`_run_turn`, `process_stream`), через `SessionContextTurnStateRepo`; конфликт версии
  логируется (`turn_state.commit_conflict`) и не ломает уже готовый ответ.
- `SessionContextTurnStateRepo` требует узкий порт `TurnStateSessionPort` (2 метода), а живой
  ход передаёт `SessionServiceTurnStateStore` — обёртку над уже существующей границей владения
  тредом. `SessionStore` не расширялся, тестовые двойники не переписывались.
- Очистка стики-файла после Continuity (`AttachmentStickinessPolicy.decide_rehydrate`) теперь
  гасит и канал `turn_state` (узел возвращает `turn_state` без активного документа), а не только
  legacy-ключ. Иначе авторитетный ключ воскрешал файл на следующем ходу — 055 через чёрный ход.

Отклонения от исходного текста §5 (осознанные, с основанием):

- `ambiguous` **не** вызывает `option_synthesizer` прямо на входе: карточку выпускает
  существующий `IntentHitlFlow._mint_file_choice_card`, когда путь ответа действительно
  упёрся в `attachment_reference_unresolved` (050: один владелец карточки, и она не появляется
  там, где файл не нужен). Поэтому `TurnState.pending_hitl` пока не заполняется — это не
  «забыли», а след того, что жизненный цикл карточки живёт в HITL-флоу.
- `requirements` в этой волне не пополняются: у `Requirement` нет производителя (ни Intent, ни
  Continuity не отдают требования), а синтезировать их из текста — догадка. Поле остаётся
  контрактом на будущий шаг, а не заполняется заглушками.
- `AttachmentStickinessPolicy` не дублируется: политика «к какому файлу прилипли» остаётся
  владельцем оси sticky; резолвер владеет только идентичностью кандидатов.


## 6. Решения и основания

| Решение | Основание | Отвергнутая альтернатива |
|---|---|---|
| Модели — в `domain/turn/state.py`, порт — в `domain/ports/turn_state.py`, use-case — в `services/` | Слои 000 + `scripts/check_import_layers.py`: services не объявляют порты, domain не знает про I/O | Один файл `services/turn_state.py` с pydantic и Protocol внутри (как в черновике) — домен получает I/O-протокол |
| Источник состояния — Postgres-checkpointer (`AgentState`), отдельная таблица `turn_state` **не создаётся** | ADR-0003: short-term SoT = Postgres checkpointer; вторая таблица для тех же полей — второе мнение о том же (`050`) | Отдельная таблица + Redis-кэш (черновик) — расхождение состояний при resume |
| Redis-кэш — только горячий read-through по TTL из ADR-0003 | Как в черновике | Кэш как SoT |
| Ключ дедупа — существующий `seal` | Один источник «версии содержимого» | Новое поле `content_version` в агрегате вложений |
| Скоринг детерминированный, без LLM | 055: ось резолва — политика, не промпт | «Пусть LLM выберет файл» |

## 7. Gherkin

```gherkin
Feature: I6 — ассистент всегда знает, с каким файлом работает

  Scenario: Имя файла в тексте при трёх вложениях
    Given в треде 3 файла, один из них "заявка_сведения_СЭД.docx"
    When пользователь пишет "сделай полный разбор файла заявка"
    Then Resolution.status="resolved" и reason содержит "name"
    And активный документ сохраняется в состоянии хода

  Scenario: Два файла без упоминания
    Given в треде 2 файла, mention=None, active_document_id=None
    When пользователь пишет "проверь файл на соответствие законодательству РБ"
    Then Resolution.status="ambiguous"
    And создаётся карточка выбора с 2 вариантами
    And ответ не содержит анализа и не содержит отказа

  Scenario: Продолжение без упоминания
    Given active_document_id = <заявка>
    When пользователь пишет "я просил дать еще и рекомендации"
    Then resolve возвращает тот же документ
    And требования пополняются Requirement(id="recs")

  Scenario: Обязательный rehydrate
    Given grounding="required" и файл есть в треде
    When собирается контекст хода
    Then rehydrate вызван ровно 1 раз и attachment_count >= 1
    And событие sticky_decision содержит rehydrate_source != "none"

  Scenario: Повторное чтение
    When воркер трижды запрашивает один attachment_id в одном ходу
    Then attachment_read_service.read вызван 1 раз, остальные — из memo
```

## 8. Тесты

Реализовано (Wave 6):

- `tests/invariants/test_i6_rehydrate_is_mandatory.py` — строки skip нет в `src/`, `TurnState` есть.
- `tests/contract/test_rehydrate_is_mandatory.py` — ось grounding не является входом решения;
  `required`-ход связывает продолженный upload; ложная привязка «последнего файла» не появилась.
- `tests/contract/test_turn_state_repo.py` — оптимистичная блокировка (`expected_version`),
  `active_document_id` в `resolved_attachments`, накопление требований без дублей.
- `tests/unit/test_attachment_stickiness_policy.py` — прежний тест на skip переписан на
  обязательный rehydrate (не удалён).

Реализовано (Wave 8 — дедуп чтения):

- `tests/unit/test_attachment_read_dedup.py` — ключ `att:read:{id}:{seal}`; три чтения в одном
  ходу дают одно чтение блоба и один вызов парсера; нарезка (`offset`/`max_chars`) остаётся
  у каждого запроса своя; `force_ocr` минует memo; пустой разбор запоминается, чтобы OCR не
  перезапускался; разные seal не переиспользуют тело; строка без seal читается каждый раз
  (fail-closed); memo умирает вместе с ходом; оба входа хода (`_run_turn`, `_stream_turn`)
  открывают область.

Реализовано (Wave 20 — golden карточки выбора):

- `tests/golden/test_multi_file_choice.py` — видимая поверхность карточки: диалог из двух файлов
  без упоминания даёт вопрос (никакого тихого выбора), карточка перечисляет только названные
  файлы (третий upload не предлагается), активный документ идёт первым, названный файл читается
  без карточки, а на 0/1 файле карточка не строится вовсе.

Реализовано (Wave 9 — измерение области хранения):

- `tests/integration/test_turn_state_checkpoint_scope.py` — на реальном `MemorySaver` с
  платформенным serde: состояние переживает `interrupt` → `Command(resume=…)`; следующий ход
  получает пустой поток чекпоинтера (`build_graph_run_config` ключует `{thread_id}:{task_id}`);
  payload возвращается из serde без искажений. Тест — ответ на §12 п.1 и ограничитель для
  будущей реализации: «положить `TurnState` в чекпоинтер» не делает его cross-turn.
- `tests/unit/test_turn_state_session_repo.py` — `SessionContextTurnStateRepo`: сохранение видно
  следующему ходу, `turn_state` — источник истины, legacy-ключ зеркалируется, проекция одного
  pending-файла даёт активный документ, двух — нет, дубликаты схлопываются, устаревшая версия
  отвергается без записи, битый payload даёт свежее состояние, `TurnStateService.commit` пишет
  ровно один раз.

Реализовано (Wave 19 — adoption резолвера и запись состояния):

- `tests/contract/test_turn_state_adoption.py` — резолвер вызывается ровно один раз на входе
  хода и его исход попадает в канал `file_reference_resolution`; при двух загрузках без
  упоминания активный документ не назначается; падение реестра деградирует к прежнему
  поведению (нет падения хода); `single_thread_file` не привязывает ответ к единственному файлу
  треда (055); `TurnState` пишется в `sessions.context` один раз (`version` 0→1) и legacy-ключ
  зеркалируется.
- `tests/unit/test_turn_state_resolution_adoption.py` — матрица отображения «исход резолвера →
  документы хода»: единственная загрузка, две загрузки без упоминания, именованный выбор среди
  двух, `single_thread_file` без свидетельства, `ambiguous` без выбора, именованный промах,
  «все файлы», пустой ход, композиция с `apply_resolution` (активный документ всегда внутри
  разрешённого набора).
- `tests/integration/test_turn_state_sticky_clear.py` — настоящий граф: ход с файлом пишет
  `active_document_id`, следующий несвязанный ход очищает **и** состояние, **и** legacy-ключ
  (одно решение — один владелец: `AttachmentStickinessPolicy` теперь очищает оба следа).

Реализовано (Wave 20 — скоринг кандидатов, §12 п.3):

- `tests/contract/test_resolver_ranking.py` — матрица 0/1/2/3 файла × 6 видов просьбы ×
  активный документ (106 параметров): с `ResolverConfig` и без него совпадают
  `status/reason/attachment_id/attachment_ids`, меняется только порядок имён; активный документ
  выходит первым, но его балл (`active_document`) ниже `match_threshold`; точное имя выигрывает
  у активного документа; два названных файла дают ничью (`score_margin < ambiguity_margin`) по
  подмножеству, а не по всем загрузкам; `recency` решает только ничью и не входит в `score`;
  fail-closed валидаторы конфига и пин опубликованных чисел.
- `tests/unit/test_attachment_reference_resolver.py` — `score_top`/`score_margin`/`policy_version`
  появляются в `attachment_reference.resolve` только у `ambiguous` (у `resolved` карточки нет,
  поэтому и отступа нет), а имён файлов в логе по-прежнему нет (020).

## 9. Телеметрия

`attachment_reference.resolve` += `score_top`, `score_margin`, `policy_version` (Wave 20).
Поля отступа пишутся только для `ambiguous`: у решённого хода нет карточки, чей порядок они бы
объясняли. Имена кандидатов (`candidates[]` из черновика) в лог **не** попадают — это
пользовательский контент (020); вместо них `candidate_count` и баллы.
`hitl.file_choice_card` — `files`, `reason` (порядок опций = порядок кандидатов резолвера).
`turn_state.saved` — `version`, `active_document_id`, `requirements`.
`palatium_attachment_read_total` += `kind="memo"` (попадание в per-turn memo чтения, Wave 8).
Событие `attachment_read.memo_hit` — `attachment_id`, `chars`; текста вложения нет (020).
Все три вида чтения различимы: `cached` (derived-блоб), `lazy`/`lazy_empty` (парсер),
`memo` (повтор в том же ходу) — по сумме видно, сколько чтений снял дедуп.

## 10. DoD и откат

- На диалоге с 3 файлами — `resolved` или `clarify`, никогда `no_candidates`.
- Откат: `RESOLVER_LEGACY=true` — только dev, ≤1 спринт.

## 11. Enforcement

I6 в `tests/invariants/ratchet.json` после зелёного `test_i6_rehydrate_is_mandatory.py`.
Ветка `grounding_required_skip_rehydrate` удалена физически — тест ищет её по `rg`
(ратифицировано Wave 6, 2026-11-18).

## 12. Открытые вопросы

1. Хватает ли полей `AgentState` (checkpointer) для `requirements[]` и `active_document_id`,
   или нужен узкий durable-репозиторий? Решение по факту: если поле не переживает resume —
   отдельный порт, но не вторая таблица «всего состояния».
   — **измерено (Wave 9, 2026-11-18): resume переживает, ход — нет.** Критерий приёмки выполнен
   буквально: `tests/integration/test_turn_state_checkpoint_scope.py` на реальном `MemorySaver`
   с платформенным serde показывает, что канал переживает `interrupt` → `Command(resume=…)`,
   но **следующий ход получает пустой поток чекпоинтера**. Причина не дефект, а
   существующее решение: `build_graph_run_config` берёт ключ `{thread_id}:{task_id}`
   (`application/orchestration/run_config.py:31-37`), а докстринг модуля (строки 5-8) прямо
   говорит, что диалоговая непрерывность живёт в `DialogTurnStore`/`MemoryPort`, а не в
   чекпоинтере — иначе новый ход унаследовал бы чужие каналы (`execution`, `formatted`).

   Следствия:
   - **Внутри хода** владелец состояния — чекпоинтер, и он уже им владеет: `attachment_context`
     пишется на входе графа и восстанавливается при resume. Новый канал `turn_state` в
     `AgentGraphState` не добавлен: его никто не читал бы, а это ровно «мёртвая конфигурация» (050).
   - **Между ходами** состояние уже durable и без второй таблицы:
     `sessions.context["pending_attachment_ids"]` (`application/services/intent_service.py:232-236`,
     `266-272`, запись — `SessionStore.touch_session`). Это и есть узкий durable-репозиторий по
     `thread_id`, который предусматривал этот пункт.
   - **Решено владельцем (Wave 9, 2026-11-18): `TurnState` — типизированная проекция этого
     существующего ключа**, а не второй владелец данных (050). Реализовано:
     `application/services/turn_state_session_repo.py` — `SessionContextTurnStateRepo` поверх
     `SessionStore`; источник истины — ключ `turn_state`, legacy `pending_attachment_ids`
     читается для совместимости и зеркалируется (одно место записи), вывод старого ключа —
     отдельным шагом. Проекция детерминирована: один pending-файл = активный документ, два и
     более = `active_document_id=None` и решение за резолвером/карточкой (догадка здесь
     воспроизвела бы ровно тот дефект, ради которого I6 существует).
     Тесты — `tests/unit/test_turn_state_session_repo.py`. **Вплетено в живой ход (Wave 19,
     2026-11-19):** `IntentService` пишет состояние один раз в конце хода через
     `SessionContextTurnStateRepo` (обёртка `SessionServiceTurnStateStore` над уже существующей
     границей `SessionService`), читает — `IntentGraphRunner` из той же строки сессии. Порт
     сузился до `TurnStateSessionPort` (2 метода): `SessionStore` не расширялся, тестовые
     двойники не переписывались.
   - **Чего чекпоинтер не умеет обещать (и это не чинится им):** атомарного CAS. `aupdate_state`
     не проверяет ожидаемую версию, `put` вручную — эмуляция внутренностей LangGraph. Запись
     `sessions.context` теперь сериализована по треду (`SessionRepository.touch_session` берёт
     `pg_advisory_xact_lock` по ключу `palatium.thread` до чтения строки), поэтому merge не
     теряет ключи конкурентного хода. Остаточный долг — проверка версии `TurnState` вне
     критической секции; полный разбор всех 17 путей записи, доказательства и владелец:
     `docs/specs/DEBT-session-state-cas.md`.
2. Нужен ли `no_match` отдельно от `ambiguous`, или пустой скоринг всегда `ambiguous` с карточкой
   «в треде нет подходящего файла, загрузите»?
   — **решено (Wave 0, 2026-11-18): `no_match` — отдельный исход.** `ambiguous` по определению
   означает ≥2 кандидата и без них не рендерится: карточка с пустым списком — мёртвый UI, а
   смешение исходов делает метрику «доля уточнений» бесполезной. `no_match` → clarify с просьбой
   загрузить файл; формулировка не обвиняет файл (I7) и не утверждает, что его нет, если список
   вложений не читался.
3. Числовые веса скоринга (`name_exact` / `name_token_overlap` / `active_document` /
   `recency_decay_days`) и порог `match_threshold` — вводить в этой волне?
   — **решено (Wave 6, 2026-11-18): отложено до golden-матрицы.** Identity уже владеет
   `FileReferencePolicy` (050), и второй `resolve` с числовым порогом был бы вторым мнением
   о том же решении. Порог, подобранный без golden-набора 0/1/2/3 файла × mention × active,
   — догадка, а догадка не хранится как контракт. Появится `ResolverConfig` в `policy.yaml`
   вместе с `tests/contract/test_resolver_ranking.py` и golden-кейсом карточки выбора.
   — **уточнено (Wave 19, 2026-11-19): состояние и бандл больше не ждут скоринга.** Резолвер
     уже отдаёт `attachment_ids`/`candidates`, поэтому adoption закрыт без весов: identity
     решают структурные правила (`name_in_turn_text`, `all_requested`), а `single_thread_file`
     сознательно **не** привязывает документ (055). Скоринг остаётся нужен для **порядка**
     кандидатов в карточке и полей `score_top`/`score_margin` в телеметрии — это и есть предмет
     `ResolverConfig` + golden-матрицы; без них порог менять нельзя.
   — **сделано (Wave 20, 2026-11-19).** `ResolverConfig` — секция `resolver` в `policy.yaml`,
     читается `resolver_config()` (`application/orchestration/policy.py`), fail-closed на старте:
     `active_document < match_threshold`, `match_threshold <= name_exact`,
     `content_overlap <= name_exact` (sprint E),
     `ambiguity_margin <= name_exact - name_token_overlap`. `score_candidates` и
     `ranking_summary` — в `domain/policies/file_reference.py` рядом с `FileReferencePolicy`;
     `score = max(компонентов)`, поэтому два слабых сигнала не складываются в победу, а
     `recency` остаётся tie-break'ом и в `score` не входит. `content_overlap` — лексическое
     покрытие derived/OCR `search_text` (те же гейты, что `match_content`); hosted
     embeddings в резолвер не вводятся. `resolve(..., cfg=...,
     active_document_id=...)` **только переставляет** имена у `ambiguous`
     (`several_thread_files`, `several_names_in_turn_text`, `several_content_matches`); статус,
     причина и id остаются структурными — это и проверяет матрица
     `tests/contract/test_resolver_ranking.py` (106 параметров). `active_document_id` для
     карточки HITL берётся из `TurnState` через `project_turn_state` — одна проекция
     (`_active_document_id` в `intent_hitl_flow.py`). Часы tie-break инжектируются
     (`resolve(..., now=...)` / `score_candidates(..., now=...)`): golden и контрактная
     матрица передают фиксированный момент, поэтому порядок карточки не зависит от даты
     прогона, а identity по-прежнему решают только структурные правила (055). **Третий
     ключ сортировки — позиция в реестре, а не `filename.casefold()`:** при равных
     `score` и `recency` (файлы одной секунды) карточка сохраняет порядок, в котором
     `list_for_thread` отдаёт файлы треда, а сам реестр обязан иметь *полный*
     `ORDER BY (created_at DESC, insert_seq DESC)` — иначе Postgres вправе вернуть равные
     строки в любом порядке и карточка перенумеруется между двумя одинаковыми чтениями.
     `insert_seq` — счётчик вставки, который назначает база (миграция
     `p6q7r8s9t0u1`): для двух файлов одной секунды «позже добавленный» и есть «более новый»,
     а UUIDv4 `id` в этой роли был детерминированным, но произвольным. Отклонение
     от черновика §2:
     `recency_decay_days` стоит на верхнем уровне конфига (это горизонт в днях, а не вес), а
     `max_candidates_in_card` не заведён — потолок уже владеет
     `FileChoiceCardPolicy.MAX_FILE_CHOICE_OPTIONS`.

## 13. Промпт для Cursor

```
Прочитай AGENTS.md, .cursor/rules/000-answer-constitution.mdc и docs/specs/SPEC-002.md.
Реализуй спеку целиком: контракты → тесты → код → телеметрия → docs.
Запрещено: менять тесты/пороги, хардкодить имена файлов, «первый файл в списке»,
молчаливый выбор при ambiguous, обходить инварианты.
Сначала покажи план и список сигнатур. После реализации: вывод pytest,
diff-объяснение построчно (я junior), обновлённый DoD-чеклист спеки.
```
