# src/palatium_ai/infrastructure/export/charts.py

"""Растровый рендер ``ChartBlock`` в PNG для PDF/DOCX/XLSX-артефактов.

Домен хранит график как **данные** (``labels`` + ``series``), а не картинку.
Здесь те же данные превращаются в изображение для носителей, которые график
нарисовать не умеют.

Главное правило — не соврать:

* ``render_chart_png`` возвращает ``None``, если график нельзя нарисовать без
  потери данных (слишком много точек/серий, разные длины ``labels`` и ``values``,
  нечисловые значения, круговой график по нескольким сериям, нет Unicode-шрифта).
  Экспортёр в этом случае печатает прежний текстовый дамп — блок не исчезает;
* подписи серий в легенде укорачиваются только визуально; числа осей и подписи
  значений рисуются как есть, без округлений «для красоты».

Зависимостей сверх ядра нет: Pillow уже входит в обязательные зависимости
(ADR-0039), matplotlib не вводится.
"""

from __future__ import annotations

import math

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from typing import Final

from PIL import Image, ImageDraw, ImageFont

from palatium_ai.domain.content import ChartBlock
from palatium_ai.infrastructure.export.fonts import unicode_font_path

#: Логический размер картинки в пикселях (PDF/DOCX/XLSX масштабируют сами).
CHART_PIXEL_WIDTH: Final = 800
CHART_PIXEL_HEIGHT: Final = 500

#: Рисуем в 2× и уменьшаем — так линии и текст получают сглаживание.
_SUPERSAMPLE: Final = 2

#: Больше точек/серий/секторов — нечитаемо в печати, уходим в текстовый дамп.
_MAX_POINTS: Final = 60
_MAX_SERIES: Final = 8
_MAX_PIE_SLICES: Final = 10

_INK: Final = (31, 41, 55)
_MUTED: Final = (110, 118, 129)
_GRID: Final = (226, 232, 240)
_SERIES_COLORS: Final = (
    (37, 99, 235),
    (15, 118, 110),
    (180, 83, 9),
    (124, 58, 237),
    (190, 18, 60),
    (71, 85, 105),
    (8, 145, 178),
    (101, 163, 13),
)


def render_chart_png(block: ChartBlock) -> bytes | None:
    """PNG-байты графика или ``None``, если честная картинка невозможна."""
    if not _is_faithful(block):
        return None
    font_file = unicode_font_path()
    if font_file is None:
        return None
    canvas = Image.new("RGB", (_px(CHART_PIXEL_WIDTH), _px(CHART_PIXEL_HEIGHT)), (255, 255, 255))
    draw = ImageDraw.Draw(canvas)
    fonts = _Fonts(font_file, _SUPERSAMPLE)
    if block.kind == "pie":
        _draw_pie(draw, block, fonts)
    else:
        _draw_axes(canvas, draw, block, fonts)
    canvas = canvas.resize((CHART_PIXEL_WIDTH, CHART_PIXEL_HEIGHT), Image.Resampling.LANCZOS)
    buffer = BytesIO()
    canvas.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def _is_faithful(block: ChartBlock) -> bool:
    """Проверка «нарисовать можно без вранья» — до любой работы с картинкой."""
    if not block.labels or not block.series:
        return False
    if len(block.labels) > _MAX_POINTS or len(block.series) > _MAX_SERIES:
        return False
    for item in block.series:
        if len(item.values) != len(block.labels):
            return False
        if not all(math.isfinite(value) for value in item.values):
            return False
    if block.kind == "pie":
        values = block.series[0].values
        if len(block.series) != 1 or len(block.labels) > _MAX_PIE_SLICES:
            return False
        if any(value < 0 for value in values) or math.fsum(values) <= 0:
            return False
    return True


