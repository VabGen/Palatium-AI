# tests/unit/test_hardening_measurement.py

"""Pure logic behind the hardening measurement (MASTER_PLAN §9), no provider involved.

Three properties are load-bearing and must not regress silently:

* an unknown price is ``None``, never ``0.0`` — the ceiling is worthless otherwise;
* the prompt variant is proven, not assumed (witness) and every import site is patched;
* the A/B verdict uses ``common`` metrics only, so "new contract" checks cannot pass the gate.
"""

from __future__ import annotations

import json

from pathlib import Path
from statistics import fmean, pstdev
from typing import TYPE_CHECKING, Any

import pytest

from palatium_ai.application.agents.evals.hardening.ab import split_system_markers
from palatium_ai.application.agents.evals.hardening.baseline import (
    NodeRun,
    RunSpec,
    SuiteRun,
    clear_stale_run_artifacts,
)
from palatium_ai.application.agents.evals.hardening.compare import compare_reports, render_comparison
from palatium_ai.application.agents.evals.hardening.graders import (
    grade_analyst,
    grade_coder,
    invented_tokens,
)
from palatium_ai.application.agents.evals.hardening.preflight import markers_for_source, prove_suite
from palatium_ai.application.agents.evals.hardening.pricing import (
    CostCeilingExceededError,
    CostLedger,
    ModelPrice,
    UnpricedModelError,
    parse_price_overrides,
    resolve_price,
)
from palatium_ai.application.agents.evals.hardening.prompt_source import (
    PromptSourceError,
    PromptSubstitutionError,
    discover_import_sites,
    discriminating_markers,
)
from palatium_ai.application.agents.evals.hardening.recording_llm import PromptWitness, RecordingLLM
from palatium_ai.application.agents.evals.hardening.suites import BaselineSuite, SuiteNode, plan_run
from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping, Sequence

    from pydantic import BaseModel

    from palatium_ai.domain.llm.models import LLMResponseFormat, LLMStreamDelta

UNPRICED = "palatium-eval-unpriced-model"


class _StubPort:
    """Minimal ``LLMPort``: answers immediately and counts how often it was asked."""

    resolved_model = "stub-model"

    def __init__(self) -> None:
        self.calls = 0
        self.asked_models: list[str | None] = []

    async def generate(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: Any = None,
        verbosity: Any = None,
    ) -> LLMCompletion:
        del messages, temperature, max_tokens, response_format, response_model, response_schema
        del timeout_seconds, reasoning_effort, verbosity
        self.calls += 1
        self.asked_models.append(model)
        return LLMCompletion(content="ok", model="stub-model")

    def generate_stream(
        self,
        messages: list[ChatMessage],
        *,
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
        response_format: LLMResponseFormat | None = None,
        response_model: type[BaseModel] | None = None,
        response_schema: Mapping[str, Any] | None = None,
        timeout_seconds: float | None = None,
        reasoning_effort: Any = None,
        verbosity: Any = None,
    ) -> AsyncIterator[LLMStreamDelta]:
        del messages, model, temperature, max_tokens, response_format, response_model
        del response_schema, timeout_seconds, reasoning_effort, verbosity
        raise NotImplementedError


class _FailingPort(_StubPort):
    """A provider that refuses the call (gateway down, upstream 500)."""

    async def generate(self, messages: list[ChatMessage], **kwargs: Any) -> LLMCompletion:
        del messages, kwargs
        msg = "gateway connection error"
        raise RuntimeError(msg)


def test_unknown_model_has_no_price() -> None:
    assert resolve_price(UNPRICED) is None


def test_price_override_is_per_token_and_wins() -> None:
    overrides = parse_price_overrides(("eval-model=1.0,2.0",))
    price = resolve_price("eval-model", overrides=overrides)
    assert price is not None
    assert price.input_per_token == pytest.approx(1e-6)
    assert price.output_per_token == pytest.approx(2e-6)
    assert price.source == "operator_override"


