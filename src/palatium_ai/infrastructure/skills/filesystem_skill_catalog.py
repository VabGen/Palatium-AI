# src/palatium_ai/infrastructure/skills/filesystem_skill_catalog.py

"""Filesystem SkillCatalogPort — progressive disclosure for L5 procedural skills."""

from __future__ import annotations

import shutil

from collections.abc import (
    Collection,
    Sequence,
    Set as AbstractSet,
)
from pathlib import Path, PurePosixPath

from palatium_ai.core.logging import get_logger
from palatium_ai.domain.skills.frontmatter import is_safe_skill_name, parse_skill_frontmatter
from palatium_ai.domain.skills.product_lock import (
    load_product_lock,
    remove_lock_entry,
    upsert_lock_entry,
    write_product_lock,
)
from palatium_ai.domain.skills.select import CATALOG_OVERFLOW_MARK, SkillEntry, rank_skill_entries
from palatium_ai.domain.skills.types import (
    SkillCategory,
    SkillDetail,
    SkillFile,
    SkillFileContent,
    SkillReference,
    SkillSummary,
)
from palatium_ai.domain.skills.user_skill import merge_skill_summaries
from palatium_ai.domain.types.axes import ResponseShape

logger = get_logger(__name__)

_CATALOG_HEADER = "Procedural skills (call skill_reference for details):"
#: Description caps tried in order once the full lines do not fit the budget. Compression
#: keeps *every* skill selectable (the selector reads name + description); dropping the
#: tail instead would make a skill invisible for the whole process — a silent capability
#: loss that no metric would show (2026-11-21).
_CLIP_LADDER: tuple[int, ...] = (160, 120, 90, 70, 50, 40)
#: Budget is spent relevance-first: an entry the turn's ask does not touch keeps only the
#: opening words of its description — enough to recognize the domain ("Нужен протокол
#: совещания…"), small enough that sixty of them cost less than one rich entry. The
#: selector reads the same scorer, so a stub can never outrank a rich description
#: (ADR-0015). Sizing: a 4000-char catalog holds ~60 rows at ~24 chars of stub each and
#: still leaves room for the two entries the ask can actually reach.
_IRRELEVANT_CAP = 24
#: Room reserved for the overflow line when even the shortest compression does not fit.
_OVERFLOW_RESERVE = 80
_OVERFLOW_LINE = (
    f"- {CATALOG_OVERFLOW_MARK}{{dropped}} more skills omitted by catalog budget; "
    "raise SKILLS_CATALOG_MAX_CHARS or split SKILLS_ROOTS"
)
#: Detail-tree caps: a skill is a small folder, so a huge tree means "not a skill".
_MAX_FILES = 200
#: Reader cap, not a listing cap: a file above this is data, not instructions.
_MAX_FILE_BYTES = 256_000


