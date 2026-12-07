# src/palatium_ai/presentation/api/routers/skills.py

"""Read-only API for the product procedural-skills catalog (Agent Skills format).

The agent already reads this catalog for JIT context; the Skills surface reads it through
here so a card on screen is exactly a skill ``skill_reference`` can load. A second copy of
the list in the browser (a mock catalog) would drift from disk and offer skills that do not
exist — the bug this endpoint removes.
"""

from __future__ import annotations

import asyncio

from pathlib import Path
from typing import TYPE_CHECKING, Annotated

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile, status
from pydantic import BaseModel, Field

from palatium_ai.core.types.pagination import PAGE_LIMIT_DEFAULT, PAGE_LIMIT_MAX
from palatium_ai.domain.ports.document_parser import DocumentParseError
from palatium_ai.domain.skills.draft import (
    DraftSourceText,
    SkillDraft,
    compose_skill_draft,
    sanitize_description,
    slugify_skill_name,
)
from palatium_ai.domain.skills.lint import lint_skill_markdown, scan_reference_text
from palatium_ai.domain.skills.types import SKILL_CATEGORIES
from palatium_ai.domain.skills.user_skill import (
    MAX_USER_REFERENCE_MD_CHARS,
    MAX_USER_SKILL_MD_CHARS,
    build_user_skill_record,
    merge_skill_summaries,
    read_user_skill_file,
    user_skill_detail,
    user_skill_reference,
    user_skill_summary,
)
from palatium_ai.presentation.resources import get_app_resources
from palatium_ai.presentation.security.deps import get_principal

if TYPE_CHECKING:
    from palatium_ai.domain.ports.document_parser import DocumentParserPort
    from palatium_ai.domain.skills.port import SkillCatalogPort
    from palatium_ai.domain.skills.user_skill import UserSkillRecord, UserSkillStorePort
    from palatium_ai.domain.skills.workspace import SkillWorkspacePort

router = APIRouter()


class SkillCardResponse(BaseModel):
    """One catalog card: name + description are what the agent sees at level 1."""

    name: str
    description: str
    version: str
    has_reference: bool
    #: Declared area; ``None`` = the skill claims none (the UI must not invent one).
    category: str | None = None
    shapes: list[str] = Field(default_factory=list)
    #: False once the user removed it: the card stays listed, the agent stops seeing it.
    installed: bool = True
    #: ``product`` = shipped on disk; ``user`` = authored by this user (stage 3b).
    origin: str = "product"
    #: Non-blocking findings about the stored text (never its content): a phrase that
    #: reads like an instruction to the agent, reported with a line number. Empty for
    #: the shipped catalog, which is not user-editable through this API.
    warnings: list[str] = Field(default_factory=list)


class SkillDraftLimits(BaseModel):
    """Draft intake advertised to the UI (``max_files=0`` = drafting unavailable)."""

    max_files: int = Field(default=0, ge=0)
    max_file_bytes: int = Field(default=0, ge=0)
    #: Lowercase extensions without the dot, in display order.
    extensions: list[str] = Field(default_factory=list)


class SkillListResponse(BaseModel):
    """Envelope for the catalog page; ``count`` is the whole catalog, not the page."""

    items: list[SkillCardResponse]
    count: int
    #: Canonical area vocabulary in display order. The browser labels these ids through
    #: its own translations instead of hardcoding a second copy of the taxonomy.
    categories: list[str] = Field(default_factory=list)
    #: What this deployment can actually turn into a draft. Derived from the wired
    #: parser, so the dialog never promises a format the server would reject.
    draft_limits: SkillDraftLimits = Field(default_factory=lambda: SkillDraftLimits(max_files=0, max_file_bytes=0))


class SkillFileResponse(BaseModel):
    """One file of a skill folder as listed in the detail rail."""

    path: str
    size: int


