# SPEC-001 · Доказательства и честный статус воркера

| | |
|---|---|
| Инварианты | I1 (`success ⇒ findings > 0`), I3 (цитата дословна) |
| Волна | P0-1 |
| Зависит от | — |
| ADR | 0009 (supervisor/workers), 0011 (cost/observability), 0012 (quality evals) |
| Статус | `evidence.py` + `verify_quotes` + продюсер `evidence_measure` + `findings` в контракте LLM (researcher synthesis) в `dev`; I1 и I3 ратифицированы |

## 1. Проблема и что ломается сейчас

```
agent.worker.execution findings_count=0 status=success confidence=1.0    # turn 6b5b4f89
agent.worker.execution findings_count=0 status=success confidence=0.95   # 23/23 прогонов
agent.handoff from_node=quality_revision to_node=researcher reason=reason_only
```

Воркер отрапортовал успех без единой находки, а цикл ревизий пошёл на второй круг
без новых данных. Ответ пользователю при этом выглядел уверенным: `confidence` взят
из самооценки LLM, а не из покрытия.

Причина слоя: `orchestration/nodes.py::_record_worker_execution` принимает свободный
payload воркера и не проверяет связку «статус ↔ доказательства». Номера строк в `dev`
сдвигаются — искать по имени функции (`rg "_record_worker_execution"`).

## 2. Scope

- `src/palatium_ai/domain/agents/evidence.py` (новый) — `Evidence`, `Finding`, `Coverage`, `WorkerResult`.
- `src/palatium_ai/application/services/evidence_verifier.py` (новый) — I3-проверка цитат.
- `src/palatium_ai/application/orchestration/nodes.py` — `_record_worker_execution`, цикл `quality_revision`.
- `src/palatium_ai/application/orchestration/selectors.py` — `decide_after_worker`.
- `tests/invariants/test_i1_success_requires_findings.py`, `test_i3_quote_verbatim.py`.
- `tests/contract/test_worker_result_schema.py`, `test_confidence_deterministic.py`.

## 3. Вне scope

- Новые агенты и узлы графа (нужен ADR, 000).
- Изменение схемы `memory.entries`, промптов MemoryKeeper.
- Переписывание `nodes.py` целиком (это SPEC-004).

## 4. Контракты

