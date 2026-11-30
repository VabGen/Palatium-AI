# tests/unit/test_integration_skip_reasons.py

"""A skip must name a *closed* reason, and the set is a ratchet (075).

The failure mode this closes is the one 075 already names: a skipped test is
indistinguishable from a passing one in the CI summary. ``PALATIUM_REQUIRE_DB=1`` fixed the
"no URL" case for ``tests/integration``, but every other guard (``disposable-only``,
``rls-role``, ``neo4j-optin``, ``schema-unavailable``) still decided *silently* whether a
path ran. Before this gate, ``tests/integration/test_memory_rls_tenant_isolation.py`` skipped
in the ordinary ``integration-db`` job — the job was green and RLS isolation was never
executed.

Step 2 extends the same rule to ``tests/eval`` and ``tests/perf``: a live eval or a perf
benchmark that did not run is exactly as invisible as a skipped SQL test, and both suites
also skip through *centralized* gates in ``tests/conftest.py``.

Properties pinned per suite:

1. every ``pytest.skip`` / ``pytest.mark.skipif`` / ``pytest.importorskip`` in scope starts
   its reason with ``[<code>]``, and ``<code>`` is in that suite's closed list;
2. the per-file counts equal the suite's ``skip_baseline.json`` exactly — growing the set of
   skips is a reviewed edit, not a diff nobody reads;
3. a reason assembled dynamically (``f"{value}"``, a bare name) has no leading literal tag
   and is rejected — the gate must read the tag from the source, not at runtime;
4. for ``tests/integration`` only: no reason may fire in the disposable job, because that
   job asserts "0 skipped" and the two claims would otherwise contradict each other.

The report the integration baseline also carries — ``expected_standard_job_files`` — answers
the practical question "which files skip in the ordinary CI job" without running pytest.
"""

from __future__ import annotations

import ast
import json
import re

from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True, slots=True)
class _Suite:
    """One scope with one baseline: the tag vocabulary and the sites that may skip."""

    name: str
    baseline: Path
    scope: tuple[Path, ...]
    #: Only the integration baseline speaks about CI jobs; eval/perf are operator-driven.
    declares_ci_jobs: bool


_SUITES: tuple[_Suite, ...] = (
    _Suite(
        name="integration",
        baseline=REPO_ROOT / "tests" / "integration" / "skip_baseline.json",
        scope=(
            REPO_ROOT / "tests" / "integration",
            # Included because it owns the shared ``DATABASE_URL``-missing skip: a tag rule
            # that skipped the shared helper would leave the most common skip in the suite
            # untagged.
            REPO_ROOT / "tests" / "support" / "database.py",
        ),
        declares_ci_jobs=True,
    ),
    _Suite(
        name="eval",
        baseline=REPO_ROOT / "tests" / "eval" / "skip_baseline.json",
        scope=(
            REPO_ROOT / "tests" / "eval",
            # Not ``test_*.py``, but it owns ``require_live`` — the skipif behind every live
            # eval module. Missing it would tag 22 skip events by tagging nothing.
            REPO_ROOT / "tests" / "eval" / "live_helpers.py",
            # The three live-family gates live in the root conftest, not in ``tests/eval``.
            REPO_ROOT / "tests" / "conftest.py",
        ),
        declares_ci_jobs=False,
    ),
    _Suite(
        name="perf",
        baseline=REPO_ROOT / "tests" / "perf" / "skip_baseline.json",
        scope=(REPO_ROOT / "tests" / "perf",),
        declares_ci_jobs=False,
    ),
)

_SUITE_NAMES = [suite.name for suite in _SUITES]

#: The job names the integration baseline speaks about. ``dead`` is not a job: it is the
#: assertion that no reason may fire there (see the disposable test). Likewise ``neo4j`` is
#: the graph job: it owns the credentials, so ``[neo4j-optin]`` cannot fire there either.
_STANDARD_JOB = "standard"
_DISPOSABLE_JOB = "disposable"
_NEO4J_JOB = "neo4j"

_TAG_RE = re.compile(r"^\[([a-z0-9-]+)\]")


def _suite(name: str) -> _Suite:
    return next(suite for suite in _SUITES if suite.name == name)


def _baseline(suite: _Suite) -> dict[str, Any]:
    loaded = json.loads(suite.baseline.read_text(encoding="utf-8"))
    assert isinstance(loaded, dict), f"{suite.baseline} must parse to a mapping"
    return loaded


def _closed_reasons(suite: _Suite) -> dict[str, dict[str, Any]]:
    reasons = _baseline(suite)["reasons"]
    assert isinstance(reasons, dict), "the reason list must be a mapping"
    assert reasons, "the reason list must not be empty"
    return reasons