class SkillReferenceResponse(BaseModel):
    """Level-3 body: ``reference.md`` when present, else the SKILL.md text."""

    name: str
    kind: str
    content: str
    truncated: bool
    #: File the body came from; the tree marks it as selected on open.
    path: str = "SKILL.md"
    #: Every text file of the skill folder — a skill is a directory, not one document.
    files: list[SkillFileResponse] = Field(default_factory=list)


class SkillFileContentResponse(BaseModel):
    """One file body from the skill folder (copy / download / preview)."""

    path: str
    content: str
    truncated: bool


class SkillStateRequest(BaseModel):
    """Body of the install switch; ``installed=False`` removes the skill."""

    installed: bool


class SkillStateResponse(BaseModel):
    """The only writable skill state: installed (default) or removed by this user."""

    name: str
    installed: bool


class SkillSaveRequest(BaseModel):
    """Body of "save this draft as my skill": the folder as the user reviewed it.

    The client sends exactly the two files it previewed; the server re-validates the
    frontmatter and the lint before storing, so a hand-crafted request cannot seed a
    catalog entry whose card disagrees with the body the agent will read.
    """

    name: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=500)
    category: str = Field(default="documents", max_length=32)
    skill_md: str = Field(min_length=1, max_length=MAX_USER_SKILL_MD_CHARS)
    reference_md: str = Field(default="", max_length=MAX_USER_REFERENCE_MD_CHARS)


class SkillUpdateRequest(BaseModel):
    """Body of "edit my skill": the two stored files, re-validated before the row changes.

    The name is not part of the body — it is the path, and the frontmatter must still say
    the same name. A rename is a different operation (and ``skill_reference`` resolves bare
    names), so a typo in the editor cannot move the skill out from under a pinned chip.
    ``reference_md=None`` keeps the stored reference; an explicit ``""`` removes it.
    """

    skill_md: str = Field(min_length=1, max_length=MAX_USER_SKILL_MD_CHARS)
    reference_md: str | None = Field(default=None, max_length=MAX_USER_REFERENCE_MD_CHARS)


#: Extension → media type. The extension decides the parser: a client-declared
#: ``Content-Type`` is attacker-controlled, so it is never the routing key (020).
_DRAFT_MEDIA_TYPES: dict[str, str] = {
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "pdf": "application/pdf",
    "md": "text/markdown",
    "txt": "text/plain",
    "csv": "text/csv",
    "html": "text/html",
}


class SkillDraftSourceResponse(BaseModel):
    """Per-file outcome; a parse failure is listed instead of failing the whole draft."""

    filename: str
    chars: int
    pages: int
    truncated: bool
    error: str | None = None


class SkillDraftResponse(BaseModel):
    """A ready-to-review skill folder. Nothing is written by this endpoint."""

    name: str
    description: str
    category: str
    skill_md: str
    reference_md: str
    lint_ok: bool
    lint_errors: list[str] = Field(default_factory=list)
    sources: list[SkillDraftSourceResponse]
    warnings: list[str] = Field(default_factory=list)


def _draft_parser(request: Request) -> DocumentParserPort:
    """The wired attachment parser is the only reader of untrusted uploads (020)."""
    ports = get_app_resources(request.app).attachment_ports
    if ports is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Skill drafting needs the attachment pipeline (ATTACHMENTS_ENABLED)",
        )
    return ports.document_parser


def _supported_extensions(parser: DocumentParserPort) -> list[str]:
    """Only formats this deployment can parse — a missing extra hides the promise."""
    return [ext for ext, mime in _DRAFT_MEDIA_TYPES.items() if parser.supports(mime)]


def _draft_limits(request: Request) -> SkillDraftLimits:
    """Advertise drafting only when the parser is wired; otherwise the UI hides it."""
    ports = getattr(get_app_resources(request.app), "attachment_ports", None)
    parser: DocumentParserPort | None = getattr(ports, "document_parser", None)
    settings = request.app.state.settings
    if parser is None:
        return SkillDraftLimits()
    return SkillDraftLimits(
        max_files=settings.skills.draft_max_files,
        max_file_bytes=settings.skills.draft_max_file_bytes,
        extensions=_supported_extensions(parser),
    )


