# SPEC-003 · Роли сообщений и сборка контекста

| | |
|---|---|
| Инварианты | I4 (роли), I5 (нет обрезки посреди сообщения) |
| Волна | P0-3 |
| Зависит от | SPEC-002 |
| ADR | 0005 (response shapes), 0008 (trust ceiling) |
| Статус | контракты I4/I5 реализованы (Wave 5, 2026-11-18); продовый путь — следующая волна |

## 1. Проблема и что ломается сейчас

```
'user: <<<HITL_CHOICE_RESUME kind=clarify action_id=choice_1 …>>>'
'user: <<<UNTRUSTED_HITL_LABEL …>>>'                      # 20 маркеров в истории
'user: User prefers to be addressed as Gennady'           # факт как реплика пользователя
'user: Проанализируй … рынок электромобилей …'            # тестовая фикстура в проде
assistant-реплики ровно 1201 символ + "…"                  # обрезка посреди мысли
8 user / 6 assistant, три user подряд                      # нарушено чередование
```

Служебный протокол (`<<<…>>>`), HITL-ответы, факты памяти и тестовые промпты попадают в
`messages` как слова пользователя. Модель учится на мусоре: отсюда «Меня зовут Palatium AI»
и ответы не по документу. Плюс история режется по символам, а не по сообщениям.

## 2. Scope

- `src/palatium_ai/domain/dialog/messages.py` (новый) — `Message`, `Role`, `Origin`.
- `src/palatium_ai/application/services/context_builder.py` — `build_messages`, `clear_tool_results`.
- `scripts/clean_thread_history.py` (новый) — санация существующих тредов, dry-run по умолчанию.
- `tests/invariants/test_i4_roles.py`, `test_i5_no_midtruncation.py`.

## 3. Вне scope

- `domain/agents/context_packet.py::ContextPacket` — **не трогаем** (см. §6).
- Замена `dialog_compact_summarizer.py` новым сервисом (переиспользуется как есть). **Уточнено
  (Wave 28):** «как есть» не значило «с посимвольным срезом». Внутри файла `dialog[:120_000]`
  заменён на map-reduce по **целым** репликам (`chunk_dialog_messages` + `pack_items`), контракт
  `DialogSummarizerPort` не менялся, поэтому остальные вызывающие не затронуты.
- Схема БД тредов, кроме удаления мусорных реплик скриптом санации.

## 4. Контракты

```python
# src/palatium_ai/domain/dialog/messages.py
from __future__ import annotations

from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

Role = Literal["system", "user", "assistant", "tool"]
Origin = Literal[
    "user_typed",
    "hitl_resume",
    "tool_result",
    "memory_facts",
    "memory_inferred",  # подтверждённое / выведенное (D4b)
    "persona",
    "history",
    "compaction",
    "turn_state",
    "correction_guard",
]


class Message(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    role: Role
    content: str = Field(min_length=1)
    origin: Origin
    tool_call_id: str | None = None
    #: Имя инструмента/файла для заглушки старого tool-результата (I5); не выдумывается.
    tool_name: str | None = None
    turn_id: UUID | None = None

    @model_validator(mode="after")
    def _roles(self) -> Self:
        if self.role == "user" and self.origin != "user_typed":
            raise ValueError("I4: role=user только для слов пользователя")
        if self.origin in ("hitl_resume", "tool_result") and self.role != "tool":
            raise ValueError("I4: HITL-ответ и tool-результат — только role=tool")
        if self.origin in ("memory_facts", "memory_inferred", "persona", "compaction") and self.role != "system":
            raise ValueError("I4: факты (подтверждённые и выведенные), персона и компакция — только role=system")
        if "<<<" in self.content:
            raise ValueError("I4: служебные маркеры не попадают в messages")
        return self
```

