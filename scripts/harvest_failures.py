#!/usr/bin/env python
"""Harvest tagged prompt failures into dataset candidates (P4, appendix D Phase 7).

The hardening plan has one rule for prompt changes: a fix needs a case that fails
before it. That rule dies quietly when the case only exists in someone's notes, so
the loop is mechanical here:

    tagged failure  ->  PII-masked candidate  ->  datasets/<prompt_id>/dev.jsonl

Guarantees that make the output safe to commit:

* **held-out is never written.** ``kind="heldout"`` is refused, not renamed: an
  automatically grown held-out set stops measuring generalisation (the plan says
  held-out is topped up by hand, separately).
* **Text is masked before it leaves the process.** The project's PII detector runs
  first (``mask_pii_in_text``), and a case that matches the secret scanner is
  skipped, not scrubbed: a redacted credential in a dataset is still a leak vector.
* **Candidates are marked for review.** Each line carries ``review: "pending"``;
  nothing else may consume the file until a human promotes it.
* **Idempotent.** ``case_id`` is a hash of the sanitized content, so re-running the
  same harvest adds nothing, and dedupe also checks the target file.

What this tool does NOT do: decide that a case is worth keeping, invent an
``expected`` answer, or touch ``heldout``/``redteam`` splits of an existing dataset.

    uv run python scripts/harvest_failures.py --from artifacts/failures.jsonl          # dry run
    uv run python scripts/harvest_failures.py --from artifacts/failures.jsonl --apply  # write
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_ROOT / "src"))

from pydantic import BaseModel, ConfigDict, Field, ValidationError  # noqa: E402 - path bootstrap

from palatium_ai.core.security.secret_scanner import SecretScanError, scan_text  # noqa: E402
from palatium_ai.domain.memory.pii import mask_pii_in_text  # noqa: E402

#: ``<agent>.<artifact>`` — the same shape as ``AUDIT_PROMPT_REVISIONS.prompt_id``.
#: Validated because the id becomes a directory name: ``../`` or a drive letter must
#: never reach ``Path``.
PROMPT_ID_RE = re.compile(r"^[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*$")

#: Splits this tool may write. ``heldout`` is deliberately absent (see module doc).
HarvestKind = Literal["dev", "redteam"]

_MAX_CASE_CHARS = 20_000
_CASE_ID_LEN = 16


class TaggedFailure(BaseModel):
    """One failure as a human or a nightly job tagged it.

    ``extra="forbid"``: an unknown key means the producer changed shape, and silently
    dropping it would harvest a case that is not the failure the producer meant.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    prompt_id: str = Field(min_length=3, max_length=80)
    kind: HarvestKind = "dev"
    input: str = Field(min_length=1, max_length=_MAX_CASE_CHARS)
    expected: str | None = Field(default=None, max_length=_MAX_CASE_CHARS)
    actual: str | None = Field(default=None, max_length=_MAX_CASE_CHARS)
    notes: str | None = Field(default=None, max_length=500)


@dataclass(frozen=True, slots=True)
class SkippedCase:
    """A rejected line: index in the source plus a closed-set reason (no text)."""

    source: str
    index: int
    reason: str


@dataclass
class HarvestReport:
    accepted: dict[str, list[dict[str, object]]] = field(default_factory=dict)
    duplicates: int = 0
    skipped: list[SkippedCase] = field(default_factory=list)

    @property
    def accepted_total(self) -> int:
        return sum(len(cases) for cases in self.accepted.values())


def case_id(payload: dict[str, object]) -> str:
    """Stable id over the *sanitized* content, so re-harvesting cannot duplicate.

    Canonical JSON with sorted keys: two producers that differ only in key order must
    produce the same id, otherwise dedupe silently stops working.
    """
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:_CASE_ID_LEN]


def sanitize(text: str) -> str:
    """Mask PII in one field; raises ``SecretScanError`` when a credential is present.

    A raise (rather than scrubbing) is intentional: the caller drops the whole case,
    because a partially masked credential is still a credential.
    """
    scan_text(text, field="harvest.case")
    return mask_pii_in_text(text)


def _read_jsonl(path: Path) -> Iterable[tuple[int, str]]:
    for index, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if line.strip():
            yield index, line


def load_cases(path: Path) -> tuple[list[TaggedFailure], list[SkippedCase]]:
    """Parse one JSONL file; a bad line is skipped with a reason, never guessed."""
    cases: list[TaggedFailure] = []
    skipped: list[SkippedCase] = []
    for index, line in _read_jsonl(path):
        try:
            raw = json.loads(line)
        except json.JSONDecodeError:
            skipped.append(SkippedCase(path.name, index, "invalid_json"))
            continue
        if isinstance(raw, dict) and raw.get("kind") == "heldout":
            # Explicit, before schema parsing: the producer must learn *why*.
            skipped.append(SkippedCase(path.name, index, "heldout_never_written"))
            continue
        try:
            cases.append(TaggedFailure.model_validate(raw))
        except ValidationError:
            skipped.append(SkippedCase(path.name, index, "schema_invalid"))
    return cases, skipped