```python
# src/palatium_ai/domain/agents/evidence.py
from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

CoverageUnit = Literal["page", "sheet", "paragraph", "section"]


class CoverageWeights(BaseModel):
    """Веса слагаемых confidence — приходят из `policy.yaml` (SPEC-004), не из кода."""

    model_config = ConfigDict(frozen=True)

    evidence: float = Field(ge=0.0, le=1.0)
    coverage: float = Field(ge=0.0, le=1.0)
    requirements: float = Field(ge=0.0, le=1.0)

    @model_validator(mode="after")
    def _sums_to_one(self) -> CoverageWeights:
        total = self.evidence + self.coverage + self.requirements
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"веса confidence должны суммироваться в 1.0, получено {total}")
        return self


class Evidence(BaseModel):
    model_config = ConfigDict(frozen=True)

    attachment_id: UUID
    page: int | None = Field(default=None, ge=1)
    locator: str | None = None  # "п.3.2" | "Лист1!B7" | "абз.4"
    quote: str = Field(min_length=8, max_length=2000)


class Finding(BaseModel):
    model_config = ConfigDict(frozen=True)

    claim: str = Field(min_length=1)
    kind: Literal["fact", "risk", "violation", "recommendation", "gap"]
    evidence: tuple[Evidence, ...] = Field(min_length=1)
    legal_basis: str | None = None
    requirement_ids: tuple[str, ...] = ()


class Coverage(BaseModel):
    """Измеренное покрытие. Заполняет **ридер** (`safe_text`/парсер), не LLM."""

    model_config = ConfigDict(frozen=True)

    unit_kind: CoverageUnit  # обязателен: без него "4 из 4" не значит ничего
    units_total: int | None = Field(default=None, ge=0)  # None = размер неизвестен
    units_read: int = Field(ge=0)
    findings_total: int = Field(ge=0)
    findings_with_evidence: int = Field(ge=0)
    requirements_total: int = Field(ge=0)
    requirements_met: int = Field(ge=0)

    @model_validator(mode="after")
    def _bounded(self) -> Coverage:
        if self.units_total is not None and self.units_read > self.units_total:
            raise ValueError("units_read не может превышать units_total")
        if self.findings_with_evidence > self.findings_total:
            raise ValueError("findings_with_evidence не может превышать findings_total")
        if self.requirements_met > self.requirements_total:
            raise ValueError("requirements_met не может превышать requirements_total")
        return self

    def confidence(self, weights: CoverageWeights) -> float:
        """Детерминированный evaluator (030 п.4): самооценка LLM запрещена.

        Правила знаменателей — §4.1. Ранние выходы стоят первыми: ноль обязан быть
        результатом правила, а не следствием арифметики над пустыми слагаемыми.
        """
        if self.findings_total == 0:
            return 0.0
        if self.units_total == 0:
            return 0.0

        axes: list[tuple[float, float]] = [
            (weights.evidence, self.findings_with_evidence / self.findings_total),
        ]
        if self.units_total is not None:
            axes.append((weights.coverage, self.units_read / self.units_total))
        if self.requirements_total > 0:
            axes.append((weights.requirements, self.requirements_met / self.requirements_total))

        measured_weight = sum(weight for weight, _term in axes)
        if measured_weight <= 0.0:
            return 0.0
        return round(sum(weight * term for weight, term in axes) / measured_weight, 4)


class WorkerResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: Literal["success", "partial", "no_evidence", "needs_clarification", "failure"]
    findings: tuple[Finding, ...] = ()
    missing: tuple[str, ...] = ()
    coverage: Coverage  # НЕ из LLM: подставляется узлом из метаданных ридера

    @model_validator(mode="after")
    def _fail_closed(self) -> WorkerResult:
        if self.status == "success" and not self.findings:
            raise ValueError("I1: success requires >=1 finding")
        if self.status in {"no_evidence", "needs_clarification"} and not self.missing:
            raise ValueError("missing[] обязателен для честного отказа")
        return self
```

### 4.1. Правила знаменателей `confidence`

Формула — взвешенное среднее по **измеримым** осям, нормированное на сумму весов этих осей:

```
e = findings_with_evidence / findings_total      (всегда есть, если findings_total > 0)
p = units_read / units_total                     (есть, только если units_total — целое > 0)
r = requirements_met / requirements_total        (есть, только если requirements_total > 0)

confidence = (w_e·e + w_p·p + w_r·r) / (w_e + w_p + w_r)     # суммы — по присутствующим осям
```

Знаменатель, равный нулю, — это **факт о данных**, а не значение. Поэтому каждая ось имеет
своё правило, и «`0 из 0`» никогда не подставляется как `0/1 = 0` (иначе отсутствие данных
наказывает ответ, а присутствие данных без доказательств — поощряет):

| Измерение | Правило | Значение |
|---|---|---|
| `findings_total == 0` | законный ноль, ранний выход | `0.0` |
| `units_total == 0` | измеренный пустой документ, ранний выход | `0.0` |
| `units_total is None` | ось покрытия **исключается**, вес переносится на остальные | перенормировка |
| `requirements_total == 0` | ось требований **исключается**, вес переносится на остальные | перенормировка |

- `findings_total == 0` — утверждение о доказательствах, а не о прочитанном объёме. Ход без
  единой подтверждённой находки не имеет о чём быть уверенным, даже прочитав всё; поэтому
  ноль возвращается **до** арифметики, и покрытие не может «проголосовать» за него.
