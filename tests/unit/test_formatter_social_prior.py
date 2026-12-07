"""A spoken turn sees its own last answer — unwrapped, de-jargoned, clipped, never dropped.

Live defect (2026-11-26): on the second social turn the Formatter had no assistant replica
at all, so it re-greeted in 20/20 runs. The fix is data, not a prompt: the newest answer is
put back into the dialog as a typed ``assistant`` message. Three boundaries are pinned here:

* the attachment/document path is untouched — a file turn must not inherit an old answer;
* a long answer is elided with a measured marker instead of being dropped (a dropped answer
  is the blindness the defect was made of);
* the answer is sanitised: an envelope quoted by the writer is unwrapped, our field names
  are not re-taught to the model (I4/020);
* an answer followed by a newer ask is *not* put back: that answer is material for the
  newer ask, not this turn's thread fact (055).
"""

from __future__ import annotations

from palatium_ai.application.agents.formatter.config import FORMATTER_SOCIAL_PRIOR_MAX_CHARS
from palatium_ai.application.agents.formatter.parsing import build_formatter_dialog_messages
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow

_THREAD = "th-social"
_GREETING = "Привет! Я на связи."
_FENCE = (
    "<<<UNTRUSTED_TOOL_OUTPUT source=attachment:"
    "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa:doc.docx>>>\n"
    "Тело файла.\n"
    "<<<END_UNTRUSTED_TOOL_OUTPUT>>>"
)


def _packet(**overrides: object) -> ContextPacket:
    base: dict[str, object] = {
        "task_id": "t1",
        "user_text": "привет",
        "task_kind": "social_conversation",
        "route": "formatter",
        "route_plan": "reply socially",
        "requires_mcp": False,
        "candidate_capabilities": (),
        "execution_plan": ToolExecutionPlan(
            strategy="format_only",
            requires_tool_call=False,
            rationale="social",
        ),
        "context_summary": "social",
    }
    base.update(overrides)
    return ContextPacket(**base)  # type: ignore[arg-type]


def _window(*turns: tuple[str, str]) -> DialogTurnWindow:
    return DialogTurnWindow(
        thread_id=_THREAD,
        turns=tuple(
            DialogTurn(thread_id=_THREAD, role=role, content=content, seq=index)  # type: ignore[arg-type]
            for index, (role, content) in enumerate(turns)
        ),
        limit=40,
    )


def _task(
    window: DialogTurnWindow,
    *,
    refers_to_prior: bool = False,
    **packet_overrides: object,
) -> FormatterInput:
    return FormatterInput(
        task_id="t1",
        context_packet=_packet(**packet_overrides),
        worker_summary="",
        dialog_window=window,
        refers_to_prior=refers_to_prior,
    )


def test_the_newest_answer_opens_the_thread_for_the_writer() -> None:
    """Turn 2 must see the greeting it already gave, in thread order."""
    messages = build_formatter_dialog_messages(_task(_window(("user", "привет"), ("assistant", _GREETING))))

    assert [message.role for message in messages] == ["user", "assistant"]
    assert messages[-1].content == _GREETING


def test_the_attachment_path_stays_user_only() -> None:
    """A file turn never inherits a previous answer — unchanged by the social fix."""
    messages = build_formatter_dialog_messages(
        _task(
            _window(("user", "что в файле?"), ("assistant", "В файле условия договора.")),
            untrusted_context=_FENCE,
        )
    )

    assert messages
    assert {message.role for message in messages} == {"user"}


def test_a_long_answer_is_elided_not_dropped() -> None:
    """A dropped answer was the defect; an elided one still proves the thread is open."""
    long_answer = "Первое предложение ответа. " + ("подробность " * 400)
    messages = build_formatter_dialog_messages(_task(_window(("user", "привет"), ("assistant", long_answer))))

    kept = [message for message in messages if message.role == "assistant"]
    assert len(kept) == 1, "the answer must survive the budget"
    assert len(kept[0].content) <= FORMATTER_SOCIAL_PRIOR_MAX_CHARS + 20
    assert kept[0].content.startswith("Первое предложение ответа.")
    assert "…[truncated]…" in kept[0].content


def test_a_quoted_envelope_is_unwrapped_and_our_field_names_are_not_re_taught() -> None:
    """The writer may have answered with a fence or with our own payload keys (I4/020)."""
    leaked = f"{_FENCE}\n\nprior_context: прошлый ответ."
    messages = build_formatter_dialog_messages(_task(_window(("user", "привет"), ("assistant", leaked))))

    assert [message.role for message in messages] == ["user", "assistant"]
    answer = messages[-1].content
    assert "<<<" not in answer
    assert "UNTRUSTED_TOOL_OUTPUT" not in answer
    assert "Тело файла." in answer
    assert "prior_context" not in answer


