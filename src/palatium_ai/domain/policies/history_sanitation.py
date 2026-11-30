# src/palatium_ai/domain/policies/history_sanitation.py

"""Что удаляется из транскрипта и по какой причине (SPEC-003 §11 Q1).

Три причины удаления, и каждая из них — факт о реплике, а не догадка:

* ``service_marker`` — в тексте есть служебный маркер ``<<<…>>>``. Это закрытый токен
  внутреннего протокола (HITL-возобновление, untrusted-фенсы), а не речь человека: та же
  проверка стоит в ``domain/dialog/messages.py`` на конструкторе и в ``domain/dialog/history.py``
  при переводе окна. Здесь она повторена **не как эвристика**, а как структурный признак —
  реестр для неё не нужен и не может быть нужен. Реестр лишь документирует токены и единицу
  удаления (``block``), чтобы правило не жило только в коде.
* ``fact_as_user`` — реплика дословно совпала со строкой реестра: факт о пользователе когда-то
  записали как его слова.
* ``test_prompt`` — то же совпадение с реестром, но строка — тестовая фикстура, попавшая в прод.

Почему совпадение точное: чистить историю «по подстроке» запрещено (§12 спеки, 055). Подстрока
«Геннадий» вычистила бы реплику «позвони Геннадию» — то есть стёрла бы слова пользователя,
которые он действительно сказал. Реестр — это список **точных** строк, и автор каждой строки
обязан ответить в поле ``why_not_pattern``, почему шаблон здесь не годится: если ответа нет,
значит строка не является уникальной сантехникой и ей не место в реестре.

Ша256. ``sha256`` записи — **утверждение о содержимом источника**, а не хеш текста владельца:
он считается только из строки, найденной в БД или в операторской фикстуре, и сверяется с
заявленным при ратификации (``--ratify-registry``). Поэтому «строка в реестре» и «строка,
которая реально лежит в проде» — проверяемое утверждение, а не два независимых текста.
Запись, у которой заявленный хеш не совпал ни с одной найденной строкой, — это ``drift``,
и удалять по ней нельзя (см. ``RegistryState``).

Совпадение — байт-в-байт после UTF-8, без нормализации. ``strip``/``casefold`` превратили бы
«проверь Геннадия» и «Проверь Геннадия» в одну запись, то есть удалили бы слова, которых
владелец не выбирал. Нормализация остаётся только в обнаружении (``sanitation_candidates``),
где она ничего не удаляет.

Единица удаления. У реплики есть ``unit``:

* ``line`` — удаляется ровно эта строка (факт профиля). Соседние реплики не трогаются:
  следующая реплика пользователя — его слова, а не хвост факта.
* ``pair`` — тестовая фикстура: удаляется реплика пользователя **и следующий за ней ответ
  ассистента**. Удалить только вопрос — значит оставить ответ без вопроса: диалог начинает
  читаться как «ассистент заговорил сам» (I5). Пары неполной не бывает: если следующей
  реплики нет или она не ``assistant``, фикстура не удаляется вовсе и уходит в ``suspect``.
* ``block`` — служебный маркер: удаляется реплика целиком, где бы маркер ни стоял (в одной
  строке или в многострочном блоке ``<<<UNTRUSTED_HITL_LABEL…``). Резать блок по строкам
  нельзя: остаток протокола всё равно не речь человека.

Ось «кто пишет» (журнал, бэкап, удаление) живёт в приложении и скрипте; здесь — только решение.
Pure policy: no I/O, no config reads, deterministic.
"""

from __future__ import annotations

import hashlib
import json

from collections.abc import Iterable, Sequence
from datetime import date
from typing import Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from palatium_ai.core.prompting.fences import SERVICE_MARKER
from palatium_ai.domain.memory.turns import DialogRole, DialogTurn

#: Служебные маркеры внутреннего протокола (HITL, untrusted-фенсы). Тот же токен, что в
#: ``domain/dialog/messages.py``: закрытый протокол, не список фраз.
SERVICE_MARKER = SERVICE_MARKER