async def _read_upload(upload: UploadFile, *, limit: int, filename: str) -> bytes:
    """Read at most ``limit`` bytes; stop as soon as the cap is crossed (no full drain)."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > limit:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"{filename} exceeds the {limit} byte limit",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _upload_name(upload: UploadFile, index: int) -> str:
    """Basename only: a browser never sends a path, but the name reaching logs is ours."""
    raw = Path((upload.filename or "").replace("\\", "/")).name.strip()
    return raw[:200] or f"document-{index}"


def _validate_draft_request(
    *,
    files: list[UploadFile],
    description: str,
    name: str,
    category: str,
    max_files: int,
) -> str:
    """Reject what cannot become a skill before any byte is parsed; return the id."""
    if not files:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Upload at least one document",
        )
    if len(files) > max_files:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"At most {max_files} documents per skill",
        )
    if not sanitize_description(description):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Describe the style the skill should reproduce",
        )
    if category not in SKILL_CATEGORIES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown category: {category}",
        )
    resolved_name = name.strip() or slugify_skill_name(description)
    if not resolved_name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Provide a latin skill name (a-z, 0-9, dash, underscore)",
        )
    return resolved_name


async def _parse_uploads(
    files: list[UploadFile],
    *,
    parser: DocumentParserPort,
    limit: int,
) -> tuple[list[DraftSourceText], list[str]]:
    """Parse each upload; an unreadable file becomes a reported gap, not a lost batch."""
    sources: list[DraftSourceText] = []
    errors: list[str] = []
    for index, upload in enumerate(files, start=1):
        filename = _upload_name(upload, index)
        extension = Path(filename).suffix.lower().lstrip(".")
        mime_type = _DRAFT_MEDIA_TYPES.get(extension)
        if mime_type is None or not parser.supports(mime_type):
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail=f"Unsupported document type: {filename}",
            )
        data = await _read_upload(upload, limit=limit, filename=filename)
        try:
            parsed = await parser.parse(data, mime_type=mime_type, filename=filename)
        except DocumentParseError as exc:
            # One unreadable file must not throw away the others: the user sees which
            # document failed and can retry without re-uploading the whole set.
            errors.append(f"{filename}: {exc}")
            sources.append(DraftSourceText(filename=filename))
            continue
        sources.append(
            DraftSourceText(
                filename=filename,
                text=parsed.flow_text,
                pages=parsed.page_count,
                truncated=parsed.truncated,
            )
        )
    return sources, errors


@router.post("/draft", response_model=SkillDraftResponse)
async def draft_skill(
    request: Request,
    files: Annotated[list[UploadFile] | None, File()] = None,
    description: Annotated[str, Form()] = "",
    name: Annotated[str, Form()] = "",
    category: Annotated[str, Form()] = "documents",
) -> SkillDraftResponse:
    """Turn uploaded documents into a skill folder draft (preview only, no write).

    This is the half of "документ в навык" that needs no approval: parsing the user's own
    bytes and arranging them as ``SKILL.md`` + ``reference.md``. Storing the result in the
    catalog stays behind the HITL write path (ADR-0035).
    """
    get_principal(request)
    settings = request.app.state.settings
    parser = _draft_parser(request)
    uploads = files or []
    resolved_name = _validate_draft_request(
        files=uploads,
        description=description,
        name=name,
        category=category,
        max_files=settings.skills.draft_max_files,
    )
    parsed_sources, parse_errors = await _parse_uploads(
        uploads,
        parser=parser,
        limit=settings.skills.draft_max_file_bytes,
    )
    try:
        draft: SkillDraft = compose_skill_draft(
            name=resolved_name,
            description=description,
            category=category,
            sources=tuple(parsed_sources),
        )
    except ValueError as exc:
        detail = str(exc)
        if parse_errors:
            detail = f"{detail}: " + "; ".join(parse_errors)
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=detail) from exc

    lint = lint_skill_markdown(draft.skill_md, expected_name=draft.name, expected_description=draft.description)
    # The reference text is quoted user material and is never linted as skill content:
    # a document may legitimately contain the words the content lint rejects. It is still
    # scanned for instructions, and a hit is surfaced as a warning (line number only).
    return SkillDraftResponse(
        name=draft.name,
        description=draft.description,
        category=draft.category,
        skill_md=draft.skill_md,
        reference_md=draft.reference_md,
        lint_ok=lint.ok,
        lint_errors=list(lint.errors),
        sources=[
            SkillDraftSourceResponse(
                filename=source.filename,
                chars=source.chars,
                pages=source.pages,
                truncated=source.truncated,
                error=next((err for err in parse_errors if err.startswith(f"{source.filename}:")), None),
            )
            for source in draft.sources
        ],
        warnings=[*draft.warnings, *scan_reference_text(draft.reference_md)],
    )


def _catalog(request: Request) -> SkillCatalogPort:
    """Resolve the wired catalog; an unwired one is a misconfiguration, not a 404."""
    catalog = get_app_resources(request.app).skill_catalog
    if catalog is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Skill catalog is not configured",
        )
    return catalog


def _workspace(request: Request) -> SkillWorkspacePort:
    """Resolve the workspace state store; unwired means "nothing can be removed"."""
    workspace = get_app_resources(request.app).skill_workspace
    if workspace is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Skill workspace is not configured",
        )
    return workspace


async def _disabled_names(request: Request, *, user_id: str, org_id: str | None) -> frozenset[str]:
    """Removed skills for the caller; an unwired store simply means "none removed"."""
    workspace = get_app_resources(request.app).skill_workspace
    if workspace is None:
        return frozenset()
    return await workspace.disabled_names(user_id=user_id, org_id=org_id)


def _user_skill_store(request: Request) -> UserSkillStorePort | None:
    """The caller's own skills (stage 3b); ``None`` on a deployment without the table.

    ``getattr`` because partial resource objects (tests, minimal harnesses) predate the
    field: their absence means "no personal skills", not a misconfiguration.
    """
    return getattr(get_app_resources(request.app), "user_skill_store", None)


def _reference_max_chars(request: Request) -> int:
    """One cap for both sources: a body reads back the same length whether or not it is a row."""
    return int(request.app.state.settings.skills.reference_max_chars)


async def _user_skill_records(request: Request, *, user_id: str) -> tuple[UserSkillRecord, ...]:
    """The caller's rows, or nothing when unwired; a broken read never hides the catalog."""
    store = _user_skill_store(request)
    if store is None:
        return ()
    return tuple(await store.list_skills(user_id=user_id))


