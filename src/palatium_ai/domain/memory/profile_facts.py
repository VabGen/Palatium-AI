# src/palatium_ai/domain/memory/profile_facts.py

"""Профиль пользователя как read-модель medium-памяти (SPEC-005 §4, I8).

Это **не** новый формат хранения: единственный medium-SoT остаётся ``memory.entries``
(ADR 0004, 060), а ``ProfileFact`` — проекция уже сохранённой записи. Новый класс факта
рядом с существующим дал бы второе мнение о том же (050).

Зачем проекция вообще нужна. Ответ на «как меня зовут?» брался из персоны ассистента:
персона отвечала «Меня зовут Palatium AI» на вопрос о пользователе. Чтобы такого ответа
не было, у вопроса о пользователе должен быть **один** источник — хранилище фактов, — и
read-модель, из которой нельзя случайно прочитать персону.

Как проекция обходится без догадок:

* ``slot`` (``user.preferred_name`` / ``user.locale`` / ``user.org`` /
  ``user.location``) читается только из явного поля записи. Из текста слота не
  выводятся: «в договоре написано Иванов И.И.» — это содержимое документа, а не имя
  пользователя, и угадывание здесь и есть дефект из лога (ADR 0008 — потолок
  доверия по origin).
* ``trust``/``origin`` — существующие закрытые оси (``domain/memory/types.py``), а не
  четыре новых ``source_type`` из черновика спеки.
* Потолок ADR 0008 §2 применяется при чтении: запись ``origin=extract`` не может быть
  ``verified``. Если строка это утверждает (плохая запись), проекция понижает доверие, а
  модель отказывается собраться в таком виде — fail-closed на конструкторе.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from palatium_ai.core.prompting.fences import contains_envelope_marker
from palatium_ai.domain.memory.types import (
    MemoryOrigin,
    MemoryTrust,
    MemoryType,
    resolve_memory_origin,
    resolve_memory_trust,
)
from palatium_ai.domain.policies.hitl_markup import contains_hitl_markup

#: Закрытый словарь профильных слотов. Новый слот — правка этого Literal и спеки, не строка
#: на месте вызова.
#: ``user.first_name`` / ``middle_name`` / ``last_name`` — SED ``/me`` identity parts (P2a);
#: addressing still reads ``user.preferred_name`` (UX preference, not ACL).
ProfileSlot = Literal[
    "user.preferred_name",
    "user.first_name",
    "user.middle_name",
    "user.last_name",
    "user.locale",
    "user.org",
    "user.location",
]

PROFILE_SLOTS: tuple[ProfileSlot, ...] = (
    "user.preferred_name",
    "user.first_name",
    "user.middle_name",
    "user.last_name",
    "user.locale",
    "user.org",
    "user.location",
)

#: Поле записи, в котором лежит явно указанный слот (аддитивный ключ внутри существующего
#: свободного JSON ``value`` — не новая схема хранения).
PROFILE_SLOT_KEY = "profile_slot"

#: Префикс канонического ключа записи профиля (D4). Ключ — единственная идентичность факта:
#: его пишет ``put_profile_slot`` и его же спрашивает чтение, поэтому имя не зависит ни от
#: размера namespace-окна, ни от ``key_hint`` извлекателя. Слот в ключе — объявление слота;
#: поле ``profile_slot`` остаётся для записей, сделанных до D4.
PROFILE_ENTRY_KEY_PREFIX = "profile:"


def profile_entry_key(slot: ProfileSlot) -> str:
    """Canonical entry key for a profile slot — the one place the string is built."""
    return f"{PROFILE_ENTRY_KEY_PREFIX}{slot}"


def coerce_profile_slot_from_key(entry_key: str) -> ProfileSlot | None:
    """Slot declared by an entry key, or ``None`` when the key is not a profile key."""
    key = entry_key.strip()
    if not key.startswith(PROFILE_ENTRY_KEY_PREFIX):
        return None
    return coerce_profile_slot(key.removeprefix(PROFILE_ENTRY_KEY_PREFIX))


#: ADR 0008 §2: только эти origin'ы могут нести ``trust=verified``. ``extract`` и
#: ``compact`` — always inferred; ``system`` ставит verified только явно.
_VERIFIED_CAPABLE_ORIGINS: frozenset[str] = frozenset({"user_hitl", "system", "legacy"})

#: Закрытый набор типов записи (тот же, что в 060); неизвестное значение → ``fact``.
_MEMORY_KINDS: frozenset[str] = frozenset({"preference", "fact", "incident", "episode"})

_TRUST_RANK: dict[str, int] = {"inferred": 1, "verified": 2}


def coerce_profile_slot(raw: object) -> ProfileSlot | None:
    """Return a closed slot or None; garbage never becomes a slot."""
    if not isinstance(raw, str):
        return None
    value = raw.strip().lower()
    for slot in PROFILE_SLOTS:
        if value == slot:
            return slot
    return None


class ProfileFact(BaseModel):
    """Одна запись профиля: проекция ``memory.entries``, не второй формат факта."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Ключ записи в medium (то, что вернул ``MemoryPort`` как ``_entry_key``).
    entry_key: str = Field(min_length=1, max_length=128)
    #: Профильный слот. ``None`` — запись не профильная (обычный факт темы/диалога).
    slot: ProfileSlot | None = None
    kind: MemoryType = "fact"
    #: Локализованная строка для блока KNOWN FACTS.
    text: str = Field(default="", max_length=4_000)
    #: Нормализованное значение слота (имя, локаль, организация, локация). Только из
    #: явного поля записи: разбирать текст ради значения — догадка.
    value: str = Field(default="", max_length=512)
    user_id: str = Field(min_length=1, max_length=128)
    thread_id: str | None = Field(default=None, max_length=128)
    origin: MemoryOrigin
    trust: MemoryTrust
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    importance: float = Field(default=0.0, ge=0.0, le=1.0)
    contains_pii: bool = False
    version: int = Field(default=1, ge=1)
    valid_at: datetime | None = None
    invalid_at: datetime | None = None

    @model_validator(mode="after")
    def _origin_caps_trust(self) -> ProfileFact:
        """ADR 0008 §2: ``extract``/``compact`` не могут быть ``verified``."""
        if self.trust == "verified" and self.origin not in _VERIFIED_CAPABLE_ORIGINS:
            msg = (
                f"origin={self.origin} cannot carry trust=verified (ADR 0008 §2): "
                "sleep-time extract and compaction are inferred-only"
            )
            raise ValueError(msg)
        return self

    @property
    def asserts_user_fact(self) -> bool:
        """True when this fact may be stated about the user without hedging."""
        return self.trust == "verified" and bool(self.value.strip())


