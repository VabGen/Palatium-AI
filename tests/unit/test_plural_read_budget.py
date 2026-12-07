# tests/unit/test_plural_read_budget.py

"""P2: plural MinIO budget uses a shared pool + per-file floor."""

from __future__ import annotations

from palatium_ai.application.agents.researcher.config import READ_ATTACHMENT_OUTPUT_MAX_CHARS
from palatium_ai.application.agents.researcher.mcp_path import _plural_per_file_chars


def test_plural_per_file_floor_beats_naive_divide() -> None:
    naive = READ_ATTACHMENT_OUTPUT_MAX_CHARS // 4
    got = _plural_per_file_chars(4)
    assert got >= 4_000
    assert got > naive


def test_plural_per_file_expand_raises_pool() -> None:
    base = _plural_per_file_chars(2)
    expanded = _plural_per_file_chars(2, expand=True)
    assert expanded >= base
