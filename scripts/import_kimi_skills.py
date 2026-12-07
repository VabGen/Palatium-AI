#!/usr/bin/env python3
r"""Import Kimi / Agent-Skills packs into ``skills/procedural`` (reviewed, fail-closed).

Why this exists
---------------
Kimi's marketplace ships skills in the open *Agent Skills* layout: a folder whose
``SKILL.md`` frontmatter carries only ``name`` and ``description``. Palatium's catalog
(``domain/skills/frontmatter.py``) needs more — a semver ``version`` and a closed-vocabulary
``category`` — and it *silently skips* a folder whose frontmatter does not validate
(``skill_catalog.skip_invalid``). Copying a downloaded folder by hand therefore produces a
skill that never appears on the page. This script is the conversion step, not a copy.

Safety model
------------
A downloaded pack is untrusted input, so:

1. **Nothing is executed.** Archives are read member-by-member; there is no ``extractall``.
2. **Only prose is taken.** ``.md``/``.txt`` members are kept; ``scripts/*.py``, binaries and
   assets are recorded as skipped and never land in the repository.
3. **Paths cannot escape.** Absolute paths, drive letters, ``..`` segments and backslash
   traversal are rejected per member; ``<skills-root>/<name>/SKILL.md`` is the only target.
4. **Executable HTML is stripped** from the body (``<script>``/``<iframe>``/``<style>``),
   along with bidi and zero-width control characters.
5. **An existing skill is never replaced silently.** Without ``--overwrite`` a name clash is
   reported and left alone; with it the patch version is bumped and the lock follows.
6. **``--dry-run`` writes nothing** — no ``SKILL.md``, no lock, no manifest.
7. **Provenance is recorded** in ``skills/procedural/.kimi-import.json`` (a dotfile: the
   catalog never lists it and ``check_skills_lock.py`` never hashes it).

The frontmatter the script emits is re-parsed before the write, so a pack that cannot
satisfy the contract fails here instead of disappearing from the catalog later.

Usage
-----
    uv run python scripts/import_kimi_skills.py --source "$HOME/Downloads/kimi-skills" --dry-run
    uv run python scripts/import_kimi_skills.py --source "$HOME/Downloads/kimi-skills" \\
        --category-map scripts/kimi_categories.json
    uv run python scripts/import_kimi_skills.py --source "$HOME/Downloads/kimi-skills" \\
        --category analysis --shapes prose --overwrite

The category map is ``{ "<pack file or folder name>": "analysis" }`` or, per pack,
``{ "<pack>": {"category": "analysis", "shapes": ["prose"]} }``. ``"*"`` sets the default.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Final, Literal, TypedDict, cast, get_args

import yaml

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from palatium_ai.core.security.secret_scanner import SecretScanError, scan_text  # noqa: E402
from palatium_ai.domain.skills.frontmatter import parse_skill_frontmatter  # noqa: E402
from palatium_ai.domain.skills.lint import SKILL_BODY_MAX_CHARS, lint_skill_markdown  # noqa: E402
from palatium_ai.domain.skills.product_lock import (  # noqa: E402
    content_sha256,
    load_product_lock,
    upsert_lock_entry,
    write_product_lock,
)
from palatium_ai.domain.skills.types import SKILL_CATEGORIES, SkillCategory  # noqa: E402
from palatium_ai.domain.types.axes import ResponseShape  # noqa: E402

#: Where imported skills go, and the lock that must follow them.
SKILLS_ROOT: Final = "skills/procedural"
LOCK_PATH: Final = "skills/procedural/skills-lock.json"
MANIFEST_NAME: Final = ".kimi-import.json"

#: Prose only. A pack may ship ``scripts/`` or images; those are data, not instructions.
_MEMBER_SUFFIXES: Final[frozenset[str]] = frozenset({".md", ".txt"})
_MAX_MEMBER_BYTES: Final = 512_000
_MAX_PACK_BYTES: Final = 8_000_000
_MAX_MEMBERS: Final = 128
#: The product's own body cap (``domain/skills/lint.py``), imported rather than copied: a
#: second number here would drift the moment the lint changes, and a skill above the cap is
#: rejected by ``skill_manage`` anyway.
_MAX_DESCRIPTION: Final = 500
_MAX_NAME: Final = 64

_FRONTMATTER_RE = re.compile(r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)(.*)\Z", re.DOTALL)
_INVALID_SLUG_RE = re.compile(r"[^a-z0-9_-]+")
_LEADING_JUNK_RE = re.compile(r"^[^a-z0-9]+")
_DRIVE_RE = re.compile(r"^[A-Za-z]:")
#: Bidi overrides and zero-width characters: invisible reordering of the rendered answer.
_INVISIBLE_RE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]")
_EXEC_BLOCK_RE = re.compile(
    r"<(script|style|iframe|object|embed)\b[^>]*>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
_EXEC_TAG_RE = re.compile(r"</?(script|style|iframe|object|embed)\b[^>]*>", re.IGNORECASE)
_BLANK_RUN_RE = re.compile(r"\n{3,}")
_CYRILLIC_RE = re.compile(r"[а-яё]", re.IGNORECASE)
#: Code spans are lifted out before the HTML strip and put back afterwards: a teaching
#: skill legitimately shows ``<script>`` inside a fence, and mangling the example to make
#: the prose safe is the wrong trade — only markup that a renderer would *execute* goes.
_FENCE_RE = re.compile(r"(?:```|~~~).*?(?:```|~~~)", re.DOTALL)
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_HOLE_RE = re.compile(r"\x00(\d+)\x00")
_CONTROL_RE = re.compile("[\x00-\x08\x0b-\x1f]")
#: A pack body that says "run ``scripts/x.py``" only works if the script ships with it. The
#: importer keeps prose, so such a reference would become a promise the folder cannot keep.
_SCRIPT_REF_RE = re.compile(
    # The negative lookahead keeps ``scripts/package.json`` from matching as ``package.js``:
    # a shared data file is not a helper script, and a false positive here would refuse a
    # pack whose reference the import actually satisfies.
    r"(?:\./)?(?:scripts|bin)/[A-Za-z0-9_./-]+\.(?:py|sh|js|mjs|cjs|ts|ps1|bat|rb)(?![A-Za-z0-9])",
    re.IGNORECASE,
)
#: Files under ``scripts/`` that ``--copy-scripts`` may carry: source and the small data
#: files such scripts read. Binaries and archives are never copied — a pack that needs them
#: is reported, not smuggled in.
_ASSET_SUFFIXES: Final[frozenset[str]] = frozenset(
    {
        ".py",
        ".js",
        ".mjs",
        ".cjs",
        ".ts",
        ".tsx",
        ".jsx",
        ".sh",
        ".ps1",
        ".bat",
        ".rb",
        ".go",
        ".json",
        ".yaml",
        ".yml",
        ".toml",
        ".ini",
        ".cfg",
        ".csv",
        ".txt",
        ".md",
        ".sql",
        ".html",
        ".css",
        ".ipynb",
    }
)
_ASSET_ROOTS: Final[frozenset[str]] = frozenset({"scripts", "bin"})
#: Copied scripts are third-party code the agent may run later, so a secret in them is
#: refused at import time instead of being committed and shipped.
_MAX_ASSET_BYTES: Final = 512_000

_KNOWN_SHAPES: Final[frozenset[str]] = frozenset(get_args(ResponseShape))

Status = Literal["created", "updated", "unchanged", "skipped", "error"]


class SkillImportError(ValueError):
    """A pack cannot be converted; the message says what to fix before retrying."""


@dataclass(frozen=True)
class SkillMember:
    """One prose file of a pack, posix-relative to the pack root."""

    path: str
    text: str


@dataclass(frozen=True)
class SkillAsset:
    """One non-prose file the pack ships under ``scripts/``/``bin/`` (bytes, never executed here)."""

    path: str
    data: bytes


@dataclass(frozen=True)
class SkillPack:
    """A downloaded pack: a zip archive or a folder, already filtered.

    ``members`` are prose (the skill body and its notes), ``assets`` are the helper scripts an
    operator opted into with ``--copy-scripts``, and ``skipped`` records everything else so the
    report can say what was left behind instead of silently dropping it.
    """

    origin: str
    origin_name: str
    members: tuple[SkillMember, ...]
    skipped: tuple[str, ...]
    assets: tuple[SkillAsset, ...] = ()


@dataclass(frozen=True)
class KimiDoc:
    """Parsed Kimi ``SKILL.md``: the two advertised fields plus the body."""

    name: str
    description: str
    body: str


@dataclass(frozen=True)
class Outcome:
    """What happened to one pack, for the report and the exit code."""

    name: str
    status: Status
    origin: str
    detail: str = ""


class _ManifestEntry(TypedDict):
    origin: str
    origin_name: str
    imported_at: str
    version: str
    sha256: str


class _Manifest(TypedDict):
    version: int
    entries: dict[str, _ManifestEntry]


#: Operator convenience, opt-in via ``--infer-categories``. It only decides the UI group
#: (never routing), first match wins, and every inference is printed so it can be
#: overridden in the category map. A miss is an error, never a default guess.
_CATEGORY_RULES: Final[tuple[tuple[SkillCategory, tuple[str, ...]], ...]] = (
    ("engineering", ("code", "api ", "sql", "debug", "refactor", "devops", "тест", "код", "архитектур")),
    ("analysis", ("research", "analysis", "анализ", "data", "финанс", "finance", "market", "stock", "metric", "прогноз")),
    ("marketing", ("seo", "copy", "brand", "бренд", "реклам", "campaign", "контент", "marketing")),
    ("localization", ("translat", "перевод", "locale", "i18n", "localization", "локализац")),
    ("planning", ("plan", "okr", "roadmap", "sprint", "стратег", "priorit", "план")),
    (
        "documents",
        ("document", "документ", "report", "отчёт", "отчет", "letter", "письм", "презентац", "slide", "presentation"),
    ),
)


def slugify(raw: str) -> str:
    """Lower-case ASCII skill id; ``""`` when nothing usable survives."""
    slug = _INVALID_SLUG_RE.sub("-", raw.strip().lower())
    slug = _LEADING_JUNK_RE.sub("", slug).strip("-_")
    return slug[:_MAX_NAME].rstrip("-_")


def parse_shapes(raw: str) -> tuple[ResponseShape, ...]:
    """Comma list → closed-vocabulary shapes; an unknown value is an error, not a no-op."""
    out: list[ResponseShape] = []
    for item in (part.strip() for part in raw.split(",")):
        if not item:
            continue
        if item not in _KNOWN_SHAPES:
            msg = f"unknown shape {item!r}; expected one of {sorted(_KNOWN_SHAPES)}"
            raise SkillImportError(msg)
        shape = cast("ResponseShape", item)
        if shape not in out:
            out.append(shape)
    return tuple(out)


def parse_category(raw: str) -> SkillCategory:
    """Closed-vocabulary area; a typo fails here instead of dropping the skill into "no area"."""
    value = raw.strip().lower()
    if value not in SKILL_CATEGORIES:
        msg = f"unknown category {value!r}; expected one of {list(SKILL_CATEGORIES)}"
        raise SkillImportError(msg)
    return value


def sanitize_markdown(text: str) -> str:
    """Strip executable HTML and invisible control characters from untrusted prose.

    Fenced blocks and inline code spans are protected first: they are quoted material, and a
    teaching skill is allowed to *show* ``<script>`` without the pair being removed.
    """
    cleaned = _INVISIBLE_RE.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    cleaned = _CONTROL_RE.sub("", cleaned)

    holes: list[str] = []

    def _lift(match: re.Match[str]) -> str:
        holes.append(match.group(0))
        return f"\x00{len(holes) - 1}\x00"

    cleaned = _FENCE_RE.sub(_lift, cleaned)
    cleaned = _INLINE_CODE_RE.sub(_lift, cleaned)
    cleaned = _EXEC_BLOCK_RE.sub("", cleaned)
    cleaned = _EXEC_TAG_RE.sub("", cleaned)
    cleaned = _BLANK_RUN_RE.sub("\n\n", cleaned)
    cleaned = _HOLE_RE.sub(lambda match: holes[int(match.group(1))], cleaned)
    return cleaned.strip()


def _decode(data: bytes) -> str | None:
    """UTF-8 (BOM tolerated) or ``None`` — a pack that is not UTF-8 is reported, not guessed."""
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def _safe_member_path(name: str) -> str | None:
    """Posix-relative member path, or ``None`` when it would escape the pack root."""
    raw = name.replace("\\", "/").strip()
    if not raw or raw.startswith("/") or _DRIVE_RE.match(raw):
        return None
    parts = [part for part in PurePosixPath(raw).parts if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        return None
    return "/".join(parts)


def _is_asset_path(rel: str) -> bool:
    """True for a helper file inside a ``scripts/``/``bin/`` folder with a copyable extension.

    The folder may be wrapped (``code-mentor/scripts/analyze.py``), so any ancestor counts;
    ``_folder_assets`` re-roots at the skill folder afterwards and drops what then is not
    directly under ``scripts``/``bin``.
    """
    path = PurePosixPath(rel)
    return (
        path.suffix.lower() in _ASSET_SUFFIXES
        and any(part.lower() in _ASSET_ROOTS for part in path.parts[:-1])
        and path.name not in {"", ".", ".."}
    )


def read_zip_pack(path: Path, *, keep_scripts: bool = False) -> SkillPack:
    """Read a downloaded ``.zip`` without extracting it to disk.

    Args:
        path: the archive.
        keep_scripts: also collect ``scripts/*`` helper files as bytes. They are written to
            disk later only if the caller asks, and never executed here.

    Raises:
        SkillImportError: the archive is larger than the caps or unreadable.
    """
    members: list[SkillMember] = []
    assets: list[SkillAsset] = []
    skipped: list[str] = []
    total = 0
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile as exc:
        msg = f"{path.name}: not a readable zip ({exc})"
        raise SkillImportError(msg) from exc
    with archive:
        infos = [info for info in archive.infolist() if not info.is_dir()]
        if len(infos) > _MAX_MEMBERS:
            msg = f"{path.name}: {len(infos)} entries exceeds the {_MAX_MEMBERS}-entry cap"
            raise SkillImportError(msg)
        for info in infos:
            rel = _safe_member_path(info.filename)
            if rel is None:
                skipped.append(f"{info.filename} (unsafe path)")
                continue
            if PurePosixPath(rel).suffix.lower() not in _MEMBER_SUFFIXES:
                if keep_scripts and _is_asset_path(rel):
                    if info.file_size > _MAX_ASSET_BYTES:
                        skipped.append(f"{rel} (over {_MAX_ASSET_BYTES} bytes)")
                        continue
                    total += info.file_size
                    if total > _MAX_PACK_BYTES:
                        msg = f"{path.name}: unpacked size exceeds the {_MAX_PACK_BYTES}-byte cap"
                        raise SkillImportError(msg)
                    assets.append(SkillAsset(path=rel, data=archive.read(info)))
                    continue
                skipped.append(f"{rel} (not prose)")
                continue
            if info.file_size > _MAX_MEMBER_BYTES:
                skipped.append(f"{rel} (over {_MAX_MEMBER_BYTES} bytes)")
                continue
            total += info.file_size
            if total > _MAX_PACK_BYTES:
                msg = f"{path.name}: unpacked size exceeds the {_MAX_PACK_BYTES}-byte cap"
                raise SkillImportError(msg)
            text = _decode(archive.read(info))
            if text is None:
                skipped.append(f"{rel} (not UTF-8)")
                continue
            members.append(SkillMember(path=rel, text=text))
    return SkillPack(
        origin=f"zip:{path.name}",
        origin_name=path.stem,
        members=tuple(members),
        skipped=tuple(skipped),
        assets=tuple(assets),
    )


def read_dir_pack(path: Path, *, keep_scripts: bool = False) -> SkillPack:
    """Read an already-extracted pack folder, applying the same filters as a zip.

    Raises:
        SkillImportError: the folder is larger than the caps.
    """
    members: list[SkillMember] = []
    assets: list[SkillAsset] = []
    skipped: list[str] = []
    total = 0
    files = sorted(candidate for candidate in path.rglob("*") if candidate.is_file())
    if len(files) > _MAX_MEMBERS:
        msg = f"{path.name}: {len(files)} files exceeds the {_MAX_MEMBERS}-file cap"
        raise SkillImportError(msg)
    for candidate in files:
        rel = _safe_member_path(candidate.relative_to(path).as_posix())
        if rel is None:
            skipped.append(f"{candidate.name} (unsafe path)")
            continue
        if candidate.suffix.lower() not in _MEMBER_SUFFIXES:
            if keep_scripts and _is_asset_path(rel):
                if candidate.stat().st_size > _MAX_ASSET_BYTES:
                    skipped.append(f"{rel} (over {_MAX_ASSET_BYTES} bytes)")
                    continue
                total += candidate.stat().st_size
                if total > _MAX_PACK_BYTES:
                    msg = f"{path.name}: size exceeds the {_MAX_PACK_BYTES}-byte cap"
                    raise SkillImportError(msg)
                assets.append(SkillAsset(path=rel, data=candidate.read_bytes()))
                continue
            skipped.append(f"{rel} (not prose)")
            continue
        size = candidate.stat().st_size
        if size > _MAX_MEMBER_BYTES:
            skipped.append(f"{rel} (over {_MAX_MEMBER_BYTES} bytes)")
            continue
        total += size
        if total > _MAX_PACK_BYTES:
            msg = f"{path.name}: size exceeds the {_MAX_PACK_BYTES}-byte cap"
            raise SkillImportError(msg)
        text = _decode(candidate.read_bytes())
        if text is None:
            skipped.append(f"{rel} (not UTF-8)")
            continue
        members.append(SkillMember(path=rel, text=text))
    return SkillPack(
        origin=f"dir:{path.name}",
        origin_name=path.name,
        members=tuple(members),
        skipped=tuple(skipped),
        assets=tuple(assets),
    )


def select_skill_md(pack: SkillPack) -> SkillMember:
    """The pack's ``SKILL.md``.

    Several at the same depth is ambiguous — picking one silently would import the wrong
    skill, so it is an error listing both paths.

    Raises:
        SkillImportError: no ``SKILL.md``, or two candidates at equal depth.
    """
    candidates = [member for member in pack.members if PurePosixPath(member.path).name.lower() == "skill.md"]
    if not candidates:
        msg = f"{pack.origin}: no SKILL.md — not an Agent-Skills pack"
        raise SkillImportError(msg)
    candidates.sort(key=lambda member: (member.path.count("/"), member.path))
    if len(candidates) > 1 and candidates[0].path.count("/") == candidates[1].path.count("/"):
        msg = f"{pack.origin}: ambiguous SKILL.md ({candidates[0].path} vs {candidates[1].path})"
        raise SkillImportError(msg)
    return candidates[0]


def parse_pack_doc(pack: SkillPack, member: SkillMember) -> KimiDoc:
    """Parse Kimi frontmatter into the two fields we consume, plus a sanitised body.

    Raises:
        SkillImportError: missing/invalid frontmatter or a missing ``description`` — the
            L1 catalog selects by description, so a pack without one is useless here.
    """
    text = member.text.replace("\r\n", "\n").replace("\r", "\n")
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        msg = f"{pack.origin}: {member.path} has no YAML frontmatter"
        raise SkillImportError(msg)
    raw_meta, body = match.group(1), match.group(2)
    try:
        loaded = yaml.safe_load(raw_meta) or {}
    except yaml.YAMLError as exc:
        msg = f"{pack.origin}: invalid YAML frontmatter: {exc}"
        raise SkillImportError(msg) from exc
    if not isinstance(loaded, dict):
        msg = f"{pack.origin}: frontmatter must be a mapping"
        raise SkillImportError(msg)
    meta = {str(key): str(value) for key, value in cast("dict[object, object]", loaded).items() if value is not None}
    name = meta.get("name", "").strip() or pack.origin_name
    description = " ".join(meta.get("description", "").split())
    if not description:
        msg = (
            f"{pack.origin}: frontmatter.description is required — Palatium's L1 catalog "
            "selects by it, so add one to the pack before importing"
        )
        raise SkillImportError(msg)
    return KimiDoc(name=name, description=description, body=sanitize_markdown(body))


def infer_category(doc: KimiDoc) -> SkillCategory | None:
    """First rule whose token appears in name/description; ``None`` when nothing matches."""
    haystack = f"{doc.name} {doc.description}".lower()
    for category, tokens in _CATEGORY_RULES:
        if any(token in haystack for token in tokens):
            return category
    return None


def clip_description(text: str, limit: int = _MAX_DESCRIPTION) -> str:
    """Cut at a word boundary with a visible ellipsis, never mid-word.

    The Kimi packs ship long trigger lists; a hard slice ends the line with «help wit» and the
    L1 catalog row then reads as garbled. The ellipsis is part of the value, so the reader can
    tell the description was clipped on purpose instead of truncated by a bug.
    """
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    cut = collapsed[: limit - 1]
    space = cut.rfind(" ")
    if space >= limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:—–-") + "…"


def first_sentence(text: str) -> str:
    """The opening sentence of a description (the part that says *what* the skill is).

    Kimi descriptions are long trigger enumerations; the catalog line only needs the claim,
    and the enumeration after it costs budget on every turn.
    """
    collapsed = " ".join(text.split())
    for index, char in enumerate(collapsed):
        if char in ".!?" and index + 1 < len(collapsed) and collapsed[index + 1] == " ":
            return collapsed[: index + 1]
    return collapsed


def compose_description(*, russian: str | None, english: str) -> str:
    """Bilingual L1 description: the Russian claim first, then the English original.

    Why both: the selector compares tokens with the *user's* ask, and this product is asked in
    Russian while every downloaded pack is described in English — an English-only description
    is unreachable (``rank_skill_entries`` → ``qualified=0``), so the import would add rows
    that can never be chosen. The Russian sentence is the routing contract; the English
    sentence is kept for provenance and for Latin technical terms.

    The Russian part is never clipped: ``clip_description`` trims the English tail instead, and
    a Russian prefix too long to leave room for anything else is an error rather than a line
    that silently loses its English half.
    """
    ru = " ".join((russian or "").split())
    en = first_sentence(english)
    if not ru:
        return clip_description(en)
    if len(ru) + 2 > _MAX_DESCRIPTION // 2:
        msg = f"russian description is {len(ru)} chars — keep it under {_MAX_DESCRIPTION // 2} so the English half survives"
        raise SkillImportError(msg)
    room = _MAX_DESCRIPTION - len(ru) - 1
    return f"{ru} {clip_description(en, room)}" if len(en) > room else f"{ru} {en}"


def render_skill_md(
    *,
    name: str,
    version: str,
    category: SkillCategory,
    shapes: tuple[ResponseShape, ...],
    description: str,
    body: str,
) -> str:
    """Palatium ``SKILL.md``: validated frontmatter plus the pack's body, nothing else.

    ``width`` is set past any realistic description so the scalar stays on one line — the
    frontmatter regex is line-oriented and a folded value is harder to review in a diff.
    """
    header: dict[str, object] = {
        "name": name,
        "version": version,
        "category": category,
    }
    if shapes:
        header["shapes"] = list(shapes)
    header["description"] = description
    front = yaml.safe_dump(header, allow_unicode=True, sort_keys=False, width=100_000, default_flow_style=False).strip()
    return f"---\n{front}\n---\n\n{body.rstrip()}\n"


def bump_patch(version: str) -> str:
    """``1.0.1`` → ``1.0.2``; anything not semver starts the imported line at ``1.0.1``."""
    parts = version.split(".")
    if len(parts) == 3 and parts[2].isdigit() and parts[0].isdigit() and parts[1].isdigit():
        return f"{parts[0]}.{parts[1]}.{int(parts[2]) + 1}"
    return "1.0.1"


def unresolved_script_references(
    body: str,
    *,
    shipped: Collection[str] = (),
    copy_scripts: bool = False,
) -> tuple[str, ...]:
    """``scripts/*`` paths the body calls that the imported folder will not contain.

    A prose-only import copies markdown and nothing else, so *every* such reference is dead —
    whether the pack shipped the file (it is dropped) or never had it. With ``copy_scripts``
    the reference is satisfiable only if the pack actually ships that path; a body that names
    a script the pack does not contain stays broken and is still reported. Nothing in the body
    is rewritten: editing someone else's instructions to hide the gap would be the same lie in
    a nicer font, and the agent would still try to run the path.
    """
    found = {match.group(0).lstrip("./") for match in _SCRIPT_REF_RE.finditer(body)}
    if copy_scripts:
        found -= set(shipped)
    return tuple(sorted(found))


def write_assets(assets: Sequence[SkillAsset], *, skill_dir: Path) -> tuple[str, ...]:
    """Write copied helper files under the skill folder; return the paths written.

    Every path is re-checked against the folder here (the reader already rejected escapes) and
    text assets pass the product secret scanner — copied scripts are third-party code the agent
    may run later, so a credential inside one must fail the import, not ship.

    Raises:
        SkillImportError: a path escapes the skill folder or a text asset holds a secret.
    """
    root = skill_dir.resolve()
    written: list[str] = []
    for asset in assets:
        target = (root / PurePosixPath(asset.path)).resolve()
        if not target.is_relative_to(root):
            msg = f"asset path escapes the skill folder: {asset.path}"
            raise SkillImportError(msg)
        text = _decode(asset.data)
        if text is not None:
            try:
                scan_text(text, field=f"skill_asset:{asset.path}")
            except SecretScanError as exc:
                msg = f"secret rejected in copied script {asset.path}: {exc}"
                raise SkillImportError(msg) from exc
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(asset.data)
        written.append(asset.path)
    return tuple(written)


def _folder_assets(assets: Sequence[SkillAsset], *, skill_md: SkillMember) -> tuple[SkillAsset, ...]:
    """Re-root assets at the skill folder: ``pack/skill/scripts/x.py`` → ``scripts/x.py``.

    A pack keeps its files under a wrapper folder (``code-mentor/SKILL.md`` plus
    ``code-mentor/scripts/analyze.py``), while the body talks about ``scripts/analyze.py``
    relative to itself. Without re-rooting, the reference would never match and the copies
    would land one folder too deep (``skills/code-mentor/code-mentor/scripts/…``).
    """
    prefix = PurePosixPath(skill_md.path).parent
    prefix_parts = () if str(prefix) in ("", ".") else prefix.parts
    rooted: list[SkillAsset] = []
    for asset in assets:
        parts = PurePosixPath(asset.path).parts
        if prefix_parts and parts[: len(prefix_parts)] == prefix_parts:
            parts = parts[len(prefix_parts) :]
        if not parts or parts[0].lower() not in _ASSET_ROOTS:
            continue
        rooted.append(SkillAsset(path="/".join(parts), data=asset.data))
    return tuple(rooted)


def import_pack(
    pack: SkillPack,
    *,
    skills_root: Path,
    category: SkillCategory | None,
    shapes: tuple[ResponseShape, ...],
    version: str | None,
    overwrite: bool,
    dry_run: bool,
    allow_missing_scripts: bool = False,
    copy_scripts: bool = False,
    russian: str | None = None,
) -> Outcome:
    """Convert one pack and write it, or say precisely why it was not written.

    Raises:
        SkillImportError: the pack is unusable (no ``SKILL.md``, no description, no
            resolvable category, a body that calls scripts it does not ship, a secret in a
            copied script, or the rendered frontmatter fails its own validation).
    """
    member = select_skill_md(pack)
    doc = parse_pack_doc(pack, member)
    folder_assets = _folder_assets(pack.assets, skill_md=member)

    missing = unresolved_script_references(
        doc.body,
        shipped=tuple(asset.path for asset in folder_assets),
        copy_scripts=copy_scripts,
    )
    guidance_only = ""
    if missing:
        if not allow_missing_scripts:
            listed = ", ".join(missing[:4]) + (" …" if len(missing) > 4 else "")
            msg = (
                f"{pack.origin}: body calls {len(missing)} script(s) the imported folder will "
                f"not contain ({listed}); the skill would promise a file it does not have. "
                "Pass --copy-scripts to ship them, or --allow-missing-scripts for guidance-only."
            )
            raise SkillImportError(msg)
        guidance_only = f"guidance-only: no {', '.join(missing[:4])}"

    name = slugify(doc.name) or slugify(pack.origin_name)
    if not name:
        msg = f"{pack.origin}: cannot derive a skill id from {doc.name!r} or {pack.origin_name!r}"
        raise SkillImportError(msg)

    if len(doc.body) > SKILL_BODY_MAX_CHARS:
        msg = (
            f"{pack.origin}: body is {len(doc.body)} chars, over the product cap "
            f"{SKILL_BODY_MAX_CHARS}; trim it or move examples into reference.md"
        )
        raise SkillImportError(msg)

    resolved = category
    if resolved is None:
        msg = (
            f"{pack.origin}: no category. Pass --category, add "
            f'"{pack.origin_name}": "analysis" to the --category-map, or retry with '
            "--infer-categories"
        )
        raise SkillImportError(msg)

    target_dir = skills_root / name
    target = target_dir / "SKILL.md"
    note = f" ({guidance_only})" if guidance_only else ""
    if copy_scripts and folder_assets:
        note = f"{note} scripts={len(folder_assets)}"
    description = compose_description(russian=russian, english=doc.description)

    if target.is_file():
        old_raw = target.read_text(encoding="utf-8")
        try:
            old_version = parse_skill_frontmatter(old_raw).version
        except ValueError:
            old_version = "1.0.0"
        next_version = version or bump_patch(old_version)
        content = render_skill_md(
            name=name,
            version=next_version,
            category=resolved,
            shapes=shapes,
            description=description,
            body=doc.body,
        )
        if content_normalized(content) == content_normalized(old_raw):
            return Outcome(name=name, status="unchanged", origin=pack.origin, detail=f"{target.as_posix()}{note}")
        if not overwrite:
            return Outcome(
                name=name,
                status="skipped",
                origin=pack.origin,
                detail=f"{target.as_posix()} exists; pass --overwrite to replace it{note}",
            )
        status: Status = "updated"
    else:
        content = render_skill_md(
            name=name,
            version=version or "1.0.0",
            category=resolved,
            shapes=shapes,
            description=description,
            body=doc.body,
        )
        status = "created"

    # Fail here, not in the catalog: a folder the scanner rejects disappears silently.
    parsed = parse_skill_frontmatter(content)
    if parsed.name != name:
        msg = f"{pack.origin}: rendered name {parsed.name!r} does not match folder {name!r}"
        raise SkillImportError(msg)
    # The product's own gate, run before the write: a body the catalog would reject (size,
    # dangerous pattern, injection shape, secret) must not reach ``skills/procedural`` and
    # turn ``test_every_product_skill_lints_clean`` red for everyone else.
    lint = lint_skill_markdown(content, expected_name=name)
    if not lint.ok:
        msg = f"{pack.origin}: product lint rejects this body ({'; '.join(lint.errors)})"
        raise SkillImportError(msg)

    if dry_run:
        return Outcome(name=name, status=status, origin=pack.origin, detail=f"dry-run → {target.as_posix()}{note}")

    target_dir.mkdir(parents=True, exist_ok=True)
    tmp = target_dir / "SKILL.md.tmp"
    tmp.write_text(content, encoding="utf-8")
    parse_skill_frontmatter(tmp.read_text(encoding="utf-8"))
    tmp.replace(target)
    if copy_scripts and folder_assets:
        write_assets(folder_assets, skill_dir=target_dir)
    return Outcome(name=name, status=status, origin=pack.origin, detail=f"{target.as_posix()}{note}")


def content_normalized(text: str) -> str:
    """Newline-normalised, single trailing newline — the form the writer guarantees."""
    normalized = text.replace("\r\n", "\n").rstrip("\n")
    return normalized + "\n"


def discover_packs(source: Path) -> list[Path]:
    """Every ``*.zip`` in ``source`` plus every direct sub-folder that holds a ``SKILL.md``."""
    packs = sorted(candidate for candidate in source.glob("*.zip") if candidate.is_file())
    for child in sorted(candidate for candidate in source.iterdir() if candidate.is_dir()):
        if next(child.rglob("SKILL.md"), None) is not None:
            packs.append(child)
    return packs


def load_overrides(path: Path) -> dict[str, tuple[SkillCategory | None, tuple[ResponseShape, ...]]]:
    """Parse ``--category-map``: pack name → category, or → ``{category, shapes}``.

    Raises:
        SkillImportError: the file is not a JSON object or a value is malformed.
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        msg = f"{path}: cannot read category map ({exc})"
        raise SkillImportError(msg) from exc
    if not isinstance(raw, dict):
        msg = f"{path}: category map must be a JSON object"
        raise SkillImportError(msg)
    out: dict[str, tuple[SkillCategory | None, tuple[ResponseShape, ...]]] = {}
    for key, value in cast("dict[object, object]", raw).items():
        pack_key = str(key)
        # Underscore keys are comments: the map ships in the repo and must stay reviewable
        # without a second file explaining itself.
        if pack_key.startswith("_"):
            continue
        if isinstance(value, str):
            out[pack_key] = (parse_category(value), ())
            continue
        if not isinstance(value, dict):
            msg = f"{path}: {pack_key!r} must be a category string or an object"
            raise SkillImportError(msg)
        entry = cast("dict[object, object]", value)
        raw_category = entry.get("category")
        category = parse_category(str(raw_category)) if raw_category is not None else None
        raw_shapes = entry.get("shapes", [])
        if isinstance(raw_shapes, str):
            shapes = parse_shapes(raw_shapes)
        elif isinstance(raw_shapes, list):
            shapes = parse_shapes(",".join(str(item) for item in cast("list[object]", raw_shapes)))
        else:
            msg = f"{path}: {pack_key!r}.shapes must be a list or a comma-separated string"
            raise SkillImportError(msg)
        out[pack_key] = (category, shapes)
    return out


def load_descriptions(path: Path) -> dict[str, str]:
    """Parse ``--descriptions-map``: pack name → one Russian sentence about what it does.

    A value without Cyrillic is refused: the map exists to make the skill reachable from a
    Russian ask, and an English value pasted here would look configured while changing
    nothing (the selector compares tokens, not intent).

    Raises:
        SkillImportError: the file is unreadable, not an object, or a value is not Russian.
    """
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        msg = f"{path}: cannot read descriptions map ({exc})"
        raise SkillImportError(msg) from exc
    if not isinstance(raw, dict):
        msg = f"{path}: descriptions map must be a JSON object"
        raise SkillImportError(msg)
    out: dict[str, str] = {}
    for key, value in cast("dict[object, object]", raw).items():
        pack_key = str(key)
        if pack_key.startswith("_"):
            continue
        if not isinstance(value, str):
            msg = f"{path}: {pack_key!r} must be a string"
            raise SkillImportError(msg)
        text = " ".join(value.split())
        if not _CYRILLIC_RE.search(text):
            msg = f"{path}: {pack_key!r} has no Cyrillic — it cannot route a Russian ask"
            raise SkillImportError(msg)
        out[pack_key] = text
    return out


def update_lock(lock_path: Path, skills_root: Path, names: Sequence[str]) -> None:
    """Upsert lock entries for the skills just written, hashing what is on disk."""
    lock = load_product_lock(lock_path)
    for name in names:
        raw = (skills_root / name / "SKILL.md").read_text(encoding="utf-8")
        parsed = parse_skill_frontmatter(raw)
        lock = upsert_lock_entry(lock, name=name, version=parsed.version, content=raw)
    write_product_lock(lock_path, lock)


def update_manifest(skills_root: Path, outcomes: Sequence[Outcome]) -> None:
    """Record provenance for the skills just written (dotfile: never listed or hashed)."""
    manifest_path = skills_root / MANIFEST_NAME
    if manifest_path.is_file():
        existing = cast("_Manifest", json.loads(manifest_path.read_text(encoding="utf-8")))
    else:
        existing = {"version": 1, "entries": {}}
    entries = dict(existing.get("entries", {}))
    stamped = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    for outcome in outcomes:
        raw = (skills_root / outcome.name / "SKILL.md").read_text(encoding="utf-8")
        entries[outcome.name] = _ManifestEntry(
            origin=outcome.origin,
            origin_name=outcome.name,
            imported_at=stamped,
            version=parse_skill_frontmatter(raw).version,
            sha256=content_sha256(raw),
        )
    payload: _Manifest = {"version": 1, "entries": entries}
    manifest_path.write_text(json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")


def _resolve(path: str) -> Path:
    """Repo-relative unless absolute."""
    candidate = Path(path).expanduser()
    return candidate.resolve() if candidate.is_absolute() else (ROOT / candidate).resolve()


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Import Kimi / Agent-Skills packs into skills/procedural.")
    parser.add_argument("--source", required=True, help="Folder with downloaded *.zip packs or extracted skill folders")
    parser.add_argument("--skills-root", default=SKILLS_ROOT, help=f"Target root (default: {SKILLS_ROOT})")
    parser.add_argument("--lock", default=LOCK_PATH, help=f"Product lock (default: {LOCK_PATH})")
    parser.add_argument("--category", default=None, help=f"Area for packs without a map entry ({', '.join(SKILL_CATEGORIES)})")
    parser.add_argument("--shapes", default="", help="Comma-separated answer shapes applied to every imported pack")
    parser.add_argument("--category-map", default=None, help="JSON: pack name → category (or {category, shapes})")
    parser.add_argument(
        "--descriptions-map",
        default=None,
        help="JSON: pack name → one Russian sentence, prepended to the English description "
        "(required for the skill to be routable on a Russian ask)",
    )
    parser.add_argument(
        "--copy-scripts",
        action="store_true",
        help="Copy the pack's scripts/ and bin/ helper files into the skill folder (third-party "
        "code the agent may run; secrets are rejected and every path is containment-checked)",
    )
    parser.add_argument("--version", default=None, help="Explicit semver for new skills (default: 1.0.0 / patch bump)")
    parser.add_argument("--overwrite", action="store_true", help="Replace an existing skill of the same name")
    parser.add_argument("--infer-categories", action="store_true", help="Derive a missing category from name/description")
    parser.add_argument(
        "--allow-missing-scripts",
        default="",
        help="Comma-separated pack names (or '*' for all) to import as guidance-only when the body "
        "calls scripts the pack does not ship",
    )
    parser.add_argument(
        "--exclude",
        default="",
        help="Comma-separated pack names to leave out on purpose (reported as skipped, not as an error)",
    )
    parser.add_argument("--dry-run", action="store_true", help="Report only; write no SKILL.md, lock or manifest")
    return parser


def _report(outcomes: Sequence[Outcome]) -> None:
    for outcome in outcomes:
        print(f"{outcome.status:9} {outcome.name:32} {outcome.origin} {outcome.detail}".rstrip())
    counts = {status: sum(1 for item in outcomes if item.status == status) for status in get_args(Status)}
    print()
    print("  ".join(f"{status}={count}" for status, count in counts.items() if count))


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point; returns a process exit code (0 ok, 1 a pack failed, 2 bad input)."""
    args = _build_parser().parse_args(argv)
    source = Path(args.source).expanduser()
    if not source.is_dir():
        print(f"source not found: {source}")
        print("download the packs from https://www.kimi.ai/skills into that folder first")
        return 2

    skills_root = _resolve(args.skills_root)
    lock_path = _resolve(args.lock)
    if not skills_root.is_dir():
        print(f"skills root not found: {skills_root}")
        return 2

    try:
        overrides = load_overrides(Path(args.category_map)) if args.category_map else {}
        descriptions = load_descriptions(Path(args.descriptions_map)) if args.descriptions_map else {}
        cli_category = parse_category(args.category) if args.category else None
        cli_shapes = parse_shapes(args.shapes)
    except SkillImportError as exc:
        print(f"invalid arguments: {exc}")
        return 2

    if args.copy_scripts:
        print(
            "--copy-scripts: the packs' helper files will be written into the skill folders and "
            "the agent may run them. Secrets are rejected at import; nothing is executed here."
        )

    packs = discover_packs(source)
    if not packs:
        print(f"no .zip or skill folder found under {source}")
        return 2

    outcomes: list[Outcome] = []
    no_override: tuple[SkillCategory | None, tuple[ResponseShape, ...]] = (None, ())
    allowed_scripts = {item.strip() for item in args.allow_missing_scripts.split(",") if item.strip()}
    excluded = {item.strip() for item in args.exclude.split(",") if item.strip()}
    for pack_path in packs:
        if pack_path.stem in excluded:
            outcomes.append(Outcome(name=pack_path.stem, status="skipped", origin=pack_path.name, detail="excluded"))
            continue
        try:
            pack = (
                read_zip_pack(pack_path, keep_scripts=args.copy_scripts)
                if pack_path.is_file()
                else read_dir_pack(pack_path, keep_scripts=args.copy_scripts)
            )
            mapped_category, mapped_shapes = overrides.get(pack.origin_name, overrides.get("*", no_override))
            category = mapped_category or cli_category
            if category is None and args.infer_categories:
                category = infer_category(parse_pack_doc(pack, select_skill_md(pack)))
                print(f"inferred  {pack.origin_name:32} category={category}")
            outcomes.append(
                import_pack(
                    pack,
                    skills_root=skills_root,
                    category=category,
                    shapes=mapped_shapes or cli_shapes,
                    version=args.version,
                    overwrite=args.overwrite,
                    dry_run=args.dry_run,
                    allow_missing_scripts="*" in allowed_scripts or pack.origin_name in allowed_scripts,
                    copy_scripts=args.copy_scripts,
                    russian=descriptions.get(pack.origin_name),
                )
            )
        except SkillImportError as exc:
            outcomes.append(Outcome(name=pack_path.stem, status="error", origin=pack_path.name, detail=str(exc)))

    written = [outcome for outcome in outcomes if outcome.status in {"created", "updated"}]
    if written and not args.dry_run:
        update_lock(lock_path, skills_root, [outcome.name for outcome in written])
        update_manifest(skills_root, written)
        print(f"\nlock updated: {lock_path}")
        print("restart the API (the catalog caches its index) or call skill_manage to invalidate it")

    _report(outcomes)
    if args.dry_run:
        print("\ndry-run: nothing was written")
    return 1 if any(outcome.status == "error" for outcome in outcomes) else 0


if __name__ == "__main__":
    raise SystemExit(main())
