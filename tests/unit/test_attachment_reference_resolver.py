"""AttachmentReferenceResolver — owner/thread scoped resolution before a re-read (020, 070)."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from palatium_ai.application.orchestration.policy import resolver_config
from palatium_ai.application.services.attachment_reference_resolver import (
    AttachmentReferenceResolver,
)
from palatium_ai.domain.attachments.models import Attachment


def _attachment(
    filename: str,
    *,
    user_id: str = "user-1",
    thread_id: str = "thread-1",
    status: str = "ready",
    derived_text_key: str | None = None,
) -> Attachment:
    return Attachment(
        id=uuid4(),
        user_id=user_id,
        thread_id=thread_id,
        filename=filename,
        mime_type="application/pdf",
        size_bytes=1024,
        blob_key=f"attachments/{uuid4().hex}",
        mode="attach",
        status=status,  # type: ignore[arg-type]  # Literal registry (017)
        derived_text_key=derived_text_key,
        created_at=datetime.now(UTC),
    )


class _FakeBlobStore:
    """In-memory derived-text blobs keyed like MinIO."""

    def __init__(self, objects: dict[str, bytes]) -> None:
        self._objects = objects

    async def read_bytes(self, key: str) -> bytes:
        from palatium_ai.domain.ports.blob_store import BlobNotFoundError

        if key not in self._objects:
            raise BlobNotFoundError(key)
        return self._objects[key]


def _derived_blob(text: str) -> bytes:
    from palatium_ai.domain.attachments.content import AttachmentContent, AttachmentScanSummary

    return (
        AttachmentContent(
            scan=AttachmentScanSummary(action="allow"),
            safe_text=text,
            page_count=1,
        )
        .model_dump_json()
        .encode("utf-8")
    )


class _FakeRepository:
    """Stand-in for ``AttachmentRepositoryPort``; records the scoping it was asked for."""

    def __init__(self, rows: list[Attachment]) -> None:
        self._rows = rows
        self.calls: list[tuple[str, str]] = []

    async def list_for_thread(self, thread_id: str, *, user_id: str) -> list[Attachment]:
        self.calls.append((thread_id, user_id))
        return [row for row in self._rows if row.thread_id == thread_id and row.user_id == user_id]


@pytest.mark.asyncio()
async def test_single_ready_file_resolves_for_its_owner_thread() -> None:
    row = _attachment("СФУТ 9.03-2025.pdf")
    repository = _FakeRepository([row])
    resolver = AttachmentReferenceResolver(repository=repository)

    resolution = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="перечитай этот файл")

    assert resolution.status == "resolved"
    assert resolution.attachment_id == row.id
    assert repository.calls == [("thread-1", "user-1")]


@pytest.mark.asyncio()
async def test_another_users_row_is_not_visible() -> None:
    foreign = _attachment("чужой.pdf", user_id="user-2")
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([foreign]))

    resolution = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="перечитай файл")

    assert resolution.status == "no_candidates"
    assert resolution.attachment_id is None


@pytest.mark.asyncio()
async def test_another_threads_row_is_not_visible() -> None:
    other_thread = _attachment("старый.pdf", thread_id="thread-2")
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([other_thread]))

    resolution = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="перечитай файл")

    assert resolution.status == "no_candidates"


@pytest.mark.asyncio()
async def test_rows_that_are_not_readable_are_reported_honestly() -> None:
    """A retention-reclaimed row is not «вы не приложили файл» — it is unavailable."""
    expired = _attachment("СФУТ 9.03-2025.pdf", status="expired")
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([expired]))

    resolution = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="перечитай файл")

    assert resolution.status == "no_candidates"
    assert resolution.reason == "thread_files_not_readable"
    from palatium_ai.domain.policies.file_reference import FileReferencePolicy

    message = FileReferencePolicy.refusal_message(resolution)
    assert "недоступен" in message


@pytest.mark.asyncio()
async def test_indexed_rows_are_readable() -> None:
    indexed = _attachment("индексированный.pdf", status="indexed")
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([indexed]))

    resolution = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="перечитай файл")

    assert resolution.status == "resolved"
    assert resolution.attachment_id == indexed.id


@pytest.mark.asyncio()
async def test_two_files_without_a_named_referent_refuse() -> None:
    rows = [_attachment("a.pdf"), _attachment("b.pdf")]
    resolver = AttachmentReferenceResolver(repository=_FakeRepository(rows))

    resolution = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="перечитай этот файл")

    assert resolution.status == "ambiguous"
    assert resolution.attachment_id is None
    assert set(resolution.candidates) == {"a.pdf", "b.pdf"}


@pytest.mark.asyncio()
async def test_named_file_wins_among_several() -> None:
    target = _attachment("СФУТ 9.03-2025.pdf")
    rows = [target, _attachment("приложение.docx")]
    resolver = AttachmentReferenceResolver(repository=_FakeRepository(rows))

    resolution = await resolver.resolve(
        user_id="user-1",
        thread_id="thread-1",
        hint_text="перечитай СФУТ 9.03-2025 из БД",
    )

    assert resolution.status == "resolved"
    assert resolution.attachment_id == target.id


class _RecordingLogger:
    """Captures structlog-style ``(event, kwargs)`` pairs from the resolver."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict[str, object]]] = []
        self.levels: list[tuple[str, str]] = []

    def warning(self, event: str, **kwargs: object) -> None:
        self.events.append((event, kwargs))
        self.levels.append(("warning", event))

    def debug(self, event: str, **kwargs: object) -> None:
        self.events.append((event, kwargs))
        self.levels.append(("debug", event))

    def info(self, event: str, **kwargs: object) -> None:
        self.events.append((event, kwargs))
        self.levels.append(("info", event))


