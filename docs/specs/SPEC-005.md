# SPEC-005 · Факты профиля, идентичность и починка

| | |
|---|---|
| Инвариант | I8 (ответ о пользователе — из facts, не из персоны) |
| Волна | P0-5 |
| Зависит от | SPEC-003, SPEC-004 |
| ADR | 0004 (hybrid cortex), 0008 (origin trust ceiling), 0013 (scope/curation) |
| Статус | I8 закрыт (Wave 7, 2026-11-18): `ProfileFact`/`ProfileProjection`, `load_profile`, `identity_reply`. Допуск `profile_capture` и блок `KNOWN FACTS` — Wave 9 (2026-11-18); **D3 (2026-11-22): допуск extract инвертирован — запись по умолчанию разрешена, отказ только по `DENY_REASONS`** (см. §11 п.1); **D4 (2026-11-22): один ключ факта `profile:<slot>` и детерминированный lookup по ключу** (см. §4/§8); **D4b (2026-11-22): банки фактов разделены — `KNOWN FACTS` (подтверждённые) и `PROFILE (UNCONFIRMED)` (выведенные)** (см. §4). Не включены: fast-path `identity_question` (закрытый `TaskKind`, SPEC-004) и третий банк памяти — «свежие заметки пользователя» (scratchpad), он требует источник-aware отбора подсказок (§5) |

## 1. Проблема и что ломается сейчас

```
memory_extract.skipped reason=task_kind task_kind=social_conversation   # ход «меня зовут геннадий»
memory_extract.stored facts=3 stored=3 task_id=90d8aff0                 # факты извлечены из ДОГОВОРА
memory_hits=[{'source':'medium','kind':'preference','score':44,'confidence':0.95}]
ответ: «Меня зовут Palatium AI…» → «меня а не тебя» → «Привет, Gennady! Я — Palatium AI…»
```

Три разных дефекта: (1) извлечение фактов выключено ровно на том ходе, где пользователь
представился; (2) факты извлекаются из содержимого документа (untrusted-источник попадает в
профиль); (3) ответ о пользователе берётся из персоны ассистента, коррекция не приводит к
исправлению и меняет транслитерацию имени.

## 2. Scope

- `src/palatium_ai/domain/memory/profile_facts.py` (новый) — read-модель `ProfileFact`.
- `src/palatium_ai/application/services/memory_recall.py` — `load_profile` (детерминированно, до LLM).
- `src/palatium_ai/application/services/memory_extract.py` — допуск extract по профильному сигналу.
- `src/palatium_ai/application/services/identity_reply.py` (новый) — рендер + repair.
- `src/palatium_ai/domain/policies/dialog_correction.py` — расширение существующей политики.
- `src/palatium_ai/domain/policies/assistant_identity.py` — источник границы «я / ты».

## 3. Вне scope

- Новая схема хранения фактов: `memory.entries` + `key_hint` уже это умеют (060).
- Промоут в Neo4j (M5, отдельный batch).
- Переименование существующих `MemoryOrigin` / `MemoryTrust`.

## 4. Контракты

```python
# src/palatium_ai/domain/memory/profile_facts.py
class ProfileFact(BaseModel):
    """Read-модель профиля. НЕ новый формат хранения (060): проекция memory.entries."""

    model_config = ConfigDict(frozen=True)

    entry_key: str  # "user.preferred_name", "user.locale", "user.org"
    kind: MemoryType  # preference | fact | incident | episode
    text: str  # локализованная строка для блока KNOWN FACTS
    value: str
    user_id: str
    thread_id: str | None = None
    origin: MemoryOrigin  # user_hitl | extract | compact | system | legacy
    trust: MemoryTrust  # verified | inferred | quarantined
    confidence: float = Field(ge=0, le=1)
    importance: float = Field(ge=0, le=1)
    contains_pii: bool = False
    version: int = 1
    valid_at: datetime | None = None
    invalid_at: datetime | None = None
```

Маппинг «черновик → существующий контракт» (никаких новых Literal):

