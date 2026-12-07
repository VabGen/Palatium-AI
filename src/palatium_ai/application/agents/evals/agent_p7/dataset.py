# src/palatium_ai/application/agents/evals/agent_p7/dataset.py

"""P7 diagnosis dataset — manifest, integrity check, atomic publish.

The diagnosis matrix is the evidence base for ``docs/AGENT_P7_DIAGNOSIS.md``. A run that
dies halfway must never leave a half-empty directory that still *looks* like the dataset:
every artifact is written into a staging directory next to the target, the manifest is
built there, and only a complete, self-consistent set replaces the previous one.

A dataset is *complete* when the set of ``(state, dialog, run)`` triples read from the
artifacts equals the expected matrix the caller asked for. The manifest records that
expectation, per-file digests, and one digest over the whole set, so «complete» is
checkable later without trusting the run that produced it.
"""

from __future__ import annotations

import hashlib
import json
import shutil

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

MANIFEST_NAME = "manifest.json"
MANIFEST_SCHEMA = "agent_p7_diagnosis_dataset/1"
SOURCE_TAG = "agent_p7_diagnosis"
STAGING_SUFFIX = ".staging"
PREVIOUS_SUFFIX = ".previous"


class P7DatasetError(RuntimeError):
    """The dataset is empty, incomplete, or does not match its manifest."""


@dataclass(frozen=True, slots=True)
class DatasetFile:
    """One artifact: its name, digest, and how many turns it recorded."""

    name: str
    sha256: str
    turns: int
    dialog_turns: int
    state_id: str
    dialog_id: str
    run: int

    @property
    def combo(self) -> str:
        return combo_key(self.state_id, self.dialog_id, self.run)


def combo_key(state_id: str, dialog_id: str, run: int) -> str:
    """Stable triple spelling — also the file name, so a gap is visible on disk."""
    return f"{state_id}|{dialog_id}|{run}"


def artifact_name(state_id: str, dialog_id: str, run: int) -> str:
    return f"{state_id}_{dialog_id}_r{run}.json"


def manifest_path(root: Path) -> Path:
    return root / MANIFEST_NAME


def staging_path(target: Path) -> Path:
    """Sibling of the target: a failed run must not touch the live dataset."""
    return target.with_name(f".{target.name}{STAGING_SUFFIX}")


def _digest_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def file_digest(path: Path) -> str:
    return _digest_bytes(path.read_bytes())


def set_digest(files: Iterable[DatasetFile]) -> str:
    """One digest over ``name<TAB>sha256`` lines, sorted — order-independent of fs walks."""
    lines = sorted(f"{item.name}\t{item.sha256}\n" for item in files)
    return _digest_bytes("".join(lines).encode("utf-8"))


def _state_dialog_run(raw: dict[str, object]) -> tuple[str, str, int]:
    state_id = str(raw.get("state_id") or "").strip()
    dialog_id = str(raw.get("dialog_id") or "").strip()
    run = raw.get("run")
    if not state_id or not dialog_id or not isinstance(run, int):
        msg = f"artifact without state_id/dialog_id/run: {raw.get('source')!r}"
        raise P7DatasetError(msg)
    return state_id, dialog_id, run


def read_dataset(root: Path) -> tuple[list[DatasetFile], dict[str, int]]:
    """Read every artifact once; return files and the per-phase turn totals."""
    if not root.is_dir():
        msg = f"dataset directory is missing: {root}"
        raise P7DatasetError(msg)
    entries: list[DatasetFile] = []
    phase_totals: dict[str, int] = {}
    for path in sorted(root.glob("*.json")):
        if path.name == MANIFEST_NAME:
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict) or raw.get("source") != SOURCE_TAG:
            msg = f"unexpected file in dataset (not a {SOURCE_TAG} artifact): {path.name}"
            raise P7DatasetError(msg)
        state_id, dialog_id, run = _state_dialog_run(raw)
        turns = [turn for turn in (raw.get("turns") or []) if isinstance(turn, dict)]
        for turn in turns:
            phase = str(turn.get("phase") or "dialog")
            phase_totals[phase] = phase_totals.get(phase, 0) + 1
        entries.append(
            DatasetFile(
                name=path.name,
                sha256=file_digest(path),
                turns=len(turns),
                dialog_turns=sum(1 for turn in turns if str(turn.get("phase") or "dialog") == "dialog"),
                state_id=state_id,
                dialog_id=dialog_id,
                run=run,
            )
        )
    return entries, phase_totals


