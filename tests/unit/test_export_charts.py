# tests/unit/test_export_charts.py

"""Chart rasterization for export carriers (ADR-0041).

Ключевое свойство: рендер либо рисует **все** данные, либо отказывается
(``None``) — тогда экспортёр печатает текстовый дамп и блок не исчезает.
Поэтому отказы проверяются так же строго, как успешные картинки.
"""

from __future__ import annotations

import io

import pytest

from PIL import Image

from palatium_ai.domain.content import ChartBlock
from palatium_ai.domain.content.content_document import ChartSeries
from palatium_ai.infrastructure.export.charts import (
    CHART_PIXEL_HEIGHT,
    CHART_PIXEL_WIDTH,
    render_chart_png,
)


def _chart(
    kind: str = "bar",
    *,
    labels: tuple[str, ...] = ("2024", "2025"),
    series: tuple[ChartSeries, ...] | None = None,
    title: str | None = "Динамика",
) -> ChartBlock:
    return ChartBlock(
        kind=kind,
        title=title,
        labels=labels,
        series=series or (ChartSeries(name="Выручка", values=(1.0, 2.0)),),
    )


def _image(payload: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(payload))
    image.load()
    return image


@pytest.mark.parametrize("kind", ("bar", "line", "pie"))
def test_each_chart_kind_renders_a_real_png(kind: str) -> None:
    payload = render_chart_png(_chart(kind))

    assert payload is not None
    assert payload.startswith(b"\x89PNG\r\n\x1a\n")
    image = _image(payload)
    assert image.size == (CHART_PIXEL_WIDTH, CHART_PIXEL_HEIGHT)
    assert image.mode == "RGB"


def test_chart_with_cyrillic_title_is_not_a_blank_canvas() -> None:
    """Шрифт без кириллицы дал бы пустые прямоугольники — проверяем непустоту."""
    payload = render_chart_png(_chart(title="Выручка по годам"))

    assert payload is not None
    histogram = _image(payload).convert("L").histogram()
    dark_pixels = sum(histogram[:128])
    assert dark_pixels > 500


def test_wrong_value_count_is_refused_instead_of_truncated() -> None:
    """``labels`` и ``values`` разной длины: рисовать половину — врать."""
    chart = _chart(series=(ChartSeries(name="s", values=(1.0, 2.0, 3.0)),))

    assert render_chart_png(chart) is None


@pytest.mark.parametrize("value", (float("nan"), float("inf"), float("-inf")))
def test_non_finite_values_are_refused(value: float) -> None:
    chart = _chart(series=(ChartSeries(name="s", values=(1.0, value)),))

    assert render_chart_png(chart) is None


def test_pie_with_several_series_is_refused() -> None:
    chart = _chart(
        "pie",
        series=(
            ChartSeries(name="one", values=(1.0, 2.0)),
            ChartSeries(name="two", values=(3.0, 4.0)),
        ),
    )

    assert render_chart_png(chart) is None


def test_pie_with_negative_share_is_refused() -> None:
    chart = _chart("pie", series=(ChartSeries(name="s", values=(5.0, -1.0)),))

    assert render_chart_png(chart) is None


def test_too_many_points_is_refused() -> None:
    labels = tuple(f"p{index}" for index in range(61))
    chart = _chart(labels=labels, series=(ChartSeries(name="s", values=tuple(float(i) for i in range(61))),))

    assert render_chart_png(chart) is None


def test_too_many_series_is_refused() -> None:
    chart = _chart(
        series=tuple(ChartSeries(name=f"s{index}", values=(1.0, 2.0)) for index in range(9)),
    )

    assert render_chart_png(chart) is None


def test_render_is_deterministic() -> None:
    """Одинаковый блок — одинаковые байты: артефакт не «дрожит» между экспортами."""
    chart = _chart("line")

    assert render_chart_png(chart) == render_chart_png(chart)


def test_chart_has_ink_in_title_plot_and_axis_label_bands() -> None:
    """Картинка не пустая: заголовок, область ряда и подписи категорий закрашены."""
    payload = render_chart_png(_chart("line", title="Выручка по годам"))

    assert payload is not None
    image = _image(payload).convert("RGB")
    width, height = image.size
    pixels = image.load()
    assert pixels is not None

    def ink(y0: int, y1: int, x0: int = 0, x1: int | None = None) -> int:
        end = width if x1 is None else x1
        return sum(
            1
            for y in range(y0, y1)
            for x in range(x0, end)
            if sum(pixels[x, y]) < 700  # type: ignore[index]
        )

    assert ink(0, 60) > 200  # заголовок
    assert ink(110, 380) > 500  # сетка + линия
    assert ink(390, height) > 100  # подписи категорий


def test_multi_series_chart_renders_every_series_colour() -> None:
    """Все серии получают свой цвет — иначе две линии слились бы в одну."""
    chart = _chart(
        "bar",
        series=(
            ChartSeries(name="one", values=(1.0, 2.0)),
            ChartSeries(name="two", values=(2.0, 1.0)),
            ChartSeries(name="three", values=(1.5, 1.5)),
        ),
    )
    payload = render_chart_png(chart)

    assert payload is not None
    image = _image(payload).convert("RGB")
    pixels = image.load()
    assert pixels is not None
    buckets = {
        (r // 24, g // 24, b // 24)
        for y in range(image.height)
        for x in range(image.width)
        for r, g, b in (pixels[x, y],)  # type: ignore[misc]
        if max(r, g, b) - min(r, g, b) > 60
    }
    assert len(buckets) >= 3
