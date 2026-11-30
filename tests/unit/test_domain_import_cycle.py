"""Пакеты ``domain.policies`` и ``domain.mcp`` не должны образовывать цикл импорта.

Историческая причина lazy ``__getattr__`` (Slice 5, ADR 0020):
``mcp.models → policies → continuity → agents → mcp.models``. Оси и контракт
классификатора вынесены в ``domain.types``, поэтому оба порядка импорта обязаны
работать в свежем процессе, а ``mcp.models`` не должен тянуть весь пакет политик.
"""

from __future__ import annotations

import subprocess
import sys

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]

_IMPORT_ORDERS: tuple[tuple[str, ...], ...] = (
    ("palatium_ai.domain.policies", "palatium_ai.domain.mcp.models"),
    ("palatium_ai.domain.mcp.models", "palatium_ai.domain.policies"),
)


def _run_fresh(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 — fixed argv: this interpreter, no shell, no input
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def test_both_import_orders_succeed_in_a_fresh_process() -> None:
    """Свежий процесс: политики и mcp.models импортируются в любом порядке."""
    for order in _IMPORT_ORDERS:
        completed = _run_fresh(f"import importlib\nfor name in {order!r}:\n    importlib.import_module(name)\nprint('ok')\n")
        assert completed.returncode == 0, completed.stderr
        assert completed.stdout.strip() == "ok"


def test_mcp_models_does_not_pull_the_policies_package() -> None:
    """``mcp.models`` читает оси из ``domain.types``, а не из пакета политик."""
    completed = _run_fresh(
        "import sys\n"
        "import palatium_ai.domain.mcp.models\n"
        "print('loaded' if 'palatium_ai.domain.policies' in sys.modules else 'clean')\n"
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.strip() == "clean", completed.stderr


def test_policies_package_is_eager() -> None:
    """``policies/__init__.py`` больше не ленивый: все имена из ``__all__`` привязаны."""
    completed = _run_fresh(
        "import palatium_ai.domain.policies as policies\n"
        "missing = [name for name in policies.__all__ if name not in vars(policies)]\n"
        "print(','.join(missing))\n"
        "print('lazy' if '__getattr__' in vars(policies) or '_LAZY' in vars(policies) else 'eager')\n"
    )
    assert completed.returncode == 0, completed.stderr
    missing, lazy_marker = completed.stdout.splitlines()[:2]
    assert missing == ""
    assert lazy_marker == "eager"


def test_policies_types_is_a_reexport_of_the_single_source() -> None:
    """Один источник осей: реэкспорт — те же объекты, а не копии Literal."""
    from palatium_ai.domain.policies import types as policy_types
    from palatium_ai.domain.types import axes

    assert policy_types.TaskKind is axes.TaskKind
    assert policy_types.ExecutionStrategy is axes.ExecutionStrategy
    assert policy_types.AgentRole is axes.AgentRole
