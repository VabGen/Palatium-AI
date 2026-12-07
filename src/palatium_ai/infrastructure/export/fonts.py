# src/palatium_ai/infrastructure/export/fonts.py

"""Поиск Unicode-шрифта для экспортёров (PDF и растровых графиков).

Один источник правды: и PDF (`fpdf2`), и Pillow-графики читают шрифт отсюда.
Ищется сначала файл внутри пакета, затем системные пути; нет шрифта — экспортёр
решает сам (PDF падает на Helvetica с warning, график не рисуется вовсе).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

#: Кандидаты системных шрифтов с кириллицей (Linux-образы, Windows).
_FONT_CANDIDATES: tuple[Path, ...] = (
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
    Path("/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf"),
    Path("C:/Windows/Fonts/arial.ttf"),
    Path("C:/Windows/Fonts/segoeui.ttf"),
)


@lru_cache(maxsize=1)
def unicode_font_path() -> Path | None:
    """Путь к Unicode-шрифту или ``None``, если в окружении его нет."""
    project_font = Path(__file__).resolve().parent / "fonts" / "DejaVuSans.ttf"
    if project_font.is_file():
        return project_font
    for path in _FONT_CANDIDATES:
        if path.is_file():
            return path
    return None