@router.post("/", response_model=SkillCardResponse, status_code=status.HTTP_201_CREATED)
async def save_user_skill(body: SkillSaveRequest, request: Request) -> SkillCardResponse:
    """Store a drafted skill as the caller's own (stage 3b).

    This is the explicit half of "документ в навык": the user reviewed the two files and
    pressed save, so the write is their action, not the agent's — no HITL card, and the
    shipped product catalog on disk is never touched. The name is global to the catalog
    (``skill_reference`` resolves a bare name), so a name already shipped is a 409.
    """
    principal = get_principal(request)
    store = _user_skill_store(request)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Personal skills are not configured",
        )
    try:
        record = build_user_skill_record(
            user_id=principal.subject,
            org_id=principal.org_id,
            name=body.name,
            description=body.description,
            category=body.category,
            skill_md=body.skill_md,
            reference_md=body.reference_md,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    lint = lint_skill_markdown(
        record.skill_md,
        expected_name=record.name,
        expected_description=record.description or None,
    )
    if not lint.ok:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="skill lint failed: " + "; ".join(lint.errors),
        )
    product_names = {summary.name for summary in await asyncio.to_thread(_catalog(request).list_summaries)}
    if record.name in product_names:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Skill {record.name!r} already ships with the product catalog",
        )
    saved = await store.upsert_skill(record=record)
    summary = user_skill_summary(saved)
    return SkillCardResponse(
        name=summary.name,
        description=summary.description,
        version=summary.version,
        has_reference=summary.has_reference,
        category=summary.category,
        shapes=list(summary.shapes),
        installed=True,
        origin="user",
        # Warning, not a rejection: a document may legitimately say «не упоминай».
        warnings=list(scan_reference_text(record.reference_md)),
    )