class _Fonts:
    """Набор размеров шрифта (в пикселях холста, т.е. уже с oversampling)."""

    def __init__(self, path: Path, scale: int) -> None:
        self.title = ImageFont.truetype(str(path), 26 * scale)
        self.label = ImageFont.truetype(str(path), 15 * scale)
        self.tick = ImageFont.truetype(str(path), 14 * scale)
        self.legend = ImageFont.truetype(str(path), 15 * scale)
        self.value = ImageFont.truetype(str(path), 13 * scale)


@dataclass(frozen=True)
class _Geometry:
    """Прямоугольник графика и шкала значений — одна правда для осей и серий."""

    left: int
    top: int
    plot_width: float
    plot_height: float
    category_width: float
    rotate_labels: bool
    low: float
    span: float

    def y_of(self, value: float) -> float:
        return self.top + self.plot_height - (value - self.low) / self.span * self.plot_height

    def center_of(self, index: int) -> float:
        return self.left + index * self.category_width + self.category_width / 2


def _px(value: float) -> int:
    return round(value * _SUPERSAMPLE)


def _fmt_number(value: float) -> str:
    """Число для оси/подписи: без «умных» округлений, пробел как разделитель тысяч."""
    if float(value).is_integer() and abs(value) < 1e15:
        text = f"{int(value):,}"
    else:
        text = f"{value:,.2f}".rstrip("0").rstrip(".")
    return text.replace(",", " ")


def _clip_text(
    text: str,
    font: ImageFont.FreeTypeFont,
    max_width: float,
    draw: ImageDraw.ImageDraw,
) -> str:
    """Обрезка подписи с многоточием ровно по доступной ширине."""
    if draw.textlength(text, font=font) <= max_width:
        return text
    shortened = text
    while shortened and draw.textlength(f"{shortened}…", font=font) > max_width:
        shortened = shortened[:-1]
    return f"{shortened}…" if shortened else "…"


def _draw_title(draw: ImageDraw.ImageDraw, block: ChartBlock, fonts: _Fonts) -> int:
    """Заголовок; возвращает нижнюю границу занятой полосы (в px холста)."""
    if not block.title:
        return _px(20)
    title = _clip_text(block.title, fonts.title, _px(CHART_PIXEL_WIDTH - 48), draw)
    draw.text((_px(24), _px(18)), title, font=fonts.title, fill=_INK)
    return _px(18) + round(fonts.title.size * 1.6)


def _draw_legend(draw: ImageDraw.ImageDraw, block: ChartBlock, fonts: _Fonts, *, top: int) -> None:
    """Строка легенды по правому краю: цветной квадрат + имя серии."""
    x = _px(CHART_PIXEL_WIDTH - 24)
    swatch = _px(11)
    for index in reversed(range(len(block.series))):
        available = max(0.0, (x - _px(16)) * 0.45)
        label = _clip_text(block.series[index].name, fonts.legend, available, draw)
        x -= round(draw.textlength(label, font=fonts.legend))
        draw.text((x, top), label, font=fonts.legend, fill=_MUTED)
        x -= swatch + _px(6)
        draw.rectangle(
            [x, top + _px(3), x + swatch, top + _px(3) + swatch],
            fill=_SERIES_COLORS[index % len(_SERIES_COLORS)],
        )
        x -= _px(18)


def _geometry(draw: ImageDraw.ImageDraw, block: ChartBlock, fonts: _Fonts) -> _Geometry | None:
    """Компоновка: поля, поворот подписей категорий, шкала значений."""
    top = _px(84) + (_px(26) if block.title else 0)
    left = _px(92)
    right_pad = _px(36)
    plot_width = _px(CHART_PIXEL_WIDTH) - left - right_pad
    category_width = plot_width / len(block.labels)
    widths = [draw.textlength(label, font=fonts.label) for label in block.labels]
    rotate = max(widths) > category_width * 0.95
    label_band = _px(min(110.0, 26.0 + max(widths) / _SUPERSAMPLE * 0.62)) if rotate else _px(26)
    plot_height = _px(CHART_PIXEL_HEIGHT) - top - label_band - _px(30)
    if plot_height <= _px(40):  # вырожденный холст: честнее текстовый дамп
        return None
    values = [value for item in block.series for value in item.values]
    low = min(0.0, min(values))
    high = max(0.0, max(values))
    if math.isclose(low, high):
        high = low + 1.0
    high += (high - low) * 0.08  # место под подписи значений
    return _Geometry(
        left=left,
        top=top,
        plot_width=plot_width,
        plot_height=plot_height,
        category_width=category_width,
        rotate_labels=rotate,
        low=low,
        span=high - low,
    )