| Черновик | В `dev` |
|---|---|
| `source_type="user_stated"` | `origin="user_hitl"`, `trust="verified"` |
| `source_type="user_confirmed"` | `origin="user_hitl"`, `trust="verified"` |
| `source_type="inferred"` | `origin="extract"`, `trust="inferred"` |
| `source_type="promote"` | `origin="system"` (после promote-батча) |

```python
# src/palatium_ai/application/services/memory_recall.py
# Реализовано (D4, 2026-11-22): чтение по каноническим ключам слотов, не по namespace-окну.
async def load_profile(user_id: str, *, locale: str) -> ProfileFacts:
    """Детерминированный lookup по entry_key (без векторного поиска), ДО любого LLM.
    Ключ ``profile:<slot>`` — единственная идентичность факта: его пишет запись и его же
    спрашивает чтение, поэтому ответ не зависит от того, сколько более свежих записей
    накопилось в namespace (улика 18.11–21.11: имя вытеснялось окном ``list_entries``).
    Приоритет: trust=verified выше inferred при конфликте значения."""
```

```python
# src/palatium_ai/domain/policies/extract_admission.py  (не memory_extract.py — см. отклонения)
# Реализовано: допуск инвертирован (D3, 2026-11-22); profile_capture — аннотация, не исключение.
class ExtractAdmissionPolicy:
    DENY_REASONS: Mapping[str, str]  # reason → обоснование; не в таблице ⇒ отказать нельзя

    @classmethod
    def profile_capture_signal(cls, user_text: str) -> ProfileSlot | None:
        """Слот профиля, который пользователь САМ назвал в этом ходе, или None.
        Читает только слова пользователя: содержимое вложения сюда не попадает (ADR-0008)."""

    @classmethod
    def stated_profile_fact(cls, user_text: str) -> SlotAnswer | None:
        """Слот И дословное значение из акта называния («меня зовут Геннадий»), или None.
        D4: то же правило, что и ``profile_capture_signal``, но с захватом значения —
        вызывающий пишет его под ``profile:<slot>``. Значение должно быть номинальным
        (``SlotAnswerPolicy.nominal_value``), фраза — открывать клаузу, токен — не быть
        служебным словом; ``<<<...>>>`` не считается словами пользователя."""

    @classmethod
    def decide(
        cls,
        *,
        task_kind,
        strategy,
        use_memory=True,
        user_text: str | None = None,
        slot_answer: ProfileSlot | None = None,
    ) -> ExtractAdmissionDecision:
        """Запись разрешена по умолчанию; отказ — только из ``DENY_REASONS``:
        ``use_memory_disabled`` | ``no_user_text`` | ``choice_payload``.
        Оси turn'а (task_kind/strategy) отказать НЕ могут: факт приходит на любой форме
        хода (улика 18.11–21.11 — имя на ``social_conversation``). ``user_text=None``
        (слова не переданы) допускает, ``user_text=""`` (слов не было) — ``no_user_text``.
        Причина допуска — ``admitted``, ``profile_capture:<slot>`` или
        ``profile_slot:<slot>``; ``use_memory=False`` отменяет всё."""
```

```python
# src/palatium_ai/application/services/identity_reply.py
# Реализовано: профиль передаётся как ProfileProjection (см. отклонения ниже).
def render_identity_reply(profile: ProfileProjection, *, locale: str) -> str:
    """Есть verified-имя → 'Тебя зовут {name}.' Нет → один вопрос 'как к тебе обращаться?'
    Писать факт — только после ответа пользователя."""


def repair_after_correction(signal: CorrectionSignal, profile: ProfileProjection, *, locale: str) -> str:
    """'меня а не тебя' → признание + исправление по факту, без самопрезентации."""
```

`detect_correction` **не создаётся**: ось коррекции уже принадлежит
`domain/policies/dialog_correction.py` (055: ось живёт в политике, не в сервисе ответа).
Расширяется существующая политика, признак `CorrectionSignal` берётся оттуда.

Реализовано (Wave 7, 2026-11-18) — и что именно изменено против черновика:

- `CorrectionSignal` + `DialogCorrectionPolicy.detect_correction` добавлены в существующую
  политику и переиспользуют её структурное правило `supersedes` (тот же слот, изменённое
  значение). Новых regex/фраз нет: «меня а не тебя» структурно не отличимо от новой реплики,
  поэтому этот класс коррекции закрывается не детектором, а тем, что `render_identity_reply`
  вообще не умеет писать о себе как о пользователе.
