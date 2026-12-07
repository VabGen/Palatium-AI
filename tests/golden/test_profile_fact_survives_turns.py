# tests/golden/test_profile_fact_survives_turns.py

"""D4 golden: имя, названное один раз, отвечается через двадцать ходов — без модели.

Улика 18.11–21.11: пользователь назвал себя («меня зовут Геннадий»), через несколько ходов
на «как меня зовут?» ассистент снова спрашивал «Как к тебе обращаться?». Причин было две, и
обе здесь проверяются как один шов:

1. **запись** — факт ложился под производный ключ (``key_hint`` извлекателя), а профиль читал
   namespace-окно; такого факта в профиле не было;
2. **чтение** — даже канонический ключ не спасал: ``list_entries(limit=32)`` отдаёт *самые
   свежие* строки, поэтому имя, записанное раньше, вытеснялось более новыми заметками.

D4: ключ записи (``profile:<slot>``) — единственная идентичность факта, чтение идёт по ключу.
Поэтому число последующих ходов не может изменить ответ: это проверяется здесь, начиная с
дословного разбора реплики пользователя и заканчивая готовой фразой ответа.

Ноль LLM-вызовов — не метрика «повезло», а свойство пути: в тесте нет ни одного LLM-порта,
а ``load_profile``/``render_identity_reply`` его и не принимают.
"""

from __future__ import annotations

from typing import Any

import pytest

from palatium_ai.application.services.identity_reply import render_identity_reply
from palatium_ai.application.services.memory_recall import load_profile
from palatium_ai.application.services.memory_write_service import MemoryWriteService
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.domain.memory.profile_facts import profile_entry_key
from palatium_ai.domain.policies.extract_admission import ExtractAdmissionPolicy
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort

_USER = "user-d4-golden"
_THREAD = "thread-d4-golden"
_INTRO = "Привет! Меня зовут Геннадий, давай работать"


class _KeyedOnlyPort:
    """Real store, but any non-keyed read is a defect (D4 contract)."""

    def __init__(self, inner: InMemoryMemoryPort) -> None:
        self._inner = inner

    async def get(self, *, namespace: tuple[str, ...], key: str) -> dict[str, object] | None:
        return await self._inner.get(namespace=namespace, key=key)

    async def put(self, *, namespace: tuple[str, ...], key: str, value: dict[str, object]) -> None:
        await self._inner.put(namespace=namespace, key=key, value=value)

    async def list_entries(self, *, namespace: tuple[str, ...], limit: int = 32) -> list[dict[str, object]]:
        raise AssertionError("D4: the profile must not depend on how many newer rows exist")

    async def search(self, *, namespace: tuple[str, ...], query: str, limit: int = 8) -> list[dict[str, object]]:
        raise AssertionError("I8: a profile lookup is not a ranked search")


async def _twenty_turns_of_other_topics(port: InMemoryMemoryPort) -> None:
    """Later turns keep writing their own memories — the name must not age out of reach."""
    for idx in range(20):
        await port.put(
            namespace=user_namespace(_USER),
            key=f"topic-note-{idx}",
            value={
                "text": f"заметка по теме {idx}",
                "kind": "fact",
                "user_id": _USER,
                "origin": "extract",
                "trust": "inferred",
                "confidence": 0.8,
            },
        )


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_name_stated_once_is_answered_twenty_turns_later() -> None:
    store = InMemoryMemoryPort()
    port: Any = _KeyedOnlyPort(store)

    statement = ExtractAdmissionPolicy.stated_profile_fact(_INTRO)
    assert statement is not None, "the intro states the name explicitly"
    stored = await MemoryWriteService(port).put_profile_slot(
        user_id=_USER,
        thread_id=_THREAD,
        slot=statement.slot,
        value=statement.value,
        source="profile_statement_capture",
    )
    assert stored is True

    await _twenty_turns_of_other_topics(store)

    profile = await load_profile(port, user_id=_USER)
    answer = render_identity_reply(profile, locale="ru-RU")

    # Prompt Suite tone decision: default addressing is formal («Вас зовут …»), see
    # locales/ru.ftl `*[formal]` — the informal «Тебя зовут …» is only used after the user
    # invites it. The old expectation predates that decision; the seam under test is the
    # D4 keyed read/write, not the pronoun.
    assert answer == "Вас зовут Геннадий."
    assert "Как к тебе обращаться?" not in answer
    assert "Palatium" not in answer


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_the_same_key_is_read_and_written() -> None:
    """One identity: the key the writer used is the key the reader asks for."""
    store = InMemoryMemoryPort()
    port: Any = _KeyedOnlyPort(store)
    statement = ExtractAdmissionPolicy.stated_profile_fact("меня зовут Геннадий")
    assert statement is not None

    await MemoryWriteService(port).put_profile_slot(
        user_id=_USER,
        thread_id=_THREAD,
        slot=statement.slot,
        value=statement.value,
        source="profile_statement_capture",
    )

    row = await store.get(namespace=user_namespace(_USER), key=profile_entry_key("user.preferred_name"))
    assert row is not None
    projection = await load_profile(port, user_id=_USER)
    assert projection.name_fact is not None
    assert projection.name_fact.entry_key == profile_entry_key("user.preferred_name")
    assert projection.name_fact.value == "Геннадий"


@pytest.mark.integration()
@pytest.mark.asyncio()
async def test_a_restated_name_keeps_one_row_not_a_new_one() -> None:
    """A repeat of the same statement updates the fact instead of inventing a second name."""
    store = InMemoryMemoryPort()
    port: Any = _KeyedOnlyPort(store)
    service = MemoryWriteService(port)

    for _ in range(3):
        statement = ExtractAdmissionPolicy.stated_profile_fact("меня зовут Геннадий")
        assert statement is not None
        await service.put_profile_slot(
            user_id=_USER,
            thread_id=_THREAD,
            slot=statement.slot,
            value=statement.value,
            source="profile_statement_capture",
        )

    await _twenty_turns_of_other_topics(store)
    projection = await load_profile(port, user_id=_USER)
    name_facts = tuple(fact for fact in projection.facts if fact.slot == "user.preferred_name")

    assert len(name_facts) == 1
    assert projection.usable_name == "Геннадий"