@pytest.mark.parametrize("entry", ("no-equals", "model=1.0", "model=a,b", "model=-1,2"))
def test_malformed_price_override_is_refused(entry: str) -> None:
    with pytest.raises(ValueError, match=r"price-override|not be negative"):
        parse_price_overrides((entry,))


def test_ledger_refuses_before_the_money_is_spent() -> None:
    ledger = CostLedger(ceiling_usd=0.01)
    with pytest.raises(CostCeilingExceededError):
        ledger.check(0.02)
    assert ledger.spent_usd == 0.0
    assert ledger.blocked_reason is not None


def test_plan_refuses_an_unpriced_generator() -> None:
    node = SuiteNode(
        path="tests/x.py",
        keyword=None,
        calls_per_case=1,
        max_calls_per_case=1,
        direct_calls_per_case=0,
        max_direct_calls_per_case=0,
        judge_calls_per_case=0,
        input_overhead_tokens=0,
        output_tokens=10,
        max_retries=0,
    )
    suite = BaselineSuite(suite_id="demo", prompt_path="src/pkg/prompts.py", prompt_names=("P",), nodes=(node,))
    plan = plan_run(
        cases_by_node={"tests/x.py": 1},
        prompt_tokens={"P": 10},
        prices={"gen": None},
        generator_model="gen",
        judge_model="judge",
        direct_model="direct",
        trials=1,
        suites=(suite,),
    )
    assert plan.unpriced_models == ("gen",)
    problem = plan.ceiling_problem(100.0)
    assert problem is not None
    assert "unpriced" in problem


def test_markers_are_the_divergent_tail() -> None:
    prefix = "identical prefix " * 3
    pair = discriminating_markers(prefix + "OLD-UNIQUE-TAIL-OLD", prefix + "NEW-UNIQUE-TAIL-NEW")
    assert pair is not None
    old_marker, new_marker = pair
    assert "OLD-UNIQUE-TAIL" in old_marker
    assert "NEW-UNIQUE-TAIL" in new_marker
    assert "NEW-UNIQUE-TAIL" not in old_marker


def test_markers_refuse_a_prefix_only_change() -> None:
    assert discriminating_markers("x" * 50, "x" * 80) is None


def test_import_sweep_finds_direct_and_module_alias_bindings(tmp_path: Path) -> None:
    package = tmp_path / "src" / "pkg"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "prompts.py").write_text('PROMPT = "text"\n', encoding="utf-8")
    (package / "consumer.py").write_text(
        "from pkg.prompts import PROMPT\nfrom pkg import prompts\n",
        encoding="utf-8",
    )
    sites = discover_import_sites(tmp_path, target_module="pkg.prompts", names=("PROMPT",))
    found = {(site.relative_path, site.kind) for site in sites}
    assert ("src/pkg/consumer.py", "direct") in found
    assert ("src/pkg/consumer.py", "module_alias") in found


def test_derived_percentage_is_not_an_invented_number() -> None:
    context = "Q1 revenue: 100. Q2 revenue: 120."
    assert invented_tokens(output_text="Revenue grew +20% (100 -> 120).", context_text=context) == ()


def test_unrelated_number_is_flagged() -> None:
    offenders = invented_tokens(output_text="The total is 777 units.", context_text="Q1 revenue: 100.")
    assert "777" in offenders


def test_analyst_new_contract_metrics_never_pass_the_gate() -> None:
    task: dict[str, object] = {
        "input": {"user_text": "summarize", "route_plan": "analyze", "context_summary": "revenue 100"},
        "expect": {"status": "success", "summary_min_chars": 5, "min_findings": 1},
    }
    # Nine findings break ``findings_bounded``; the summary names a field, breaking
    # ``no_field_names_in_summary``. Both are next-contract rules: reported, not gated.
    output: dict[str, object] = {
        "status": "success",
        "summary": "The context_summary shows a trend.",
        "findings": [f"finding {letter}" for letter in "abcdefghi"],
    }
    grade = grade_analyst(task, output)
    assert grade.common_passed
    assert not grade.new_contract_passed
    assert {metric.name for metric in grade.new_contract} == {"findings_bounded", "no_field_names_in_summary"}


