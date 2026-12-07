# tests/unit/test_k0_skill_requests_frozen.py

"""K0 skill-selection request set: 115 asks, split dev/test, frozen by sha256.

Why this file exists. `docs/evals/k0/requests_{dev,test}.json` is the measurement basis for
"which skill does the shipping selector pick for a Russian/EDMS ask". A set edited after a
result is seen stops measuring anything, so the bytes are locked here exactly like the
G-grade (``docs/agent_g_grader.sha256``): changing an item requires updating
``docs/evals/k0/SHA256SUMS`` **and** this test in the same PR, with the reason written down.

What this test does *not* do: it asserts nothing about which skill the scorer picks. Per-line
expectations are the audit's business, not the gate's; the gate only guards the dataset.

Hashes are computed over CRLF-normalised bytes: a Windows checkout converts line endings, and
a hash that flips with `git config core.autocrlf` would fail for the reviewer while passing for
the author.
"""

from __future__ import annotations

import hashlib
import json

from pathlib import Path

K0_DIR = Path(__file__).resolve().parents[2] / "docs" / "evals" / "k0"
DEV_PATH = K0_DIR / "requests_dev.json"
TEST_PATH = K0_DIR / "requests_test.json"
SUMS_PATH = K0_DIR / "SHA256SUMS"

#: Frozen on 2026-12-07 (K0 audit). Regenerate only with a documented reason.
FROZEN = {
    "requests_dev.json": "0c468c620f40490210a8d6df1fa5de9181d119863c4fbd83ce4fadb92a3f5d41",
    "requests_test.json": "96a727da927201fd9340aa8a0459e83c74b5103c0d1549ad89db996ad7ac608a",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def _load(path: Path) -> list[dict[str, object]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["version"] == 1
    items = payload["items"]
    assert isinstance(items, list)
    return items


def test_files_exist_and_parse() -> None:
    assert _load(DEV_PATH), DEV_PATH
    assert _load(TEST_PATH), TEST_PATH


def test_hashes_match_the_frozen_fixture() -> None:
    for name, expected in FROZEN.items():
        actual = _sha256(K0_DIR / name)
        # Constant text on purpose: a formatted message trips the SQL-injection heuristic
        # (S608) on `name`, and a suppression would hide a real finding later.
        message = (
            "K0 fixture changed. Either revert the edit or update docs/evals/k0/SHA256SUMS, "
            "this test and the reason in the same PR (K0 set is a measurement basis)."
        )
        assert actual == expected, message


def test_sums_file_agrees_with_the_fixture() -> None:
    recorded = {}
    for line in SUMS_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        digest, path = line.split(maxsplit=1)
        recorded[path.strip().rsplit("/", 1)[-1]] = digest
    assert recorded == FROZEN


def test_split_is_disjoint_and_large_enough() -> None:
    dev = _load(DEV_PATH)
    test = _load(TEST_PATH)
    dev_ids = {str(item["id"]) for item in dev}
    test_ids = {str(item["id"]) for item in test}
    assert not dev_ids & test_ids, "an id lives in both splits"
    assert len(dev) + len(test) >= 100, "the K0 set is specified as 100+ asks"
    assert len(dev_ids) == len(dev), "duplicate ids in dev"
    assert len(test_ids) == len(test), "duplicate ids in test"


def test_every_item_is_answerable_by_the_declared_shape() -> None:
    """A row is either no-skill-by-design or names at least one skill id."""
    categories = {
        "documents",
        "letters",
        "approval",
        "analysis",
        "code",
        "translation",
        "planning",
        "marketing",
        "none",
    }
    for item in (*_load(DEV_PATH), *_load(TEST_PATH)):
        assert str(item["category"]) in categories, item["id"]
        expected = item["expected"]
        assert isinstance(expected, list)
        if item["expect_no_skill"]:
            assert expected == [], item["id"]
        else:
            assert expected, item["id"]
            assert all(str(name).strip() for name in expected), item["id"]
        assert str(item["text"]).strip(), item["id"]