class FilesystemSkillCatalog:
    """Scan ``SKILL.md`` trees; summaries for JIT, body + ``reference.md`` on demand.

    Index is cached until ``invalidate_index`` / ``upsert_skill`` / ``delete_skill``.
    Manual edits outside ``skill_manage`` still need a process restart (or invalidate).
    """

    def __init__(
        self,
        roots: tuple[str, ...] | list[str],
        *,
        reference_max_chars: int = 12_000,
        base_dir: Path | None = None,
        product_lock_path: str | Path | None = None,
        write_root: str | None = None,
    ) -> None:
        self._roots = tuple(str(r).strip() for r in roots if str(r).strip())
        self._reference_max_chars = max(500, int(reference_max_chars))
        self._base = (base_dir or Path.cwd()).resolve()
        self._by_name: dict[str, _SkillFiles] | None = None
        lock_raw = product_lock_path or "skills/procedural/skills-lock.json"
        lock_path = Path(str(lock_raw))
        self._lock_path = (self._base / lock_path).resolve() if not lock_path.is_absolute() else lock_path.resolve()
        # Writes confined to the first root (or explicit write_root).
        wr = (write_root or (self._roots[0] if self._roots else "skills/procedural")).strip()
        wr_path = Path(wr)
        self._write_root = (self._base / wr_path).resolve() if not wr_path.is_absolute() else wr_path.resolve()

    def list_summaries(self) -> tuple[SkillSummary, ...]:
        index = self._ensure_index()
        return tuple(
            SkillSummary(
                name=name,
                description=entry.description,
                version=entry.version,
                has_reference=entry.reference_path is not None,
                shapes=entry.shapes,
                category=entry.category,
            )
            for name, entry in sorted(index.items(), key=lambda item: item[0])
        )

    def get_reference(self, name: str) -> SkillReference | None:
        """Level-3 payload: the ``SKILL.md`` body, then ``reference.md`` when it exists.

        Why both, body first: the body states the rules (what to do, what never to do) and
        the reference holds the worked detail. Serving the reference *instead of* the body
        made every rule that lived in the body unreachable — the in-turn hydration truncates
        this value to the first few thousand characters, so whatever comes second is the
        part the model never reads. Body-first also keeps the existing shape: a skill
        without a reference is exactly its body, as before.
        """
        safe = name.strip()
        if not is_safe_skill_name(safe):
            return None
        entry = self._ensure_index().get(safe)
        if entry is None:
            return None
        path = entry.reference_path or entry.skill_path
        kind = "reference" if entry.reference_path is not None else "skill_body"
        try:
            raw = path.read_text(encoding="utf-8")
        except OSError as exc:
            logger.warning("skill_catalog.read_failed", name=safe, error=str(exc))
            return None
        content = _body_of(raw) if entry.reference_path is None else _body_first(entry.skill_path, raw)
        truncated = len(content) > self._reference_max_chars
        if truncated:
            content = content[: self._reference_max_chars]
        return SkillReference(
            name=safe,
            kind=kind,
            content=content,
            truncated=truncated,
            path=path.name,
        )

    def get_detail(self, name: str) -> SkillDetail | None:
        """Card + every file of the skill folder (the UI's ``Файлы`` tree)."""
        safe = name.strip()
        if not is_safe_skill_name(safe):
            return None
        entry = self._ensure_index().get(safe)
        if entry is None:
            return None
        return SkillDetail(
            name=safe,
            description=entry.description,
            version=entry.version,
            category=entry.category,
            shapes=entry.shapes,
            files=_list_skill_files(entry.skill_path.parent),
        )

    def read_file(self, name: str, path: str) -> SkillFileContent | None:
        """Read one *listed* text file; anything else is ``None`` (a 404 upstream).

        Membership in the listing is the guard, not a second path check: a path that is
        not in ``get_detail().files`` cannot be read even if it exists (lock files,
        hidden files, binaries), so the endpoint cannot become a directory browser.
        """
        detail = self.get_detail(name)
        if detail is None:
            return None
        rel = path
        if not any(file.path == rel for file in detail.files):
            return None
        entry = self._ensure_index().get(name.strip())
        if entry is None:
            return None
        target = entry.skill_path.parent / PurePosixPath(rel)
        if not _path_under_root(target, entry.skill_path.parent):
            return None
        try:
            size = target.stat().st_size
        except OSError:
            return None
        if size > _MAX_FILE_BYTES:
            return None
        try:
            content = target.read_text(encoding="utf-8")
        except OSError, UnicodeDecodeError:
            return None
        truncated = len(content) > self._reference_max_chars
        if truncated:
            content = content[: self._reference_max_chars]
        return SkillFileContent(path=rel, content=content, truncated=truncated)

    def format_catalog(
        self,
        *,
        max_chars: int,
        query: str = "",
        exclude: AbstractSet[str] = frozenset(),
        extra_summaries: Sequence[SkillSummary] = (),
        pinned: Sequence[str] = (),
    ) -> str:
        """Level-1 catalog for ContextBuilder: full lines, then relevance-tiered, never silent.

        A skill omitted from the catalog is unreachable for the rest of the process: the
        selector only sees what this string contains. So the budget is met by shortening
        descriptions first, and only an absurd catalog falls back to an explicit overflow
        line — "the catalog is full" is information, a missing tail is a bug.

        ``query`` (the turn's ask) decides *which* entries keep a rich description when
        compression starts. It cannot change which skills are listed: every name stays,
        and the relevance tier comes from the same scorer the selector uses, so
        compression cannot reroute the selector (ADR-0015).

        ``exclude`` is the user's own opt-out set (stage 2 of the Skills surface): a
        removed skill is not merely hidden in the UI — it leaves the agent's catalog, so
        routing cannot pick it. Everything else keeps the pre-existing behaviour.

        ``extra_summaries`` are the caller's authored skills (stage 3b). They are merged
        into the same ranked list, so one budget and one scorer cover both sources; a
        shipped skill of the same name wins (it is what ``skill_reference`` resolves
        first), and the store refuses such names on write anyway.

        ``pinned`` is the composer's per-turn attachment (stage 4): the user said «this ask
        is what that skill was written for». Pinned rows are listed first, carry a marker
        the selector can read, and keep their description verbatim under compression — the
        choice is the user's, so the budget cannot argue with it. ``exclude`` still wins:
        a skill removed from the page stays unroutable, and the pin is reported as
        unresolved instead of silently resurrecting it.
        """
        budget = max(200, int(max_chars))
        merged = _merge_summaries(self.list_summaries(), extra_summaries)
        summaries = tuple(s for s in merged if s.name not in exclude)
        if not summaries:
            return "(no procedural skills)"
        pinned_names = _resolved_pins(pinned, available=summaries, excluded=exclude)
        ordered, relevant = _order_for_query(summaries, query=query)
        ordered, relevant = _apply_pins(ordered, relevant=relevant, pinned=pinned_names)
        # 1. Nothing to compress — byte-identical to the pre-compression catalog.
        text = _render_catalog(ordered, relevant=relevant, plain_cap=None, pinned=pinned_names)
        if len(text) <= budget:
            return text
        # 2. Spend the budget relevance-first. Entries this ask can reach keep their
        #    description *verbatim* (so selection is provably unchanged: a stub can only
        #    lose tokens, and a lost token never creates an overlap), the rest keep a
        #    recognizable stub.
        if relevant:
            text = _render_catalog(ordered, relevant=relevant, plain_cap=_IRRELEVANT_CAP, pinned=pinned_names)
            if len(text) <= budget:
                logger.info(
                    "skill_catalog.compressed",
                    skills=len(summaries),
                    desc_cap=_IRRELEVANT_CAP,
                    relevant=len(relevant),
                    pinned=len(pinned_names),
                    chars=len(text),
                    budget=budget,
                )
                return text
        # 3. An ask that reaches more entries than the budget can hold: fall back to
        #    uniform compression. Routing may shift here, but the alternative is not
        #    listing the skills at all. A pinned row keeps its description verbatim at
        #    every rung: the user's explicit choice is the one entry the squeeze may not
        #    spend away (see ``_catalog_line``).
        for cap in _CLIP_LADDER:
            text = _render_catalog(
                ordered,
                relevant=relevant,
                plain_cap=cap,
                rich_cap=cap,
                pinned=pinned_names,
            )
            if len(text) <= budget:
                logger.warning(
                    "skill_catalog.uniform_compression",
                    skills=len(summaries),
                    desc_cap=cap,
                    relevant=len(relevant),
                    pinned=len(pinned_names),
                    chars=len(text),
                    budget=budget,
                )
                return text
        text, dropped = _render_catalog_with_overflow(ordered, budget=budget, pinned=pinned_names)
        logger.warning(
            "skill_catalog.budget_overflow",
            skills=len(summaries),
            dropped=dropped,
            pinned=len(pinned_names),
            chars=len(text),
            budget=budget,
        )
        if len(text) > budget:
            # Only pins can push the floor past the budget, and only on purpose: the
            # alternative is dropping the skill the user attached on screen.
            logger.warning(
                "skill_catalog.overflow_exceeds_budget",
                chars=len(text),
                budget=budget,
                pinned=len(pinned_names),
            )
        return text

    def invalidate_index(self) -> None:
        """Drop cached index so the next read rescans the filesystem."""
        self._by_name = None

    def upsert_skill(self, *, name: str, content: str) -> SkillSummary:
        """Atomically write ``<write_root>/<name>/SKILL.md`` and update product lock."""
        safe = name.strip()
        if not is_safe_skill_name(safe):
            msg = f"unsafe skill name: {name!r}"
            raise ValueError(msg)
        if _is_forbidden_root(self._write_root):
            msg = f"write root forbidden: {self._write_root}"
            raise ValueError(msg)
        parsed = parse_skill_frontmatter(content)
        if parsed.name != safe:
            msg = f"frontmatter.name '{parsed.name}' must equal skill name '{safe}'"
            raise ValueError(msg)

        skill_dir = (self._write_root / safe).resolve()
        if not _path_under_root(skill_dir, self._write_root):
            msg = "skill path escapes write root"
            raise ValueError(msg)
        skill_dir.mkdir(parents=True, exist_ok=True)
        target = skill_dir / "SKILL.md"
        tmp = skill_dir / "SKILL.md.tmp"
        normalized = content.replace("\r\n", "\n")
        if not normalized.endswith("\n"):
            normalized += "\n"
        tmp.write_text(normalized, encoding="utf-8")
        # Re-parse temp file before replace (defense in depth).
        parse_skill_frontmatter(tmp.read_text(encoding="utf-8"))
        tmp.replace(target)

        lock = load_product_lock(self._lock_path)
        lock = upsert_lock_entry(lock, name=safe, version=parsed.version, content=normalized)
        write_product_lock(self._lock_path, lock)
        self.invalidate_index()
        logger.info("skill_catalog.upserted", name=safe, version=parsed.version)
        return SkillSummary(
            name=safe,
            description=parsed.description,
            version=parsed.version,
            has_reference=(skill_dir / "reference.md").is_file(),
            shapes=tuple(parsed.shapes),
            category=parsed.category,
        )

    def delete_skill(self, *, name: str) -> bool:
        """Remove ``<write_root>/<name>/`` when present; update product lock."""
        safe = name.strip()
        if not is_safe_skill_name(safe):
            msg = f"unsafe skill name: {name!r}"
            raise ValueError(msg)
        skill_dir = (self._write_root / safe).resolve()
        if not _path_under_root(skill_dir, self._write_root):
            msg = "skill path escapes write root"
            raise ValueError(msg)
        if skill_dir == self._write_root.resolve():
            msg = "refusing to delete write root"
            raise ValueError(msg)
        if not skill_dir.is_dir():
            return False
        shutil.rmtree(skill_dir)
        lock = load_product_lock(self._lock_path)
        lock = remove_lock_entry(lock, name=safe)
        write_product_lock(self._lock_path, lock)
        self.invalidate_index()
        logger.info("skill_catalog.deleted", name=safe)
        return True

    def _ensure_index(self) -> dict[str, _SkillFiles]:
        if self._by_name is None:
            self._by_name = self._scan()
        return self._by_name

    def _scan(self) -> dict[str, _SkillFiles]:
        out: dict[str, _SkillFiles] = {}
        for root_raw in self._roots:
            root = Path(root_raw)
            root = (self._base / root).resolve() if not root.is_absolute() else root.resolve()
            if not root.is_dir():
                logger.info("skill_catalog.root_missing", root=str(root))
                continue
            if _is_forbidden_root(root):
                logger.warning("skill_catalog.root_forbidden", root=str(root))
                continue
            for skill_md in sorted(root.rglob("SKILL.md")):
                _ingest_skill_md(skill_md, root=root, out=out)
        return out