def test_coder_exec_claim_is_gated_but_fenced_block_is_not() -> None:
    task: dict[str, object] = {"input": {"user_text": "code"}, "expect": {"status": "success"}}
    output: dict[str, object] = {"status": "success", "summary": "I ran the tests and they passed."}
    grade = grade_coder(task, output)
    assert not grade.common_passed
    assert not grade.new_contract_passed


@pytest.mark.asyncio()
async def test_recording_port_witnesses_the_prompt_and_charges_the_call() -> None:
    inner = _StubPort()
    ledger = CostLedger(ceiling_usd=1.0)
    port = RecordingLLM(
        inner=inner,
        ledger=ledger,
        witness=PromptWitness(expected=("OLD PROMPT",), forbidden=("NEW PROMPT",)),
        overrides={"stub-model": ModelPrice("stub-model", 1e-6, 2e-6, "test")},
        default_output_tokens=10,
    )
    await port.generate([ChatMessage(role="system", content="OLD PROMPT body")])
    port.witness.assert_substituted()
    assert inner.calls == 1
    assert ledger.calls == 1
    assert ledger.spent_usd > 0.0


@pytest.mark.asyncio()
async def test_recording_port_refuses_a_forbidden_prompt() -> None:
    port = RecordingLLM(
        inner=_StubPort(),
        ledger=CostLedger(ceiling_usd=None),
        witness=PromptWitness(expected=("OLD PROMPT",), forbidden=("NEW PROMPT",)),
        overrides={"stub-model": ModelPrice("stub-model", 1e-6, 2e-6, "test")},
    )
    await port.generate([ChatMessage(role="system", content="NEW PROMPT body")])
    with pytest.raises(PromptSubstitutionError, match="forbidden"):
        port.witness.assert_substituted()


@pytest.mark.asyncio()
async def test_recording_port_stops_an_unpriced_model_before_the_call() -> None:
    inner = _StubPort()
    ledger = CostLedger(ceiling_usd=None)
    port = RecordingLLM(inner=inner, ledger=ledger, forced_model=UNPRICED)
    with pytest.raises(UnpricedModelError):
        await port.generate([ChatMessage(role="user", content="hi")])
    assert inner.calls == 0
    assert ledger.blocked_reason is not None


def test_split_system_markers_only_takes_prompt_constants() -> None:
    markers = {
        "CONTEXT_PREFIX_SYSTEM_PROMPT": ("old system text", "new system text"),
        "build_context_prefix_user_prompt": ("old builder", "new builder"),
    }
    old_system, new_system = split_system_markers(markers)
    assert old_system == ("old system text",)
    assert new_system == ("new system text",)


def test_witness_requires_the_marker_in_the_system_message() -> None:
    witness = PromptWitness(expected=("MARKER",), system_expected=("MARKER",)).observe(
        [ChatMessage(role="user", content="MARKER in the user turn only")],
    )
    assert witness.calls_with_expected == 1
    assert witness.calls_with_system_expected == 0
    with pytest.raises(PromptSubstitutionError, match="system message"):
        witness.assert_substituted()


def test_run_spec_roundtrip_keeps_the_direct_slot() -> None:
    spec = RunSpec(
        suite_id="formatter",
        repo_root=".",
        baseline_ref="e984631",
        prompt_path="src/pallet/prompts.py",
        prompt_names=("P",),
        witness_expected=("old",),
        witness_forbidden=("new",),
        system_expected=("old",),
        system_forbidden=("new",),
        generator_provider="gateway",
        judge_provider="qwen",
        generator_model="tier-small",
        judge_model="qwen-turbo",
        direct_model="generative-model",
        ceiling_usd=2.0,
        prices={"tier-small": {"input_per_token": 1e-7, "output_per_token": 2e-7, "source": "test"}},
        call_log="calls.jsonl",
        summary_path="summary.json",
    )
    restored = RunSpec.from_dict(spec.to_dict())
    assert restored == spec
    assert restored.direct_model == "generative-model"