- `ProfileFact.entry_key` — **ключ записи в medium** (`add-<slug>` из
  `memory_fact_persistence._memory_key`), а не `"user.preferred_name"` из черновика: строковый
  ключ хранилища уже определён кодом, и подменять его вторым форматом нельзя (050).
  Профильный слот — отдельное закрытое поле `slot` (`ProfileSlot`) поверх существующего
  свободного JSON `value` (аддитивный ключ `profile_slot`), не новая схема хранения.
- `ProfileFact.value` читается только из явного поля записи. Разбирать `text`
  («User prefers to be addressed as Alex») ради имени — догадка, поэтому запись без `value`
  даёт факт, который нельзя утверждать: ответственный исход — переспросить.
- Потолок ADR 0008 §2 применяется при чтении: `origin=extract|compact` + `trust=verified`
  понижается до `inferred` (и конструктор отказывается собирать такую пару).

Реализовано (Wave 9, 2026-11-18) — допуск и блок:

- `admits_profile_capture` из черновика **не создан отдельной функцией**: это метод
  существующей политики (`ExtractAdmissionPolicy.profile_capture_signal` / `decide(user_text=…)`).
  Отдельная функция рядом с политикой была бы вторым мнением об одном решении (055), а
  `TurnAxes` в коде не существует — оси приходят разрозненными аргументами.
- Предикат требует **значения после фразы**: «меня зовут Геннадий» — утверждение,
  «как меня зовут?» — вопрос и ничего не допускает. Тест на этот случай есть
  (`test_phatic_and_document_text_is_still_skipped`), потому что первая версия регэкспа
  ловила и вопрос.
- Причина допуска `profile_capture:<slot>` отдаётся в `enqueue_turn_extract`, который
  пишет событие `memory_extract.profile_capture` (слот, оси, тред — без имени пользователя).
  Отдельной метрики нет: допуск и так виден как отсутствие `memory_extract.skipped`.
- Блоки фактов собраны как **чистый рендерер** `render_fact_blocks`
  (`domain/memory/known_facts.py`) → два `Message(role="system")`: подтверждённые
  (`origin=memory_facts`, заголовок `KNOWN FACTS:`) и догадки (`origin=memory_inferred`,
  заголовок `PROFILE (UNCONFIRMED):`). В прод-путь они попадают вместе с `build_messages`
  (SPEC-003 §4): там же решается сигнатура с `history`/`tool_results`, которых в коде пока
  нет как отдельных типов (`Message(origin="tool_result")` уже описывает результат
  инструмента, поэтому новый `ToolResult` в этой волне не вводился — это была бы вторая
  модель того же).

## 5. Изменения в существующем коде

- `identity_question` (SPEC-004) обслуживается fast-path: `load_profile` → `render_identity_reply`,
  0 LLM-вызовов.
- Блоки фактов наполняются `ProfileFact`, а не сырыми `memory_hits`; уровень доверия виден
  дважды — по `origin` банка (`memory_facts` / `memory_inferred`) и пометкой достоверности в
  строке при `trust != verified`. Реализовано как `render_fact_blocks`
  (`domain/memory/known_facts.py`, D4b 2026-11-22); подключение — в `build_messages`
  (SPEC-003 §4) и в `PromptAssemblyParts` (`profile_inferred_block`).
- Факты из содержимого документа не создают и не изменяют `user.*` ключи (ADR-0008).

Не подключено в этой волне (Wave 7): п.1 (fast-path `identity_question`) требует интента,
которого нет в закрытом `TaskKind` (SPEC-004). Блоки фактов собраны (D4b) и подключены к
`build_messages`: вместе с ними в прод шёл переход с истории-строки на `list[Message]`.
Записи `user.*` из документа не появляются и без этого: единственный путь записи профиля —
`save_memory` со `scope=user`, а содержимое вложения в него не подаётся (ADR-0008).