#: Три токена закрытого протокола (``domain/hitl/choice_resume.py``), которые встречаются
#: в проде в двух layout: однострочном (``<<<TOKEN …>>>``) и с переводом строки
#: (``<<<UNTRUSTED_HITL_LABEL\\n…\\n<<<END_UNTRUSTED_HITL_LABEL>>>``). Это документация
#: структурного правила, а не список для точного совпадения.
MARKER_TOKENS: tuple[str, ...] = (
    "HITL_CHOICE_RESUME",
    "UNTRUSTED_HITL_LABEL",
    "END_UNTRUSTED_HITL_LABEL",
)

SanitationReason = Literal["service_marker", "fact_as_user", "test_prompt"]
"""Закрытый набор причин. Отчёт ``by_reason`` печатает ровно эти ключи."""

RegistryReason = Literal["fact_as_user", "test_prompt"]
"""Причины, которые может назвать только реестр. ``service_marker`` выводится структурно."""

DeletionUnit = Literal["line", "pair", "block"]
"""Что именно вырезается: одна строка, пара «вопрос+ответ» или блок-маркер."""

RegistryState = Literal["proposed", "fixture_verified", "prod_ratified", "drift_detected"]
"""Состояние записи реестра. Выводится из источника, никогда не хранится в файле.

``proposed`` — записи нет ни в БД, ни в фикстуре: владелец предложил текст, факта нет.
``fixture_verified`` — строка найдена в операторской фикстуре, хеш сошёлся; прода не касается.
``prod_ratified`` — строка найдена в БД и её хеш совпал с заявленным: можно удалять.
``drift_detected`` — найденные строки дают другой хеш (или несколько разных): реестр и
источник разошлись, удаление запрещено до решения человека.

Хранить состояние в файле нельзя: переживший деплой ``prod_ratified`` стал бы утверждением
о базе, которую никто не проверял.
"""

MatchKind = Literal["exact", "marker"]
"""``exact`` — запись реестра; ``marker`` — структурное правило протокола."""

MarkerLayout = Literal["inline", "newline"]
"""Однострочный layout и layout с переводом строки внутри маркера."""

#: Полный закрытый набор: отчёт печатает все три ключа, включая нулевые.
_REASONS: tuple[SanitationReason, ...] = ("service_marker", "fact_as_user", "test_prompt")

_SHA256 = r"^[0-9a-f]{64}$"


def sha256_text(text: str) -> str:
    """Хеш точной строки: единственный вход для поля ``sha256`` записи."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class MarkerRule(BaseModel):
    """Структурное правило ``<<<…>>>``: токены, оба layout и единица ``block``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    match_kind: Literal["marker"] = "marker"
    unit: Literal["block"] = "block"
    tokens: tuple[str, ...] = MARKER_TOKENS
    layouts: tuple[MarkerLayout, ...] = ("inline", "newline")
    source: str = Field(min_length=1, max_length=500)
    added: date
    sha256: str = Field(pattern=_SHA256)

    @model_validator(mode="after")
    def _hash_matches_tokens(self) -> Self:
        if self.sha256 != marker_sha256(self.tokens, self.layouts):
            msg = "реестр санации: sha256 правила маркера не совпадает с его токенами/layout"
            raise ValueError(msg)
        return self


