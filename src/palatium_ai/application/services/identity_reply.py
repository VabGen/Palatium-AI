# src/palatium_ai/application/services/identity_reply.py

"""Ответ о пользователе — из профиля, а не из персоны ассистента (SPEC-005 §4, I8).

Дефект из лога: на «как меня зовут?» ассистент отвечал «Меня зовут Palatium AI» —
персона продукта подставлялась в утверждение о **пользователе**. Это не ошибка фразы,
а ошибка источника: у вопроса о пользователе не было своего хранилища, поэтому отвечал
тот, кто писал текст.

Здесь два чистых рендерера поверх ``ProfileProjection`` (``domain/memory/profile_facts.py``):

* ``render_identity_reply`` — есть `verified` имя → утверждение; нет → **один** вопрос;
  недоверенное имя → переспросить, но не утверждать (SPEC-005 §7).
* ``repair_after_correction`` — признание + исправление по факту, без приветствия и без
  самопрезентации: пользователь поправил адресата, а не попросил рассказать о продукте.

Вопрос о **нашем поведении** («почему не по имени?») здесь больше не рендерится: это язык,
а не чтение факта, и он уходит к модели с контекстом ``KNOWN FACTS``/``ADDRESS FORMALITY``
(ADR 0020). Ветка ``identity_question`` отвечает только на прямой вопрос о факте.

Строки-утверждения («Тебя зовут …», «Помню, тебя зовут …», «Извини, я ошибся — …») живут
в i18n-каталоге (``src/palatium_ai/locales/*.ftl``) и выбираются по ``$formality`` из
``TurnState``: «Тебя зовут …» и «Здравствуйте!» больше не могут разойтись в регистре (C4).
Вопросы слота остаются данными домена (``domain/memory/profile_slots.py``): их распознаёт
резолвер короткого ответа, и каталог не может быть источником истины для домена (ноль I/O).

Правила, которые здесь *не* реализуются намеренно:

* имя не транслитерируется и не нормализуется — значение выводится дословно из факта
  (гейт — тест с кириллическим именем);
* факт из содержимого документа не создаёт профиль — это решается на записи
  (ADR 0008, ``admits_profile_capture``), а не в рендере;
* никакого LLM: ответ на вопрос о пользователе — факт, а не генерация.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.messages import localized_message
from palatium_ai.domain.memory.profile_facts import ProfileProjection, ProfileSlot
from palatium_ai.domain.memory.profile_slots import SLOT_QUESTION, SLOT_QUESTION_UNCONFIRMED
from palatium_ai.domain.policies.dialog_correction import CorrectionSignal
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.turn.state import AddressFormality

#: Languages that own a shipped slot question. The slot question is *data* the resolver
#: must recognise; it stays in the domain and is not read from the i18n catalog.
_SLOT_QUESTION_LANGUAGES: tuple[str, ...] = ("ru", "en")

#: Catalog keys for identity statements. Register variants live in the ``.ftl`` files.
_NAME_STATED_KEY = "identity_name_stated"
_NAME_RESTATED_KEY = "identity_name_restated"
_CORRECTION_ACK_KEY = "identity_correction_ack"

_DEFAULT_FALLBACK = "ru"
_NAME_SLOT: ProfileSlot = "user.preferred_name"


def _name_question(lang: str) -> str:
    """Shipped question for the name slot in ``lang`` (ru is the fallback wording)."""
    table = SLOT_QUESTION[_NAME_SLOT]
    return table.get(lang) or table["ru"]


def _unconfirmed_question(lang: str) -> str:
    table = SLOT_QUESTION_UNCONFIRMED[_NAME_SLOT]
    return table.get(lang) or table["ru"]


def _display_name(value: str) -> str:
    """Render a stored name with a capital first letter — display only, storage is verbatim.

    A user types «гена» in chat; the fact keeps exactly that (SPEC-005: the value is not
    normalized on write), but the sentence «Тебя зовут гена.» reads like a typo. Casing the
    first letter is a rendering rule: every other character, including a deliberately
    lower-case surname particle, is left untouched.
    """
    text = " ".join(value.split())
    if not text:
        return text
    return text[0].upper() + text[1:]


def render_identity_reply(
    profile: ProfileProjection | None,
    *,
    locale: str,
    formality: AddressFormality = "unset",
) -> str:
    """Answer «как меня зовут?» from the profile; never from the assistant's persona.

    A verified name is stated as-is. An inferred name is only used to ask a confirming
    question — an unverified value must not become a claim about the user (ADR 0008).
    An empty profile yields exactly one question, and the fact is written only after the
    user answers it (SPEC-005 §7).

    ``None`` is the same answer as an empty projection, not a greeting: the terminal writer
    (SPEC-007 §3) reaches this function when the turn lost its budget, and "I have no stored
    name" is a question, not «Здравствуйте!». Memory off is not an error here.

    ``""`` means the catalog has no statement for this locale at all (an unmappable script):
    the caller drops the block instead of asserting a fact in a language nobody asked for.
    """
    lang = _language(locale)
    if profile is None:
        return _name_question(lang)
    name = profile.usable_name
    if name is not None:
        template = localized_message(locale, _NAME_STATED_KEY, formality=formality)
        return template.format(name=_display_name(name)) if template else ""
    unconfirmed = profile.unverified_name
    if unconfirmed is not None:
        return _unconfirmed_question(lang).format(name=_display_name(unconfirmed))
    return _name_question(lang)


def render_name_restated(
    profile: ProfileProjection | None,
    *,
    locale: str,
    formality: AddressFormality = "unset",
) -> str:
    """Acknowledge a name the user restated, instead of greeting them as a newcomer (S2b).

    The turn is a reply to the previous one («гена» after «Тебя зовут Гена.»), so the state
    answer is the fact still being held — not «Здравствуйте», which claims an arrival. Empty
    means no verified name to acknowledge; the caller then keeps its own branch instead of
    painting a half-sentence (I7).
    """
    name = profile.usable_name if profile is not None else None
    if name is None:
        return ""
    template = localized_message(locale, _NAME_RESTATED_KEY, formality=formality)
    return template.format(name=_display_name(name)) if template else ""


def repair_after_correction(
    signal: CorrectionSignal,
    profile: ProfileProjection | None,
    *,
    locale: str,
    formality: AddressFormality = "unset",
) -> str:
    """Acknowledge the correction and restate the fact — no greeting, no self-introduction.

    The signal comes from ``DialogCorrectionPolicy`` (055: the axis lives in the policy);
    this function only renders. The corrected sentence is the same identity statement, so
    the user cannot be told two different versions of their own name in one exchange.

    Fail-closed on a question: when the profile holds no verified name, the "statement"
    would be the shipped name question, and ``«Извини, я ошибся — как к тебе обращаться?»``
    only re-asks what the user just answered (C5: apology + repeat question in one reply).
    In that case this renderer returns ``""``; ``render_identity_answer`` then hands the
    plain question over, so the pair cannot be produced by our own code at all.
    """
    if profile is None:
        return ""
    statement = render_identity_reply(profile, locale=locale, formality=formality)
    if not statement or statement.rstrip().endswith("?"):
        return ""
    template = localized_message(locale, _CORRECTION_ACK_KEY, formality=formality)
    return template.format(statement=statement) if template else ""


def render_identity_answer(
    profile: ProfileProjection | None,
    *,
    locale: str,
    correction: CorrectionSignal | None = None,
    formality: AddressFormality = "unset",
) -> str:
    """The one identity answer entry point: correction first, plain fact otherwise.

    Both call sites (the agentless node and the deterministic writer card) go through this
    function, so "apologise when the user corrected us" is one decision (050), and the
    fallback is always a usable answer — empty only when there is nothing to say.
    """
    if correction is not None:
        repaired = repair_after_correction(correction, profile, locale=locale, formality=formality)
        if repaired:
            return repaired
    return render_identity_reply(profile, locale=locale, formality=formality)


def _language(locale: str) -> str:
    """Map BCP-47 to a *slot question* key; script family decides the fallback (055)."""
    normalized = ReplyLocalePolicy.normalize(locale) or ""
    lang = normalized.split("-", 1)[0]
    if lang in _SLOT_QUESTION_LANGUAGES:
        return lang
    family = ReplyLocalePolicy.locale_script_family(normalized or "und")
    if family == "cyrillic":
        return "ru"
    if family == "latin":
        return "en"
    return _DEFAULT_FALLBACK


__all__ = [
    "render_identity_answer",
    "render_identity_reply",
    "render_name_restated",
    "repair_after_correction",
]
