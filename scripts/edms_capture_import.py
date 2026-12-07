#!/usr/bin/env python
"""Import a browser EDMS capture JSON into tests/fixtures/edms/_raw and sanitize.

Run from the repo root so ``mcp_servers`` resolves::

    cd <repo-root>
    uv run python scripts/edms_capture_import.py path/to/edms_capture_*.json

If you invoke the script from another cwd, set ``PYTHONPATH=<repo-root>``.
Without that, import fails with ``ModuleNotFoundError: mcp_servers``.

For a dry run without touching committed fixtures, pass ``--raw-dir`` /
``--fixtures-dir`` under a temp directory. Probe/diff still write to ``docs/`` —
move or discard those files after a sample run.
"""

from __future__ import annotations

import argparse
import json
import sys

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT / "scripts"))

from edms_sanitize import (  # noqa: E402
    _FIXTURES,
    _RAW,
    host_from_origin,
    sanitize_raw_tree,
    scan_secrets,
    write_denylist,
)

# Capture request ``name`` → fixture basename (errors__* → errors/*.json).
_NAME_TO_FIXTURE: dict[str, str] = {
    "employee_me": "employee_me",
    "document_get": "document_get",
    "full_search": "full_search",
    "full_search_empty": "full_search_empty",
    "full_search_archive": "full_search_archive",
    "document_list": "document_list",
    "document_list_full_true": "document_list_full_true",
    "document_list_full_false": "document_list_full_false",
    "employee_search": "employee_search",
    "document_404": "errors__document_404",
    "me_no_auth": "errors__no_auth_401",
    "me_bad_token": "errors__bad_token",
}


