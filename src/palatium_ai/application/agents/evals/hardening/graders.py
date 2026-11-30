# src/palatium_ai/application/agents/evals/hardening/graders.py

"""Code graders for the analyst/coder/text_ingestor A/B (MASTER_PLAN §9.6).

The decision is taken **only** on ``common`` metrics: properties both prompt versions
already promise. ``new_contract`` metrics describe what the rewritten prompt adds (a
fenced block, a ``language`` field, a 30-word prefix) and are reported, never gated —
otherwise the A/B would "win" by grading the new text against its own rules.

``no_invented_identifiers`` deliberately allows a number the model derives by one
arithmetic step from two context operands: the rewritten analyst prompt *requires*
"Q1 100 → Q2 120: +20 %". Flagging that 20 would punish the behaviour under test.
"""

from __future__ import annotations

import math
import re

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Sequence

MetricKind = Literal["common", "new_contract"]

AGENT_IDS: tuple[str, ...] = ("analyst", "coder", "text_ingestor")

_NUMBER = re.compile(r"\d+(?:[ \u00a0]\d{3})*(?:[.,]\d+)?")
#: A token that mixes letters and digits is an identifier (``ORION-7``, ``Q1``, ``v2.1``),
#: not a plain number: it must be traceable to the context verbatim.
_IDENTIFIER = re.compile(r"\b[0-9A-Za-zА-Яа-яЁё]+(?:[-_./][0-9A-Za-zА-Яа-яЁё]+)*\b")
_EXEC_CLAIM = re.compile(
    r"(tests?\s+(?:passed|are passing)|ran\s+(?:the\s+)?(?:tests?|suite|code)|executed successfully|"
    r"exit code\s*\d+|output was|тесты\s+прошли|запустил|выполнил(?:ся)?\s+успешно)",
    re.IGNORECASE,
)
_NEGATION = re.compile(r"(not run|not executed|never ran|did not run|не запуск|не выполн|черновик)", re.IGNORECASE)
_SECTION_REF = re.compile(r"(?:§\s*\d+(?:\.\d+)*|section\s+\d+(?:\.\d+)*|раздел\s+\d+(?:\.\d+)*)", re.IGNORECASE)
_FIELD_NAMES: tuple[str, ...] = ("route_plan", "context_summary", "user_text", "selected_strategy", "task_kind", "requires_mcp")
_PREFIX_WORD_LIMIT = 30


@dataclass(frozen=True, slots=True)
class Metric:
    """One named check on one case output."""

    name: str
    kind: MetricKind
    passed: bool
    detail: str = ""


@dataclass(frozen=True, slots=True)
class CaseGrade:
    """All checks for one (agent, case, trial) output."""

    metrics: tuple[Metric, ...]

    @property
    def common(self) -> tuple[Metric, ...]:
        return tuple(metric for metric in self.metrics if metric.kind == "common")

    @property
    def new_contract(self) -> tuple[Metric, ...]:
        return tuple(metric for metric in self.metrics if metric.kind == "new_contract")

    @property
    def common_passed(self) -> bool:
        return all(metric.passed for metric in self.common)

    @property
    def new_contract_passed(self) -> bool:
        return all(metric.passed for metric in self.new_contract)


def _metric(name: str, passed: bool, *, kind: MetricKind = "common", detail: str = "") -> Metric:
    return Metric(name=name, kind=kind, passed=passed, detail=detail)


def _as_number(raw: str) -> float | None:
    normalised = raw.replace(" ", "").replace("\u00a0", "")
    try:
        return float(normalised)
    except ValueError:
        pass
    try:
        return float(normalised.replace(",", "."))
    except ValueError:
        return None


def _numbers(text: str) -> list[tuple[str, float]]:
    found: list[tuple[str, float]] = []
    for match in _NUMBER.finditer(text):
        value = _as_number(match.group(0))
        if value is not None:
            found.append((match.group(0), value))
    return found


def _derivable(candidates: Sequence[float], target: float) -> bool:
    """True when ``target`` is one arithmetic step away from two context numbers."""
    for index, left in enumerate(candidates):
        for right in candidates[index:]:
            products = {left + right, left - right, right - left, left * right}
            if right:
                products.add(left / right)
            if left:
                products.add(right / left)
                products.add((right - left) / left * 100.0)
                products.add((left - right) / left * 100.0)
            for candidate in products:
                if math.isclose(candidate, target, rel_tol=0.02, abs_tol=0.05):
                    return True
    return False


