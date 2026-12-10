# tests/unit/test_edms_selection_labels.py

"""Freeze for the S0 labelled retrieval set (tests/fixtures/edms_selection/labels.jsonl).

Why a hash test: the 116-row set is the measuring stick for EDMS tool recall. If it can
be edited while the ranking is being tuned, recall@k stops meaning anything. The hash
below is the reviewed value; changing it (or a row) is a deliberate re-freeze, and the
numbers in ``docs/EDMS_TOOL_SELECTION_AUDIT.md`` must be measured again afterwards.
"""

from __future__ import annotations

import json
import re

from pathlib import Path

import pytest

from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file
from palatium_ai.domain.mcp.tool_policy import pinned_tool_names

_REPO = Path(__file__).resolve().parents[2]
_LABELS = _REPO / "tests" / "fixtures" / "edms_selection" / "labels.jsonl"

#: Canonical sha256 of the file content (LF; ``\r\n`` is collapsed before hashing — item 3).
#: The value below is the reviewed one; ``scripts/edms_selection_audit.py`` prints the same.
FROZEN_LABELS_SHA256 = "dad9f9625e8ed08236771ee4544aaaca3cc6ad867c385b8dc2d0205c1a6cb5d7"

_EXPECTED_ROWS = 116
_EXPECTED_DOMAINS = {
    "analytics",
    "attachments",
    "comments",
    "directories",
    "documents",
    "employees",
    "process",
    "tasks",
    "write",
}
_LATIN = re.compile(r"[A-Za-z]{2,}")

#: Rows with no expected tool by design: a product gap (W8.4/W8.8) or a forbidden
#: operation. They are excluded from the recall denominator (109 of 116 rows grade).
_NEGATIVE_ROWS: frozenset[str] = frozenset({"PRC06", "PRC07", "PRC08", "WRT10", "WRT11", "WRT12", "WRT13"})


def _rows() -> list[dict[str, object]]:
    return [json.loads(line) for line in _LABELS.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_labels_hash_is_frozen() -> None:
    measured = sha256_canonical_file(_LABELS)
    assert measured == FROZEN_LABELS_SHA256, (
        "Labelled S0 set changed. Re-measure recall in docs/EDMS_TOOL_SELECTION_AUDIT.md "
        "and re-freeze the hash together with a reviewed diff of the rows."
    )


def test_row_count_and_ids_are_unique() -> None:
    rows = _rows()
    assert len(rows) == _EXPECTED_ROWS
    ids = [str(row["id"]) for row in rows]
    assert len(set(ids)) == _EXPECTED_ROWS
    texts = [str(row["text"]).casefold().strip() for row in rows]
    assert len(set(texts)) == _EXPECTED_ROWS, "duplicate utterances inflate the same ranking twice"


def test_every_row_is_labelled_or_a_documented_negative() -> None:
    """Negative rows (gap / forbidden / wildcard) must be exactly the frozen seven."""
    negatives = {str(row["id"]) for row in _rows() if not row["expect"]}
    assert negatives == _NEGATIVE_ROWS
    for row in _rows():
        assert str(row["text"]).strip(), row["id"]
        if str(row["id"]) in _NEGATIVE_ROWS:
            continue
        expect = row["expect"]
        assert isinstance(expect, list)
        assert expect, f"{row['id']} has no expected tool"
        assert all(isinstance(tool, str) and tool for tool in expect), row["id"]


def test_every_expected_tool_is_pinned() -> None:
    catalog = pinned_tool_names("edms")
    unknown = sorted(
        {tool for row in _rows() for tool in row["expect"]} - catalog  # type: ignore[union-attr]
    )
    assert not unknown, f"labelled tools not pinned on edms: {unknown}"


def test_domain_coverage_matches_the_frozen_split() -> None:
    rows = _rows()
    domains = {str(row["domain"]) for row in rows}
    assert domains == _EXPECTED_DOMAINS
    counts = {domain: sum(1 for row in rows if row["domain"] == domain) for domain in domains}
    assert counts == {
        "analytics": 15,
        "attachments": 8,
        "comments": 4,
        "directories": 11,
        "documents": 33,
        "employees": 13,
        "process": 8,
        "tasks": 11,
        "write": 13,
    }


def test_the_set_stays_bilingual() -> None:
    """A monolingual freeze would hide the EN-tokenised descriptor gap (see audit §1.3)."""
    latin_rows = [row for row in _rows() if _LATIN.search(str(row["text"]))]
    assert len(latin_rows) >= 10, [row["id"] for row in latin_rows]


@pytest.mark.parametrize("domain", sorted(_EXPECTED_DOMAINS))
def test_each_domain_has_enough_rows_to_report_recall(domain: str) -> None:
    assert sum(1 for row in _rows() if row["domain"] == domain) >= 4