- `units_total == 0` — измеренная пустота: текста, который можно было проверить, нет,
  поэтому остальные оси не могут засвидетельствовать документ. Это сильнее прежнего
  поведения (`p = 0`, потолок `0.7`): потолок всё ещё был уверенностью в пустоте.
- `units_total is None` — ридер не смог измерить размер; неизмеренное слагаемое не несёт
  информации, и его вес распределяется между осями, которые действительно измерены.
- `requirements_total == 0` — парсер требований не нашёл списка требований. Источник этого
  числа — **парсер**, а не payload модели: `requirements_met` из ответа LLM не принимается
  (иначе модель сама себе выставляет `2 из 2` и обходит I1 через эту ось). `0` здесь значит
  «требований не предъявляли», а не «ни одного не выполнили», поэтому ось исключается.
- Веса `w_e, w_p, w_r` **инжектятся** из `policy.yaml` (SPEC-004); в коде вызова литералов нет,
  `Coverage.confidence(weights)` получает их параметром. Проверяется тестом на подмену строки
  таблицы: изменение весов обязано изменить число.
- Если сумма весов измеримых осей равна нулю (политика измеряет только ту ось, которую
  измерить не удалось), возвращается `0.0`, а не `ZeroDivisionError`: битая строка политики
  не должна убивать ход, и `0.0` — честное значение, ничего не проверено.

Отрицательный результат — «нарушений не выявлено» — выражается **положительными** findings
`kind="fact"` или `kind="gap"` с цитатами о том, что именно проверено, а не пустым списком:
`WorkerResult` отклоняет `success` без findings (I1), а `Finding.evidence` требует ≥1 цитату.
Пустой список не отличает «проверено, чисто» от «не смотрели», поэтому чистый комплаенс-результат
— это находка с цитатой и `confidence = 1.0`, а не `findings=[]`.

Почему `ConfigDict`, а не `class WorkerResult(BaseModel, frozen=True)`: в Pydantic v2
class-kwargs **работают** (проверено на 2.14.1 — см. §6). `ConfigDict` выбран ради явности:
настройка модели видна одной строкой и не выглядит как параметр класса, которого в v1 не было.

`units_total: int | None` — потому что у docx без пагинации и у XLSX с невычисленной
размерностью «всего страниц» не существует. `None` — честное «размер неизвестен»,
и оно исключает ось покрытия; `0` — измеренный пустой документ, и он обнуляет весь
`confidence`, а не только слагаемое покрытия (§4.1).

```python
# src/palatium_ai/application/services/evidence_verifier.py
def normalize_for_match(text: str) -> str:
    """NFKC → collapse whitespace → casefold → ё→е. Больше ничего не меняем."""


async def verify_quotes(result: WorkerResult, texts: Mapping[UUID, str]) -> VerificationReport:
    """I3: каждая quote обязана быть подстрокой normalize_for_match(texts[attachment_id]).

    Несовпавшая finding удаляется. Если после удаления findings пусто —
    статус понижается до no_evidence/missing, НЕ остаётся success (I1).
    """


class QuoteCheck(BaseModel):
    """Одна проверенная цитата. ``reason`` — код причины, не текст цитаты."""

    model_config = ConfigDict(frozen=True)

    finding_index: int = Field(ge=0)
    attachment_id: UUID
    matched: bool
    reason: str


class VerificationReport(BaseModel):
    """Очищенный результат + построчный отчёт: что удалено и почему."""

    model_config = ConfigDict(frozen=True)

    result: WorkerResult  # уже без несовпавших findings, статус понижен при необходимости
    checks: tuple[QuoteCheck, ...]
```

Шов I2 читает именно очищенный `result`, а не сырой выход воркера: `grounding="required"`
без подтверждённых findings — это `clarify`/`honest_refusal`, а не проза.