class SanitationEntry(BaseModel):
    """Одна строка реестра: точный текст реплики, а не шаблон.

    ``why_not_pattern`` обязателен: запись без объяснения, почему шаблон не подходит, — это
    попытка протащить эвристику через реестр.

    ``sha256`` — заявленный хеш **содержимого источника** (строки в БД или в фикстуре), а не
    хеш текста владельца. Модель его не пересчитывает и не отвергает запись за расхождение:
    расхождение — это факт о базе (``drift_detected``), который обязан увидеть человек, а не
    ошибка конфигурации, из-за которой скрипт молча ничего не удалит. Проверка живёт в
    ратификации, где есть источник.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    match_kind: Literal["exact"] = "exact"
    string: str = Field(min_length=1, max_length=50_000)
    sha256: str = Field(pattern=_SHA256)
    reason: RegistryReason
    unit: DeletionUnit
    why_not_pattern: str = Field(min_length=1, max_length=2_000)
    #: Provenance: файл-фикстура, evidence спеки или решение владельца с датой.
    source: str = Field(min_length=1, max_length=500)
    added: date

    @model_validator(mode="after")
    def _unit_is_not_reserved(self) -> Self:
        if self.unit == "block":
            msg = "реестр санации: unit=block зарезервирован за структурным маркером"
            raise ValueError(msg)
        return self


def marker_sha256(tokens: Sequence[str], layouts: Sequence[str]) -> str:
    """Стабильный хеш правила маркера: тот же контракт, что у точной записи."""
    canonical = json.dumps(
        {"tokens": list(tokens), "layouts": list(layouts)},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256_text(canonical)


def decide_registry_state(
    *,
    claim_sha256: str,
    observed_sha256: Iterable[str],
    db_rows: int,
    fixture_rows: int,
) -> RegistryState:
    """Состояние записи по **фактам источника**, а не по заявлению файла (SPEC-003 §11 Q1).

    Факты: сколько строк источника дословно равны тексту записи (``db_rows``/``fixture_rows``)
    и какие хеши дали строки, найденные по сигнатуре обнаружения. Порядок проверок важен:

    1. несколько разных хешей у найденных строк — ``drift_detected``: одна и та же запись
       описывает два разных текста, и «какой из них настоящий» решает человек;
    2. есть строки в БД — запись либо ратифицирована (хеш сошёлся), либо разошлась;
    3. строк в БД нет, но есть в фикстуре — ``fixture_verified``, и **никогда** не
       ``prod_ratified``: фикстура не доказывает, что строка есть в проде;
    4. ничего не нашли — ``proposed``. Ноль строк не ратификация.
    """
    hashes = frozenset(observed_sha256)
    if len(hashes) > 1:
        return "drift_detected"
    if hashes and not (db_rows or fixture_rows):
        # Строку нашли по сигнатуре обнаружения, но дословного совпадения нет: источник
        # разошёлся с реестром. Это не «нет строки» — это ровно ``drift``.
        return "drift_detected"
    if db_rows > 0:
        return "prod_ratified" if hashes == frozenset({claim_sha256}) else "drift_detected"
    if fixture_rows > 0:
        return "fixture_verified" if hashes == frozenset({claim_sha256}) else "drift_detected"
    return "proposed"


def sanitation_scope_digest(
    *,
    entries: Iterable[SanitationEntry],
    thread_ids: Iterable[str],
) -> str:
    """Отпечаток скоупа ``--apply``: какие записи и какие треды оператор видел в dry-run.

    ``--apply`` сверяет этот отпечаток с тем, что напечатал dry-run. Совпадение доказывает
    ровно одно: применяется тот же реестр к тому же набору тредов, а не «похожий» прогон,
    который оператор не читал. Тексты реплик в отпечаток не входят — только их хеши.
    """
    unique: dict[str, dict[str, str]] = {}
    for entry in entries:
        unique.setdefault(
            entry.sha256,
            {"sha256": entry.sha256, "reason": entry.reason, "unit": entry.unit},
        )
    canonical = json.dumps(
        {
            "entries": [unique[key] for key in sorted(unique)],
            "threads": sorted(set(thread_ids)),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256_text(canonical)


class SanitationRegistry(BaseModel):
    """Реестр санации: ``{"marker": {...}, "entries": [...]}`` (SPEC-003 §11 Q1)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: Literal[2] = 2
    #: Правило маркера обязано быть в операторском файле, но пустой реестр в тесте
    #: остаётся валидным: структурная проверка не зависит от него по построению.
    marker: MarkerRule | None = None
    entries: tuple[SanitationEntry, ...] = ()

    @model_validator(mode="after")
    def _entries_are_unique(self) -> Self:
        """Две записи на одну строку — два разных ответа на вопрос «почему удаляем»."""
        seen: set[bytes] = set()
        for entry in self.entries:
            key = _bytes(entry.string)
            if key in seen:
                msg = f"реестр санации: строка зарегистрирована дважды: {entry.string[:80]!r}"
                raise ValueError(msg)
            seen.add(key)
        return self

    def match(self, content: str) -> SanitationEntry | None:
        """Точное совпадение с записью реестра — байт-в-байт после UTF-8.

        Краевые пробелы, регистр и внутренние пробелы различаются: «Меня зовут Геннадий» и
        «Меня зовут Геннадий » — две разные строки, и вторую нельзя вычистить без отдельной
        записи. Нормализации здесь нет намеренно: удаление не имеет права «узнавать» текст.
        """
        key = _bytes(content)
        for entry in self.entries:
            if _bytes(entry.string) == key:
                return entry
        return None


