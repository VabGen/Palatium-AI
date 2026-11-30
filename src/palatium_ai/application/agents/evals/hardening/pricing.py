# src/palatium_ai/application/agents/evals/hardening/pricing.py

"""Strict USD pricing for eval runs: unknown price means "do not spend" (MASTER_PLAN §9.8).

The product-side helpers are deliberately lenient: ``infrastructure/llm/cost.py`` returns
``0.0`` for a model with no price card because a runtime turn must not fail just because
the provider is unpriceable. A measurement run has the opposite requirement — a silent
``0.0`` would let ``--max-cost-usd`` approve an unbounded spend. This module therefore
answers with ``None`` and the caller refuses to start.
"""

from __future__ import annotations

import contextlib
import io
import json
import math

from dataclasses import dataclass
from pathlib import Path

from palatium_ai.core.finops.pricing import get_tier_model_specs
from palatium_ai.core.logging import get_logger

logger = get_logger(__name__)

#: Tokens are estimated at 4 characters per token when the provider has not answered yet.
#: Coarse on purpose: the ceiling is a guard, not an invoice.
CHARS_PER_TOKEN = 4


class UnpricedModelError(RuntimeError):
    """No authoritative price exists for the model — the run must not start (fail-closed)."""


class CostCeilingExceededError(RuntimeError):
    """The next call would cross ``--max-cost-usd``; refuse before paying for it."""


@dataclass(frozen=True, slots=True)
class ModelPrice:
    """Per-token USD price plus where the number came from (audited in ``meta.json``)."""

    model: str
    input_per_token: float
    output_per_token: float
    source: str


def estimate_tokens(text: str) -> int:
    """Rough prompt-token estimate from character count, never below one token."""
    return max(1, math.ceil(len(text) / CHARS_PER_TOKEN))


def _price_from_tier_registry(model: str) -> ModelPrice | None:
    specs = get_tier_model_specs()
    candidates = (model, f"openai/{model}")
    for candidate in candidates:
        spec = specs.get(candidate)
        if spec is None:
            continue
        prompt_cost = float(spec.get("input_cost_per_token", 0.0))
        completion_cost = float(spec.get("output_cost_per_token", 0.0))
        if prompt_cost <= 0.0 and completion_cost <= 0.0:
            return None
        return ModelPrice(
            model=model,
            input_per_token=prompt_cost,
            output_per_token=completion_cost,
            source="tier_registry",
        )
    return None


def _price_from_litellm(model: str) -> ModelPrice | None:
    """LiteLLM's shipped price table — same source the adapter bills from."""
    try:
        from litellm import get_model_info
    except ImportError:  # pragma: no cover - litellm is a hard dependency in prod
        return None
    try:
        # LiteLLM prints its provider catalogue to stdout when it cannot map a model,
        # which would bury the dry-run table. The answer that matters is the exception.
        with contextlib.redirect_stdout(io.StringIO()):
            info = get_model_info(model)
    except Exception:  # noqa: BLE001 - an unmapped model is a "no price" answer, not a crash
        return None
    prompt_cost = info.get("input_cost_per_token")
    completion_cost = info.get("output_cost_per_token")
    if not isinstance(prompt_cost, int | float) or not isinstance(completion_cost, int | float):
        return None
    if prompt_cost <= 0.0 and completion_cost <= 0.0:
        return None
    return ModelPrice(
        model=model,
        input_per_token=float(prompt_cost),
        output_per_token=float(completion_cost),
        source="litellm",
    )


def resolve_price(model: str, *, overrides: dict[str, ModelPrice] | None = None) -> ModelPrice | None:
    """Return the price for ``model`` or ``None`` when no registry can price it.

    Order: explicit operator override → product tier registry → LiteLLM price table.
    The override wins because the corporate gateway may price an alias that no public
    table knows, and the operator is the only party who can state that number.
    """
    name = model.strip()
    if not name:
        return None
    explicit = (overrides or {}).get(name)
    if explicit is not None:
        return explicit
    return _price_from_tier_registry(name) or _price_from_litellm(name)


def parse_price_overrides(raw: tuple[str, ...]) -> dict[str, ModelPrice]:
    """Parse ``MODEL=INPUT_USD_PER_1M,OUTPUT_USD_PER_1M`` entries from the CLI.

    Raises:
        ValueError: a malformed entry — a half-parsed price would silently under-charge.
    """
    parsed: dict[str, ModelPrice] = {}
    for entry in raw:
        name, separator, spec = entry.partition("=")
        if not separator or not name.strip() or "," not in spec:
            msg = f"--price-override expects 'MODEL=INPUT_PER_1M,OUTPUT_PER_1M', got {entry!r}"
            raise ValueError(msg)
        input_raw, _, output_raw = spec.partition(",")
        try:
            input_per_million = float(input_raw)
            output_per_million = float(output_raw)
        except ValueError as exc:
            msg = f"--price-override numbers are not floats: {entry!r}"
            raise ValueError(msg) from exc
        if input_per_million < 0.0 or output_per_million < 0.0:
            msg = f"--price-override must not be negative: {entry!r}"
            raise ValueError(msg)
        parsed[name.strip()] = ModelPrice(
            model=name.strip(),
            input_per_token=input_per_million / 1_000_000.0,
            output_per_token=output_per_million / 1_000_000.0,
            source="operator_override",
        )
    return parsed


def format_usd(amount: float) -> str:
    """Fixed-notation dollars so a sub-cent estimate is still readable."""
    return f"${amount:.4f}"


@dataclass(slots=True)
class CostLedger:
    """Running spend against a ceiling; refuses before the money is spent."""

    ceiling_usd: float | None
    spent_usd: float = 0.0
    reserved_usd: float = 0.0
    calls: int = 0
    #: Why the ledger refused a call. Agent code wraps LLM errors into ``status=failure``,
    #: so the caller must read this flag instead of trusting the agent status.
    blocked_reason: str | None = None

    def check(self, projected_usd: float) -> None:
        """Raise when the next call would cross the ceiling (fail-closed, before the call)."""
        if self.ceiling_usd is None:
            return
        if self.spent_usd + self.reserved_usd + projected_usd > self.ceiling_usd + 1e-12:
            msg = (
                f"cost ceiling ${self.ceiling_usd:.2f} would be exceeded: "
                f"spent {format_usd(self.spent_usd)}, next call {format_usd(projected_usd)}"
            )
            self.blocked_reason = msg
            raise CostCeilingExceededError(msg)

    def commit(self, actual_usd: float) -> None:
        """Add a paid call to the running total."""
        self.spent_usd += max(0.0, actual_usd)
        self.calls += 1


def write_price_report(path: Path, prices: dict[str, ModelPrice | None]) -> None:
    """Persist the resolved/refused prices so an artifact explains its own ceiling."""
    payload = {
        name: (
            {
                "input_per_token": price.input_per_token,
                "output_per_token": price.output_per_token,
                "source": price.source,
            }
            if price is not None
            else None
        )
        for name, price in prices.items()
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


__all__ = [
    "CHARS_PER_TOKEN",
    "CostCeilingExceededError",
    "CostLedger",
    "ModelPrice",
    "UnpricedModelError",
    "estimate_tokens",
    "format_usd",
    "parse_price_overrides",
    "resolve_price",
    "write_price_report",
]
