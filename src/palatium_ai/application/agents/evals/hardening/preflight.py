# src/palatium_ai/application/agents/evals/hardening/preflight.py

"""Free proof that a prompt swap reaches the *system* message (MASTER_PLAN §9.5).

The AST sweep says a binding was patched. That is not the same claim as "the model saw
the variant": an agent could read the constant before the patch, or assemble the system
turn from a copy. This module closes the gap without a provider call — it builds the same
agent the suite builds, feeds it a stub port, and reads the messages through the same
``PromptWitness`` the paid run uses.

Why it runs *before* the paid run: a swap that misses the system prompt makes the run
measure the new text against itself. Discovering that after paying for it is the failure
mode this file exists to prevent.
"""

from __future__ import annotations

import asyncio
import hashlib

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from palatium_ai.application.agents.evals.hardening.baseline import PromptSourceName
from palatium_ai.application.agents.evals.hardening.pricing import CostLedger, ModelPrice
from palatium_ai.application.agents.evals.hardening.prompt_source import (
    ImportSite,
    PromptOverride,
    PromptSourceError,
    blob_text,
    discriminating_markers,
    module_name_for,
    variant_from_ref,
    variant_from_working_tree,
)
from palatium_ai.application.agents.evals.hardening.recording_llm import PromptWitness, RecordingLLM
from palatium_ai.application.agents.evals.prompt_revisions import hash_bytes
from palatium_ai.core.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Mapping, Sequence
    from pathlib import Path

    from pydantic import BaseModel

    from palatium_ai.application.agents.evals.hardening.suites import BaselineSuite
    from palatium_ai.domain.llm.models import ChatMessage, LLMCompletion, LLMResponseFormat, LLMStreamDelta
    from palatium_ai.domain.ports.llm import LLMPort

logger = get_logger(__name__)

#: Model id the stub reports, priced at zero so the witness can run without a price card.
STUB_MODEL = "preflight-stub"


@dataclass(frozen=True, slots=True)
class SwapProof:
    """One suite's pre-run evidence: bindings patched and the marker seen in ``system``."""

    suite_id: str
    prompt_source: PromptSourceName
    prompt_sha256: str
    sites: tuple[ImportSite, ...]
    expected_marker: str
    forbidden_marker: str
    calls: int
    system_expected_hits: int
    system_forbidden_hits: int
    system_message_sha256: str
    ok: bool
    detail: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "suite_id": self.suite_id,
            "prompt_source": self.prompt_source,
            "prompt_sha256": self.prompt_sha256,
            "site_count": len(self.sites),
            "sites": [site.render() for site in self.sites],
            "expected_marker": self.expected_marker,
            "forbidden_marker": self.forbidden_marker,
            "calls": self.calls,
            "system_expected_hits": self.system_expected_hits,
            "system_forbidden_hits": self.system_forbidden_hits,
            "system_message_sha256": self.system_message_sha256,
            "ok": self.ok,
            "detail": self.detail,
        }

    def render(self) -> str:
        state = "OK" if self.ok else "FAIL"
        return (
            f"{self.suite_id:<18} {state:<4} src={self.prompt_source:<7} "
            f"sites={len(self.sites)} calls={self.calls} "
            f"system-old={self.system_expected_hits} forbidden={self.system_forbidden_hits} "
            f"prompt={self.prompt_sha256[:12]} system={self.system_message_sha256[:12]}"
        )


class _StubLLM:
    """Answer immediately; the point is the *request*, which the witness already read."""

    resolved_model = STUB_MODEL

    def __init__(self) -> None:
        self.messages: list[list[ChatMessage]] = []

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
        from palatium_ai.domain.llm.models import LLMCompletion

        del model, temperature, max_tokens, response_format, response_model, response_schema
        del timeout_seconds, reasoning_effort, verbosity
        self.messages.append(list(messages))
        return LLMCompletion(content="{}", model=STUB_MODEL)

    def generate_stream(
        self,
        messages: list[ChatMessage],
        **kwargs: Any,
    ) -> AsyncIterator[LLMStreamDelta]:
        del messages, kwargs
        raise NotImplementedError("the preflight makes one synchronous call")