class RegistryEntryVerification(BaseModel):
    """Факты ратификации одной записи: что нашли в источнике и какой это дало хеш.

    ``claim_sha256`` — то, что заявляет файл; ``observed_sha256`` — то, что реально дали
    найденные строки. Отчёт печатает оба: расхождение читается как факт, а не как «реестр
    плохой».
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    state: RegistryState
    reason: RegistryReason
    unit: DeletionUnit
    claim_sha256: str = Field(pattern=_SHA256)
    observed_sha256: tuple[str, ...] = ()
    db_rows: int = Field(ge=0)
    fixture_rows: int = Field(ge=0)
    source: str = Field(min_length=1, max_length=500)


class RegistryRatification(BaseModel):
    """Итог ратификации реестра: все записи + честный вердикт по каждой."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: ``db`` — проверяли прод-таблицу; ``fixtures`` — операторскую фикстуру.
    source: Literal["db", "fixtures"]
    entries: tuple[RegistryEntryVerification, ...] = ()

    def by_state(self) -> dict[RegistryState, int]:
        totals: dict[RegistryState, int] = dict.fromkeys(
            ("proposed", "fixture_verified", "prod_ratified", "drift_detected"),
            0,
        )
        for entry in self.entries:
            totals[entry.state] += 1
        return totals

    @property
    def prod_ratified(self) -> bool:
        """Все записи подтверждены прод-строкой. Только это открывает ``--apply``."""
        return bool(self.entries) and all(entry.state == "prod_ratified" for entry in self.entries)

    @property
    def fixture_verified(self) -> bool:
        """Все записи подтверждены фикстурой. Прода не касается и ``--apply`` не открывает."""
        return bool(self.entries) and all(entry.state == "fixture_verified" for entry in self.entries)


class SanitationDecision(BaseModel):
    """Вердикт по одной реплике. ``matched`` заполнен только для причины из реестра.

    ``chars`` — измеренная длина текста: отчёт и журнал ею описывают реплику, не переписывая
    её содержимое (транскрипт в логи не попадает).

    ``unit`` — что удаляется вместе с этой репликой. ``trigger_seq`` заполнен у «хвоста»
    пары: это seq реплики пользователя, из-за которой удаляется ответ ассистента.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    turn_id: UUID | None = None
    seq: int = Field(ge=0)
    role: DialogRole
    reason: SanitationReason
    unit: DeletionUnit = "line"
    matched: str | None = None
    chars: int = Field(ge=0)
    trigger_seq: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _matched_only_from_registry(self) -> Self:
        if self.reason == "service_marker":
            if self.matched is not None:
                msg = "service_marker не может ссылаться на строку реестра"
                raise ValueError(msg)
            if self.unit != "block":
                msg = "service_marker удаляется единицей block"
                raise ValueError(msg)
        else:
            if self.matched is None:
                msg = f"причина {self.reason!r} обязана ссылаться на строку реестра"
                raise ValueError(msg)
            if self.unit == "block":
                msg = "реестр не может удалять unit=block: block зарезервирован за маркером"
                raise ValueError(msg)
        if self.unit != "pair" and self.trigger_seq is not None:
            msg = "trigger_seq описывает только хвост пары (unit=pair)"
            raise ValueError(msg)
        return self


class SanitationRemoval(BaseModel):
    """Реплика к удалению и вердикт по ней. Текст остаётся здесь — он нужен бэкапу.

    Живёт в домене, а не в сервисе: бэкап пишет инфраструктура, и импортировать тип
    ``application`` ей запрещено (слои). Оба слоя сходятся на доменном контракте.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    turn: DialogTurn
    decision: SanitationDecision


class ThreadSanitationPlan(BaseModel):
    """Что будет удалено в одном треде. Пустой план не создаётся вовсе."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    thread_id: str = Field(min_length=1, max_length=128)
    removals: tuple[SanitationRemoval, ...] = Field(min_length=1)

    def by_reason(self) -> dict[SanitationReason, int]:
        return reason_totals(removal.decision.reason for removal in self.removals)

    def turn_ids(self) -> tuple[UUID, ...]:
        """Id удаляемых реплик в порядке плана; реплика без id насюда не попадает."""
        return tuple(removal.turn.id for removal in self.removals if removal.turn.id is not None)


class SanitationBlocked(BaseModel):
    """Совпадение, которое **не** удаляется: пара неполная или строка не адресуема.

    Молча пропустить такую строку нельзя: «не нашли» и «нашли, но не тронули» — разные
    утверждения, и оператор обязан увидеть второе.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    seq: int = Field(ge=0)
    role: DialogRole
    reason: Literal["pair_without_assistant_reply", "pair_not_a_user_turn", "turn_without_id"]
    detail: str = Field(min_length=1, max_length=500)


