"""Formatter LLM payload — minimal final_text path (065)."""

from __future__ import annotations

from palatium_ai.application.agents.formatter.config import FORMATTER_ATTACHMENT_MAX_CHARS
from palatium_ai.application.agents.formatter.parsing import (
    build_formatter_dialog_messages,
    build_formatter_user_message,
    build_formatter_user_payload,
    formatter_attachment_stats,
)
from palatium_ai.domain.agents.context_packet import ContextPacket
from palatium_ai.domain.agents.formatter import FormatterInput
from palatium_ai.domain.mcp.models import ToolExecutionPlan
from palatium_ai.domain.memory.turns import DialogTurn, DialogTurnWindow


def _packet(**overrides: object) -> ContextPacket:
    base: dict[str, object] = {
        "task_id": "t1",
        "user_text": "summarize",
        "task_kind": "knowledge_request",
        "route": "researcher",
        "route_plan": "research then format",
        "requires_mcp": False,
        "candidate_capabilities": (),
        "execution_plan": ToolExecutionPlan(
            strategy="retrieve_then_reason",
            requires_tool_call=False,
            rationale="research",
        ),
        "context_summary": "A" * 2_000,
    }
    base.update(overrides)
    return ContextPacket(**base)  # type: ignore[arg-type]


def test_minimal_payload_with_source_omits_dialog_dumps_and_attachment() -> None:
    """Worker final_text is SoT — do not re-dump attachment fences (065 / latency)."""
    fence = (
        "<<<UNTRUSTED_TOOL_OUTPUT source=attachment:"
        "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa:doc.docx>>>\n" + ("BODY " * 2_000) + "\n<<<END_UNTRUSTED_TOOL_OUTPUT>>>"
    )
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(untrusted_context=fence),
        worker_summary="Worker answer body.",
        critic_summary="C" * 2_000,
        requires_review=False,
        memory_hints=("меня зовут Гена",),
    )
    payload = build_formatter_user_payload(task)
    assert payload["final_text"] == "Worker answer body."
    assert payload["task_kind"] == "knowledge_request"
    # Single structure-free paragraph → shape-preserving hint (never icon sections).
    assert payload["style_hint"] == "plain_text"
    assert "dialog_history" not in payload
    # Worker draft is SoT: the turn carries no dialog messages either (SPEC-003 §5).
    assert build_formatter_dialog_messages(task) == ()
    assert "attached_files" not in payload
    assert "critic_summary" not in payload
    assert "context_summary" not in payload
    assert "worker_summary" not in payload
    facts = str(payload["user_facts"])
    assert "меня зовут Гена" in facts
    # Provenance label: facts are about the user, never assistant self-identity.
    assert facts.startswith("About the user (not the assistant):")
    # LLM-facing payload must not teach the model our internal field names: the
    # model mirrors them into user prose and HITL card labels (055, 020).
    assert "attachment_context" not in payload
    assert "memory_hints" not in payload
    assert "prior_context" not in payload


def test_no_source_keeps_clipped_attachment_and_message_history() -> None:
    turns = tuple(
        DialogTurn(
            thread_id="th1",
            role="user" if i % 2 == 0 else "assistant",
            content=("turn-" + str(i) + "-") * 200,
            seq=i,
        )
        for i in range(8)
    )
    fat = "X" * (FORMATTER_ATTACHMENT_MAX_CHARS + 500)
    fence = (
        "<<<UNTRUSTED_TOOL_OUTPUT source=attachment:"
        "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa:doc.docx>>>\n"
        f"{fat}\n<<<END_UNTRUSTED_TOOL_OUTPUT>>>"
    )
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(
            task_kind="social_conversation",
            route="formatter",
            untrusted_context=fence,
        ),
        worker_summary="",
        dialog_window=DialogTurnWindow(thread_id="th1", turns=turns),
    )
    payload = build_formatter_user_payload(task)
    # Social without worker: empty final_text (compose reply), stimulus in user_text.
    assert payload["final_text"] == ""
    assert payload["style_hint"] == "social_reply"
    # История больше не поле пейлоада — она приходит живыми репликами.
    assert "dialog_history" not in payload
    assert payload["user_text"] == "summarize"
    assert "attached_files" in payload
    assert len(str(payload["attached_files"])) <= FORMATTER_ATTACHMENT_MAX_CHARS + 40

    messages = build_formatter_dialog_messages(task)
    assert messages, "social turn without a worker draft needs the prior turns"
    # Fresh file ask: assistant turns stripped; overflow may be extractive system/compaction (I23).
    assert all(message.role != "assistant" for message in messages)
    assert all("…" not in message.content for message in messages), "I5: no mid-message cut"
    assert any(message.role in {"user", "system"} for message in messages)
    assert sum(len(message.content) for message in messages) <= 12_000


