# tests/unit/test_voice_liveness_skip_narrowing.py

"""Only "the provider cannot be resolved" may skip a live eval (075).

``test_voice_liveness.py`` used ``pytest.skip(str(exc))``. Even though the ``except`` was
already ``ValueError``, the skip text was opaque: a reader could not tell an opt-in skip from
a swallowed configuration bug, and the skip gate could not classify it. Two changes are
pinned here:

* the reason now carries ``[provider-unresolvable]``, a code in the eval baseline;
* a non-``ValueError`` from provider resolution is **not** converted into a skip — it
  propagates and fails the run. Otherwise a ``KeyError``/``AttributeError`` in configuration
  handling would turn the whole live eval green, which is the exact 075 failure mode.
"""

from __future__ import annotations

from typing import NoReturn

import pytest

from tests.eval import test_voice_liveness


def _raising(error: BaseException) -> NoReturn:
    raise error


def test_an_unresolvable_provider_skips_with_the_closed_tag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        test_voice_liveness,
        "resolve_judge_provider",
        lambda: _raising(ValueError("PALATIUM_EVAL_JUDGE_PROVIDER names no known provider")),
    )

    with pytest.raises(pytest.skip.Exception, match=r"^\[provider-unresolvable\]"):
        test_voice_liveness._require_independent_providers()


def test_an_arbitrary_exception_fails_instead_of_skipping(monkeypatch: pytest.MonkeyPatch) -> None:
    """The repro the user asked for: a non-``ValueError`` must not become a green skip."""
    monkeypatch.setattr(
        test_voice_liveness,
        "resolve_judge_provider",
        lambda: _raising(KeyError("judge")),
    )

    with pytest.raises(KeyError, match="judge"):
        test_voice_liveness._require_independent_providers()
