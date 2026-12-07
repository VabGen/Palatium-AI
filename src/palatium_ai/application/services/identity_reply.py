# src/palatium_ai/application/services/identity_reply.py

"""Ответ о пользователе — из профиля, а не из персоны ассистента (SPEC-005 §4, I8).

Дефект из лога: на «как меня зовут?» ассистент отвечал «Меня зовут Palatium AI» —
персона продукта подставлялась в утверждение о **пользователе**. Это не ошибка фразы,
а ошибка источника: у вопроса о пользователе не было своего хранилища, поэтому отвечал
тот, кто писал текст.

Здесь два чистых рендерера поверх ``ProfileProjection`` (``domain/memory/profile_facts.py``):

* ``render_identity_reply`` — verified значение **одного** слота → утверждение; нет →
  честный missing / один вопрос по слоту; недоверенное → переспросить, не утверждать
  (SPEC-005 §7). Составные / unlabeled asks уходят на живой путь — не сюда.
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

* имя/локация не транслитерируются и не нормализуются — значение выводится дословно из факта
  (гейт — тест с кириллическим именем);
* факт из содержимого документа не создаёт профиль — это решается на записи
  (ADR 0008, ``admits_profile_capture``), а не в рендере;
* никакого LLM: ответ на вопрос о пользователе — факт, а не генерация.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.messages import localized_message
from palatium_ai.domain.memory.profile_facts import ProfileProjection, ProfileSlot
from palatium_ai.domain.memory.profile_slots import (
    SLOT_MISSING,
    SLOT_QUESTION,
    SLOT_QUESTION_UNCONFIRMED,
)
from palatium_ai.domain.policies.dialog_correction import CorrectionSignal
from palatium_ai.domain.policies.identity_ask import IdentityAskAxis, IdentityAskPolicy
from palatium_ai.domain.policies.identity_org_session import IdentityOrgSessionPolicy
from palatium_ai.domain.policies.locale import ReplyLocalePolicy
from palatium_ai.domain.turn.state import AddressFormality

#: Languages that own a shipped slot question. The slot question is *data* the resolver
#: must recognise; it stays in the domain and is not read from the i18n catalog.
_SLOT_QUESTION_LANGUAGES: tuple[str, ...] = ("ru", "en")

#: Catalog keys for identity statements. Register variants live in the ``.ftl`` files.
_NAME_STATED_KEY = "identity_name_stated"
_NAME_RESTATED_KEY = "identity_name_restated"
_LOCATION_STATED_KEY = "identity_location_stated"
_CORRECTION_ACK_KEY = "identity_correction_ack"
#: Preference ack after «обращайся по имени» / possessive apply (P3b) — no ты/вы pronoun.
_ADDRESS_PREFERENCE_ACK_KEY = "address_preference_ack"

#: Slot-answer reasons that confirm an address preference, not a fact ask.
_ADDRESS_PREFERENCE_REASONS: frozenset[str] = frozenset(
    {
        "address_by_firstname",
        "possessive_firstname",
        "possessive_lastname_only",
    }
)

_DEFAULT_FALLBACK = "ru"
_NAME_SLOT: ProfileSlot = "user.preferred_name"
_LOCATION_SLOT: ProfileSlot = "user.location"


def _slot_question(slot: ProfileSlot, lang: str) -> str:
    """Shipped question for ``slot`` in ``lang`` (ru is the fallback wording)."""
    table = SLOT_QUESTION.get(slot) or SLOT_QUESTION[_NAME_SLOT]
    return table.get(lang) or table.get("ru") or next(iter(table.values()))


def _unconfirmed_question(slot: ProfileSlot, lang: str) -> str:
    table = SLOT_QUESTION_UNCONFIRMED.get(slot) or SLOT_QUESTION_UNCONFIRMED[_NAME_SLOT]
    return table.get(lang) or table.get("ru") or next(iter(table.values()))


def _missing_for_slot(slot: ProfileSlot, lang: str) -> str:
    """Honest missing copy for ``slot``; never fall back to another slot's question."""
    table = SLOT_MISSING.get(slot)
    if table is None:
        return _slot_question(slot, lang)
    return table.get(lang) or table.get("ru") or next(iter(table.values()))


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
    user_text: str | None = None,
    ask_axis: IdentityAskAxis | None = None,
    identity_ask_axis: str | None = None,
    session_org_id: str | None = None,
) -> str:
    """Answer an identity ask from the profile; never from the assistant's persona.

    The ask axis comes from Intent's closed ``identity_ask_axis`` (via
    ``IdentityAskPolicy``). ``user_text`` never selects the axis — language
    understanding is Intent's job (ADR 0020 / 055). It is read only for one general
    wording decision: an explicit full-name ask states the verified SED name parts
    («Кузнецова Дарья Олеговна») instead of the addressing form.

    ``session_org_id`` is the authenticated СЭД tenant: it closes ``user.org`` so the
    card never re-asks «В какой организации…?» when the session already answers.

    ``None`` is the same answer as an empty projection, not a greeting: the terminal writer
    (SPEC-007 §3) reaches this function when the turn lost its budget, and "I have no stored
    value" is a question / missing line, not «Здравствуйте!». Memory off is not an error here.

    ``""`` means the catalog has no statement for this locale at all (an unmappable script):
    the caller drops the block instead of asserting a fact in a language nobody asked for.
    """
    lang = _language(locale)
    if ask_axis is None:
        # Legacy call sites that omit the kwarg default to the name slot card.
        # Explicit Intent ``none`` must not invent a name ask — living path owns it.
        ask_axis = "user.preferred_name" if identity_ask_axis is None else IdentityAskPolicy.axis(identity_ask_axis)
    slots = IdentityAskPolicy.ordered_slots(ask_axis)
    if not slots:
        return ""
    lines = [
        _render_slot_line(
            profile,
            slot=slot,
            locale=locale,
            lang=lang,
            formality=formality,
            user_text=user_text,
            session_org_id=session_org_id,
        )
        for slot in slots
    ]
    return "\n".join(line for line in lines if line)