def test_social_greeting_does_not_echo_user_as_final_text() -> None:
    """Regression: social format_only must not present user_text as the answer body."""
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(
            user_text="привет",
            task_kind="social_conversation",
            route="formatter",
            route_plan="reply socially",
            execution_plan=ToolExecutionPlan(
                strategy="format_only",
                requires_tool_call=False,
                rationale="social",
            ),
            context_summary="social",
        ),
        worker_summary="",
    )
    payload = build_formatter_user_payload(task)
    assert payload["final_text"] == ""
    assert payload["user_text"] == "привет"
    assert payload["style_hint"] == "social_reply"
    assert payload["task_kind"] == "social_conversation"


def test_knowledge_empty_worker_does_not_echo_user_as_final_text() -> None:
    """Regression (2026-11-11): failed researcher must not make Formatter echo the ask."""
    ask = "сколько планет в солнечной системе?"
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(
            user_text=ask,
            task_kind="knowledge_request",
            route="researcher",
        ),
        worker_summary="",
    )
    payload = build_formatter_user_payload(task)
    assert payload["final_text"] == ""
    assert payload["user_text"] == ask


def test_social_with_worker_draft_presents_worker() -> None:
    """If a draft already exists, social still formats that prose (no empty strip)."""
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(
            user_text="привет",
            task_kind="social_conversation",
            route="formatter",
        ),
        worker_summary="Здравствуйте! Чем могу помочь?",
    )
    payload = build_formatter_user_payload(task)
    assert payload["final_text"] == "Здравствуйте! Чем могу помочь?"
    assert payload["style_hint"] == "plain_text"
    # The ask travels with the draft: the writer must know what it is answering even
    # when the worker already provided the body (live 2026-11-25: follow-ups were
    # answered as if the thread had just started).
    assert payload["user_text"] == "привет"


def test_a_worker_draft_turn_still_sees_the_thread_it_answers() -> None:
    """A source turn keeps the ask and the prior turns — content, not just the draft."""
    turns = (
        DialogTurn(thread_id="th1", role="user", content="Сравни два договора по срокам.", seq=0),
        DialogTurn(thread_id="th1", role="assistant", content="Сроки: 30 и 45 дней.", seq=1),
        DialogTurn(thread_id="th1", role="user", content="А что со штрафами?", seq=2),
    )
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(user_text="А что со штрафами?"),
        worker_summary="Штраф за просрочку — 0,1% за день, но не более 10% суммы.",
        dialog_window=DialogTurnWindow(thread_id="th1", turns=turns),
    )
    payload = build_formatter_user_payload(task)
    assert payload["final_text"].startswith("Штраф за просрочку")
    assert payload["user_text"] == "А что со штрафами?"

    messages = build_formatter_dialog_messages(task)
    assert messages, "a source turn must still see what the thread was about"
    assert {"user", "assistant"} <= {message.role for message in messages}
    assert any("Сравни два договора" in message.content for message in messages)


def test_prior_bound_file_followup_keeps_assistant_history() -> None:
    """Alive dialog hold: sticky fence + «а что со штрафами?» must still see the prior analysis."""
    fence = (
        "<<<UNTRUSTED_TOOL_OUTPUT source=attachment:"
        "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa:dogovor.pdf>>>\n"
        "тело договора\n<<<END_UNTRUSTED_TOOL_OUTPUT>>>"
    )
    turns = (
        DialogTurn(thread_id="th1", role="user", content="Разбери договор.", seq=0),
        DialogTurn(
            thread_id="th1",
            role="assistant",
            content="## Сроки\n\n12 месяцев.\n\n## Штрафы\n\n0,1% за день.",
            seq=1,
        ),
        DialogTurn(thread_id="th1", role="user", content="А что со штрафами?", seq=2),
    )
    fresh = FormatterInput(
        task_id="t1",
        context_packet=_packet(user_text="Разбери договор.", untrusted_context=fence),
        worker_summary="## Сроки\n\n12 месяцев.",
        dialog_window=DialogTurnWindow(thread_id="th1", turns=turns[:1]),
        refers_to_prior=False,
    )
    follow = FormatterInput(
        task_id="t2",
        context_packet=_packet(user_text="А что со штрафами?", untrusted_context=fence),
        worker_summary="Штраф — 0,1% за день.",
        dialog_window=DialogTurnWindow(thread_id="th1", turns=turns),
        refers_to_prior=True,
    )
    fresh_messages = build_formatter_dialog_messages(fresh)
    assert {message.role for message in fresh_messages} == {"user"}

    follow_messages = build_formatter_dialog_messages(follow)
    assert {"user", "assistant"} <= {message.role for message in follow_messages}
    assert any("0,1% за день" in message.content for message in follow_messages)