```python
# src/palatium_ai/application/services/context_builder.py
class PromptAssembly(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    messages: tuple[Message, ...] = Field(min_length=1)
    tokens_used: int = Field(ge=0)
    token_budget: int = Field(ge=1)
    compacted: bool = False
    cleared_tool_results: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _within_budget(self) -> Self:
        if self.tokens_used > self.token_budget:
            raise ValueError("I5: бюджет превышен — выбрасывай целые ходы, не обрезай текст")
        return self


def build_messages(
    *,
    persona: Message,  # role=system, origin=persona
    state: TurnState,  # SPEC-002: активный документ + локаль
    user_text: str,
    token_budget: int,  # core/context/tokens.count_tokens, не len(words)
    facts: Sequence[ProfileFact] = (),  # SPEC-005 → render_fact_blocks (два банка, D4b)
    history: Sequence[Message] = (),  # origin != tool_result; compaction отдельной репликой
    tool_results: Sequence[Message] = (),  # role=tool, origin=tool_result
    keep_last_tool_results: int = 2,
) -> PromptAssembly:
    """Порядок: persona(system) → KNOWN FACTS(system) → PROFILE (UNCONFIRMED)(system)
    → ACTIVE DOCUMENT(system) → compaction(system) → последние K ходов → tool_results(tool) → user."""


def clear_tool_results(messages: Sequence[Message], *, keep_last: int) -> tuple[Message, ...]:
    """Старые tool-результаты заменяются заглушкой
    '[прочитано: {tool_name}, {chars} симв., доступно по запросу]', tool_call_id сохраняется;
    имя берётся из tool_name, при его отсутствии — 'tool_result' (не выдумывается).
    Никогда не режет посреди сообщения."""
```

Компакция — существующий `dialog_compact_summarizer.py`, порог 80 % из
`model_registry.context_limit_tokens` (065), событие `context_compacted` с before/after.

**Сверка черновика §4 с каноном (Wave 12).** В черновике стояли типы `ToolResult` и
`ContextBudget`, которых в репозитории нет. Это расхождение черновика с кодом, и лечится оно
правкой спеки, а не введением новых типов (050):

| Черновик | Канон | Почему |
|---|---|---|
| `tool_results: Sequence[ToolResult]` | `Sequence[Message]` с `role="tool"`, `origin="tool_result"` | `Message` уже валидирует I4 на конструкторе; второй тип tool-результата = два контракта на одну сущность |
| `budget: ContextBudget` | `token_budget: int` + `core/context/tokens.count_tokens` | бюджет уже выражен числом; обёртка дублировала бы единицу измерения |
| блок `ACTIVE DOCUMENT` без источника | `TurnState` (SPEC-002) + `domain/turn/document_block.py::render_active_document` | документ хода — данные состояния, а не параметр сборки |
| `Origin` без state-блока | добавлен `Origin = "turn_state"` | блок состояния — инструкция движка; отдельный origin не даёт выдать его за слова пользователя (I4) или за факт о нём (I8) |

В `ACTIVE DOCUMENT` попадают только идентификаторы (`active_document_id`,
`resolved_attachment_ids`): имён файлов и текста в `TurnState` нет, а вписать их значило бы
выдумать факт (I7). Когда файлов несколько и активный не выбран, блок перечисляет вложения и
**не** назначает активное (проекция не выбирает за пользователя).

Бюджет не сходится без переменной части (persona + факты + документ + вопрос больше
`token_budget`) → `ValueError`. Молча урезать persona или вопрос нельзя ни при каких
настройках; вызывающий обязан поднять бюджет или сократить профиль/документ осознанно.

Санация истории: `scripts/clean_thread_history.py --dry-run|--apply --thread-id …`.
Удаляет: реплики с `<<<…>>>`, факты, записанные как user, тестовые промпты — **по реестру**,
не по эвристике. Бэкап в `artifacts/history-backup/`. Отчёт: `removed_count`, `by_reason`.

## 5. Изменения в существующем коде

