#!/usr/bin/env python
"""Sanitize recorded EDMS fixtures: _raw → tests/fixtures/edms (no secrets)."""

from __future__ import annotations

import argparse
import json
import re
import uuid

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
_FIXTURES = _ROOT / "tests" / "fixtures" / "edms"
_RAW = _FIXTURES / "_raw"
_DENYLIST = _RAW / "_denylist.txt"

_JWT_RE = re.compile(r"eyJ[\w-]+\.[\w-]+\.[\w-]+")
_BEARER_RE = re.compile(r"Bearer\s+\S{8,}", re.IGNORECASE)
_UUID_RE = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RE = re.compile(r"\+?\d[\d\-\s()]{7,}\d")

# Keys whose values are treated as PII strings (not enums).
# Nested objects (`post`, `country`, `meIo`, …) are walked; leaf names matching
# this set / `*name` / email-shape are scrubbed. UUID leaves (incl. `grifIds`)
# are remapped. Org/post codes (`orgId`, `postId`, …) are remapped with the
# same wire type and string length (digit→digit) so fixtures stay non-identifying.
#
# Debt: denylist + key denylist can miss a new free-text field. Move to an
# allowlist of known-safe keys **before the first commit of recorded fixtures**
# (a commit freezes values in git history).
_PII_KEYS = frozenset(
    {
        "firstName",
        "lastName",
        "middleName",
        "fullPostName",
        "fullName",
        "email",
        "mail",
        "login",
        "username",
        "phone",
        "mobile",
        "departmentName",
        "organizationName",
        "orgName",
        "shortSummary",
        "summary",
        "regNumber",
        "title",
        "name",
        "description",
        "content",
        "text",
        "address",
        # Nested CurrentUser / host-cache leaves seen on stand screenshots:
        "postName",
        "countryName",
        "displayName",
    }
)

# Organization / post codes: keep type (str) and length; never leave stand values.
_ORG_CODE_KEYS = frozenset(
    {
        "orgId",
        "org_id",
        "organizationId",
        "organization_id",
        "postId",
        "post_id",
    }
)

# Enum-like keys: leave values untouched.
_ENUM_KEYS = frozenset(
    {
        "status",
        "docCategoryConstant",
        "authority",
        "authorities",
        "localization",
        "authType",
        "tokenType",
        "docInArchive",
        "category",
        "type",
        "role",
        "roles",  # role UUIDs still remapped as UUIDs; string roles left
    }
)

_NS = uuid.UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")  # URL namespace
_DATE_SHIFT = timedelta(days=400)

_FAKE_FIRST = ("Алексей", "Мария", "Дмитрий", "Елена", "Сергей")
_FAKE_LAST = ("Смирнов", "Козлова", "Новиков", "Морозова", "Волков")
_FAKE_MIDDLE = ("Александрович", "Ивановна", "Петрович", "Сергеевна", "Николаевич")


def _fail(msg: str) -> None:
    raise SystemExit(msg)


def scan_secrets(text: str, *, where: str) -> None:
    """Fail if JWT/Bearer-like material is present (message must not echo the match)."""
    if _JWT_RE.search(text) or _BEARER_RE.search(text):
        _fail(f"secret-like token detected in {where}")


def load_denylist(path: Path = _DENYLIST) -> list[str]:
    if not path.exists():
        return []
    items: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if s and not s.startswith("#"):
            items.append(s)
    return items


def write_denylist(items: list[str], path: Path = _DENYLIST) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    unique: list[str] = []
    seen: set[str] = set()
    for raw in items:
        s = raw.strip()
        if len(s) < 2:
            continue
        key = s.casefold()
        if key in seen:
            continue
        seen.add(key)
        unique.append(s)
    path.write_text("\n".join(unique) + ("\n" if unique else ""), encoding="utf-8")