@router.put("/{name}", response_model=SkillCardResponse)
async def update_user_skill(name: str, body: SkillUpdateRequest, request: Request) -> SkillCardResponse:
    """Replace the body of the caller's own skill (Kimi's pencil).

    Only rows the caller authored are writable: a shipped skill is product-wide and lives
    in a read-only image, so editing it here would either lie about the change or require
    the ``skill_manage`` HITL path plus a lock rebuild. A missing row is therefore ``404``,
    not "somehow editable later" — the UI only offers the pencil where this call can work.
    """
    principal = get_principal(request)
    store = _user_skill_store(request)
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Personal skills are not configured",
        )
    existing = await store.get_skill(user_id=principal.subject, name=name)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Skill {name!r} is not one of your own skills",
        )
    try:
        record = build_user_skill_record(
            user_id=principal.subject,
            org_id=principal.org_id,
            name=existing.name,
            # The frontmatter is the card: an empty request description means "keep what
            # the edited body says", never "erase the card".
            description="",
            category=existing.category or "documents",
            skill_md=body.skill_md,
            reference_md=existing.reference_md if body.reference_md is None else body.reference_md,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    lint = lint_skill_markdown(
        record.skill_md,
        expected_name=record.name,
        expected_description=record.description or None,
    )
    if not lint.ok:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="skill lint failed: " + "; ".join(lint.errors),
        )
    saved = await store.upsert_skill(record=record)
    summary = user_skill_summary(saved)
    return SkillCardResponse(
        name=summary.name,
        description=summary.description,
        version=summary.version,
        has_reference=summary.has_reference,
        category=summary.category,
        shapes=list(summary.shapes),
        installed=True,
        origin="user",
        # Warning, not a rejection: a document may legitimately say «не упоминай».
        warnings=list(scan_reference_text(record.reference_md)),
    )


@router.get("/", response_model=SkillListResponse)
async def list_skills(
    request: Request,
    limit: int = Query(default=PAGE_LIMIT_DEFAULT, ge=1, le=PAGE_LIMIT_MAX),
    offset: int = Query(default=0, ge=0),
) -> SkillListResponse:
    """List skill cards for the caller's workspace (product catalog, read-only)."""
    principal = get_principal(request)
    # The port is filesystem-backed (first call scans SKILL.md files, later calls read a
    # cache); a sync scan inside `async def` would stall every other request on the loop.
    summaries = await asyncio.to_thread(_catalog(request).list_summaries)
    # One query for the whole page: the flag must come from the same store the prompt
    # filters on, or a card and the agent disagree about what "installed" means.
    disabled = await _disabled_names(request, user_id=principal.subject, org_id=principal.org_id)
    # Stage 3b: the user's own skills are rows, not files; they join the same list under
    # the same card shape, so the page has one scroll instead of two catalogues.
    own = await _user_skill_records(request, user_id=principal.subject)
    own_summaries = tuple(user_skill_summary(record) for record in own)
    merged = merge_skill_summaries(summaries, own_summaries)
    own_names = {summary.name for summary in own_summaries}
    page = merged[offset : offset + limit]
    return SkillListResponse(
        items=[
            SkillCardResponse(
                name=summary.name,
                description=summary.description,
                version=summary.version,
                has_reference=summary.has_reference,
                category=summary.category,
                shapes=list(summary.shapes),
                installed=summary.name not in disabled,
                origin="user" if summary.name in own_names else "product",
            )
            for summary in page
        ],
        count=len(merged),
        categories=list(SKILL_CATEGORIES),
        draft_limits=_draft_limits(request),
    )