@pytest.mark.asyncio()
async def test_empty_thread_is_not_a_warning_on_every_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: the per-turn file-name probe logged WARNING on a fresh thread.

    The resolver runs before routing on every ask to catch paraphrased file names, so a
    dialog that holds no files yet (every greeting, every first question) produced a
    ``resolve_failed`` WARNING and drowned the genuine refusals (040).
    """
    import palatium_ai.application.services.attachment_reference_resolver as module

    recorder = _RecordingLogger()
    monkeypatch.setattr(module, "logger", recorder)
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([]))

    resolution = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="привет")

    assert resolution.status == "no_candidates"
    assert resolution.reason == "thread_has_no_files"
    assert ("warning", "attachment_reference.resolve_failed") not in recorder.levels
    assert ("debug", "attachment_reference.resolve_failed") in recorder.levels


@pytest.mark.asyncio()
async def test_missing_thread_is_logged_instead_of_looking_like_an_empty_dialog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression: a thread-less re-read produced ``no_candidates`` with no trace.

    Without the id the resolver cannot select a row at all, so an empty result read
    as "this dialog has no files" and the incident was undebuggable (055).
    """
    import palatium_ai.application.services.attachment_reference_resolver as module

    recorder = _RecordingLogger()
    monkeypatch.setattr(module, "logger", recorder)
    repository = _FakeRepository([_attachment("a.pdf")])
    resolver = AttachmentReferenceResolver(repository=repository)

    resolution = await resolver.resolve(user_id="user-1", thread_id="  ", hint_text="перечитай файл")

    assert resolution.status == "no_candidates"
    assert repository.calls == []  # never queried with a blank scope
    event, fields = recorder.events[0]
    assert event == "attachment_reference.resolve_failed"
    assert fields["reason"] == "thread_id_missing"