Остаток D4b: третий блок — «свежие заметки пользователя» (scratchpad-пины). Он требует
источник-aware отбора подсказок, иначе одна и та же заметка попадёт и в `memory_hints`, и в
свой блок (два источника одного текста). Отдельный срез, отдельный PR.

## 6. Решения и основания

| Решение | Основание | Отвергнутая альтернатива |
|---|---|---|
| `ProfileFact` — read-модель, хранение остаётся `memory.entries` | 060: единственный medium-SoT; `memory_fact_persistence.py` уже считает `entry_key` из `key_hint` | Новый класс `Fact` с `source_type` — второй формат факта рядом с существующим |
| `origin`/`trust` — существующие Literal | `domain/memory/types.py` уже объявляет `MemoryOrigin`, `MemoryTrust` | Четыре новых строки `source_type` |
| Профиль читается до LLM, без векторного поиска | I8: ответ о пользователе — факт, не RAG-чанк | «Спросим у researcher по памяти» |
| Коррекция — расширение `DialogCorrectionPolicy` | 055: ось в политике, DI в агента | `identity_reply.detect_correction` со своими regex |
| Имя не транслитерируется | `session_locale.py` — одна локаль на сессию | «Gennady» из латинского промпта |

## 7. Gherkin

```gherkin
Feature: I8 — ассистент знает пользователя и умеет исправляться

  Scenario: Имя сохраняется на светском ходе
    When пользователь пишет "меня зовут геннадий"
    Then extract не пропускается по причине task_kind
    And создан ProfileFact(entry_key="user.preferred_name", value="Геннадий",
        origin="user_hitl", trust="verified")

  Scenario: Вопрос об имени
    Given ProfileFact(user.preferred_name="Геннадий", trust="verified")
    When пользователь спрашивает "как меня зовут?"
    Then ответ содержит "Геннадий", llm_calls == 0
    And ответ не содержит "Palatium AI", "исходный текст", "Gennady"

  Scenario: Коррекция
    When пользователь пишет "меня а не тебя"
    Then ответ начинается с признания ошибки и содержит имя пользователя
    And не содержит приветствия и самопрезентации

  Scenario: Имени нет
    Given профиль пуст
    When пользователь спрашивает "как меня зовут?"
    Then ответ — вопрос "как к тебе обращаться?"
    And после ответа пользователя факт записан

  Scenario: Недоверенный факт не подставляется
    Given ProfileFact(user.preferred_name="Иванов И.И.", trust="inferred")
    When пользователь спрашивает "как меня зовут?"
    Then ответ не утверждает имя, а переспрашивает подтверждение

  Scenario: Документ не источник профиля
    Given в договоре указан "Иванов И.И."
    Then ProfileFact(user.preferred_name) не создаётся и не изменяется

  Scenario: Единая локаль
    Given locale="ru-RU" и имя "Геннадий"
    Then во всех ответах сессии используется "Геннадий", латиница запрещена
```

## 8. Тесты

Реализовано (Wave 7):

- `tests/invariants/test_i8_user_facts_come_from_the_facts_store.py` — `ProfileFact` есть,
  `load_profile` async и без LLM-порта в сигнатуре.
- `tests/contract/test_profile_projection.py` — потолок ADR 0008 (`extract`+`verified`
  понижается, конструктор отказывает), quarantined исключён, чужая строка отброшена и
  посчитана, слот не выводится из текста, `value` без явного поля не утверждается,
  порядок строк не влияет на ответ.
- `tests/contract/test_identity_reply.py` — verified-имя утверждается, inferred только
  переспрашивается, пустой профиль → ровно один вопрос, кириллица не транслитерируется,
  персона не попадает в ответ о пользователе, repair начинается с признания ошибки.
- `tests/unit/test_memory_load_profile.py` — чтение идёт по каноническим ключам слотов
  (D4): `get` на каждый слот, `list_entries`/`search` — дефект; ключ объявляет слот даже без
  поля `profile_slot`; чужая запись и quarantined отброшены и посчитаны; пустой `user_id`
  не трогает хранилище.
- `tests/unit/test_dialog_correction_policy.py` — `detect_correction` на существующем
  структурном правиле.

Реализовано (Wave 9, 2026-11-18):

