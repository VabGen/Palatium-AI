"""A shipped policy knob must be read by the product, or be declared decorative (I12).

``policy.yaml`` is executable configuration: an operator changes a number there and expects
the turn to change. That expectation is what ``budgets.max_revisions`` broke until
2026-11-26 — declared in the model (``policy.py:115``), set to ``1`` in the YAML, and **read
by nothing**; the live bound was ``MAX_QUALITY_REVISIONS`` (default ``2``), so an operator who
set ``0`` to stop the Critic revision loop still got two. The knob did not lie by being wrong,
it lied by being absent from every call path.

The fix made the knob live (``intent_hitl_flow.max_quality_revisions()`` reads it, the env value
stays the deployed ceiling), and this file is the ratchet that keeps the class from coming back:

* every field of ``TurnBudgets`` must either appear in a real read (``.budgets.<field>``) in
  ``src/``, or be named in ``_UNREAD`` with the bound that *actually* governs, the numbers the
  two disagree on, and who closes it;
* the ratchet is two-sided — the day a declared knob is read, its entry must be deleted, so a
  «known dead knob» note cannot outlive the defect (that is exactly what happened to
  ``max_revisions``: the entry existed for one commit, the wiring deleted it);
* the scanner is itself tested in both directions, otherwise an empty ``_UNREAD`` would only
  prove that a broken scanner finds nothing.

Nothing here reads an answer, a prompt or a secret: only field names, source text and numbers.
"""

from __future__ import annotations

import re

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from palatium_ai.application.orchestration import policy
from palatium_ai.application.orchestration.policy import TurnBudgets
from palatium_ai.core.config.observability import ObservabilityConfig
from tests.support.invariants import SRC_ROOT, read_source, source_files

#: ``table.budgets.<field>`` / ``shipped_policy().budgets.<field>`` — a read, not a definition.
_READ = re.compile(r"\.budgets\.([a-z_][a-z0-9_]*)")
#: Assignment inside the model class body is the declaration, not a read.
_MODEL_FILE: Final[Path] = SRC_ROOT / "palatium_ai" / "application" / "orchestration" / "policy.py"


@dataclass(frozen=True)
class _Unread:
    """A knob the product declares, ships, and never consults."""

    #: Where the bound that really governs is defined (``file``, 1-based ``line``, ``symbol``).
    file: Path
    line: int
    symbol: str
    #: The number ``policy.yaml`` ships, and the number the product actually uses.
    shipped_value: int
    effective_default: int
    #: What an operator would expect and what happens instead — no apology, the mechanism.
    why: str
    #: Who closes it; a note without an owner is folklore.
    owner: str


#: Empty on purpose, and that is a result, not an omission.
#:
#: The one entry this dict ever held was ``max_revisions`` (2026-11-26): ``shipped_value: 1``
#: against ``effective_default: 2`` governed by ``intent_hitl_flow.py::max_quality_revisions``.
#: The owner chose to make the knob live, so the entry was deleted in the same change that
#: wired it — which is what this file demands. The machinery stays: a new dead knob fails on
#: its first commit, and the next author has a place to record it honestly.
_UNREAD: Final[dict[str, _Unread]] = {}


def _reads(field: str) -> list[str]:
    """Every ``src/`` site that reads ``budgets.<field>``, as ``relative/path:line``.

    The field *declaration* inside ``class TurnBudgets`` is not a read: ``max_revisions: int =
    Field(...)`` would otherwise make every knob look consulted. Reads elsewhere in the model
    file do count — ``validate_policy`` refuses a shadow mode with no ``shadow_deadline``, and
    that refusal is the product obeying the knob.
    """
    pattern = re.compile(rf"\.budgets\.{re.escape(field)}\b")
    sites: list[str] = []
    for path in source_files():
        lines = _without_model_body(path, read_source(path).splitlines())
        for number, line in enumerate(lines, 1):
            if pattern.search(line):
                sites.append(f"{path.relative_to(SRC_ROOT.parent).as_posix()}:{number}")
    return sites


def _without_model_body(path: Path, lines: list[str]) -> list[str]:
    """``lines`` with the ``TurnBudgets`` class body blanked out (declarations, not reads)."""
    if path != _MODEL_FILE:
        return lines
    start = next((index for index, line in enumerate(lines) if line.startswith("class TurnBudgets")), None)
    if start is None:
        return lines
    blanked = list(lines)
    for index in range(start, len(lines)):
        if index > start and lines[index].startswith("class "):
            break
        blanked[index] = ""
    return blanked