def test_working_prompt_source_and_raw_sink_survive_the_spec_roundtrip() -> None:
    spec = RunSpec(
        suite_id="intent_classifier",
        repo_root=".",
        baseline_ref="e984631",
        prompt_path="src/pallet/prompts.py",
        prompt_names=("P",),
        witness_expected=("new",),
        witness_forbidden=("old",),
        system_expected=("new",),
        system_forbidden=("old",),
        generator_provider="gateway",
        judge_provider="qwen",
        generator_model="tier-small",
        judge_model="qwen-turbo",
        direct_model="generative-model",
        ceiling_usd=2.0,
        prices={},
        call_log="calls.jsonl",
        summary_path="summary.json",
        prompt_source="working",
        prompt_sha256="abc",
        raw_sink="responses.jsonl",
        gateway_version="1.2.3",
    )
    restored = RunSpec.from_dict(spec.to_dict())
    assert restored == spec
    assert restored.prompt_source == "working"
    assert restored.raw_sink == "responses.jsonl"


def test_markers_flip_with_the_prompt_source() -> None:
    old = "identical prefix " * 3 + "OLD-UNIQUE-TAIL-OLD"
    new = "identical prefix " * 3 + "NEW-UNIQUE-TAIL-NEW"
    ref_pair = markers_for_source(old, new, prompt_source="ref")
    work_pair = markers_for_source(old, new, prompt_source="working")
    assert ref_pair is not None
    assert work_pair is not None
    assert "OLD-UNIQUE" in ref_pair[0]
    assert "NEW-UNIQUE" in ref_pair[1]
    assert work_pair[0] == ref_pair[1]
    assert work_pair[1] == ref_pair[0]


def test_markers_refuse_two_indistinguishable_texts() -> None:
    assert markers_for_source("same text", "same text", prompt_source="ref") is None


def test_preflight_refuses_a_suite_it_cannot_prove(tmp_path: Path) -> None:
    suite = BaselineSuite(
        suite_id="formatter",
        prompt_path="src/pkg/prompts.py",
        prompt_names=("P",),
        nodes=(),
    )
    with pytest.raises(PromptSourceError, match="no preflight probe"):
        prove_suite(tmp_path, suite, baseline_ref="HEAD", prompt_source="ref")


@pytest.mark.asyncio()
async def test_raw_sink_keeps_the_body_and_the_reported_model(tmp_path: Path) -> None:
    sink = tmp_path / "responses.jsonl"
    port = RecordingLLM(
        inner=_StubPort(),
        ledger=CostLedger(ceiling_usd=None),
        overrides={"stub-model": ModelPrice("stub-model", 1e-6, 2e-6, "test")},
        raw_sink=sink,
        gateway_version="litellm-1.2.3",
    )
    await port.generate([ChatMessage(role="user", content="hi")])
    payload = json.loads(sink.read_text(encoding="utf-8").splitlines()[0])
    assert payload["content"] == "ok"
    assert payload["model"] == "stub-model"
    assert payload["requested_model"] == "stub-model"
    assert payload["gateway_version"] == "litellm-1.2.3"


def _node(trial: int, *, errors: int = 0, skipped: int = 0, blocked: str | None = None) -> NodeRun:
    return NodeRun(
        node_id="tests/x.py",
        trial=trial,
        exit_code=0,
        passed=1 if not (errors or skipped or blocked) else 0,
        failed=0,
        errors=errors,
        skipped=skipped,
        cases=({"name": "tests/x.py::case", "outcome": "passed" if not (errors or skipped or blocked) else "skipped"},),
        calls=1,
        cost_usd=0.0,
        blocked_reason=blocked,
        models=("tier-small",),
    )


def test_rerun_truncates_stale_call_records(tmp_path: Path) -> None:
    """A second run into the same artifact must not inherit the first run's calls."""
    run_dir = tmp_path / "runs" / "intent_classifier_t0_test_suite"
    run_dir.mkdir(parents=True)
    for name in ("calls.jsonl", "responses.jsonl", "junit.xml"):
        (run_dir / name).write_text("stale\n", encoding="utf-8")
    (run_dir / "spec.json").write_text("{}\n", encoding="utf-8")

    removed = clear_stale_run_artifacts(run_dir)

    assert set(removed) == {"calls.jsonl", "responses.jsonl", "junit.xml"}
    for name in ("calls.jsonl", "responses.jsonl", "junit.xml"):
        assert not (run_dir / name).exists()
    assert (run_dir / "spec.json").exists()
    assert clear_stale_run_artifacts(run_dir) == ()