class ThreadPlanResult(BaseModel):
    """План треда + совпадения, которые сознательно оставлены (``suspect``)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    plan: ThreadSanitationPlan | None = None
    blocked: tuple[SanitationBlocked, ...] = ()

    @property
    def clean(self) -> bool:
        """Удалять нечего и нет неразрешённых совпадений."""
        return self.plan is None and not self.blocked


class ThreadInvariantViolation(BaseModel):
    """Нарушение I4/I5 в треде после удаления. Причина откату, а не строчке в логе."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    rule: Literal["I4", "I5", "turn_state"]
    seq: int = Field(ge=0)
    detail: str = Field(min_length=1, max_length=500)


class HistorySanitationPolicy:
    """Решает, удалять ли реплику, и называет причину. Ничего не делает с хранилищем."""

    @staticmethod
    def decide(turn: DialogTurn, registry: SanitationRegistry) -> SanitationDecision | None:
        """``None`` — реплика остаётся; иначе причина удаления.

        Порядок проверок фиксирован: структурный маркер идёт первым, потому что он не зависит
        от содержимого реестра — обеднённый реестр не должен «пропускать» служебный протокол.
        """
        if SERVICE_MARKER in turn.content:
            return SanitationDecision(
                turn_id=turn.id,
                seq=turn.seq,
                role=turn.role,
                reason="service_marker",
                unit="block",
                chars=len(turn.content),
            )
        entry = registry.match(turn.content)
        if entry is None:
            return None
        return SanitationDecision(
            turn_id=turn.id,
            seq=turn.seq,
            role=turn.role,
            reason=entry.reason,
            unit=entry.unit,
            matched=entry.string,
            chars=len(turn.content),
        )

    @staticmethod
    def plan_thread(turns: Sequence[DialogTurn], registry: SanitationRegistry) -> ThreadPlanResult:
        """Построить план треда: раскрыть ``pair`` в две реплики, ``line``/``block`` в одну.

        Пары раскрываются по фактическому порядку ``turns`` (он уже отсортирован по ``seq``),
        а не по арифметике ``seq + 1``: дырка в нумерации не должна превращать ответ на
        другой вопрос в «ответ на фикстуру».
        """
        removals: dict[UUID | int, SanitationRemoval] = {}
        blocked: list[SanitationBlocked] = []
        covered: set[UUID | int] = set()

        for index, turn in enumerate(turns):
            if _key(turn) in covered:
                continue
            decision = HistorySanitationPolicy.decide(turn, registry)
            if decision is None:
                continue
            if decision.unit != "pair":
                if turn.id is None:
                    blocked.append(_blocked_without_id(turn))
                    continue
                removals[_key(turn)] = SanitationRemoval(turn=turn, decision=decision)
                covered.add(_key(turn))
                continue

            if turn.role != "user":
                blocked.append(
                    SanitationBlocked(
                        seq=decision.seq,
                        role=decision.role,
                        reason="pair_not_a_user_turn",
                        detail="unit=pair описывает пару «реплика пользователя + ответ ассистента»",
                    )
                )
                continue
            following = turns[index + 1] if index + 1 < len(turns) else None
            if following is None or following.role != "assistant":
                blocked.append(
                    SanitationBlocked(
                        seq=decision.seq,
                        role=decision.role,
                        reason="pair_without_assistant_reply",
                        detail="фикстура-пара не удалена: следующей реплики ассистента нет",
                    )
                )
                continue
            if turn.id is None or following.id is None:
                blocked.append(_blocked_without_id(turn))
                continue
            removals[_key(turn)] = SanitationRemoval(turn=turn, decision=decision)
            answer = decision.model_copy(
                update={
                    "seq": following.seq,
                    "role": "assistant",
                    "turn_id": following.id,
                    "chars": len(following.content),
                    "trigger_seq": decision.seq,
                }
            )
            removals[_key(following)] = SanitationRemoval(turn=following, decision=answer)
            covered.update({_key(turn), _key(following)})

        ordered = tuple(sorted(removals.values(), key=lambda item: item.turn.seq))
        thread_id = turns[0].thread_id if turns else ""
        plan = ThreadSanitationPlan(thread_id=thread_id, removals=ordered) if ordered else None
        return ThreadPlanResult(plan=plan, blocked=tuple(blocked))


