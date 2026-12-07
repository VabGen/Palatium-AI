# src/palatium_ai/application/orchestration/writer_tier_guard.py

"""Warn when ``writer_tier_from_policy`` would select mid that is the same upstream as small.

On the current stand ``tier-small`` and ``tier-mid`` both resolve to
``openai/generative-model`` at the same ``api_base`` (ADR 0028 / B battery 2026-12-01).
Flipping the kill-switch then looks like a quality upgrade but is a **no-op**. This
guard logs an error and bumps a metric so that misconfiguration is visible without
blocking boot (ops may still want the wiring live once upstreams diverge).
"""

from __future__ import annotations

import re

from pathlib import Path

from palatium_ai.core.logging import get_logger
from palatium_ai.core.observability.metrics import agent_metrics

logger = get_logger(__name__)

_COMPOSE_DEFAULT = Path(__file__).resolve().parents[4] / "docker-compose.yml"
_MODEL_RE = re.compile(
    r"^\s+TIER_(SMALL|MID)_MODEL:\s*[\"']?([^\"'\s#]+)[\"']?",
    re.MULTILINE,
)
_BASE_RE = re.compile(
    r"^\s+TIER_(SMALL|MID)_API_BASE:\s*[\"']?([^\"'\s#]+)[\"']?",
    re.MULTILINE,
)


def compose_tier_upstreams(compose_text: str) -> dict[str, tuple[str, str]]:
    """Parse LiteLLM tier upstream ``(model, api_base)`` from compose YAML text."""
    models = {match.group(1).lower(): match.group(2) for match in _MODEL_RE.finditer(compose_text)}
    bases = {match.group(1).lower(): match.group(2) for match in _BASE_RE.finditer(compose_text)}
    out: dict[str, tuple[str, str]] = {}
    for name in ("small", "mid"):
        model = models.get(name)
        base = bases.get(name)
        if model is not None and base is not None:
            out[name] = (model, base)
    return out


def writer_tiers_share_upstream(*, compose_text: str) -> bool:
    """True when compose pins small and mid to the same model + api_base expression."""
    upstreams = compose_tier_upstreams(compose_text)
    small = upstreams.get("small")
    mid = upstreams.get("mid")
    if small is None or mid is None:
        return False
    return small == mid


def warn_if_writer_tier_noop(*, compose_path: Path | None = None) -> bool:
    """If the kill-switch is on and upstreams match, error-log + metric. Returns True when noop."""
    from palatium_ai.application.orchestration.policy import writer_tier_from_policy_enabled

    if not writer_tier_from_policy_enabled():
        return False
    path = compose_path or _COMPOSE_DEFAULT
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        # Compose is the SoT for gateway upstream pins; without it we cannot claim identity.
        logger.warning(
            "writer_tier_from_policy.compose_unreadable",
            path=str(path),
            error=type(exc).__name__,
        )
        return False
    if not writer_tiers_share_upstream(compose_text=text):
        return False
    upstreams = compose_tier_upstreams(text)
    small = upstreams["small"]
    logger.error(
        "writer_tier_from_policy.noop_same_upstream",
        model=small[0],
        api_base=small[1],
        detail=(
            "writer_tier_from_policy=true but tier-small and tier-mid share the same "
            "compose upstream; selective mid is a no-op until TIER_MID_MODEL/api_base differ"
        ),
    )
    agent_metrics.record_writer_tier_noop(reason="same_upstream")
    return True


__all__ = [
    "compose_tier_upstreams",
    "warn_if_writer_tier_noop",
    "writer_tiers_share_upstream",
]