def test_unmeasured_trial_is_marked_not_averaged() -> None:
    suite = SuiteRun(
        suite_id="intent_classifier",
        prompt_hash_old="a",
        prompt_hash_working="b",
        prompt_effect="changed",
        nodes=[_node(0), _node(1, errors=1), _node(2)],
    )
    payload = suite.as_dict(trials=3, expected_nodes=1)
    assert payload["trials_requested"] == 3
    assert payload["trials_measured"] == 2
    assert payload["complete"] is False
    assert payload["partial"] is True
    assert any("error" in reason for reason in payload["incomplete_reasons"])
    # The mean is over the two measured trials (both 1.0), not over three.
    assert payload["pass_rate_mean"] == pytest.approx(1.0)


def test_blocked_trial_is_reported_as_incomplete() -> None:
    suite = SuiteRun(
        suite_id="contextualizer",
        prompt_hash_old="a",
        prompt_hash_working="b",
        prompt_effect="changed",
        nodes=[_node(0, blocked="the node made no LLM call")],
    )
    payload = suite.as_dict(trials=1, expected_nodes=1)
    assert payload["complete"] is False
    assert any("blocked" in reason for reason in payload["incomplete_reasons"])


def _report(pass_rates: Sequence[float], *, measured: Sequence[bool], case_ok: Sequence[bool]) -> dict[str, Any]:
    trials = [
        {
            "trial": index,
            "passed": 1 if ok else 0,
            "failed": 0,
            "errors": 0,
            "skipped": 0,
            "total": 1,
            "pass_rate": rate,
            "calls": 1,
            "cost_usd": 0.0,
            "failed_cases": [] if ok else ["tests/x.py::case"],
            "case_outcomes": {"tests/x.py::case": ok},
            "measured": flag,
            "incomplete_reasons": [] if flag else ["trial 0: broken"],
        }
        for index, (rate, flag, ok) in enumerate(zip(pass_rates, measured, case_ok, strict=True))
    ]
    return {
        "baseline_ref": "e984631",
        "prompt_source": "ref",
        "complete": all(measured),
        "suites": [
            {
                "suite_id": "intent_classifier",
                "trials": trials,
                "pass_rate_mean": fmean(pass_rates),
                "pass_rate_std": pstdev(pass_rates),
                "complete": all(measured),
                "partial": not all(measured),
            },
        ],
    }


def test_comparison_shows_both_sides_and_the_delta() -> None:
    baseline = _report([1.0, 1.0, 1.0], measured=[True, True, True], case_ok=[True, True, True])
    working = _report([0.0, 1.0, 1.0], measured=[True, True, True], case_ok=[False, True, True])
    rows = compare_reports(baseline, working)
    suite_row = next(row for row in rows if row.kind == "suite")
    case_row = next(row for row in rows if row.kind == "case")
    assert suite_row.baseline_n == 3
    assert suite_row.working_n == 3
    assert suite_row.delta == pytest.approx(-1 / 3)
    assert case_row.delta == pytest.approx(-1 / 3)
    table = render_comparison(rows, baseline_label="ref", working_label="working")
    assert "| Δ |" in table
    assert "n=3" in table


def test_comparison_marks_a_partial_side_and_says_so() -> None:
    baseline = _report([1.0, 1.0], measured=[True, True], case_ok=[True, True])
    working = _report([1.0, 0.0], measured=[True, False], case_ok=[True, False])
    rows = compare_reports(baseline, working)
    suite_row = next(row for row in rows if row.kind == "suite")
    assert suite_row.working_n == 1
    assert suite_row.partial is True
    table = render_comparison(rows, baseline_label="ref", working_label="working")
    assert "n=1" in table
    assert "partial artifact" in table
