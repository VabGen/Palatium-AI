"""Tests for ``scripts/code_state_fingerprint.py`` — the code-state hash the S1 report cites.

The report says "these numbers describe *this* tree". That claim is only worth something if
the hash is deterministic, ignores what cannot matter (caches, compiled assets) and reacts to
what does (one changed byte, one rename). Everything here runs on a throwaway tree: nothing
touches the real repository, so the test is fast and cannot go stale when the product moves.
"""

from __future__ import annotations

import json
import os

from pathlib import Path

import pytest

from scripts.code_state_fingerprint import Target, _check, fingerprint, main

_TREE = ("app", "app")

#: Two files are enough to prove determinism and change detection.
_FILES = {
    "pkg/a.py": "print('a')\n",
    "pkg/b.yaml": "key: value\n",
}


def _write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _tree(tmp_path: Path, files: dict[str, str] | None = None) -> tuple[Path, tuple[Target, ...]]:
    """Write the fixture files into the target tree and return (repo root, targets)."""
    for rel, text in (files or _FILES).items():
        _write(_tree_dir(tmp_path), rel, text)
    return tmp_path, (Target(_TREE[0], _TREE[1]),)


def _tree_dir(repo: Path) -> Path:
    """The target directory inside the throwaway repo (not the repo root)."""
    return repo / _TREE[1]


def _sha(payload: dict[str, object]) -> str:
    return str(payload["combined_sha256"])


def test_same_bytes_same_hash(tmp_path: Path) -> None:
    root, targets = _tree(tmp_path)
    first = fingerprint(root, targets=targets)
    second = fingerprint(root, targets=targets)
    assert _sha(first) == _sha(second)


def test_one_changed_byte_changes_the_hash(tmp_path: Path) -> None:
    root, targets = _tree(tmp_path)
    before = _sha(fingerprint(root, targets=targets))
    _write(_tree_dir(root), "pkg/a.py", "print('b')\n")
    assert _sha(fingerprint(root, targets=targets)) != before


def test_a_rename_changes_the_hash(tmp_path: Path) -> None:
    """The manifest hashes ``path + content``: identical bytes under a new name are a change."""
    root, targets = _tree(tmp_path)
    before = _sha(fingerprint(root, targets=targets))
    (_tree_dir(root) / "pkg/a.py").rename(_tree_dir(root) / "pkg/c.py")
    assert _sha(fingerprint(root, targets=targets)) != before


def test_caches_and_compiled_assets_are_ignored(tmp_path: Path) -> None:
    root, targets = _tree(tmp_path)
    clean = _sha(fingerprint(root, targets=targets))
    _write(_tree_dir(root), "pkg/__pycache__/a.cpython-312.pyc", "binary")
    _write(_tree_dir(root), "pkg/entry.pyc", "binary")
    _write(_tree_dir(root), "node_modules/dep/index.js", "x")
    assert _sha(fingerprint(root, targets=targets)) == clean


def test_assets_above_the_cap_are_skipped_not_hashed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A 20 MB wasm bundle must not move the hash; it is reported, not guessed at."""
    monkeypatch.setattr("scripts.code_state_fingerprint._MAX_BYTES", 32)
    root, targets = _tree(tmp_path)
    clean = fingerprint(root, targets=targets)
    _write(_tree_dir(root), "pkg/blob.txt", "x" * 64)
    after = fingerprint(root, targets=targets)
    assert _sha(after) == _sha(clean)
    trees = after["trees"]
    assert isinstance(trees, dict)
    entry = trees[_TREE[0]]
    assert isinstance(entry, dict)
    assert entry["skipped_large"] == 1


def test_since_keeps_only_files_untouched_after_the_cutoff(tmp_path: Path) -> None:
    root, targets = _tree(tmp_path)
    old = fingerprint(root, targets=targets)
    edited = _write(_tree_dir(root), "pkg/b.yaml", "key: changed\n")
    future = edited.stat().st_mtime + 3600
    os.utime(edited, (future, future))

    provable = fingerprint(root, since=edited.stat().st_mtime - 1, targets=targets)
    excluded = provable["excluded_after_since"]
    assert isinstance(excluded, list)
    assert [item["file"] for item in excluded if isinstance(item, dict)] == ["app/pkg/b.yaml"]

    # The provable hash equals the hash of the tree without that file — no silent inclusion.
    (_tree_dir(root) / "pkg/b.yaml").unlink()
    assert _sha(provable) == _sha(fingerprint(root, targets=targets))
    assert _sha(provable) != _sha(old)


def test_check_reports_drift_and_match(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root, targets = _tree(tmp_path)
    recorded = tmp_path / "recorded.json"
    recorded.write_text(json.dumps(fingerprint(root, targets=targets)), encoding="utf-8")
    assert _check(root, recorded, targets=targets) == 0

    _write(_tree_dir(root), "pkg/a.py", "print('moved')\n")
    assert _check(root, recorded, targets=targets) == 1
    out = capsys.readouterr().out
    assert f"DRIFT {_TREE[0]}" in out


def test_check_names_the_files_that_moved(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    root, targets = _tree(tmp_path)
    recorded = tmp_path / "recorded.json"
    recorded.write_text(json.dumps(fingerprint(root, with_files=True, targets=targets)), encoding="utf-8")
    _write(_tree_dir(root), "pkg/a.py", "print('moved')\n")

    assert _check(root, recorded, targets=targets) == 1
    out = capsys.readouterr().out
    assert "changed: app/pkg/a.py" in out


def test_check_rejects_a_foreign_payload(tmp_path: Path) -> None:
    root, targets = _tree(tmp_path)
    foreign = tmp_path / "foreign.json"
    foreign.write_text(json.dumps({"schema": "something-else"}), encoding="utf-8")
    assert _check(root, foreign, targets=targets) == 2


def test_check_of_a_provable_payload_ignores_later_files(tmp_path: Path) -> None:
    """A payload recorded with ``--since`` is re-checked with that cutoff: files added later
    must not show up as drift, otherwise the check cries wolf on every new module."""
    root, targets = _tree(tmp_path)
    cutoff = max((_tree_dir(root) / rel).stat().st_mtime for rel in _FILES)
    recorded = tmp_path / "provable.json"
    recorded.write_text(json.dumps(fingerprint(root, since=cutoff, targets=targets)), encoding="utf-8")

    late = _write(_tree_dir(root), "pkg/late.py", "print('added after the run')\n")
    future = cutoff + 3600
    os.utime(late, (future, future))

    assert _check(root, recorded, targets=targets) == 0, "a file born after the cutoff is not drift"


def test_cli_help_builds(capsys: pytest.CaptureFixture[str]) -> None:
    """``--help`` interpolates every help string: a ``%`` there crashes argparse, not the test."""
    with pytest.raises(SystemExit) as exit_info:
        main(["--help"])
    assert exit_info.value.code == 0
    assert "--since" in capsys.readouterr().out


def test_since_parses_the_documented_format() -> None:
    from scripts.code_state_fingerprint import _parse_epoch

    assert _parse_epoch("2026-12-07 10:50:15") == pytest.approx(
        __import__("time").mktime(__import__("time").strptime("2026-12-07 10:50:15", "%Y-%m-%d %H:%M:%S"))
    )
