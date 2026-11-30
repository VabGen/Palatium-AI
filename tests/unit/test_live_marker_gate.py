# tests/unit/test_live_marker_gate.py

"""Пин гейта живых прогонов: дефолтный `pytest` не ходит в сеть (075, 080).

Маркер `live` в ``pyproject.toml`` обещает «opt-in via PALATIUM_LIVE_EVAL=1», но гейт жил
только в отдельных файлах. `tests/eval/test_vision_live.py` его не имел и в дефолтном
прогоне обращался к локальному шлюзу: код зелёный, прогон красный, и это лечили бы
удалением теста. Здесь проверены обе стороны:

* чистая функция выбора маркера (``-m live`` — выбор, ``-m live_formatter``/``not live`` — нет);
* реальный прогон файла в подпроцессе: без ``PALATIUM_LIVE_EVAL`` он **скипается**, а не падает.
"""

from __future__ import annotations

import os
import subprocess
import sys

from pathlib import Path

import pytest

from tests.conftest import selects_live_marker

REPO_ROOT = Path(__file__).resolve().parents[2]
VISION_LIVE = REPO_ROOT / "tests" / "eval" / "test_vision_live.py"


@pytest.mark.parametrize(
    "markexpr",
    ("live", "slow or live", "live and not llm_live", "live_formatter", "llm_live"),
)
def test_marker_expression_selects_live_suites(markexpr: str) -> None:
    """Явный выбор живых прогонов (включая маркеры семейства со своим гейтом) — это opt-in."""
    assert selects_live_marker(markexpr) is True


@pytest.mark.parametrize(
    "markexpr",
    (
        "",
        "not live",
        "not live and not slow",
        "unit",
        "slow",
    ),
)
def test_marker_expression_does_not_select_live_suites(markexpr: str) -> None:
    """`not live` — отказ; обычные выборки (`unit`, `slow`) живые прогоны не включают."""
    assert selects_live_marker(markexpr) is False


def test_live_test_is_skipped_without_opt_in() -> None:
    """Реальный прогон: без PALATIUM_LIVE_EVAL файл скипается, а не идёт в сеть."""
    env = {key: value for key, value in os.environ.items() if key != "PALATIUM_LIVE_EVAL"}
    completed = subprocess.run(  # noqa: S603 — фиксированный argv, без shell
        [
            sys.executable,
            "-m",
            "pytest",
            str(VISION_LIVE),
            "-q",
            "--no-header",
            "-p",
            "no:cacheprovider",
        ],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    output = completed.stdout + completed.stderr
    assert completed.returncode == 0, output
    assert "1 skipped" in output, output
    assert "PALATIUM_LIVE_EVAL=1" in output, output
