"""SPEC-007 §5.1 — a shadow gate without a live deadline is a silent gate weakening (I12).

The rollout dial is ``budgets.enforcement: shadow``: the guard measures every turn and refuses
none, which is exactly the state a team can leave running forever by not noticing a date. The
deadline therefore lives in ``policy.yaml`` as data, and the only legal way past it is an
explicit renewal record in SPEC-007 (new date + reason + owner signature).

Two properties are pinned here:

* the *rule* — expired shadow with no renewal, no deadline at all, unsigned renewal, or a
  "renewal" that does not move the date forward are all failures, proven on synthetic dates
  so the check cannot pass by accident of today's calendar;
* the *document* — SPEC-007's renewal table parses, so the day a renewal is needed it can be
  written without inventing a format.

This is not a time bomb: it is red only while governance has lapsed.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from palatium_ai.application.orchestration.policy import EnforcementMode, load_policy
from tests.support.invariants import REPO_ROOT, read_source

_SPEC = REPO_ROOT / "docs" / "specs" / "SPEC-007.md"

#: A renewal may be written for one axis or for the whole dial.
_ALL = "all"


@dataclass(frozen=True)
class _Renewal:
    """One row of the SPEC-007 renewal table: the record is the signature."""

    new_deadline: date
    reason: str
    owner: str


def _renewals(spec_text: str) -> dict[str, _Renewal]:
    """Parse the SPEC-007 §5.1 table; malformed rows fail loudly instead of being skipped.

    A row that cannot be read is worse than no row: it looks like governance happened.
    """
    lines = spec_text.splitlines()
    try:
        start = next(
            index
            for index, line in enumerate(lines)
            if "new_deadline" in line and "reason" in line and "owner" in line and line.lstrip().startswith("|")
        )
    except StopIteration:  # pragma: no cover — the header is part of the spec
        raise AssertionError(f"{_SPEC.name} lost the §5.1 renewal table header") from None

    rows: dict[str, _Renewal] = {}
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if not stripped.startswith("|"):
            break
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if len(cells) != 4:
            raise AssertionError(f"renewal row has {len(cells)} cells, expected 4: {stripped!r}")
        axis, raw_deadline, reason, owner = cells
        if axis.replace("-", "").replace(" ", "") == "" or set(raw_deadline) <= {"-"}:
            continue  # the markdown separator row
        try:
            new_deadline = date.fromisoformat(raw_deadline)
        except ValueError:
            raise AssertionError(f"renewal row for {axis!r} has an unreadable date: {raw_deadline!r}") from None
        if not reason or not owner:
            raise AssertionError(f"renewal row for {axis!r} is unsigned: reason and owner are required")
        rows[axis] = _Renewal(new_deadline=new_deadline, reason=reason, owner=owner)
    return rows


def _problems(
    *,
    enforcement: EnforcementMode,
    deadline: date | None,
    renewals: dict[str, _Renewal],
    today: date,
) -> list[str]:
    """Everything wrong with the shadow window, as sentences (empty = governance is current)."""
    if enforcement != "shadow":
        return []  # off/enforce owe no deadline: one spends nothing, the other is the decision
    if deadline is None:
        return [
            "budgets.enforcement is shadow but budgets.shadow_deadline is absent: "
            "a shadow without an end date is a stub, not a rollout step (I12)"
        ]
    if deadline >= today:
        return []

    renewal = renewals.get(_ALL)
    if renewal is None:
        return [
            f"shadow expired on {deadline.isoformat()} (today {today.isoformat()}) and SPEC-007 §5.1 "
            "has no renewal record: switch the per-intent rows to enforce, or record new date + "
            "reason + owner (I12 forbids a silent extension)"
        ]

    problems: list[str] = []
    if renewal.new_deadline < today:
        problems.append(
            f"shadow renewal in {_SPEC.name} expired on {renewal.new_deadline.isoformat()} "
            f"(today {today.isoformat()}): the extension has lapsed too"
        )
    if renewal.new_deadline <= deadline:
        problems.append(
            f"shadow renewal {renewal.new_deadline.isoformat()} does not extend the deadline "
            f"{deadline.isoformat()}: this is a re-statement, not a decision"
        )
    return problems


def test_an_expired_shadow_without_a_renewal_is_red() -> None:
    """The rule's whole point: on the day after the deadline, the gate must not stay silent."""
    problems = _problems(
        enforcement="shadow",
        deadline=date(2026, 12, 3),
        renewals={},
        today=date(2026, 12, 4),
    )

    assert problems, "an expired shadow must fail the governance gate"
    assert "2026-12-03" in problems[0]


def test_a_shadow_on_its_last_day_is_still_legal() -> None:
    """The deadline is inclusive: the day itself is still a valid shadow day."""
    assert not _problems(
        enforcement="shadow",
        deadline=date(2026, 12, 3),
        renewals={},
        today=date(2026, 12, 3),
    )


def test_a_shadow_without_any_deadline_is_red() -> None:
    assert _problems(enforcement="shadow", deadline=None, renewals={}, today=date(2026, 11, 19))


def test_a_signed_renewal_keeps_the_gate_green() -> None:
    renewal = _Renewal(new_deadline=date(2026, 12, 17), reason="live shadow traffic still thin", owner="owner")

    assert not _problems(
        enforcement="shadow",
        deadline=date(2026, 12, 3),
        renewals={_ALL: renewal},
        today=date(2026, 12, 4),
    )


def test_a_renewal_that_does_not_move_the_date_is_red() -> None:
    renewal = _Renewal(new_deadline=date(2026, 12, 3), reason="again", owner="owner")

    problems = _problems(
        enforcement="shadow",
        deadline=date(2026, 12, 3),
        renewals={_ALL: renewal},
        today=date(2026, 12, 4),
    )

    assert any("does not extend" in problem for problem in problems)


def test_enforce_and_off_owe_no_deadline() -> None:
    for mode in ("off", "enforce"):
        assert not _problems(enforcement=mode, deadline=None, renewals={}, today=date(2026, 11, 19))


def test_the_shipped_policy_is_current_or_has_a_recorded_renewal() -> None:
    """Live check against today's date: green now means the window has not lapsed yet."""
    budgets = load_policy().budgets
    renewals = _renewals(read_source(_SPEC))

    problems = _problems(
        enforcement=budgets.enforcement,
        deadline=budgets.shadow_deadline,
        renewals=renewals,
        today=date.today(),
    )

    assert not problems, "shadow governance lapsed:\n- " + "\n- ".join(problems)


def test_the_spec_renewal_table_parses() -> None:
    """The format must be readable *before* a renewal is needed, not invented in a hurry."""
    renewals = _renewals(read_source(_SPEC))

    assert all(row.reason and row.owner for row in renewals.values())
