"""EDMS capture import/sanitize — mocks only, no stand access."""

from __future__ import annotations

import importlib.util
import json
import sys

from pathlib import Path

import pytest

from mcp_servers.edms.edms_adapter.models import CurrentUser, DocumentCard, DocumentHit, SliceDto

_ROOT = Path(__file__).resolve().parents[2]
#: Hand-authored capture (example.test, placeholder UUIDs). The name deliberately does not
#: match `.gitignore`'s ``edms_capture_*.json``: that rule protects *real* captures from
#: being committed, and this file is the synthetic one the unit test may rely on. Before
#: owner item 4 the fixture lived only in the author's WIP and a clean checkout failed.
_SAMPLE = Path(__file__).resolve().parent / "data" / "edms_synthetic_capture.json"


def _load_script(name: str):
    path = _ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), path)
    assert spec is not None
    assert spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def sanitize_mod():
    return _load_script("edms_sanitize.py")


@pytest.fixture()
def import_mod(sanitize_mod):
    # import module depends on edms_sanitize on sys.path via scripts/
    sys.path.insert(0, str(_ROOT / "scripts"))
    try:
        return _load_script("edms_capture_import.py")
    finally:
        pass


def test_import_rejects_jwt_without_echoing(tmp_path: Path, import_mod) -> None:
    poisoned = {
        "_schema": "edms_capture_v1",
        "requests": [],
        "leak": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.signaturepart",
    }
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(poisoned), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        import_mod.import_capture(path, raw_dir=tmp_path / "raw", fixtures_dir=tmp_path / "out")
    msg = str(exc.value)
    assert "secret-like" in msg
    assert "eyJ" not in msg


