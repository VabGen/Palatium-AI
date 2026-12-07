# tests/unit/test_writer_memory_facts.py

"""Writer packet: verified + relevant + no PII/system locale/org; inferred never enters."""

from __future__ import annotations

from datetime import UTC, datetime

from palatium_ai.domain.memory.profile_facts import ProfileFact, profile_entry_key
from palatium_ai.domain.policies.writer_memory_facts import WriterMemoryFactsPolicy


def _fact(
    *,
    slot: str | None,
    value: str,
    trust: str,
    origin: str = "user_hitl",
    contains_pii: bool = False,
    text: str | None = None,
) -> ProfileFact:
    key = profile_entry_key(slot) if slot else f"fact:{value}"  # type: ignore[arg-type]
    return ProfileFact(
        entry_key=key,
        slot=slot,  # type: ignore[arg-type]
        kind="preference" if slot else "fact",
        text=text or (f"{slot}: {value}" if slot else value),
        value=value,
        user_id="u1",
        origin=origin,  # type: ignore[arg-type]
        trust=trust,  # type: ignore[arg-type]
        contains_pii=contains_pii,
        valid_at=datetime(2026, 12, 2, tzinfo=UTC),
    )


def test_inferred_never_enters_writer_packet() -> None:
    facts = (
        _fact(slot="user.preferred_name", value="Анна", trust="verified"),
        _fact(slot="user.location", value="Минск", trust="inferred", origin="extract"),
    )
    selected = WriterMemoryFactsPolicy.select_for_writer(facts, query="что ты обо мне знаешь?", limit=4)
    assert len(selected) == 1
    assert selected[0].value == "Анна"
    assert all(fact.trust == "verified" for fact in selected)


def test_pii_and_system_locale_org_are_filtered() -> None:
    facts = (
        _fact(slot="user.preferred_name", value="Анна", trust="verified"),
        _fact(slot="user.locale", value="ru-RU", trust="verified", origin="system"),
        _fact(slot="user.org", value="Acme", trust="verified", origin="system"),
        _fact(
            slot=None,
            value="passport",
            trust="verified",
            contains_pii=True,
            text="passport series 1234",
        ),
        _fact(slot="user.locale", value="be-BY", trust="verified", origin="user_hitl"),
    )
    selected = WriterMemoryFactsPolicy.select_for_writer(facts, query="что ты знаешь", limit=8)
    values = {fact.value for fact in selected}
    assert "Анна" in values
    assert "be-BY" in values
    assert "ru-RU" not in values
    assert "Acme" not in values
    assert "passport" not in values


def test_empty_overview_copy_is_honest() -> None:
    text = WriterMemoryFactsPolicy.honest_empty_overview(locale="ru-RU")
    assert "не знаю" in text.casefold() or "ничего" in text.casefold()
    assert "имя или место" not in text.casefold()