def test_a_document_answer_reaches_a_social_turn_sanitised_and_clipped() -> None:
    """A pasted document answer is still the writer's own voice — but not its plumbing.

    The thread fact is "I already answered about this file", so the prose must survive; the
    envelope, the traffic-grade ``attachment:<uuid>`` reference and our payload keys must
    not be re-taught to the model (I4/020). The answer is also far beyond the spoken
    budget, and a long answer is elided with the measured marker rather than dropped.
    """
    document_answer = (
        "Срок договора — 12 месяцев [1]. "
        f"{_FENCE}\n"
        "12.1. Договор вступает в силу с даты подписания.\n"
        "source_refs: dogovor.pdf\n"
        "prior_context: past answer about the file.\n" + ("Дополнительное условие о пролонгации. " * 40)
    )
    messages = build_formatter_dialog_messages(_task(_window(("user", "что в договоре?"), ("assistant", document_answer))))

    assert [message.role for message in messages] == ["user", "assistant"]
    answer = messages[-1].content
    # Envelope, traffic id and our field names are gone.
    assert "<<<" not in answer
    assert "UNTRUSTED_TOOL_OUTPUT" not in answer
    assert "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa" not in answer
    assert "source_refs" not in answer
    assert "prior_context" not in answer
    # The document's own prose and its citation survive: the writer must still see the topic.
    assert "12 месяцев [1]" in answer
    assert "Договор вступает в силу" in answer
    # Clipped with the marker, never dropped.
    assert len(answer) <= FORMATTER_SOCIAL_PRIOR_MAX_CHARS + 20
    assert "…[truncated]…" in answer


def test_an_answer_followed_by_a_newer_ask_is_not_reinjected() -> None:
    """A stale clarification must not become this turn's job (055)."""
    messages = build_formatter_dialog_messages(
        _task(
            _window(
                ("user", "обращайся ко мне мой хозяин"),
                ("assistant", "В данных нет информации о вашем имени. Напишите его."),
                ("user", "привет"),
            )
        )
    )

    assert {message.role for message in messages} == {"user"}
    assert all("нет информации о вашем имени" not in message.content for message in messages)


def test_prior_bound_social_reads_whole_turns_of_both_roles() -> None:
    """A prior-bound spoken turn reads the dialog itself, not one open-thread fact.

    Collapsing the thread to the user's asks plus a single assistant statement removes
    the assistant side of the exchange the ask refers to, so the answer cannot follow
    what was agreed several turns earlier.
    """
    messages = build_formatter_dialog_messages(
        _task(
            _window(
                ("user", "предложи три названия для отчёта"),
                ("assistant", "«Итоги квартала», «Сводка за период», «Квартальный обзор»."),
                ("user", "первое слишком сухое"),
                ("assistant", "Тогда «Квартал в цифрах»."),
                ("user", "а второй вариант?"),
            ),
            user_text="а второй вариант?",
            refers_to_prior=True,
        )
    )

    roles = [message.role for message in messages]
    assert roles.count("assistant") == 2, "both assistant turns must survive"
    assert any("Сводка за период" in message.content for message in messages)
    assert any("Квартал в цифрах" in message.content for message in messages)
    assert any(message.role == "user" and "слишком сухое" in message.content for message in messages)


def test_prior_bound_social_is_not_filtered_by_content() -> None:
    """No turn is dropped for what it says: a stated fact and its acknowledgement stay."""
    messages = build_formatter_dialog_messages(
        _task(
            _window(
                ("user", "я живу в Минске"),
                ("assistant", "Ты живёшь в Минске."),
                ("user", "о чём мы говорили?"),
            ),
            user_text="о чём мы говорили?",
            refers_to_prior=True,
        )
    )
    assert any(message.role == "user" and "Минске" in message.content for message in messages)
    assert any(message.role == "assistant" and "Минске" in message.content for message in messages)


def test_trailing_slot_question_is_not_thread_state_for_a_history_ask() -> None:
    """prior_window often ends on our own slot question (exclude_trailing_user).

    Live 2026-12-01: identity_reply «Как к тебе обращаться?» sat last with no newer user
    turn *in the window*; social filter kept it; Formatter answered «разговора не было»
    while dialog_turns held the thread. Drop the unanswered slot; keep the spoken spine.
    """
    messages = build_formatter_dialog_messages(
        _task(
            _window(
                ("user", "привет"),
                ("assistant", "Привет! Чем могу помочь?"),
                ("user", "я живу в Минске"),
                ("assistant", "Ты живёшь в Минске."),
                ("user", "как меня зовут?"),
                ("assistant", "Как к тебе обращаться?"),
            ),
            user_text="о чём мы говорили?",
        )
    )

    texts = [message.content for message in messages]
    assert "Как к тебе обращаться?" not in texts
    assert any("привет" in text for text in texts)
    assert any("Минске" in text for text in texts)
    # Statement answers stay — they are the conversation the history ask points at.
    assert any(message.role == "assistant" and "Минске" in message.content for message in messages)


def test_an_answer_that_was_only_a_fence_keeps_its_payload() -> None:
    """The prose inside the envelope is the writer's answer and comes back; the envelope does not."""
    messages = build_formatter_dialog_messages(_task(_window(("user", "привет"), ("assistant", _FENCE))))

    assert all(message.content.strip() for message in messages)
    assert {message.role for message in messages} == {"user", "assistant"}
    assert messages[-1].content == "Тело файла."


def test_a_protocol_only_answer_leaves_no_empty_message() -> None:
    """A header-only resume is plumbing, not speech: nothing is built, no empty replica."""
    resume = "<<<HITL_CHOICE_RESUME kind=quality action_id=1 option_kind=approve>>>"
    messages = build_formatter_dialog_messages(_task(_window(("user", "привет"), ("assistant", resume))))

    assert all(message.content.strip() for message in messages)
    assert {message.role for message in messages} == {"user"}
