"""Re-configuring logging must not orphan a logger that is already in use.

`setup_logging` caches the binding per logger (`cache_logger_on_first_use=True`), so
`structlog.configure(processors=[...])` with a fresh list leaves every logger that was used
earlier on the old chain. Two real symptoms:

- a second bootstrap (reload, embedded worker, test harness) keeps writing through the
  previous renderer, and
- ``structlog.testing.capture_logs`` — which works by mutating the configured processors
  list in place — sees nothing from a logger first used by an earlier test. That is what made
  the full suite red while the same contract/invariant files were green in isolation.

The processors list is therefore updated in place. This module pins that seam: bind first,
re-configure second, capture third.
"""

from __future__ import annotations

import io
import logging

from types import SimpleNamespace

import pytest
import structlog


def _settings() -> SimpleNamespace:
    return SimpleNamespace(
        logging=SimpleNamespace(
            json_logs=False,
            level="INFO",
            file=None,
            suppress_modules="",
            filter_modules="",
        ),
        app=SimpleNamespace(name="palatium-ai", version="test", environment="test"),
    )


@pytest.fixture()
def isolated_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    """Configure logging on a throwaway stream and restore global state afterwards."""
    from palatium_ai.core.logging.setup import setup_logging

    monkeypatch.setattr("sys.stdout", io.StringIO())
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    saved_config = structlog.get_config()
    saved_processors = list(saved_config["processors"])
    try:
        setup_logging(_settings())
        yield
    finally:
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)
        saved_config["processors"][:] = saved_processors
        structlog.configure(
            processors=saved_config["processors"],
            context_class=saved_config["context_class"],
            logger_factory=saved_config["logger_factory"],
            wrapper_class=saved_config["wrapper_class"],
            cache_logger_on_first_use=saved_config["cache_logger_on_first_use"],
        )


def test_a_logger_bound_before_reconfiguration_still_reaches_capture(
    isolated_logging: None,
) -> None:
    """The seam the full suite tripped over: bind → reconfigure → capture."""
    from structlog.testing import capture_logs

    from palatium_ai.core.logging.setup import setup_logging

    logger = structlog.get_logger("palatium.test.logging_capture")
    logger.info("first use binds the processors chain")

    # A second bootstrap — the same call the app makes once, and the test harness twice.
    setup_logging(_settings())

    with capture_logs() as logs:
        logger.info("captured")

    assert [entry["event"] for entry in logs] == ["captured"], "re-configuration must update the chain in place, not replace it"


def test_reconfiguration_does_not_grow_the_engineer_visible_chain(
    isolated_logging: None,
) -> None:
    """The in-place update must stay a replacement, never an append (one line per record)."""
    from palatium_ai.core.logging.setup import setup_logging

    before = len(structlog.get_config()["processors"])
    setup_logging(_settings())
    setup_logging(_settings())

    assert len(structlog.get_config()["processors"]) == before