```python
# src/palatium_ai/application/orchestration/selectors.py
AnswerDisposition = Literal["answer", "revise", "clarify", "honest_refusal"]


def decide_after_worker(result: WorkerResult | None, *, grounding: GroundingMode) -> AnswerDisposition:
    """I2: при grounding="required" и пустых findings — clarify|honest_refusal, никогда answer.

    Это ветка графа (политика), а не просьба к модели в промпте: «отвечай только по файлу»
    инструкцией не проверяется. ``revise`` шов не возвращает: повтор без нового evidence —
    ровно тот цикл, который запрещает §6; потолок ревизий принадлежит Critic.
    """
    if grounding != "required":
        return "answer"
    if result is None:
        return "answer"  # «не измерено» ≠ «нет evidence» (I7)
    if result.findings:
        return "answer"
    if result.status == "needs_clarification":
        return "clarify"
    return "honest_refusal"
```

Узел `researcher` пишет типизированное последствие (`requires_clarification` /
`refusal_reason`) — роутер в LangGraph обязан оставаться чистым. Ребро `route_after_worker`
отправляет отказ сразу в `formatter`: модель не получает второго шанса пересказать
неподтверждённое утверждение. Кларификация сохраняет прежний путь через Critic
(`route_after_critic` и так завершает ход на Formatter).

Источник `texts[...]` — тот же `safe_text`, по которому работает координатное пространство
цитат ([source-citation-highlight.md](../source-citation-highlight.md)): проверка по другому
нормализованному тексту ломает `citation-locate` и даёт ложные «галлюцинации».

## 5. Изменения в существующем коде

- `_record_worker_execution` принимает `WorkerResult`; логирует `findings_count`,
  `coverage.*` и `confidence` **из `Coverage.confidence(weights)`** с
  `confidence_source="coverage"`. Веса берутся из `policy.yaml` (SPEC-004), не из кода.
- Синтез по документу (модель пересказывает, а не возвращает тело файла) обязан прислать
  `findings: [{"claim", "quote"}]` — цитату, скопированную из фенса/результата
  `read_attachment`. Проверка — не доверие: `findings_from_claims` оставляет finding только
  если `classify_quote` вернул `verbatim` (та же проверка, что у I3). Несовпавшая цитата
  не «чинится», а удаляется; `findings_total` = сколько модель *предложила*,
  `findings_with_evidence` = сколько пережило проверку, — это и есть честный знаменатель
  evidence-терма. `page` у модели не спрашивается: страница выводится из наших же маркеров
  `[[page N]]` (`page_for_quote`), потому что угаданный номер — ложный якорь.
- Длинный документ читается частями, поэтому evidence рождается на **map-шаге**: reduce видит
  только заметки и физически не может процитировать тело. Цитаты из заметки проверяются против
  того среза (`body[chunk.start:chunk.end]`), который модель действительно читала, — проверка
  против целого тела приняла бы цитату из части, которой модель не видела. `findings_total`
  считает и map-, и reduce-предложения: три подтверждённых факта из восьми предложенных — это
  3/8, а не 1.0.
- Измерение выполняется там, где в руках **полный** текст (`synthesize_mcp_output`), и едет
  на `ResearcherOutput.measured`. `evidence_excerpt` ограничен по длине, а при чтении частями
  заменён заметками, поэтому измерение по нему сделало бы I3 декоративным. Мост берёт
  `parsed.measured`, если он есть, и не пересчитывает по обрезку.
- `Coverage` собирает узел из **метаданных ридера** (`safe_text`: `unit_kind`,
  `units_total`, `units_read`) и из `verify_quotes` (`findings_*`). Поле `coverage`
  в ответе LLM не читается вовсе: если модель его прислала, оно отбрасывается, а факт
  подмены пишется событием `coverage.source_rejected` (тест —
  `tests/contract/test_coverage_not_from_llm.py`). Иначе воркер «сам себе» ставит
  `units_read == units_total` и получает `confidence=0.8` без чтения документа.
- Единственное основание сказать пользователю «файл пуст / нет содержимого» —
  `units_total == 0 and units_read == 0` (связка с I7, где тот же смысл через
  `chars_read == 0`). Любой другой случай — `partial` с `missing[]`, а не диагноз о файле.