def _merge_summaries(
    base: Sequence[SkillSummary],
    extra: Sequence[SkillSummary],
) -> tuple[SkillSummary, ...]:
    """Product rows plus the caller's own (see ``merge_skill_summaries``)."""
    return merge_skill_summaries(base, extra)


def _order_for_query(
    summaries: tuple[SkillSummary, ...],
    *,
    query: str,
) -> tuple[tuple[SkillSummary, ...], frozenset[str]]:
    """Relevant entries first, and the set of names that keep a rich description.

    Ordering preserves the index order inside each tier so two runs on one ask agree.
    An ask that touches nothing (empty query, unrelated greeting) leaves the catalog
    exactly as the index produced it — relevance must never reshuffle a neutral turn.
    """
    if not query.strip():
        return summaries, frozenset()
    by_name = {summary.name: summary for summary in summaries}
    ranked = rank_skill_entries(
        query,
        tuple(SkillEntry(name=s.name, description=s.description, shapes=tuple(s.shapes)) for s in summaries),
    )
    relevant = frozenset(entry.name for entry in ranked if entry.qualified)
    if not relevant:
        return summaries, frozenset()
    ordered = tuple(by_name[entry.name] for entry in ranked)
    return ordered, relevant


def _resolved_pins(
    pinned: Sequence[str],
    *,
    available: Sequence[SkillSummary],
    excluded: AbstractSet[str],
) -> tuple[str, ...]:
    """Pins that can actually be routed, in the order the user attached them.

    A pin is routable only when this catalog lists it and the user did not opt out. An
    unknown name is a stale UI (the skill was deleted between page render and send), and an
    opted-out one is a contradiction — the picker never offers it, so a request that
    carries it was built from an older page. Both are dropped with a log line instead of
    failing the turn: the user asked a question, and the skill they pointed at is not there
    to load. Dropping silently would be the bug (I7-adjacent honesty), so it is observable.
    """
    if not pinned:
        return ()
    names = {summary.name for summary in available}
    resolved: list[str] = []
    for raw in pinned:
        name = str(raw).strip()
        if not name or name in resolved:
            continue
        if name in excluded:
            logger.info("skill_catalog.pin_opted_out", skill=name)
            continue
        if name not in names:
            logger.info("skill_catalog.pin_unresolved", skill=name)
            continue
        resolved.append(name)
    return tuple(resolved)


