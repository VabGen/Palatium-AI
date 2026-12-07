# src/palatium_ai/application/agents/intent_classifier/config.py

"""IntentClassifier AgentConfig (030)."""

from palatium_ai.domain.agents.agent_config import AgentConfig

#: The classifier answers with a small JSON envelope (axes + short reasoning), so its
#: output budget stays far below a generative default. Passing it to ``call_llm`` also
#: shrinks the dynamic per-call timeout, which is linear in ``max_tokens`` (055).
#:
#: 512 was truncating live ``json_schema`` replies (``finish_reason=length`` →
#: ``invalid_json`` → D9-2 ``latency_guard`` blocked the graph retry → ``whole_set``
#: dump). 1024 covers the wire schema with headroom; a one-shot incomplete repair
#: may double once inside the agent (see ``IntentClassifierAgent.run``).
INTENT_CLASSIFIER_MAX_OUTPUT_TOKENS = 1024

#: One local repair after ``finish_reason=length`` / truncated JSON — not a D9-2 graph
#: retry (that path is often blocked by ``latency_guard`` after a long first call).
INTENT_CLASSIFIER_INCOMPLETE_REPAIR_TOKENS = 2048

INTENT_CLASSIFIER_CONFIG = AgentConfig(
    name="intent_classifier",
    role="intent_classifier",
    model_tier="small",
    temperature=0.0,
    allowed_tools=(),
    # Intent gates every hop, so its whole-agent budget is 20 s — not the 60 s it used to
    # inherit — and one attempt only: a retry spends the turn waiting for a label the graph
    # can already route around (a failed classification degrades to the default answer path,
    # 055). The per-call ceiling deliberately equals that budget: on the first turn of
    # 20.11.2026 a 10 s ceiling aborted a cold gateway call (``duration_ms=10198``, empty
    # ``TimeoutError``) and the turn fell through to the degraded path, while the very next
    # warm call needed 7.5 s. With one attempt the ceiling cannot multiply, so the only
    # bound worth having is the one the turn itself enforces.
    timeout_seconds=20,
    llm_call_timeout_seconds=20.0,
    max_retries=1,
    confidence_threshold=0.7,
)
