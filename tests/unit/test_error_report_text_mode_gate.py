# tests/unit/test_error_report_text_mode_gate.py

"""``detail="text"`` must not appear in a production call site without a review.

``sanitize_error`` has three modes, and only two of them are safe to assume:

* ``"none"`` — the closed code, nothing else. A durable column or a queue field.
* ``"type"`` — ``code:ExceptionClass``. Stable, non-user-controlled, tells a quota error
  apart from a timeout without quoting anything.
* ``"text"`` — the message through ``redact``, which masks *personal* data but **not**
  credentials: ``429 on key sk-live-…``, ``Authorization: Bearer eyJ…`` and
  ``postgresql://user:pass@host/db`` pass through unchanged. Its ``ValidationError``
  branch is safe by construction (pydantic's ``input_value`` is never formatted); the
  free-text branch is exactly as safe as the caller's judgement.

The limit is stated in the module docstring, but a docstring is not a gate: the next
``logger.debug(..., error=sanitize_error(exc, detail="text"))`` would pass every existing
test, because no test reads the *call sites*. This file is that gate. It is deliberately
structural rather than behavioural: it cannot prove a message is safe, only that nobody
claimed otherwise without editing this list.
"""

from __future__ import annotations

import ast

from pathlib import Path

_SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "palatium_ai"

#: Modes a production sink may use. Adding ``"text"`` here *is* the review — it must come
#: with a note saying which sink is safe and why (redaction, structured payload, etc.).
_ALLOWED_DETAILS = frozenset({"none", "type"})


def _calls(tree: ast.AST) -> list[ast.Call]:
    """Every ``sanitize_error(...)`` call in one parsed module (name or attribute form)."""
    found: list[ast.Call] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
        if name == "sanitize_error":
            found.append(node)
    return found


def _offenders(source: str) -> list[tuple[int, str]]:
    """``(line, reason)`` for calls whose ``detail`` is unsafe or cannot be read.

    Two refusals, one rule — *the gate may only accept what it can verify*: an explicit
    mode outside ``_ALLOWED_DETAILS`` (``"text"`` today, a typo tomorrow) and an
    unresolvable argument. ``sanitize_error`` takes ``detail`` as keyword-only, so a
    positional second argument is a ``TypeError`` at runtime and not this gate's business.
    A ``**kwargs`` expansion, however, *can* carry ``detail``: flagged for the same reason.
    """
    problems: list[tuple[int, str]] = []
    for call in _calls(ast.parse(source)):
        for keyword in call.keywords:
            if keyword.arg is None:
                problems.append((call.lineno, "unverifiable **kwargs"))
                continue
            if keyword.arg != "detail":
                continue
            value = keyword.value
            if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
                problems.append((call.lineno, "detail is not a literal"))
            elif value.value not in _ALLOWED_DETAILS:
                problems.append((call.lineno, f'detail="{value.value}"'))
    return problems


def _production_sources() -> list[tuple[str, str]]:
    """``(relative path, source)`` for every module under ``src/palatium_ai``."""
    return [
        (path.relative_to(_SRC_ROOT).as_posix(), path.read_text(encoding="utf-8")) for path in sorted(_SRC_ROOT.rglob("*.py"))
    ]


def test_no_production_call_site_asks_for_free_text() -> None:
    """The sink contract: a stored column or a log line names the failure, never its text."""
    offenders = [
        f"{relative}:{line} {reason}" for relative, source in _production_sources() for line, reason in _offenders(source)
    ]

    assert not offenders, "free-text error rendering reached a production sink: " + "; ".join(offenders)


def test_the_gate_is_not_vacuous() -> None:
    """A renamed helper would silently empty the scan, so the call sites are counted.

    Eleven exist today (``memory_extract`` ×7, ``memory_consolidate`` ×2,
    ``memory_promote`` ×2 — including the durable ``job_queue.fail`` call with no
    ``detail``). The floor is ``>=`` rather than ``==`` on purpose: a *new* sink is a
    legitimate change and must not be blocked by arithmetic, while a rename (0), a mass
    deletion, or a sink that moved to an unexpected module fails loudly. The file set is
    exact because a new place that renders errors *is* the review this gate exists for.
    """
    total = 0
    files: set[str] = set()
    for relative, source in _production_sources():
        calls = _calls(ast.parse(source))
        if calls:
            files.add(relative)
            total += len(calls)

    assert total >= 11, f"the gate found only {total} sanitize_error call sites; a rename slipped through"
    assert files == {
        "application/services/memory_extract.py",
        "jobs/memory_consolidate.py",
        "jobs/memory_promote.py",
    }, f"unexpected call-site files: {sorted(files)}"


def test_a_text_call_site_would_be_caught() -> None:
    """The gate's red phase, on synthetic source (a gate that cannot fail is decoration)."""
    source = """
def leaked(exc):
    logger.error("x.failed", error=sanitize_error(exc, detail="text"))
"""
    assert _offenders(source) == [(3, 'detail="text"')]


def test_a_dynamic_detail_would_be_caught() -> None:
    """A non-literal mode cannot be verified, so it is refused like ``"text"``."""
    source = """
def forwarded(exc, mode):
    return sanitize_error(exc, detail=mode)
"""
    assert _offenders(source) == [(3, "detail is not a literal")]


def test_the_two_safe_modes_pass_the_gate() -> None:
    """The positive control: the shipped shapes stay green, including the omitted default."""
    source = """
def durable(exc):
    return sanitize_error(exc)


def logged(exc):
    logger.error("x.failed", error=sanitize_error(exc, detail="type"))
"""
    assert _offenders(source) == []
