"""The verbatim-seal decision has exactly one call site in ``formatter`` (I11 / 055).

``FileReferencePolicy.seals_thread_file_body`` answers one question: *is this worker body
the user-facing deliverable?* Three Formatter readers ask it (style hint, fast-path
signals, deterministic emit) and each answer changes what the user sees: a sealed body
must not be brand-restructured, must skip the "close the fence" cleanup, and must not
have its edges trimmed. Two independent calls to the policy are two chances to drift —
one reader passing the shape and another forgetting it (the 055 regression: a mistagged
``verbatim_extraction`` on a ``document_analysis`` turn shipped the raw file).

So the rule is structural: the policy is called **once**, from
``parsing.seals_verbatim_body``, and every reader goes through that adapter. This module
parses the source rather than grepping it, so a call hidden behind an alias or written as
a bare imported name is still found.
"""

from __future__ import annotations

import ast

from pathlib import Path

_FORMATTER = Path(__file__).resolve().parents[2] / "src/palatium_ai/application/agents/formatter"
_POLICY_CALL = "seals_thread_file_body"
_ADAPTER = "seals_verbatim_body"


def _call_sites(path: Path, name: str) -> list[ast.Call]:
    """Every call of ``name`` (as ``obj.name(...)`` or ``name(...)``) in one module."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[ast.Call] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", None)
        if called == name:
            found.append(node)
    return found


def _modules() -> dict[str, Path]:
    return {path.name: path for path in sorted(_FORMATTER.glob("*.py"))}


def test_the_policy_is_called_only_from_the_adapter_module() -> None:
    """No Formatter reader may call the policy itself — one adapter, one decision."""
    callers = {name: sites for name, path in _modules().items() if (sites := _call_sites(path, _POLICY_CALL))}

    assert set(callers) == {"parsing.py"}, f"{_POLICY_CALL} called outside parsing.py: {sorted(callers)}"
    assert len(callers["parsing.py"]) == 1, "the adapter must be the only call site, not one of several"


def test_the_call_sits_inside_the_adapter_function() -> None:
    """It must be ``seals_verbatim_body`` that calls the policy, not any other helper.

    A call moved to a neighbouring function would keep the module-level check above green
    while the named adapter silently stopped asking the question.
    """
    tree = ast.parse((_FORMATTER / "parsing.py").read_text(encoding="utf-8"))

    adapters = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == _ADAPTER]
    assert len(adapters) == 1, "exactly one adapter function is the contract"

    adapter = adapters[0]
    called_in_adapter = [site for site in ast.walk(adapter) if isinstance(site, ast.Call)]
    names = {
        site.func.attr if isinstance(site.func, ast.Attribute) else getattr(site.func, "id", None) for site in called_in_adapter
    }

    assert _POLICY_CALL in names, f"{_ADAPTER} must call {_POLICY_CALL}"


def test_both_deterministic_readers_go_through_the_adapter() -> None:
    """``fast_path`` and ``deterministic`` each call the adapter — neither the policy.

    This is the "single source of truth" half of the rule: the one-call-site check above
    would also pass if *nobody* consulted the seal.
    """
    modules = _modules()

    for reader in ("fast_path.py", "deterministic.py"):
        assert _call_sites(modules[reader], _ADAPTER), f"{reader} must ask {_ADAPTER}"
        assert not _call_sites(modules[reader], _POLICY_CALL), f"{reader} bypasses the adapter"


def test_the_adapter_is_not_inlined_into_the_readers() -> None:
    """The adapter must own the policy's two axes; a reader may not pass them itself."""
    suspicious = [
        name
        for name, path in _modules().items()
        if name != "parsing.py"
        and "context_packet.response_shape" in path.read_text(encoding="utf-8")
        and _POLICY_CALL in path.read_text(encoding="utf-8")
    ]

    assert suspicious == [], f"a reader re-implemented the seal rule: {suspicious}"