def _files_in_scope(suite: _Suite) -> list[Path]:
    found: list[Path] = []
    for entry in suite.scope:
        if entry.is_dir():
            found.extend(sorted(entry.rglob("test_*.py")))
            found.extend(sorted(entry.glob("conftest.py")))
        else:
            assert entry.is_file(), f"scope entry vanished: {entry}"
            found.append(entry)
    # A file can be listed explicitly and also matched inside a directory (e.g. a future
    # ``tests/eval/conftest.py``): count it once, or the baseline doubles.
    return sorted(set(found))


def _relative(path: Path) -> str:
    return path.relative_to(REPO_ROOT).as_posix()


def _literal_reason(node: ast.expr | None) -> str:
    """The reason text of a skip call, or ``""`` when it is not a literal we can read.

    An f-string is read from its *leading literal*: the tag must come first, so
    ``f"[code] {value}"`` is fine and ``f"{value} [code]"`` is not — the gate must see the
    tag without evaluating anything. A fully dynamic reason (``str(exc)``, a bare name, an
    f-string starting with a placeholder) returns ``""`` and is therefore rejected.
    """
    if node is None:
        return ""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        for part in node.values:
            if isinstance(part, ast.Constant) and isinstance(part.value, str):
                return part.value
            return ""
    return ""


def _is_pytest_skip(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Attribute) and node.attr == "skip" and isinstance(node.value, ast.Name) and node.value.id == "pytest"
    )


def _is_pytest_mark_skip(node: ast.expr) -> bool:
    """``pytest.mark.skip(reason=…)`` — the form the centralized live gates build."""
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "skip"
        and isinstance(node.value, ast.Attribute)
        and node.value.attr == "mark"
    )


def _keyword_reason(node: ast.Call) -> str:
    return next((_literal_reason(kw.value) for kw in node.keywords if kw.arg == "reason"), "")


def _skip_sites(path: Path) -> list[tuple[int, str]]:
    """``(line, reason)`` for every skip call, ``skipif`` and ``importorskip`` in ``path``."""
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    sites: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if _is_pytest_skip(node.func):
            sites.append((node.lineno, _literal_reason(node.args[0] if node.args else None)))
        elif _is_pytest_mark_skip(node.func):
            sites.append((node.lineno, _keyword_reason(node)))
        # @pytest.mark.skipif(condition, reason="[code] …") — ``node.func`` is
        # ``pytest.mark.skipif``, i.e. Attribute(attr="skipif", value=Attribute(attr="mark")).
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "skipif":
            marker = node.func.value
            if isinstance(marker, ast.Attribute) and marker.attr == "mark":
                sites.append((node.lineno, _keyword_reason(node)))
        # pytest.importorskip("pkg", reason="[code] …") — the module is the first positional
        # argument, so the reason can only be a keyword. Without reading it, this skip would
        # be invisible to the gate instead of untagged.
        elif isinstance(node.func, ast.Attribute) and node.func.attr == "importorskip":
            sites.append((node.lineno, _keyword_reason(node)))
    return sorted(sites)


def _tagged_reason(reason: str) -> str | None:
    match = _TAG_RE.match(reason.strip())
    return None if match is None else match.group(1)


def _scan(suite: _Suite) -> dict[str, Counter[str]]:
    """``{file: Counter(reason)}`` for every correctly tagged skip in the suite's scope."""
    counts: dict[str, Counter[str]] = {}
    for path in _files_in_scope(suite):
        for _, reason in _skip_sites(path):
            tag = _tagged_reason(reason)
            if tag is None:
                continue
            counts.setdefault(_relative(path), Counter())[tag] += 1
    return counts


def _files_that_may_skip(suite: _Suite, job: str) -> list[str]:
    closed = _closed_reasons(suite)
    files = {path for path, counts in _scan(suite).items() if any(job in closed[reason]["ci_jobs"] for reason in counts)}
    return sorted(files)


def test_the_suite_list_is_the_three_scopes_the_gate_covers() -> None:
    """Guard against a silently dropped scope: eval/perf were added one by one."""
    assert _SUITE_NAMES == ["integration", "eval", "perf"]
    for suite in _SUITES:
        assert suite.baseline.is_file(), f"baseline vanished: {suite.baseline}"


@pytest.mark.parametrize("name", _SUITE_NAMES)
def test_every_skip_names_a_reason_from_the_closed_list(name: str) -> None:
    suite = _suite(name)
    closed = _closed_reasons(suite)
    problems: list[str] = []
    for path in _files_in_scope(suite):
        for line, reason in _skip_sites(path):
            tag = _tagged_reason(reason)
            if tag is None:
                problems.append(f"{_relative(path)}:{line}: untagged skip — reason must start with a [code]")
            elif tag not in closed:
                problems.append(f"{_relative(path)}:{line}: unknown skip reason [{tag}]; closed set is {sorted(closed)}")
    assert not problems, f"[{name}] skips must declare why they skip:\n" + "\n".join(problems)


