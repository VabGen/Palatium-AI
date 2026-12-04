# tests/unit/test_p2a_profile_seed_and_address.py

"""P2a RED→GREEN: SED seed firstName, address preference, possessive slot reply, FTL refusal."""

from __future__ import annotations

import pytest

from palatium_ai.application.services.sed_profile_seed import seed_preferred_name_from_sed
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.memory.profile_facts import PROFILE_SLOT_KEY, profile_entry_key
from palatium_ai.domain.policies.address_preference import (
    AddressPreferenceDecision,
    AddressPreferencePolicy,
)
from palatium_ai.domain.policies.slot_answer import SlotAnswerPolicy
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort
from palatium_ai.presentation.security.sed_identity import SedMeIdentity


def _identity() -> SedMeIdentity:
    return SedMeIdentity(
        user_id="emp-1",
        org_id="org-1",
        first_name="Анна",
        last_name="Иванова",
        middle_name="Петровна",
        display_name="Иванова А.П.",
    )


@pytest.mark.asyncio()
async def test_sed_seed_uses_firstname_not_display_and_stores_parts() -> None:
    memory = InMemoryMemoryPort()
    assert await seed_preferred_name_from_sed(memory, identity=_identity()) is True
    ns = user_namespace("emp-1")
    preferred = await memory.get(namespace=ns, key=profile_entry_key("user.preferred_name"))
    assert preferred is not None
    assert preferred.get("value") == "Анна"
    assert preferred.get("value") != "Иванова А.П."
    first = await memory.get(namespace=ns, key=profile_entry_key("user.first_name"))
    middle = await memory.get(namespace=ns, key=profile_entry_key("user.middle_name"))
    last = await memory.get(namespace=ns, key=profile_entry_key("user.last_name"))
    assert first is not None
    assert first.get("value") == "Анна"
    assert middle is not None
    assert middle.get("value") == "Петровна"
    assert last is not None
    assert last.get("value") == "Иванова"
    assert first.get(PROFILE_SLOT_KEY) == "user.first_name"


def test_address_by_firstname_without_clarify_when_known() -> None:
    decision = AddressPreferencePolicy.resolve(
        "обращайся по имени, а не по ФИО",
        first_name="Анна",
        last_name="Иванова",
    )
    assert isinstance(decision, AddressPreferenceDecision)
    assert decision.kind == "apply"
    assert decision.preferred_name == "Анна"
    assert decision.ask_options is None


def test_address_by_firstname_asks_once_with_options_when_ambiguous_possessive() -> None:
    decision = AddressPreferencePolicy.resolve_slot_reply(
        prior_assistant_text="Как к тебе обращаться?",
        user_text="мое",
        first_name="Анна",
        last_name="Иванова",
    )
    assert decision is not None
    assert decision.kind == "disambiguate"
    assert decision.ask_options == ("Анна", "Иванова")


def test_possessive_moe_applies_firstname_when_only_first_known() -> None:
    decision = AddressPreferencePolicy.resolve_slot_reply(
        prior_assistant_text="Как к тебе обращаться?",
        user_text="мое",
        first_name="Анна",
        last_name=None,
    )
    assert decision is not None
    assert decision.kind == "apply"
    assert decision.preferred_name == "Анна"


def test_moe_is_not_rejected_as_clause_starter_on_name_slot() -> None:
    """Regression: «мое» must not die in _CLAUSE_STARTERS when answering a name ask."""
    # Ambiguous → no bare SlotAnswer; disambiguation is AddressPreferencePolicy's job.
    # But «мое» must not be silently ignored as a new clause.
    assert SlotAnswerPolicy.nominal_value("мое") is None  # still not a literal name token
    assert (
        SlotAnswerPolicy.resolve(
            prior_assistant_text="Как к тебе обращаться?",
            user_text="мое",
            first_name="Анна",
            last_name="Иванова",
        )
        is None
    )
    decision = AddressPreferencePolicy.resolve_slot_reply(
        prior_assistant_text="Как к тебе обращаться?",
        user_text="мое",
        first_name="Анна",
        last_name="Иванова",
    )
    assert decision is not None


def test_grounding_refusal_copy_has_no_restate_promise_and_offers_next_step() -> None:
    from pathlib import Path

    ru = (Path("src/palatium_ai/locales/ru.ftl")).read_text(encoding="utf-8")
    en = (Path("src/palatium_ai/locales/en.ftl")).read_text(encoding="utf-8")
    assert "пересказывать его своими словами я не буду" not in ru
    assert "will not restate it in my own words" not in en.casefold()
    # Must still say what was missing + a concrete next action.
    assert "нет дословного подтверждения" in ru or "не нашёл" in ru.casefold() or "не найден" in ru
    assert "уточните" in ru.casefold() or "прилож" in ru.casefold() or "поиск" in ru.casefold()


def test_refusal_path_does_not_append_fragment_coverage_line() -> None:
    """Honest refusal must not paint «Прочитано: N из M фрагментов» (misleading units_read)."""
    import inspect

    from palatium_ai.application.orchestration import nodes

    src = inspect.getsource(nodes._formatter_refusal_result)
    # coverage_read_line may still be imported for other paths, but refusal body must skip it.
    assert "coverage_read_line" not in src or "omit_read_coverage" in src or "# P2a: no coverage_read" in src