def _dead_knobs(fields: Iterable[str], declared: Mapping[str, object]) -> list[str]:
    """Fields with no reader and no declaration — the pure part of the ratchet."""
    return sorted(field for field in fields if field not in declared and not _reads(field))


def test_every_shipped_budget_knob_is_read_or_declared_decorative() -> None:
    """The ratchet: a knob nothing reads is a promise the product does not keep."""
    declared_fields = set(TurnBudgets.model_fields)
    undeclared = _dead_knobs(declared_fields, _UNREAD)

    assert undeclared == [], (
        f"these `budgets` knobs are shipped and never read: {undeclared}. Either wire them "
        "(`.budgets.<field>` at the call site that should obey them) or add an `_UNREAD` entry "
        "naming the bound that really governs, the numbers the two disagree on, and who closes "
        "the gap. A knob an operator can set and the product ignores is a false regulator (I12)."
    )
    assert set(_UNREAD) <= declared_fields, (
        f"`_UNREAD` names fields that are not in `TurnBudgets`: {sorted(set(_UNREAD) - declared_fields)} "
        "— a stale declaration hides a renamed or removed knob"
    )


def test_the_ratchet_can_see_both_a_reader_and_its_absence() -> None:
    """An empty `_UNREAD` is only meaningful if the scanner still finds reads.

    Without this the whole file would pass on a broken regex, an empty ``src/`` walk or a
    blanking step that swallowed the model file entirely — the «no samples reads as no
    problem» defect this repository keeps paying for.
    """
    assert _reads("enforcement"), (
        "no reader of `budgets.enforcement` found: the scan is broken (the guard reads it in "
        "`turn_budget.py`), and every verdict below would be meaningless"
    )
    assert _reads("no_such_knob_exists") == [], "the scan must report an absence as an absence"
    assert any("intent_hitl_flow.py" in site for site in _reads("max_revisions")), (
        "`budgets.max_revisions` must be read by the accessor that made it live "
        "(`intent_hitl_flow.max_quality_revisions`); its other readers do not bound the loop"
    )

    assert _dead_knobs({"enforcement"}, {}) == []
    assert _dead_knobs({"made_up_knob"}, {}) == ["made_up_knob"]
    assert _dead_knobs({"made_up_knob"}, {"made_up_knob": object()}) == []


def test_a_declared_knob_must_still_have_no_reader() -> None:
    """Two-sided on purpose: the note dies with the defect, it does not outlive it."""
    now_read = sorted(field for field in _UNREAD if _reads(field))
    assert now_read == [], (
        f"{now_read} is declared decorative and now has a reader. Delete its `_UNREAD` entry in "
        "the same change that wires it — a note that survives its own fix is how the next "
        "reader learns to distrust this file."
    )


def test_the_declaration_names_the_bound_that_really_governs() -> None:
    """The entry must point at live code, and the code must be the thing it names."""
    for field, entry in _UNREAD.items():
        assert entry.file.is_file(), f"{field}: `{entry.file}` does not exist any more"
        lines = read_source(entry.file).splitlines()
        assert 1 <= entry.line <= len(lines), f"{field}: line {entry.line} is outside `{entry.file.name}`"
        assert entry.symbol in lines[entry.line - 1], (
            f"{field}: `{entry.file.name}:{entry.line}` no longer mentions `{entry.symbol}` — the "
            "declaration has drifted away from the code it describes"
        )
        assert entry.shipped_value != entry.effective_default, (
            f"{field}: the shipped value ({entry.shipped_value}) and the effective default "
            f"({entry.effective_default}) agree, so the «the knob lies» claim needs re-checking — "
            "either the defect changed shape or the note is stale"
        )
        assert str(entry.why).strip(), f"{field}: a declaration needs the mechanism, not a shrug"
        assert str(entry.owner).strip(), f"{field}: a declaration needs an owner, not a shrug"


def test_the_numbers_in_the_declaration_are_the_shipped_ones() -> None:
    """Both numbers are asserted against the real artifacts, not copied into a comment."""
    shipped = policy.shipped_policy().budgets
    effective = ObservabilityConfig.model_fields["max_quality_revisions"].default

    for field, entry in _UNREAD.items():
        assert getattr(shipped, field) == entry.shipped_value, (
            f"{field}: `policy.yaml` now ships {getattr(shipped, field)}, the declaration says "
            f"{entry.shipped_value} — change one of them deliberately"
        )
        assert effective == entry.effective_default, (
            "`ObservabilityConfig.max_quality_revisions` default moved to "
            f"{effective}, the declaration says {entry.effective_default} — re-read "
            "MASTER_PLAN §3.2.7 п.9 before editing the note"
        )
