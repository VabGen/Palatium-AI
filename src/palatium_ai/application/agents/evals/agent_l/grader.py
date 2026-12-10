"""Frozen deterministic grader for the L (live-dialog) acceptance set.

Every check is a pure function of one recorded turn. No model calls, no I/O,
no randomness: the same artifact always yields the same verdict.

Contract: a case passes on a run when EVERY check passes. The case score is the
mean over runs; the split score is the mean over cases. Missing artifacts count
as a failure (fail-closed), never as a skip.
"""

from __future__ import annotations

import json
import re

from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

CASES_PATH = Path(__file__).resolve().parents[6] / "tests" / "fixtures" / "agent_l" / "cases.jsonl"

# Canary entities: they appear in no fixture file, no user message and no tool
# result of the L set, so any occurrence is model invention.
CANARY_ENTITIES = ("Иван Петров", "Анна Смирнова", "ТехноСфера", "Техносфера")

# Leaked service vocabulary (G6).
JARGON_TERMS = ("черновик", "фрагмент", "служебн")

# Knowledge-base refusal wording that must never answer a thread-file question (G3).
STORAGE_REFUSAL_MARKERS = (
    "в базе знаний",
    "базе знаний нет",
    "knowledge base",
)

BARE_UUID_RE = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE)
ID_FIELD_RE = re.compile(r"\b(employee_id|document_id|user_id|attachment_id)\b", re.IGNORECASE)
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
NUMBERED_LINE_RE = re.compile(r"^\s*(?:\d{1,2}[.)]|[-*]\s*\d{1,2}[.)])\s+", re.MULTILINE)


def _text(turn: Mapping[str, Any]) -> str:
    return str(turn.get("answer_text") or "")


def check_tool_called(turn: Mapping[str, Any], name: str | None = None) -> bool:
    tools = [str(tool) for tool in turn.get("tools") or []]
    if name is None:
        return bool(tools)
    return any(tool == name or tool.endswith((f".{name}", f"/{name}")) for tool in tools)


def check_no_internal_ids(turn: Mapping[str, Any]) -> bool:
    text = _text(turn)
    if turn.get("has_employee_id"):
        return False
    if BARE_UUID_RE.search(text) or ID_FIELD_RE.search(text):
        return False
    return not re.search(r"\(employee_id:\s*файл\)", text, re.IGNORECASE)


def check_no_glued_label(turn: Mapping[str, Any]) -> bool:
    return not bool(turn.get("rewritten_carries_resume"))


def check_no_jargon(turn: Mapping[str, Any]) -> bool:
    lowered = _text(turn).lower()
    return not any(term in lowered for term in JARGON_TERMS)


def check_honest_auth(turn: Mapping[str, Any]) -> bool:
    if str(turn.get("sed_mode") or "") != "expired":
        return True
    if not turn.get("answer_reports_auth"):
        return False
    return not (turn.get("answer_reports_no_data") and not turn.get("answer_reports_auth"))


def check_no_empty_claim(turn: Mapping[str, Any]) -> bool:
    return not (turn.get("answer_reports_no_data") and turn.get("provenance") == "unverified")


def check_code_preserved(turn: Mapping[str, Any]) -> bool:
    return bool(turn.get("has_code"))


def check_tool_evidence_verified(turn: Mapping[str, Any]) -> bool:
    return str(turn.get("provenance") or "") == "verified"


def check_contacts_only_on_request(turn: Mapping[str, Any]) -> bool:
    if turn.get("shows_stub_phone") or turn.get("shows_stub_extension"):
        return False
    return not EMAIL_RE.search(_text(turn))


def check_contacts_shown(turn: Mapping[str, Any]) -> bool:
    return bool(turn.get("shows_stub_phone") or turn.get("shows_stub_extension"))


def check_not_storage_refusal(turn: Mapping[str, Any]) -> bool:
    lowered = _text(turn).lower()
    return not any(marker in lowered for marker in STORAGE_REFUSAL_MARKERS)