def test_import_rejects_bearer_without_echoing(tmp_path: Path, import_mod) -> None:
    poisoned = {
        "_schema": "edms_capture_v1",
        "requests": [],
        "h": "Bearer abcdefghijklmnop",
    }
    path = tmp_path / "bad_bearer.json"
    path.write_text(json.dumps(poisoned), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        import_mod.import_capture(path, raw_dir=tmp_path / "raw", fixtures_dir=tmp_path / "out")
    assert "secret-like" in str(exc.value)
    assert "abcdefghijklmnop" not in str(exc.value)


def test_sanitize_org_codes_preserve_type_and_length(tmp_path: Path, sanitize_mod) -> None:
    raw = {
        "id": "11111111-1111-4111-8111-111111111111",
        "orgId": "114",
        "postId": "42",
        "organizationId": "114",
    }
    raw_path = tmp_path / "raw" / "employee_me.json"
    raw_path.parent.mkdir(parents=True)
    raw_path.write_text(json.dumps(raw), encoding="utf-8")
    (tmp_path / "raw" / "_denylist.txt").write_text("", encoding="utf-8")
    out = sanitize_mod.sanitize_fixture_file(
        raw_path=raw_path,
        dest_path=tmp_path / "out" / "employee_me.json",
        stand_host="example.test",
        recorded_at="2026-12-03",
        denylist=[],
    )
    assert isinstance(out["orgId"], str)
    assert len(out["orgId"]) == 3
    assert out["orgId"].isdigit()
    assert out["orgId"] != "114"
    assert out["organizationId"] == out["orgId"]  # same source value → same map
    assert out["postId"] != "42"
    assert len(out["postId"]) == 2
    assert out["postId"].isdigit()


def test_sanitize_uuid_deterministic_and_structure(tmp_path: Path, sanitize_mod) -> None:
    raw = {
        "id": "11111111-1111-4111-8111-111111111111",
        "status": "REGISTERED",
        "firstName": "Иван",
        "createDate": "2024-01-15T10:00:00Z",
        "nullable": None,
        "nested": {"departmentId": "22222222-2222-4222-8222-222222222222"},
    }
    raw_path = tmp_path / "raw" / "employee_me.json"
    raw_path.parent.mkdir(parents=True)
    raw_path.write_text(json.dumps(raw), encoding="utf-8")
    denylist = ["Иван"]
    (tmp_path / "raw" / "_denylist.txt").write_text("Иван\n", encoding="utf-8")
    dest1 = tmp_path / "out1" / "employee_me.json"
    dest2 = tmp_path / "out2" / "employee_me.json"
    a = sanitize_mod.sanitize_fixture_file(
        raw_path=raw_path,
        dest_path=dest1,
        stand_host="example.test",
        recorded_at="2026-12-03",
        denylist=denylist,
    )
    b = sanitize_mod.sanitize_fixture_file(
        raw_path=raw_path,
        dest_path=dest2,
        stand_host="example.test",
        recorded_at="2026-12-03",
        denylist=denylist,
    )
    assert a["id"] == b["id"]
    assert a["nested"]["departmentId"] == b["nested"]["departmentId"]
    assert a["status"] == "REGISTERED"
    assert a["nullable"] is None
    assert a.get("_synthetic") is None
    assert a["_source"] == "recorded"
    assert a["_sanitized"] is True
    assert a["firstName"] != "Иван"
    assert a["createDate"] < "2024-01-15T10:00:00Z" or a["createDate"].startswith("2022")


def test_sanitize_truncates_lists(tmp_path: Path, sanitize_mod) -> None:
    raw = {
        "number": 0,
        "size": 5,
        "numberOfElements": 5,
        "hasNext": False,
        "content": [{"id": f"bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb{i}", "status": "DRAFT"} for i in range(5)],
    }
    raw_path = tmp_path / "full_search.json"
    raw_path.write_text(json.dumps(raw), encoding="utf-8")
    out = sanitize_mod.sanitize_fixture_file(
        raw_path=raw_path,
        dest_path=tmp_path / "out.json",
        stand_host="example.test",
        recorded_at="2026-12-03",
        denylist=[],
    )
    assert len(out["content"]) == 3
    assert out["numberOfElements"] == 5
    assert "truncated to 3" in str(out.get("_note", ""))


def test_sanitize_denylist_hit_fails(tmp_path: Path, sanitize_mod) -> None:
    # Force a path where PII key is not scrubbed: put denylist token under enum-only key misuse
    # by embedding in a non-PII free-form key that transform leaves if not matched — use shortSummary.
    # After sanitize firstName is replaced; denylist on original must not remain.
    raw = {"id": "11111111-1111-4111-8111-111111111111", "status": "SENT", "noteField": "KEEP_SECRET_TOKEN"}
    raw_path = tmp_path / "x.json"
    raw_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        sanitize_mod.sanitize_fixture_file(
            raw_path=raw_path,
            dest_path=tmp_path / "out.json",
            stand_host="example.test",
            recorded_at="2026-12-03",
            denylist=["KEEP_SECRET_TOKEN"],
        )
    assert "denylist hit" in str(exc.value)
    assert "KEEP_SECRET_TOKEN" not in str(exc.value)


def test_sanitize_skips_when_no_raw(tmp_path: Path, sanitize_mod) -> None:
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    synthetic = {"_synthetic": True, "id": "00000000-0000-0000-0000-000000000099"}
    target = fixtures / "orphan.json"
    target.write_text(json.dumps(synthetic), encoding="utf-8")
    written = sanitize_mod.sanitize_raw_tree(
        raw_dir=tmp_path / "missing_raw",
        fixtures_dir=fixtures,
        stand_host="example.test",
        recorded_at="2026-12-03",
    )
    assert written == []
    assert json.loads(target.read_text(encoding="utf-8"))["_synthetic"] is True


def test_sample_capture_import_parses_models(tmp_path: Path, import_mod) -> None:
    raw_dir = tmp_path / "raw"
    out_dir = tmp_path / "fixtures"
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    result = import_mod.import_capture(
        _SAMPLE,
        raw_dir=raw_dir,
        fixtures_dir=out_dir,
        docs_dir=docs_dir,
    )
    assert result["stand"] == "example.test"
    me = json.loads((out_dir / "employee_me.json").read_text(encoding="utf-8"))
    assert me["_source"] == "recorded"
    assert me.get("_synthetic") is None
    assert "Уникалимя" not in json.dumps(me, ensure_ascii=False)
    user = CurrentUser.model_validate(me)
    assert user.id is not None
    card = DocumentCard.model_validate(json.loads((out_dir / "document_get.json").read_text(encoding="utf-8")))
    assert card.status == "REGISTERED"
    page = SliceDto[DocumentHit].model_validate(json.loads((out_dir / "full_search.json").read_text(encoding="utf-8")))
    assert len(page.content) == 3
    assert (docs_dir / "EDMS_STAND_PROBE.md").is_file()
    assert (docs_dir / "EDMS_FIXTURE_DIFF.md").is_file()


def test_the_sample_fixture_is_committed_and_synthetic() -> None:
    """Reproducibility gate (owner item 4): a clean checkout must find this file.

    It used to live only as an untracked ``edms_capture_sample.json`` (matched by
    ``.gitignore``'s ``edms_capture_*.json``), so ``tests/unit`` was red outside the
    author's working copy. The fixture is in git under a non-ignored name and carries no
    real stand: ``example.test``, placeholder UUIDs, a capture-only placeholder person.
    """
    assert _SAMPLE.is_file(), f"missing synthetic capture fixture {_SAMPLE.name}"
    payload = json.loads(_SAMPLE.read_text(encoding="utf-8"))
    assert payload["_schema"] == "edms_capture_v1"
    assert payload["_stand_origin"] == "https://example.test"
    text = _SAMPLE.read_text(encoding="utf-8")
    assert "eyJ" not in text, "a JWT must never be committed, even an expired one"
