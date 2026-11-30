"""C9: ``prior_assistant_excerpt`` must be a quote, not the model's own prose.

The audit found one prior branch that no structural gate ever saw: the contextualizer's
excerpt rides to the writer as ``prior_context`` / worker ``previous_answer`` even when
the model composed it instead of quoting the dialog. A paraphrase there is a second
answer written by a model the user never asked — same class as the rewrite that
"replies with the previous answer".

The gate is deterministic and narrow: a whitespace-normalised excerpt must be a verbatim
substring of some dialog turn. Not grounded → the excerpt is dropped and the real last
assistant reply is used (I7 fail-closed: no proof, no passage — never the paraphrase).
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from structlog.testing import capture_logs

from palatium_ai.application.orchestration.nodes import _report_ungrounded_prior_excerpt
from palatium_ai.application.orchestration.selectors import resolved_prior_assistant_content
from palatium_ai.application.orchestration.state import AgentGraphState
from palatium_ai.core.observability.metrics import agent_metrics
from palatium_ai.domain.memory.contextualizer import ContextualizerOutput
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow
from palatium_ai.domain.policies import ContinuityPolicy

if TYPE_CHECKING:
    import pytest

_ASSISTANT_TEXT = "План\n• Завершение встречи (15:00–15:15)\n• Согласование бюджета (15:15–15:30)"
_USER_TEXT = "Составь план встречи"


def _turn(role: str, content: str, seq: int) -> DialogTurn:
    return DialogTurn(
        id=uuid4(),
        thread_id="t-c9",
        role=role,
        content=content,
        seq=seq,
        created_at=datetime.now(UTC),
    )


def _dialog() -> DialogTurnWindow:
    return DialogTurnWindow(
        thread_id="t-c9",
        turns=(_turn("user", _USER_TEXT, 0), _turn("assistant", _ASSISTANT_TEXT, 1)),
        limit=12,
    )


def _ctx(excerpt: str | None) -> ContextualizerOutput:
    return ContextualizerOutput(
        rewritten_query="когда завершится встреча?",
        continuation_kind="answer",
        confidence=0.9,
        refers_to_prior=True,
        prior_assistant_excerpt=excerpt,
        reasoning="anaphora",
    )


def test_a_verbatim_quote_is_forwarded() -> None:
    quote = "Завершение встречи (15:00–15:15)"

    assert ContinuityPolicy.excerpt_is_grounded(quote, _dialog())
    assert ContinuityPolicy.prior_assistant_content(_ctx(quote), _dialog()) == quote


def test_a_paraphrase_is_dropped_and_the_real_turn_is_used() -> None:
    paraphrase = "Встреча закончится примерно в 15:15, бюджет обсудят позже"

    assert not ContinuityPolicy.excerpt_is_grounded(paraphrase, _dialog())
    prior = ContinuityPolicy.prior_assistant_content(_ctx(paraphrase), _dialog())

    assert prior == _ASSISTANT_TEXT, "C9: an ungrounded excerpt must not become prior_context"
    assert paraphrase not in (prior or "")


def test_wrapping_and_indent_do_not_change_a_quote() -> None:
    """The stored turn and the model's copy may differ only in whitespace."""
    quote = "План • Завершение встречи (15:00–15:15)"

    assert ContinuityPolicy.excerpt_is_grounded(quote, _dialog())


def test_an_elided_quote_is_not_a_quote() -> None:
    """«…» is the model's condensation, not dialog text — it cannot be verified."""
    elided = "Завершение встречи … Согласование бюджета"

    assert not ContinuityPolicy.excerpt_is_grounded(elided, _dialog())


def test_a_user_turn_quote_is_grounded() -> None:
    """The prompt allows quoting a USER turn; the gate must not narrow that."""
    assert ContinuityPolicy.excerpt_is_grounded(_USER_TEXT, _dialog())


def test_no_dialog_means_no_passage() -> None:
    """C9 fail-closed: without the window there is no proof, so the excerpt is withheld."""
    assert not ContinuityPolicy.excerpt_is_grounded("Завершение встречи (15:00–15:15)", None)
    assert ContinuityPolicy.prior_assistant_content(_ctx("любой текст"), None) is None


def test_intent_prior_context_is_the_dialog_text_not_the_paraphrase() -> None:
    """The route that matters: what a worker/critic actually receives as prior."""
    paraphrase = "Совещание подходит к концу, бюджет ещё не согласован"
    state = cast(
        "AgentGraphState",
        {
            "contextualization": SimpleNamespace(output=_ctx(paraphrase)),
            "dialog_window": _dialog(),
        },
    )

    prior = resolved_prior_assistant_content(state)

    assert prior == _ASSISTANT_TEXT


def test_the_ungrounded_excerpt_is_measured_without_its_text(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    errors: list[tuple[str, str]] = []
    monkeypatch.setattr(
        agent_metrics,
        "record_error",
        lambda agent_type, error_type: errors.append((agent_type, error_type)),
    )

    with capture_logs() as logs:
        _report_ungrounded_prior_excerpt(
            cast("AgentGraphState", {"task_id": "task-c9"}),
            SimpleNamespace(prior_assistant_excerpt="совещание подходит к концу"),
            _dialog(),
        )

    assert errors == [("context_enricher", "prior_excerpt_not_verbatim")]
    entry = next(log for log in logs if log["event"] == "contextualizer.excerpt_ungrounded")
    assert entry["excerpt_chars"] == len("совещание подходит к концу")
    assert "text" not in entry, "C9: the excerpt is dialog text and must not be logged (020)"


def test_a_grounded_excerpt_is_not_flagged(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[Any] = []
    monkeypatch.setattr(agent_metrics, "record_error", lambda *args: calls.append(args))

    with capture_logs() as logs:
        _report_ungrounded_prior_excerpt(
            cast("AgentGraphState", {"task_id": "task-c9"}),
            SimpleNamespace(prior_assistant_excerpt="Завершение встречи (15:00–15:15)"),
            _dialog(),
        )

    assert calls == []
    assert [log["event"] for log in logs] == []