def _draw_axes(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    block: ChartBlock,
    fonts: _Fonts,
) -> None:
    """График с осями: сетка, серии нужного типа, подписи категорий."""
    title_bottom = _draw_title(draw, block, fonts)
    _draw_legend(draw, block, fonts, top=title_bottom if block.title else _px(22))
    geometry = _geometry(draw, block, fonts)
    if geometry is None:
        return
    _draw_grid(draw, geometry, fonts)
    colors = [_SERIES_COLORS[index % len(_SERIES_COLORS)] for index in range(len(block.series))]
    if block.kind == "bar":
        _draw_bars(draw, block, geometry, fonts, colors)
    else:
        _draw_lines(draw, block, geometry, fonts, colors)
    _draw_category_labels(canvas, draw, block, geometry, fonts)


def _draw_grid(draw: ImageDraw.ImageDraw, geometry: _Geometry, fonts: _Fonts) -> None:
    """Горизонтальная сетка с подписями значений; нулевая линия жирнее при отрицательных."""
    ticks = 4
    for step in range(ticks + 1):
        value = geometry.low + geometry.span * step / ticks
        y = geometry.y_of(value)
        draw.line(
            [(geometry.left, y), (geometry.left + geometry.plot_width, y)],
            fill=_GRID,
            width=max(1, _SUPERSAMPLE),
        )
        draw.text((_px(10), y - _px(9)), _fmt_number(value), font=fonts.tick, fill=_MUTED)
    if geometry.low < 0:
        zero_y = geometry.y_of(0.0)
        draw.line(
            [(geometry.left, zero_y), (geometry.left + geometry.plot_width, zero_y)],
            fill=_MUTED,
            width=max(1, _SUPERSAMPLE),
        )


def _draw_bars(
    draw: ImageDraw.ImageDraw,
    block: ChartBlock,
    geometry: _Geometry,
    fonts: _Fonts,
    colors: list[tuple[int, int, int]],
) -> None:
    """Сгруппированные столбцы: одна ширина на категорию, внутри — по сериям."""
    bar_area = geometry.category_width * 0.72
    bar_width = bar_area / len(block.series)
    show_values = len(block.labels) * len(block.series) <= 24
    for index in range(len(block.labels)):
        group_x = geometry.left + index * geometry.category_width + (geometry.category_width - bar_area) / 2
        for series_index, series in enumerate(block.series):
            value = series.values[index]
            x0 = group_x + series_index * bar_width
            y0 = geometry.y_of(max(value, 0.0))
            y1 = geometry.y_of(min(value, 0.0))
            draw.rectangle([x0 + _SUPERSAMPLE, y0, x0 + bar_width - _SUPERSAMPLE, y1], fill=colors[series_index])
            if show_values:
                text = _fmt_number(value)
                width = draw.textlength(text, font=fonts.value)
                if width <= bar_width * 1.8:
                    draw.text((x0 + bar_width / 2 - width / 2, y0 - _px(16)), text, font=fonts.value, fill=_INK)


