# src/palatium_ai/core/logging/setup.py

"""Настройка логирования."""

from __future__ import annotations

import contextlib
import copy
import logging
import logging.handlers
import sys

from typing import TYPE_CHECKING, Any

import structlog

from .filters import SuppressFilter
from .processors import (
    add_context_vars,
    add_timestamp,
    normalize_agent_schema,
    redact_observability_strings,
)
from .redact import redact_secrets

if TYPE_CHECKING:
    from structlog.types import Processor

    from palatium_ai.core.config import Settings


def _stable_processors(processors: list[Processor]) -> list[Processor]:
    """Return the live processors list, updated in place when it already exists.

    ``structlog.configure(processors=new_list)`` rebinds the chain only for loggers created
    later. A logger already bound keeps the old list object, so re-configuring logging
    silently orphaned it. Mutating the existing list keeps every cached logger, the test
    capture and the current configuration on one chain.
    """
    current = structlog.get_config().get("processors")
    if isinstance(current, list) and current is not processors:
        current[:] = processors
        return current
    return processors


def setup_logging(settings: Settings) -> None:
    """Настраивает логирование на основе объекта Settings (Dependency Injection)."""
    log_cfg = settings.logging
    app_cfg = settings.app

    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(
        app_version=app_cfg.version,
        environment=app_cfg.environment,
        app_name=app_cfg.name,
    )

    base_processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.PositionalArgumentsFormatter(),
        add_timestamp,
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
        structlog.processors.UnicodeDecoder(),
        structlog.processors.CallsiteParameterAdder(
            parameters=[
                structlog.processors.CallsiteParameter.FILENAME,
                structlog.processors.CallsiteParameter.FUNC_NAME,
                structlog.processors.CallsiteParameter.LINENO,
            ]
        ),
        add_context_vars,
        normalize_agent_schema,
        redact_secrets,
        # After enrichment / secret-key wipe; before renderer (PII at obs boundary).
        redact_observability_strings,
    ]

    renderer: Processor
    if log_cfg.json_logs:
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(
            colors=True,
            pad_event_to=30,
            exception_formatter=structlog.dev.rich_traceback,
        )

    structlog.configure(
        # The processors list is mutated in place, never replaced: structlog caches the
        # list *per bound logger* on first use (``cache_logger_on_first_use=True``), so a
        # ``configure(processors=[...])`` with a fresh list orphans every logger already in
        # use. Two consequences were real: a second bootstrap (reload, embedded worker)
        # left old loggers on the stale chain, and ``structlog.testing.capture_logs`` — which
        # works by mutating the configured list — saw nothing from loggers first used in an
        # earlier test. One object keeps cached loggers, capture and re-configuration on the
        # same chain.
        processors=_stable_processors([*base_processors, renderer]),
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, log_cfg.level.upper(), logging.INFO))

    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)

    # Uvicorn --reload on Windows pipes worker stdout; without line buffering, access /
    # turn logs stay invisible until the buffer fills or the process exits.
    #
    # `encoding="utf-8"` is mandatory, not cosmetic: a piped stdio stream defaults to
    # `locale.getpreferredencoding()` — cp1251/cp866 on a Russian Windows host — so
    # Cyrillic structlog events are written as single-byte legacy bytes and every
    # UTF-8 reader (log shipper, VS Code terminal, log tooling) renders them as the
    # classic "UTF-8 bytes shown through a cp1251 console" mojibake. `errors="replace"`
    # keeps a hostile code page from crashing a log call (040: logging is best-effort
    # telemetry, but it must not lie about the encoding).
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            with contextlib.suppress(OSError, ValueError, AttributeError):
                reconfigure(encoding="utf-8", errors="replace", line_buffering=True)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.terminator = "\n"
    console_handler.setFormatter(logging.Formatter("%(message)s"))
    console_handler.setLevel(getattr(logging, log_cfg.level.upper(), logging.INFO))
    root_logger.addHandler(console_handler)

    # After rebuilding root handlers, route uvicorn through root so access lines
    # share the same line-buffered stream (dictConfig handlers may target a stale pipe).
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uv_logger = logging.getLogger(name)
        uv_logger.handlers.clear()
        uv_logger.propagate = True
        uv_logger.setLevel(getattr(logging, log_cfg.level.upper(), logging.INFO))

    if log_cfg.file:
        file_handler = logging.handlers.RotatingFileHandler(log_cfg.file, maxBytes=10_485_760, backupCount=5, encoding="utf-8")
        file_handler.terminator = "\n"
        file_handler.setFormatter(logging.Formatter("%(message)s"))
        file_handler.setLevel(getattr(logging, log_cfg.level.upper(), logging.INFO))
        root_logger.addHandler(file_handler)

    suppress_modules = [m.strip() for m in log_cfg.suppress_modules.split(",") if m.strip()]
    for mod in suppress_modules:
        logging.getLogger(mod).setLevel(logging.WARNING)

    filter_modules = [m.strip() for m in log_cfg.filter_modules.split(",") if m.strip()]
    if filter_modules:
        root_logger.addFilter(SuppressFilter(filter_modules))


def build_uvicorn_log_config() -> dict[str, Any]:
    """
    Возвращает совместимую с uvicorn конфигурацию логов для печати без сырых `%s/%d`.

    Примечание: у uvicorn есть специальные поля в log records, поэтому мы берём его
    дефолтный LOGGING_CONFIG и только отключаем use_colors.
    """
    from uvicorn.config import LOGGING_CONFIG

    log_config = copy.deepcopy(LOGGING_CONFIG)
    formatters = log_config.get("formatters", {})

    default_formatter = formatters.get("default")
    if isinstance(default_formatter, dict):
        default_formatter["use_colors"] = False

    access_formatter = formatters.get("access")
    if isinstance(access_formatter, dict):
        access_formatter["use_colors"] = False

    return log_config
