"""The C13 canned-phrase probe must tell an answer from its own documentation.

The 22.11 run counted the C6 guard's own docstring («Я просто не хочу быть навязчивым,
поэтому…») as a canned phrase in `src`, and a documentation sentence in
`profile_slots.py` the same way. A probe that cannot separate prose written into code
from documentation *about* prose reports a defect that is not there — the same
instrument-lies class as a silent `no_data` (I7). These tests pin the shape classifier
on a synthetic file so the real tree never has to contain the phrases.
"""

from __future__ import annotations

import importlib.util
import sys

from pathlib import Path
from types import ModuleType

_SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
_SCRIPT = _SCRIPTS / "audit_dialog.py"

_MODULE_SOURCE = '''"""Module docstring: «не хочу быть навязчивым» is an example, not an answer."""

# comment: «не хочу быть навязчивым» — тоже не шаблон
_PATTERN = r"\\bне хочу быть навязчивым\\b"


def render() -> dict[str, str]:
    """Function docstring: «не хочу быть навязчивым» lives in the docs."""
    return {"ru": "не хочу быть навязчивым"}
'''


def _load() -> ModuleType:
    if str(_SCRIPTS) not in sys.path:
        sys.path.insert(0, str(_SCRIPTS))
    spec = importlib.util.spec_from_file_location("audit_dialog_under_test", _SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


audit = _load()


def _write_fixture(tmp_path: Path) -> Path:
    path = tmp_path / "sample.py"
    path.write_text(_MODULE_SOURCE, encoding="utf-8")
    return path


def test_a_docstring_hit_is_documentation_not_a_canned_answer(tmp_path: Path) -> None:
    path = _write_fixture(tmp_path)

    # Line 1 is the module docstring; line 8 is the function docstring.
    assert audit._line_kind(path, 1, '"""Module docstring"""') == "docstring"
    assert audit._line_kind(path, 8, '    """Function docstring."""') == "docstring"


def test_a_comment_hit_is_never_an_answer(tmp_path: Path) -> None:
    path = _write_fixture(tmp_path)

    assert audit._line_kind(path, 3, "# comment: phrase") == "comment"


def test_a_regex_literal_is_a_detector_pattern(tmp_path: Path) -> None:
    path = _write_fixture(tmp_path)

    assert audit._line_kind(path, 4, '_PATTERN = r"\\bфраза\\b"') == "detector_pattern"


def test_a_locale_entry_is_a_render_table_row(tmp_path: Path) -> None:
    path = _write_fixture(tmp_path)

    assert audit._line_kind(path, 9, '    return {"ru": "фраза"}') == "render_table"


def test_plain_prose_in_code_still_reports_as_code(tmp_path: Path) -> None:
    """The probe must keep its teeth: a real canned answer is still visible."""
    path = _write_fixture(tmp_path)

    assert audit._line_kind(path, 9, 'ANSWER = "фраза целиком"') == "code"


def test_an_unparsable_file_yields_no_docstring_range(tmp_path: Path) -> None:
    path = tmp_path / "broken.py"
    path.write_text("def broken(:\n", encoding="utf-8")

    assert audit._docstring_lines(path) == frozenset()


def _event(name: str, **fields: object) -> object:
    return audit.Event(ts=None, level="info", name=name, fields=dict(fields))


def _log_ctx(events: list[object]) -> object:
    return audit.Ctx(
        events=events,
        raw_lines=[],
        log=audit.Source(key="log", status="ok"),
        window="synthetic-window",
        collected_at="2026-11-23T00:00:00+00:00",
        code={},
    )


def test_a_failure_row_is_named_by_its_event_not_a_second_emitter() -> None:
    """23.11: the C8b table merges resolve / resolve_failed / resolve_ambiguous; label = event."""
    ctx = _log_ctx(
        [
            _event(
                "attachment_reference.resolve", turn_id="t-1", status="resolved", policy_version="v1", reason="single_thread_file"
            ),
            _event(
                "attachment_reference.resolve_ambiguous",
                turn_id="t-1",
                status="ambiguous",
                reason="several_thread_files",
            ),
        ],
    )

    table = audit.table_c8b(ctx)

    assert [str(row["variant"]) for row in table.rows] == ["resolve", "resolve_ambiguous"]


def test_untied_success_rows_are_counted_apart_from_failure_rows() -> None:
    """Only an untied `resolve` row is the pre-fix artifact; a failure row may legitimately lack a turn."""
    ctx = _log_ctx(
        [
            _event("attachment_reference.resolve", status="resolved", policy_version="v1"),
            _event("attachment_reference.resolve_failed", status="thread_has_no_files", reason="thread_has_no_files"),
        ],
    )

    table = audit.table_c8b(ctx)

    assert table.data["untied"] == 2
    assert table.data["untied_resolve"] == 1