- Строковая склейка `"user: …assistant: …"` уходит из прод-пути; единственный путь — `build_messages`.
- HITL-ответ (`hitl_service`, `hitl_respond_facade`) → `Message(role="tool", origin="hitl_resume",
  tool_call_id=...)`, а не `role="user"`.
- Факты памяти → два `system`-сообщения: `KNOWN FACTS` (подтверждённые) и `PROFILE
  (UNCONFIRMED)` (выведенные) — источник SPEC-005; догадка никогда не под общим заголовком.
- `scripts/clean_thread_history.py` применяется к существующим тредам волной, до включения
  строгого валидатора на чтении истории.

## 6. Решения и основания

| Решение | Основание | Отвергнутая альтернатива |
|---|---|---|
| Новый тип называется `PromptAssembly`, а не `ContextPacket` | `ContextPacket` уже существует в `domain/agents/context_packet.py` (route_plan, grounding, response_shape, attachment_scope) и является контрактом агента (030). Второй класс с тем же именем = второй SoT (050) | Переиспользовать имя `ContextPacket` и добавить `messages[]` в существующий контракт — ломает всех агентов |
| Модель `Message` живёт в `domain/dialog/messages.py`, а не рядом с `domain/agents/messages.py` | `domain/agents/messages.py` — контракт агента (`AgentInput`/`AgentOutput`, 030). Диалоговая реплика — другой слой | Расширить `domain/agents/messages.py` — смешение контрактов агента и диалога |
| Валидатор I4 строгий, legacy-строки проходят через санацию | Fail-closed (035) + одноразовая миграция данных | Мягкий валидатор «пропускать с предупреждением» — мусор остаётся навсегда |
| Обрезка только на границе сообщения | I5 | По символам с «…» (текущее поведение) |

## 7. Gherkin

```gherkin
Feature: I4/I5 — модель получает чистый диалог

  Scenario: HITL-возобновление
    Given пользователь выбрал вариант в HITL-карточке
    When строится PromptAssembly
    Then выбор представлен Message(role="tool", origin="hitl_resume")
    And ни одно сообщение не содержит "<<<"

  Scenario: Факт памяти
    Given существует ProfileFact(user.preferred_name="Геннадий", trust="verified")
    Then факт присутствует ровно в одном system-сообщении KNOWN FACTS
    And ни в одном user-сообщении нет строки "User prefers"

  Scenario: Догадка о пользователе (D4b)
    Given существует ProfileFact(trust="inferred")
    Then факт присутствует в блоке PROFILE (UNCONFIRMED), а не в KNOWN FACTS
    And строка помечена как неподтверждённая

  Scenario: Запрет обрезки посреди мысли
    Given история длиннее бюджета
    When выполняется компакция
    Then ни одно Message.content не заканчивается на "…" посреди предложения
    And в последних K ходах число assistant-реплик равно числу user-реплик

  Scenario: Большой tool-результат
    Given прочитан файл на 16873 символа три хода назад
    When строится контекст
    Then старый tool-результат заменён заглушкой, tool_call_id сохранён
    And tokens_used <= token_budget

  Scenario: Санация существующего треда
    When запускается clean_thread_history --dry-run
    Then отчёт показывает removals по трём причинам и ничего не меняет в БД
```

## 8. Тесты

- `tests/invariants/test_i4_roles.py` — конструктор `Message`, реальная история треда.
- `tests/invariants/test_i5_no_midtruncation.py` — бюджет-стресс, сумма длин, чередование.
- `tests/contract/test_prompt_assembly_budget.py` — `tokens_used <= token_budget`, очистка tool.
- `tests/golden/test_history_sanitation.py` — dry-run/apply на фикстуре треда.

## 9. DoD

Показать итоговый `messages[]` для хода «сделай полный разбор файла заявка» из реального
треда: ровно 4 типа ролей, ноль маркеров `<<<`, ноль тестовых промптов.

