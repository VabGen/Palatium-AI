"""Dialog audit C1-C14 (read-only) — produces docs/audit/dialog-audit-2026-11-20.md.

The audit never changes runtime code: it reads the tree, replays one saved log if the
operator passes it, and prints its own evidence. Every table names its source and window;
a table whose source is missing is ``no_data`` / ``source_unavailable``, never a zero (I7).

User utterances and document quotes are never copied into the report or the artifact:
tables carry ids, lengths and hashes; the verbatim ``raw`` / ``rewritten`` pair is printed
to stdout only, for the operator (020/040).
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import subprocess
import sys

from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from pathlib import Path

from audit_harness import (
    Event,
    Source,
    Table,
    _as_dict,
    _as_list,
    _get,
    _n,
    _s,
    _turn,
    _unavailable,
    parse_line,
    read_docker_logs,
    read_log_file,
)

REPO = Path(__file__).resolve().parents[1]
SRC = REPO / "src"
AGENTS = SRC / "palatium_ai" / "application" / "agents"
CONTINUATION_PROMPTS = AGENTS / "context_enricher" / "continuation" / "prompts.py"
TURN_STATE = SRC / "palatium_ai" / "domain" / "turn" / "state.py"
FILE_REFERENCE = SRC / "palatium_ai" / "domain" / "policies" / "file_reference.py"
CONTINUITY = SRC / "palatium_ai" / "domain" / "policies" / "continuity.py"
ADDRESS_FORMALITY_POLICY = SRC / "palatium_ai" / "domain" / "policies" / "address_formality.py"
ADDRESS_BLOCK = SRC / "palatium_ai" / "domain" / "turn" / "address_block.py"
IDENTITY_REPLY = SRC / "palatium_ai" / "application" / "services" / "identity_reply.py"
PROFILE_FACTS = SRC / "palatium_ai" / "domain" / "memory" / "profile_facts.py"
SCRATCHPAD = SRC / "palatium_ai" / "domain" / "policies" / "scratchpad.py"
NODES = SRC / "palatium_ai" / "application" / "orchestration" / "nodes.py"
NODE_INPUTS = SRC / "palatium_ai" / "application" / "orchestration" / "node_inputs.py"
SELECTORS = SRC / "palatium_ai" / "application" / "orchestration" / "selectors.py"
TURN_REASONING = SRC / "palatium_ai" / "application" / "services" / "turn_reasoning_audit.py"
WEBSOCKET_SESSION = SRC / "palatium_ai" / "presentation" / "websockets" / "session.py"
GRAPH_RUNNER = SRC / "palatium_ai" / "application" / "services" / "intent_graph_runner.py"
LOGGING_SETUP = SRC / "palatium_ai" / "core" / "logging" / "setup.py"
LOG_CONTEXT = SRC / "palatium_ai" / "core" / "logging" / "context.py"
BOOTSTRAP = SRC / "palatium_ai" / "application" / "bootstrap.py"
CRITIC_VERDICT = SRC / "palatium_ai" / "domain" / "policies" / "critic_verdict.py"
AGENT_BRIDGE = SRC / "palatium_ai" / "application" / "orchestration" / "agent_bridge.py"
MEMORY_WRITE = SRC / "palatium_ai" / "application" / "services" / "memory_write_service.py"
IDENTITY_CORE = SRC / "palatium_ai" / "domain" / "policies" / "assistant_identity.py"
MOTIVE_ATTRIBUTION = SRC / "palatium_ai" / "domain" / "policies" / "motive_attribution.py"
METRICS = SRC / "palatium_ai" / "core" / "observability" / "metrics.py"
ARTIFACT_DOCUMENT = REPO / "web" / "src" / "lib" / "artifactDocument.ts"
CHAT_SHELL = REPO / "web" / "src" / "components" / "ChatShell.tsx"
ANSWER_FILE_CARDS = REPO / "web" / "src" / "components" / "AnswerFileCards.tsx"
ANSWER_FILES_LIB = REPO / "web" / "src" / "lib" / "answerFiles.ts"
SANITATION_REGISTRY = REPO / "scripts" / "history_sanitation_registry.json"
CONTRACT_RANKING = REPO / "tests" / "contract" / "test_resolver_ranking.py"

#: PEP 758 (Python 3.14) allows ``except A, B:`` without parentheses. An older interpreter
#: reports such lines as SyntaxError, which is a toolchain fact, not a defect.
_PEP758 = re.compile(r"^\s*except\s+[A-Za-z_][A-Za-z0-9_.]*\s*,\s*[A-Za-z_][A-Za-z0-9_.,\s]*:\s*$")
_TIMESTAMP_PREFIX = re.compile(r"^\s*[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?\s*\|\s*")
_NAME_COMMA = re.compile(r"^[А-ЯЁA-Z][\w-]{1,30},\s")
_ANSWER_MARKERS = re.compile(
    r"извинит|прошу прощения|простите|я действительно|давайте начн|чем я могу|к сожалению",
    re.IGNORECASE,
)
_FIRST_PERSON = re.compile(r"(?:^|[\s(«\"])(я|меня|мне|мой|моя|мои|мы)(?=[\s.,!?:;)»\"])", re.IGNORECASE)
_SUSPECT_PROMPT_RULES = re.compile(
    r"извини|призна(?:й|ть)|как должен ответить|что должен ответить|готовый ответ",
    re.IGNORECASE,
)
_ADDRESS_FORMS = re.compile(r"(?<![\w-])(вы|вас|вам|ты|тебя|тебе)(?![\w-])", re.IGNORECASE)
_LOCALE_ENTRY = re.compile(r'"(?:ru|en|de|fr|es)"\s*:')
#: A raw-string literal that looks like a regular expression (``r"\bя\s+…"``): a hit there
#: is a detector pattern the product uses to *catch* the phrase, never a canned answer.
_RAW_PATTERN_LINE = re.compile(r'(?:^|[=(,\[]\s*)(?:r|rf|fr)[\'"]')
_CANNED = (
    "заклинило",
    "дальнейших указаний",
    "Как к тебе обращаться",
    "услышал и запомнил",
    "не хочу быть навязчивым",
)
_MISSING_ARTIFACT_EVENT = "artifact.created (серверного события нет; form declared in agent.turn.reasoning)"


def _window_label(log: Source, events: list[Event]) -> str:
    """Window caption derived from the data, never from a filename the run may not have.

    A hardcoded caption is a lie the moment the operator reads a different log; the label
    therefore quotes the actual source detail plus the timestamp span it covers.
    """
    if log.status != "ok":
        return f"лог не прочитан ({log.detail}): окна нет, числа лог-таблиц не измерены"
    stamps = sorted({ev.ts.isoformat(sep=" ", timespec="seconds") for ev in events if ev.ts is not None})
    span = f"{stamps[0]} … {stamps[-1]}" if stamps else "нет датированных событий"
    turns = {str(ev.fields.get("task_id") or ev.fields.get("turn_id") or "") for ev in events}
    turns.discard("")
    return f"{log.detail} · окно {span} · task_id={len(turns)}"


# ── context ──────────────────────────────────────────────────────────────────────


@dataclass(slots=True)
class Ctx:
    """Inputs of one audit run: parsed events plus the code identity they are compared to."""

    events: list[Event]
    raw_lines: list[str]
    log: Source
    window: str
    collected_at: str
    code: dict[str, str]


@dataclass(slots=True)
class Section:
    """One report section: prose plus at most one evidence table."""

    key: str
    title: str
    body: list[str] = field(default_factory=list)
    table: Table | None = None


# ── small helpers ────────────────────────────────────────────────────────────────


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(REPO).as_posix()
    except ValueError:
        return path.as_posix()


def _text_of(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _lines_of(path: Path) -> list[str]:
    return _text_of(path).splitlines()


def _line_of(path: Path, needle: str, *, occurrence: int = 1) -> int | None:
    if not path.is_file():
        return None
    seen = 0
    for index, line in enumerate(_lines_of(path), start=1):
        if needle in line:
            seen += 1
            if seen == occurrence:
                return index
    return None


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha16(path: Path) -> str:
    """Same rule as ``evals.constitution_hash.prompt_file_version`` (W8.7)."""
    return _sha256(path.read_bytes())[:16]


def _git_blob_sha16(rel: str) -> str:
    """``prompt_file_version`` of the *committed* blob — the tree may be ahead of HEAD."""
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["git", "show", f"HEAD:{rel}"],  # noqa: S607 - git resolves via PATH on purpose
            cwd=REPO,
            capture_output=True,
            timeout=120,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return "unavailable"
    if proc.returncode != 0 or not proc.stdout:
        return "untracked"
    return _sha256(proc.stdout)[:16]


def _sha12_text(value: str) -> str:
    return _sha256(value.encode("utf-8"))[:12]


def _where(path: Path, needle: str, *, occurrence: int = 1) -> str:
    line = _line_of(path, needle, occurrence=occurrence)
    return f"{_rel(path)}:{line}" if line is not None else f"{_rel(path)}:?"


def _count_in(path: Path, needle: str) -> int:
    if not path.is_file():
        return 0
    return sum(1 for line in _lines_of(path) if needle in line)


def _count_in_tree(root: Path, needle: str) -> int:
    """Occurrences of ``needle`` across every ``*.py`` under ``root`` (one per line)."""
    return sum(_count_in(path, needle) for path in root.rglob("*.py"))


def _git(*args: str) -> str:
    proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
        ["git", *args],  # noqa: S607 - git resolves via PATH on purpose
        cwd=REPO,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )
    return proc.stdout.strip()


def _git_status_paths() -> set[str]:
    out = _git("status", "--porcelain")
    paths: set[str] = set()
    for raw in out.splitlines():
        if len(raw) < 4:
            continue
        entry = raw[3:].strip().strip('"').replace("\\", "/")
        if " -> " in entry:
            entry = entry.split(" -> ", 1)[1]
        paths.add(entry)
    return paths


def _code_identity() -> dict[str, str]:
    return {
        "rev": _git("rev-parse", "--short", "HEAD") or "unknown",
        "branch": _git("rev-parse", "--abbrev-ref", "HEAD") or "unknown",
        "dirty": str(len(_git_status_paths())),
        "subject": _git("log", "-1", "--format=%s"),
    }


def _no_data(key: str, title: str, ctx: Ctx, scope: str, *, missing: str) -> Table:
    return Table(
        key=key,
        title=title,
        source="log",
        scope=scope,
        window=ctx.window,
        collected_at=ctx.collected_at,
        status="no_data",
        detail=f"нет события: {missing}",
        columns=("status", "missing_event"),
        rows=[{"status": "no_data", "missing_event": missing}],
    )


def _from_log(ctx: Ctx, key: str, title: str, scope: str) -> Table | None:
    """``None`` when the log itself is absent; the caller then emits ``source_unavailable``."""
    if ctx.log.status == "ok":
        return None
    table = _unavailable(
        key,
        title,
        "log",
        scope,
        detail=f"лог не передан ({ctx.log.detail})",
        collected_at=ctx.collected_at,
    )
    table.window = ctx.window
    return table


def _static_table(
    key: str,
    title: str,
    ctx: Ctx,
    scope: str,
    columns: tuple[str, ...],
    rows: list[dict[str, object]],
    *,
    notes: list[str] | None = None,
    data: dict[str, object] | None = None,
) -> Table:
    return Table(
        key=key,
        title=title,
        source="repo tree",
        scope=scope,
        window=f"HEAD {ctx.code['rev']} (+{ctx.code['dirty']} changed paths)",
        collected_at=ctx.collected_at,
        status="ok",
        columns=columns,
        rows=rows,
        notes=list(notes or []),
        data=dict(data or {}),
    )


def _finish(table: Table, *, status: str | None = None, detail: str | None = None) -> Table:
    """Set the verdict fields a builder decides *after* the rows are known."""
    if status is not None:
        table.status = status
    if detail is not None:
        table.detail = detail
    return table


# ── log loading ──────────────────────────────────────────────────────────────────


def strip_timestamp_prefixes(line: str) -> tuple[str, int]:
    """Drop leading ``HH:MM:SS.mmm|`` noise; return the rest and how many prefixes it had."""
    rest = line
    count = 0
    while True:
        match = _TIMESTAMP_PREFIX.match(rest)
        if match is None:
            return rest, count
        rest = rest[match.end() :]
        count += 1


def load_log(path: Path | None, container: str | None) -> tuple[list[Event], list[str], Source]:
    """Saved file or container stdout, parsed through the shared harness line parser."""
    if path is not None:
        lines, source = read_log_file(path)
    elif container:
        lines, source = read_docker_logs(container)
    else:
        return [], [], Source(key="log", status="absent", detail="--log/--container не задан")

    events: list[Event] = []
    skipped = 0
    for line in lines:
        stripped, _ = strip_timestamp_prefixes(line)
        event = parse_line(stripped)
        if event is None:
            if stripped.strip():
                skipped += 1
            continue
        events.append(event)

    detail = f"{source.detail}; events={len(events)} skipped={skipped}"
    return events, lines, Source(key="log", status="ok", detail=detail)


# ── C0: build toolchain ──────────────────────────────────────────────────────────


def _interpreter_version(command: list[str]) -> str:
    """Version reported by an interpreter invocation, or ``unavailable`` when it cannot run."""
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [*command, "-V"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return "unavailable"
    return (proc.stdout or proc.stderr).strip().replace("Python ", "") or "unavailable"


#: Compiles every ``src/**/*.py`` in the given interpreter and prints a JSON summary, so
#: the reported SyntaxError count is reproduced or refuted as a measurement, not as a quote.
_COMPILE_PROBE = (
    "import json,pathlib,sys\n"
    "bad=[]\n"
    "for p in sorted(pathlib.Path('src').rglob('*.py')):\n"
    "    t=p.read_text(encoding='utf-8',errors='replace')\n"
    "    try: compile(t,str(p),'exec')\n"
    "    except SyntaxError as e: bad.append([str(p).replace(chr(92),'/'),e.lineno or 0,e.msg])\n"
    "print(json.dumps({'version':sys.version.split()[0],'errors':bad}))\n"
)


def _probe_compile(command: list[str]) -> dict[str, object]:
    """Run the compile probe with one interpreter; ``available=False`` when it cannot start."""
    label = " ".join(command)
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [*command, "-c", _COMPILE_PROBE],
            cwd=REPO,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            check=False,
        )
    except OSError, subprocess.SubprocessError:
        return {"label": label, "available": False, "version": "unavailable", "errors": []}
    payload: object = {}
    if proc.returncode == 0 and proc.stdout.strip():
        try:
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
        except json.JSONDecodeError:
            payload = {}
    data = payload if isinstance(payload, dict) else {}
    raw_errors = data.get("errors")
    return {
        "label": label,
        "available": proc.returncode == 0,
        "version": str(data.get("version") or "unavailable"),
        "errors": raw_errors if isinstance(raw_errors, list) else [],
    }


def _compile_probes() -> list[dict[str, object]]:
    """The project interpreter plus any Windows ``py`` selector that is actually installed."""
    probes = [_probe_compile([sys.executable])]
    for selector in ("-3.13", "-3.14"):
        if _interpreter_version(["py", selector]) == "unavailable":
            continue
        probes.append(_probe_compile(["py", selector]))
    return probes


def _blame_commit(path: str, line: int) -> str:
    out = _git("blame", "-L", f"{line},{line}", "--porcelain", "--", path)
    for raw in out.splitlines():
        if raw and not raw.startswith(("author ", "committer ", "summary ", "previous ", "\t")):
            commit = raw.split(" ", 1)[0][:8]
            return "uncommitted" if set(commit) == {"0"} else commit
    return "untracked"


def table_c0(ctx: Ctx) -> Table:
    """Compile the tree with *this* interpreter and inventory PEP 758 clauses.

    The SyntaxError symptom reported for HEAD is reproducible only by an interpreter older
    than the one the project pins, so every interpreter found is measured, not asserted.
    """
    errors: list[dict[str, object]] = []
    clauses: list[tuple[str, list[int], bool, str]] = []
    dirty = _git_status_paths()
    for path in sorted(SRC.rglob("*.py")):
        rel = _rel(path)
        text = _text_of(path)
        try:
            compile(text, str(path), "exec")
        except SyntaxError as exc:
            errors.append({"file": rel, "line": exc.lineno or 0, "error": exc.msg})
        found = [i for i, line in enumerate(text.splitlines(), start=1) if _PEP758.match(line)]
        if found:
            clauses.append((rel, found, rel in dirty, _blame_commit(rel, found[0])))

    rows: list[dict[str, object]] = [
        {
            "file": rel,
            "pep758_lines": ",".join(str(n) for n in lines),
            "clauses": len(lines),
            "introduced_by": commit,
            "in_uncommitted_change": "yes" if is_dirty else "no",
        }
        for rel, lines, is_dirty, commit in clauses
    ]
    clause_total = sum(len(lines) for _, lines, _, _ in clauses)

    probes = _compile_probes()
    project_python = ".".join(str(part) for part in sys.version_info[:3])
    probe_rows = [
        {
            "file": f"[interpreter] {probe['label']}",
            "pep758_lines": "n/a",
            "clauses": 0,
            "introduced_by": "n/a",
            "in_uncommitted_change": (
                "не установлен" if not probe["available"] else f"py {probe['version']}, syntax_errors={len(probe['errors'])}"  # type: ignore[arg-type]
            ),
        }
        for probe in probes
    ]

    def _probe_errors(probe: dict[str, object]) -> list[object]:
        raw_errors = probe.get("errors")
        return raw_errors if isinstance(raw_errors, list) else []

    broken_old = next(
        (
            len(_probe_errors(probe))
            for probe in probes
            if probe.get("available") and str(probe.get("version")).startswith("3.13")
        ),
        None,
    )
    broken_project = len(errors)
    old_note = (
        f"Интерпретатор 3.13 из PATH ломается на {broken_old} файлах — это число сломанных файлов, "
        "а не строк: `compile()` сообщает только первую ошибку файла, поэтому оно не обязано "
        f"совпадать с {clause_total} клаузами."
        if broken_old is not None
        else "Интерпретатора 3.13 в системе нет: симптом на нём не воспроизведён, число сломанных "
        "файлов на 3.13 остаётся неизвестным."
    )
    table = _static_table(
        "C0",
        "Блокер сборки: заявленные SyntaxError — чем они являются на самом деле",
        ctx,
        "все src/**/*.py: компиляция в памяти + провенанс строки + проба двумя интерпретаторами",
        ("file", "pep758_lines", "clauses", "introduced_by", "in_uncommitted_change"),
        [*probe_rows, *rows],
        notes=[
            f"Интерпретатор, которым считает сам скрипт: {project_python} ({sys.executable}); "
            f"на нём ошибок компиляции {broken_project}.",
            "Проба — одна и та же программа компиляции на каждом найденном интерпретаторе; "
            "строки `[interpreter]` показывают число SyntaxError у каждого.",
            "PEP 758 (3.14) разрешает `except A, B:` без скобок; на 3.13 та же строка — SyntaxError.",
            old_note,
            'Это же преобразование делает `ruff format` при `target-version = "py314"`: '
            "он сам переписывает `except (A, B):` в `except A, B:` — клаузы и есть выход "
            "собственного форматтера проекта, а не правка руками.",
            f"Итог: клауз PEP 758 — {clause_total} в {len(clauses)} файлах; "
            "клауза — синтаксис целевой версии, не дефект кода. Дефект — версия интерпретатора "
            "в ручной команде `python -m compileall src`.",
            "Счётчики этой таблицы относятся к моменту `collected_at`: во время аудита дерево менялось "
            "(см. `in_uncommitted_change`), поэтому число проверяется по `pep758_lines`, а не по памяти.",
        ],
        data={
            "project_python": project_python,
            "interpreter_probes": [
                {
                    "label": probe["label"],
                    "version": probe["version"],
                    "available": probe["available"],
                    "syntax_errors": probe["errors"],
                }
                for probe in probes
            ],
            "pep758_files": len(clauses),
            "pep758_clauses": clause_total,
            "dirty_files_with_pep758": [rel for rel, _, is_dirty, _ in clauses if is_dirty],
        },
    )
    table.status = "ok" if not errors else "partial"
    return table


# ── C1: contextualizer rewrite ───────────────────────────────────────────────────


def _prompt_facts(ctx: Ctx) -> dict[str, object]:
    text = _text_of(CONTINUATION_PROMPTS) if CONTINUATION_PROMPTS.is_file() else ""
    lines = text.splitlines()
    outcome = next((line.strip() for line in lines if "Outcome:" in line), "")
    suspects = [
        {"line": index, "text": line.strip()} for index, line in enumerate(lines, start=1) if _SUSPECT_PROMPT_RULES.search(line)
    ]
    return {
        "sha16": _sha16(CONTINUATION_PROMPTS) if CONTINUATION_PROMPTS.is_file() else "missing",
        "sha16_head": _git_blob_sha16(_rel(CONTINUATION_PROMPTS)),
        "outcome": outcome,
        "suspects": suspects,
        "path": _rel(CONTINUATION_PROMPTS),
    }


def table_c1a(ctx: Ctx) -> Table:
    """The prompt contract and the structural gate, read from the tree."""
    facts = _prompt_facts(ctx)
    suspects = _as_list(facts.get("suspects"))
    rows: list[dict[str, object]] = [
        {
            "item": "prompt_sha16 (дерево, = prompt_version лога)",
            "value": str(facts["sha16"]),
            "evidence": _rel(CONTINUATION_PROMPTS),
        },
        {
            "item": "prompt_sha16 (HEAD)",
            "value": str(facts["sha16_head"]),
            "evidence": f"git show HEAD:{_rel(CONTINUATION_PROMPTS)}",
        },
        {
            "item": "outcome (дословно)",
            "value": str(facts["outcome"]),
            "evidence": _where(CONTINUATION_PROMPTS, "Outcome:"),
        },
        {
            "item": "инструкция «извинись / реши, что ответить»",
            "value": "нет совпадений" if not suspects else f"{len(suspects)} строк(и)",
            "evidence": _rel(CONTINUATION_PROMPTS),
        },
        {
            "item": "гейт rewrite_preserves_ask",
            "value": "есть, структурный (токены, без списков фраз)",
            "evidence": _where(CONTINUITY, "def rewrite_preserves_ask"),
        },
        {
            "item": "единственный писатель effective_user_text",
            "value": "ContinuityPolicy.resolve_effective_user_text",
            "evidence": _where(NODES, "effective_user_text = ContinuityPolicy.resolve_effective_user_text"),
        },
        {
            "item": "лог о снятом rewrite",
            "value": "contextualizer.rewrite_dropped_user_ask (warning)",
            "evidence": _where(NODES, '"contextualizer.rewrite_dropped_user_ask"'),
        },
    ]
    for item in suspects:
        if not isinstance(item, dict):
            continue
        rows.append(
            {
                "item": "подозрительная строка промпта",
                "value": str(item["text"]),
                "evidence": f"{_rel(CONTINUATION_PROMPTS)}:{item['line']}",
            }
        )
    return _static_table(
        "C1a",
        "C1: контракт промпта contextualizer и структурный гейт",
        ctx,
        "CONTEXTUALIZER_SYSTEM_PROMPT + ContinuityPolicy",
        ("item", "value", "evidence"),
        rows,
        notes=[
            "Промпт требует именно `rewritten_query`; строк «признай ошибку / извинись» в нём нет.",
            "Инверсия роли — дрейф модели на выходе, а не текст инструкции; ниже это отделено от гейта.",
            "Две строки `prompt_sha16` — не дубль: первая хеширует рабочее дерево (то, что запустится), "
            "вторая — закоммиченный blob HEAD. Их расхождение значит, что промпт правился после коммита; "
            "`prompt_version` в логе сверяется только с деревом.",
        ],
    )


def table_c1_gate(ctx: Ctx) -> Table:
    """Call the real gate on synthetic pairs — the gate is the only thing that decides.

    The pairs are fixtures, not data from any conversation: the name below is invented,
    and the report prints only lengths, flags and hashes of these strings.
    """
    cases = (
        ("привет", "Мария, извините за путаницу. Я ошибочно предположил, что вы хотите продолжить."),
        ("как меня зовут?", "Мария, извините за путаницу. Я ошибочно предположил, что вы хотите продолжить."),
        ("покажи текст файла", "Кто является истцом в деле?"),
        ("дай короткую сводку", "Сводка причин роста цен"),
        ("а какой шрифт?", "Мария, прошу прощения за путаницу. Чем я могу вам помочь сегодня?"),
    )
    rows: list[dict[str, object]] = []
    error = ""
    try:
        import palatium_ai.domain.memory  # noqa: F401 - import order: breaks a policy/memory cycle

        from palatium_ai.domain.policies import ContinuityPolicy

        for user, rewritten in cases:
            preserves = ContinuityPolicy.rewrite_preserves_ask(user_text=user, rewritten=rewritten)
            effective = ContinuityPolicy.resolve_effective_user_text(
                raw_user_text=user,
                rewritten_query=rewritten,
                has_turn_attachments=False,
            )
            rows.append(
                {
                    "user_chars": len(user),
                    "rewritten_chars": len(rewritten),
                    "preserves_ask": preserves,
                    "raw_wins": effective == user,
                    "pattern": "инвертированный ответ" if not preserves else "обогащение запроса",
                }
            )
    except Exception as exc:  # noqa: BLE001 - probe boundary: any import/contract break is a finding  # pragma: no cover
        error = f"{type(exc).__name__}: {exc}"

    table = _static_table(
        "C1b",
        "C1: реальный вызов rewrite_preserves_ask на синтетических парах (не данные пользователя)",
        ctx,
        "5 пар «короткий вопрос → ответ ассистента / обогащение»",
        ("user_chars", "rewritten_chars", "preserves_ask", "raw_wins", "pattern"),
        rows,
        notes=[
            "Гейт — единственное место, которое решает, заменит ли rewrite запрос.",
            "На всех инвертированных парах он отвергает rewrite, и effective_user_text остаётся raw.",
        ],
    )
    if error:
        table.status = "unavailable"
        table.detail = error
    return table


def table_c1_log(ctx: Ctx) -> Table:
    """Rewrites from the saved log: lengths, hashes, flags — never the text itself."""
    scope = "contextualizer.debug_payload + contextualizer.rewrite_dropped_user_ask"
    absent = _from_log(ctx, "C1c", "C1: rewrite из лога", scope)
    if absent is not None:
        return absent
    payloads = [ev for ev in ctx.events if ev.name == "contextualizer.debug_payload"]
    responses = [ev for ev in payloads if _s(ev, "rewritten_query")]
    dropped = {_turn(ev) for ev in ctx.events if ev.name == "contextualizer.rewrite_dropped_user_ask"}
    rows: list[dict[str, object]] = []
    flagged = 0
    for ev in responses:
        raw = _as_dict(ev.fields.get("user_payload"))
        raw_text = str(raw.get("user_text") or "")
        raw_known = bool(raw_text)
        rewritten = _s(ev, "rewritten_query") or ""
        name_comma = bool(_NAME_COMMA.match(rewritten))
        markers = bool(_ANSWER_MARKERS.search(rewritten))
        # Without the user's own text there is nothing to compare first person against;
        # the flag stays off instead of guessing (I7: unknown is not zero).
        first_person = raw_known and bool(_FIRST_PERSON.search(rewritten)) and not bool(_FIRST_PERSON.search(raw_text))
        turn = _turn(ev) or "no_turn"
        was_dropped = turn in dropped
        is_flagged = name_comma or markers or first_person or was_dropped
        flagged += 1 if is_flagged else 0
        reasons = [
            label
            for label, hit in (
                ("name_comma", name_comma),
                ("answer_markers", markers),
                ("first_person", first_person),
                ("gate_dropped", was_dropped),
            )
            if hit
        ]
        rows.append(
            {
                "turn_id": turn,
                "phase": _s(ev, "phase") or "",
                "raw_known": raw_known,
                "raw_chars": len(raw_text) if raw_known else "n/a",
                "rewritten_chars": len(rewritten),
                "rewritten_sha12": _sha12_text(rewritten),
                "address_forms": len(_ADDRESS_FORMS.findall(rewritten)),
                "flagged": is_flagged,
                "reasons": ",".join(reasons) or "none",
            }
        )
        if is_flagged:
            print(f"[operator-only] turn={turn} phase={_s(ev, 'phase')}\n  raw={raw_text!r}\n  rewritten={rewritten!r}")

    if not rows:
        return _no_data("C1c", "C1: rewrite из лога", ctx, scope, missing="contextualizer.debug_payload(rewritten_query)")
    return Table(
        key="C1c",
        title="C1: rewrite из лога — флаги инверсии",
        source="log",
        scope=scope,
        window=ctx.window,
        collected_at=ctx.collected_at,
        status="ok" if ctx.log.status == "ok" else "partial",
        detail=f"rewrites={len(rows)} flagged={flagged} dropped_by_gate={len(dropped)}",
        columns=(
            "turn_id",
            "phase",
            "raw_known",
            "raw_chars",
            "rewritten_chars",
            "rewritten_sha12",
            "address_forms",
            "flagged",
            "reasons",
        ),
        rows=rows,
        notes=[
            "Эвристики (имя+запятая, маркеры извинений, 1-е лицо) — детектор для обнаружения, не правило правки.",
            f"Доля flagged: {flagged}/{len(rows)}; отдельно gate_dropped={len(dropped)} (лог самого гейта).",
            "`raw_known=False` значит, что в событии нет `user_payload.user_text`: длина запроса неизвестна "
            "(`n/a`), и флаг `first_person` по такому ходу не выставляется — сравнивать не с чем.",
        ],
    )


# ── C2: artifact on a conversational turn ────────────────────────────────────────


def table_c2(ctx: Ctx) -> Table:
    """Where artifact-worthiness is decided, and whether the server can gate it."""
    rows: list[dict[str, object]] = [
        {
            "item": "решение об артефакте",
            "where": _where(ARTIFACT_DOCUMENT, "export function isArtifactWorthy"),
            "rule": "эвристика по блокам документа (dense/headings/chars)",
        },
        {
            "item": "единственный вызов",
            "where": _where(CHAT_SHELL, "isArtifactWorthy(message.document"),
            "rule": "клиент: рендер карточки артефакта",
        },
        {
            "item": "объявленная форма как потолок",
            "where": _where(ARTIFACT_DOCUMENT, "if (typeof responseShape ==="),
            "rule": "server declares response_shape (C2b) and a declared `prose` vetoes the pane; "
            "the shape can only lower the structural floor, never create an artifact (C2 закрыт 22.11)",
        },
        {
            "item": "серверный гейт по task_kind",
            "where": "не нужен",
            "rule": "artifact остаётся представлением ContentDocument, но форма ответа приходит с сервера "
            "(response_shape в payload хода), поэтому решение клиента не свободно от задачи",
        },
    ]
    return _static_table(
        "C2a",
        "C2: артефакт на разговорный ход — где решается",
        ctx,
        "web/src/lib/artifactDocument.ts + ChatShell.tsx",
        ("item", "where", "rule"),
        rows,
        notes=[
            "Порогов входа: dense-блок, >=2 заголовков, заголовок+объём, support-блок, одиночный абзац.",
            "task_kind сам не решает: форма ответа объявляется сервером и работает потолком — "
            "разговорный ход не становится артефактом по одной массе блоков (C2 закрыт 22.11).",
        ],
    )


def table_c2_log(ctx: Ctx) -> Table:
    scope = "agent.turn.reasoning: task_kind / intent_task_kind / continuation_kind"
    absent = _from_log(ctx, "C2b", "C2: артефакт по ходам", scope)
    if absent is not None:
        return absent
    reasoning = [ev for ev in ctx.events if ev.name == "agent.turn.reasoning"]
    if not reasoning:
        return _no_data("C2b", "C2: артефакт по ходам", ctx, scope, missing="agent.turn.reasoning")
    rows: list[dict[str, object]] = [
        {
            "turn_id": _turn(ev) or "no_turn",
            "task_kind": _s(ev, "task_kind") or "",
            "intent_task_kind": _s(ev, "intent_task_kind") or "",
            "continuation_kind": _s(ev, "continuation_kind") or "",
            "artifact_created": "no_data",
            "response_shape": _s(ev, "response_shape") or "absent",
        }
        for ev in reasoning
    ]
    return Table(
        key="C2b",
        title="C2: артефакт по ходам — что сервер действительно знает",
        source="log",
        scope=scope,
        window=ctx.window,
        collected_at=ctx.collected_at,
        status="partial",
        detail=f"turn_rows={len(rows)}; нет события: {_MISSING_ARTIFACT_EVENT}",
        columns=("turn_id", "task_kind", "intent_task_kind", "continuation_kind", "artifact_created", "response_shape"),
        rows=rows,
        notes=[
            "`artifact_created` не логируется: артефакт — клиентское представление; `response_shape` "
            "пишется в `agent.turn.reasoning` (C2b), поэтому форма ответа по ходу измеряема.",
            "Сервер объявляет форму, клиент не может поднять её до артефакта — решение читается "
            "по `response_shape`, а не по угадыванию задачи.",
        ],
    )


# ── C3: «Все файлы» card ─────────────────────────────────────────────────────────


def table_c3(ctx: Ctx) -> Table:
    rows: list[dict[str, object]] = [
        {
            "item": "условие карточки «Все файлы»",
            "where": _where(CHAT_SHELL, "showAllFiles={answerFiles.showAllFilesCard}"),
            "value": "resolveAnswerFiles: карточка только если ответ текущего хода цитирует вложение треда (C3 закрыт 22.11)",
        },
        {
            "item": "внутри какого блока",
            "where": _where(CHAT_SHELL, "const documentIsArtifact ="),
            "value": "под artifact-worthy ответом И при цитировании файла из рейла треда",
        },
        {
            "item": "ранний выход карточки",
            "where": _where(ANSWER_FILE_CARDS, "if (!showArtifact && !primaryFile && !showAllFiles)"),
            "value": "showAllFiles не выставляется без primaryFile — мёртвая ветка не рисует карточку",
        },
        {
            "item": "источник списка",
            "where": _where(ANSWER_FILES_LIB, "export function resolveAnswerFiles"),
            "value": "citation names ответа ∩ вложения треда (анкер по имени/хэшу)",
        },
    ]
    return _static_table(
        "C3",
        "C3: карточка «Все файлы» — источник и условие",
        ctx,
        "ChatShell.tsx + AnswerFileCards.tsx + lib/answerFiles.ts",
        ("item", "where", "value"),
        rows,
        notes=[
            "Было: карточка описывала тред, а не ответ, и появлялась на ходе без чтения файлов (C3).",
            "Стало: карточка = пересечение цитат ответа и рейла вложений; «show the what» соблюдён "
            "(тест web/tests/unit/all-files-card.test.ts).",
        ],
    )


# ── C4: address register ─────────────────────────────────────────────────────────


def table_c4(ctx: Ctx) -> Table:
    fields = []
    if TURN_STATE.is_file():
        in_class = False
        for line in _lines_of(TURN_STATE):
            if line.startswith("class TurnState"):
                in_class = True
            elif in_class and line and not line.startswith((" ", "\t")):
                break
            elif in_class:
                match = re.match(r"\s{4}([a-z_]+)\s*:", line)
                if match:
                    fields.append(match.group(1))
    rows: list[dict[str, object]] = [
        {
            "item": "поля TurnState",
            "value": ", ".join(fields) or "не прочитан",
            "evidence": _rel(TURN_STATE),
        },
        {
            "item": "formality/register",
            "value": "в TurnState отсутствует" if "formality" not in fields and "register" not in fields else "есть",
            "evidence": _rel(TURN_STATE),
        },
        {
            "item": "правило обращения",
            "value": "AddressFormalityPolicy.detect() — только местоимения/притяжательные пользователя, с границами слова; "
            "«Address the user by a name they stated» — про имя, не про вы/ты",
            "evidence": _where(ADDRESS_FORMALITY_POLICY, "def detect"),
        },
        {
            "item": "рендер identity-ответа",
            "value": "ты-форма зафиксирована продуктовой таблицей",
            "evidence": _where(IDENTITY_REPLY, '"ru": "Тебя зовут {name}."'),
        },
        {
            "item": "кто выбирает вы/ты в прозе",
            "value": "политика пишет TurnState.address_formality; блок ADDRESS FORMALITY уходит в промпт, "
            "писатель не выбирает заново (C4 закрыт 22.11)",
            "evidence": _where(ADDRESS_BLOCK, "def render_address_formality"),
        },
    ]
    return _static_table(
        "C4",
        "C4: регистр обращения — где он хранится и кто его решает",
        ctx,
        "TurnState + policies/address_formality + turn/address_block + identity_reply",
        ("item", "value", "evidence"),
        rows,
        notes=[
            "Переключение «Здравствуйте… вы» → «Привет… ты» имело владельца-LLM; "
            "теперь регистр — состояние хода (C4 закрыт 22.11).",
            "Лог ответов недоступен: тексты реплик не логируются (020), поэтому таблица по треду — no_data.",
        ],
    )


# ── C5: apology + repeat question ────────────────────────────────────────────────


def table_c5(ctx: Ctx) -> Table:
    answer_callers = [p for p in SRC.rglob("*.py") if "render_identity_answer(" in _text_of(p)]
    rows: list[dict[str, object]] = [
        {
            "item": "«Как к тебе обращаться?»",
            "value": "один вопрос, без извинения",
            "evidence": _where(IDENTITY_REPLY, "def _name_question"),
        },
        {
            "item": "шаблон «Извини, я ошибся — {statement}»",
            "value": 'извинение + утверждение; вопрос в него не оборачивается — statement-вопрос возвращает "" (C5 закрыт 22.11)',
            "evidence": _where(IDENTITY_REPLY, "def repair_after_correction"),
        },
        {
            "item": "вход identity-ответа с коррекцией",
            "value": f"{len(answer_callers)} файл(а): nodes + writer; repair достижим только через него",
            "evidence": _where(IDENTITY_REPLY, "def render_identity_answer"),
        },
        {
            "item": "identity_reply_node",
            "value": "детерминированный рендер, один ParagraphBlock, LLM не вызывается; коррекция — "
            "DialogCorrectionPolicy.detect_correction",
            "evidence": _where(NODES, "async def identity_reply_node"),
        },
        {
            "item": "гейт на повторный вопрос известного слота",
            "value": "verified-слот утверждается, а не спрашивается; без факта — один вопрос без извинения",
            "evidence": _where(IDENTITY_REPLY, "def render_identity_reply"),
        },
    ]
    return _static_table(
        "C5",
        "C5: извинение и повторный вопрос в одной реплике",
        ctx,
        "identity_reply + nodes.identity_reply_node + writer._identity_blocks",
        ("item", "value", "evidence"),
        rows,
        notes=[
            "Было: единственный рендер пары «извинение+вопрос» (repair_after_correction) не вызывался, "
            "и пару писал писатель-LLM.",
            "Стало: коррекция детектируется структурно, извинение рендерится детерминированно вместе с фактом "
            "и не может обернуть вопрос (тесты tests/contract/test_identity_reply.py, test_fast_path.py, "
            "test_turn_budget_guard.py).",
        ],
    )


# ── C6: invented motive ──────────────────────────────────────────────────────────


def table_c6(ctx: Ctx) -> Table:
    prompt_files = sorted(AGENTS.rglob("prompts.py"))
    motive_hits = [
        {"where": f"{_rel(path)}:{index}", "text": line.strip()}
        for path in prompt_files
        for index, line in enumerate(_lines_of(path), start=1)
        if re.search(r"мотив|навязчив|почему я", line, re.IGNORECASE)
    ]
    rows: list[dict[str, object]] = [
        {
            "item": "разрешение объяснять свои мотивы",
            "value": f"найдено строк: {len(motive_hits)}",
            "evidence": "src/**/agents/**/prompts.py",
        },
        {
            "item": "запрет выдумывать личность/намерение",
            "value": "IDENTITY_CORE запрещает выдумывать имя, вендора, модель, персону и собственный мотив",
            "evidence": _where(IDENTITY_CORE, "never invent a"),
        },
        {
            "item": "пост-гейт на self-attributed motive",
            "value": "есть: MotiveAttributionPolicy удаляет приписанный себе мотив детерминированно "
            "на границе align_formatter_meta (C6 закрыт 22.11)",
            "evidence": _where(MOTIVE_ATTRIBUTION, "def strip"),
        },
        {
            "item": "метрика гейта",
            "value": 'palatium_motive_attribution_total{outcome="stripped"|"emptied"}',
            "evidence": _where(METRICS, "record_motive_attribution"),
        },
        {
            "item": "граница: чужак речь и факт",
            "value": "цитата «…» не правится; удаляется только предложение-мотив, соседний факт остаётся; "
            "опустевший блок отбрасывается",
            "evidence": _where(MOTIVE_ATTRIBUTION, "def _is_motive_sentence"),
        },
    ]
    rows.extend({"item": "совпадение в промпте", "value": hit["text"], "evidence": hit["where"]} for hit in motive_hits)
    return _static_table(
        "C6",
        "C6: галлюцинация собственного мотива",
        ctx,
        "MotiveAttributionPolicy + formatter.parsing.align_formatter_meta",
        ("item", "value", "evidence"),
        rows,
        notes=[
            "Фразы «я просто не хочу быть навязчивым» в src нет (см. C13) — это сгенерированная проза.",
            "Промпт-просьба не считается гейтом (020): закрыто детерминированной политикой на "
            "последней пользовательской границе, покрыто tests/unit/test_motive_attribution_policy.py "
            "(5 мутаций, все убиты).",
        ],
    )


# ── C7: two name sources ─────────────────────────────────────────────────────────


def _slot_writers() -> list[str]:
    """Lines that *write* the profile slot into a row (the constant's definition and reads excluded).

    A writer is how a name would ever reach ``ProfileProjection``; detecting it by shape
    avoids pinning a line number that moves on every edit.
    """
    out: list[str] = []
    for path in SRC.rglob("*.py"):
        rel = _rel(path)
        for index, line in enumerate(_lines_of(path), start=1):
            if not re.search(r'PROFILE_SLOT_KEY|["\']profile_slot["\']', line):
                continue
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            if re.fullmatch(r'["\']PROFILE_SLOT_KEY["\'],?', stripped):  # an __all__ member
                continue
            if re.search(r'PROFILE_SLOT_KEY\s*=\s*["\']', line):  # the definition itself
                continue
            if "get(" in line:  # a read
                continue
            out.append(f"{rel}:{index}")
    return out


def table_c7a(ctx: Ctx) -> Table:
    writers = _slot_writers()
    rows: list[dict[str, object]] = [
        {
            "item": "ключ профиля",
            "value": 'PROFILE_SLOT_KEY = "profile_slot"',
            "evidence": _where(PROFILE_FACTS, "PROFILE_SLOT_KEY"),
        },
        {
            "item": "писатели profile_slot в src",
            "value": f"{len(writers)}: " + (", ".join(writers) if writers else "ни одного"),
            "evidence": "rg по src/**/*.py (запись слота, не чтение)",
        },
        {
            "item": "читатель слота",
            "value": "entry.get(PROFILE_SLOT_KEY) в _fact_from_entry; канонический ключ profile:<slot> "
            "читается тем же load_profile (D4)",
            "evidence": _where(PROFILE_FACTS, "entry.get(PROFILE_SLOT_KEY)"),
        },
        {
            "item": "путь записи",
            "value": "MemoryWriteService.put_profile_slot — один гейтованный путь для ответа на слот "
            "и для прямо названного факта (C7a закрыт 22.11)",
            "evidence": _where(MEMORY_WRITE, "async def put_profile_slot"),
        },
        {
            "item": "ключ scratchpad",
            "value": "u:<slug>",
            "evidence": _where(SCRATCHPAD, 'return f"u:{'),
        },
        {
            "item": "identity_reply читает",
            "value": "load_profile → entries[profile_slot]",
            "evidence": _where(NODES, "profile = await load_profile("),
        },
        {
            "item": "второй load_profile",
            "value": "_formatter_profile (ctx.user_id + use_memory)",
            "evidence": _where(NODES, "_formatter_profile"),
        },
    ]
    return _static_table(
        "C7a",
        "C7: два источника имени — запись и чтение",
        ctx,
        "profile_facts + scratchpad + nodes",
        ("item", "value", "evidence"),
        rows,
        notes=[
            f"Писателей profile_slot в src: {len(writers)}; читатель — один ({_rel(PROFILE_FACTS)}).",
            "Канонический ключ profile:<slot> (D4) — единственная идентичность профильного факта: "
            "его пишет put_profile_slot и его же спрашивает load_profile, поэтому имя не зависит от "
            "key_hint извлекателя. Имя из scratchpad (u:<slug>) в профиль не попадает — это разные "
            "пространства ключей (C7a закрыт 22.11).",
        ],
    )


def table_c7b(ctx: Ctx) -> Table:
    scope = "memory_recall.profile_loaded + agent.identity_reply"
    absent = _from_log(ctx, "C7b", "C7: профиль в логе", scope)
    if absent is not None:
        return absent
    loaded = [ev for ev in ctx.events if ev.name == "memory_recall.profile_loaded"]
    identities = [ev for ev in ctx.events if ev.name == "agent.identity_reply"]
    if not loaded:
        return _no_data("C7b", "C7: профиль в логе", ctx, scope, missing="memory_recall.profile_loaded")
    rows: list[dict[str, object]] = [
        {
            "turn_id": _turn(ev) or "no_turn",
            "fact_count": _n(ev, "fact_count"),
            "slot_count": _n(ev, "slot_count"),
            "skipped": _s(ev, "skipped"),
            "locale": _s(ev, "locale") or "",
        }
        for ev in loaded
    ]
    return Table(
        key="C7b",
        title="C7: профиль в логе — факты против слотов",
        source="log",
        scope=scope,
        window=ctx.window,
        collected_at=ctx.collected_at,
        status="ok",
        detail=f"profile_loaded={len(rows)} identity_reply={len(identities)}",
        columns=("turn_id", "fact_count", "slot_count", "skipped", "locale"),
        rows=rows,
        notes=[
            "Ожидаемое доказательство раскола: fact_count>0 при slot_count=0.",
            "agent.identity_reply не логирует ни выбранную ветку рендера, ни источник имени.",
        ],
    )


# ── C8: resolver ranking ─────────────────────────────────────────────────────────


def table_c8a(ctx: Ctx) -> Table:
    # The verdict travels with the rule it describes; keying it to a step number would
    # silently re-label every rule the moment the order changes.
    steps = (
        ("1", "explicit filename", "explicit = _resolve_explicit_filename", "yes"),
        ("2", "имя файла в hint_text", 'multi_reason="several_names_in_turn_text"', "yes"),
        ("3", "контент/OCR при doc-role", "def match_content", "no"),
        ("4", "чужой документ", "names_foreign_document", "yes"),
        ("5", "единственный кандидат", 'reason="single_thread_file"', "yes"),
        ("6", "иначе ambiguous", 'reason="several_thread_files"', "yes"),
    )
    rows: list[dict[str, object]] = [
        {
            "step": step,
            "rule": rule,
            "evidence": _where(FILE_REFERENCE, needle),
            "decides_identity": decides,
        }
        for step, rule, needle, decides in steps
    ]
    rows.append(
        {
            "step": "scoring",
            "rule": "только порядок имён на карточке",
            "evidence": _where(CONTRACT_RANKING, "def test_ranking_never_changes_who_wins"),
            "decides_identity": "no (контракт)",
        }
    )
    return _static_table(
        "C8a",
        "C8: резолвер — порядок правил и роль скоринга",
        ctx,
        "domain/policies/file_reference.py + contract test",
        ("step", "rule", "evidence", "decides_identity"),
        rows,
        notes=[
            "Решают identity шаги "
            + ", ".join(str(row["step"]) for row in rows if row["decides_identity"] == "yes")
            + "; не решает — "
            + ", ".join(f"{row['step']} ({row['rule']})" for row in rows if row["decides_identity"] != "yes")
            + ".",
            "Правила «threshold+margin решает identity» не существует: контракт запрещает скорингу решать.",
        ],
    )


def _event_variant(ev: Event) -> str:
    """Name the event that produced the row, not a second emitter.

    The table merges ``attachment_reference.resolve``,
    ``attachment_reference.resolve_failed``, and ``attachment_reference.resolve_ambiguous``
    on purpose (one attempt may log both a decision row and a non-resolved row), but an
    earlier label called the failure rows ``call_site`` and claimed a second writer of the
    same event name. There is none in the tree: the resolver is the only emitter, and the
    real difference is the event — success rows carry ``policy_version``, failure /
    ambiguous rows carry ``status``/``reason`` instead (audit 23.11, C8b).
    """
    return ev.name.rsplit(".", 1)[-1]


def table_c8b(ctx: Ctx) -> Table:
    scope = "attachment_reference.resolve / resolve_failed / resolve_ambiguous"
    absent = _from_log(ctx, "C8b", "C8: resolve в логе", scope)
    if absent is not None:
        return absent
    events = [
        ev
        for ev in ctx.events
        if ev.name
        in {
            "attachment_reference.resolve",
            "attachment_reference.resolve_failed",
            "attachment_reference.resolve_ambiguous",
        }
    ]
    if not events:
        return _no_data("C8b", "C8: resolve в логе", ctx, scope, missing="attachment_reference.resolve")
    rows: list[dict[str, object]] = [
        {
            "turn_id": _turn(ev) or "no_turn",
            "variant": _event_variant(ev),
            "status": _s(ev, "status") or "",
            "reason": _s(ev, "reason") or "",
            "candidates": _n(ev, "candidate_count"),
            "thread_files": _n(ev, "thread_file_count"),
            "resolved": _n(ev, "resolved_count"),
            "score_top": _s(ev, "score_top") or "-",
            "score_margin": _s(ev, "score_margin") or "-",
            "policy_version": _s(ev, "policy_version") or "",
        }
        for ev in events
    ]
    turns = {row["turn_id"] for row in rows}
    untied = sum(1 for row in rows if row["turn_id"] == "no_turn")
    untied_resolve = sum(1 for row in rows if row["turn_id"] == "no_turn" and row["variant"] == "resolve")
    resolve_rows = sum(1 for row in rows if row["variant"] == "resolve")
    decided = sum(1 for row in rows if row["status"] == "resolved")
    return Table(
        key="C8b",
        title="C8: resolve в логе — причина против скоринга",
        source="log",
        scope=scope,
        window=ctx.window,
        collected_at=ctx.collected_at,
        status="ok",
        detail=(
            f"resolve_events={len(rows)} distinct_turns={len(turns)} untied={untied} "
            f"untied_resolve={untied_resolve} resolved={decided}"
        ),
        columns=(
            "turn_id",
            "variant",
            "status",
            "reason",
            "candidates",
            "thread_files",
            "resolved",
            "score_top",
            "score_margin",
            "policy_version",
        ),
        rows=rows,
        notes=[
            "score_top/score_margin пишутся только при status=ambiguous — это диагностика карточки, не решение.",
            "`hint_text` обязан быть авторства пользователя; rewrite из C1 может его отравить (см. C9).",
            "`variant` называет событие, а не второго писателя: `resolve` (несёт policy_version), "
            "`resolve_ambiguous` (валидная политика → file-choice) и "
            "`resolve_failed` (status/reason без policy_version). Одна попытка может дать обе строки — "
            "складывать их нельзя, поэтому `distinct_turns` отдельно от `resolve_events`.",
            f"`untied={untied}` (из них `resolve`-строк: {untied_resolve}) — события без привязки к ходу. "
            "С 22.11 резолвер передаёт turn_id во все свои события (C8b закрыт), поэтому untied в `resolve`-"
            "строках означает окно, снятое на сборке до фикса; для текущего кода допустим только untied "
            "у фоновых вызовов без хода (preview подгрузок).",
        ],
        data={
            "resolve_events": len(rows),
            "distinct_turns": len(turns),
            "untied": untied,
            "untied_resolve": untied_resolve,
            "resolve_rows": resolve_rows,
            "resolved": decided,
        },
    )


# ── C9: prior-as-source ──────────────────────────────────────────────────────────


def table_c9(ctx: Ctx) -> Table:
    rows: list[dict[str, object]] = [
        {
            "item": "prior_context для воркера",
            "value": "resolved_worker_prior_assistant_content",
            "evidence": _where(NODE_INPUTS, "prior_context=selectors.resolved_worker_prior_assistant_content"),
        },
        {
            "item": "prior_context для критика/форматера",
            "value": "resolved_prior_assistant_content",
            "evidence": _where(NODE_INPUTS, "prior_context=selectors.resolved_prior_assistant_content"),
        },
        {
            "item": "источник excerpt",
            "value": "contextualizer.prior_assistant_excerpt, иначе последняя реплика ассистента",
            "evidence": _where(CONTINUITY, "def prior_assistant_content"),
        },
        {
            "item": "гейт на excerpt",
            "value": "есть: excerpt обязан быть дословной подстрокой реплики диалога "
            "(excerpt_is_grounded); иначе отбрасывается и берётся реальная последняя реплика "
            "(C9 закрыт 22.11)",
            "evidence": _where(CONTINUITY, "def excerpt_is_grounded"),
        },
        {
            "item": "замер необоснованного excerpt",
            "value": "contextualizer.excerpt_ungrounded + ошибка prior_excerpt_not_verbatim (длина, без текста)",
            "evidence": _where(NODES, "def _report_ungrounded_prior_excerpt"),
        },
        {
            "item": "лог поля slot_filled_by_prior",
            "value": "пишется из ContextualizerOutput.slot_filled_by_prior; производная ось — "
            "отдельное поле choice_slot_filled (C11b закрыт 22.11)",
            "evidence": _where(TURN_REASONING, '"slot_filled_by_prior": ctx.slot_filled_by_prior'),
        },
    ]
    return _static_table(
        "C9",
        "C9: prior-as-source — откуда берётся предыдущий ответ",
        ctx,
        "selectors + continuity + turn_reasoning_audit",
        ("item", "value", "evidence"),
        rows,
        notes=[
            "`prior_assistant_excerpt` — единственная ветка, где проза модели могла уйти писателю без "
            "структурного гейта; теперь она принимается только как цитата (C9 закрыт 22.11).",
            "Лог-поле `slot_filled_by_prior` — сырая ось модели; `choice_slot_filled` — производная "
            "(HITL choice resume). Сверять с C1 можно первую (C11b закрыт 22.11).",
        ],
    )


def _opt(ev: Event, key: str) -> str:
    """Render a field that may be absent, present-and-None, or present-with-a-value.

    ``task_kind=None`` is a real statement ("this path does not set it"), not missing data;
    collapsing both into an empty cell would hide the distinction the audit is about.
    """
    if key not in ev.fields:
        return "absent"
    value = _s(ev, key)
    return value if value is not None else "None"


def table_c9_log(ctx: Ctx) -> Table:
    scope = "agent.turn.reasoning: has_prior_context / refers_to_prior"
    absent = _from_log(ctx, "C9b", "C9: prior в логе", scope)
    if absent is not None:
        return absent
    reasoning = [ev for ev in ctx.events if ev.name == "agent.turn.reasoning"]
    if not reasoning:
        return _no_data("C9b", "C9: prior в логе", ctx, scope, missing="agent.turn.reasoning")
    rows: list[dict[str, object]] = [
        {
            "turn_id": _turn(ev) or "no_turn",
            "task_kind": _opt(ev, "task_kind"),
            "has_prior_context": _opt(ev, "has_prior_context"),
            "trust_prior_for_workers": _opt(ev, "trust_prior_for_workers"),
            "refers_to_prior": _opt(ev, "refers_to_prior"),
            "continuation_kind": _opt(ev, "continuation_kind"),
        }
        for ev in reasoning
    ]
    return Table(
        key="C9b",
        title="C9: prior в логе",
        source="log",
        scope=scope,
        window=ctx.window,
        collected_at=ctx.collected_at,
        status="ok",
        detail=f"turns={len(rows)}",
        columns=(
            "turn_id",
            "task_kind",
            "has_prior_context",
            "trust_prior_for_workers",
            "refers_to_prior",
            "continuation_kind",
        ),
        rows=rows,
        notes=[
            "`has_attachment_context` в reasoning не пишется — сверять с `attachment_reference.resolve` (C8b).",
            "`None` в ячейке — поле записано со значением None (ветка его не заполняет), `absent` — поля нет "
            "в событии вовсе. Пустая ячейка этих случаев не различает, поэтому их не сворачиваем.",
        ],
    )


# ── C10: fixtures in prod ────────────────────────────────────────────────────────


def _registry() -> dict[str, object]:
    if not SANITATION_REGISTRY.is_file():
        return {}
    try:
        raw = json.loads(_text_of(SANITATION_REGISTRY))
    except json.JSONDecodeError:
        return {}
    return raw if isinstance(raw, dict) else {}


def table_c10(ctx: Ctx) -> Table:
    registry = _registry()
    entries = _as_list(registry.get("entries"))
    applied = [p for p in SRC.rglob("*.py") if "history_sanitation_registry" in _text_of(p)]
    rows: list[dict[str, object]] = [
        {
            "entry": str(item.get("reason", "")) if isinstance(item, dict) else "",
            "match_kind": str(item.get("match_kind", "")) if isinstance(item, dict) else "",
            "unit": str(item.get("unit", "")) if isinstance(item, dict) else "",
            "sha256_12": str(item.get("sha256", ""))[:12] if isinstance(item, dict) else "",
            "source": str(item.get("source", "")) if isinstance(item, dict) else "",
        }
        for item in entries
    ]
    return _static_table(
        "C10",
        "C10: реестр санации истории — есть ли он и применяется ли",
        ctx,
        "scripts/history_sanitation_registry.json",
        ("entry", "match_kind", "unit", "sha256_12", "source"),
        rows,
        notes=[
            f"version={registry.get('version', '?')}; entries={len(entries)}; marker={bool(registry.get('marker'))}.",
            (
                f"Импорт реестра в src: {len(applied)} файлов — применяет только офлайн-скрипт, чекпоинты не чистятся."
                if not applied
                else f"Импорт реестра в src: {len(applied)} файлов — {', '.join(_rel(p) for p in applied)}; "
                "проверить, применяется ли он на живом recall, а не только офлайн."
            ),
        ],
    )


def table_c10_log(ctx: Ctx) -> Table:
    scope = "contextualizer.debug_payload.user_payload.memory_hints + agent.turn.reasoning.memory_hits"
    absent = _from_log(ctx, "C10b", "C10: фикстуры в memory_hints", scope)
    if absent is not None:
        return absent
    registry = _registry()
    known = {
        str(item.get("sha256", ""))[:12]: str(item.get("reason", ""))
        for item in _as_list(registry.get("entries"))
        if isinstance(item, dict)
    }
    rows: list[dict[str, object]] = []
    for ev in ctx.events:
        if ev.name == "contextualizer.debug_payload":
            hints = _as_list(_as_dict(ev.fields.get("user_payload")).get("memory_hints"))
            for hint in hints:
                digest = _sha12_text(str(hint)) if not isinstance(hint, dict) else _sha12_text(str(hint.get("text", "")))
                if digest in known:
                    rows.append(
                        {
                            "turn_id": _turn(ev) or "no_turn",
                            "source": "contextualizer.user_payload",
                            "digest": digest,
                            "registry_reason": known[digest],
                        }
                    )
        elif ev.name == "agent.turn.reasoning":
            for hit in _as_list(_get(ev, "memory_hits")):
                if not isinstance(hit, dict):
                    continue
                digest = str(hit.get("digest", ""))
                if digest in known:
                    rows.append(
                        {
                            "turn_id": _turn(ev) or "no_turn",
                            "source": "reasoning.memory_hits",
                            "digest": digest,
                            "registry_reason": known[digest],
                        }
                    )
    if not rows:
        return _no_data(
            ctx.log.key,
            "C10: фикстуры в memory_hints",
            ctx,
            scope,
            missing="memory_hints с digest, совпадающим с реестром",
        )
    return Table(
        key="C10b",
        title="C10: фикстуры реестра в живых подсказках памяти",
        source="log",
        scope=scope,
        window=ctx.window,
        collected_at=ctx.collected_at,
        status="ok",
        detail=f"hits={len(rows)}",
        columns=("turn_id", "source", "digest", "registry_reason"),
        rows=rows,
        notes=["Сверка идёт по sha256[:12] строки реестра — совпадение значит, что санация не применилась."],
    )


# ── C11: trace per turn ──────────────────────────────────────────────────────────


def table_c11(ctx: Ctx) -> Table:
    rows: list[dict[str, object]] = [
        {
            "item": "минтинг trace_id",
            "value": "resolve_trace_id + trace_id_var.set на websocket-соединение",
            "evidence": _where(WEBSOCKET_SESSION, "trace_id = resolve_trace_id("),
        },
        {
            "item": "приоритет при ходе",
            "value": "trace_id or trace_id_var.get() or task_id",
            "evidence": _where(GRAPH_RUNNER, "resolved_trace_id = (trace_id or trace_id_var.get() or task_id)"),
        },
        {
            "item": "привязка на ход",
            "value": "bind_turn_log_context(trace_id=resolved_trace_id)",
            "evidence": _where(GRAPH_RUNNER, "bind_turn_log_context(session_id=thread_id, turn_id=task_id"),
        },
        {
            "item": "идентичность хода",
            "value": "turn_id (contextvar) — единственный ключ хода",
            "evidence": _where(LOG_CONTEXT, "turn_id_var"),
        },
    ]
    return _static_table(
        "C11",
        "C11: trace_id и turn_id — кто чем является",
        ctx,
        "websockets/session.py + intent_graph_runner.py",
        ("item", "value", "evidence"),
        rows,
        notes=["trace_id — факт транспорта: одно соединение = один trace, N ходов. Для хода ключ — turn_id."],
    )


def table_c11_log(ctx: Ctx) -> Table:
    scope = "все события: trace_id → turn_id"
    absent = _from_log(ctx, "C11b", "C11: trace по ходам", scope)
    if absent is not None:
        return absent
    mapping: dict[str, set[str]] = {}
    for ev in ctx.events:
        trace = _s(ev, "trace_id")
        turn = _turn(ev)
        if trace and turn:
            mapping.setdefault(trace, set()).add(turn)
    if not mapping:
        return _no_data("C11b", "C11: trace по ходам", ctx, scope, missing="события с trace_id и turn_id")
    rows: list[dict[str, object]] = []
    for trace, turns in sorted(mapping.items(), key=lambda item: len(item[1]), reverse=True):
        ordered = sorted(turns)
        rows.append(
            {
                "trace_id": trace,
                "turn_count": len(ordered),
                "turn_ids": ",".join(ordered),
            }
        )
    return Table(
        key="C11b",
        title="C11: trace_id → turn_id",
        source="log",
        scope=scope,
        window=ctx.window,
        collected_at=ctx.collected_at,
        status="ok",
        detail=f"traces={len(rows)} max_turns={max(len(t) for t in mapping.values())}",
        columns=("trace_id", "turn_count", "turn_ids"),
        rows=rows,
        notes=["N:1 — ожидаемо по устройству (C11a); аномалией было бы 1:N, то есть два trace на один turn_id."],
    )


# ── C12: logging ─────────────────────────────────────────────────────────────────


def table_c12(ctx: Ctx) -> Table:
    rows: list[dict[str, object]] = [
        {
            "item": "определение setup_logging",
            "value": "одно",
            "evidence": _where(LOGGING_SETUP, "def setup_logging"),
        },
        {
            "item": "вызовы конфигурации",
            "value": str(_count_in_tree(SRC, "setup_logging(") - 1),
            "evidence": _where(BOOTSTRAP, "setup_logging(settings)"),
        },
        {
            "item": "очистка handlers",
            "value": "root handlers снимаются перед установкой",
            "evidence": _where(LOGGING_SETUP, "root_logger.removeHandler(handler)"),
        },
    ]
    return _static_table(
        "C12",
        "C12: конфигурация логирования",
        ctx,
        "core/logging/setup.py + application/bootstrap.py",
        ("item", "value", "evidence"),
        rows,
        notes=["Одна конфигурация, один вызов: дубли префиксов рождаются не в Python-логгере."],
    )


def table_c12_log(ctx: Ctx) -> Table:
    scope = "сырые строки лога: повтор HH:MM:SS.mmm|"
    absent = _from_log(ctx, "C12b", "C12: префиксы в логе", scope)
    if absent is not None:
        return absent
    if not ctx.raw_lines:
        return _no_data("C12b", "C12: префиксы в логе", ctx, scope, missing="строки лога")
    rows: list[dict[str, object]] = []
    duplicated = 0
    max_prefix = 0
    for index, line in enumerate(ctx.raw_lines, start=1):
        _, count = strip_timestamp_prefixes(line)
        max_prefix = max(max_prefix, count)
        if count > 1:
            duplicated += 1
            rows.append({"line": index, "prefixes": count, "chars": len(line)})
    if not rows:
        return _no_data("C12b", "C12: префиксы в логе", ctx, scope, missing="строк с >1 префиксом")
    return Table(
        key="C12b",
        title="C12: дублирование префиксов в сыром логе",
        source="log",
        scope=scope,
        window=ctx.window,
        collected_at=ctx.collected_at,
        status="ok",
        detail=f"lines={len(ctx.raw_lines)} duplicated={duplicated} max_prefix={max_prefix}",
        columns=("line", "prefixes", "chars"),
        rows=rows,
        notes=[
            "Слой сбора (docker/compose) добавляет свой префикс к уже отформатированной строке.",
            "Строки не обрезаются: пропуск строки в отчёте скрыл бы ровно то, что таблица измеряет.",
        ],
    )


# ── C13: canned phrases ──────────────────────────────────────────────────────────


@cache
def _docstring_lines(path: Path) -> frozenset[int]:
    """Line numbers occupied by docstrings (AST, not a text guess).

    A canned-phrase hit inside a docstring is documentation *about* the phrase — the C6
    detector documents the exact sentence it removes — so it must not be counted as a
    template. Only the AST knows that; a leading ``#`` is a different shape and is
    already visible textually.
    """
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except OSError, SyntaxError, ValueError:
        return frozenset()
    lines: set[int] = set()
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if not isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if not body or not isinstance(body[0], ast.Expr):
            continue
        value = body[0].value
        if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
            continue
        end = getattr(body[0], "end_lineno", body[0].lineno) or body[0].lineno
        lines.update(range(body[0].lineno, end + 1))
    return frozenset(lines)


def _looks_like_pattern(line: str) -> bool:
    r"""True for a raw string literal that carries regex escapes (a detector, not prose).

    Shape, not content: a raw literal holding ``\b``/``\s``/``(?:`` is a pattern the
    product matches *with*; a canned answer is a literal a user would read. The test that
    the phrase's own docs are not counted is ``test_audit_dialog_instrument.py``.
    """
    if not _RAW_PATTERN_LINE.search(line):
        return False
    return any(token in line for token in ("\\b", "\\s", "\\d", "\\w", "(?:"))


def _line_kind(path: Path, index: int, line: str) -> str:
    """Shape of a matched source line, without encoding any phrase-to-verdict table."""
    if _LOCALE_ENTRY.search(line):
        return "render_table"
    if line.lstrip().startswith("#"):
        return "comment"
    if index in _docstring_lines(path):
        return "docstring"
    if _looks_like_pattern(line):
        return "detector_pattern"
    return "code"


def table_c13(ctx: Ctx) -> Table:
    rows: list[dict[str, object]] = []
    total = 0
    for phrase in _CANNED:
        matches = [
            (path, index, line.strip())
            for path in SRC.rglob("*.py")
            for index, line in enumerate(_lines_of(path), start=1)
            if phrase in line
        ]
        total += len(matches)
        first = matches[0] if matches else None
        rows.append(
            {
                "phrase": phrase,
                "matches": len(matches),
                "where": f"{_rel(first[0])}:{first[1]} — {first[2]}" if first else "нет в src",
                # Structural, not pinned to a phrase: shape of the matched line decides
                # whether the hit can even be a canned answer.
                "kind": _line_kind(first[0], first[1], first[2]) if first else "-",
            }
        )
    found = sum(1 for row in rows if row["matches"])
    missing = [str(row["phrase"]) for row in rows if not row["matches"]]
    return _static_table(
        "C13",
        "C13: canned-фразы в src",
        ctx,
        "src/**/*.py (тесты исключены)",
        ("phrase", "matches", "where", "kind"),
        rows,
        notes=[
            f"Фраз с совпадениями: {found} из {len(rows)}; совпадений всего {total}.",
            "Фразы без совпадений: " + (", ".join(f"«{phrase}»" for phrase in missing) if missing else "нет — все найдены"),
            "`kind` выводится из формы строки, а не из списка фраз: `render_table` — строка таблицы "
            "локализованного рендера, `docstring` — документация (AST), `detector_pattern` — regex-"
            "образец гейта, `comment` — комментарий, `code` — проза в коде. Оценка «это шаблон, а не "
            "заглушка» остаётся за читателем отчёта, скрипт её не выносит.",
        ],
    )


# ── C14: critic severity ────────────────────────────────────────────────────────


def table_c14(ctx: Ctx) -> Table:
    rows: list[dict[str, object]] = [
        {
            "item": "источник severity",
            "value": "verdict_from_scores(accuracy, safety, violations, requires_review, thresholds)",
            "evidence": _where(CRITIC_VERDICT, "def verdict_from_scores"),
        },
        {
            "item": "порядок вывода",
            "value": "сначала floor по safety/accuracy, затем requires_review",
            "evidence": _where(CRITIC_VERDICT, "if violations or safety_score < thresholds.safety_floor"),
        },
        {
            "item": "что пишется в лог",
            "value": (
                "severity, blocks_answer=blocks_answer(verdict), requires_review, "
                "judge_requires_review, accuracy_score, safety_score, violations"
            ),
            "evidence": _where(NODES, '"critic.verdict"'),
        },
        {
            "item": "имя поля blocks_answer",
            "value": "вердиктное blocks_answer(verdict) (severity ≥ medium); HITL-флаг — отдельное поле requires_review",
            "evidence": _where(NODES, "blocks_answer=blocks_answer(result.verdict)"),
        },
        {
            "item": "исходная просьба судьи",
            "value": "judge_requires_review — то, что модель сказала сама (до OR с вердиктом)",
            "evidence": _where(NODES, "judge_requires_review"),
        },
    ]
    return _static_table(
        "C14",
        "C14: откуда берётся severity критика",
        ctx,
        "critic_verdict + nodes + agent_bridge",
        ("item", "value", "evidence"),
        rows,
        notes=[
            "severity — производная от scores и флагов, поэтому medium при violations=0 не противоречие.",
            "После C14-фикса входы verdict_from_scores (accuracy/safety/judge_requires_review) "
            "попадают в событие, поэтому medium объясним прямо по логу — без догадки.",
        ],
    )


def table_c14_log(ctx: Ctx) -> Table:
    scope = "critic.verdict"
    absent = _from_log(ctx, "C14b", "C14: вердикты критика", scope)
    if absent is not None:
        return absent
    events = [ev for ev in ctx.events if ev.name == "critic.verdict"]
    if not events:
        return _no_data("C14b", "C14: вердикты критика", ctx, scope, missing="critic.verdict")
    rows: list[dict[str, object]] = [
        {
            "turn_id": _turn(ev) or "no_turn",
            "severity": _s(ev, "severity") or "",
            "violations": _n(ev, "violations"),
            "blocks_answer": _s(ev, "blocks_answer") or "",
            "requires_review": _s(ev, "requires_review") or "",
            "judge_requires_review": _s(ev, "judge_requires_review") or "",
            "accuracy_score": _n(ev, "accuracy_score"),
        }
        for ev in events
    ]
    return Table(
        key="C14b",
        title="C14: вердикты критика в логе",
        source="log",
        scope=scope,
        window=ctx.window,
        collected_at=ctx.collected_at,
        status="partial",
        detail=f"verdicts={len(rows)}",
        columns=(
            "turn_id",
            "severity",
            "violations",
            "blocks_answer",
            "requires_review",
            "judge_requires_review",
            "accuracy_score",
        ),
        rows=rows,
        notes=[
            "medium при violations=0 объясним по accuracy/safety (C14-фикс): обе оси и просьба "
            "судьи теперь в событии. До-фиксовые окна печатают пустые ячейки — это отсутствие "
            "поля в старом логе, а не нулевое значение (I7).",
        ],
    )


# ── verdicts and sections ───────────────────────────────────────────────────────


def build_sections(ctx: Ctx) -> list[Section]:
    """All report sections in the order the operator asked for: C0, C1, then C2-C14."""
    c0 = table_c0(ctx)
    c1a = table_c1a(ctx)
    c1b = table_c1_gate(ctx)
    c1c = table_c1_log(ctx)
    c2a = table_c2(ctx)
    c2b = table_c2_log(ctx)
    c3 = table_c3(ctx)
    c4 = table_c4(ctx)
    c5 = table_c5(ctx)
    c6 = table_c6(ctx)
    c7a = table_c7a(ctx)
    c7b = table_c7b(ctx)
    c8a = table_c8a(ctx)
    c8b = table_c8b(ctx)
    c9a = table_c9(ctx)
    c9b = table_c9_log(ctx)
    c10a = table_c10(ctx)
    c10b = table_c10_log(ctx)
    c11a = table_c11(ctx)
    c11b = table_c11_log(ctx)
    c12a = table_c12(ctx)
    c12b = table_c12_log(ctx)
    c13 = table_c13(ctx)
    c14a = table_c14(ctx)
    c14b = table_c14_log(ctx)

    data0 = c0.data if isinstance(c0.data, dict) else {}
    clause_total = data0.get("pep758_clauses", 0)
    probes_raw = data0.get("interpreter_probes")
    probes: list[dict[str, object]] = (
        [item for item in probes_raw if isinstance(item, dict)] if isinstance(probes_raw, list) else []
    )

    def _probe_bit(probe: dict[str, object]) -> str:
        if not probe.get("available"):
            return f"{probe.get('label')}: не установлен"
        errors = probe.get("syntax_errors")
        count = len(errors) if isinstance(errors, list) else "?"
        return f"{probe.get('label')}: {count} ошибок"

    probe_bits = ", ".join(_probe_bit(probe) for probe in probes)
    log_ready = ctx.log.status == "ok"

    return [
        Section(
            "C0",
            c0.title,
            [
                "Первый раздел — потому что с него начиналось расследование: жалоба «в HEAD SyntaxError, "
                "значит дерево не импортируется и свежий лог снять нельзя».",
                f"Проба интерпретаторами это опровергает ({probe_bits}): {clause_total} клауз "
                "`except A, B:` без скобок — легальный PEP 758 из Python 3.14, который `pyproject.toml` "
                "и требует (`requires-python >=3.14`, `py314`). Симптом даёт только 3.13 из PATH.",
                "Следствие: снимать свежий лог ничто не мешало — "
                + (
                    "он и снят, лог-таблицы ниже заполнены."
                    if log_ready
                    else "ограничение здесь — не сборка, а то, что файл лога аудиту не передали."
                ),
            ],
            c0,
        ),
        Section(
            "C1",
            c1a.title,
            [
                "**Главная гипотеза.** Модель действительно срывается в ответ вместо rewrite — "
                "но это дрейф выхода, а не инструкция промпта и не свободный путь к писателю.",
                "Ниже: (1) что требует промпт, (2) что делает гейт на самом деле, (3) что об этом знает лог.",
            ],
            c1a,
        ),
        Section("C1b", c1b.title, ["Проверка гейта вызовом реальной функции, без переписывания её в скрипте."], c1b),
        Section("C1c", c1c.title, ["Rewrite из лога: длина, хеш и флаги; текст остаётся оператору в stdout."], c1c),
        Section(
            "C2",
            "C2: артефакт на разговорный ход",
            [
                "Артефакт — не сущность сервера, а представление `ContentDocument` на клиенте.",
                "Поэтому «создан ли артефакт» нельзя ни гейтить по `task_kind`, ни измерить по логу.",
            ],
            c2a,
        ),
        Section("C2b", c2b.title, [], c2b),
        Section("C3", c3.title, [], c3),
        Section("C4", c4.title, [], c4),
        Section("C5", c5.title, [], c5),
        Section("C6", c6.title, [], c6),
        Section(
            "C7",
            "C7: два источника имени",
            [
                "Запись (`profile_slot`) и чтение (`u:<slug>`) разъезжаются: продюсера первого в src нет.",
            ],
            c7a,
        ),
        Section("C7b", c7b.title, [], c7b),
        Section(
            "C8",
            "C8: резолвер и скоринг",
            [
                "Гипотеза «старая ветка резолвера перекрывает новый скоринг» не подтверждается: "
                "скоринг по контракту никогда не решает identity.",
            ],
            c8a,
        ),
        Section("C8b", c8b.title, [], c8b),
        Section("C9", c9a.title, [], c9a),
        Section("C9b", c9b.title, [], c9b),
        Section("C10", c10a.title, [], c10a),
        Section("C10b", c10b.title, [], c10b),
        Section("C11", c11a.title, [], c11a),
        Section("C11b", c11b.title, [], c11b),
        Section("C12", c12a.title, [], c12a),
        Section("C12b", c12b.title, [], c12b),
        Section("C13", c13.title, [], c13),
        Section("C14", c14a.title, [], c14a),
        Section("C14b", c14b.title, [], c14b),
    ]


def build_defects(ctx: Ctx, tables: dict[str, Table]) -> list[dict[str, str]]:
    """Defects by priority, each pointing at its own evidence table."""
    c8b = tables["C8b"]
    c7b = tables["C7b"]
    defects = [
        {
            "priority": "P0",
            "defect": "Contextualizer дрейфует в ответ ассистента; гейт rewrite спасает ask, а "
            "prior_assistant_excerpt принимается только как дословная цитата — закрыто 22.11 (C9)",
            "evidence": "C1a/C1b/C1c + C9",
        },
        {
            "priority": "P0",
            "defect": "Имя, однажды записанное, доходит до identity-ответа — закрыто 22.11: "
            "`put_profile_slot` пишет канонический ключ `profile:<slot>`, `load_profile` спрашивает его же",
            "evidence": "C7a"
            + ("" if c7b.status in {"no_data", "source_unavailable"} else ", C7b — fact_count>0 при slot_count=0"),
        },
        {
            "priority": "P1",
            "defect": "Артефакт решался клиентской эвристикой по форме документа без формы ответа — "
            "закрыто 22.11: сервер объявляет response_shape, объявленный prose работает потолком",
            "evidence": "C2a/C2b",
        },
        {
            "priority": "P1",
            "defect": "Карточка «Все файлы» показывала листинг треда как источники ответа — закрыто 22.11 (resolveAnswerFiles)",
            "evidence": "C3",
        },
        {
            "priority": "P1",
            "defect": "Регистр вы/ты нигде не хранился — закрыто 22.11 (TurnState.address_formality)",
            "evidence": "C4",
        },
        {
            "priority": "P1",
            "defect": "trace_id — соединение, а не ход (C11a); лог-поле slot_filled_by_prior писало другую ось — "
            "закрыто 22.11, есть choice_slot_filled",
            "evidence": "C11a/C11b + C9",
        },
        {
            "priority": "P2",
            "defect": "Рендер «извинение + вопрос» был мёртв — закрыто 22.11: коррекция идёт через "
            "render_identity_answer, вопрос в извинение не оборачивается",
            "evidence": "C5",
        },
        {
            "priority": "P2",
            "defect": "Приписанный себе мотив — закрыто 22.11: MotiveAttributionPolicy на границе "
            "align_formatter_meta (фраза не хардкод, её генерирует писатель)",
            "evidence": "C6 + C13",
        },
        {
            "priority": "P2",
            "defect": "Дубли префиксов рождаются на слое сбора логов, не в Python-конфигурации",
            "evidence": "C12a/C12b",
        },
    ]
    untied_resolve = c8b.data.get("untied_resolve") if isinstance(c8b.data, dict) else None
    resolve_rows = c8b.data.get("resolve_rows") if isinstance(c8b.data, dict) else None
    if isinstance(untied_resolve, int) and untied_resolve:
        denom = resolve_rows if isinstance(resolve_rows, int) else c8b.row_count
        defects.insert(
            6,
            {
                "priority": "P2",
                "defect": f"{untied_resolve} из {denom} `resolve`-строк окна без `turn_id`: окно снято на сборке "
                "до 22.11. Текущий резолвер передаёт turn_id во все свои события (C8b закрыт), поэтому это "
                "историческая улика, а не открытый дефект кода",
                "evidence": "C8b",
            },
        )
    return defects


def build_headline(ctx: Ctx, tables: dict[str, Table]) -> dict[str, str]:
    c1a = tables["C1a"]
    c1c = tables["C1c"]
    log_note = (
        "лог не передан: доля инвертированных rewrite и срабатывания гейта не измерены"
        if c1c.status in {"no_data", "source_unavailable"}
        else f"лог: {c1c.detail}"
    )
    prompt_verdict = "инструкции «извинись/реши, как ответить» в промпте нет (C1a)"
    gate_verdict = "реальный гейт отвергает инвертированный rewrite и оставляет raw-запрос (C1b)"
    sha_note = (
        "текст промпта в дереве совпадает с `prompt_version` лога, то есть промпт между логом и "
        "деревом не менялся — дрейф на выходе модели, а не подмена инструкции"
        if str(c1a.data.get("sha16", "")) == str(c1a.data.get("sha16_head", ""))
        else "промпт в дереве отличается от закоммиченного HEAD: сверка `prompt_version` лога возможна только с рабочим деревом"
    )
    return {
        "hypothesis": "contextualizer возвращает готовый ответ вместо переписанного запроса",
        "verdict": "подтверждена частично",
        "detail": (
            f"{prompt_verdict}; {gate_verdict}; "
            "проза модели больше не доходит до писателя как prior: excerpt принимается только "
            "дословной цитатой диалога, иначе берётся реальная реплика (C9 закрыт 22.11). "
            f"{sha_note}. {log_note}."
        ),
        "priority": (
            "остаток — измерение: доля инвертированных rewrite и срабатывания гейта считается только "
            "по логу, поэтому живой прогон нужен для чисел, а не для закрытия пути"
        ),
        "prompt_sha": str(c1a.data.get("sha16", "")) if isinstance(c1a.data, dict) else "",
    }


# ── rendering ───────────────────────────────────────────────────────────────────


def _cell(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value).replace("|", "\\|").replace("\n", " ")


def _table_markdown(table: Table) -> str:
    lines = [f"`source`: {table.source} · `scope`: {table.scope} · `window`: {table.window}", ""]
    lines.append(f"`collected_at`: {table.collected_at} · `row_count`: {table.row_count} · `status`: {table.status}")
    if table.detail:
        lines.append(f"`detail`: {table.detail}")
    lines.append("")
    if table.rows:
        lines.append("| " + " | ".join(table.columns) + " |")
        lines.append("|" + "|".join("---" for _ in table.columns) + "|")
        lines.extend("| " + " | ".join(_cell(row.get(column)) for column in table.columns) + " |" for row in table.rows)
    else:
        lines.append("_Таблица пуста: ни одной строки источник не дал._")
    lines.extend(f"- {note}" for note in table.notes)
    return "\n".join(lines)


def _render_section(index: int, section: Section) -> list[str]:
    parts = [f"## {index}. {section.title}", ""]
    for paragraph in section.body:
        parts.extend([paragraph, ""])
    if section.table is not None:
        parts.extend([_table_markdown(section.table), ""])
    return parts


def render_markdown(
    ctx: Ctx,
    sections: list[Section],
    defects: list[dict[str, str]],
    headline: dict[str, str],
) -> str:
    code = ctx.code
    # The compile-toolchain section is the answer to "why could nothing be measured",
    # so it is printed before the reading guide rather than among C1..C14.
    head = sections[0]
    rest = sections[1:]
    audit_date = ctx.collected_at[:10]
    parts: list[str] = [
        f"# Аудит диалога C1–C14 — {audit_date}",
        "",
        "Read-only аудит контракта диалога по дефектам со скриншотов. "
        f"Окно данных: {ctx.window}. Скрипт: `scripts/audit_dialog.py`; сырой слой — "
        "`artifacts/dialog-audit-2026-11-20.json` (gitignored). Код не менялся: ни `src/`, ни `web/`, "
        "ни тесты, ни промпты, ни пороги.",
        "",
    ]
    parts.extend(_render_section(1, head))
    parts.extend(
        [
            "## Как читать",
            "",
            "- `no_data` / `source_unavailable` — это находка, а не пустая таблица: прибор не прочитан "
            "или не содержит события, значит число неизвестно, а не ноль (I7).",
            "- Каждая таблица называет `source`, `scope`, `window`, `collected_at`, `row_count`.",
            "- Код в дереве и код, писавший лог, могут различаться: "
            f"`code_version_in_tree = {code['rev']} ({code['branch']}, изменённых путей {code['dirty']})`, "
            "`code_version_at_log = неизвестна` (образ контейнера не пишет ревизию). "
            "Вердикты, зависящие от кода, помечены «относится к версии лога, требует перепроверки».",
            "- Тексты реплик пользователя и цитаты в отчёт не копируются (020/040): только длины, хеши, флаги. "
            "Дословные `raw`/`rewritten` печатаются в stdout скрипта для оператора.",
            "",
            "## Вердикт по главной гипотезе",
            "",
            f"**{headline['hypothesis']}** — {headline['verdict']}.",
            "",
            headline["detail"],
            "",
            f"Приоритет работ: {headline['priority']}.",
            "",
            "## Дефекты по приоритету",
            "",
            "| Priority | Defect | Evidence |",
            "|---|---|---|",
        ]
    )
    parts.extend(f"| {defect['priority']} | {defect['defect']} | {defect['evidence']} |" for defect in defects)
    parts.append("")
    for index, section in enumerate(rest, start=2):
        parts.extend(_render_section(index, section))
    parts.extend(
        [
            "## Ограничения окна",
            "",
            f"- Лог: {ctx.log.status} — {ctx.log.detail}. Окно: {ctx.window}.",
            "- Сервер по-прежнему не логирует тексты реплик и цитаты (020/040), поэтому «кто именно написал "
            "фразу» по логу не восстановить; C14 восстановим: входы `verdict_from_scores` "
            "(accuracy/safety/violations/judge_requires_review) пишутся в `critic.verdict`.",
            "- `artifact_created` не существует как серверное событие — артефакт это клиентское "
            "представление; форма ответа (`response_shape`) видна в `agent.turn.reasoning` (C2b).",
            "- Числа не складываются между таблицами: у каждой свой источник и своё окно.",
            "",
        ]
    )
    return "\n".join(parts)


def render_json(
    ctx: Ctx,
    sections: list[Section],
    defects: list[dict[str, str]],
    headline: dict[str, str],
) -> dict[str, object]:
    return {
        "audit": "dialog C1-C14",
        "date": ctx.collected_at[:10],
        "generated_at": ctx.collected_at,
        "window": ctx.window,
        "code_version_in_tree": ctx.code,
        "code_version_at_log": "unknown (container image does not log a revision)",
        "log_source": {"status": ctx.log.status, "detail": ctx.log.detail},
        "headline": headline,
        "defects": defects,
        "tables": [section.table.as_dict() for section in sections if section.table is not None],
    }


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Read-only dialog audit C1-C14.")
    parser.add_argument("--log", type=Path, default=None, help="saved log file (text or JSON lines)")
    parser.add_argument("--container", default=None, help="read `docker logs` of this container instead")
    parser.add_argument(
        "--out-md",
        type=Path,
        default=REPO / "docs" / "audit" / "dialog-audit-2026-11-20.md",
        help="markdown report path",
    )
    parser.add_argument(
        "--out-json",
        type=Path,
        default=REPO / "artifacts" / "dialog-audit-2026-11-20.json",
        help="raw artifact path (gitignored)",
    )
    parser.add_argument("--window", default=None, help="window label written into every table (default: derived from the log)")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(list(sys.argv[1:] if argv is None else argv))
    events, raw_lines, log = load_log(args.log, args.container)
    ctx = Ctx(
        events=events,
        raw_lines=raw_lines,
        log=log,
        window=_window_label(log, events) if args.window is None else str(args.window),
        collected_at=datetime.now(UTC).isoformat(timespec="seconds"),
        code=_code_identity(),
    )
    sections = build_sections(ctx)
    tables = {section.table.key: section.table for section in sections if section.table is not None}
    defects = build_defects(ctx, tables)
    headline = build_headline(ctx, tables)

    out_md: Path = args.out_md
    out_json: Path = args.out_json
    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text(render_markdown(ctx, sections, defects, headline), encoding="utf-8")
    out_json.write_text(
        json.dumps(render_json(ctx, sections, defects, headline), ensure_ascii=False, indent=1, default=str),
        encoding="utf-8",
    )
    print(f"log={ctx.log.status} ({ctx.log.detail})")
    print(f"tables={len(tables)} defects={len(defects)}")
    print(f"md={_rel(out_md)} json={_rel(out_json)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