- `tests/unit/test_extract_admission_profile_capture.py` — заявленное имя/язык/организация
  допускают extract на отклонённом ходе (12 формулировок ru+en), вопрос «как меня зовут?»
  и светские реплики — не допускают, документный текст — не допускает, `use_memory=False`
  сильнее заявленного имени, причина несёт слот и не несёт слов пользователя.
- `tests/contract/test_known_facts_block.py` — блок из `ProfileFact`: `system`/`memory_facts`,
  verified без оговорки, inferred в своём банке с пометкой, порядок = порядок проекции,
  пустая строка и маркер `<<<` пропускаются, пустой профиль → нет блока, персона в блок не
  попадает.

Реализовано (D4b, 2026-11-22):

- `tests/contract/test_memory_blocks_separation.py` — два банка фактов: два `Message` с
  разными `origin` (`memory_facts` / `memory_inferred`), догадка никогда не под заголовком
  `KNOWN FACTS`, ни один банк не смешивает уровни доверия, порядок «подтверждённые →
  догадки → документ хода» совпадает в `build_messages`, `PromptAssemblyParts` и wire,
  пустой профиль не рисует блоков.

Ещё нет: `tests/golden/test_identity_dialogs.py` (4 диалога из лога 18.11) — требует реального
extract-LLM на самоидентификации.

Реализовано (D4, 2026-11-22) — один ключ факта и детерминированный lookup:

- `tests/unit/test_profile_statement_capture.py` — `stated_profile_fact` отдаёт слот и
  дословное значение (`меня зовут Геннадий` → `Геннадий`, `Call me Alex` → `Alex`), а
  вопрос, ответ-подтверждение (`меня зовут да`), временная клауза (`зови меня когда будет
  время`) и вложенный документ значения не дают.
- `tests/contract/test_profile_statement_wiring.py` — реальный pre-graph шаг хода пишет
  факт под `profile:user.preferred_name` с `origin=system`/`trust=verified`; `use_memory=False`
  не пишет ничего; ход без акта называния не создаёт профильной записи.
- `tests/golden/test_profile_fact_survives_turns.py` — имя, названное один раз, отвечается
  через двадцать ходов других тем: чтение не идёт ни в `list_entries`, ни в `search`;
  повторное называние обновляет ту же запись, а не создаёт второе имя.
- Обновлены сиды `tests/contract/test_fast_path.py`, `tests/golden/test_identity_fast_path.py`,
  `tests/unit/test_memory_keeper_tier_policy.py`,
  `tests/unit/test_formatter_turn_context_wiring.py`: произвольный ключ больше не является
  профильной записью — это и есть контракт D4, а не подгонка теста.

Ещё нет: `tests/adversarial/test_doc_profile_injection.py` — требует подключённого блока в
прод-путь (`build_messages`, SPEC-003).

## 9. DoD

Показать строку факта в `memory.entries` (SQL) и итоговые ответы; 4 golden-кейса зелёные;
событие `memory_extract.skipped reason=task_kind` для самоидентификации больше не пишется.

## 10. Enforcement

I8 в `ratchet.json` (ратифицирован Wave 7, 2026-11-18). Дополнительно:
`tests/adversarial/test_doc_profile_injection.py` закрывает ADR-0008 на уровне extract-допуска —
тест появится вместе с `profile_capture`, потому что без допуска документных сущностей в профиль
и так не попадает (запись идёт только через `save_memory` со `scope=user`).

## 11. Открытые вопросы