Гейт: `tests/golden/test_turn_message_assembly.py` — тред прогоняется через ту же доменную
политику санации, что и `scripts/clean_thread_history.py` (второго правила чистки нет), затем
собирается `build_messages`; отдельный кейс проверяет writer (formatter) на живых репликах.

## 10. Enforcement

I4/I5 в `ratchet.json` вместе с зелёными тестами. Строка с `<<<` не может быть создана:
валидатор падает на конструкторе.

**Статус (Wave 5, 2026-11-18).** Закрыто: `Message` (`domain/dialog/messages.py`),
`PromptAssembly` и `clear_tool_results` (`application/services/context_builder.py`);
`I4` и `I5` в `ratchet.json`; тесты — `tests/invariants/test_i4_*`, `test_i5_*`,
`tests/contract/test_dialog_message_roles.py`, `tests/contract/test_prompt_assembly_budget.py`.

**Статус (Wave 10, 2026-11-19).** Закрыт перевод окна в типизированные реплики:
`domain/dialog/history.py` — `history_messages` (роль выводится из реплики, служебный `<<<…>>>`
не создаёт сообщение, коррекции применяет `DialogCorrectionPolicy`) и `render_history_block`
(при лимите — только целые реплики; не поместившаяся самая новая заменяется пометкой с
измеренной длиной, а не обрезается). Три реальных сборщика строки переведены на него:
`ContextBuilder._load_key("history")`, `harness._flatten_dialog_window_json` (вход компакции),
`memory_extract.build_extract_excerpt` (вместо `as_prompt_block()[:12000]`). Там же исправлено
расхождение ключей вложений: писатель (`attachment_ids_payload`) пишет
`attachment_names`, а extract читал только `attachment_titles`/`title` — имена не доходили.
Тесты: `tests/contract/test_history_messages.py`, `tests/unit/test_extract_excerpt_i5.py`,
`tests/unit/test_harness_dialog_flatten.py`.

**Статус (Wave 11, 2026-11-19).** Появился приёмник живой истории: `PromptAssemblyParts.dialog_messages`
(`domain/policies/prompt_assembly.py`) — реплики идут `ChatMessage` с реальной ролью после
context-тира и до volatile; `dialog_block` и `dialog_messages` взаимоисключающи (два источника
истории = история дважды). Researcher переведён первым: `llm_research.py` и `mcp_path.py`
(`_synthesis_messages`) передают `limit_history_messages(history_messages(window), max_chars=6_000)`
вместо `as_prompt_block()`. Тесты: `tests/contract/test_prompt_assembly_dialog_messages.py`,
`tests/unit/test_researcher_dialog_messages.py`.

**Статус (Wave 12, 2026-11-19).** Реализован `build_messages`
(`application/services/context_builder.py`) и блок состояния хода
(`domain/turn/document_block.py::render_active_document`): порядок persona → KNOWN FACTS →
ACTIVE DOCUMENT → compaction → история → tool_results → user; бюджет закрывается заглушками
tool-результатов и выбросом целых ходов, при неразрешимом переполнении — `ValueError` (I5).
Добавлен `Origin = "turn_state"`. Тесты: `tests/contract/test_build_messages.py` (14),
плюс ратифицированные проверки сборки в `tests/invariants/test_i4_*` и `test_i5_*`.
Живого потребителя у `build_messages` пока нет: агенты собирают промпт через
`PromptAssemblyParts` с JSON-пейлоадом, и перевод хотя бы одного — изменение поведения
агента, а значит требует golden-кейса и строки в `docs/slo.md` (AGENTS.md).