def _render_slot_line(
    profile: ProfileProjection | None,
    *,
    slot: ProfileSlot,
    locale: str,
    lang: str,
    formality: AddressFormality,
    user_text: str | None = None,
    session_org_id: str | None = None,
) -> str:
    if slot == _NAME_SLOT:
        return _render_name_reply(
            profile,
            locale=locale,
            lang=lang,
            formality=formality,
            user_text=user_text,
        )
    if slot == _LOCATION_SLOT:
        return _render_location_reply(profile, locale=locale, lang=lang, formality=formality)
    return _render_generic_slot_reply(
        profile,
        slot=slot,
        locale=locale,
        lang=lang,
        session_org_id=session_org_id,
    )


def _render_name_reply(
    profile: ProfileProjection | None,
    *,
    locale: str,
    lang: str,
    formality: AddressFormality,
    user_text: str | None = None,
) -> str:
    # Empty name ask → one shipped question (SPEC-005 §7), not a missing-fact essay.
    if profile is None:
        return _slot_question(_NAME_SLOT, lang)
    # An explicit full-name ask states the verified SED parts; a plain name ask keeps
    # the addressing form. Both are the same statement template — only the value differs.
    full_name = profile.full_name
    if full_name is not None and IdentityAskPolicy.asks_full_name(user_text or ""):
        template = localized_message(locale, _NAME_STATED_KEY, formality=formality)
        return template.format(name=_display_name(full_name)) if template else ""
    name = profile.usable_name
    if name is not None:
        template = localized_message(locale, _NAME_STATED_KEY, formality=formality)
        return template.format(name=_display_name(name)) if template else ""
    unconfirmed = profile.unverified_name
    if unconfirmed is not None:
        return _unconfirmed_question(_NAME_SLOT, lang).format(name=_display_name(unconfirmed))
    return _slot_question(_NAME_SLOT, lang)


def _render_location_reply(
    profile: ProfileProjection | None,
    *,
    locale: str,
    lang: str,
    formality: AddressFormality,
) -> str:
    if profile is None:
        return _missing_for_slot(_LOCATION_SLOT, lang)
    location = profile.usable_location
    if location is not None:
        template = localized_message(locale, _LOCATION_STATED_KEY, formality=formality)
        return template.format(location=_display_name(location)) if template else ""
    unconfirmed = profile.unverified_location
    if unconfirmed is not None:
        return _unconfirmed_question(_LOCATION_SLOT, lang).format(name=_display_name(unconfirmed))
    return _missing_for_slot(_LOCATION_SLOT, lang)


