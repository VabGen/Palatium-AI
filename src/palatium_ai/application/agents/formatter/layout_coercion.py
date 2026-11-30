# src/palatium_ai/application/agents/formatter/layout_coercion.py

"""Repair layout slips that JSON Schema cannot express (tables / charts).

Cross-field invariants (row width == columns, series length == labels) live outside
the provider's schema. Without a coerce step, a single ragged row rejects the whole
``ContentDocument`` after the stream already painted valid blocks — the Formatter
then restarts on the legacy Markdown path and the UI snaps from one surface to
another (040: ``layout_shift_count``). Pad / truncate here so progressive
``block_delta`` and the final document stay the same contract.
"""

from __future__ import annotations

import math


def coerce_layout_fields(node: object) -> tuple[object, int]:
    """Align table rows and chart series to their declared widths; return ``(node, fixes)``."""
    if isinstance(node, dict):
        block_type = node.get("type")
        if block_type == "table":
            return _coerce_table(node)
        if block_type == "chart":
            return _coerce_chart(node)
        fixed = 0
        cleaned: dict[str, object] = {}
        for key, value in node.items():
            nested, lost = coerce_layout_fields(value)
            cleaned[key] = nested
            fixed += lost
        return cleaned, fixed
    if isinstance(node, list):
        items: list[object] = []
        fixed = 0
        for item in node:
            nested, lost = coerce_layout_fields(item)
            items.append(nested)
            fixed += lost
        return items, fixed
    return node, 0


def _coerce_table(node: dict[str, object]) -> tuple[dict[str, object], int]:
    columns = node.get("columns")
    rows = node.get("rows")
    if not isinstance(columns, list) or not isinstance(rows, list):
        return node, 0
    width = len(columns)
    if width == 0:
        return node, 0
    fixed = 0
    next_rows: list[object] = []
    for row in rows:
        if not isinstance(row, list):
            next_rows.append(row)
            continue
        cells = [_cell_text(cell) for cell in row]
        # A cell type is part of the table contract, not only the row width: a number in
        # a correctly sized row fails schema validation *after* the stream painted it, so
        # the whole document restarts on the legacy path (C6 / F9).
        rewritten = len(cells) != width or any(not isinstance(cell, str) for cell in row)
        if len(cells) < width:
            cells = [*cells, *([""] * (width - len(cells)))]
        elif len(cells) > width:
            cells = cells[:width]
        if not rewritten:
            next_rows.append(row)
            continue
        fixed += 1
        next_rows.append(cells)
    if fixed == 0:
        return node, 0
    return {**node, "rows": next_rows}, fixed


def _coerce_chart(node: dict[str, object]) -> tuple[dict[str, object], int]:
    labels = node.get("labels")
    series = node.get("series")
    if not isinstance(labels, list) or not isinstance(series, list):
        return node, 0
    width = len(labels)
    fixed = 0
    next_series: list[object] = []
    for entry in series:
        if not isinstance(entry, dict):
            next_series.append(entry)
            continue
        values = entry.get("values")
        if not isinstance(values, list):
            next_series.append(entry)
            continue
        nums = [_num(v) for v in values]
        rewritten = len(nums) != width or any(not _is_finite_number(v) for v in values)
        if len(nums) < width:
            aligned = [*nums, *([0.0] * (width - len(nums)))]
        elif len(nums) > width:
            aligned = nums[:width]
        else:
            aligned = nums
        if not rewritten:
            next_series.append(entry)
            continue
        fixed += 1
        next_series.append({**entry, "values": aligned})
    if fixed == 0:
        return node, 0
    return {**node, "series": next_series}, fixed


def _cell_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return str(value)


def _is_finite_number(value: object) -> bool:
    """True when the value already *is* a JSON number the chart can serialise."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return False
    return math.isfinite(float(value))


def _num(value: object) -> float:
    if isinstance(value, bool):
        return float(value)
    if isinstance(value, int | float):
        number = float(value)
    else:
        try:
            number = float(str(value))
        except TypeError, ValueError:
            return 0.0
    # ``NaN``/``Infinity`` are not JSON numbers: a point that cannot be drawn is 0.0 (C7).
    return number if math.isfinite(number) else 0.0


__all__ = ["coerce_layout_fields"]
