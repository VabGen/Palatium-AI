"""Deterministic sha256 fingerprint of the source trees the S1 measurements depend on.

Why: ``artifacts/agent_s/*_x5.json`` are gitignored, and the code that produced them has
already moved on (the ``general_request`` work landed after the last run). A doc that quotes
numbers without a code-state hash cannot be audited: a reviewer has no way to tell whether
the numbers describe the tree they are reading.

The fingerprint is deliberately **not** git-based: it hashes bytes on disk, so it works in a
tree with uncommitted edits (which is exactly the state the experiments ran in) and in an
export without ``.git``.

Two modes matter:

* default — the tree as it is now;
* ``--since`` — only files whose mtime is at or before the given instant. That is the
  *provable subset*: bytes of a file nobody touched after the run are the bytes the run read,
  so a hash over that subset is evidence, while the full-tree hash is only a label.

Usage::

    uv run python scripts/code_state_fingerprint.py
    uv run python scripts/code_state_fingerprint.py --files --json artifacts/agent_s/code_state.json
    uv run python scripts/code_state_fingerprint.py --since "2026-12-07 10:50:15" --json ARTIFACT
    uv run python scripts/code_state_fingerprint.py --check artifacts/agent_s/code_state.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

_SCHEMA: Final = "palatium-code-state/1"

#: Directories that never carry runtime logic: caches, vendored deps, build output, VCS.
_EXCLUDED_DIRS: Final = frozenset(
    {
        "__pycache__",
        ".venv",
        "venv",
        "node_modules",
        "target",
        "build",
        "dist",
        ".git",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        ".ipynb_checkpoints",
        ".idea",
        ".vscode",
    }
)

#: Compiled, model and media files: they change when a toolchain is reinstalled, not when
#: the measured logic changes, so hashing them would make the fingerprint noisy.
_EXCLUDED_SUFFIXES: Final = frozenset(
    {
        ".pyc",
        ".pyo",
        ".so",
        ".dll",
        ".exe",
        ".pyd",
        ".jar",
        ".class",
        ".wasm",
        ".onnx",
        ".pt",
        ".bin",
        ".zip",
        ".whl",
        ".map",
        ".mp4",
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".ico",
        ".woff",
        ".woff2",
        ".ttf",
        ".otf",
        ".eot",
        ".pdf",
    }
)

#: Anything above this size is an asset, not logic; skipped and reported, never guessed at.
_MAX_BYTES: Final = 8 * 1024 * 1024

_TIME_FORMAT: Final = "%Y-%m-%d %H:%M:%S"


@dataclass(frozen=True, slots=True)
class Target:
    """One fingerprint entry: a directory (recursive) or a single file."""

    name: str
    path: str


#: The measured runtime: application + domain code, the MCP servers it calls, and the table
#: that decides routing. ``policy.yaml`` sits inside ``application`` but is named separately
#: because a one-line row change there moves every number in the report.
TARGETS: Final = (
    Target("application", "src/palatium_ai/application"),
    Target("domain", "src/palatium_ai/domain"),
    Target("mcp_servers", "mcp_servers"),
    Target("policy_yaml", "src/palatium_ai/application/orchestration/policy.yaml"),
)


@dataclass(frozen=True, slots=True)
class FileEntry:
    rel: str
    sha256: str
    size: int
    mtime: float


def _is_excluded_dirs(parts: tuple[str, ...]) -> bool:
    return any(part.lower() in _EXCLUDED_DIRS or part.lower().endswith(".egg-info") for part in parts)


def _iter_files(target: Target, repo: Path) -> tuple[list[FileEntry], list[str], list[str]]:
    """Return (files, skipped_large, skipped_by_rule) for one target."""
    root = repo / target.path
    files: list[FileEntry] = []
    skipped_large: list[str] = []
    skipped_by_rule: list[str] = []
    if root.is_file():
        candidates = [root]
    elif root.is_dir():
        candidates = sorted(path for path in root.rglob("*") if path.is_file())
    else:
        raise SystemExit(f"fingerprint target is missing: {target.path}")

    for path in candidates:
        rel = path.relative_to(repo).as_posix()
        inside = path.relative_to(root).parts if root.is_dir() else (path.name,)
        if path.suffix.lower() in _EXCLUDED_SUFFIXES or _is_excluded_dirs(inside[:-1]):
            skipped_by_rule.append(rel)
            continue
        stat = path.stat()
        if stat.st_size > _MAX_BYTES:
            skipped_large.append(rel)
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        files.append(FileEntry(rel=rel, sha256=digest, size=stat.st_size, mtime=stat.st_mtime))
    files.sort(key=lambda entry: entry.rel)
    return files, skipped_large, skipped_by_rule


def _tree_hash(files: list[FileEntry]) -> str:
    """Hash of the manifest, not of the concatenation: a rename must change the result."""
    manifest = "".join(f"{entry.sha256}  {entry.rel}\n" for entry in files)
    return hashlib.sha256(manifest.encode("utf-8")).hexdigest()


def _combined_hash(trees: dict[str, str]) -> str:
    manifest = "".join(f"{name}:{digest}\n" for name, digest in sorted(trees.items()))
    return hashlib.sha256(manifest.encode("utf-8")).hexdigest()


def fingerprint(
    repo: Path,
    *,
    since: float | None = None,
    with_files: bool = False,
    targets: tuple[Target, ...] = TARGETS,
) -> dict[str, object]:
    """Compute the fingerprint payload for every target. ``since`` is an epoch cutoff."""
    trees: dict[str, dict[str, object]] = {}
    excluded: list[dict[str, object]] = []
    for target in targets:
        files, skipped_large, _skipped_rule = _iter_files(target, repo)
        if since is not None:
            kept = [entry for entry in files if entry.mtime <= since]
            excluded.extend(
                {"target": target.name, "file": entry.rel, "mtime": _iso(entry.mtime)} for entry in files if entry.mtime > since
            )
            files = kept
        payload: dict[str, object] = {
            "files": len(files),
            "bytes": sum(entry.size for entry in files),
            "sha256": _tree_hash(files),
            "skipped_large": len(skipped_large),
        }
        if with_files:
            payload["entries"] = [
                {"rel": entry.rel, "sha256": entry.sha256, "size": entry.size, "mtime": _iso(entry.mtime)} for entry in files
            ]
        trees[target.name] = payload

    hashes = {name: str(payload["sha256"]) for name, payload in trees.items()}
    result: dict[str, object] = {
        "schema": _SCHEMA,
        "mode": "provable_subset" if since is not None else "current",
        "since": _iso(since) if since is not None else None,
        "since_epoch": since,
        "trees": trees,
        "combined_sha256": _combined_hash(hashes),
        "excluded_after_since": excluded,
        "policy": {
            "excluded_dirs": sorted(_EXCLUDED_DIRS),
            "excluded_suffixes": sorted(_EXCLUDED_SUFFIXES),
            "max_bytes": _MAX_BYTES,
        },
    }
    return result


def _iso(mtime: float) -> str:
    return datetime.fromtimestamp(mtime, tz=UTC).astimezone().strftime(_TIME_FORMAT)


def _as_dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _as_list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _print_summary(payload: dict[str, object]) -> None:
    print(f"mode={payload['mode']} since={payload['since']}")
    print(f"{'tree':<14} {'files':>7} {'bytes':>12}  sha256")
    for name, entry in _as_dict(payload["trees"]).items():
        row = _as_dict(entry)
        print(f"{name:<14} {row['files']:>7} {row['bytes']:>12}  {row['sha256']}")
    print(f"{'combined':<14} {'':>7} {'':>12}  {payload['combined_sha256']}")
    excluded = _as_list(payload["excluded_after_since"])
    if excluded:
        print(f"excluded after --since: {len(excluded)} file(s)")
        for item in excluded[:20]:
            row = _as_dict(item)
            print(f"  {row['mtime']}  {row['file']}")
        if len(excluded) > 20:
            print(f"  … and {len(excluded) - 20} more")


def _check(repo: Path, reference: Path, *, targets: tuple[Target, ...] = TARGETS) -> int:
    """Compare today's tree with a recorded payload; 1 on drift, 0 on match.

    A payload recorded with ``--since`` is re-checked with the *same* cutoff: the question is
    "did the provable subset move", not "does the tree still equal a subset of itself".
    """
    recorded = _as_dict(json.loads(reference.read_text(encoding="utf-8")))
    trees = _as_dict(recorded.get("trees"))
    if not trees:
        print(f"{reference}: not a fingerprint payload", file=sys.stderr)
        return 2
    since_raw = recorded.get("since_epoch") or recorded.get("since")
    since = float(str(since_raw)) if isinstance(since_raw, (int, float)) else _parse_epoch(str(since_raw)) if since_raw else None
    current = fingerprint(repo, since=since, with_files=True, targets=targets)
    current_trees = _as_dict(current["trees"])
    drifted = False
    for name, expected in trees.items():
        actual = _as_dict(current_trees.get(name))
        recorded_entry = _as_dict(expected)
        if not actual or not recorded_entry:
            print(f"{name}: target missing from one side", file=sys.stderr)
            drifted = True
            continue
        if recorded_entry["sha256"] != actual["sha256"]:
            drifted = True
            print(f"DRIFT {name}: {recorded_entry['sha256']} -> {actual['sha256']}")
            _print_file_diff(recorded, current, name)
        else:
            print(f"same  {name}: {actual['sha256']}")
    print(f"combined: {current['combined_sha256']}")
    return 1 if drifted else 0


def _print_file_diff(recorded: dict[str, object], current: dict[str, object], name: str) -> None:
    """Name the files that moved, when both payloads carry per-file hashes."""
    before = _entries(recorded, name)
    after = _entries(current, name)
    if not before or not after:
        print("  (per-file hashes absent; re-run with --files to diff names)")
        return
    added = sorted(after.keys() - before.keys())
    removed = sorted(before.keys() - after.keys())
    changed = sorted(rel for rel in before.keys() & after.keys() if before[rel] != after[rel])
    for label, items in (("added", added), ("removed", removed), ("changed", changed)):
        for rel in items[:15]:
            print(f"  {label}: {rel}")
        if len(items) > 15:
            print(f"  {label}: … and {len(items) - 15} more")


def _entries(payload: dict[str, object], name: str) -> dict[str, str]:
    entry = _as_dict(_as_dict(payload.get("trees")).get(name))
    rows = _as_list(entry.get("entries"))
    return {str(row["rel"]): str(row["sha256"]) for row in (_as_dict(item) for item in rows) if row}


def _parse_epoch(value: str) -> float:
    """Wall-clock (local) → epoch, so ``--since`` needs no timezone gymnastics."""
    return time.mktime(time.strptime(value, _TIME_FORMAT))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--since", type=str, default=None, help="Only files with mtime <= this (e.g. '2026-12-07 10:50:15')")
    parser.add_argument("--files", action="store_true", help="Include per-file hashes (needed for --check diffs)")
    parser.add_argument("--json", type=Path, default=None, help="Write the full payload here")
    parser.add_argument("--check", type=Path, default=None, help="Compare against a recorded payload")
    args = parser.parse_args(argv)

    if args.check is not None:
        return _check(args.repo, args.check)

    payload = fingerprint(args.repo, since=_parse_epoch(args.since) if args.since else None, with_files=args.files)
    _print_summary(payload)
    if args.json is not None:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {args.json}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