- `selectors.py::decide_after_worker(result, grounding)` — чистая функция с контрактом выше;
  узел `researcher` применяет её к `result.worker_result` и пишет `refusal_reason`, ребро
  `route_after_worker` уводит отказ в `formatter` (см. §4).
- Цикл `quality_revision` продолжается только при новом evidence или новом требовании;
  потолок — `policy.max_revisions` (SPEC-004, по умолчанию 1).

## 6. Решения и основания

| Решение | Основание | Отвергнутая альтернатива |
|---|---|---|
| `WorkerResult` — pydantic-модель, инвариант I1 в `model_validator` | Fail-closed на границе (030.8, 035), а не проверка в узле | Проверка `if not findings` в `nodes.py` — забывается в новом узле |
| `confidence` только из `Coverage.confidence(weights)` | 030 п.4 разрешает детерминированный evaluator; самооценка LLM — источник 0.95 при пустом результате | logprobs провайдера — недоступны на шлюзе |
| Цитаты проверяются в сервисе, не в модели | Модели нужен доступ к тексту вложений (I/O) — в domain его быть не может (000) | Валидатор в `Evidence` с глобальным кэшем текстов |
| `Evidence.quote` минимум 8 символов + проверка вхождения в верификаторе | 20 отсекало легитимные короткие нормы («не допускается» — 14 символов, «запрещено» — 9), а от случайного совпадения служебных слов защищает не длина цитаты, а единственность вхождения в `safe_text` | `min_length=20` (теряются короткие нормы) или `min_length=1` (проходит совпадение служебных слов) |
| `model_config = ConfigDict(...)`, а не `class X(BaseModel, frozen=True)` | Class-kwargs в Pydantic v2 **работают** — проверено на 2.14.1 (`class A(BaseModel, frozen=True)` создаёт frozen-модель, `extra="forbid"` тоже принимается). `ConfigDict` выбран не из-за несовместимости, а ради явности: настройка видна строкой и не выглядит как аргумент класса из v1 | Оставить class-kwargs «как в черновике» |
| `Coverage` заполняет ридер, а не LLM | Покрытие — измерение, а не утверждение модели: LLM, вернувшая `units_read == units_total`, обнуляет весь смысл `confidence` (I12: порог нельзя обойти данными) | Валидировать `coverage` из ответа LLM диапазонами — так подмена остаётся валидной |
| `units_total: int \| None`, перенормировка при `None` | У docx/XLSX «всего страниц» может не быть; `None` — измеренная неизвестность, неизмеренная ось не голосует. `0` — измеренная пустота: текста, который можно было проверить, нет, поэтому `0.0`, а не потолок из оставшихся осей | Один `int` с sentinel `-1`; перенормировка при `0` (пустой файл получает `0.7` за «прочитан целиком») |
| `requirements_total == 0 ⇒` ось требований исключается, вес перенормируется | «0 из 0 требований» — это «требований не предъявляли», а не «ни одного не выполнили»; считать `0/1 = 0` значит штрафовать ответ за отсутствие данных. Источник числа — парсер требований | `max(requirements_total, 1)` — тихий ноль и потеря веса 0.2 |
| `findings_total == 0 ⇒ confidence = 0.0` — правило домена (SPEC-007 дефект ③) | Ноль — это утверждение о доказательствах, а не о прочитанном объёме: ход без единой подтверждённой находки не имеет о чём быть уверенным, даже прочитав всё. Терминальный писатель обязан брать ноль отсюда, а не ставить литерал | Литерал `confidence = 0.0` в `writer.py` (нарушает 030 п.4 и врёт для честного выхода с 5 находками) |
| Сужение до `findings_total == 0 **и** requirements_total == 0` **отклонено владельцем** | Контрпример: `findings_total=0, findings_with_evidence=0, units_total=10, units_read=10, requirements_total=2, requirements_met=2`, веса `0.5/0.3/0.2` ⇒ `0.5·0 + 0.3·1 + 0.2·1 = 0.5`. Половина уверенности при **нуле** доказательств, причём `requirements_met` — число из payload, то есть модель сама себе ставит `2 из 2` и обходит I1 через `requirements_met` | Дать 0.5 «потому что требования измерены» |
| `unit_kind` обязателен | «4 из 4» без единицы измерения — не метрика: страница, абзац и лист дают разные выводы о покрытии | `unit_kind` со значением по умолчанию `"page"` — тихо врёт для XLSX |
| Веса `confidence` из `policy.yaml` | Порог — продуктовое решение (SPEC-004), а не константа в домене; смена весов не должна требовать правки кода (055). Тест подменяет строку таблицы и требует другое число | Константы `0.5/0.3/0.2` в `evidence.py` |
| «Нарушений не выявлено» — это finding `kind="fact"/"gap"` с цитатой | Пустой список не отличает «проверено, чисто» от «не смотрели»; I1 и `Finding.evidence` уже запрещают пустой `success`, поэтому чистый результат — положительная находка о проверенном, и она даёт `1.0` | `findings=[]` + `status="success"` (неотличимо от «не читал» и обнуляется правилом `findings_total == 0`) |

