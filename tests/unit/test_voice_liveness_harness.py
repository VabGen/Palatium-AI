# tests/unit/test_voice_liveness_harness.py

"""The live voice eval measures the shipped social path, not a look-alike (ADR 0020).

``tests/eval/test_voice_liveness.py`` is nightly-only, so a wiring drift would stay
invisible until the paid run — and would look like «the model answers badly» instead of
«the eval stopped feeding the writer». This pin decodes the eval's own ``AgentInput``
back into ``FormatterInput`` and checks the three facts the rubric relies on: the row is
social (so the writer composes instead of reformatting), no worker draft exists (so the
answer is not an echo), and ``KNOWN FACTS``/``ADDRESS FORMALITY`` arrive as the graph
sends them.

No LLM, no network: this is a transport test, not a liveness test.
"""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.formatter.parsing import decode_formatter_input
from palatium_ai.application.orchestration.agent_bridge import formatter_to_agent_input
from palatium_ai.domain.turn.state import AddressFormality
from tests.eval.test_voice_liveness import _CASES, _Case, _formatter_input


@pytest.mark.parametrize("case", _CASES, ids=[item.case_id for item in _CASES])
def test_the_eval_input_is_the_live_social_row(case: _Case) -> None:
    agent_input = formatter_to_agent_input(
        _formatter_input(case),
        trace_id="trace-voice-liveness",
        thread_id=f"voice-liveness-{case.case_id}",
    )

    decoded = decode_formatter_input(agent_input.context)

    assert decoded.context_packet.task_kind == "social_conversation"
    assert not (decoded.worker_summary or "").strip(), "a worker draft would make the writer reformat, not answer"
    assert decoded.turn_state is not None
    assert decoded.turn_state.address_formality == case.formality
    names = [fact.value for fact in decoded.profile_facts if fact.slot == "user.preferred_name"]
    assert names == ([case.user_name] if case.user_name else []), "KNOWN FACTS must carry exactly the eval's fact"


def test_the_register_set_covers_both_variants() -> None:
    """A rubric that only sees one register cannot prove that register is kept."""
    seen: set[AddressFormality] = {case.formality for case in _CASES}
    assert {"informal", "formal"} <= seen