class ProfileProjection(BaseModel):
    """Профиль хода: факты, отобранные детерминированно (без векторного поиска)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    user_id: str = Field(min_length=1, max_length=128)
    facts: tuple[ProfileFact, ...] = ()
    #: Сколько записей отброшено при проекции (чужой ``user_id``, quarantined, мусор).
    skipped: int = Field(default=0, ge=0)

    def for_slot(self, slot: ProfileSlot) -> ProfileFact | None:
        """Best fact for one slot: verified above inferred, then the newest ``valid_at``.

        Ничья разрешается по ``entry_key``, чтобы порядок ответа не зависел от порядка
        строк из хранилища (тест на перемешивание входа).
        """
        candidates = [fact for fact in self.facts if fact.slot == slot]
        if not candidates:
            return None
        # Ничья разрешается по ``entry_key`` (лексикографически), чтобы порядок ответа не
        # зависел от порядка строк из хранилища — тест перемешивает вход.
        return max(
            candidates,
            key=lambda fact: (_TRUST_RANK.get(fact.trust, 0), _timestamp(fact.valid_at), fact.entry_key),
        )

    @property
    def name_fact(self) -> ProfileFact | None:
        return self.for_slot("user.preferred_name")

    @property
    def first_name(self) -> str | None:
        """SED /me given name (verified slot), or ``None``."""
        fact = self.for_slot("user.first_name")
        if fact is None or not fact.asserts_user_fact:
            return None
        return _safe_display_value(fact.value)

    @property
    def middle_name(self) -> str | None:
        fact = self.for_slot("user.middle_name")
        if fact is None or not fact.asserts_user_fact:
            return None
        return _safe_display_value(fact.value)

    @property
    def last_name(self) -> str | None:
        fact = self.for_slot("user.last_name")
        if fact is None or not fact.asserts_user_fact:
            return None
        return _safe_display_value(fact.value)

    @property
    def usable_name(self) -> str | None:
        """Имя, которое можно утверждать: только verified и непустое значение."""
        fact = self.name_fact
        if fact is None or not fact.asserts_user_fact:
            return None
        return _safe_display_value(fact.value)

    @property
    def full_name(self) -> str | None:
        """«Фамилия Имя Отчество» из verified-частей SED (I8), иначе ``None``.

        Составное значение не хранится отдельным слотом: оно собирается только из
        подтверждённых частей. Без фамилии **и** имени композиция была бы догадкой, поэтому
        в этом случае возвращается ``None`` — вызывающий код откатывается на обычную форму.
        """
        last, first, middle = self.last_name, self.first_name, self.middle_name
        if not (last and first):
            return None
        return " ".join(part for part in (last, first, middle) if part)

    @property
    def unverified_name(self) -> str | None:
        """Имя, о котором можно только переспросить (inferred — не утверждение)."""
        fact = self.name_fact
        if fact is None or fact.trust == "verified":
            return None
        return _safe_display_value(fact.value)

    @property
    def locale(self) -> str | None:
        fact = self.for_slot("user.locale")
        return None if fact is None else _safe_display_value(fact.value)

    @property
    def org(self) -> str | None:
        fact = self.for_slot("user.org")
        return None if fact is None else _safe_display_value(fact.value)

    @property
    def location_fact(self) -> ProfileFact | None:
        return self.for_slot("user.location")

    @property
    def usable_location(self) -> str | None:
        """City/location that may be stated: verified and non-empty only."""
        fact = self.location_fact
        if fact is None or not fact.asserts_user_fact:
            return None
        return _safe_display_value(fact.value)

    @property
    def unverified_location(self) -> str | None:
        """Location that may only be confirmed (inferred — never asserted)."""
        fact = self.location_fact
        if fact is None or fact.trust == "verified":
            return None
        return _safe_display_value(fact.value)


def project_profile(
    entries: Sequence[Mapping[str, object]],
    *,
    user_id: str,
) -> ProfileProjection:
    """Map medium rows to profile facts. Pure: no I/O, no LLM, no phrase matching.

    Rows that cannot be attributed to ``user_id`` are dropped and counted — a profile is
    the one place where reading another user's row is silently wrong rather than noisy.
    """
    owner = (user_id or "").strip()
    if not owner:
        msg = "user_id is required: a profile belongs to exactly one user"
        raise ValueError(msg)
    facts: list[ProfileFact] = []
    skipped = 0
    for entry in entries:
        fact = _fact_from_entry(entry, user_id=owner)
        if fact is None:
            skipped += 1
            continue
        facts.append(fact)
    return ProfileProjection(user_id=owner, facts=tuple(facts), skipped=skipped)


def _fact_from_entry(entry: Mapping[str, object], *, user_id: str) -> ProfileFact | None:
    """One row → ProfileFact, or None when the row must not enter the profile."""
    if str(entry.get("kind", "")).strip().lower() == "scratchpad":
        return None
    row_user = str(entry.get("user_id", "")).strip()
    if row_user and row_user != user_id:
        return None
    entry_key = str(entry.get("_entry_key") or entry.get("entry_key") or "").strip()
    text = str(entry.get("text", "")).strip()
    if not entry_key or not text:
        return None
    origin = resolve_memory_origin(dict(entry))
    trust = resolve_memory_trust(dict(entry))
    if trust == "verified" and origin not in _VERIFIED_CAPABLE_ORIGINS:
        # Ceiling, not a preference: a mis-stamped row is demoted, never trusted.
        trust = "inferred"
    if trust == "quarantined":
        return None
    slot = coerce_profile_slot(entry.get(PROFILE_SLOT_KEY)) or coerce_profile_slot_from_key(entry_key)
    return ProfileFact(
        entry_key=entry_key,
        slot=slot,
        kind=_memory_kind(entry.get("kind")),
        text=text,
        value=_value_of(entry),
        user_id=user_id,
        thread_id=_optional_str(entry.get("thread_id")),
        origin=origin,
        trust=trust,
        confidence=_fraction(entry.get("confidence")),
        importance=_fraction(entry.get("importance")),
        contains_pii=bool(entry.get("contains_pii", False)),
        version=_positive_int(entry.get("version")),
        valid_at=_datetime_of(entry.get("valid_at")),
        invalid_at=_datetime_of(entry.get("invalid_at")),
    )


def _value_of(entry: Mapping[str, object]) -> str:
    """Normalized slot value, only when the row states it explicitly."""
    raw: Any = entry.get("value")
    if isinstance(raw, str):
        return " ".join(raw.split())[:512]
    return ""


def _memory_kind(raw: object) -> MemoryType:
    value = str(raw or "").strip().lower()
    if value in _MEMORY_KINDS:
        return value  # type: ignore[return-value]  # membership не сужает str→Literal (017)
    return "fact"


def _optional_str(raw: object) -> str | None:
    text = str(raw or "").strip()
    return text or None


def _fraction(raw: object) -> float:
    try:
        value = float(raw)  # type: ignore[arg-type]  # мусор в хранилище → 0.0, не исключение
    except TypeError, ValueError:
        return 0.0
    return min(1.0, max(0.0, value))


def _positive_int(raw: object) -> int:
    """Version counter from storage; anything unusable reads as 1 (never raises)."""
    if isinstance(raw, bool):
        return 1
    if isinstance(raw, int):
        return max(raw, 1)
    if isinstance(raw, str):
        try:
            parsed = int(raw.strip())
        except ValueError:
            return 1
        return max(parsed, 1)
    return 1


def _datetime_of(raw: object) -> datetime | None:
    if isinstance(raw, datetime):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            return datetime.fromisoformat(raw.strip())
        except ValueError:
            return None
    return None


def _timestamp(moment: datetime | None) -> float:
    if moment is None:
        return 0.0
    aware = moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)
    return aware.timestamp()


#: Длина значения, которое ещё можно показать как факт о пользователе.
_MAX_DISPLAY_CHARS = 120


def _safe_display_value(raw: str) -> str | None:
    """Reject values that would inject a marker — or our protocol grammar — into the reply.

    Two notations are refused, not rewritten, because a profile value is *stated as the
    user gave it or not at all*: rewriting a person's own name to make it printable would
    misquote them (I3/I11), while printing it would show them our grammar (V1).

    * an envelope marker (``<<<``) would break the ``Message`` contract (I4/I5);
    * a ``<hitl-*>`` tag would be painted as answer text on the typed carrier and hidden
      on the markdown one — the same value rendered two ways (050). The capture path
      already refuses such a value (``SlotAnswerPolicy.nominal_value`` rejects ``<``),
      but a row written through memory HITL, or a row from before that rule, still
      reaches the projection: this is the read-side half of the same decision.
    """
    value = " ".join((raw or "").split())
    if not value or contains_envelope_marker(value) or contains_hitl_markup(value):
        return None
    if len(value) > _MAX_DISPLAY_CHARS:
        return None
    return value


__all__ = [
    "PROFILE_ENTRY_KEY_PREFIX",
    "PROFILE_SLOTS",
    "PROFILE_SLOT_KEY",
    "ProfileFact",
    "ProfileProjection",
    "ProfileSlot",
    "coerce_profile_slot",
    "coerce_profile_slot_from_key",
    "profile_entry_key",
    "project_profile",
]
