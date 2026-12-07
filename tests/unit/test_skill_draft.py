# tests/unit/test_skill_draft.py

"""Document → skill draft: deterministic composition and the read-only HTTP surface."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from fastapi import FastAPI
from fastapi.testclient import TestClient

from palatium_ai.domain.ports.document_parser import DocumentParseError, ParsedDocument, ParsedPage
from palatium_ai.domain.skills.draft import (
    REFERENCE_MAX_CHARS,
    DraftSourceText,
    compose_skill_draft,
    sanitize_description,
    slugify_skill_name,
)
from palatium_ai.domain.skills.frontmatter import parse_skill_frontmatter
from palatium_ai.domain.skills.lint import lint_skill_markdown
from palatium_ai.presentation.api.routers import skills
from palatium_ai.presentation.security.principal import AuthPrincipal

_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _source(*, filename: str = "report.docx", text: str = "Revenue grew 12%.\n") -> DraftSourceText:
    return DraftSourceText(filename=filename, text=text, pages=1)


def test_slugify_transliterates_and_stays_a_legal_id() -> None:
    assert slugify_skill_name("Квартальный отчёт по рынку") == "kvartalnyy-otchet-po-rynku"
    assert slugify_skill_name("  Equity   Research!  ") == "equity-research"


def test_slugify_returns_empty_instead_of_inventing_a_name() -> None:
    # A name the user cannot recognise in a prompt is worse than asking for one.
    assert slugify_skill_name("###") == ""
    assert slugify_skill_name("") == ""


def test_sanitize_description_collapses_to_one_line() -> None:
    assert sanitize_description("  reproduce\n the   style  ") == "reproduce the style"
    assert len(sanitize_description("x" * 900)) == 500


def test_compose_builds_a_lint_clean_skill_folder() -> None:
    draft = compose_skill_draft(
        name="equity-research",
        description="Reproduce the house equity-research note style.",
        category="documents",
        sources=(_source(),),
    )

    parsed = parse_skill_frontmatter(draft.skill_md)
    assert parsed.name == "equity-research"
    assert parsed.version == "0.1.0"
    assert parsed.category == "documents"
    assert 'skill_reference(name="equity-research")' in parsed.body
    # The quoted document lives in reference.md, so a description with a colon cannot
    # break the YAML header and the body never carries user text.
    assert "Revenue grew 12%." not in draft.skill_md
    assert "## report.docx" in draft.reference_md
    assert "Revenue grew 12%." in draft.reference_md
    assert draft.reference_md.startswith("# Source documents")
    lint = lint_skill_markdown(
        draft.skill_md,
        expected_name="equity-research",
        expected_description=draft.description,
    )
    assert lint.ok, lint.errors


def test_compose_reports_an_unreadable_file_without_losing_the_others() -> None:
    draft = compose_skill_draft(
        name="brief-style",
        description="Match the brief layout.",
        category="documents",
        sources=(_source(filename="empty.pdf", text="  "), _source(filename="ok.md", text="Body")),
    )

    assert "no text extracted from empty.pdf" in draft.warnings
    assert [source.filename for source in draft.sources] == ["empty.pdf", "ok.md"]
    assert "Body" in draft.reference_md


def test_compose_rejects_a_draft_with_no_extractable_text() -> None:
    with pytest.raises(ValueError, match="no text"):
        compose_skill_draft(
            name="empty-skill",
            description="Nothing to quote.",
            category="documents",
            sources=(_source(text="   "),),
        )


def test_reference_is_capped_once_and_says_so() -> None:
    draft = compose_skill_draft(
        name="long-source",
        description="A very long document.",
        category="documents",
        sources=(_source(text="x" * (REFERENCE_MAX_CHARS + 5_000)),),
    )

    assert len(draft.reference_md) < REFERENCE_MAX_CHARS + 200
    assert "[quoted text truncated at" in draft.reference_md
    assert any("capped at" in warning for warning in draft.warnings)


class _FakeParser:
    """Minimal DocumentParserPort: routes by mime, fails on the ``broken`` payload."""

    def supports(self, mime_type: str) -> bool:
        return mime_type in {"text/markdown", _DOCX_MIME}

    async def parse(self, data: bytes, *, mime_type: str, filename: str) -> ParsedDocument:
        if data == b"broken":
            raise DocumentParseError("cannot read document")
        return ParsedDocument(
            pages=(ParsedPage(number=1, text=data.decode("utf-8", errors="replace")),),
            extraction_source="text_layer",
        )


class _EmptyCatalog:
    """Only what ``GET /`` touches; the draft endpoint itself never reads the catalog."""

    def list_summaries(self) -> tuple[object, ...]:
        return ()


@pytest.fixture()
def draft_client(monkeypatch: pytest.MonkeyPatch) -> TestClient:
    app = FastAPI()
    app.include_router(skills.router, prefix="/api/skills")
    app.state.settings = SimpleNamespace(
        skills=SimpleNamespace(draft_max_files=3, draft_max_file_bytes=1024),
    )
    ports = SimpleNamespace(document_parser=_FakeParser())
    monkeypatch.setattr(
        skills,
        "get_app_resources",
        lambda _app: SimpleNamespace(
            skill_catalog=_EmptyCatalog(),
            skill_workspace=None,
            attachment_ports=ports,
        ),
    )
    monkeypatch.setattr(
        skills,
        "get_principal",
        lambda _req: AuthPrincipal(subject="user-1", org_id="org-1", roles=frozenset({"user"})),
    )
    return TestClient(app)


def _upload(name: str, body: bytes, mime: str = "text/markdown") -> tuple[str, tuple[str, bytes, str]]:
    return ("files", (name, body, mime))


def test_draft_returns_both_files_and_advertised_limits(draft_client: TestClient) -> None:
    response = draft_client.post(
        "/api/skills/draft",
        files=[_upload("note.md", b"# Heading\n\nBody text\n")],
        data={"description": "Match the note style", "name": "note-style"},
    )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["name"] == "note-style"
    assert payload["lint_ok"] is True
    assert "# Source documents" in payload["reference_md"]
    assert "Body text" in payload["reference_md"]
    assert payload["sources"] == [{"filename": "note.md", "chars": 21, "pages": 1, "truncated": False, "error": None}]

    listed = draft_client.get("/api/skills/")
    limits = listed.json()["draft_limits"]
    assert limits == {"max_files": 3, "max_file_bytes": 1024, "extensions": ["docx", "md"]}


def test_draft_derives_the_name_from_a_russian_description(draft_client: TestClient) -> None:
    response = draft_client.post(
        "/api/skills/draft",
        files=[_upload("note.md", "Текст".encode())],
        data={"description": "Отчёт по рынку"},
    )

    assert response.status_code == 200, response.text
    assert response.json()["name"] == "otchet-po-rynku"


def test_draft_reports_a_parse_failure_per_file(draft_client: TestClient) -> None:
    response = draft_client.post(
        "/api/skills/draft",
        files=[_upload("broken.md", b"broken"), _upload("ok.md", b"Good text")],
        data={"description": "Match the style", "name": "mixed"},
    )

    assert response.status_code == 200, response.text
    sources = response.json()["sources"]
    assert sources[0]["error"] == "broken.md: cannot read document"
    assert sources[1]["error"] is None
    assert "no text extracted from broken.md" in response.json()["warnings"]


@pytest.mark.parametrize(
    "files, payload, expected_status",
    (
        ([_upload("note.md", b"x")], {"description": ""}, 422),
        ([_upload("note.md", b"x")], {"description": "ok", "name": "###"}, 422),
        ([_upload("note.md", b"x")], {"description": "ok", "category": "nope"}, 422),
        ([_upload("note.exe", b"x")], {"description": "ok"}, 415),
        ([_upload("note.md", b"x" * 2048)], {"description": "ok"}, 413),
        ([_upload("broken.md", b"broken")], {"description": "ok"}, 422),
    ),
)
def test_draft_rejects_what_it_cannot_serve(
    draft_client: TestClient,
    files: list[tuple[str, tuple[str, bytes, str]]],
    payload: dict[str, str],
    expected_status: int,
) -> None:
    response = draft_client.post("/api/skills/draft", files=files, data=payload)

    assert response.status_code == expected_status, response.text


def test_draft_caps_the_file_count(draft_client: TestClient) -> None:
    response = draft_client.post(
        "/api/skills/draft",
        files=[_upload(f"note-{index}.md", b"x") for index in range(4)],
        data={"description": "ok"},
    )

    assert response.status_code == 422
    assert "At most 3" in response.json()["detail"]


def test_draft_requires_the_attachment_pipeline(monkeypatch: pytest.MonkeyPatch) -> None:
    app = FastAPI()
    app.include_router(skills.router, prefix="/api/skills")
    app.state.settings = SimpleNamespace(
        skills=SimpleNamespace(draft_max_files=3, draft_max_file_bytes=1024),
    )
    monkeypatch.setattr(
        skills,
        "get_app_resources",
        lambda _app: SimpleNamespace(skill_catalog=None, skill_workspace=None, attachment_ports=None),
    )
    monkeypatch.setattr(
        skills,
        "get_principal",
        lambda _req: AuthPrincipal(subject="user-1", org_id=None, roles=frozenset({"user"})),
    )

    response = TestClient(app).post(
        "/api/skills/draft",
        files=[_upload("note.md", b"x")],
        data={"description": "ok"},
    )

    assert response.status_code == 503
