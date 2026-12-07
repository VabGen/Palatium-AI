# scripts/scenario_experiments.py

"""Runner-only input substitutions for a liveness hypothesis. Nothing here ships.

Three experiments: one has already landed in the product, two are still substitutions.

* :func:`install_prior_said` — **retired no-op**. The hypothesis ("the writer re-greets
  because it cannot see its own last answer") was confirmed and the fix landed in the
  product (``formatter/parsing.py::_with_last_assistant_answer``, 2026-11-26). The function
  stays as an idempotent no-op so an older command line keeps working and cannot silently
  re-install the old overlay on top of the fixed product.
* :func:`install_prompt_ablation` — both Formatter prompts with the 2026-11-26 social
  additions removed, so ``document``/``continuation``-style probes can be compared
  before/after the prompt change on the same process and the same gateway.
* :func:`install_cache_bypass` — arms the gateway response cache bypass
  (``cache: {no-cache: true}``) on every LLM request of this process. ``deploy/litellm``
  ships ``litellm_settings.cache: true`` over Redis, so a latency series measured without
  it reads cache hits: 40 identical first turns produced ``intent_classifier`` p50 = 29 ms
  against the 1220 ms cache-free p50 (D10, 2026-11-26). ``RESPONSE_CACHE_ENABLED=false``
  pins the *turn* cache, not the gateway's.

Quarantine mirrors :mod:`scenario_ports`: these functions refuse to install unless
``PALATIUM_SCENARIO_EXPERIMENTS=1`` is set *and* the caller passed ``allow=True``. The
variable exists in no env template, so a product process that imported this module still
cannot arm it. Nothing here reads or logs a secret, an answer, or a prompt body.
"""

from __future__ import annotations

import os

from typing import Any, cast

__all__ = [
    "CACHE_BYPASS_EXTRA_BODY",
    "CACHE_BYPASS_MARKER",
    "EXPERIMENTS_ENV",
    "JUDGED_TURN_CATEGORY",
    "ExperimentRefusedError",
    "install_cache_bypass",
    "install_formatter_temperature",
    "install_formatter_tier",
    "install_prior_said",
    "install_prompt_ablation",
    "install_worker_confidence",
]

#: Opt-in switch. Deliberately absent from every env template (same rule as fault injection).
EXPERIMENTS_ENV = "PALATIUM_SCENARIO_EXPERIMENTS"

#: Body the gateway understands as «do not answer this request from Redis».
CACHE_BYPASS_EXTRA_BODY: dict[str, object] = {"cache": {"no-cache": True}}

#: What a capture must say about itself to count as cache-free (``measure_intent_latency``).
CACHE_BYPASS_MARKER = "extra_body={'cache': {'no-cache': True}} (scenario_experiments.install_cache_bypass)"

#: Only this scenario category may be forced into the judged route. A capability turn's
#: expensive healthy path is «label + researcher + judge + writer» (D11), and that judge call
#: is the one thing no natural capture in the repository contains: the Researcher is usually
#: confident, so the Critic passes through in 8 ms instead of asking the model. Forcing the
#: confidence on a document/knowledge turn would measure a different gate, not this one.
JUDGED_TURN_CATEGORY = "capability"

#: What a capture must say about itself to be read as a *forced* judged turn rather than a
#: natural one. The number is not a product p95 of the judge — it is the cost of the call
#: under a turn that was deliberately pushed onto the expensive route.
JUDGED_TURN_MARKER = (
    "worker_confidence forced below the Critic gate (scenario_experiments.install_worker_confidence); "
    "the judge call is measured on purpose, not observed in the wild"
)


class ExperimentRefusedError(RuntimeError):
    """Raised when something outside the scenario runner tries to install an experiment."""


def _assert_allowed(allow: bool) -> None:
    if not allow or os.environ.get(EXPERIMENTS_ENV) != "1":
        msg = (
            "scenario experiments are a runner tool: they refuse to install outside it "
            f"(pass allow=True and set {EXPERIMENTS_ENV}=1)."
        )
        raise ExperimentRefusedError(msg)


def _strip(text: str, removals: tuple[str, ...]) -> str:
    for chunk in removals:
        if chunk in text:
            text = text.replace(chunk, "")
    return text


def install_prior_said(*, allow: bool = False) -> None:
    """Retired: the product now shows the writer its own last answer (see module docstring)."""
    _assert_allowed(allow)