**Статус (Wave 13, 2026-11-19).** Санация существующих тредов реализована:
`domain/policies/history_sanitation.py` — реестр (`SanitationEntry` с обязательным
`why_not_pattern`, уникальные строки), точное совпадение целой реплики (краевые пробелы не
различаются, регистр и внутренние пробелы — различаются) и структурный `service_marker`
(`<<<…>>>`), который не зависит от реестра; там же `SanitationRemoval`/`ThreadSanitationPlan`
(оба слоя сходятся на доменном типе — инфраструктуре импортировать `application` запрещено).
`services/history_sanitation.py` — `plan` (без записи) и `apply` (адресное удаление по id;
реплика без id останавливает прогон до первого `DELETE`), отчёт `removed_count` + `by_reason`
со всеми тремя ключами и без текста реплик. `infrastructure/memory/sanitation_backup.py` —
бэкап полного текста в `artifacts/history-backup/` **до** удаления, имя файла не зависит от
содержимого. `scripts/clean_thread_history.py` — `--dry-run` по умолчанию, `--apply` пишет
бэкап, удаляет и пишет audit-событие `dialog_history.sanitized` с одними числами.
`scripts/history_sanitation_registry.json` пуст по умолчанию: точные продовые строки
вписывает владелец, выдумывать их нельзя (055). Тесты: `tests/unit/test_history_sanitation_policy.py`
(12), `tests/golden/test_history_sanitation.py` (6). Порядок §11 Q2 соблюдён: строгий валидатор
на чтении включается **после** прогона `--apply` на проде, и это отдельный шаг выкатки.

**Статус (Wave 14, 2026-11-19).** Formatter — writer прямого ответа — переведён на живые
реплики: `build_formatter_dialog_messages` (`application/agents/formatter/parsing.py`) отдаёт
`tuple[Message, ...]` в `PromptAssemblyParts.dialog_messages`, а `dialog_history` удалён из
`<formatter_input>`-пейлоада (история больше не строка JSON). Три прежних свойства сохранены
явно, а не «по памяти»: история нужна только без черновика воркера; при вложениях и социальном
синтезе остаются только реплики пользователя (прошлый ответ ассистента о другом файле не
становится задачей хода); лимит `FORMATTER_DIALOG_MAX_CHARS` применяется к **целым** репликам
(`limit_history_messages`), а посимвольная обрезка `FORMATTER_DIALOG_PER_TURN_MAX_CHARS`
удалена вместе с константой. §9 DoD закрыт golden-кейсом
`tests/golden/test_turn_message_assembly.py`: итоговый `messages[]` хода «сделай полный разбор
файла заявка» после санации — ровно 4 типа ролей, ноль `<<<`, ноль тестовых промптов, ни одна
реплика не заканчивается «…»; там же проверено, что writer видит историю ролями. Тесты:
`tests/unit/test_formatter_payload_budget.py` (10).

Осталось (следующая волна этой же спеки):
1. Adoption `build_messages` в живом ходе: собрать `persona` (промпт пути), `facts`
   (`memory_recall.load_profile`), `history` (`history_messages` + `limit_history_messages`),
   `tool_results` (чтение вложений) и передать в `PromptAssemblyParts.dialog_messages` —
   с golden-кейсом «turn messages for real thread» (§9 DoD).
   — **закрыто (Wave 15, 2026-11-19, `TurnContext`):** см. статус ниже; `build_messages` —
   контрактный выход `to_prompt_assembly`, wire собирается тем же владельцем.
2. Перевести остальных агентов (analyst, coder, text_ingestor, memory_keeper, critic,
   context_enricher) на `dialog_messages` и удалить `as_prompt_block` вместе с посимвольной
   обрезкой (`turns.py:133`).
   — **закрыто (Wave 21, 2026-11-19):** см. статус ниже.

**Статус (Wave 15, 2026-11-19).** Живой путь получил единственного владельца контекста хода:
`application/services/turn_context.py::TurnContext` — чистые данные (персона, вопрос, факты,
история, tool-результаты, `TurnState`) и два выхода, а не две сборки:

