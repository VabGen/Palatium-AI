# src/palatium_ai/application/agents/evals/hardening/pytest_plugin.py

"""Pytest plugin that turns a live suite into a measured run.

Loaded with ``-p palatium_ai.application.agents.evals.hardening.pytest_plugin``. It does
three things, all before collection so test modules bind the variant under test:

1. swaps the prompt module for the git-ref variant (``PromptOverride``);
2. wraps every LLM port the suite can construct — factory clients and directly built
   ``LiteLLMAdapter`` instances — in ``RecordingLLM``;
3. writes the call log and a witness summary for the runner to read after the process.

The plugin never decides pass/fail: it only makes "which text did the model see, and what
did it cost" measurable.
"""

from __future__ import annotations

import json
import os

from pathlib import Path
from typing import TYPE_CHECKING, Any

from palatium_ai.application.agents.evals.hardening.baseline import RunSpec
from palatium_ai.application.agents.evals.hardening.pricing import CostLedger
from palatium_ai.application.agents.evals.hardening.prompt_source import (
    PromptOverride,
    PromptVariant,
    variant_from_ref,
    variant_from_working_tree,
)
from palatium_ai.application.agents.evals.hardening.recording_llm import PromptWitness, RecordingLLM

if TYPE_CHECKING:
    import pytest

SPEC_ENV = "PALATIUM_EVAL_HARDENING_SPEC"


class _State:
    """Process-global handle for the pieces that must outlive ``pytest_configure``."""

    def __init__(self, spec: RunSpec, override: PromptOverride, witness: PromptWitness, ledger: CostLedger) -> None:
        self.spec = spec
        self.override = override
        self.witness = witness
        self.ledger = ledger
        self.restorers: list[Any] = []
        self.calls = 0


_STATE: _State | None = None


def _patched_factory(
    port: Any,
    spec: RunSpec,
    ledger: CostLedger,
    witness: PromptWitness,
    forced_model: str,
) -> RecordingLLM:
    if isinstance(port, RecordingLLM):
        return port
    return RecordingLLM(
        inner=port,
        ledger=ledger,
        witness=witness,
        overrides=spec.price_overrides(),
        sink=Path(spec.call_log) if spec.call_log else None,
        raw_sink=Path(spec.raw_sink) if spec.raw_sink else None,
        gateway_version=spec.gateway_version or None,
        forced_model=forced_model,
    )


def _model_for_role(spec: RunSpec, provider_name: str | None, *, direct: bool) -> str:
    """Which model id the priced call must carry.

    ``direct`` is the test-built ``LiteLLMAdapter`` (Formatter smoke): its own config
    names the model, so the evaluator prices ``--direct-model`` instead of assuming the
    generator model is what the smoke will call.
    """
    if direct:
        return spec.direct_model or spec.generator_model
    if spec.judge_provider and provider_name == spec.judge_provider:
        return spec.judge_model
    return spec.generator_model


def _install_client_wrappers(state: _State) -> None:
    """Wrap both ways a test can obtain a port; restore the originals on unconfigure."""
    spec = state.spec
    from palatium_ai.infrastructure.llm import (
        factory as factory_module,
        litellm_adapter as adapter_module,
    )

    original_create = factory_module.create_llm_client

    def create_llm_client(settings: Any, provider_name: str | None = None) -> RecordingLLM:
        resolved = provider_name or settings.llm.default_provider
        port = original_create(settings, provider_name)
        return _patched_factory(port, spec, state.ledger, state.witness, _model_for_role(spec, resolved, direct=False))

    original_get_client = factory_module.LLMClientFactory.get_client

    def get_client(self: Any, provider_name: str | None = None) -> RecordingLLM:
        resolved = provider_name or self._settings.llm.default_provider
        port = original_get_client(self, provider_name)
        return _patched_factory(port, spec, state.ledger, state.witness, _model_for_role(spec, resolved, direct=False))

    original_adapter = adapter_module.LiteLLMAdapter

    def build_adapter(config: Any, **kwargs: Any) -> RecordingLLM:
        port = original_adapter(config, **kwargs)
        provider = getattr(config, "provider_name", None)
        return _patched_factory(port, spec, state.ledger, state.witness, _model_for_role(spec, provider, direct=True))

    # The plugin is untyped by design (monkeypatching a factory), so ``setattr`` is the
    # honest way to express it: the names are string keys, not attributes mypy can check.
    setattr(factory_module, "create_llm_client", create_llm_client)  # noqa: B010
    setattr(factory_module.LLMClientFactory, "get_client", get_client)  # noqa: B010
    setattr(adapter_module, "LiteLLMAdapter", build_adapter)  # noqa: B010
    state.restorers = [
        (factory_module, "create_llm_client", original_create),
        (factory_module.LLMClientFactory, "get_client", original_get_client),
        (adapter_module, "LiteLLMAdapter", original_adapter),
    ]