def install_cache_bypass(*, allow: bool = False) -> None:
    """Send ``cache: {no-cache: true}`` with every LLM request of this process (D10).

    The gateway (``deploy/litellm/config.yaml``) caches responses in Redis, so an identical
    prompt is answered in tens of milliseconds and a latency series built that way measures
    the cache, not the model. 40 capability turns on 2026-11-26 gave ``intent_classifier``
    p50 = 29 ms; the same node measured cache-free is 1220 ms.

    Only ``extra_body`` is added: model, temperature, messages and tools are left exactly
    as the product builds them, so a measured turn is the product turn plus one transport
    flag. Idempotent — naming the flag twice cannot wrap the wrapper.
    """
    _assert_allowed(allow)

    from palatium_ai.infrastructure.llm.litellm_adapter import LiteLLMAdapter

    current: Any = LiteLLMAdapter._build_params
    if getattr(current, "_cache_bypass", False):
        return
    original = current

    def _build_params_bypassing_cache(self: Any, **kwargs: Any) -> dict[str, Any]:
        params = cast("dict[str, Any]", original(self, **kwargs))
        existing = params.get("extra_body")
        merged: dict[str, Any] = dict(existing) if isinstance(existing, dict) else {}
        merged.update(CACHE_BYPASS_EXTRA_BODY)
        params["extra_body"] = merged
        return params

    _build_params_bypassing_cache._cache_bypass = True  # type: ignore[attr-defined]  # marker that makes it idempotent
    LiteLLMAdapter._build_params = _build_params_bypassing_cache  # type: ignore[method-assign]
    print("[experiment cache-bypass] every LLM request carries cache={no-cache: true} (runner-only)")


def install_formatter_tier(tier: str, *, allow: bool = False) -> None:
    """Force Formatter ``model_tier`` for a measurement run (ADR 0028 stage 4 / B).

    Runner-only: product wiring of ``policy.yaml`` ``tier`` stays off until the owner
    enables it after latency+quality artifacts. Patches ``FORMATTER_CONFIG`` the same way
    as :func:`install_formatter_temperature` so the live agent actually sends the tier.
    """
    _assert_allowed(allow)
    resolved = (tier or "").strip().lower()
    if resolved not in {"small", "mid"}:
        msg = f"formatter tier must be small|mid, got {tier!r}"
        raise ExperimentRefusedError(msg)

    import sys

    from palatium_ai.application.agents.formatter import config as formatter_config

    patched = formatter_config.FORMATTER_CONFIG.model_copy(update={"model_tier": resolved})
    formatter_config.FORMATTER_CONFIG = patched
    for module_name in (
        "palatium_ai.application.wiring",
        "palatium_ai.application.agents",
        "scenario_stack",
    ):
        module = sys.modules.get(module_name)
        if module is not None and hasattr(module, "FORMATTER_CONFIG"):
            module.__dict__["FORMATTER_CONFIG"] = patched
    # Scenario stack builds FormatterAgent(harness, FORMATTER_CONFIG) at import/build time:
    # the agent keeps a reference to the config object — replace on already-built agents too.
    stack_mod = sys.modules.get("scenario_stack")
    if stack_mod is not None:
        build = getattr(stack_mod, "build_scenario_stack", None)
        _ = build  # kept for discoverability; agents are built after experiments install
    print(f"[experiment formatter-tier] model_tier={resolved} (runner-only)")


def install_formatter_temperature(
    value: float,
    *,
    allow: bool = False,
    categories: frozenset[str] | set[str] | tuple[str, ...] = (),
) -> None:
    """Raise Formatter sampling temperature for a **social-only** measurement run.

    This is a probe, not a product knob: it patches the agent config for this process so
    the same gateway is asked at 0.4/0.6/0.8 and the answers can be counted. It refuses
    unless every selected scenario is ``social`` — a document turn is measured at
    ``temperature=0.0`` and must stay that way (grounded answers are not a sample).

    The product seam proposed (not applied) is a per-style resolver:
    ``FormatterTemperature.for_style(style_hint, config)`` returning ``0.0`` for every
    style except ``social_reply``; the document path never reaches a sampler.
    """
    _assert_allowed(allow)
    selected = frozenset(categories)
    if selected != {"social"}:
        msg = (
            "the temperature probe is scoped to social turns only; selecting "
            f"{sorted(selected) or ['no category']} would measure a document/grounded turn "
            "at a non-zero temperature. Product document turns stay at 0.0."
        )
        raise ExperimentRefusedError(msg)
    if not 0.0 <= value <= 2.0:
        msg = f"temperature {value!r} outside the AgentConfig range 0.0..2.0"
        raise ExperimentRefusedError(msg)

    import sys

    from palatium_ai.application.agents.formatter import config as formatter_config

    patched = formatter_config.FORMATTER_CONFIG.model_copy(update={"temperature": value})
    formatter_config.FORMATTER_CONFIG = patched
    # The graph wiring imported the constant by value at import time; a live process needs
    # the same object rebound there, otherwise the patched config never reaches the agent.
    for module_name in ("palatium_ai.application.wiring", "palatium_ai.application.agents"):
        module = sys.modules.get(module_name)
        if module is not None and hasattr(module, "FORMATTER_CONFIG"):
            # Written through ``__dict__``: ``sys.modules`` yields a bare ``ModuleType``
            # whose attributes are unknown to a type checker, and a lazy façade (PEP 562,
            # ``agents/__init__.py``) caches the same way — ``__getattr__`` is only
            # consulted when the name is absent from the module globals.
            module.__dict__["FORMATTER_CONFIG"] = patched
    print(f"[experiment formatter-temperature] temperature={value} scope=social (runner-only)")