@router.put("/{name}/state", response_model=SkillStateResponse)
async def set_skill_state(name: str, body: SkillStateRequest, request: Request) -> SkillStateResponse:
    """Install (default) or remove one skill for the caller; repeating it is a no-op.

    Two different states share this switch because the page shows one control:

    * a *product* skill is never deleted — removal is an exception row, and "installed"
      means the default (the row is deleted);
    * a *user* skill has no shipped default to restore, so removing it deletes the row.
      "Install" on a row that no longer exists is a no-op, not a resurrection: the body
      is gone, and pretending otherwise would report a skill the agent cannot load.

    A name that is neither is a 404: the table must not collect rows that filter nothing.
    """
    principal = get_principal(request)
    catalog = _catalog(request)
    summaries = await asyncio.to_thread(catalog.list_summaries)
    product_names = {summary.name for summary in summaries}
    store = _user_skill_store(request)
    if name not in product_names:
        if store is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Skill not found")
        existing = await store.get_skill(user_id=principal.subject, name=name)
        if existing is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Skill not found")
        if body.installed:
            return SkillStateResponse(name=name, installed=True)
        await store.delete_skill(user_id=principal.subject, name=name)
        return SkillStateResponse(name=name, installed=False)
    await _workspace(request).set_disabled(
        user_id=principal.subject,
        org_id=principal.org_id,
        name=name,
        disabled=not body.installed,
    )
    return SkillStateResponse(name=name, installed=body.installed)


@router.get("/{name}/files/{file_path:path}", response_model=SkillFileContentResponse)
async def get_skill_file(name: str, file_path: str, request: Request) -> SkillFileContentResponse:
    """Read one listed file of a skill folder; anything unlisted or unsafe is a 404.

    ``path`` is matched against the folder listing (not resolved on its own), so the
    endpoint cannot be used to walk the disk: a traversal spelling simply is not in
    the list. A user skill has exactly two possible files, so the same rule holds.
    """
    principal = get_principal(request)
    body = await asyncio.to_thread(_catalog(request).read_file, name, file_path)
    if body is None:
        store = _user_skill_store(request)
        record = None if store is None else await store.get_skill(user_id=principal.subject, name=name)
        if record is not None:
            body = read_user_skill_file(record, file_path, max_chars=_reference_max_chars(request))
    if body is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Skill file not found")
    return SkillFileContentResponse(path=body.path, content=body.content, truncated=body.truncated)


@router.get("/{name}", response_model=SkillReferenceResponse)
async def get_skill_reference(name: str, request: Request) -> SkillReferenceResponse:
    """Load one skill's body. Unknown or unsafe names are a 404, never a path read."""
    principal = get_principal(request)
    catalog = _catalog(request)
    reference = await asyncio.to_thread(catalog.get_reference, name)
    if reference is None:
        # Stage 3b: the caller's own skill, read under their RLS scope. The API mirrors
        # ``skill_reference`` (product first), so the page and the agent cannot disagree
        # about which body a name means.
        store = _user_skill_store(request)
        record = None if store is None else await store.get_skill(user_id=principal.subject, name=name)
        if record is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Skill not found")
        user_detail = user_skill_detail(record)
        user_reference = user_skill_reference(record, max_chars=_reference_max_chars(request))
        return SkillReferenceResponse(
            name=user_reference.name,
            kind=user_reference.kind,
            content=user_reference.content,
            truncated=user_reference.truncated,
            path=user_reference.path,
            files=[SkillFileResponse(path=file.path, size=file.size) for file in user_detail.files],
        )
    detail = await asyncio.to_thread(catalog.get_detail, name)
    # The UI shows files as stored (frontmatter included, like kimi.ai); the agent keeps
    # the stripped body from ``get_reference`` — one read, two audiences, no drift.
    raw = await asyncio.to_thread(catalog.read_file, name, reference.path)
    return SkillReferenceResponse(
        name=reference.name,
        kind=reference.kind,
        content=raw.content if raw is not None else reference.content,
        truncated=raw.truncated if raw is not None else reference.truncated,
        path=reference.path,
        files=[SkillFileResponse(path=file.path, size=file.size) for file in detail.files] if detail else [],
    )
