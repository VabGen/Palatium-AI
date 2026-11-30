"""F9: a well-sized table row may still carry non-text cells; charts must stay JSON (C6, C7).

``_coerce_table`` coerced cells only when a row's *width* was wrong, so a row with the
right number of cells but a number among them survived to schema validation — where the
whole document is rejected after the stream already painted it, and the turn restarts on
the legacy path (040 ``layout_shift_count``).

``_num`` let ``float("nan")``/``float("inf")`` through: neither is a JSON number, so a
chart series could not be serialised at all.
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.layout_coercion import coerce_layout_fields


def _table(rows: list[object], *, columns: list[object] | None = None) -> dict[str, object]:
    return {"type": "table", "columns": columns or ["a", "b"], "rows": rows}


def _chart(values: list[object], *, labels: list[str] | None = None) -> dict[str, object]:
    return {
        "type": "chart",
        "labels": labels or ["one", "two"],
        "series": [{"name": "s", "values": values}],
    }


def test_a_right_width_row_with_a_number_is_coerced_and_counted() -> None:
    """C6: width was fine, the cell type was not — that is still a fix, not a pass."""
    node = _table([["plan", 42]])

    coerced, fixes = coerce_layout_fields(node)

    assert isinstance(coerced, dict)
    assert coerced["rows"] == [["plan", "42"]]
    assert fixes == 1


def test_an_all_text_row_is_left_byte_identical() -> None:
    """No invented churn: a valid row must come back untouched and uncounted."""
    node = _table([["plan", "42"]])

    coerced, fixes = coerce_layout_fields(node)

    assert coerced == node
    assert coerced is node
    assert fixes == 0


def test_a_ragged_row_is_still_padded() -> None:
    """The original behaviour stays: a short row is padded to the declared width."""
    coerced, fixes = coerce_layout_fields(_table([["only"]]))

    assert isinstance(coerced, dict)
    assert coerced["rows"] == [["only", ""]]
    assert fixes == 1


def test_a_nan_or_inf_chart_value_becomes_zero() -> None:
    """C7: ``NaN``/``Infinity`` are not JSON — an undrawable point is 0.0, counted."""
    coerced, fixes = coerce_layout_fields(_chart([1.5, float("nan")]))

    assert isinstance(coerced, dict)
    series = coerced["series"]
    assert isinstance(series, list)
    assert series[0]["values"] == [1.5, 0.0]
    assert fixes == 1


def test_an_infinite_chart_value_becomes_zero() -> None:
    coerced, _fixes = coerce_layout_fields(_chart([float("inf"), 2.0]))

    assert isinstance(coerced, dict)
    assert coerced["series"][0]["values"] == [0.0, 2.0]


def test_a_numeric_string_chart_value_is_coerced() -> None:
    coerced, fixes = coerce_layout_fields(_chart(["3.5", 4]))

    assert isinstance(coerced, dict)
    assert coerced["series"][0]["values"] == [3.5, 4.0]
    assert fixes == 1


def test_a_finite_chart_series_is_left_alone() -> None:
    node = _chart([1.5, 2.5])

    coerced, fixes = coerce_layout_fields(node)

    assert coerced == node
    assert fixes == 0