def install_worker_confidence(
    value: float = 0.6,
    *,
    allow: bool = False,
    categories: frozenset[str] | set[str] | tuple[str, ...] = (),
) -> None:
    """Force the confidence the graph reads for a worker, so the judged route is taken.

    D10 measured the *pass* path of ``capability_discovery`` (deterministic render, no judge)
    and found the row cannot afford even its cheap route. The expensive healthy route adds a
    Critic call, and that call is absent from every capture in this repository: the critic
    node shows up in 1640 turns at p95 = 8 ms, which is the deterministic passthrough, not the
    judge — a Researcher is usually confident enough to skip it. This probe removes the luck:
    it rewrites ``selectors.resolved_worker_confidence`` for this process, so the gate the
    product already ships (:meth:`CriticPolicy` vs ``confidence_threshold``) decides to ask
    the model.

    What it does **not** do: invent a second gate, touch prompts, or change what a turn
    answers. A turn without a worker still reads ``None`` — only a measured confidence is
    rewritten, so "no draft" keeps meaning "no draft".

    Refusals are part of the contract, same quarantine as the other probes: the environment
    switch, an explicit ``allow=True``, the category scope (a document turn's gate must not be
    forced), and a value that actually lands below the shipped threshold — a «judged» capture
    that never reached the judge would be the same silent-zero defect as a p95 from the cache.
    """
    _assert_allowed(allow)
    selected = frozenset(categories)
    if selected != {JUDGED_TURN_CATEGORY}:
        msg = (
            "the judged-turn probe is scoped to capability turns only; selecting "
            f"{sorted(selected) or ['no category']} would force a gate that this measurement "
            "has not characterised (document turns keep their own confidence)."
        )
        raise ExperimentRefusedError(msg)

    from palatium_ai.application.agents.critic.config import CRITIC_CONFIG
    from palatium_ai.application.orchestration import selectors

    threshold = float(CRITIC_CONFIG.confidence_threshold)
    if not 0.0 <= value < threshold:
        msg = (
            f"worker_confidence {value!r} does not force the judge: the shipped gate asks the "
            f"Critic only below {threshold!r}, so a capture at this value would look judged and "
            "measure the passthrough"
        )
        raise ExperimentRefusedError(msg)

    current: Any = selectors.resolved_worker_confidence
    if getattr(current, "_forced_worker_confidence", None) == value:
        return
    original = current

    def _forced_confidence(state: Any) -> float | None:
        measured = original(state)
        # «No worker» stays «no worker»: only a real draft has a confidence to rewrite.
        return None if measured is None else value

    _forced_confidence._forced_worker_confidence = value  # type: ignore[attr-defined]  # idempotence marker
    selectors.resolved_worker_confidence = _forced_confidence
    print(f"[experiment worker-confidence] confidence={value} scope=capability (runner-only)")


def install_prompt_ablation(*, allow: bool = False) -> None:
    """Strip the 2026-11-26 social block from both prompt constants (before/after probe)."""
    _assert_allowed(allow)
    from palatium_ai.application.agents.formatter import agent, prompts

    additions = _ablation_chunks(prompts)
    for attribute in ("FORMATTER_SYSTEM_PROMPT", "FORMATTER_SCHEMA_PROMPT"):
        current: Any = getattr(agent, attribute, None)
        if not isinstance(current, str):
            continue
        setattr(agent, attribute, _strip(current, additions))


def _ablation_chunks(prompts: Any) -> tuple[str, ...]:
    """Locate the added pieces by their own anchors inside the social block."""
    block: str = prompts._SOCIAL_VOICE_RULE
    chunks: list[str] = []
    anchors = (
        "- `phatic_opening` is a fact about the thread, not a choice: `opening` means no answer\n"
        "  exists yet, `prior` means the thread is already open. Greet only when it is `opening`.\n",
        "- The shape of a spoken reply is: answer, then stop. End on a statement. A closing\n"
        "  question is allowed only when you need a fact from the user to continue; a question\n"
        "  that offers your services is the one shape a spoken turn never takes.\n",
        "- Match the turn's speech act (greeting / thanks / small-talk / behaviour ask) in the\n"
        "  response locale — compose the wording yourself; do not copy canned sample replies.\n",
        "- When `phatic_opening` is `prior`, the answer carries no greeting at all.\n",
    )
    for anchor in anchors:
        if anchor not in block:
            msg = f"cannot ablate: anchor not found in the social block {anchor[:40]!r}"
            raise ExperimentRefusedError(msg)
        chunks.append(anchor)
    return tuple(chunks)
