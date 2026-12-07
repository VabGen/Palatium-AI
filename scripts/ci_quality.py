#!/usr/bin/env python
"""Cross-platform CI quality baseline.

Gates (in order):
  1. ruff        — lint + security selectors (``S``), whole repo (matches ``tox -e lint``).
                 Vendored skill helpers are excluded from style (ADR-0038); steps 2-3 replace it.
  2. vendor      — ``scripts/check_skill_scripts.py``: recorded import, compiles, text only.
  3. vendor ruff — syntax/undefined names only (``E9,F63,F82,F821``) over those helpers.
  4. ruff format — formatting drift check (pyproject: ``ruff format .``).
  5. markers     — debt markers must be ``<MARKER>(owner, ticket, date): …`` (rule 086).
  6. skills-lock — product ``skills/procedural/skills-lock.json`` drift (CMD4; warn-only).
  7. layers      — hexagonal import contract from rule 000 (``scripts/check_import_layers.py``).
  7b. declared deps — ``src/`` + ``mcp_servers/`` imports must be declared where installed (ADR-0039).
  8. mypy        — ``--strict`` on the platform package.
  9. pytest      — ``tests/`` suite (``slow`` / live deselected — 080/075) + coverage.
                 ``tests/invariants`` is excluded here and gated by the ratchet job
                 (``scripts/check_invariant_ratchet.py``, ``.github/workflows/invariants.yml``):
                 those modules are contract-first, so an invariant that is not ratified yet is
                 red by design and must not fail unrelated PRs (077).
                 Prompt-audit closures + LLM dials unit/smoke ride this selection
                 (pin: ``tests/unit/test_ci_prompt_controls_gates.py``).
  10. coverage   — ``domain/policies`` >= 90% (docs/max-pro-level-tz.md §13/§15).
  11. SLA math   — budget gate arithmetic.
  12. agent evals — deterministic baseline.
  13. PyJWT      — conflict guard (``jwt`` must not shadow ``PyJWT``).

SCA (pip-audit) lives in ``scripts/ci_security.py`` — separate CI job, separate concern.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

from importlib import metadata
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_ARTIFACTS = _ROOT / "artifacts"
_COVERAGE_JSON = _ARTIFACTS / "coverage.json"

# docs/max-pro-level-tz.md §13 + §15: "Coverage domain/policies >= 90%".
_POLICIES_COVERAGE_TARGET = float(os.environ.get("PALATIUM_COV_MIN_POLICIES", "90"))
# Global floor is a ratchet: unset → measured & reported, then pinned by the team.
_GLOBAL_COVERAGE_TARGET = os.environ.get("PALATIUM_COV_MIN_GLOBAL", "").strip()
_POLICIES_PATH_FRAGMENT = "/domain/policies/"
# An async test without @pytest.mark.asyncio would be silently not-run under strict mode.
# `slow` is excluded on purpose (080, 075): load/scaling tests measure the *machine*, so
# they belong to `make perf` / the nightly workflow, not the pull-request path.
_PYTEST_MARKER_EXPR = "not live and not llm_live and not slow"


def _run(title: str, argv: list[str]) -> None:
    print(f"== {title} ==")
    completed = subprocess.run(argv, cwd=_ROOT, check=False)  # noqa: S603
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)


def _installed_distribution_names() -> set[str]:
    """Installed distribution names, lower-cased, tolerating metadata without ``Name``.

    ``importlib.metadata`` on 3.14 returns ``None`` for a missing field instead of raising
    ``KeyError``; an editable/local wheel without ``Name`` used to crash the guard with
    ``AttributeError`` before it ever looked for the conflict it exists to catch.
    """
    names: set[str] = set()
    for dist in metadata.distributions():
        # ``.get`` instead of ``["Name"]``: 3.14 deprecates implicit-None ``__getitem__``
        # and will raise ``KeyError`` for a missing field — the guard must not die on
        # incomplete metadata either way.
        name = dist.metadata.get("Name")
        if name:
            names.add(name.lower())
    return names


def _assert_pyjwt_not_shadowed() -> None:
    print("== conflict check: jwt vs PyJWT ==")
    names = _installed_distribution_names()
    if "jwt" in names and "pyjwt" in names:
        raise SystemExit(
            "Conflicting package 'jwt' is installed alongside PyJWT. Remove it (`uv remove jwt` then `uv sync`). Use PyJWT only."
        )
    from jwt import PyJWKClient  # noqa: F401

    print("PyJWT import OK")


def _coverage_summary() -> tuple[float, float]:
    """Return ``(global_percent, policies_percent)`` from the pytest-cov JSON report."""
    if not _COVERAGE_JSON.exists():
        raise SystemExit(f"Coverage report missing: {_COVERAGE_JSON.relative_to(_ROOT).as_posix()}")
    data = json.loads(_COVERAGE_JSON.read_text(encoding="utf-8"))
    files = data.get("files", {})
    if not isinstance(files, dict):
        raise SystemExit("Coverage report has unexpected shape (no 'files' mapping)")

    global_statements = global_covered = 0
    policies_statements = policies_covered = 0
    for raw_path, entry in files.items():
        if not isinstance(entry, dict):
            continue
        summary = entry.get("summary", {})
        statements = int(summary.get("num_statements", 0))
        covered = int(summary.get("covered_lines", 0))
        global_statements += statements
        global_covered += covered
        # Path-shape agnostic (absolute vs relative, POSIX vs Windows separators).
        if _POLICIES_PATH_FRAGMENT in Path(raw_path).as_posix():
            policies_statements += statements
            policies_covered += covered

    if global_statements == 0:
        raise SystemExit("Coverage report contains no statements — check --cov scope")
    if policies_statements == 0:
        raise SystemExit("Coverage report contains no domain/policies files — check --cov scope")
    return (
        100.0 * global_covered / global_statements,
        100.0 * policies_covered / policies_statements,
    )


def _enforce_coverage() -> None:
    global_percent, policies_percent = _coverage_summary()
    print(f"coverage: global={global_percent:.2f}%  domain/policies={policies_percent:.2f}%")

    if policies_percent < _POLICIES_COVERAGE_TARGET:
        raise SystemExit(
            f"domain/policies coverage {policies_percent:.2f}% < "
            f"{_POLICIES_COVERAGE_TARGET:g}% (docs/max-pro-level-tz.md §13, §15)"
        )

    if _GLOBAL_COVERAGE_TARGET:
        floor = float(_GLOBAL_COVERAGE_TARGET)
        if global_percent < floor:
            raise SystemExit(f"global coverage {global_percent:.2f}% < {floor:g}% (PALATIUM_COV_MIN_GLOBAL)")
        print(f"coverage: global floor {floor:g}% satisfied")
    else:
        print(f"coverage: global floor not enforced (set PALATIUM_COV_MIN_GLOBAL to ratchet above {global_percent:.2f}%)")


def main() -> int:
    """Run lint, typing, full test suite + coverage gates, SLA math and agent evals."""
    # Whole repo, matching `tox -e lint`. Linting only src/scripts/tests would let
    # mcp_servers/ (shipped code, see mcp_servers/Dockerfile) drift out of the gate.
    _run("ruff check", ["uv", "run", "ruff", "check", "."])
    # The skill-pack helpers are vendored third-party code and the style gate above skips them
    # (pyproject exclude + ADR-0038). Syntax and undefined names are still gated: a corrupted
    # or truncated copy would otherwise reach the agent's file system silently.
    _run("skill scripts (vendor)", ["uv", "run", "python", "scripts/check_skill_scripts.py"])
    # Passed as explicit files: a directory argument would be filtered by the same exclude.
    _vendor_scripts = sorted(str(path) for path in (_ROOT / "skills" / "procedural").glob("*/scripts/**/*.py"))
    if _vendor_scripts:
        _run(
            "skill scripts syntax (vendor)",
            [
                "uv",
                "run",
                "ruff",
                "check",
                "--select",
                "E9,F63,F82,F821",
                *_vendor_scripts,
            ],
        )
    # Formatting is part of the standard (pyproject: "uv run ruff format .").
    # Enforced so it cannot silently drift between waves.
    _run("ruff format --check", ["uv", "run", "ruff", "format", "--check", "."])
    # Rule 086: a debt marker without owner/ticket/date is not a record. Cheap, whole-repo,
    # and it fails only on malformed markers — age is reported, not gated (see the script).
    _run("debt markers (086)", ["uv", "run", "python", "scripts/check_todos.py"])
    # Warn-only until CMD4 soak; flip to --strict when ALLOW_SELF_AUTHORED_SKILLS leaves false.
    _run("product skills-lock (CMD4)", ["uv", "run", "python", "scripts/check_skills_lock.py"])
    # Rule 000: application/ must not import infrastructure/, core/ imports nothing, etc.
    # Standalone checker instead of import-linter — see scripts/check_import_layers.py.
    _run("import layers (000)", ["uv", "run", "python", "scripts/check_import_layers.py"])
    # ADR-0039: a module-level import in src/ must be a direct [project.dependencies] entry,
    # because the runtime image installs `--no-default-groups`. A drift here builds an image
    # that boots and immediately raises ModuleNotFoundError (python-docx, 2026-12-05).
    _run("declared deps (ADR-0039)", ["uv", "run", "python", "scripts/check_declared_deps.py"])
    # S1: the untrusted-envelope grammar is spelled only in core/prompting.
    _run("fence literals (S1)", ["uv", "run", "python", "scripts/check_fence_literals.py"])
    _run("EDMS fixtures gate", ["uv", "run", "python", "scripts/check_edms_fixtures.py"])
    _run(
        "tracked env secrets gate (I1.3 baseline)",
        ["uv", "run", "python", "scripts/check_env_secrets.py", "--baseline"],
    )
    _run(
        "mypy --strict (src/palatium_ai)",
        [
            "uv",
            "run",
            "mypy",
            "--strict",
            "src/palatium_ai",
        ],
    )

    _ARTIFACTS.mkdir(parents=True, exist_ok=True)
    coverage_report = _COVERAGE_JSON.relative_to(_ROOT).as_posix()
    _run(
        "pytest (tests/ minus live/slow + coverage)",
        [
            "uv",
            "run",
            "pytest",
            "tests",
            # Invariant modules are contract-first: an unratified invariant is red by design,
            # so it cannot run in the general suite. The ratchet job runs exactly the ratified
            # set (scripts/check_invariant_ratchet.py --run, .github/workflows/invariants.yml).
            "--ignore=tests/invariants",
            "-q",
            "-m",
            _PYTEST_MARKER_EXPR,
            "--cov=palatium_ai",
            "--cov-report=term-missing",
            f"--cov-report=json:{coverage_report}",
        ],
    )
    _enforce_coverage()

    _run("SLA math gate", ["uv", "run", "python", "scripts/run_sla_gates.py", "--check-math"])
    _run("agent evals baseline", ["uv", "run", "python", "scripts/run_agent_evals.py"])
    # Live --load-health (incl. concurrency=1000) is ops/staging only — not PR CI.
    _assert_pyjwt_not_shadowed()
    print("ci_quality: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