@pytest.mark.asyncio()
async def test_unresolved_reference_logs_counts_not_file_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Diagnostics must be actionable without putting user content in logs (020)."""
    import palatium_ai.application.services.attachment_reference_resolver as module

    recorder = _RecordingLogger()
    monkeypatch.setattr(module, "logger", recorder)
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([_attachment("a.pdf"), _attachment("b.pdf")]))

    resolution = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="перечитай этот файл")

    assert resolution.status == "ambiguous"
    event, fields = recorder.events[0]
    assert event == "attachment_reference.resolve_ambiguous"
    assert ("info", "attachment_reference.resolve_ambiguous") in recorder.levels
    assert ("warning", "attachment_reference.resolve_failed") not in recorder.levels
    assert fields["thread_id"] == "thread-1"
    assert fields["reason"] == "several_thread_files"
    assert fields["candidate_count"] == 2
    assert fields["thread_file_count"] == 2
    assert "a.pdf" not in repr(fields)
    assert "b.pdf" not in repr(fields)


@pytest.mark.asyncio()
async def test_metrics_record_the_outcome_kind_without_a_new_metric_name() -> None:
    from palatium_ai.core.observability.metrics import agent_metrics

    resolver = AttachmentReferenceResolver(repository=_FakeRepository([_attachment("a.pdf")]))
    await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="перечитай файл")

    assert (
        agent_metrics.attachment_read_count(
            kind="reference_resolved",
            ocr_applied=False,
            ocr_engine="none",
            ocr_cached=False,
        )
        >= 1
    )


@pytest.mark.asyncio()
async def test_all_requested_resolves_the_whole_set_instead_of_refusing_ambiguity() -> None:
    """«Сравни оба файла» must plan N reads, not a refusal or a single pick."""
    rows = [_attachment("a.pdf"), _attachment("b.pdf")]
    resolver = AttachmentReferenceResolver(repository=_FakeRepository(rows))

    resolution = await resolver.resolve(
        user_id="user-1",
        thread_id="thread-1",
        hint_text="сравни оба файла",
        all_requested=True,
    )

    assert resolution.status == "resolved"
    assert resolution.reason == "all_requested"
    assert resolution.attachment_ids == (rows[0].id, rows[1].id)
    assert resolution.attachment_id == rows[0].id


@pytest.mark.asyncio()
async def test_opaque_filename_resolves_via_derived_text_preview() -> None:
    """Registry + MinIO preview: topical ask finds OCR'd webp among several files."""
    tea = _attachment("ht_1-5.webp", derived_text_key="derived/tea.json")
    contract = _attachment("Договор.docx", derived_text_key="derived/contract.json")
    claim = _attachment("Заявление.docx", derived_text_key="derived/claim.json")
    blob = _FakeBlobStore(
        {
            "derived/tea.json": _derived_blob("Цена на иван-чай улетает в небо. Опт 1500 рублей за килограмм."),
            "derived/contract.json": _derived_blob("ДОГОВОР ОКАЗАНИЯ УСЛУГ № 15/2026"),
            "derived/claim.json": _derived_blob("Заявление об увеличении исковых требований"),
        }
    )
    resolver = AttachmentReferenceResolver(
        repository=_FakeRepository([tea, contract, claim]),
        blob_store=blob,
    )

    resolution = await resolver.resolve(
        user_id="user-1",
        thread_id="thread-1",
        hint_text="Мы что то обсуждали по файлу про иван-чай",
    )

    assert resolution.status == "resolved"
    assert resolution.attachment_id == tea.id
    assert resolution.reason == "content_in_turn_text"


@pytest.mark.asyncio()
async def test_ambiguous_turn_logs_the_ranking_spread_not_the_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SPEC-002 §9: ``score_top``/``score_margin`` explain a card's order (020: no names)."""
    import palatium_ai.application.services.attachment_reference_resolver as module

    recorder = _RecordingLogger()
    monkeypatch.setattr(module, "logger", recorder)
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([_attachment("a.pdf"), _attachment("b.pdf")]))

    resolution = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="перечитай этот файл")

    assert resolution.status == "ambiguous"
    fields = next(payload for event, payload in recorder.events if event == "attachment_reference.resolve")
    # Nothing is named and no active document is known: a genuine 0/0 tie, not a guess.
    assert fields["score_top"] == 0.0
    assert fields["score_margin"] == 0.0
    assert str(fields["policy_version"]).startswith("v")
    assert "a.pdf" not in repr(fields)
    assert "b.pdf" not in repr(fields)


