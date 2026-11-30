# src/palatium_ai/application/agents/coder/config.py

"""Coder AgentConfig (030)."""

from palatium_ai.domain.agents.agent_config import AgentConfig

# No execution tools: sandbox/code-exec requires HITL + sandboxed runtime (020).
# skill_reference/skill_search are read-only progressive disclosure for procedural
# skills (M6): reference loads a body, search ranks the full index (ADR-0016).
CODER_CONFIG = AgentConfig(
    name="coder",
    role="coder",
    model_tier="mid",
    temperature=0.1,
    allowed_tools=("mcp:platform.skill_reference", "mcp:platform.skill_search"),
    timeout_seconds=90,
    max_retries=2,
    confidence_threshold=0.7,
)