def markers_for_source(
    old: str,
    new: str,
    *,
    prompt_source: PromptSourceName,
) -> tuple[str, str] | None:
    """``(expected, forbidden)`` markers for the run's source; ``None`` when indistinguishable.

    Ref mode expects the old text and forbids the new one; working mode is the mirror.
    Reversing the direction is what makes the witness a real check rather than a habit.
    """
    pair = discriminating_markers(old, new)
    if pair is None:
        return None
    old_marker, new_marker = pair
    return (new_marker, old_marker) if prompt_source == "working" else (old_marker, new_marker)


async def _probe_intent(llm: LLMPort) -> None:
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.agents.intent_classifier import INTENT_CLASSIFIER_CONFIG, IntentClassifierAgent
    from palatium_ai.application.orchestration.agent_bridge import intent_to_agent_input
    from palatium_ai.domain.agents.intent import IntentClassifierInput

    harness = Harness(llm=llm)
    agent = IntentClassifierAgent(harness, INTENT_CLASSIFIER_CONFIG)
    task_input = IntentClassifierInput(
        task_id="preflight-intent",
        text="как меня зовут?",
        has_prior_dialog=True,
    )
    await agent.run(intent_to_agent_input(task_input, trace_id="preflight", thread_id="preflight"))


async def _probe_contextualizer(llm: LLMPort) -> None:
    from datetime import UTC, datetime
    from uuid import uuid4

    from palatium_ai.application.agents.context_enricher import CONTEXTUALIZER_CONFIG, ContextualizerAgent
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.orchestration.agent_bridge import contextualizer_to_agent_input
    from palatium_ai.domain.memory.budget import MemoryPromptBudget
    from palatium_ai.domain.memory.contextualizer import ContextualizerInput
    from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow

    now = datetime.now(UTC)
    window = DialogTurnWindow(
        thread_id="preflight-ctx",
        turns=(
            DialogTurn(id=uuid4(), thread_id="preflight-ctx", role="user", content="Кто ведёт договор?", seq=0, created_at=now),
            DialogTurn(
                id=uuid4(),
                thread_id="preflight-ctx",
                role="assistant",
                content="Договор ведёт Иванова.",
                seq=1,
                created_at=now,
            ),
        ),
    )
    harness = Harness(llm=llm)
    agent = ContextualizerAgent(harness, CONTEXTUALIZER_CONFIG)
    task_input = ContextualizerInput(
        task_id="preflight-ctx",
        user_text="а её почта?",
        dialog_window=window,
        prompt_budget=MemoryPromptBudget(),
    )
    await agent.run(
        contextualizer_to_agent_input(task_input, trace_id="preflight", thread_id="preflight-ctx"),
    )


async def _probe_memory_keeper(llm: LLMPort) -> None:
    from palatium_ai.application.agents.harness import Harness
    from palatium_ai.application.agents.memory_keeper import MEMORY_KEEPER_CONFIG, MemoryKeeperAgent
    from palatium_ai.application.orchestration.agent_bridge import memory_keeper_to_agent_input
    from palatium_ai.domain.agents.memory_keeper import MemoryKeeperInput

    harness = Harness(llm=llm)
    agent = MemoryKeeperAgent(harness, MEMORY_KEEPER_CONFIG)
    task_input = MemoryKeeperInput(
        task_id="preflight-keeper",
        thread_id="preflight-keeper",
        transcript_excerpt="user: я всегда хочу планы таблицей\nassistant: хорошо",
        existing_memory_texts=(),
    )
    await agent.run(memory_keeper_to_agent_input(task_input, trace_id="preflight", thread_id="preflight-keeper"))


_PROBES: dict[str, Any] = {
    "intent_classifier": _probe_intent,
    "contextualizer": _probe_contextualizer,
    "memory_keeper": _probe_memory_keeper,
}


def has_probe(suite_id: str) -> bool:
    """Whether a free system-witness probe exists for this suite (fail-closed when not)."""
    return suite_id in _PROBES