def _apply_pins(
    ordered: tuple[SkillSummary, ...],
    *,
    relevant: frozenset[str],
    pinned: tuple[str, ...],
) -> tuple[tuple[SkillSummary, ...], frozenset[str]]:
    """Lift pinned rows to the top (in attach order) and treat them as rich.

    Order is the only signal the selector's prompt gets that does not depend on wording, so
    a pin must be visible in it. ``relevant`` grows by the pins (their descriptions stay
    verbatim), but nothing is removed: compression still cannot reroute the rest.
    """
    if not pinned:
        return ordered, relevant
    pinned_set = frozenset(pinned)
    by_name = {summary.name: summary for summary in ordered}
    head = tuple(by_name[name] for name in pinned if name in by_name)
    tail = tuple(summary for summary in ordered if summary.name not in pinned_set)
    return (*head, *tail), relevant | pinned_set


def _catalog_line(summary: SkillSummary, *, cap: int | None, pinned: bool = False) -> str:
    """One level-1 row: id, pin marker, declared answer shapes, reference marker, description.

    The shapes tag is what makes axis-first selection possible without a second index:
    the selector reads the same string the model reads, so a skill cannot be selected
    from data the catalog does not show (ADR-0016).

    The ``[pinned]`` tag is the composer's per-turn attachment. It is rendered before the
    shapes so both the selector and the model read the user's explicit choice first, and a
    pinned row is never clipped: the description the user attached is the one thing the
    budget may not paraphrase away.
    """
    ref = " [+ref]" if summary.has_reference else ""
    axes = f" [shapes: {','.join(summary.shapes)}]" if summary.shapes else ""
    pin = " [pinned]" if pinned else ""
    description = summary.description
    if cap is not None and len(description) > cap:
        description = description[:cap].rstrip() + "…"
    return f"- {summary.name}{pin}{axes}{ref}: {description}"