def _draw_lines(
    draw: ImageDraw.ImageDraw,
    block: ChartBlock,
    geometry: _Geometry,
    fonts: _Fonts,
    colors: list[tuple[int, int, int]],
) -> None:
    """Ломаные по сериям с маркерами и подписями значений."""
    show_values = len(block.labels) * len(block.series) <= 24
    for series_index, series in enumerate(block.series):
        coordinates = [(geometry.center_of(index), geometry.y_of(value)) for index, value in enumerate(series.values)]
        if len(coordinates) > 1:
            draw.line(coordinates, fill=colors[series_index], width=max(2, _SUPERSAMPLE * 2), joint="curve")
        for (x, y), value in zip(coordinates, series.values, strict=True):
            radius = _px(4)
            draw.ellipse([x - radius, y - radius, x + radius, y + radius], fill=colors[series_index])
            if show_values:
                text = _fmt_number(value)
                width = draw.textlength(text, font=fonts.value)
                draw.text((x - width / 2, y - _px(18)), text, font=fonts.value, fill=_INK)


def _draw_category_labels(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    block: ChartBlock,
    geometry: _Geometry,
    fonts: _Fonts,
) -> None:
    """Подписи категорий под осью: прямо или под углом, если не помещаются."""
    label_y = geometry.top + geometry.plot_height + _px(8)
    for index, label in enumerate(block.labels):
        center = geometry.center_of(index)
        if geometry.rotate_labels:
            _draw_rotated_label(canvas, label, fonts.label, (center, label_y))
            continue
        text = _clip_text(label, fonts.label, geometry.category_width * 0.98, draw)
        width = draw.textlength(text, font=fonts.label)
        draw.text((center - width / 2, label_y), text, font=fonts.label, fill=_INK)


def _draw_rotated_label(
    canvas: Image.Image,
    text: str,
    font: ImageFont.FreeTypeFont,
    anchor: tuple[float, float],
) -> None:
    """Подпись оси под углом -40° (длинные категории не наезжают друг на друга)."""
    scratch = ImageDraw.Draw(Image.new("RGBA", (1, 1)))
    bbox = scratch.textbbox((0, 0), text, font=font)
    layer = Image.new("RGBA", (int(bbox[2] - bbox[0]) + _px(6), int(bbox[3] - bbox[1]) + _px(6)), (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((_px(3) - bbox[0], _px(3) - bbox[1]), text, font=font, fill=_INK)
    rotated = layer.rotate(40, expand=True, resample=Image.Resampling.BICUBIC)
    canvas.paste(rotated, (round(anchor[0] - rotated.width / 2), round(anchor[1])), rotated)


def _draw_pie(draw: ImageDraw.ImageDraw, block: ChartBlock, fonts: _Fonts) -> None:
    """Круговой график: доли одной серии + легенда со значениями и процентами."""
    _draw_title(draw, block, fonts)
    series = block.series[0]
    total = math.fsum(series.values)
    height = _px(CHART_PIXEL_HEIGHT)
    radius = min(round(height * 0.33), _px(210))
    center = (_px(300), round(height * 0.56))
    box = [center[0] - radius, center[1] - radius, center[0] + radius, center[1] + radius]

    start = -90.0
    for index, value in enumerate(series.values):
        extent = 360.0 * value / total
        draw.pieslice(
            box,
            start=start,
            end=start + extent,
            fill=_SERIES_COLORS[index % len(_SERIES_COLORS)],
            outline=(255, 255, 255),
            width=max(1, _SUPERSAMPLE),
        )
        start += extent

    legend_x = center[0] + radius + _px(36)
    legend_y = center[1] - _px(26) * len(block.labels) // 2
    swatch = _px(12)
    for index, label in enumerate(block.labels):
        share = 100.0 * series.values[index] / total
        short = _clip_text(label, fonts.legend, _px(200), draw)
        text = f"{short} — {_fmt_number(series.values[index])} ({share:.1f}%)"
        y = legend_y + index * _px(26)
        draw.rectangle(
            [legend_x, y + _px(3), legend_x + swatch, y + _px(3) + swatch],
            fill=_SERIES_COLORS[index % len(_SERIES_COLORS)],
        )
        draw.text((legend_x + swatch + _px(8), y), text, font=fonts.legend, fill=_INK)