* `to_prompt_assembly(persona=...)` → `build_messages` (контракт/golden): роль каждой реплики
  проходит `Message` (I4), бюджет закрывается заглушками (I5). Без измеренного `TurnState`
  метод падает до модели — угадывать документ хода нельзя (SPEC-002 §4);
* `to_prompt_parts(...)` → `PromptAssemblyParts` (wire): персона приходит **текстом** системного
  промпта пути, `KNOWN FACTS`/`PROFILE (UNCONFIRMED)` и `ACTIVE DOCUMENT` — секциями
  context-тира, история — живыми репликами. Почему текст: живой промпт документирует закрытый
  протокол `<<<…>>>`, а запрет маркера в `Message` относится к репликам диалога, а не к
  инструкции пути.

`PromptAssemblyParts` получил `known_facts_block`, `profile_inferred_block` (D4b: два банка
фактов, у каждого свой заголовок) и `turn_state_block` (заголовки внутри блоков — владелец
разметки один: `render_fact_blocks`/`render_active_document`; сборка вставляет их после
`thread meta`/skills и перед `memory hints`, порядок совпадает с `build_messages`). Formatter собирает промпт через `build_formatter_prompt_parts`
(`application/agents/formatter/parsing.py`) в обоих путях — schema_first и legacy; пейлоад и
wire не изменились. Живые источники: профиль — `load_profile` в `formatter_node`
(детерминированный `list_entries`, один на ход, только при `use_memory`), состояние хода —
новый канал `AgentGraphState.turn_state`, который `IntentGraphRunner` проецирует из уже
загруженной строки сессии (`turn_state_session_repo.project_turn_state`, один владелец
проекции). Запись состояния по-прежнему одна и в конце хода — её делает `TurnStateService`
при появлении резолвера (SPEC-002); здесь состояние только читается.
Тесты: `tests/contract/test_turn_context.py` (7), `tests/unit/test_formatter_turn_context_wiring.py`
(4), golden — три новых кейса в `tests/golden/test_turn_message_assembly.py` (блоки в живом
промпте, сборка владельцем, битый профиль → молчание).

**Статус (Wave 21, 2026-11-19).** Последний потребитель текстового блока переведён, метод удалён.
Измерено фактом: из шести агентов списка окно диалога получал только `Contextualizer` —
`AnalystInput`, `CoderInput`, `CriticInput`, `MemoryKeeperInput`, `TextIngestorInput` и
`ContextWeaverInput` (`domain/agents/`) поля `dialog_window` не имеют вовсе и собирают промпт из
`ContextPacket`, поэтому «переводить» у них было нечего; менять их контракт в этой волне значило
бы добавить им новый источник контекста, а это отдельное изменение поведения.

`Contextualizer` (`application/agents/context_enricher/continuation/agent.py`) больше не кладёт
строку `dialog_history` в пейлоад: история идёт в `PromptAssemblyParts.dialog_messages` как
`limit_history_messages(history_messages(window), max_chars=prompt_budget.dialog_max_chars)`.
Подсказки памяти не дублируются в истории — у них свой канал `memory_hints`; пин, выпавший из
окна, моделируется `system`-репликой с origin `memory_facts` (это факт о пользователе, а не его
речь, I4), а после коррекции добавляется `system`-реплика `correction_guard` (новый origin;
раньше это была первая строка текстового блока). История диалога по-прежнему санируется
**до** агента: `agent_bridge._dialog_window_json` применяет `DialogCorrectionPolicy`, поэтому
guard в живом пути не дублируется — политика применена один раз.

`DialogTurnWindow.as_prompt_block` удалён; вместе с ним ушли посимвольные кэпы
(`MemoryPromptBudget.per_turn_max_chars`, `user_turn_max_chars`) и обрезка «…» посреди реплики
(I5). Единственный оставшийся prod-потребитель (`evals/product_quality/generator.py`) переведён
на `render_history_block(history_messages(window), max_chars=8_000)`. Промпт пути обновлён:
история описана как сообщения, а не как поле JSON → пин `contextualizer.system` пересчитан
(`scripts/refresh_prompt_pins.py --write`, `changed_on=2026-11-19`).