class Sanitizer:
    """Deterministic PII scrubber preserving JSON shape."""

    def __init__(self, *, stand_host: str, recorded_at: str, denylist: list[str]) -> None:
        self.stand_host = stand_host
        self.recorded_at = recorded_at
        self.denylist = denylist
        self._uuid_map: dict[str, str] = {}
        self._str_map: dict[str, str] = {}
        self._name_i = 0

    def map_uuid(self, value: str) -> str:
        key = value.casefold()
        if key not in self._uuid_map:
            self._uuid_map[key] = str(uuid.uuid5(_NS, f"edms-fixture:{key}"))
        return self._uuid_map[key]

    def map_org_code(self, key: str, value: str) -> str:
        """Deterministic stand-safe code: same length, digit↔digit when possible.

        Key is unused in the map id so the same stand value (e.g. ``114`` on
        ``orgId`` and ``organizationId``) stays consistent inside one fixture.
        """
        del key
        cache_key = f"orgcode:{value}"
        if cache_key in self._str_map:
            return self._str_map[cache_key]
        n = max(1, len(value))
        digest = uuid.uuid5(_NS, f"edms-orgcode:{value}").hex
        if value.isdigit():
            digits = "".join(str(int(ch, 16) % 10) for ch in digest)
            out = (digits * ((n // len(digits)) + 1))[:n]
            if out == value:
                # Avoid identity mapping on short codes like "114".
                flipped = "".join(str((int(d) + 1) % 10) for d in out)
                out = flipped
        else:
            out = (digest * ((n // len(digest)) + 1))[:n]
        self._str_map[cache_key] = out
        return out

    def _fake_person_piece(self, original: str, kind: str) -> str:
        idx = self._name_i % 5
        self._name_i += 1
        if kind == "first":
            base = _FAKE_FIRST[idx]
        elif kind == "last":
            base = _FAKE_LAST[idx]
        else:
            base = _FAKE_MIDDLE[idx]
        # Preserve approximate length with padding/truncation of Cyrillic filler.
        if len(base) < len(original):
            base = (base + ("о" * (len(original) - len(base))))[: len(original)]
        elif len(base) > len(original) >= 2:
            base = base[: len(original)]
        return base

    def map_pii_string(self, key: str, value: str) -> str:
        cache_key = f"{key}:{value}"
        if cache_key in self._str_map:
            return self._str_map[cache_key]
        if _EMAIL_RE.fullmatch(value.strip()):
            out = f"user{len(self._str_map)}@example.test"
        elif key in {"firstName", "first_name"}:
            out = self._fake_person_piece(value, "first")
        elif key in {"lastName", "last_name"}:
            out = self._fake_person_piece(value, "last")
        elif key in {"middleName", "middle_name"}:
            out = self._fake_person_piece(value, "middle")
        elif key in {"login", "username"}:
            out = f"user{len(self._str_map):04d}"
        elif key in {"phone", "mobile"} or _PHONE_RE.fullmatch(value.strip()):
            out = "+375290000000"
        elif key == "regNumber":
            out = "00/00"
        elif key in {"shortSummary", "summary", "title", "description", "text"}:
            out = "Обезличенный текст документа"
        elif key in {"departmentName", "organizationName", "orgName", "name"}:
            out = "Обезличенное подразделение"
        elif key in {"fullPostName", "fullName"}:
            out = "Смирнов Алексей Александрович"
        else:
            out = "REDACTED"
        self._str_map[cache_key] = out
        return out

    def shift_date(self, value: str) -> str:
        text = value.strip()
        candidates = (
            ("%Y-%m-%dT%H:%M:%S.%f%z", text.replace("Z", "+0000")),
            ("%Y-%m-%dT%H:%M:%S%z", text.replace("Z", "+0000")),
            ("%Y-%m-%d", text[:10] if len(text) >= 10 else text),
        )
        for fmt, candidate in candidates:
            try:
                dt = datetime.strptime(candidate, fmt)  # noqa: DTZ007 — tz set below
            except ValueError:
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            shifted = dt - _DATE_SHIFT
            if "T" in text:
                return shifted.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            return shifted.date().isoformat()
        return value

    def transform(self, node: Any, *, key: str | None = None, path: str = "$") -> Any:
        if isinstance(node, dict):
            out: dict[str, Any] = {}
            for k, v in node.items():
                if k.startswith("_"):
                    continue
                out[k] = self.transform(v, key=k, path=f"{path}.{k}")
            return out
        if isinstance(node, list):
            return [self.transform(item, key=key, path=f"{path}[{i}]") for i, item in enumerate(node)]
        if isinstance(node, str):
            scan_secrets(node, where=path)
            if key in _ENUM_KEYS and key != "roles":
                return node
            if key == "roles" and not _UUID_RE.fullmatch(node):
                return node
            if key in _ORG_CODE_KEYS:
                return self.map_org_code(key, node)
            if _UUID_RE.fullmatch(node):
                return self.map_uuid(node)
            if key in _PII_KEYS or _EMAIL_RE.search(node) or (key and key.lower().endswith("name")):
                # Nested free text under enum-ish parents still scrubbed when PII key.
                if key in _ENUM_KEYS and key not in _PII_KEYS:
                    return node
                return self.map_pii_string(key or "text", node)
            if "T" in node and node[:4].isdigit():
                return self.shift_date(node)
            # Scrub UUIDs embedded in longer strings.
            if _UUID_RE.search(node):
                return _UUID_RE.sub(lambda m: self.map_uuid(m.group(0)), node)
            return node
        return node

    def truncate_lists(self, payload: dict[str, Any]) -> dict[str, Any]:
        note_parts: list[str] = []
        for list_key in ("content", "hits"):
            items = payload.get(list_key)
            if isinstance(items, list) and len(items) > 3:
                payload[list_key] = items[:3]
                note_parts.append("content truncated to 3 items")
        if note_parts:
            existing = payload.get("_note")
            extra = "; ".join(dict.fromkeys(note_parts))
            payload["_note"] = f"{existing}; {extra}" if isinstance(existing, str) and existing else extra
        return payload

    def finalize(self, payload: dict[str, Any]) -> dict[str, Any]:
        cleaned = self.transform(payload)
        if not isinstance(cleaned, dict):
            _fail("top-level fixture must be an object")
        cleaned = self.truncate_lists(cleaned)
        cleaned.pop("_synthetic", None)
        cleaned["_source"] = "recorded"
        cleaned["_stand"] = self.stand_host
        cleaned["_recorded_at"] = self.recorded_at
        cleaned["_sanitized"] = True
        return cleaned


def assert_denylist_clean(payload: Any, denylist: list[str], *, file_label: str) -> None:
    """Fail if any denylist token remains (case-insensitive); do not print the value."""

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k.startswith("_"):
                    continue
                walk(v, f"{path}.{k}")
            return
        if isinstance(node, list):
            for i, item in enumerate(node):
                walk(item, f"{path}[{i}]")
            return
        if not isinstance(node, str):
            return
        hay = node.casefold()
        for banned in denylist:
            piece = banned.casefold()
            if len(piece) >= 2 and piece in hay:
                _fail(f"denylist hit in {file_label} at {path}")

    walk(payload, "$")


def host_from_origin(origin: str) -> str:
    text = origin.strip()
    if "://" in text:
        text = text.split("://", 1)[1]
    return text.split("/", 1)[0]


def sanitize_fixture_file(
    *,
    raw_path: Path,
    dest_path: Path,
    stand_host: str,
    recorded_at: str,
    denylist: list[str],
) -> dict[str, Any]:
    raw_text = raw_path.read_text(encoding="utf-8")
    scan_secrets(raw_text, where=str(raw_path))
    data = json.loads(raw_text)
    if not isinstance(data, dict):
        _fail(f"{raw_path.name}: expected object")
    sanitizer = Sanitizer(stand_host=stand_host, recorded_at=recorded_at, denylist=denylist)
    out = sanitizer.finalize(deepcopy(data))
    rendered = json.dumps(out, ensure_ascii=False, indent=2) + "\n"
    scan_secrets(rendered, where=f"sanitized:{dest_path.name}")
    assert_denylist_clean(out, denylist, file_label=dest_path.name)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    dest_path.write_text(rendered, encoding="utf-8")
    return out


def sanitize_raw_tree(
    *,
    raw_dir: Path = _RAW,
    fixtures_dir: Path = _FIXTURES,
    stand_host: str,
    recorded_at: str,
) -> list[str]:
    denylist = load_denylist(raw_dir / "_denylist.txt")
    written: list[str] = []
    if not raw_dir.exists():
        return written
    for raw_path in sorted(raw_dir.glob("*.json")):
        if raw_path.name.startswith("_"):
            continue
        # Preserve relative layout for errors/*.json via name prefix.
        name = raw_path.stem
        if name.startswith("errors__"):
            dest = fixtures_dir / "errors" / f"{name.removeprefix('errors__')}.json"
        else:
            dest = fixtures_dir / f"{name}.json"
        sanitize_fixture_file(
            raw_path=raw_path,
            dest_path=dest,
            stand_host=stand_host,
            recorded_at=recorded_at,
            denylist=denylist,
        )
        try:
            written.append(str(dest.resolve().relative_to(_ROOT.resolve()).as_posix()))
        except ValueError:
            written.append(dest.as_posix())
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, default=_RAW)
    parser.add_argument("--fixtures-dir", type=Path, default=_FIXTURES)
    parser.add_argument("--stand", required=True, help="Stand host without path (e.g. next.edo.iba)")
    parser.add_argument("--recorded-at", default=datetime.now(UTC).strftime("%Y-%m-%d"))
    args = parser.parse_args(argv)
    written = sanitize_raw_tree(
        raw_dir=args.raw_dir,
        fixtures_dir=args.fixtures_dir,
        stand_host=args.stand,
        recorded_at=args.recorded_at,
    )
    print(f"sanitized {len(written)} fixture(s)")
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