def expected_combos(
    *,
    states: Iterable[str],
    dialogs: Iterable[str],
    runs: int,
) -> set[str]:
    """The matrix a run promises to produce — the only accepted definition of «complete»."""
    if runs < 1:
        msg = f"runs must be >= 1, got {runs}"
        raise P7DatasetError(msg)
    combos = {combo_key(state, dialog, run) for state in states for dialog in dialogs for run in range(1, runs + 1)}
    if not combos:
        msg = "expected matrix is empty (no states or no dialogs)"
        raise P7DatasetError(msg)
    return combos


def parse_matrix_group(spec: str) -> tuple[tuple[str, ...], tuple[str, ...], int]:
    """Parse ``states:dialogs:runs`` (comma lists) — one rectangular block of the matrix.

    A diagnosis run is not always one cross product: the extra code dialogs were sampled on
    three states only, and pretending otherwise would either fail a complete set or certify
    an incomplete one. The manifest records the blocks that were actually asked for.
    """
    parts = [part.strip() for part in spec.split(":")]
    if len(parts) != 3:
        msg = f"matrix group must be 'states:dialogs:runs', got {spec!r}"
        raise P7DatasetError(msg)
    states = tuple(item.strip() for item in parts[0].split(",") if item.strip())
    dialogs = tuple(item.strip() for item in parts[1].split(",") if item.strip())
    try:
        runs = int(parts[2])
    except ValueError as exc:
        msg = f"matrix group runs is not an integer: {spec!r}"
        raise P7DatasetError(msg) from exc
    if not states or not dialogs or runs < 1:
        msg = f"matrix group is empty: {spec!r}"
        raise P7DatasetError(msg)
    return states, dialogs, runs


def expected_combos_for_groups(groups: Iterable[str]) -> set[str]:
    """Union of rectangular blocks — the expected matrix of the whole run."""
    combos: set[str] = set()
    for spec in groups:
        states, dialogs, runs = parse_matrix_group(spec)
        combos |= expected_combos(states=states, dialogs=dialogs, runs=runs)
    if not combos:
        msg = "expected matrix is empty (no groups)"
        raise P7DatasetError(msg)
    return combos


def build_manifest(
    root: Path,
    *,
    expected: set[str] | None = None,
    generated_at: str | None = None,
) -> dict[str, object]:
    """Describe the set on disk. With ``expected``, refuse to describe an incomplete one."""
    files, phase_totals = read_dataset(root)
    if not files:
        msg = f"dataset is empty: {root}"
        raise P7DatasetError(msg)
    actual = {item.combo for item in files}
    duplicates = len(files) - len(actual)
    if duplicates:
        msg = f"dataset holds {duplicates} duplicated (state, dialog, run) artifacts"
        raise P7DatasetError(msg)
    if expected is not None:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        if missing or extra:
            msg = f"dataset is incomplete: {len(actual)}/{len(expected)} artifacts; missing={missing[:5]} extra={extra[:5]}"
            raise P7DatasetError(msg)
    files.sort(key=lambda item: item.name)
    return {
        "schema": MANIFEST_SCHEMA,
        "generated_at": generated_at or datetime.now(UTC).isoformat(),
        "file_count": len(files),
        "turn_count": sum(item.turns for item in files),
        "dialog_turn_count": sum(item.dialog_turns for item in files),
        "phase_turn_counts": dict(sorted(phase_totals.items())),
        "states": sorted({item.state_id for item in files}),
        "dialogs": sorted({item.dialog_id for item in files}),
        "expected_combos": sorted(expected) if expected is not None else sorted(actual),
        "set_sha256": set_digest(files),
        "files": [
            {
                "name": item.name,
                "sha256": item.sha256,
                "turns": item.turns,
                "dialog_turns": item.dialog_turns,
                "state_id": item.state_id,
                "dialog_id": item.dialog_id,
                "run": item.run,
            }
            for item in files
        ],
    }