## 7. Gherkin

```gherkin
Feature: I1/I3 — воркер не может отрапортовать успех без доказательств

  Scenario: Пустой результат при обязательном grounding
    Given ход с grounding="required" и resolved_attachment=None
    When воркер возвращает findings=[]
    Then WorkerResult.status ∈ {"no_evidence","needs_clarification"}
    And ответ пользователю — clarify или honest_refusal
    And в ответе нет фраз "файл пуст", "поврежден", "no relevant content"

  Scenario: Попытка выдать success без находок
    When LLM возвращает {"status":"success","findings":[]}
    Then pydantic отклоняет payload
    And harness делает ровно 1 повтор с repair-подсказкой
    And при повторном провале статус = "failure" без прозы пользователю

  Scenario: Галлюцинированная цитата
    Given текст вложения не содержит фразу "штраф 10% в день"
    When finding содержит evidence.quote="штраф 10% в день"
    Then verify_quotes помечает matched=false
    And finding исключается из ответа
    And метрика hallucinated_citation_rate инкрементируется

  Scenario: Все цитаты отброшены
    Given все findings не прошли verify_quotes
    Then статус понижается до no_evidence, а не остаётся success (I1)

  Scenario: Confidence не с потолка
    Given unit_kind="page", units_total=4, units_read=4,
          findings_total=5, findings_with_evidence=4 (одна цитата отброшена verify_quotes),
          requirements_total=2, requirements_met=1
    And weights из policy.yaml = {evidence: 0.5, coverage: 0.3, requirements: 0.2}
    Then confidence == 0.8

  Scenario: Известный пустой документ
    Given unit_kind="page", units_total=0, units_read=0
    And findings_total=1, findings_with_evidence=1, requirements_total=1, requirements_met=1
    Then confidence == 0.0 по правилу `units_total == 0` (ранний выход)
    And только в этом случае допустима фраза "файл пуст" (I7)

  Scenario: Ни одной подтверждённой находки
    Given findings_total=0 (что бы ни было прочитано и какие бы требования ни были сняты)
    Then confidence == 0.0 по правилу домена Coverage.confidence
    And терминальный писатель берёт это число из Coverage, а не из литерала

  Scenario: Отклонённое сужение правила нуля
    Given findings_total=0, findings_with_evidence=0,
          units_total=10, units_read=10, requirements_total=2, requirements_met=2
    And weights = {0.5, 0.3, 0.2}
    Then правило «0.0 только если И findings, И requirements пусты» дало бы 0.5
    But shipped-правило (SPEC-001 §6) возвращает 0.0

  Scenario: Размер документа неизвестен
    Given units_total=None, units_read=0,
          findings_total=1, findings_with_evidence=1,
          requirements_total=2, requirements_met=1
    And weights = {evidence: 0.5, coverage: 0.2, requirements: 0.3}
    Then ось покрытия исключается, и (0.5·1 + 0.3·0.5) / 0.8 == 0.8125
    And сообщение "файл пуст" запрещено: размер не измерен

  Scenario: Требований не предъявляли
    Given requirements_total=0 (парсер требований не нашёл списка)
    And findings_total=2, findings_with_evidence=2, units_total=4, units_read=4
    Then ось требований исключается, и (0.5·1 + 0.3·1) / 0.8 == 1.0
    And «0 из 0» не читается как провал

  Scenario: Чистый комплаенс-результат
    Given проверка не выявила нарушений
    Then результат — finding kind="fact"/"gap" с цитатой о проверенном, а не findings=[]
    And WorkerResult.status == "success", confidence == 1.0
    And пустой список findings неотличим от «не смотрели» и даёт 0.0

  Scenario: LLM подставляет coverage
    When LLM возвращает coverage с units_read == units_total при непрочитанном файле
    Then покрытие берётся из ридера, значение LLM отбрасывается
    And событие coverage.source_rejected инкрементируется
    And confidence пересчитывается по измеренному покрытию

  Scenario: Ревизия без новых данных
    Given quality_revision не добавил evidence и требований
    When граф собирается идти в researcher повторно
    Then переход запрещён, revisions_count не растёт
```