@pytest.mark.parametrize("name", _SUITE_NAMES)
def test_the_skip_set_matches_the_baseline_exactly(name: str) -> None:
    """The ratchet: growth is a reviewed edit, and shrinkage must be recorded, not left stale."""
    suite = _suite(name)
    expected = {path: Counter(counts) for path, counts in _baseline(suite)["sites"].items()}
    actual = _scan(suite)

    added = {path: counts for path, counts in actual.items() if counts - expected.get(path, Counter())}
    removed = {path: counts for path, counts in expected.items() if counts - actual.get(path, Counter())}
    assert not added, (
        f"[{name}] new skip sites appeared; update {suite.baseline.relative_to(REPO_ROOT).as_posix()} "
        f"in the same PR and say why the path is skipped. added: { {path: dict(counts) for path, counts in added.items()} }"
    )
    assert not removed, (
        f"[{name}] skip sites disappeared; shrink the baseline in the same PR so the report stays true. "
        f"removed: { {path: dict(counts) for path, counts in removed.items()} }"
    )


@pytest.mark.parametrize(
    "source",
    (
        'pytest.mark.skipif(cond, reason=f"{value} — not tagged")',
        "pytest.skip(str(exc))",
        "pytest.skip(message)",
        'pytest.importorskip("pkg", reason=some_variable)',
        'pytest.mark.skipif(cond, reason="no tag at all")',
    ),
)
def test_a_dynamic_or_untagged_reason_is_rejected(tmp_path: Path, source: str) -> None:
    """The gate reads the *source*, so it must reject what it cannot prove is tagged.

    This is the step-2 regression test for ``test_voice_liveness.py:160``: while the reason
    was ``pytest.skip(str(exc))`` the tag was decided at runtime, and no static gate could
    tell a tagged skip from an untagged one. A leading literal is the requirement.
    """
    probe = tmp_path / "test_probe.py"
    probe.write_text(
        f"import pytest\n\ndef test_probe():\n    cond = message = exc = value = some_variable = None\n    {source}\n",
        encoding="utf-8",
    )

    reasons = [reason for _, reason in _skip_sites(probe)]
    assert reasons, f"the gate did not even see {source!r}"
    assert all(_tagged_reason(reason) is None for reason in reasons), f"an untagged reason slipped through: {reasons}"


@pytest.mark.parametrize("name", _SUITE_NAMES)
def test_a_leading_literal_tag_is_accepted_for_every_form(name: str, tmp_path: Path) -> None:
    """The positive control: every supported form accepts a leading ``[code]`` tag."""
    code = min(_closed_reasons(_suite(name)))
    for index, form in enumerate(
        (
            f'pytest.skip("[{code}] why")',
            f'pytest.mark.skipif(cond, reason=f"[{code}] why {{value}}")',
            f'pytest.importorskip("pkg", reason="[{code}] why")',
        )
    ):
        probe = tmp_path / f"test_probe_{index}.py"
        probe.write_text(
            f"import pytest\n\ndef test_probe():\n    cond = value = None\n    {form}\n",
            encoding="utf-8",
        )
        reasons = [reason for _, reason in _skip_sites(probe)]
        assert reasons, f"the gate did not see {form!r}"
        assert _tagged_reason(reasons[0]) == code, (form, reasons)


def test_the_ordinary_ci_job_report_is_what_the_baseline_declares() -> None:
    """The report IS the answer to "why is CI green when nothing ran" — so it is pinned."""
    suite = _suite("integration")
    declared = sorted(_baseline(suite)["expected_standard_job_files"])
    assert _files_that_may_skip(suite, _STANDARD_JOB) == declared, (
        "files that may skip in the ordinary integration-db job differ from the baseline; "
        "either the tag is wrong or the reported picture is stale"
    )


def test_the_disposable_job_must_expect_zero_skips() -> None:
    """That job asserts "0 skipped" in its own step; a reason that can fire there is a lie.

    A ``disposable-only`` skip exists precisely because the ordinary job cannot satisfy the
    guard. In the disposable job the guard *must* be satisfied — so if any reason claims it
    can fire there, one of the two claims (the CI step, this baseline) is wrong, and the
    cheaper failure is here.
    """
    offenders = _files_that_may_skip(_suite("integration"), _DISPOSABLE_JOB)
    assert not offenders, (
        "these files may skip in the disposable job, which asserts 0 skipped: "
        f"{offenders}. Either the reason does not belong to that job or the CI step is wrong."
    )


def test_the_neo4j_job_must_expect_zero_skips() -> None:
    """The graph job provides ``GRAPHITI_NEO4J_*``, so ``[neo4j-optin]`` cannot fire there.

    Same contradiction as the disposable job: the CI step asserts "0 skipped", so a reason
    that claims it may fire in the job that supplies the credentials is a stale claim — and
    the stale claim is the one that fails first.
    """
    offenders = _files_that_may_skip(_suite("integration"), _NEO4J_JOB)
    assert not offenders, (
        "these files may skip in the neo4j job, which asserts 0 skipped: "
        f"{offenders}. If the credentials are present the fixture cannot skip; if they are "
        "absent, the job's premise is wrong."
    )