def _render_catalog(
    summaries: tuple[SkillSummary, ...],
    *,
    relevant: frozenset[str],
    plain_cap: int | None,
    rich_cap: int | None = None,
    pinned: Collection[str] = frozenset(),
) -> str:
    """Rows in order; ``relevant`` entries keep ``rich_cap`` (``None`` = verbatim)."""
    lines = [
        _CATALOG_HEADER,
        *(
            _catalog_line(
                summary,
                cap=None if summary.name in pinned else (rich_cap if summary.name in relevant else plain_cap),
                pinned=summary.name in pinned,
            )
            for summary in summaries
        ),
    ]
    return "\n".join(lines)


def _render_catalog_with_overflow(
    summaries: tuple[SkillSummary, ...],
    *,
    budget: int,
    pinned: Collection[str] = frozenset(),
) -> tuple[str, int]:
    """Floor: shortest compression that fits, plus an explicit count of what did not.

    Returns the catalog text and the number of skills left out, so the caller can log a
    warning. Never returns a truncated tail without saying how much is missing.

    A pinned row skips the fit check: the user attached it to this ask, so dropping it at
    the last rung would silently undo a choice they made on screen. The floor may therefore
    exceed the budget by the pins' length — bounded by three descriptions, and counted in a
    warning by the caller rather than hidden.
    """
    cap = _CLIP_LADDER[-1]
    lines: list[str] = []
    used = len(_CATALOG_HEADER)
    for summary in summaries:
        line = _catalog_line(
            summary,
            cap=None if summary.name in pinned else cap,
            pinned=summary.name in pinned,
        )
        if summary.name not in pinned and used + len(line) + 1 > budget - _OVERFLOW_RESERVE:
            dropped = len(summaries) - len(lines)
            lines.append(_OVERFLOW_LINE.format(dropped=dropped))
            return "\n".join((_CATALOG_HEADER, *lines)), dropped
        lines.append(line)
        used += len(line) + 1
    return "\n".join((_CATALOG_HEADER, *lines)), 0