Черновик показывал в сценарии confidence `0.9` при `findings 5 из 5`. Проверка арифметики:
`0.5*1 + 0.3*1 + 0.2*0.5 = 0.9`, то есть `0.9` — верное значение для **пяти** подтверждённых
находок, а `0.8` — для четырёх из пяти (`0.5*0.8 + 0.3*1 + 0.2*0.5 = 0.8`). Ожидание
владельца (`0.8`) сохранено, вход сценария приведён к нему: одна находка отброшена
`verify_quotes` (I3) — это и есть типичный ход. Порог не двигался.

## 8. Тесты

- `tests/invariants/test_i1_success_requires_findings.py` — отказ конструктора + отказ узла.
- `tests/invariants/test_i3_quote_verbatim.py` — подстрока после `normalize_for_match`.
- `tests/contract/test_worker_result_schema.py` — все статусы, `missing[]` для отказов,
  `unit_kind` без значения по умолчанию, `units_read > units_total` отклоняется.
- `tests/contract/test_confidence_deterministic.py` — четыре правила знаменателей (§4.1):
  `findings_total=0` ⇒ `0.0` (и пересчёт отклонённого контрпримера `0.5`),
  `units_total=0` ⇒ `0.0`, `units_total=None` ⇒ перенормировка без покрытия,
  `requirements_total=0` ⇒ перенормировка без требований; чистый комплаенс-результат
  (`kind="gap"` + цитата) ⇒ `success` и `1.0`; пустой `findings` не конструируется;
  сумма весов ≠ 1.0 отклоняется; базовый кейс `0.8` из §7 зафиксирован литералом ожидания.
  Мутация: удаление раннего выхода `findings_total == 0` делает тесты красными.
- `tests/contract/test_turn_budget_guard.py` — веса приходят из таблицы политики: подмена
  строки `confidence` меняет число терминального ответа; в `writer.py` нет литерала
  `CoverageWeights(...)` и `confidence=0.0`.
- `tests/contract/test_coverage_not_from_llm.py` — coverage из ответа LLM игнорируется,
  `coverage.source_rejected` растёт; подмена `units_read == units_total` не повышает confidence.
- `tests/golden/test_no_false_refusal.py` — реальный `заявка_сведения_СЭД.docx` не превращается в отказ.

## 9. Телеметрия