def write_manifest(root: Path, manifest: dict[str, object]) -> Path:
    path = manifest_path(root)
    # Bytes, not text: newline translation would break the digest quoted in the report.
    path.write_bytes(manifest_json(manifest).encode("utf-8"))
    return path


def manifest_json(manifest: dict[str, object]) -> str:
    """The exact manifest text (indent 2, trailing newline) used for both file and digest."""
    return json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"


def load_manifest(root: Path) -> dict[str, object]:
    path = manifest_path(root)
    if not path.is_file():
        msg = f"manifest is missing: {path} — the dataset was never published"
        raise P7DatasetError(msg)
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or raw.get("schema") != MANIFEST_SCHEMA:
        msg = f"manifest has an unknown schema: {path}"
        raise P7DatasetError(msg)
    return raw


def verify_dataset(root: Path) -> dict[str, object]:
    """Fail-closed check: empty, truncated, corrupted, or reshuffled sets are errors."""
    manifest = load_manifest(root)
    files, _ = read_dataset(root)
    if not files:
        msg = f"dataset is empty: {root} (manifest claims {manifest.get('file_count')})"
        raise P7DatasetError(msg)
    recorded = manifest.get("files")
    if not isinstance(recorded, list) or not recorded:
        msg = "manifest records no files"
        raise P7DatasetError(msg)
    recorded_by_name = {str(item["name"]): item for item in recorded if isinstance(item, dict)}
    actual_by_name = {item.name: item for item in files}
    missing = sorted(set(recorded_by_name) - set(actual_by_name))
    extra = sorted(set(actual_by_name) - set(recorded_by_name))
    if missing or extra:
        msg = f"dataset does not match manifest: missing={missing[:5]} extra={extra[:5]}"
        raise P7DatasetError(msg)
    for name, item in actual_by_name.items():
        if str(recorded_by_name[name].get("sha256")) != item.sha256:
            msg = f"artifact content changed after publish: {name}"
            raise P7DatasetError(msg)
    if _int_field(manifest, "file_count") != len(files):
        msg = f"manifest file_count={manifest.get('file_count')} but {len(files)} artifacts are on disk"
        raise P7DatasetError(msg)
    recorded_combos = manifest.get("expected_combos")
    combos = [str(item) for item in recorded_combos] if isinstance(recorded_combos, list) else []
    if sorted(combos) != sorted(item.combo for item in files):
        msg = "dataset coverage differs from the expected matrix recorded in manifest"
        raise P7DatasetError(msg)
    if set_digest(files) != str(manifest.get("set_sha256")):
        msg = "dataset set digest does not match manifest"
        raise P7DatasetError(msg)
    if sum(item.turns for item in files) != _int_field(manifest, "turn_count"):
        msg = "dataset turn_count does not match manifest"
        raise P7DatasetError(msg)
    return manifest


def _int_field(manifest: dict[str, object], name: str) -> int:
    value = manifest.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        msg = f"manifest field {name!r} must be an integer, got {value!r}"
        raise P7DatasetError(msg)
    return value


def manifest_sha256(manifest: dict[str, object]) -> str:
    """Digest of the manifest bytes as written (same text ``write_manifest`` emits)."""
    return _digest_bytes(manifest_json(manifest).encode("utf-8"))


def publish_dataset(staging: Path, target: Path, *, expected: set[str]) -> dict[str, object]:
    """Swap a complete staging set into place; the previous set survives any failure."""
    if not staging.is_dir():
        msg = f"staging directory does not exist: {staging}"
        raise P7DatasetError(msg)
    written = build_manifest(staging, expected=expected)
    write_manifest(staging, written)
    previous = target.with_name(f"{target.name}{PREVIOUS_SUFFIX}")
    if previous.exists():
        shutil.rmtree(previous)
    if target.exists():
        target.replace(previous)
    try:
        staging.replace(target)
    except OSError:
        if previous.exists():
            previous.replace(target)
        raise
    if previous.exists():
        shutil.rmtree(previous)
    return written


def reset_staging(target: Path) -> Path:
    """Create an empty staging directory next to ``target``; drop a leftover from a crash."""
    staging = staging_path(target)
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True)
    return staging