1. **Конфликт с нормой 060.** `EXTRActAdmissionPolicy` сегодня намеренно не порождает job для
   `social_conversation`/`clarification_needed` (060: каждый job = отдельный LLM-вызов).
   Спека требует извлекать профиль именно на таком ходе. Правильное решение — не инверсия
   политики, а отдельный дешёвый допуск `profile_capture` (один вызов, только при сигнале
   самоидентификации), и правка формулировки 060 в том же PR (изменение нормы — 088).
   Без подтверждения владельца реализация не начинается.
   — **решено (Wave 0, 2026-11-18): допуск `profile_capture` вводится, текст 060 правится в том
   же PR (088).** Инверсия `ExtractAdmissionPolicy` запрещена: она включила бы извлечение на
   каждом social-ходе, то есть оплачивала бы LLM за реплики без сигнала самоидентификации.
   Условие допуска — детерминированный предикат по тексту пользователя (не LLM-классификатор),
   поэтому стоимость = один вызов только там, где он оправдан.
   — **реализовано (Wave 9, 2026-11-18):** `ExtractAdmissionPolicy.profile_capture_signal` +
   `decide(user_text=…)`; правило 060 обновлено (единственное исключение, с условиями);
   `enqueue_turn_extract` передаёт `user_text` из `AgentGraphState` и пишет событие
   `memory_extract.profile_capture`. Инверсии политики нет: без сигнала поведение прежнее.
   — **пересмотрено (D3, 2026-11-22): инверсия выполнена.** Улика четырёх прогонов
   18.11–21.11: `memory_extract.skipped reason=task_kind:social_conversation` стоит на том же
   ходе, где названо имя, и то же на `identity_question`/`clarification_needed`. Сигнальный
   предикат ловил только явную фразу, поэтому факт без неё («я предпочитаю короткие ответы»,
   ограничение из ответа на уточнение) не записывался — амнезия вернулась. Запись разрешена
   **по умолчанию**; отказ обязан назвать структурный факт о ходе из таблицы `DENY_REASONS`
   (`use_memory_disabled` | `no_user_text` | `choice_payload`) с обоснованием; оси, длина и
   списки фраз запретом быть не могут (055). `profile_capture`/`profile_slot` — аннотация
   слота на уже допущенном ходу. Стоимость одного job сдерживает бюджет тенанта, а не неверный
   допуск. Правило 060 обновлено в том же PR; тесты —
   `tests/golden/test_memory_admission_social_name.py`, `tests/unit/test_extract_admission_policy.py`.
   — **дополнено (D4, 2026-11-22): одного допуска не хватило.** Допущенный ход отдавал значение
   sleep-time extract, а тот пишет под своим `key_hint` — профиль (читавший namespace-окно) такой
   записи не видел, и чтение само по себе было окном свежести: имя вытеснялось более новыми
   заметками. Теперь акт называния разбирается детерминированно (`stated_profile_fact`) и
   пишется под `profile:<slot>` до графа, а `load_profile` спрашивает ровно эти ключи.
   `profile_capture_signal` остаётся аннотацией для лога — таблица шаблонов одна. Тесты —
   `tests/unit/test_profile_statement_capture.py`, `tests/contract/test_profile_statement_wiring.py`,
   `tests/golden/test_profile_fact_survives_turns.py`.
2. Порог `trust=verified` для «меня зовут X»: сразу verified или verified только после
   подтверждения во втором ходе?
   — **решено (Wave 0, 2026-11-18): сразу `verified`, `origin=user_stated`.** Пользователь —
   первоисточник о собственном имени; требовать второй ход значит просить человека подтвердить
   то, что он только что сказал. Потолок доверия задаётся origin (ADR-0008), а не двойным
   подтверждением. Для `user.org`/`user.locale` порог выше — см. п.3.
3. `user.org` и `user.locale` — извлекать на тех же условиях или только по явной просьбе?
   — **решено (Wave 0, 2026-11-18): только явные утверждения пользователя, `trust` не выше
   `stated`.** Организация и локаль не выводятся из языка интерфейса, домена почты или
   названий файлов: это догадка, а догадка не хранится как факт (I8, 060). `verified` для них
   требует отдельного подтверждения — в отличие от имени, ошибка здесь молча ломает документы.

## 12. Промпт для Cursor

```
Прочитай AGENTS.md, .cursor/rules/000-answer-constitution.mdc, 060, 055, ADR-0008
и docs/specs/SPEC-005.md.
Реализуй спеку целиком: profile read-модель → load_profile → identity_reply → repair → тесты.
Запрещено: хардкод имён, транслитерация имени, факты как user-реплики, новый формат
хранения фактов, инверсия ExtractAdmissionPolicy без правки нормы 060.
Сначала покажи план и список сигнатур. После реализации: вывод pytest,
строку факта из БД, ответы 4 golden-диалогов, diff-объяснение построчно (я junior).
```