@pytest.mark.asyncio()
async def test_several_content_matches_log_nonzero_score_top(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Sprint E: topical OCR tie must surface score_top > 0 (not a silent 0/0)."""
    import palatium_ai.application.services.attachment_reference_resolver as module

    recorder = _RecordingLogger()
    monkeypatch.setattr(module, "logger", recorder)
    tea_a = _attachment("ht_1-5.webp", derived_text_key="derived/tea_a.json")
    tea_b = _attachment("скан_2.png", derived_text_key="derived/tea_b.json")
    other = _attachment("Заявление.docx", derived_text_key="derived/claim.json")
    blob = _FakeBlobStore(
        {
            "derived/tea_a.json": _derived_blob("Иван-чай: оптовые цены выросли"),
            "derived/tea_b.json": _derived_blob("Иван-чай в рознице подорожал"),
            "derived/claim.json": _derived_blob("Заявление об увеличении исковых требований"),
        }
    )
    resolver = AttachmentReferenceResolver(
        repository=_FakeRepository([tea_a, tea_b, other]),
        blob_store=blob,
    )

    resolution = await resolver.resolve(
        user_id="user-1",
        thread_id="thread-1",
        hint_text="дай информацию из текста файла про иван чай",
    )

    assert resolution.status == "ambiguous"
    assert resolution.reason == "several_content_matches"
    fields = next(payload for event, payload in recorder.events if event == "attachment_reference.resolve")
    assert fields["score_top"] > 0.0
    assert fields["score_margin"] == pytest.approx(0.0)


@pytest.mark.asyncio()
async def test_active_document_breaks_the_tie_in_favour_of_the_current_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A default pick orders the card; it still does not resolve the turn (055)."""
    import palatium_ai.application.services.attachment_reference_resolver as module

    recorder = _RecordingLogger()
    monkeypatch.setattr(module, "logger", recorder)
    older = _attachment("Договор.docx")
    current = _attachment("Заявление.docx")
    repository = _FakeRepository([current, older])
    resolver = AttachmentReferenceResolver(repository=repository)

    resolution = await resolver.resolve(
        user_id="user-1",
        thread_id="thread-1",
        hint_text="перечитай этот файл",
        active_document_id=current.id,
    )

    assert resolution.status == "ambiguous"
    assert resolution.candidates[0] == "Заявление.docx"
    fields = next(payload for event, payload in recorder.events if event == "attachment_reference.resolve")
    assert fields["score_top"] == resolver_config().weights.active_document
    assert fields["score_margin"] == resolver_config().weights.active_document


@pytest.mark.asyncio()
async def test_resolved_turn_does_not_report_a_margin(monkeypatch: pytest.MonkeyPatch) -> None:
    """A resolved decision has no card whose order a spread could explain."""
    import palatium_ai.application.services.attachment_reference_resolver as module

    recorder = _RecordingLogger()
    monkeypatch.setattr(module, "logger", recorder)
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([_attachment("Договор.docx")]))

    resolution = await resolver.resolve(user_id="user-1", thread_id="thread-1", hint_text="О договоре")

    assert resolution.status == "resolved"
    fields = next(payload for event, payload in recorder.events if event == "attachment_reference.resolve")
    assert "score_top" not in fields
    assert "score_margin" not in fields


@pytest.mark.asyncio()
async def test_thread_has_readable_files_reads_the_registry() -> None:
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([_attachment("a.pdf")]))
    assert await resolver.thread_has_readable_files(user_id="user-1", thread_id="thread-1") is True
    empty = AttachmentReferenceResolver(repository=_FakeRepository([]))
    assert await empty.thread_has_readable_files(user_id="user-1", thread_id="thread-1") is False


@pytest.mark.asyncio()
async def test_every_resolve_event_names_the_turn_it_belongs_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """C8b: without ``turn_id`` a resolver line cannot be joined to the turn that caused it."""
    import palatium_ai.application.services.attachment_reference_resolver as module

    recorder = _RecordingLogger()
    monkeypatch.setattr(module, "logger", recorder)
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([_attachment("a.pdf"), _attachment("b.pdf")]))

    await resolver.resolve(
        user_id="user-1",
        thread_id="thread-1",
        hint_text="перечитай этот файл",
        turn_id="turn-42",
    )

    resolve_events = [fields for _event, fields in recorder.events if _event.startswith("attachment_reference.")]
    assert resolve_events, "the resolver must log its outcome"
    assert {fields.get("turn_id") for fields in resolve_events} == {"turn-42"}


@pytest.mark.asyncio()
async def test_a_blank_scope_still_names_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The refusals are exactly the lines an audit reads first: they need the join key too."""
    import palatium_ai.application.services.attachment_reference_resolver as module

    recorder = _RecordingLogger()
    monkeypatch.setattr(module, "logger", recorder)
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([]))

    await resolver.resolve(user_id="user-1", thread_id="  ", hint_text="перечитай файл", turn_id="turn-43")

    event, fields = recorder.events[0]
    assert event == "attachment_reference.resolve_failed"
    assert fields["turn_id"] == "turn-43"


@pytest.mark.asyncio()
async def test_explicit_choice_events_name_the_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The card path resolves before routing; its events still belong to the resumed turn."""
    import palatium_ai.application.services.attachment_reference_resolver as module

    recorder = _RecordingLogger()
    monkeypatch.setattr(module, "logger", recorder)
    resolver = AttachmentReferenceResolver(repository=_FakeRepository([_attachment("a.pdf")]))

    await resolver.resolve_explicit(
        user_id="user-1",
        thread_id="thread-1",
        filename="a.pdf",
        turn_id="turn-44",
    )

    explicit_events = [fields for _event, fields in recorder.events if _event.startswith("attachment_reference.")]
    assert explicit_events
    assert {fields.get("turn_id") for fields in explicit_events} == {"turn-44"}