def _system_digest(messages: list[list[ChatMessage]]) -> str:
    """Digest of the system turns — the artifact proves *which* text was sent, not the text."""
    joined = "\n".join(message.content for batch in messages for message in batch if message.role == "system")
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def prove_suite(
    repo_root: Path,
    suite: BaselineSuite,
    *,
    baseline_ref: str,
    prompt_source: PromptSourceName,
) -> SwapProof:
    """Prove one suite's swap reaches its system prompt without calling a provider.

    Raises:
        PromptSourceError: no probe exists for the suite, the two texts are not
            distinguishable, or an import form cannot be patched.
        PromptSubstitutionError: a binding did not take the variant value.
    """
    probe = _PROBES.get(suite.suite_id)
    if probe is None:
        msg = f"no preflight probe for suite {suite.suite_id!r}: refusing to spend on a run whose prompt swap is unproven"
        raise PromptSourceError(msg)
    old_variant = variant_from_ref(
        repo_root,
        ref=baseline_ref,
        relative_path=suite.prompt_path,
        names=suite.prompt_names,
        label=baseline_ref,
    )
    new_variant = variant_from_working_tree(
        relative_path=suite.prompt_path,
        names=suite.prompt_names,
        label="working-tree",
    )
    expected: list[str] = []
    forbidden: list[str] = []
    for name in suite.prompt_names:
        old_value = old_variant.values[name]
        new_value = new_variant.values[name]
        if not isinstance(old_value, str) or not isinstance(new_value, str):
            continue
        pair = markers_for_source(old_value, new_value, prompt_source=prompt_source)
        if pair is None:
            msg = f"{suite.suite_id}: prompt versions are indistinguishable (name {name}); a run would compare a text with itself"
            raise PromptSourceError(msg)
        expected.append(pair[0])
        forbidden.append(pair[1])
    if not expected:
        msg = f"{suite.suite_id}: no string prompt constant to compare"
        raise PromptSourceError(msg)
    variant = new_variant if prompt_source == "working" else old_variant
    witness = PromptWitness(
        expected=tuple(expected),
        forbidden=tuple(forbidden),
        system_expected=tuple(expected),
        system_forbidden=tuple(forbidden),
    )
    stub = _StubLLM()
    port = RecordingLLM(
        inner=stub,
        ledger=CostLedger(ceiling_usd=None),
        witness=witness,
        overrides={STUB_MODEL: ModelPrice(STUB_MODEL, 0.0, 0.0, "preflight_stub")},
        forced_model=STUB_MODEL,
        default_output_tokens=1,
    )
    target_module = module_name_for(suite.prompt_path)
    with PromptOverride(variant, repo_root=repo_root, target_module=target_module) as override:
        override.verify()
        asyncio.run(probe(port))
        sites = override.sites
    hits = port.witness
    digest = _system_digest(stub.messages)
    ok = hits.calls_with_system_expected > 0 and hits.calls_with_system_forbidden == 0
    detail = "system message carried the expected text" if ok else "the agent did not put the expected text in a system message"
    loaded = (
        (repo_root / suite.prompt_path).read_bytes()
        if prompt_source == "working"
        else blob_text(repo_root, baseline_ref, suite.prompt_path).encode("utf-8")
    )
    return SwapProof(
        suite_id=suite.suite_id,
        prompt_source=prompt_source,
        prompt_sha256=hash_bytes(loaded),
        sites=sites,
        expected_marker=expected[0],
        forbidden_marker=forbidden[0],
        calls=hits.calls_with_expected,
        system_expected_hits=hits.calls_with_system_expected,
        system_forbidden_hits=hits.calls_with_system_forbidden,
        system_message_sha256=digest,
        ok=ok,
        detail=detail,
    )


def prove_suites(
    repo_root: Path,
    suites: Sequence[BaselineSuite],
    *,
    baseline_ref: str,
    prompt_source: PromptSourceName,
) -> tuple[SwapProof, ...]:
    """Prove every selected suite; the first failure propagates (fail-closed)."""
    return tuple(prove_suite(repo_root, suite, baseline_ref=baseline_ref, prompt_source=prompt_source) for suite in suites)


def render_proofs(proofs: Sequence[SwapProof]) -> str:
    """Operator table: one line per suite, plus the failing detail when there is one."""
    lines = ["preflight (no provider call): suite / swap / system-witness"]
    lines.extend(proof.render() for proof in proofs)
    lines.extend(f"  {proof.suite_id}: {proof.detail}" for proof in proofs if not proof.ok)
    return "\n".join(lines)


def _variant_digest(variant: Any) -> str:
    texts = "\n".join(str(value) for value in variant.values.values() if isinstance(value, str))
    return hashlib.sha256(texts.encode("utf-8")).hexdigest()


__all__ = [
    "STUB_MODEL",
    "SwapProof",
    "has_probe",
    "markers_for_source",
    "prove_suite",
    "prove_suites",
    "render_proofs",
]