def verify_post_sanitation(
    *,
    before: Sequence[DialogTurn],
    after: Sequence[DialogTurn],
    removed_ids: frozenset[UUID],
) -> tuple[ThreadInvariantViolation, ...]:
    """I4/I5 после удаления: удалено ровно запланированное, остальное не тронуто.

    Проверки структурные и не зависят от LLM:

    * I4 — в оставшихся репликах нет служебного маркера и пустого текста: иначе реплика
      не станет ``Message`` и диалог соберётся из другого набора, чем лежит в БД;
    * I5 — каждая оставшаяся реплика совпадает с той же репликой до удаления (id, seq,
      роль, текст) целиком: каскадное удаление или обрезка текста видна сразу;
    * I5 — порядок ``seq`` не нарушен.

    «Ответ без вопроса» проверяется планом, а не догадкой на оставшемся наборе: удаление
    факта-как-реплики (``line``) сознательно оставляет ответ ассистента — это его ответ,
    а не инородный объект (решение владельца: санация не чистит плохие ответы).
    """
    violations: list[ThreadInvariantViolation] = []
    before_ids = {turn.id for turn in before if turn.id is not None}
    expected = tuple(turn for turn in before if turn.id is None or turn.id not in removed_ids)
    # Реплика, которой не было в снимке «до», — это запись, пришедшая параллельно после
    # удаления, а не результат санации. Она проверяется на I4, но не участвует в сверке
    # «что осталось»: иначе живой ход превращался бы в ложный откат.
    kept = tuple(turn for turn in after if turn.id is None or turn.id in before_ids)

    if len(expected) != len(kept):
        violations.append(
            ThreadInvariantViolation(
                rule="I5",
                seq=0,
                detail=f"после удаления ожидалось {len(expected)} реплик, из снимка осталось {len(kept)}",
            )
        )
    for expected_turn, actual_turn in zip(expected, kept, strict=False):
        if _identity(expected_turn) != _identity(actual_turn):
            violations.append(
                ThreadInvariantViolation(
                    rule="I5",
                    seq=actual_turn.seq,
                    detail="реплика после удаления не совпадает с ожидаемой (лишнее удаление или обрезка)",
                )
            )

    previous: DialogTurn | None = None
    for turn in after:
        if previous is not None and turn.seq <= previous.seq:
            violations.append(ThreadInvariantViolation(rule="I5", seq=turn.seq, detail="порядок seq нарушен"))
        if SERVICE_MARKER in turn.content:
            violations.append(ThreadInvariantViolation(rule="I4", seq=turn.seq, detail="служебный маркер остался в треде"))
        if not turn.content.strip():
            violations.append(ThreadInvariantViolation(rule="I4", seq=turn.seq, detail="пустая реплика осталась в треде"))
        previous = turn
    return tuple(violations)


def _identity(turn: DialogTurn) -> tuple[object, ...]:
    return (turn.id, turn.seq, turn.role, turn.content)


def _key(turn: DialogTurn) -> UUID | int:
    """Устойчивый ключ: id есть у продовых строк, seq — у тестовой фикстуры без id."""
    return turn.id if turn.id is not None else -(turn.seq + 1)


def _blocked_without_id(turn: DialogTurn) -> SanitationBlocked:
    return SanitationBlocked(
        seq=turn.seq,
        role=turn.role,
        reason="turn_without_id",
        detail="реплику без id нельзя ни забэкапить, ни удалить адресно",
    )


def _bytes(text: str) -> bytes:
    """Сравнение «после UTF-8»: байт-в-байт, без strip/casefold/Unicode-нормализации."""
    return text.encode("utf-8")


def discovery_key(text: str) -> str:
    """Ключ **обнаружения**: пробелы схлопнуты, регистр снят.

    Разрешён только там, где ничего не удаляется (``--report-candidates`` и поиск строк,
    разошедшихся с реестром). Совпадение по этому ключу означает «посмотри на эту пару», а не
    «удали эту реплику»: удаление и ратификация сравнивают байты.
    """
    return " ".join(text.split()).casefold()


