"""Живой прогон ``scripts/turn_bundle.py`` на реальном чекпоинте (opt-in).

Run::

    $env:DATABASE_URL = "postgresql+asyncpg://…"
    $env:PALATIUM_BUNDLE_TURN_ID = "<task_id прошедшего хода>"
    uv run pytest tests/live/test_turn_bundle_live.py -m live -q

CI не маркирует ``live``, поэтому Postgres в пайплайне не нужен: контракт бандла
проверяется снапшотом (``tests/contract/test_turn_bundle_contract.py``). Этот тест
сторожит ровно шов, который снапшот проверить не может, — чтение живого чекпоинтера:
каналы ревиваются в те же типы, бандл не падает на реальном состоянии, а отсутствие
``observability`` в live-режиме действительно приходит как ``available: false``.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys

from pathlib import Path
from types import ModuleType

import pytest

pytestmark = [pytest.mark.live]

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "turn_bundle.py"


def _load_bundler() -> ModuleType:
    spec = importlib.util.spec_from_file_location("turn_bundle_live", _SCRIPT)
    assert spec is not None, f"cannot load {_SCRIPT}"
    assert spec.loader is not None, f"cannot load {_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _live_turn_id() -> str:
    turn_id = os.environ.get("PALATIUM_BUNDLE_TURN_ID", "").strip()
    if not turn_id:
        pytest.skip("PALATIUM_BUNDLE_TURN_ID is required (task_id of a completed turn)")
    return turn_id


def test_live_checkpoint_produces_a_json_bundle(tmp_path: Path) -> None:
    bundler = _load_bundler()
    turn_id = _live_turn_id()
    try:
        snapshot = bundler.load_live_snapshot(turn_id)
    except bundler.BundleError as exc:
        # Нет БД/хода — это отсутствие окружения, а не дефект бандла: скип с причиной.
        pytest.skip(f"live checkpoint unavailable: {exc}")

    bundle = bundler.bundle_from_snapshot(snapshot)

    # 040: hop/token-поля пишет лог; в live-бандле их нет — и это должно быть фактом.
    assert bundle["observability"]["available"] is False
    assert bundle["header"]["task_id"] == turn_id
    assert bundle["messages"]["available"] is True

    output = tmp_path / f"{turn_id}.json"
    output.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    reloaded = json.loads(output.read_text(encoding="utf-8"))
    assert reloaded["schema_version"] == bundler.SCHEMA_VERSION