def _load_spec(path: str) -> RunSpec:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    return RunSpec.from_dict(payload)


def _variant_for_spec(spec: RunSpec, repo_root: Path) -> PromptVariant:
    """The text this run must see: the fixed ref, or the tree as it already stands."""
    if spec.prompt_source == "working":
        return variant_from_working_tree(
            relative_path=spec.prompt_path,
            names=spec.prompt_names,
            label="working-tree",
        )
    return variant_from_ref(
        repo_root,
        ref=spec.baseline_ref,
        relative_path=spec.prompt_path,
        names=spec.prompt_names,
        label=spec.baseline_ref,
    )


def _silence_litellm_debug() -> None:
    """Stop LiteLLM from printing request kwargs into this process's stdout.

    ``pytest.log`` is the child's stdout+stderr, and LiteLLM's debug path prints the call
    arguments — a failing live call would write the gateway key into the artifact (050).
    The runner also masks the log at the write point; this keeps the value out of the
    process output in the first place, so no renderer ever holds it. ``setattr`` because
    LiteLLM exposes these as module globals, not as typed attributes.
    """
    try:
        import litellm
    except ImportError:  # pragma: no cover - hard dependency of a live run
        return
    setattr(litellm, "suppress_debug_info", True)  # noqa: B010
    setattr(litellm, "set_verbose", False)  # noqa: B010


def pytest_configure(config: pytest.Config) -> None:
    """Apply the prompt variant and wrap LLM clients before collection starts."""
    global _STATE
    _silence_litellm_debug()
    raw_path = os.environ.get(SPEC_ENV, "").strip()
    if not raw_path:
        return
    spec = _load_spec(raw_path)
    repo_root = spec.repo_root_path()
    variant = _variant_for_spec(spec, repo_root)
    target_module = ".".join(Path(spec.prompt_path).with_suffix("").parts[1:])
    override = PromptOverride(variant, repo_root=repo_root, target_module=target_module)
    override.__enter__()
    override.verify()
    ledger = CostLedger(ceiling_usd=spec.ceiling_usd)
    witness = PromptWitness(
        expected=spec.witness_expected,
        forbidden=spec.witness_forbidden,
        system_expected=spec.system_expected,
        system_forbidden=spec.system_forbidden,
    )
    state = _State(spec=spec, override=override, witness=witness, ledger=ledger)
    _install_client_wrappers(state)
    _STATE = state


def pytest_unconfigure(config: pytest.Config) -> None:
    """Restore modules and write the witness/cost summary the runner reads."""
    global _STATE
    if _STATE is None:
        return
    state = _STATE
    _STATE = None
    for target, name, original in reversed(state.restorers):
        setattr(target, name, original)
    # ``RecordingLLM`` instances share the witness object by reference, so the counters
    # below are the sum of every call in this process.
    summary = {
        "suite_id": state.spec.suite_id,
        "prompt_source": state.spec.prompt_source,
        "prompt_sha256": state.spec.prompt_sha256,
        "gateway_version": state.spec.gateway_version or None,
        "calls": state.witness.calls_with_expected,
        "calls_with_expected": state.witness.calls_with_expected,
        "calls_with_forbidden": state.witness.calls_with_forbidden,
        "expected_present": bool(state.witness.expected),
        "calls_with_system_expected": state.witness.calls_with_system_expected,
        "calls_with_system_forbidden": state.witness.calls_with_system_forbidden,
        "witness_ok": state.witness.calls_with_forbidden == 0
        and state.witness.calls_with_system_forbidden == 0
        and (not state.witness.expected or state.witness.calls_with_expected > 0)
        and (not state.witness.system_expected or state.witness.calls_with_system_expected > 0),
        "spent_usd": state.ledger.spent_usd,
        "call_count": state.ledger.calls,
        "blocked_reason": state.ledger.blocked_reason,
    }
    summary_path = Path(state.spec.summary_path)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    state.override.__exit__(None, None, None)


__all__ = ["SPEC_ENV", "pytest_configure", "pytest_unconfigure"]
