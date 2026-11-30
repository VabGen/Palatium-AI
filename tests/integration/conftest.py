# tests/integration/conftest.py

"""Integration test fixtures — opt-in when external services are available."""

from __future__ import annotations

import os

from collections import Counter

import pytest

from tests.support.database import database_url_or_skip, require_database_enabled

# The gate lives in ``tests/support/database.py`` because ``tests/perf`` (the pgvector latency
# eval) must apply the same "this job owns a database" rule. Kept under this name: the CI
# contract tests (``tests/unit/test_ci_integration_db_job.py``) assert on it directly.
_require_database_enabled = require_database_enabled


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "integration: graph/service integration (no live LLM)")


@pytest.fixture(scope="session")
def database_url() -> str | None:
    return os.environ.get("DATABASE_URL")


@pytest.fixture()
def requires_database(database_url: str | None) -> str:
    if database_url:
        return database_url
    return database_url_or_skip(owner="tests/integration")


@pytest.fixture(scope="session")
def neo4j_credentials() -> tuple[str, str, str] | None:
    uri = os.environ.get("GRAPHITI_NEO4J_URI")
    user = os.environ.get("GRAPHITI_NEO4J_USER", "neo4j")
    password = os.environ.get("GRAPHITI_NEO4J_PASSWORD")
    if not uri or not password:
        return None
    return uri, user, password


@pytest.fixture()
def requires_neo4j(neo4j_credentials: tuple[str, str, str] | None) -> tuple[str, str, str]:
    if neo4j_credentials is None:
        pytest.skip("[neo4j-optin] GRAPHITI_NEO4J_URI/PASSWORD not set — skip Neo4j integration")
    try:
        import neo4j  # noqa: F401
    except ImportError:
        pytest.skip("[neo4j-optin] neo4j driver not installed — uv sync --frozen")
    return neo4j_credentials


#: Reason tags the integration suite is allowed to skip with, grouped for the summary. The
#: closed vocabulary itself is enforced by ``tests/unit/test_integration_skip_reasons.py``;
#: this map only decides which tag becomes which sentence in the terminal.
_SKIP_TAG_LABELS = {
    "[database-optin]": "database-optin",
    "[disposable-only]": "disposable-only",
    "[neo4j-optin]": "neo4j-optin",
    "[rls-role]": "rls-role",
    "[schema-unavailable]": "schema-unavailable",
}


def _skip_tag(report: pytest.TestReport) -> str | None:
    """The leading ``[tag]`` of a skip report, or ``None`` for anything else.

    ``pytest.skip`` stores ``(path, lineno, reason)`` in ``longrepr``; a marker-added skip
    stores a string. Both are read as text — the gate, not this function, decides whether an
    untagged reason is legal.
    """
    longrepr = getattr(report, "longrepr", "")
    reason = str(longrepr[2]) if isinstance(longrepr, tuple) and len(longrepr) == 3 else str(longrepr)
    for tag in _SKIP_TAG_LABELS:
        if tag in reason:
            return tag
    return None


def pytest_terminal_summary(terminalreporter: pytest.TerminalReporter, exitstatus: int, config: pytest.Config) -> None:
    """Say out loud how much of the integration suite did not run, and why.

    A local run without ``DATABASE_URL`` skips the SQL paths silently: 38 green dots look
    like "the integration suite passed", when in fact none of it touched Postgres. One line
    at the end turns that into a number the operator cannot miss.
    """
    del exitstatus, config  # part of the hook signature only
    skipped = list(terminalreporter.stats.get("skipped", []))
    if not skipped:
        return
    tagged = Counter(tag for report in skipped if (tag := _skip_tag(report)) is not None)
    if not tagged:
        return
    collected = int(getattr(getattr(terminalreporter, "_session", None), "testscollected", 0) or 0)
    not_run = sum(tagged.values())
    breakdown = ", ".join(f"{_SKIP_TAG_LABELS[tag]}: {count}" for tag, count in tagged.most_common())
    terminalreporter.write_sep("-", "integration skip summary")
    terminalreporter.write_line(
        f"{not_run} из {collected} интеграционных тестов не выполнены ({breakdown})."
        " Локально это ожидаемо; в CI их прогоняет job integration-db-disposable."
    )