class RegistryFingerprintIndex:
    """Накопитель фактов о содержимом источника: только хеши, без текста реплик.

    Нужен ратификации и dry-run'у: скан прода может быть большим, а держать транскрипт в
    памяти нельзя (он не должен попадать ни в память процесса дольше одного треда, ни в лог).
    Два поля — два разных факта: сколько строк дословно равны (``exact``) и какие хеши дали
    строки, похожие на запись (``discovery``, ключ — хеш нормализованного текста).
    """

    __slots__ = ("_discovery", "_exact")

    def __init__(self) -> None:
        self._exact: dict[str, int] = {}
        self._discovery: dict[str, set[str]] = {}

    def add(self, content: str) -> None:
        fingerprint = sha256_text(content)
        self._exact[fingerprint] = self._exact.get(fingerprint, 0) + 1
        # Ключ — хеш нормализованного текста, значение — хеши исходных байтов. Нормализация
        # здесь только для обнаружения: наружу уходят байтовые хеши, и по ним нельзя удалить.
        self._discovery.setdefault(sha256_text(discovery_key(content)), set()).add(fingerprint)

    def verify(
        self,
        registry: SanitationRegistry,
        *,
        source: Literal["db", "fixtures"],
    ) -> tuple[RegistryEntryVerification, ...]:
        verifications: list[RegistryEntryVerification] = []
        for entry in registry.entries:
            observed = frozenset(
                self._discovery.get(sha256_text(discovery_key(entry.string)), ()),
            )
            rows = self._exact.get(sha256_text(entry.string), 0)
            state = decide_registry_state(
                claim_sha256=entry.sha256,
                observed_sha256=observed,
                db_rows=rows if source == "db" else 0,
                fixture_rows=rows if source == "fixtures" else 0,
            )
            verifications.append(
                RegistryEntryVerification(
                    state=state,
                    reason=entry.reason,
                    unit=entry.unit,
                    claim_sha256=entry.sha256,
                    observed_sha256=tuple(sorted(observed)),
                    db_rows=rows if source == "db" else 0,
                    fixture_rows=rows if source == "fixtures" else 0,
                    source=entry.source,
                )
            )
        return tuple(verifications)


def observe_registry(
    registry: SanitationRegistry,
    turns: Iterable[DialogTurn],
    *,
    source: Literal["db", "fixtures"],
) -> tuple[RegistryEntryVerification, ...]:
    """Сверить записи реестра с фактическими строками источника (чистая функция).

    Считаются два разных факта: сколько строк **дословно** равны тексту записи и какие хеши
    дали строки, найденные по ключу обнаружения. Первый факт отвечает «есть ли строка», второй
    — «не разошлась ли она». Смешивать их нельзя: иначе запись без точного совпадения выглядела
    бы как отсутствующая, и ``drift`` никогда бы не был виден.
    """
    index = RegistryFingerprintIndex()
    for turn in turns:
        index.add(turn.content)
    return index.verify(registry, source=source)


def reason_totals(reasons: Iterable[SanitationReason]) -> dict[SanitationReason, int]:
    """Все три ключа всегда, включая нули: пропавший ключ читался бы как «не проверяли»."""
    totals: dict[SanitationReason, int] = dict.fromkeys(_REASONS, 0)
    for reason in reasons:
        totals[reason] += 1
    return totals


__all__ = [
    "MARKER_TOKENS",
    "SERVICE_MARKER",
    "DeletionUnit",
    "HistorySanitationPolicy",
    "MarkerRule",
    "MatchKind",
    "RegistryEntryVerification",
    "RegistryFingerprintIndex",
    "RegistryRatification",
    "RegistryReason",
    "RegistryState",
    "SanitationBlocked",
    "SanitationDecision",
    "SanitationEntry",
    "SanitationReason",
    "SanitationRegistry",
    "SanitationRemoval",
    "ThreadInvariantViolation",
    "ThreadPlanResult",
    "ThreadSanitationPlan",
    "decide_registry_state",
    "discovery_key",
    "marker_sha256",
    "observe_registry",
    "reason_totals",
    "sanitation_scope_digest",
    "sha256_text",
    "verify_post_sanitation",
]