def _render_generic_slot_reply(
    profile: ProfileProjection | None,
    *,
    slot: ProfileSlot,
    locale: str,
    lang: str,
    session_org_id: str | None = None,
) -> str:
    """Locale/org card: stated user value, else the shipped slot question / missing line."""
    del locale  # statements for locale/org use domain copy, not i18n name templates.
    if slot == "user.org":
        org_line = IdentityOrgSessionPolicy.render_org_line(
            profile,
            session_org_id=session_org_id,
            lang=lang,
        )
        if org_line is not None:
            return org_line
        return _missing_for_slot(slot, lang)
    if profile is None:
        return _missing_for_slot(slot, lang)
    fact = profile.for_slot(slot)
    if fact is not None and fact.asserts_user_fact and fact.origin != "system":
        value = _display_name(fact.value)
        return f"{value}." if value else _missing_for_slot(slot, lang)
    if fact is not None and fact.trust != "verified":
        unconfirmed = _display_name(fact.value)
        if unconfirmed and slot in SLOT_QUESTION_UNCONFIRMED:
            return _unconfirmed_question(slot, lang).format(name=unconfirmed)
    return _missing_for_slot(slot, lang)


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


def render_address_preference_ack(
    name: str,
    *,
    locale: str,
) -> str:
    """Confirm «обращайся по имени» / possessive apply as «Хорошо, {firstName}» (P3b).

    Keeps the SED «вы» register (no «тебя»/«тебе»). Empty name → empty string (caller
    falls back to the identity fact path).
    """
    display = _display_name(name)
    if not display:
        return ""
    template = localized_message(locale, _ADDRESS_PREFERENCE_ACK_KEY)
    return template.format(name=display) if template else ""


def is_address_preference_reason(reason: str | None) -> bool:
    """True when the slot answer came from AddressPreferencePolicy apply (not a fact ask)."""
    return bool(reason) and reason in _ADDRESS_PREFERENCE_REASONS


def repair_after_correction(
    signal: CorrectionSignal,
    profile: ProfileProjection | None,
    *,
    locale: str,
    formality: AddressFormality = "unset",
    user_text: str | None = None,
    identity_ask_axis: str | None = None,
    session_org_id: str | None = None,
) -> str:
    """Acknowledge the correction and restate the fact — no greeting, no self-introduction.

    The signal comes from ``DialogCorrectionPolicy`` (055: the axis lives in the policy);
    this function only renders. The corrected sentence is the same identity statement, so
    the user cannot be told two different versions of their own name in one exchange.

    Fail-closed on a question: when the profile holds no verified value, the "statement"
    would be the shipped question / missing line, and wrapping that in an apology only
    re-asks what the user just answered (C5). In that case this renderer returns ``""``;
    ``render_identity_answer`` then hands the plain question over.
    """
    del signal  # axis lives in the policy; the repair text does not quote the signal.
    if profile is None:
        return ""
    statement = render_identity_reply(
        profile,
        locale=locale,
        formality=formality,
        user_text=user_text,
        identity_ask_axis=identity_ask_axis,
        session_org_id=session_org_id,
    )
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
    user_text: str | None = None,
    identity_ask_axis: str | None = None,
    session_org_id: str | None = None,
) -> str:
    """The one identity answer entry point: correction first, plain fact otherwise.

    Both call sites (the agentless node and the deterministic writer card) go through this
    function, so "apologise when the user corrected us" is one decision (050), and the
    fallback is always a usable answer — empty only when there is nothing to say.
    """
    if correction is not None:
        repaired = repair_after_correction(
            correction,
            profile,
            locale=locale,
            formality=formality,
            user_text=user_text,
            identity_ask_axis=identity_ask_axis,
            session_org_id=session_org_id,
        )
        if repaired:
            return repaired
    return render_identity_reply(
        profile,
        locale=locale,
        formality=formality,
        user_text=user_text,
        identity_ask_axis=identity_ask_axis,
        session_org_id=session_org_id,
    )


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
    "is_address_preference_reason",
    "render_address_preference_ack",
    "render_identity_answer",
    "render_identity_reply",
    "render_name_restated",
    "repair_after_correction",
]
