# tests/integration/test_memory_put_embedding_failed.py

"""A dead embedding provider must not fail the write: the row lands, FTS still finds it.

Design step (1) of §3 in ``docs/hardening/2026-11-27-memory-hardening-design.md``: the
embedding call inside ``PostgresMemoryPort.put`` is an *optional recall* step, not part of
the write contract. ``search`` already degraded softly (``memory.search.embedding_failed``)
while ``put`` propagated the provider error — and ``put`` is on the hot path
(``SessionScratchpadService.save`` runs every turn that adds a pin), so an outage took the
user's turn down with it.

Deliberately **only** step (1): ``embedding = NULL`` + a counter. The deferred
``embed_entry`` op and its backlog gauge are not implemented here, so a row written during
an outage keeps a NULL vector until the key is written again — that loss is recorded as a
known limitation, not papered over.

Disposable cluster only, same predicate as the rest of the repo::

    uv run python scripts/db_target_guard.py && \\
      uv run pytest tests/integration/test_memory_put_embedding_failed.py -q

Two boundaries are pinned:

* a provider outage degrades to FTS (this file's first test);
* a **wrong vector width** stays a hard error. The dimension check is outside the
  ``except`` on purpose: that is a schema breach (060), not an outage, and silently
  storing ``NULL`` forever would hide a misconfigured model behind "we're just slow".
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
import pytest_asyncio

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.infrastructure.memory.postgres_memory_port import PostgresMemoryPort
from scripts.db_target_guard import (
    DISPOSABLE_HOST,
    DISPOSABLE_PORT,
    is_disposable_database_name,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from sqlalchemy.ext.asyncio import AsyncEngine

pytestmark = pytest.mark.integration()

#: A value that must never appear in a metric label or a log field. The counter classifies
#: by exception *type*; if a future change starts labelling by ``str(exc)``, this string
#: would be scraped from ``/metrics``.
_SECRET_IN_MESSAGE = "sk-live-embed-gateway-0987654321"

_ROW_EMBEDDING_NULL = "SELECT embedding IS NULL FROM memory.entries WHERE user_id = :user_id AND entry_key = :entry_key"


class _OutageEmbeddings:
    """``EmbeddingPort`` that is down: every call raises the way a gateway timeout does."""

    def __init__(self) -> None:
        self.calls = 0

    async def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
        _ = (texts, model)
        self.calls += 1
        msg = f"embedding gateway unreachable (Authorization: Bearer {_SECRET_IN_MESSAGE})"
        raise TimeoutError(msg)


class _WrongWidthEmbeddings:
    """Provider answers, but with a vector the memory schema cannot hold."""

    async def embed(self, texts: list[str], *, model: str | None = None) -> list[list[float]]:
        _ = model
        return [[0.1, 0.2, 0.3] for _ in texts]


def _is_disposable_url(database_url: str) -> bool:
    url = make_url(database_url)
    return url.host == DISPOSABLE_HOST and url.port == DISPOSABLE_PORT and is_disposable_database_name(url.database or "")


def _refuse_a_working_database(database_url: str) -> None:
    """Skip unless ``DATABASE_URL`` is the guard's disposable target (fail-closed)."""
    if _is_disposable_url(database_url):
        return
    pytest.skip(
        "[disposable-only] writes rows into memory.entries; it runs only against the disposable cluster "
        f"({DISPOSABLE_HOST}:{DISPOSABLE_PORT}, database *_disposable). "
        "Run: uv run python scripts/db_target_guard.py && "
        "uv run pytest tests/integration/test_memory_put_embedding_failed.py -q"
    )


async def _table_present(engine: AsyncEngine) -> bool:
    async with engine.connect() as connection:
        return (await connection.execute(text("SELECT to_regclass('memory.entries')"))).scalar_one() is not None