def harvest(
    cases: Sequence[TaggedFailure],
    *,
    source: str,
    existing_ids: dict[str, set[str]] | None = None,
    today: str,
) -> HarvestReport:
    """Turn parsed failures into sanitized candidates (pure: no filesystem writes)."""
    report = HarvestReport()
    seen: dict[str, set[str]] = {prompt_id: set(ids) for prompt_id, ids in (existing_ids or {}).items()}
    for index, case in enumerate(cases, start=1):
        if not PROMPT_ID_RE.match(case.prompt_id):
            report.skipped.append(SkippedCase(source, index, "prompt_id_invalid"))
            continue
        try:
            safe_input = sanitize(case.input)
            safe_expected = sanitize(case.expected) if case.expected else None
            safe_actual = sanitize(case.actual) if case.actual else None
        except SecretScanError:
            report.skipped.append(SkippedCase(source, index, "secret_detected"))
            continue

        candidate: dict[str, object] = {
            "prompt_id": case.prompt_id,
            "kind": case.kind,
            "input": safe_input,
            "expected": safe_expected,
            "source": "harvest",
            "harvested_on": today,
            "review": "pending",
        }
        identifier = case_id({"prompt_id": case.prompt_id, "kind": case.kind, "input": safe_input, "expected": safe_expected})
        bucket = seen.setdefault(case.prompt_id, set())
        if identifier in bucket:
            report.duplicates += 1
            continue
        bucket.add(identifier)
        candidate["case_id"] = identifier
        # ``actual`` is diagnostic, not training material: kept for the reviewer and
        # never fed to a grader as an expected answer.
        if safe_actual is not None:
            candidate["actual"] = safe_actual
        if case.notes:
            candidate["notes"] = case.notes
        report.accepted.setdefault(case.prompt_id, []).append(candidate)
    return report


def existing_case_ids(out_root: Path) -> dict[str, set[str]]:
    """Ids already present in ``datasets/<prompt_id>/dev.jsonl`` (dedupe across runs)."""
    existing: dict[str, set[str]] = {}
    if not out_root.is_dir():
        return existing
    for target in out_root.glob("*/dev.jsonl"):
        ids: set[str] = set()
        for _, line in _read_jsonl(target):
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and isinstance(payload.get("case_id"), str):
                ids.add(payload["case_id"])
        if ids:
            existing[target.parent.name] = ids
    return existing


def write_candidates(out_root: Path, report: HarvestReport) -> list[Path]:
    """Append candidates to ``dev.jsonl`` atomically (temp file + replace).

    Rewriting the whole file keeps the operation idempotent under a crash: a half
    appended line would poison every later harvest of that prompt.
    """
    written: list[Path] = []
    for prompt_id, candidates in sorted(report.accepted.items()):
        target = out_root / prompt_id / "dev.jsonl"
        target.parent.mkdir(parents=True, exist_ok=True)
        previous = target.read_text(encoding="utf-8") if target.is_file() else ""
        new_lines = "".join(json.dumps(case, ensure_ascii=False, sort_keys=True) + "\n" for case in candidates)
        body = previous if previous.endswith("\n") or not previous else previous + "\n"
        fd, tmp_name = tempfile.mkstemp(dir=target.parent, prefix=".dev.", suffix=".tmp")
        try:
            with open(fd, "w", encoding="utf-8", newline="\n") as handle:
                handle.write(body + new_lines)
            Path(tmp_name).replace(target)
        except BaseException:
            Path(tmp_name).unlink(missing_ok=True)
            raise
        written.append(target)
    return written


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--from", dest="sources", action="append", required=True, metavar="PATH", help="tagged failures JSONL")
    parser.add_argument("--out-root", default=str(_ROOT / "datasets"), help="dataset root (default: datasets/)")
    parser.add_argument("--apply", action="store_true", help="write candidates (default: dry run)")
    parser.add_argument("--today", default=None, help="override harvest date (YYYY-MM-DD) for reproducible tests")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    today = args.today or datetime.now(UTC).date().isoformat()
    out_root = Path(args.out_root)
    report = HarvestReport()
    for raw_path in args.sources:
        path = Path(raw_path)
        if not path.is_file():
            print(f"harvest: missing source {path}", file=sys.stderr)
            return 2
        cases, skipped = load_cases(path)
        report.skipped.extend(skipped)
        partial = harvest(
            cases,
            source=path.name,
            existing_ids=existing_case_ids(out_root),
            today=today,
        )
        report.duplicates += partial.duplicates
        report.skipped.extend(partial.skipped)
        for prompt_id, candidates in partial.accepted.items():
            report.accepted.setdefault(prompt_id, []).extend(candidates)

    print(
        f"harvest: accepted={report.accepted_total} duplicates={report.duplicates} "
        f"skipped={len(report.skipped)} sources={len(args.sources)}"
    )
    for prompt_id in sorted(report.accepted):
        print(f"  {prompt_id}: +{len(report.accepted[prompt_id])} candidate(s)")
    for skip in report.skipped:
        # Source name + line + closed reason: never the case text.
        print(f"  skipped {skip.source}:{skip.index} reason={skip.reason}")

    if not args.apply:
        print("harvest: dry run — nothing written (pass --apply)")
        return 0
    if not report.accepted_total:
        print("harvest: nothing to write")
        return 0
    written = write_candidates(out_root, report)
    for path in written:
        print(f"harvest: wrote {path}")
    print("harvest: candidates are review=pending; promote by hand before use")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
