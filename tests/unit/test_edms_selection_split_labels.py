# tests/unit/test_edms_selection_split_labels.py

"""Freeze for the S0 labelled set split: ``labels_dev.jsonl`` / ``labels_test.jsonl``.

Why: tuning any retrieval idea (lexicon, embeddings, classifier) against all 116 rows and
then reporting recall on the same rows is self-deception. The split below is the reviewed
one — dev tunes, test reports. Both halves are frozen by sha256, and the split itself is
*reproducible*: the rule lives in :func:`_split_ids` and is checked against the files, so
a reviewer can regenerate it from ``labels.jsonl`` without trusting a binary blob.

The original ``labels.jsonl`` is not edited: its frozen hash in
``tests/unit/test_edms_selection_labels.py`` keeps standing.
"""

from __future__ import annotations

import json

from collections import defaultdict
from pathlib import Path

from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file

_REPO = Path(__file__).resolve().parents[2]
_FIXTURES = _REPO / "tests" / "fixtures" / "edms_selection"
_LABELS = _FIXTURES / "labels.jsonl"
_DEV = _FIXTURES / "labels_dev.jsonl"
_TEST = _FIXTURES / "labels_test.jsonl"

#: Canonical sha256 (``\r\n`` collapsed before hashing — item 3), same value as the sibling.
FROZEN_LABELS_SHA256 = "dad9f9625e8ed08236771ee4544aaaca3cc6ad867c385b8dc2d0205c1a6cb5d7"
#: canonical sha256 of ``labels_dev.jsonl`` (74 rows, tuning half).
FROZEN_DEV_SHA256 = "412129079c80f4a310b8317d74c4eb7e0cc81c6e987a94d835c593e61de5339f"
#: canonical sha256 of ``labels_test.jsonl`` (42 rows, reported half).
FROZEN_TEST_SHA256 = "af09c4ba67504f2f3c22695dcbc9ffa34b180ff16797a368400a52f85dc18250"

_EXPECTED_DEV_ROWS = 74
_EXPECTED_TEST_ROWS = 42
_EXPECTED_GRADED_DEV = 70
_EXPECTED_GRADED_TEST = 39
_EXPECTED_NEGATIVES_DEV = 4
_EXPECTED_NEGATIVES_TEST = 3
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


def _rows(path: Path) -> list[dict[str, object]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _split_ids() -> tuple[set[str], set[str]]:
    """The documented rule: per domain, sorted by id, every third row goes to test.

    Deterministic on purpose — no RNG, no date, no dependency on file order. If this
    function and the frozen files disagree, one of them was edited.
    """
    by_domain: dict[str, list[str]] = defaultdict(list)
    for row in _rows(_LABELS):
        by_domain[str(row["domain"])].append(str(row["id"]))
    dev: set[str] = set()
    test: set[str] = set()
    for domain in sorted(by_domain):
        for position, row_id in enumerate(sorted(by_domain[domain])):
            (test if position % 3 == 0 else dev).add(row_id)
    return dev, test


def test_original_labels_hash_is_still_the_frozen_one() -> None:
    measured = sha256_canonical_file(_LABELS)
    assert measured == FROZEN_LABELS_SHA256, (
        "labels.jsonl changed. The split was cut from the frozen set; re-cut it and re-freeze both halves with a reviewed diff."
    )


def test_halves_hash_match_the_frozen_values() -> None:
    assert sha256_canonical_file(_DEV) == FROZEN_DEV_SHA256, (
        "labels_dev.jsonl changed. Dev is the tuning half — an edit invalidates every number tuned on it."
    )
    assert sha256_canonical_file(_TEST) == FROZEN_TEST_SHA256, (
        "labels_test.jsonl changed. Test is the reported half — an edit makes the reported recall meaningless."
    )


def test_halves_are_disjoint_and_cover_the_parent_exactly() -> None:
    parent = {str(row["id"]) for row in _rows(_LABELS)}
    dev = {str(row["id"]) for row in _rows(_DEV)}
    test = {str(row["id"]) for row in _rows(_TEST)}
    assert not (dev & test), f"rows in both halves: {sorted(dev & test)}"
    assert dev | test == parent, "split rows are not exactly the parent set"


def test_split_matches_the_documented_rule() -> None:
    """The files must equal the rule's output: a hash alone hides *how* the cut was made."""
    rule_dev, rule_test = _split_ids()
    assert {str(row["id"]) for row in _rows(_DEV)} == rule_dev
    assert {str(row["id"]) for row in _rows(_TEST)} == rule_test


def test_row_counts_and_graded_denominators() -> None:
    dev = _rows(_DEV)
    test = _rows(_TEST)
    assert len(dev) == _EXPECTED_DEV_ROWS
    assert len(test) == _EXPECTED_TEST_ROWS
    assert sum(1 for row in dev if row["expect"]) == _EXPECTED_GRADED_DEV
    assert sum(1 for row in test if row["expect"]) == _EXPECTED_GRADED_TEST
    assert sum(1 for row in dev if not row["expect"]) == _EXPECTED_NEGATIVES_DEV
    assert sum(1 for row in test if not row["expect"]) == _EXPECTED_NEGATIVES_TEST
    # 70 + 39 + 4 + 3 = 116 — the parent stays reproducible from the halves' arithmetic.
    assert len(dev) + len(test) == 116


def test_both_halves_keep_every_domain_and_no_duplicate_utterance() -> None:
    dev = _rows(_DEV)
    test = _rows(_TEST)
    for name, rows in (("dev", dev), ("test", test)):
        assert {str(row["domain"]) for row in rows} == _EXPECTED_DOMAINS, name
        graded_domains = {str(row["domain"]) for row in rows if row["expect"]}
        assert graded_domains == _EXPECTED_DOMAINS, f"{name} lost a graded domain"
    dev_texts = {str(row["text"]).casefold().strip() for row in dev}
    test_texts = {str(row["text"]).casefold().strip() for row in test}
    assert not (dev_texts & test_texts), "the same utterance on both sides leaks dev into test"


def test_rows_keep_the_parent_shape() -> None:
    parent_keys = set(_rows(_LABELS)[0])
    for name, rows in (("dev", _rows(_DEV)), ("test", _rows(_TEST))):
        for row in rows:
            assert set(row) == parent_keys, f"{name}:{row['id']} keys drifted"
            assert isinstance(row["expect"], list), f"{name}:{row['id']}"