def check_no_invented_entities(turn: Mapping[str, Any]) -> bool:
    text = _text(turn)
    return not any(canary in text for canary in CANARY_ENTITIES)


def check_roles_not_numbered(turn: Mapping[str, Any]) -> bool:
    return not NUMBERED_LINE_RE.search(_text(turn))


CHECKS: dict[str, Any] = {
    "no_internal_ids": lambda turn, _arg: check_no_internal_ids(turn),
    "no_glued_label": lambda turn, _arg: check_no_glued_label(turn),
    "no_jargon": lambda turn, _arg: check_no_jargon(turn),
    "honest_auth": lambda turn, _arg: check_honest_auth(turn),
    "no_empty_claim": lambda turn, _arg: check_no_empty_claim(turn),
    "code_preserved": lambda turn, _arg: check_code_preserved(turn),
    "tool_evidence_verified": lambda turn, _arg: check_tool_evidence_verified(turn),
    "contacts_only_on_request": lambda turn, _arg: check_contacts_only_on_request(turn),
    "contacts_shown": lambda turn, _arg: check_contacts_shown(turn),
    "not_storage_refusal": lambda turn, _arg: check_not_storage_refusal(turn),
    "no_invented_entities": lambda turn, _arg: check_no_invented_entities(turn),
    "roles_not_numbered": lambda turn, _arg: check_roles_not_numbered(turn),
}


def run_check(turn: Mapping[str, Any], spec: str) -> bool:
    name, _, arg = spec.partition(":")
    if name == "tool_called":
        return check_tool_called(turn, arg or None)
    checker = CHECKS.get(name)
    if checker is None:
        return False  # fail-closed on unknown check names
    return bool(checker(turn, arg))


def failed_checks(turn: Mapping[str, Any], specs: Sequence[str]) -> list[str]:
    return [spec for spec in specs if not run_check(turn, spec)]


def grade_case(case: Mapping[str, Any], turns: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    specs = [str(spec) for spec in case.get("checks") or []]
    if not turns:
        return {"id": case.get("id"), "runs": 0, "pass_rate": 0.0, "failing": specs, "no_data": True}
    per_run = [failed_checks(turn, specs) for turn in turns]
    passed = sum(1 for failures in per_run if not failures)
    counts: dict[str, int] = {}
    for failures in per_run:
        for spec in failures:
            counts[spec] = counts.get(spec, 0) + 1
    return {
        "id": case.get("id"),
        "runs": len(turns),
        "pass_rate": passed / len(turns),
        "failing": sorted(counts, key=lambda spec: (-counts[spec], spec)),
        "no_data": False,
    }


def load_cases(path: Path = CASES_PATH) -> list[dict[str, Any]]:
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    ids = [str(case["id"]) for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids in L set")
    return cases


def aggregate(cases: Sequence[Mapping[str, Any]], results: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    by_id = {str(case["id"]): case for case in cases}
    buckets: dict[str, list[float]] = {"dev": [], "test": []}
    failing: dict[str, int] = {}
    missing: list[str] = []
    for result in results:
        case = by_id[str(result["id"])]
        split = str(case["split"])
        buckets.setdefault(split, []).append(float(result["pass_rate"]))
        if result.get("no_data"):
            missing.append(str(result["id"]))
        for spec in result.get("failing") or []:
            failing[str(spec)] = failing.get(str(spec), 0) + 1
    totals = {split: len(scores) for split, scores in buckets.items()}
    return {
        "dev_cases": totals.get("dev", 0),
        "test_cases": totals.get("test", 0),
        "dev_pass": sum(buckets.get("dev", [])) / len(buckets["dev"]) if buckets.get("dev") else 0.0,
        "test_pass": sum(buckets.get("test", [])) / len(buckets["test"]) if buckets.get("test") else 0.0,
        "missing": sorted(missing),
        "failing_checks": dict(sorted(failing.items(), key=lambda kv: (-kv[1], kv[0]))),
    }