Тесты: `tests/golden/test_contextualizer_messages.py` (2 — роли вместо строки, целые реплики,
коррекции), `tests/contract/test_history_messages.py` +5 (пины как `memory_facts`, guard,
дедуп/кап), `tests/unit/test_memory_budget.py` (переписан на контракт целых реплик),
`tests/unit/test_dialog_memory.py`, `tests/unit/test_dialog_correction_policy.py`,
`tests/eval/test_dialog_identity_pin_recall.py`, `tests/eval/test_memory_spine_eval.py`.

Пункт 1 прошлого списка (запись `TurnState` в конце хода вместе с adoption резолвера) закрыт
в SPEC-002 Wave 19: запись делает `TurnStateService` в конце хода на обоих входах, здесь
состояние только читается.

Осталось (следующая волна этой же спеки):
1. Прогон санации на проде; строгий валидатор на чтении истории включается только после него
   (§11 Q2). — **код и гейт готовы (Wave 27/28):** `--verify-clean` (exit 0 только при полном
   скане и нуле планов), порядок в `docs/runbook.md` §7.3; сам `--apply` остаётся
   деструктивной операцией оператора (HITL).
2. Компакция остаётся последним местом с посимвольной логикой обрезки в рантайме (I5-шов в
   `docs/slo.md`, строка SLO-B5).
   — **закрыто (Wave 28, 2026-11-19):** `dialog_compact_summarizer` больше не режет
   `dialog[:120_000]` — map-reduce по целым репликам (`chunk_dialog_messages`, `pack_items`);
   `CompactPolicy.extractive_summary` набирает голову/хвост целыми репликами, не поместившуюся
   реплику (в том числе новейшую) заменяет измеренная пометка `OVERSIZED_TURN_NOTE` — та же
   норма, что у `render_history_block`. Тесты: `tests/unit/test_compact_message_boundaries.py` (9).

## 11. Открытые вопросы

1. Реестр тестовых промптов: файла `tests/fixtures/prompts.json` в `dev` нет. Нужен новый
   `scripts/history_sanitation_registry.json` (список строк + причина) или реестр из
   `tests/fixtures/`. Без реестра скрипт будет эвристикой — запрещено.
   — **решено (Wave 0, 2026-11-18):** новый файл `scripts/history_sanitation_registry.json`,
   запись = `{"string": ..., "reason": ..., "why_not_pattern": ..., "added": "YYYY-MM-DD"}`.
   Реестр в `tests/fixtures/` отклонён: санация — операция над продовыми данными, её вход не
   является тестовой фикстурой. Эвристика отклонена (055).
2. Строгий валидатор на **чтении** истории означает: до прогона санации продовые треды
   сломают сборку. Порядок обязателен: санация → валидатор; подтвердить окно применения.
   — **решено (Wave 0, 2026-11-18):** строгость на записи включается сразу (новые сообщения
   валидны по построению и прод не ломают), строгость на чтении — после прогона санации с
   отчётом `scripts/history_sanitation_registry.json` → applied. Env-флаг для обхода чтения не
   вводится (055: молчаливое отключение гейта запрещено); дата включения чтения фиксируется в
   этой же строке при выкатке.

## 12. Промпт для Cursor

```
Прочитай AGENTS.md, .cursor/rules/000-answer-constitution.mdc и docs/specs/SPEC-003.md.
Реализуй спеку целиком: контракты → тесты → код → телеметрия → docs.
Запрещено: менять тесты/пороги, удалять реплики ради чередования, чистить историю
по подстроке без реестра, обходить инварианты.
Сначала покажи план и список сигнатур. После реализации: вывод pytest,
итоговый messages[] реального хода, diff-объяснение построчно (я junior).
```
