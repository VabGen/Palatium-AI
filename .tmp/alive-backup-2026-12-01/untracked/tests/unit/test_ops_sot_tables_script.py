# tests/unit/test_ops_sot_tables_script.py

"""Ops SoT script pins memory.entries as the canon table (not memory_items)."""

from __future__ import annotations

import importlib.util

from pathlib import Path

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "check_ops_sot_tables.py"


def _load_module():  # noqa: ANN202
    spec = importlib.util.spec_from_file_location("check_ops_sot_tables", _SCRIPT)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_canonical_sql_names_entries_not_items_as_sot() -> None:
    mod = _load_module()
    sql = mod._SOT_COUNTS_SQL
    assert "memory.entries" in sql
    assert "palatium_ai.memory_items" in sql  # listed as legacy counter only
    assert "knowledge.documents" in sql
    assert "palatium_ai.message_feedback" in sql
    doc = mod.__doc__ or ""
    assert "memory.entries" in doc
    assert "memory_items" in doc


def test_sql_flag_prints_query_and_exits_zero(capsys) -> None:  # noqa: ANN001
    import sys

    mod = _load_module()
    old = sys.argv[:]
    try:
        sys.argv = ["check_ops_sot_tables.py", "--sql"]
        assert mod.main() == 0
    finally:
        sys.argv = old
    out = capsys.readouterr().out
    assert "FROM memory.entries" in out