async def _embedding_is_null(engine: AsyncEngine, *, user_id: str, key: str) -> bool:
    async with engine.connect() as connection:
        value = (
            await connection.execute(
                text(_ROW_EMBEDDING_NULL),
                {"user_id": user_id, "entry_key": key},
            )
        ).scalar_one()
    return bool(value)


async def _delete_rows(engine: AsyncEngine, *, user_id: str) -> None:
    async with engine.begin() as connection:
        await connection.execute(
            text("DELETE FROM memory.entries WHERE user_id = :user_id"),
            {"user_id": user_id},
        )


@pytest_asyncio.fixture()
async def memory_stack(
    requires_database: str,
) -> AsyncIterator[tuple[AsyncEngine, async_sessionmaker[AsyncSession], str]]:
    """Migrated disposable DB + one unique owner for this test."""
    _refuse_a_working_database(requires_database)
    engine = create_async_engine(requires_database)
    if not await _table_present(engine):
        await engine.dispose()
        pytest.fail(
            "memory.entries is missing — run `uv run python scripts/db_target_guard.py && "
            "uv run alembic upgrade head` against the disposable database first"
        )
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    user = f"embed-fail-{uuid4().hex[:10]}"
    try:
        yield engine, session_factory, user
    finally:
        await _delete_rows(engine, user_id=user)
        await engine.dispose()


@pytest.mark.asyncio()
async def test_put_survives_an_embedding_outage_and_fts_still_finds_the_row(
    memory_stack: tuple[AsyncEngine, async_sessionmaker[AsyncSession], str],
) -> None:
    """The defect: a provider timeout used to propagate out of ``put`` and kill the turn."""
    engine, session_factory, user = memory_stack
    outage = _OutageEmbeddings()
    port = PostgresMemoryPort(session_factory, embeddings=outage)
    key = "deploy-port"
    text_value = "zebra deployment port is 5432"

    before = agent_metrics.memory_embedding_failed_count(stage="put", error_type="timeout")

    # The whole point: no exception escapes. The write is the contract; the vector is not.
    await port.put(
        namespace=user_namespace(user),
        key=key,
        value={"text": text_value, "kind": "fact", "confidence": 1.0, "contains_pii": False},
    )
    assert outage.calls >= 1, "the test must exercise the failing provider, not skip it"

    # Stored, and stored without a vector: NULL is the honest record of "not embedded yet".
    assert await _embedding_is_null(engine, user_id=user, key=key) is True

    # Retrieval degrades instead of failing: full text still answers, using the same
    # ``_search_vector`` → ``_search_fts`` fallback ``search`` already had.
    hits = await port.search(namespace=user_namespace(user), query="zebra", limit=5)
    assert [hit["_entry_key"] for hit in hits] == [key]

    # The silent half is measured: one closed-label increment, classified by type.
    assert agent_metrics.memory_embedding_failed_count(stage="put", error_type="timeout") == before + 1
    # And the provider message (with a credential in it) never becomes a label.
    assert agent_metrics.memory_embedding_failed_count(stage="put", error_type="unknown") == 0


@pytest.mark.asyncio()
async def test_a_wrong_vector_width_still_fails_the_write(
    memory_stack: tuple[AsyncEngine, async_sessionmaker[AsyncSession], str],
) -> None:
    """Deliberate asymmetry: outage → NULL, schema breach → raise (no row at all)."""
    engine, session_factory, user = memory_stack
    port = PostgresMemoryPort(session_factory, embeddings=_WrongWidthEmbeddings())
    key = "wrong-width"

    with pytest.raises(ValueError, match="Vector dim"):
        await port.put(
            namespace=user_namespace(user),
            key=key,
            value={"text": "mismatched width", "kind": "fact", "confidence": 1.0},
        )

    async with engine.connect() as connection:
        stored = (
            await connection.execute(
                text("SELECT count(*) FROM memory.entries WHERE user_id = :user_id AND entry_key = :key"),
                {"user_id": user, "key": key},
            )
        ).scalar_one()
    assert stored == 0, "a dimension mismatch must not leave a half-written row behind"