class _SkillFiles:
    __slots__ = ("category", "description", "reference_path", "shapes", "skill_path", "version")

    #: Annotated in the class body, not inferred below: a slots class infers its attribute
    #: types from ``self.x = …``, and inference *widens* a ``Literal`` union — ``category``
    #: became ``str | None`` and every ``SkillSummary(category=entry.category)`` failed to
    #: type-check while the value was still correct at runtime. The declaration is the
    #: closed vocabulary, so it must be stated once instead of re-cast at each call site.
    category: SkillCategory | None

    def __init__(
        self,
        *,
        description: str,
        version: str,
        skill_path: Path,
        reference_path: Path | None,
        shapes: tuple[ResponseShape, ...] = (),
        category: SkillCategory | None = None,
    ) -> None:
        self.description = description
        self.version = version
        self.skill_path = skill_path
        self.reference_path = reference_path
        self.shapes = shapes
        self.category = category


def _body_of(raw: str) -> str:
    """Markdown body of a ``SKILL.md``; the raw text when the header cannot be parsed."""
    try:
        return parse_skill_frontmatter(raw).body
    except ValueError:
        return raw


def _body_first(skill_path: Path, reference: str) -> str:
    """``SKILL.md`` body, then ``reference.md`` — the order the reader needs.

    A missing or unreadable body degrades to the reference alone instead of failing the
    call: the reference is still useful, and the index already proved the file exists.
    """
    try:
        raw = skill_path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("skill_catalog.body_read_failed", path=str(skill_path), error=str(exc))
        return reference
    body = _body_of(raw).strip()
    return f"{body}\n\n{reference}" if body else reference


def _ingest_skill_md(
    skill_md: Path,
    *,
    root: Path,
    out: dict[str, _SkillFiles],
) -> None:
    if not _path_under_root(skill_md, root):
        return
    if any(marker in skill_md.parts for marker in (".agent",)):
        return
    parent = skill_md.parent.resolve()
    if parent == root.resolve():
        logger.warning(
            "skill_catalog.skip_root_skill_md",
            path=str(skill_md),
            reason="SKILL.md must live in a per-skill subdirectory",
        )
        return
    try:
        raw = skill_md.read_text(encoding="utf-8")
        parsed = parse_skill_frontmatter(raw)
    except (OSError, ValueError) as exc:
        logger.warning(
            "skill_catalog.skip_invalid",
            path=str(skill_md),
            error=str(exc),
        )
        return
    if parent.name != parsed.name:
        logger.warning(
            "skill_catalog.skip_name_mismatch",
            path=str(skill_md),
            folder=parent.name,
            name=parsed.name,
        )
        return
    ref = parent / "reference.md"
    entry = _SkillFiles(
        description=parsed.description,
        version=parsed.version,
        skill_path=skill_md,
        reference_path=ref if ref.is_file() else None,
        shapes=tuple(parsed.shapes),
        category=parsed.category,
    )
    if parsed.name in out:
        # G9 lite: curator refuses silent overwrite — keep first, warn.
        logger.warning(
            "skill_catalog.duplicate_name",
            name=parsed.name,
            kept=str(out[parsed.name].skill_path),
            skipped=str(skill_md),
        )
        return
    out[parsed.name] = entry


def _list_skill_files(skill_dir: Path) -> tuple[SkillFile, ...]:
    """Every text file of a skill folder, ``SKILL.md`` first (Kimi's ``Файлы`` order).

    Listing is capped and text-only: the tree exists to show what the skill ships and to
    open a file, not to enumerate arbitrary artefacts (a log dump is not part of a skill).
    """
    root = skill_dir.resolve()
    out: list[SkillFile] = []
    for candidate in root.rglob("*"):
        if len(out) >= _MAX_FILES:
            break
        if not candidate.is_file():
            continue
        rel = candidate.relative_to(root)
        parts = rel.parts
        if any(part.startswith(".") for part in parts):
            continue
        if rel.suffix.lower() == ".tmp":
            continue
        if not _path_under_root(candidate, root):
            continue
        try:
            size = candidate.stat().st_size
        except OSError:
            continue
        if size > _MAX_FILE_BYTES:
            continue
        out.append(SkillFile(path=PurePosixPath(*parts).as_posix(), size=size))
    out.sort(key=_file_order)
    return tuple(out)


def _file_order(file: SkillFile) -> tuple[int, int, str]:
    """``SKILL.md``, then ``reference.md``, then root files, then folders — alpha."""
    if file.path == "SKILL.md":
        return (0, 0, file.path)
    if file.path == "reference.md":
        return (0, 1, file.path)
    depth = file.path.count("/")
    return (1, depth, file.path)


def _path_under_root(path: Path, root: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _is_forbidden_root(root: Path) -> bool:
    """Reject `.agent/**` roots — Cursor DX MEMORY.md is never product L5."""
    return ".agent" in {p.lower() for p in root.parts}