def _as_dict(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


def _collect_denylist(capture: dict[str, Any], bodies: dict[str, Any]) -> list[str]:
    items: list[str] = []
    inputs = _as_dict(capture.get("_capture_inputs")) or {}
    for key in ("query", "lastName", "docId"):
        val = inputs.get(key)
        if isinstance(val, str) and val.strip():
            items.append(val.strip())

    me = _as_dict(bodies.get("employee_me"))
    if me:
        for key in (
            "firstName",
            "lastName",
            "middleName",
            "fullPostName",
            "email",
            "login",
            "username",
            "departmentName",
            "organizationName",
            "orgName",
        ):
            val = me.get(key)
            if isinstance(val, str) and val.strip():
                items.append(val.strip())
                # Parts of FIO for substring denylist.
                items.extend(part for part in val.replace(",", " ").split() if len(part) >= 2)

    doc = _as_dict(bodies.get("document_get"))
    if doc:
        for key in ("shortSummary", "summary", "regNumber", "title"):
            val = doc.get(key)
            if isinstance(val, str) and val.strip():
                items.append(val.strip())
    return items


def _body_keys(body: Any) -> list[str]:
    if isinstance(body, dict):
        return sorted(str(k) for k in body)
    return []


def _page_shape(body: Any) -> dict[str, bool]:
    if not isinstance(body, dict):
        return {}
    fields = (
        "totalElements",
        "totalPages",
        "number",
        "size",
        "first",
        "last",
        "empty",
        "content",
        "numberOfElements",
        "hasNext",
    )
    return {name: name in body for name in fields}


def write_stand_probe(capture: dict[str, Any], dest: Path) -> None:
    by_name = {str(r.get("name")): r for r in capture.get("requests", []) if isinstance(r, dict)}
    jwt = capture.get("jwt_probe") if isinstance(capture.get("jwt_probe"), dict) else {}
    notes = capture.get("_notes") if isinstance(capture.get("_notes"), list) else []

    def status_of(name: str) -> str:
        row = by_name.get(name)
        if row is None:
            return "не определено"
        st = row.get("status")
        return str(st) if st is not None else "не определено"

    fs = by_name.get("full_search")
    opensearch = "не определено"
    if fs is not None:
        st = fs.get("status")
        if st == 200:
            opensearch = "вероятно включён (HTTP 200)"
        elif st in {404, 503}:
            opensearch = "выключен или недоступен (HTTP " + str(st) + ")"
        else:
            opensearch = f"не определено (HTTP {st})"

    lines = [
        "# EDMS stand probe (recorded)",
        "",
        f"**Stand origin:** `{capture.get('_stand_origin', 'не определено')}`  ",
        f"**Recorded at:** `{capture.get('_recorded_at', 'не определено')}`  ",
        "",
        "> Values of tokens, names, and document text are omitted. Fill gaps only from capture metadata.",
        "",
        "## How to re-import",
        "",
        "From repo root (required so `mcp_servers` imports):",
        "",
        "```bash",
        "uv run python scripts/edms_capture_import.py path/to/edms_capture_*.json",
        "```",
        "",
        "Other cwd: `PYTHONPATH=<repo-root>` before the same command.",
        "",
        "## OpenSearch / full-search",
        "",
        f"- `GET /api/full-search` status: **{status_of('full_search')}** → {opensearch}",
        f"- Notes: {', '.join(str(n) for n in notes) if notes else 'нет'}",
        "",
        "### Pagination shape (fields present)",
        "",
        "#### full_search",
        "",
        "```",
        json.dumps(_page_shape((fs or {}).get("body")), ensure_ascii=False, indent=2),
        "```",
        "",
        "#### document_list",
        "",
        "```",
        json.dumps(_page_shape((by_name.get("document_list") or {}).get("body")), ensure_ascii=False, indent=2),
        "```",
        "",
        "## docInArchive observations",
        "",
        f"- BASE: {status_of('full_search')}",
        f"- ARCHIVE: {status_of('full_search_archive')}",
        f"- ALL: {status_of('full_search_all')}",
        f"- true (non-canon probe): {status_of('full_search_doc_in_archive_true')}",
        f"- false (non-canon probe): {status_of('full_search_doc_in_archive_false')}",
        "",
        "## JWT probe (no claim values)",
        "",
    ]
    if jwt.get("decoded") is False:
        lines.append("- decoded: **false**")
    else:
        header = jwt.get("header") if isinstance(jwt.get("header"), dict) else {}
        lines.extend(
            [
                f"- alg: `{header.get('alg', 'не определено')}`",
                f"- kid present: `{header.get('kid', 'не определено')}`",
                f"- typ: `{header.get('typ', 'не определено')}`",
                f"- claim_names: `{jwt.get('claim_names', [])}`",
                f"- ttl_seconds: `{jwt.get('ttl_seconds', 'не определено')}`",
                f"- me.id matches sub: `{jwt.get('me_id_matches_sub', 'не определено')}`",
                f"- me.id matches tokenId: `{jwt.get('me_id_matches_tokenId', 'не определено')}`",
            ]
        )
    lines.extend(
        [
            "",
            "## JWKS path statuses",
            "",
            f"- `/.well-known/jwks.json`: {status_of('jwks_well_known')}",
            f"- `/api/.well-known/jwks.json`: {status_of('jwks_api_well_known')}",
            f"- `/oauth2/jwks`: {status_of('jwks_oauth2')}",
            "",
            "## Error body key shapes (no values)",
            "",
            (
                f"- no Authorization (`me_no_auth`): status={status_of('me_no_auth')} "
                f"keys=`{_body_keys((by_name.get('me_no_auth') or {}).get('body'))}`"
            ),
            (
                f"- bad token (`me_bad_token`): status={status_of('me_bad_token')} "
                f"keys=`{_body_keys((by_name.get('me_bad_token') or {}).get('body'))}`"
            ),
            (
                f"- document 404: status={status_of('document_404')} "
                f"keys=`{_body_keys((by_name.get('document_404') or {}).get('body'))}`"
            ),
            "",
            "## Expired token (manual follow-up)",
            "",
            "Record both message-hash bools; same status+keys → prefer one widget 401 path.",
            "pass2 still 200 → report SED accepts expired. host_refreshed+401 → revoked-or-expired.",
            "",
            "- malformed / bad-signature / expired fingerprints: **не определено**",
            "- message_equals_* bools / message_has_expired / host_refreshed_during_wait / pass2: **не определено**",
            "",
            "## Hints for decisions",
            "",
            "- Model A (JWKS): requires asymmetric `alg` **and** a JWKS path returning HTTP 200.",
            "- Pagination: prefer Slice fields "
            "(`number`, `size`, `numberOfElements`, `hasNext`, `content`) when `totalElements` absent.",
            "",
        ]
    )
    dest.write_text("\n".join(lines), encoding="utf-8")


def write_fixture_diff(bodies: dict[str, Any], dest: Path) -> None:
    """Compare recorded bodies to W1 wire models (field names only)."""
    from mcp_servers.edms.edms_adapter.models import CurrentUser, DocumentCard, DocumentHit, EmployeeHit, SliceDto

    sections: list[str] = [
        "# EDMS fixture diff (recorded vs W1 models)",
        "",
        "Models are **not** auto-expanded. Extra recorded fields stay ignored by WireDto.",
        "",
    ]

    def section(title: str, body: Any, model_fields: set[str], highlight: bool = False) -> None:
        sections.append(f"## {title}")
        sections.append("")
        if not isinstance(body, dict):
            sections.append("нет записанного объекта")
            sections.append("")
            return
        # Strip meta if present.
        keys = {k for k in body if not str(k).startswith("_")}
        # For slice envelopes, compare hit element fields if content present.
        extra = sorted(keys - model_fields)
        missing = sorted(model_fields - keys)
        if highlight:
            sections.append("**Auth path (exchange uses `id` / `orgId` from me).**")
            sections.append("")
        sections.append(f"- recorded keys: `{sorted(keys)}`")
        sections.append(f"- in recorded, absent from model: `{extra}`")
        sections.append(f"- in model, absent from recorded: `{missing}`")
        type_notes: list[str] = []
        for k in sorted(keys & model_fields):
            val = body.get(k)
            type_notes.append(f"{k}:{type(val).__name__}")
        sections.append(f"- recorded types (intersection): `{type_notes}`")
        sections.append("")

    me_fields = {
        "id",
        "firstName",
        "lastName",
        "middleName",
        "fullPostName",
        "departmentId",
        "departmentName",
        "roles",
        "authorities",
    }
    # orgId is required by exchange but not on CurrentUser model yet — call out.
    section("employee/me → CurrentUser", bodies.get("employee_me"), me_fields, highlight=True)
    me = _as_dict(bodies.get("employee_me"))
    if me is not None:
        sections.append("### Exchange-critical")
        sections.append("")
        sections.append(f"- `id` present: {'да' if me.get('id') is not None else 'нет'}")
        sections.append(
            f"- `orgId` present: {'да' if me.get('orgId') is not None else 'нет (модель CurrentUser пока без orgId)'}"
        )
        sections.append("")

    card_fields = {
        "id",
        "organizationId",
        "docCategoryConstant",
        "createDate",
        "regDate",
        "regNumber",
        "shortSummary",
        "status",
    }
    section("document_get → DocumentCard", bodies.get("document_get"), card_fields)

    hit_fields = {"id", "shortSummary", "regNumber", "status", "docCategoryConstant"}
    fs = _as_dict(bodies.get("full_search"))
    first_hit = None
    if fs and isinstance(fs.get("content"), list) and fs["content"]:
        first_hit = fs["content"][0]
    section("full_search[0] → DocumentHit", first_hit, hit_fields)

    emp_page = _as_dict(bodies.get("employee_search"))
    first_emp = None
    if emp_page and isinstance(emp_page.get("content"), list) and emp_page["content"]:
        first_emp = emp_page["content"][0]
    emp_fields = {"id", "lastName", "firstName", "middleName", "fullPostName", "department", "fired"}
    section("employee_search[0] → EmployeeHit", first_emp, emp_fields)

    # Touch imports so a missing model fails import loudly in CI.
    _models = (CurrentUser, DocumentCard, DocumentHit, EmployeeHit, SliceDto)
    if any(model is None for model in _models):
        raise SystemExit("W1 models failed to import")
    dest.write_text("\n".join(sections), encoding="utf-8")


def import_capture(
    capture_path: Path,
    *,
    raw_dir: Path = _RAW,
    fixtures_dir: Path = _FIXTURES,
    docs_dir: Path | None = None,
) -> dict[str, Any]:
    text = capture_path.read_text(encoding="utf-8")
    scan_secrets(text, where=str(capture_path.name))
    capture = json.loads(text)
    if not isinstance(capture, dict):
        raise SystemExit("capture root must be an object")
    if capture.get("_schema") != "edms_capture_v1":
        raise SystemExit("unsupported or missing _schema (expected edms_capture_v1)")

    raw_dir.mkdir(parents=True, exist_ok=True)
    requests = capture.get("requests")
    if not isinstance(requests, list):
        raise SystemExit("capture.requests must be a list")

    bodies: dict[str, Any] = {}
    for row in requests:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "")
        fixture = _NAME_TO_FIXTURE.get(name)
        if fixture is None:
            continue
        body = row.get("body")
        # Skip oversized / non-object bodies for fixture replacement.
        if isinstance(body, dict) and body.get("body_too_large"):
            continue
        if body is None:
            continue
        raw_name = f"{fixture}.json"
        out_path = raw_dir / raw_name
        payload = body if isinstance(body, dict) else {"_non_object_body": body, "status": row.get("status")}
        rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        scan_secrets(rendered, where=raw_name)
        out_path.write_text(rendered, encoding="utf-8")
        bodies[name] = payload

    denylist = _collect_denylist(capture, bodies)
    write_denylist(denylist, raw_dir / "_denylist.txt")

    stand = host_from_origin(str(capture.get("_stand_origin") or "unknown"))
    recorded_at = str(capture.get("_recorded_at") or datetime.now(UTC).strftime("%Y-%m-%d"))
    if "T" in recorded_at:
        recorded_at = recorded_at.split("T", 1)[0]

    written = sanitize_raw_tree(
        raw_dir=raw_dir,
        fixtures_dir=fixtures_dir,
        stand_host=stand,
        recorded_at=recorded_at,
    )

    docs = docs_dir or (_ROOT / "docs")
    write_stand_probe(capture, docs / "EDMS_STAND_PROBE.md")
    write_fixture_diff(bodies, docs / "EDMS_FIXTURE_DIFF.md")

    return {"fixtures_written": written, "stand": stand, "bodies": list(bodies)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture_json", type=Path, help="Downloaded edms_capture_*.json")
    parser.add_argument("--raw-dir", type=Path, default=_RAW)
    parser.add_argument("--fixtures-dir", type=Path, default=_FIXTURES)
    args = parser.parse_args(argv)
    if not args.capture_json.is_file():
        raise SystemExit(f"file not found: {args.capture_json}")
    result = import_capture(args.capture_json, raw_dir=args.raw_dir, fixtures_dir=args.fixtures_dir)
    print(f"imported stand={result['stand']} fixtures={len(result['fixtures_written'])}")
    for path in result["fixtures_written"]:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
