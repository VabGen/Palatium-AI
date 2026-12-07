"""Runner-only experiments: quarantine stays, and a retired substitution stays inert.

Three properties are pinned here:

* the *guard* — a product process that imports the module still cannot install either
  experiment (same quarantine as fault injection: an env var that exists in no template);
* ``prior-said`` is retired as a no-op: the product now shows a spoken turn its own last
  answer, so an old command line cannot re-install the overlay on the fixed path;
* the prompt ablation really removes the 2026-11-26 social additions and nothing else.
  Without this a "before" number could be measuring an experiment that never ran.
"""

from __future__ import annotations

import ast
import asyncio
import importlib.util
import sys

from datetime import UTC, datetime
from types import ModuleType, SimpleNamespace
from uuid import uuid4

import pytest

from pydantic import SecretStr

from palatium_ai.application.agents.formatter import parsing, prompts
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from tests.support.invariants import REPO_ROOT

_SCRIPT = REPO_ROOT / "scripts" / "scenario_experiments.py"
_RUNNER = REPO_ROOT / "scripts" / "run_scenarios.py"


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("scenario_experiments", _SCRIPT)
    assert spec is not None, f"cannot load {_SCRIPT}"
    assert spec.loader is not None, f"cannot load {_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


experiments = _load()


def _load_sibling(name: str) -> ModuleType:
    """Load another ``scripts/`` module by path (the directory is not a package)."""
    path = REPO_ROOT / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"palatium_scripts_{name}", path)
    assert spec is not None, f"cannot load {path}"
    assert spec.loader is not None, f"cannot load {path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _window(*, assistant: str | None = "Привет!") -> DialogTurnWindow:
    turns = [
        DialogTurn(id=uuid4(), thread_id="th1", role="user", content="привет", seq=0, created_at=datetime.now(UTC)),
    ]
    if assistant is not None:
        turns.append(
            DialogTurn(id=uuid4(), thread_id="th1", role="assistant", content=assistant, seq=1, created_at=datetime.now(UTC)),
        )
    return DialogTurnWindow(thread_id="th1", turns=tuple(turns))


def _packet() -> ContextPacket:
    return ContextPacket(
        task_id="t1",
        user_text="как настроение?",
        task_kind="social_conversation",
        route="formatter",
        route_plan="answer",
        requires_mcp=False,
        candidate_capabilities=(),
        execution_plan=ToolExecutionPlan(strategy="format_only", requires_tool_call=False, rationale="social"),
        context_summary="social",
    )


def _task(window: DialogTurnWindow) -> FormatterInput:
    # No worker draft: exactly what a spoken turn looks like at the writer.
    return FormatterInput(task_id="t1", context_packet=_packet(), dialog_window=window)