def test_a_long_prior_answer_does_not_erase_the_thread() -> None:
    """One oversized answer must not leave the writer with an empty history (I5/I23)."""
    turns = (
        DialogTurn(thread_id="th1", role="user", content="Разбери договор поставки.", seq=0),
        DialogTurn(thread_id="th1", role="assistant", content="X" * 5_000, seq=1),
        DialogTurn(thread_id="th1", role="user", content="Теперь про штрафы.", seq=2),
    )
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(user_text="Теперь про штрафы."),
        worker_summary="Штраф — 0,1% за день.",
        dialog_window=DialogTurnWindow(thread_id="th1", turns=turns),
    )
    messages = build_formatter_dialog_messages(task)
    assert messages
    # Overflow → extractive compaction (I23) or user spine — never an empty window.
    joined = "\n".join(message.content for message in messages)
    assert "Разбери договор поставки" in joined or "Теперь про штрафы" in joined
    assert all("…" not in message.content for message in messages), "I5: no mid-message cut"


def test_content_transform_uses_prior_answer_as_target_and_drops_hints() -> None:
    """Regression: «перепиши ответ короче» composed «Сравнение файлов».

    Without a worker draft the composer must transform the prior answer, not the ask,
    and remembered topics must not ride along (055, 060).
    """
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(
            user_text="перепиши ответ на обращение более короткое",
            task_kind="knowledge_request",
        ),
        worker_summary="",
        prior_context="Уважаемая Татьяна Васильевна! Ответ на ваше обращение рассмотрен.",
        transformation="shorten",
        memory_hints=("привет я геннадий а ты", "сравни файлы"),
        memory_hint_kinds=("fact", "fact"),
    )
    payload = build_formatter_user_payload(task)
    assert payload["transformation"] == "shorten"
    assert payload["final_text"].startswith("Уважаемая Татьяна Васильевна!")
    assert "user_facts" not in payload
    assert "Сравнение файлов" not in str(payload)


def test_user_message_is_xml_wrapped() -> None:
    msg = build_formatter_user_message({"final_text": "hi", "style_hint": "brand_sections_icons"})
    assert msg.startswith("<formatter_input>")
    assert msg.endswith("</formatter_input>")
    assert '"final_text": "hi"' in msg


def _fence(attachment_id: str, filename: str, body: str) -> str:
    return f"<<<UNTRUSTED_TOOL_OUTPUT source=attachment:{attachment_id}:{filename}>>>\n{body}\n<<<END_UNTRUSTED_TOOL_OUTPUT>>>"


def test_two_uploads_keep_both_fence_headers_under_budget() -> None:
    """Regression (055/065): the second upload must not vanish from the payload.

    Live symptom this reproduces: two scanned PDFs uploaded, format_only turn, and the
    answer said "only «Скан_2_Приложение.pdf» is available — upload the second file".
    Cause: head+tail clip on the joined fence dropped the second fence header while
    leaving an unlabeled text tail, so the model read one document.
    """
    fence_a = _fence("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "Скан_2_Приложение.pdf", "A" * 4_000)
    fence_b = _fence("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb", "Скан_1_Приложение.pdf", "B" * 4_000)
    joined = f"{fence_a}\n\n{fence_b}"
    assert len(joined) > FORMATTER_ATTACHMENT_MAX_CHARS

    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(
            task_kind="response_formatting",
            route="formatter",
            route_plan="format the uploaded documents",
            untrusted_context=joined,
        ),
        worker_summary="",
    )
    payload = build_formatter_user_payload(task)
    delivered = str(payload["attached_files"])

    assert len(delivered) <= FORMATTER_ATTACHMENT_MAX_CHARS
    assert delivered.count("<<<UNTRUSTED_TOOL_OUTPUT") == 2
    assert delivered.count("<<<END_UNTRUSTED_TOOL_OUTPUT>>>") == 2
    assert "Скан_2_Приложение.pdf" in delivered
    assert "Скан_1_Приложение.pdf" in delivered
    # Body loss stays explicit — never a silent cut (020, 065).
    assert "truncated" in delivered

    stats = formatter_attachment_stats(task, payload)
    assert stats["attachment_fences"] == 2
    assert stats["attachment_fence_chars"] == len(joined)
    assert stats["attachment_payload_chars"] == len(delivered)
    assert stats["attachment_budget_trimmed"] is True


