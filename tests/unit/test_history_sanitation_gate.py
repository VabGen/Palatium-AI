"""The rollout gate must be honest: «clean» means «everything scanned, nothing to remove».

SPEC-003 §11 Q2 puts the strict history read **after** the prod sanitation run. The gate that
authorises that step cannot be a boolean over a partial scan: «we did not find anything» in the
first 500 threads says nothing about the rest. These tests pin that distinction — a truncated
scan is never green, and a clean full scan is.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from palatium_ai.application.services.history_sanitation import HistorySanitationService, SanitationScan
from palatium_ai.domain.memory.ports import ThreadDeletion, ThreadPage
from palatium_ai.domain.memory.turns import DialogTurn
from palatium_ai.domain.policies.history_sanitation import RegistryRatification, SanitationRegistry, sha256_text

REPO_ROOT = Path(__file__).resolve().parents[2]
_CLI = REPO_ROOT / "scripts" / "clean_thread_history.py"
#: Код возврата «операция не выполнена» — из CLI, а не из головы: расхождение должно ломать тест.
EXIT_RUNTIME_ERROR = 3

_DIRTY = "<<<HITL_CHOICE_RESUME kind=clarify action_id=choice_1>>>"


class _FakeStore:
    """Не прод: санация на нём не может ссылаться на ``prod_ratified``."""

    is_production = False

    def __init__(self, turns: dict[str, tuple[DialogTurn, ...]]) -> None:
        self._turns = dict(turns)

    async def list_thread_ids(self, *, limit: int, cursor: str | None = None) -> ThreadPage:
        ids = tuple(self._turns)
        start = (
            0
            if cursor is None
            else next(
                (index + 1 for index, thread_id in enumerate(ids) if thread_id == cursor),
                len(ids),
            )
        )
        page = ids[start : start + limit]
        has_more = start + len(page) < len(ids)
        return ThreadPage(thread_ids=page, next_cursor=page[-1] if has_more and page else None)

    async def list_turns(self, *, thread_id: str) -> tuple[DialogTurn, ...]:
        return self._turns.get(thread_id, ())

    async def delete_turns(self, *, thread_id: str, turn_ids: Sequence[UUID]) -> ThreadDeletion:
        doomed = set(turn_ids)
        self._turns[thread_id] = tuple(turn for turn in self._turns.get(thread_id, ()) if turn.id not in doomed)
        return ThreadDeletion(thread_id=thread_id, deleted_count=len(turn_ids), remaining=self._turns[thread_id])

    async def insert_turns(self, *, thread_id: str, turns: Sequence[DialogTurn]) -> int:
        self._turns[thread_id] = tuple(sorted((*self._turns.get(thread_id, ()), *turns), key=lambda item: item.seq))
        return len(turns)

    async def count_exact_content(self, *, content: str) -> int:
        return sum(1 for turns in self._turns.values() for turn in turns if turn.content == content)

    async def read_session_context(self, *, thread_id: str) -> Mapping[str, object] | None:
        return None


def _turn(thread: str, seq: int, content: str) -> DialogTurn:
    return DialogTurn(
        id=UUID(int=seq + 1),
        thread_id=thread,
        role="user",
        content=content,
        seq=seq,
        created_at=datetime(2026, 11, 19, tzinfo=UTC),
    )


def _service(turns: dict[str, tuple[DialogTurn, ...]]) -> HistorySanitationService:
    return HistorySanitationService(store=_FakeStore(turns), registry=SanitationRegistry())


@pytest.mark.asyncio()
async def test_a_full_scan_with_nothing_to_remove_is_clean() -> None:
    scan = await _service({"t1": (_turn("t1", 0, "привет"),), "t2": (_turn("t2", 0, "разбор"),)}).scan()

    assert scan.threads_seen == 2
    assert scan.truncated is False
    assert scan.clean is True


@pytest.mark.asyncio()
async def test_a_truncated_scan_is_never_clean() -> None:
    """Three threads, limit two: the third could still be dirty — «clean» would be a lie."""
    store: dict[str, tuple[DialogTurn, ...]] = {
        "t1": (_turn("t1", 0, "a"),),
        "t2": (_turn("t2", 0, "b"),),
        "t3": (_turn("t3", 0, "c"),),
    }

    scan = await _service(store).scan(limit_threads=2)

    assert scan.threads_seen == 2
    assert scan.truncated is True
    assert scan.clean is False


@pytest.mark.asyncio()
async def test_a_dirty_thread_is_never_clean() -> None:
    scan = await _service({"t1": (_turn("t1", 0, _DIRTY),)}).scan()

    assert scan.truncated is False
    assert scan.clean is False
    assert scan.plans[0].thread_id == "t1"


@pytest.mark.asyncio()
async def test_the_report_distinguishes_scanned_threads_from_threads_with_removals() -> None:
    """`threads_scanned == 0` alone read as «nothing found» even when nothing was looked at."""
    service = _service({"t1": (_turn("t1", 0, "clean"),), "t2": (_turn("t2", 0, _DIRTY),)})

    scan = await service.scan()
    report = service.summarize(scan.plans, scan=scan)

    assert report.threads_scanned == 1, "threads with removals"
    assert report.threads_seen == 2, "threads actually looked at"
    assert report.is_complete() is True


@pytest.mark.asyncio()
async def test_a_truncated_apply_report_is_not_complete() -> None:
    service = _service({f"t{i}": (_turn(f"t{i}", 0, _DIRTY),) for i in range(3)})

    scan = await service.scan(limit_threads=2)
    report = await service.apply(
        scan.plans,
        scan=scan,
        ratification=RegistryRatification(source="fixtures", entries=()),
        expected_registry_sha256=service.scope_digest(scan.plans),
    )

    assert report.scan_truncated is True
    assert report.is_complete() is False


@pytest.mark.asyncio()
async def test_explicit_thread_ids_are_never_truncated() -> None:
    """An operator asking for exact threads gets a definitive answer about exactly those."""
    service = _service({"t1": (_turn("t1", 0, "clean"),), "t2": (_turn("t2", 0, "clean"),)})

    scan = await service.scan(thread_ids=("t1",), limit_threads=1)

    assert scan.truncated is False
    assert scan.clean is True


def test_an_unreachable_database_is_a_runtime_error_not_a_config_error(tmp_path: Path) -> None:
    """Exit codes are the rollout contract: 2 means «fix the arguments», 3 means «the run failed».

    A gate that reports «invalid config» when Postgres is down teaches automation to retry the
    same command forever, and teaches the operator to read a hard failure as a typo. The CLI is
    run as a process (not imported) because the exit code and the absence of a traceback are the
    behaviour under test.
    """
    registry = tmp_path / "empty.json"
    registry.write_text('{"entries": []}', encoding="utf-8")
    env = {
        **os.environ,
        "POSTGRES_HOST": "127.0.0.1",
        "POSTGRES_PORT": "1",  # nothing listens here: connection refused, immediately
        "POSTGRES_USER": "postgres",
        "POSTGRES_PASSWORD": "test",
        "POSTGRES_DB": "postgres",
        "POSTGRES_SCHEMA": "palatium_ai",
        "LITELLM_MASTER_KEY": "sk-test",
    }
    completed = subprocess.run(  # noqa: S603 — fixed argv, no shell, no user input
        [sys.executable, str(_CLI), "--verify-clean", "--registry", str(registry)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )

    assert completed.returncode == EXIT_RUNTIME_ERROR, completed.stdout + completed.stderr
    assert "Traceback" not in completed.stderr
    assert "операция не выполнена" in completed.stderr


def _shipped_registry() -> SanitationRegistry:
    raw = json.loads((REPO_ROOT / "scripts" / "history_sanitation_registry.json").read_text(encoding="utf-8"))
    return SanitationRegistry.model_validate(raw)


def _candidate_service(turns: dict[str, tuple[DialogTurn, ...]]) -> HistorySanitationService:
    return HistorySanitationService(store=_FakeStore(turns), registry=_shipped_registry())


@pytest.mark.asyncio()
async def test_report_candidates_reports_an_uncovered_variant_and_skips_the_covered_one() -> None:
    """Обнаружение — не удаление: похожая строка попадает в отчёт, покрытая реестром — нет.

    Разница в одно слово — это *другая* строка. Реестр удаляет байт-в-байт, поэтому
    «почти та же» реплика остаётся кандидатом для человека, а не «уже известно».
    """
    covered = "User prefers to be addressed as Gennady"
    variant = "User prefers to be addressed as Gennady Ivanov"
    service = _candidate_service(
        {
            "t1": (_turn("t1", 0, covered), _turn("t1", 1, variant)),
            "t2": (_turn("t2", 0, "разбери заявление"),),
        }
    )

    report = await service.report_candidates()

    assert report.threads_seen == 2
    assert report.turns_seen == 3
    assert report.truncated is False
    assert [group.kind for group in report.groups] == ["profile_fact_as_reply"]
    assert report.total == 1
    (sample,) = report.groups[0].samples
    assert sample.sha256 == sha256_text(variant)
    assert sample.thread_id == "t1"


@pytest.mark.asyncio()
async def test_a_candidate_report_removes_nothing() -> None:
    """`--report-candidates` — чтение; регрессия, удаляющая реплику по эвристике, падает здесь."""
    turns = {"t1": (_turn("t1", 0, "```python\ndef f():\n    return 1\n```"),)}
    store = _FakeStore(turns)
    service = HistorySanitationService(store=store, registry=_shipped_registry())

    report = await service.report_candidates()

    assert [group.kind for group in report.groups] == ["code_fixture"]
    assert await store.list_turns(thread_id="t1") == turns["t1"]


@pytest.mark.asyncio()
async def test_a_truncated_candidate_report_says_so_and_names_the_cursor() -> None:
    """Неполный скан не выдаётся за полный: иначе «ничего не нашли» читается как факт."""
    store: dict[str, tuple[DialogTurn, ...]] = {f"t{i}": (_turn(f"t{i}", 0, "напиши функцию на Python"),) for i in range(3)}

    report = await _candidate_service(store).report_candidates(limit_threads=2)

    assert report.threads_seen == 2
    assert report.truncated is True
    assert report.next_cursor == "t1"
    assert report.total == 2


# --- `--apply` preconditions: the rollout contract, pinned -------------------------------
#
# `docs/runbook.md` §7.3 used to say `--apply` on one line, which the code refuses twice
# (canary thread + dry-run digest). These tests hold both refusals in place, so the runbook
# can be checked against behaviour instead of trust.

_CLI_MODULE = "clean_thread_history_under_test"


def _cli_module() -> Any:
    """Import the CLI as a module (it is not a package) without running ``main``."""
    import importlib.util

    if _CLI_MODULE in sys.modules:
        return sys.modules[_CLI_MODULE]
    spec = importlib.util.spec_from_file_location(_CLI_MODULE, _CLI)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_CLI_MODULE] = module
    spec.loader.exec_module(module)
    return module


def _apply_args(**overrides: object) -> Any:
    defaults = {
        "thread_id": [],
        "allow_mass_apply": False,
        "allow_truncated_scan": False,
    }
    return argparse.Namespace(**{**defaults, **overrides})


def test_apply_without_a_thread_id_is_refused_as_a_config_error() -> None:
    """The canary is one thread named by a human; a mass run needs its own flag.

    Exit code 2 (not 3) is the point: automation must not retry the same command forever.
    """
    cli = _cli_module()
    scan = SanitationScan(plans=(), threads_seen=3)

    refusal = cli._apply_refusal(_apply_args(), scan)

    assert refusal is not None
    assert "--thread-id" in refusal
    assert "--allow-mass-apply" in refusal


def test_apply_on_a_truncated_scan_is_refused_unless_explicitly_allowed() -> None:
    """A plan built on «the first 500 threads» deletes what it saw and is silent about the rest."""
    cli = _cli_module()
    truncated = SanitationScan(plans=(), threads_seen=500, truncated=True, next_cursor="t500")

    refused = cli._apply_refusal(_apply_args(thread_id=["t1"]), truncated)
    allowed = cli._apply_refusal(_apply_args(thread_id=["t1"], allow_truncated_scan=True), truncated)

    assert refused is not None
    assert "--allow-truncated-scan" in refused
    assert allowed is None


@pytest.mark.asyncio()
async def test_apply_without_the_dry_run_digest_is_refused() -> None:
    """The digest is the only link between «the report a human read» and «the rows deleted».

    The runbook's step 2 must therefore carry `--expected-registry-sha256` from step 1; an
    empty value is refused by the service, not only by the CLI. The positive half is here on
    purpose: without it a refusal could be produced by any unrelated precondition and the test
    would still pass.
    """
    empty: dict[str, tuple[DialogTurn, ...]] = {}
    service = HistorySanitationService(store=_FakeStore(empty), registry=_shipped_registry())
    ratification = RegistryRatification(source="fixtures")

    refused = await service.apply_refusals(
        (),
        ratification=ratification,
        expected_registry_sha256="",
        r1_closed=True,
    )
    accepted = await service.apply_refusals(
        (),
        ratification=ratification,
        expected_registry_sha256=service.scope_digest(()),
        r1_closed=True,
    )

    assert len(refused) == 1
    assert "--expected-registry-sha256" in refused[0]
    assert "отпечаток" in refused[0]
    assert accepted == ()


# --- the runbook is checked against the parser, not against trust -------------------------
#
# The defect these tests close: §7.3 documented `--apply` alone, which the CLI refuses. Prose
# in a doc cannot be reviewed by CI, but the *argv* can: every documented command must parse,
# and every documented `--apply` must survive the same canary rule the CLI applies at runtime.

_RUNBOOK = REPO_ROOT / "docs" / "runbook.md"
_SCRIPT = "scripts/clean_thread_history.py"


def _documented_commands() -> list[list[str]]:
    """Argv of every `uv run python scripts/clean_thread_history.py …` line in the runbook."""
    import re
    import shlex

    commands: list[list[str]] = []
    for raw in _RUNBOOK.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line.startswith(f"uv run python {_SCRIPT}"):
            continue
        # Placeholders (`<ID>`, `<sha из шага 1>`) contain spaces; they are one argv token each.
        commands.append(shlex.split(re.sub(r"<[^>]*>", "PLACEHOLDER", line))[3:])
    return commands


def test_every_documented_sanitation_command_parses() -> None:
    """A flag renamed in the parser must break the doc, not the operator at rollout time."""
    parser = _cli_module()._build_parser()
    commands = _documented_commands()

    assert len(commands) >= 3, "runbook §7.3 lost its commands — the gate below would be vacuous"
    for argv in commands:
        assert argv[0] == _SCRIPT
        parser.parse_args(argv[1:])  # raises SystemExit on an unknown/missing flag


def test_every_documented_apply_survives_the_canary_rule() -> None:
    """The doc may not teach a command the CLI refuses. This is the `--thread-id` case."""
    cli = _cli_module()
    parser = cli._build_parser()
    scan = SanitationScan(plans=(), threads_seen=0)

    applies = [argv for argv in _documented_commands() if "--apply" in argv]

    assert applies, "runbook §7.3 must show the apply step; otherwise this gate is vacuous"
    for argv in applies:
        args = parser.parse_args(argv[1:])
        assert cli._apply_refusal(args, scan) is None, f"runbook documents a refused command: {argv}"
        # The digest is what binds the deleted rows to the report a human reviewed.
        assert args.expected_registry_sha256, f"runbook --apply has no dry-run digest: {argv}"