def test_the_guard_refuses_an_unmarked_process(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(experiments.EXPERIMENTS_ENV, raising=False)
    with pytest.raises(experiments.ExperimentRefusedError):
        experiments.install_prior_said()
    with pytest.raises(experiments.ExperimentRefusedError):
        experiments.install_prompt_ablation()
    with pytest.raises(experiments.ExperimentRefusedError):
        experiments.install_cache_bypass()
    with pytest.raises(experiments.ExperimentRefusedError):
        experiments.install_worker_confidence(categories={"capability"})


def test_the_judged_turn_probe_refuses_a_scope_it_has_not_characterised(monkeypatch: pytest.MonkeyPatch) -> None:
    """Only capability turns: a document turn's gate carries its own grounded confidence."""
    monkeypatch.setenv(experiments.EXPERIMENTS_ENV, "1")
    for scope in (frozenset(), frozenset({"social"}), frozenset({"capability", "documents"})):
        with pytest.raises(experiments.ExperimentRefusedError):
            experiments.install_worker_confidence(0.6, allow=True, categories=scope)


def test_the_judged_turn_probe_refuses_a_value_that_never_reaches_the_judge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A capture that claims to be judged but stayed on the passthrough is a silent zero.

    The gate is the shipped ``CRITIC_CONFIG.confidence_threshold`` (0.7), not a copy in this
    script: at 0.7 and above the Critic passes through, so a «judged» p95 taken there would
    be the 8 ms passthrough reported as the cost of the judge.
    """
    from palatium_ai.application.agents.critic.config import CRITIC_CONFIG

    monkeypatch.setenv(experiments.EXPERIMENTS_ENV, "1")
    threshold = float(CRITIC_CONFIG.confidence_threshold)
    for value in (threshold, threshold + 0.1, 1.0, -0.1):
        with pytest.raises(experiments.ExperimentRefusedError):
            experiments.install_worker_confidence(value, allow=True, categories={"capability"})


def test_the_judged_turn_probe_moves_the_graph_confidence_and_keeps_no_worker_as_no_worker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The probe rewrites a *measured* confidence only — «no draft» keeps meaning no draft."""
    from palatium_ai.application.orchestration import selectors

    monkeypatch.setenv(experiments.EXPERIMENTS_ENV, "1")
    original = selectors.resolved_worker_confidence
    try:
        experiments.install_worker_confidence(0.6, allow=True, categories={"capability"})
        experiments.install_worker_confidence(0.6, allow=True, categories={"capability"})  # idempotent

        confident = {"execution": SimpleNamespace(confidence=0.95)}
        assert selectors.resolved_worker_confidence(confident) == 0.6, (
            "a confident worker must be read as below the gate, otherwise the Critic passes through"
        )
        assert selectors.resolved_worker_confidence({"execution": None}) is None, (
            "«no worker» must stay «no worker»: None is not a confidence to rewrite"
        )
    finally:
        selectors.resolved_worker_confidence = original


def test_the_judged_capture_declares_itself_in_the_run_meta() -> None:
    """A forced judge must be visible in the artifact, like the cache bypass is (D10-ка).

    The p95 of a forced judge is a deliberate measurement of the expensive route; without a
    marker next to the numbers a later reader would take it for the natural distribution.
    Read with ``ast`` rather than by importing the runner: the script needs ``scripts/`` on
    ``sys.path`` and executes its module level on import.
    """
    tree = ast.parse(_RUNNER.read_text(encoding="utf-8"))
    definitions = [node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name == "_write_run_meta"]
    assert definitions, "run_scenarios.py must define _write_run_meta"
    assert "judged_turn" in {argument.arg for argument in definitions[0].args.kwonlyargs}, (
        "run_meta.json must carry the judged-turn marker, not only the experiment name"
    )
    calls = [
        node for node in ast.walk(tree) if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_write_run_meta"
    ]
    assert calls, "the metadata writer must be called"
    passed = [keyword.arg for keyword in calls[0].keywords]
    assert "judged_turn" in passed, "the metadata writer must receive the marker; a declared parameter nobody passes is dead"
    assert str(_RUNNER.read_text(encoding="utf-8")).count("JUDGED_TURN_MARKER") >= 1
    assert str(_SCRIPT.read_text(encoding="utf-8")).count("JUDGED_TURN_MARKER =") == 1, (
        "the marker must be defined once in scenario_experiments.py"
    )


def test_the_cache_bypass_reaches_the_request_body(monkeypatch: pytest.MonkeyPatch) -> None:
    """The gateway caches in Redis; a latency run without this flag measures the cache.

    Live 2026-11-26 (D10): 40 identical capability first turns gave ``intent_classifier``
    p50 = 29 ms, against 1220 ms cache-free. The overlay must put the flag on the *wire*
    request, not only in its own bookkeeping.
    """
    from palatium_ai.core.config.llm import GatewayLLMConfig
    from palatium_ai.domain.llm.models import ChatMessage
    from palatium_ai.infrastructure.llm.litellm_adapter import LiteLLMAdapter

    captured: dict[str, object] = {}

    async def _fake_acompletion(**params: object) -> object:
        captured.update(params)
        return SimpleNamespace(choices=[], model="tier-small", usage=None)

    monkeypatch.setenv(experiments.EXPERIMENTS_ENV, "1")
    monkeypatch.setattr("palatium_ai.infrastructure.llm.litellm_adapter.acompletion", _fake_acompletion)
    original = LiteLLMAdapter._build_params
    try:
        experiments.install_cache_bypass(allow=True)
        experiments.install_cache_bypass(allow=True)  # idempotent: no wrapper around a wrapper
        adapter = LiteLLMAdapter(
            GatewayLLMConfig(api_key=SecretStr("k"), default_model="tier-small", base_url="http://gateway.example/v1"),
        )
        asyncio.run(adapter.generate([ChatMessage(role="user", content="hi")]))
    finally:
        LiteLLMAdapter._build_params = original  # type: ignore[method-assign]

    assert captured["extra_body"] == experiments.CACHE_BYPASS_EXTRA_BODY
    assert str(captured["model"]).endswith("tier-small"), "the overlay adds a flag, it does not change the request"


def test_the_bypass_marker_is_what_the_measurement_accepts() -> None:
    """Provenance and calibration must not drift: the runner writes, the measurer reads."""
    measure = _load_sibling("measure_intent_latency")
    assert measure._proves_cache_bypass({"cache_bypass": experiments.CACHE_BYPASS_MARKER})
    assert not measure._proves_cache_bypass({"cache_bypass": ""})
    assert not measure._proves_cache_bypass({"gateway_cache": "NOT bypassed: this capture cannot calibrate"})


def test_prior_said_is_now_the_product_behaviour(monkeypatch: pytest.MonkeyPatch) -> None:
    """The experiment was the hypothesis; the product owns the behaviour (2026-11-26).

    Installing it must stay a no-op — an old command line must not re-install the retired
    overlay on top of the fixed product.
    """
    monkeypatch.setenv(experiments.EXPERIMENTS_ENV, "1")
    before = parsing.build_formatter_dialog_messages(_task(_window()))
    assert [message.role for message in before] == ["user", "assistant"], (
        "the product keeps the newest answer so the writer can see the thread is open"
    )
    assert before[-1].content == "Привет!"

    experiments.install_prior_said(allow=True)

    after = parsing.build_formatter_dialog_messages(_task(_window()))
    assert after == before


def test_prior_said_leaves_a_thread_without_an_answer_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(experiments.EXPERIMENTS_ENV, "1")
    experiments.install_prior_said(allow=True)
    messages = parsing.build_formatter_dialog_messages(_task(_window(assistant=None)))
    assert [message.role for message in messages] == ["user"]


def test_the_temperature_probe_refuses_a_non_social_scope(monkeypatch: pytest.MonkeyPatch) -> None:
    """Document/grounded turns are measured at 0.0; the probe must not sample them."""
    monkeypatch.setenv(experiments.EXPERIMENTS_ENV, "1")
    for scope in (frozenset(), frozenset({"knowledge_request"}), frozenset({"social", "documents"})):
        with pytest.raises(experiments.ExperimentRefusedError):
            experiments.install_formatter_temperature(0.4, allow=True, categories=scope)


def test_the_temperature_probe_patches_only_the_formatter(monkeypatch: pytest.MonkeyPatch) -> None:
    """A social probe raises one agent's sampler; every other role keeps its own value."""
    from palatium_ai.application.agents.formatter import config as formatter_config
    from palatium_ai.application.agents.researcher import RESEARCHER_CONFIG

    monkeypatch.setenv(experiments.EXPERIMENTS_ENV, "1")
    original = formatter_config.FORMATTER_CONFIG
    try:
        experiments.install_formatter_temperature(0.4, allow=True, categories={"social"})
        assert formatter_config.FORMATTER_CONFIG.temperature == 0.4
        assert RESEARCHER_CONFIG.temperature == 0.1, "a non-social role must not be resampled"
        assert original.temperature == 0.0, "the shipped document temperature is 0.0"
    finally:
        formatter_config.FORMATTER_CONFIG = original


def test_the_temperature_probe_reaches_the_stack_that_builds_the_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    """The runner stack read the constant at import and measured 0.0 under a 0.6 probe.

    Live 2026-11-26: 100/100 greetings came back byte-identical at "temperature=0.6" because
    ``scenario_stack`` held the object it imported at module load, not the patched one. The
    stack now reads the current config when it builds the agent; this test pins that the
    probe and the construction site share one source of truth.
    """
    from palatium_ai.application.agents.formatter import config as formatter_config

    monkeypatch.syspath_prepend(str(REPO_ROOT / "scripts"))
    monkeypatch.setenv(experiments.EXPERIMENTS_ENV, "1")
    stack_module = importlib.import_module("scenario_stack")
    stack_config = vars(stack_module).get("formatter_config")
    original = formatter_config.FORMATTER_CONFIG
    try:
        experiments.install_formatter_temperature(0.4, allow=True, categories={"social"})
        assert stack_config is formatter_config
        assert formatter_config.FORMATTER_CONFIG.temperature == 0.4
    finally:
        formatter_config.FORMATTER_CONFIG = original
        for name in ("palatium_ai.application.wiring", "palatium_ai.application.agents"):
            module = sys.modules.get(name)
            if module is not None and hasattr(module, "FORMATTER_CONFIG"):
                vars(module)["FORMATTER_CONFIG"] = original


def test_the_ablation_removes_the_added_lines_and_nothing_else() -> None:
    stripped = experiments._strip(prompts._SOCIAL_VOICE_RULE, experiments._ablation_chunks(prompts))

    for marker in (
        "`phatic_opening` is a fact about the thread",
        "The shape of a spoken reply is: answer, then stop",
        "do not copy canned sample replies",
        "the answer carries no greeting at all",
    ):
        assert marker not in stripped
    # The block itself and its older rules survive: this is an ablation, not a rewrite.
    assert "SPOKEN TURNS (social_reply" in stripped
    assert "ADDRESS FORMALITY" in stripped
    assert "No invented feelings" in stripped