`agent.worker.execution` += `coverage_unit_kind`, `coverage_units_read`, `coverage_units_total`
(nullable — отдельный счётчик для «размер неизвестен»), `findings_with_evidence`,
`requirements_met`, `requirements_total`, `confidence_source`.
Новое событие `evidence.verification` — `checked`, `matched`, `dropped`;
новое событие `coverage.source_rejected` — подмена покрытия моделью.
Имена метрик — из реестра 040; свои имена в этом файле не вводятся (050).

## 10. DoD и откат

- `uv run pytest tests/invariants tests/contract -q` зелёный.
- На реальном `заявка_сведения_СЭД.docx` ≥5 findings, каждая с цитатой, найденной дословно.
  Блокер: файл содержит персональные данные и в репозиторий не кладётся, поэтому гейт
  воспроизводит **форму** трейса на синтетическом договоре той же структуры —
  `tests/golden/test_no_false_refusal.py` (4 кейса, без LLM). Прогон на реальном файле —
  ручной, вне CI; порог «≥5» не понижается и не подменяется.
- Отчёт: diff + построчное объяснение изменённой логики (пользователь — junior).
- Откат: флаг `POLICY_FAIL_CLOSED=false` — **только dev**, живёт ≤1 спринт, удаляется в P1.

## 11. Enforcement

- I1 — `model_validator`, не обходится промптом.
- I3 — `verify_quotes` в продовом пути; падение = тест `test_i3_quote_verbatim`.
- Гейт включается записью `I1`, `I3` в `tests/invariants/ratchet.json` в том же PR.

## 12. Открытые вопросы

1. ~~`Coverage.confidence(weights)` при `units_total=0`~~ — **закрыт владельцем 2026-11-18**
   и **ужесточён 2026-11-19**: `units_total == 0` ⇒ `0.0` ранним выходом (измеренный пустой
   документ: остальные оси не могут засвидетельствовать текст, которого нет). Прежнее
   «покрытие 0 и потолок 0.7» отменено: потолок всё ещё был уверенностью в пустоте.
   Перенормировка осталась только для `units_total is None` (§4.1). Правило
   `findings_total == 0 ⇒ 0.0` сохранено без сужения, контрпример к сужению — §6.
2. **Парсер требований пока не реализован** — `coverage_from_answer` ставит
   `requirements_total=0`, поэтому в живом ходе ось требований всегда исключается (а не
   штрафуется нулём). Когда парсер появится, ось включится сама, без правки `confidence`.
3. ~~`min_length=20` на цитате отсекает легитимные короткие нормы («не допускается»).~~ —
   **решено (Wave 0, 2026-11-18): `min_length=8` в модели, уникальность вхождения —
   в верификаторе.** Причина: длина не является защитой от случайного совпадения; от него
   защищает единственность вхождения нормализованной цитаты в `safe_text` (проверяется там,
   где есть текст — §4, `QuoteCheck`). `locator` (пункт/лист) остаётся предпочтительным
   якорем: при заполненном `locator` проверка уникальности не требуется.

## 12a. Фактическая проверка Pydantic (2026-11-18)

```
$ uv run --no-project python -c "..."
pydantic 2.14.1
frozen class-kwarg OK: x=1
immutable: ValidationError
extra forbid OK: y='s'
extra rejected: ValidationError
```

Вывод: `class A(BaseModel, frozen=True)` и `extra="forbid"` как class-kwargs работают.
Утверждение прежней редакции спеки («class-kwargs не поддерживаются») неверно и исправлено;
`ConfigDict` остаётся выбором по явности, а не вынужденной мерой.

## 13. Промпт для Cursor

```
Прочитай AGENTS.md, .cursor/rules/000-answer-constitution.mdc и docs/specs/SPEC-001.md.
Реализуй спеку целиком: контракты → тесты → код → телеметрия → docs.
Запрещено: менять тесты/пороги, хардкодить данные, добавлять агентов, обходить инварианты.
Сначала покажи план и список сигнатур. После реализации: вывод pytest,
diff-объяснение построчно (я junior), обновлённый DoD-чеклист спеки.
```