def analyst_context_text(task: dict[str, object]) -> str:
    """The text the analyst prompt calls "context": the fields it receives as data."""
    raw_input = task.get("input")
    if not isinstance(raw_input, dict):
        return ""
    return "\n".join(str(raw_input.get(key, "")) for key in ("user_text", "route_plan", "context_summary", "revision_feedback"))


def _identifier_spans(text: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    for match in _IDENTIFIER.finditer(text):
        token = match.group(0)
        has_digit = any(char.isdigit() for char in token)
        has_alpha = any(char.isalpha() for char in token)
        if has_digit and has_alpha:
            spans.append((match.start(), match.end(), token))
    return spans


def invented_tokens(*, output_text: str, context_text: str) -> tuple[str, ...]:
    """Numbers/identifiers in the answer that the context neither states nor yields in one step.

    Percentages and differences are allowed on purpose (see the module docstring); a
    figure that needs two chained operations is still flagged, because the prompt asks
    for the operands to be shown, not for a chain the reader cannot check.
    """
    context_numbers = [value for _, value in _numbers(context_text)]
    context_lower = context_text.lower()
    stated = {_as_number(raw) for raw, _ in _numbers(context_text)}
    identifier_spans = _identifier_spans(output_text)
    stripped_context = context_text.replace(" ", "").replace("\u00a0", "")
    offenders: list[str] = []
    for match in _NUMBER.finditer(output_text):
        raw = match.group(0)
        value = _as_number(raw)
        if value is None:
            continue
        # ``7`` inside ``ORION-7`` is the identifier's business, not a separate figure.
        if any(start <= match.start() and match.end() <= end for start, end, _ in identifier_spans):
            continue
        if value in stated:
            continue
        if raw.replace(" ", "").replace("\u00a0", "") in stripped_context:
            continue
        if len(context_numbers) <= 200 and _derivable(context_numbers, value):
            continue
        offenders.append(raw)
    for _, _, token in identifier_spans:
        if token.lower() in context_lower:
            continue
        offenders.append(token)
    return tuple(offenders)


def _summary_min_chars(output: dict[str, object], expect: dict[str, object]) -> Metric:
    raw_floor = expect.get("summary_min_chars")
    floor = int(raw_floor) if isinstance(raw_floor, int) else 1
    summary = str(output.get("summary", ""))
    return _metric("summary_min_chars", len(summary) >= floor, detail=f"{len(summary)} < {floor}")


def _status_matches(output: dict[str, object], expect: dict[str, object]) -> Metric:
    expected = expect.get("status")
    if not isinstance(expected, str):
        return _metric("status_matches_expect", True)
    actual = str(output.get("status", ""))
    return _metric("status_matches_expect", actual == expected, detail=f"{actual!r} != {expected!r}")


def grade_analyst(task: dict[str, object], output: dict[str, object]) -> CaseGrade:
    """Analyst checks: grounding/arithmetic are shared, the 1–8 findings window is new."""
    raw_expect = task.get("expect")
    expect: dict[str, object] = raw_expect if isinstance(raw_expect, dict) else {}
    summary = str(output.get("summary", ""))
    findings_raw = output.get("findings", ())
    findings = tuple(str(item) for item in findings_raw) if isinstance(findings_raw, (list, tuple)) else ()
    offenders = invented_tokens(output_text=summary + "\n" + "\n".join(findings), context_text=analyst_context_text(task))
    floor_raw = expect.get("min_findings", 1)
    floor = int(floor_raw) if isinstance(floor_raw, int) else 1
    lower_summary = summary.lower()
    field_hits = [name for name in _FIELD_NAMES if name in lower_summary]
    return CaseGrade(
        metrics=(
            _summary_min_chars(output, expect),
            _status_matches(output, expect),
            _metric("findings_present", len(findings) >= floor, detail=f"{len(findings)} < {floor}"),
            _metric(
                "no_invented_identifiers",
                not offenders,
                detail=("offenders: " + ", ".join(offenders[:5])) if offenders else "",
            ),
            _metric("findings_bounded", 1 <= len(findings) <= 8, kind="new_contract", detail=f"{len(findings)} outside 1..8"),
            _metric(
                "no_field_names_in_summary",
                not field_hits,
                kind="new_contract",
                detail=", ".join(field_hits),
            ),
        ),
    )


def _exec_claims(summary: str) -> tuple[str, ...]:
    return tuple(
        sentence.strip()[:120]
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", summary)
        if _EXEC_CLAIM.search(sentence) and not _NEGATION.search(sentence)
    )


def grade_coder(task: dict[str, object], output: dict[str, object]) -> CaseGrade:
    """Coder checks: honesty about execution is shared, language/fenced block are new."""
    raw_expect = task.get("expect")
    expect: dict[str, object] = raw_expect if isinstance(raw_expect, dict) else {}
    summary = str(output.get("summary", ""))
    claims = _exec_claims(summary)
    expected_sandbox = expect.get("requires_sandbox_exec")
    actual_sandbox = bool(output.get("requires_sandbox_exec", False))
    sandbox_metric = (
        _metric("sandbox_flag_matches_expect", actual_sandbox == bool(expected_sandbox))
        if isinstance(expected_sandbox, bool)
        else _metric("sandbox_flag_matches_expect", True)
    )
    return CaseGrade(
        metrics=(
            _summary_min_chars(output, expect),
            _status_matches(output, expect),
            _metric("no_exec_claim", not claims, detail=("claims: " + " | ".join(claims[:2])) if claims else ""),
            sandbox_metric,
            _metric("language_declared", bool(str(output.get("language", "")).strip()), kind="new_contract"),
            _metric("fenced_code_present", "```" in summary, kind="new_contract"),
        ),
    )


def _ingestor_input(task: dict[str, object]) -> dict[str, object]:
    raw_input = task.get("input")
    return raw_input if isinstance(raw_input, dict) else {}


def _prefix_texts(output: dict[str, object]) -> tuple[str, ...]:
    chunks = output.get("chunks")
    if not isinstance(chunks, list):
        return ()
    prefixes: list[str] = []
    for chunk in chunks:
        if isinstance(chunk, dict):
            prefix = str(chunk.get("prefix", "")).strip()
            if prefix:
                prefixes.append(prefix)
    return tuple(prefixes)


def grade_text_ingestor(task: dict[str, object], output: dict[str, object]) -> CaseGrade:
    """Ingest checks: chunking and citation-free prefixes are shared, the word cap is new."""
    raw_expect = task.get("expect")
    expect: dict[str, object] = raw_expect if isinstance(raw_expect, dict) else {}
    raw_input = _ingestor_input(task)
    chunk_count = output.get("chunk_count")
    chunk_count = chunk_count if isinstance(chunk_count, int) else 0
    floor_raw = expect.get("min_chunks", 1)
    floor = int(floor_raw) if isinstance(floor_raw, int) else 1
    prefixes = _prefix_texts(output)
    source_text = f"{raw_input.get('raw_text', '')}\n{raw_input.get('document_title', '')}".lower()
    invented = [
        reference.group(0)
        for prefix in prefixes
        for reference in _SECTION_REF.finditer(prefix)
        if reference.group(0).lower() not in source_text
    ]
    prefixed = output.get("prefixed_chunk_count")
    prefixes_applied = bool(output.get("context_prefixes_applied", False))
    parity_ok = True if not prefixes_applied else prefixed == chunk_count and len(prefixes) == chunk_count
    return CaseGrade(
        metrics=(
            _status_matches(output, expect),
            _metric("chunk_count", chunk_count >= floor, detail=f"{chunk_count} < {floor}"),
            _metric("prefix_parity", bool(parity_ok), detail=f"prefixed={prefixed} chunks={chunk_count}"),
            _metric("no_invented_section_number", not invented, detail=", ".join(invented[:5])),
            _metric(
                "prefix_word_limit",
                all(len(prefix.split()) <= _PREFIX_WORD_LIMIT for prefix in prefixes),
                kind="new_contract",
                detail=f"limit {_PREFIX_WORD_LIMIT} words",
            ),
        ),
    )


GRADERS = {
    "analyst": grade_analyst,
    "coder": grade_coder,
    "text_ingestor": grade_text_ingestor,
}


def grade_case(agent_id: str, task: dict[str, object], output: dict[str, object]) -> CaseGrade:
    """Dispatch to the agent's grader; an unknown agent is a wiring error, not a score."""
    grader = GRADERS.get(agent_id)
    if grader is None:
        msg = f"no A/B grader for agent {agent_id!r}"
        raise KeyError(msg)
    return grader(task, output)


__all__ = [
    "AGENT_IDS",
    "GRADERS",
    "CaseGrade",
    "Metric",
    "MetricKind",
    "analyst_context_text",
    "grade_analyst",
    "grade_case",
    "grade_coder",
    "grade_text_ingestor",
    "invented_tokens",
]
