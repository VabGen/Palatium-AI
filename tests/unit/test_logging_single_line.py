"""One log record is one line, no matter how many times logging is configured.

C4 evidence from the 20.11 log: ``17:04:04.809|17:04:04.809| Provider List: …`` — the
prefix appeared twice on one record. The 20.11 audit measured the Python side
(``docs/audit/dialog-audit-2026-11-20.md``, C12): one ``setup_logging`` definition, one
call, handlers cleared before installation, and **zero** duplicated prefixes in the
sampled window — so the doubling was born in the collection layer, not here.

This module pins the property that makes that conclusion safe to rely on: configuring
logging twice must not leave two console handlers, and one record must produce exactly
one terminated line. Without the handler sweep ``setup_logging`` is additive, and every
record would be written once per call — a defect that only shows up after a second
bootstrap (reload, test harness, embedded worker).
"""

from __future__ import annotations

import logging

from types import SimpleNamespace

import pytest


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


class _RecordingStream:
    """Stdio double: the handler holds this object, so ``written`` is the wire."""

    def __init__(self) -> None:
        self.written: list[str] = []

    def reconfigure(self, **_kwargs: object) -> None:
        return None

    def write(self, text: str) -> int:
        self.written.append(text)
        return len(text)

    def flush(self) -> None:
        return None

    def isatty(self) -> bool:
        return False


@pytest.fixture()
def configured_logging(monkeypatch: pytest.MonkeyPatch) -> _RecordingStream:
    """Install logging twice (the defect scenario) and restore root handlers afterwards."""
    from palatium_ai.core.logging.setup import setup_logging

    stream = _RecordingStream()
    monkeypatch.setattr("sys.stdout", stream)
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    try:
        setup_logging(_settings())
        setup_logging(_settings())
        yield stream
    finally:
        root.handlers[:] = saved_handlers
        root.setLevel(saved_level)


def test_two_configurations_leave_one_console_handler(configured_logging: _RecordingStream) -> None:
    """Count our handlers, not pytest's: a capture handler is not an application writer."""
    root = logging.getLogger()
    ours = [handler for handler in root.handlers if type(handler) is logging.StreamHandler]

    assert len(ours) == 1, f"setup_logging is additive: {len(ours)} console handlers write every record"
    assert ours[0].terminator == "\n"
    assert ours[0].formatter is not None
    assert ours[0].formatter._fmt == "%(message)s"


def test_one_record_is_one_terminated_line(configured_logging: _RecordingStream) -> None:
    logging.getLogger("palatium_ai.test.c4").warning("c4-once")

    payload = "".join(configured_logging.written)

    assert payload.count("c4-once") == 1, f"one record rendered {payload.count('c4-once')} times: {payload!r}"
    assert payload.endswith("\n"), "the record has no terminator"
    assert payload.count("\n") == 1, f"one record produced {payload.count(chr(10))} lines: {payload!r}"
