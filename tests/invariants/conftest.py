"""Guard rails for ``tests/invariants`` (I12 / 077).

A silenced invariant is a weakened gate. The ratchet can only be honest while every module
in this directory actually runs, so collection refuses ``skip``/``skipif``/``xfail`` here
instead of trusting review to notice a decorator added "temporarily".
"""

from __future__ import annotations

from pathlib import Path

import pytest

_INVARIANTS_DIR = Path(__file__).resolve().parent
_SILENCERS = ("skip", "skipif", "xfail")


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Fail collection when an invariant test carries a silencing marker."""
    _ = config
    for item in items:
        if Path(str(item.path)).resolve().parent != _INVARIANTS_DIR:
            continue
        for marker in _SILENCERS:
            if item.get_closest_marker(marker) is not None:
                msg = (
                    f"I12: {item.nodeid} carries mark.{marker} — an invariant cannot be skipped or "
                    "xfailed; fix the implementation or leave it red and out of ratchet.json"
                )
                raise pytest.UsageError(msg)