def test_attachment_stats_separate_by_design_omission_from_trim() -> None:
    """Worker draft is SoT → the fence is omitted on purpose, not trimmed (065)."""
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(
            untrusted_context=_fence("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa", "doc.docx", "B" * 4_000),
        ),
        worker_summary="Worker answer body.",
    )
    payload = build_formatter_user_payload(task)
    assert "attached_files" not in payload

    stats = formatter_attachment_stats(task, payload)
    assert stats["attachment_fences"] == 1
    assert stats["attachment_payload_chars"] == 0
    assert stats["attachment_budget_trimmed"] is False


def test_social_keeps_short_prior_ack_after_newer_ask() -> None:
    """Short «Понял, Name.» stays as thread state; social must not be name-blind (alive)."""
    window = DialogTurnWindow(
        thread_id="th-social",
        turns=(
            DialogTurn(thread_id="th-social", role="user", content="я живу в Минске", seq=0),
            DialogTurn(
                thread_id="th-social",
                role="assistant",
                content="Понял, Геннадий.",
                seq=1,
            ),
            DialogTurn(thread_id="th-social", role="user", content="как дела?", seq=2),
        ),
        limit=12,
    )
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(
            user_text="как дела?",
            task_kind="social_conversation",
            route="formatter",
            route_plan="social",
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="social",
            ),
        ),
        worker_summary="",
        dialog_window=window,
    )
    messages = build_formatter_dialog_messages(task)
    assert messages
    assert any(m.role == "assistant" and "Понял, Геннадий" in m.content for m in messages)
    assert any(m.role == "user" and "как дела?" in m.content for m in messages)


def test_social_synthesis_strips_assistant_clarification_agendas() -> None:
    """«привет» must not inherit a prior assistant name-clarification as the job (055)."""
    window = DialogTurnWindow(
        thread_id="th-social",
        turns=(
            DialogTurn(thread_id="th-social", role="user", content="обращайся ко мне мой хозяин", seq=0),
            DialogTurn(
                thread_id="th-social",
                role="assistant",
                content="В предоставленных данных нет информации о вашем имени. Напишите его.",
                seq=1,
            ),
            DialogTurn(thread_id="th-social", role="user", content="привет", seq=2),
        ),
        limit=12,
    )
    task = FormatterInput(
        task_id="t1",
        context_packet=_packet(
            user_text="привет",
            task_kind="social_conversation",
            route="formatter",
            route_plan="social",
            execution_plan=ToolExecutionPlan(
                strategy="reason_only",
                requires_tool_call=False,
                rationale="social",
            ),
        ),
        worker_summary="",
        dialog_window=window,
        memory_hints=("обращаться «мой хозяин»", "проверь законодательству РБ"),
        memory_hint_kinds=("preference", "fact"),
    )
    payload = build_formatter_user_payload(task)
    assert payload["style_hint"] == "social_reply"
    messages = build_formatter_dialog_messages(task)
    # Прежний ответ-уточнение ассистента не становится задачей этого хода (055).
    assert messages
    assert {message.role for message in messages} == {"user"}
    assert all("нет информации о вашем имени" not in message.content for message in messages)
    assert any("обращайся ко мне мой хозяин" in message.content for message in messages)
    facts = str(payload.get("user_facts", ""))
    assert "мой хозяин" in facts
    assert "законодательству" not in facts


def test_phatic_opening_reaches_the_payload_only_for_a_phatic_turn() -> None:
    """The thread fact is a server value: present for small talk, absent elsewhere."""
    social = FormatterInput(
        task_id="t1",
        context_packet=_packet(task_kind="social_conversation"),
        phatic_opening="prior",
    )
    assert build_formatter_user_payload(social)["phatic_opening"] == "prior"

    knowledge = FormatterInput(task_id="t1", context_packet=_packet(), phatic_opening="prior")
    assert "phatic_opening" not in build_formatter_user_payload(knowledge)

    unknown = FormatterInput(task_id="t1", context_packet=_packet(task_kind="social_conversation"))
    assert "phatic_opening" not in build_formatter_user_payload(unknown)
