#!/usr/bin/env python3
"""Turn bundle — один ход как JSON-файл, который читается без БД (SPEC-006 §5).

Зачем файл, а не таблица. Диагностика «почему ответ был отказом» не должна требовать
поднятого Postgres + Langfuse: бандл собирается один раз там, где есть данные, и дальше
открывается в любом редакторе. Это тот же принцип, что у ``scripts/find_trace.py``, но
find_trace ищет ход, а бандл его *сохраняет*.

Режимы::

    # офлайн, из снапшота (детерминированно; так работает PR-тест)
    uv run python scripts/turn_bundle.py <turn_id> --snapshot tests/fixtures/turn_bundle/refusal.json

    # живой ход из Postgres-checkpointer + MCP-audit (нужен DATABASE_URL)
    uv run python scripts/turn_bundle.py <turn_id> -o artifacts/bundles/<turn_id>.json

Чего бандл **не** делает:

* не восстанавливает ``hop_*``/``token_by_agent``/``cost_usd_total`` «по чекпоинту»: их пишет
  лог ``agent.turn.hops``, а реконструкция после хода запрещена (040: «никогда потом»).
  В живом режиме секция ``observability`` честно помечается недоступной, а не заполняется
  нулями; в снапшоте она приходит вместе с лог-полями;
* не выдумывает отсутствующие секции: у каждой есть ``available`` и ``reason``, поэтому
  «Resolution ещё не пишется в state» видно как факт, а не как пустой объект;
* не пишет тело вложений: ``attachment_context.blocks[].fenced_text`` — это файл
  пользователя, в бандл идут только метаданные и длина. Секреты в репликах и ответе
  заменяются ``redact_text`` (артефакт пересылают в баг-репортах); цитаты evidence не
  редактируются — иначе I3-кейс перестаёт воспроизводиться, поэтому бандл локальный.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final

from pydantic import BaseModel

from palatium_ai.core.security.secret_scanner import redact_text
from palatium_ai.domain.agents.critic import CriticTaskResult
from palatium_ai.domain.agents.formatter import FormatterTaskResult
from palatium_ai.domain.agents.researcher import ResearcherTaskResult
from palatium_ai.domain.attachments.context import AttachmentTurnContext
from palatium_ai.domain.memory.turns import (
    ATTACHMENT_IDS_PAYLOAD_KEY,
    ATTACHMENT_NAMES_PAYLOAD_KEY,
    DialogTurnWindow,
)
from palatium_ai.domain.policies.continuity import EffectiveRoutingIntent
from palatium_ai.domain.turn.state import TurnState

SCHEMA_VERSION: Final[int] = 1
DEFAULT_OUTPUT_DIR: Final[Path] = Path("artifacts") / "bundles"

#: Границы артефакта: бандл — диагностика одного хода, а не архив переписки (065 budget).
_MAX_MESSAGE_CHARS: Final[int] = 4_000
_MAX_ANSWER_CHARS: Final[int] = 4_000
_MAX_CLAIM_CHARS: Final[int] = 500
_MAX_QUOTE_CHARS: Final[int] = 500
_MAX_MESSAGES: Final[int] = 200
_MAX_ATTACHMENTS: Final[int] = 50
_MAX_TOOL_CALLS: Final[int] = 50
_LIVE_CHECKPOINT_SCAN: Final[int] = 3_000

#: Поля лога ``agent.turn.hops``, которые бандл имеет право переносить. Whitelist, а не
#: «что прислали»: 040 запрещает протаскивать в артефакт неучтённые поля.
_OBSERVABILITY_KEYS: Final[frozenset[str]] = frozenset(
    {
        "hop_ms",
        "hop_total_ms",
        "hop_count",
        "hop_agent_ms",
        "hop_io_ms",
        "hop_io_ms_by_kind",
        "hop_budget_ms",
        "hop_budget_exceeded",
        "hop_wall_over_budget",
        "hop_slowest_node",
        "hop_slowest_ms",
        "token_prompt_total",
        "token_completion_total",
        "token_total",
        "token_by_agent",
        "llm_calls",
        "cost_usd_total",
    }
)


class BundleError(RuntimeError):
    """Бандл собрать нельзя, и причина называемая (ход не найден, канал не читается)."""


# ── чистое ядро ─────────────────────────────────────────────────────────────────────


def build_bundle(
    state: Mapping[str, object],
    *,
    turn: Mapping[str, object] | None = None,
    observability: Mapping[str, object] | None = None,
    tool_calls: Sequence[Mapping[str, object]] = (),
    resolution: Mapping[str, object] | None = None,
) -> dict[str, object]:
    """Snapshot одного хода → JSON-совместимый бандл. Никакого I/O."""
    turn_state = _model(TurnState, state.get("turn_state"))
    execution = _model(ResearcherTaskResult, state.get("execution"))
    return {
        "schema_version": SCHEMA_VERSION,
        "header": _header(state, turn=turn, turn_state=turn_state),
        "messages": _messages_section(_model(DialogTurnWindow, state.get("dialog_window"))),
        "turn_state": _turn_state_section(turn_state),
        "resolution": _resolution_section(resolution),
        "attachments": _attachments_section(_model(AttachmentTurnContext, state.get("attachment_context"))),
        "worker": _worker_section(execution),
        "verification": _verification_section(execution),
        "gates": _gates_section(state),
        "answer": _answer_section(_model(FormatterTaskResult, state.get("formatted"))),
        "tool_calls": _tool_calls_section(tool_calls),
        "observability": _observability_section(observability),
        "_absent_channels": _absent_channels(state),
    }


def _model[ModelT: BaseModel](model_type: type[ModelT], raw: object) -> ModelT | None:
    """Channel value → модель. ``None`` остаётся ``None``; иначе ошибка с именем канала.

    Молча вернуть ``None`` на несовпадении схемы значило бы показать в бандле «данных нет»
    там, где данные есть, но другого формата — диагностика соврёт в самую опасную сторону.
    """
    if raw is None or isinstance(raw, model_type):
        return raw
    try:
        return model_type.model_validate(raw)
    except Exception as exc:  # boundary: превращаем в BundleError ниже
        raise BundleError(f"channel {model_type.__name__}: {type(exc).__name__}: {exc}") from exc


def _section(*, source: str, available: bool, reason: str = "", **payload: object) -> dict[str, object]:
    """Единая форма секции: отсутствие данных — явный факт, а не пустой dict."""
    section: dict[str, object] = {"available": available, "source": source}
    if not available:
        section["reason"] = reason or "канал не записан в этом ходе"
        return section
    section.update(payload)
    return section


def _header(
    state: Mapping[str, object],
    *,
    turn: Mapping[str, object] | None,
    turn_state: TurnState | None,
) -> dict[str, object]:
    explicit = dict(turn or {})
    return {
        "task_id": str(explicit.get("task_id") or state.get("task_id") or ""),
        "thread_id": str(explicit.get("thread_id") or state.get("thread_id") or ""),
        "trace_id": str(explicit.get("trace_id") or state.get("trace_id") or ""),
        # Версия политики и профиля — факты хода, а не константы CLI: они жили в TurnState.
        "policy_version": turn_state.policy_version if turn_state is not None else None,
        "facts_version": turn_state.facts_version if turn_state is not None else None,
    }


def _messages_section(dialog: DialogTurnWindow | None) -> dict[str, object]:
    if dialog is None:
        return _section(source="state.dialog_window", available=False)
    turns = list(dialog.turns[-_MAX_MESSAGES:])
    return _section(
        source="state.dialog_window",
        available=True,
        thread_id=dialog.thread_id,
        count=len(dialog.turns),
        truncated=len(dialog.turns) > len(turns),
        messages=[
            {
                "seq": item.seq,
                "role": item.role,
                "task_id": item.task_id,
                "chars": len(item.content),
                # Секреты выносятся из артефакта, форма реплики остаётся: баг воспроизводим.
                "content": _clip(redact_text(item.content), _MAX_MESSAGE_CHARS),
                "attachment_ids": _payload_attachment_ids(item.payload),
                "attachment_names": _payload_attachment_names(item.payload),
            }
            for item in turns
        ],
    )


def _turn_state_section(turn_state: TurnState | None) -> dict[str, object]:
    if turn_state is None:
        return _section(
            source="state.turn_state",
            available=False,
            reason="канал turn_state пуст: проекция читается в начале хода (SPEC-002 §5)",
        )
    return _section(source="state.turn_state", available=True, value=turn_state.model_dump(mode="json"))


def _resolution_section(resolution: Mapping[str, object] | None) -> dict[str, object]:
    if resolution is None:
        return _section(
            source="resolver",
            available=False,
            reason="Resolution не пишется в state живого хода (SPEC-002 §12 п.3); передайте её в снапшоте",
        )
    return _section(
        source="resolver",
        available=True,
        status=str(resolution.get("status") or ""),
        reason=str(resolution.get("reason") or ""),
        attachment_id=_str_or_none(resolution.get("attachment_id")),
        attachment_ids=[str(item) for item in _as_sequence(resolution.get("attachment_ids"))],
        filename=str(resolution.get("filename") or ""),
        candidates=[str(item) for item in _as_sequence(resolution.get("candidates"))][:_MAX_ATTACHMENTS],
        requested_name=str(resolution.get("requested_name") or ""),
    )


def _attachments_section(context: AttachmentTurnContext | None) -> dict[str, object]:
    if context is None:
        return _section(source="state.attachment_context", available=False)
    blocks = list(context.blocks)[:_MAX_ATTACHMENTS]
    return _section(
        source="state.attachment_context",
        available=True,
        count=len(context.blocks),
        truncated=len(context.blocks) > len(blocks),
        all_text_missing=context.all_text_missing,
        blocks=[
            {
                "attachment_id": str(block.attachment_id),
                "filename": block.filename,
                "mime_type": block.mime_type,
                "page_count": block.page_count,
                "text_state": block.text_state,
                "contains_pii": block.contains_pii,
                "source": block.source,
                # Длина вместо текста: fenced_text — это файл пользователя, не диагностика.
                "fenced_chars": len(block.fenced_text),
            }
            for block in blocks
        ],
    )


def _worker_section(execution: ResearcherTaskResult | None) -> dict[str, object]:
    if execution is None:
        return _section(source="state.execution", available=False)
    output = execution.output
    return _section(
        source="state.execution",
        available=True,
        status=execution.status,
        agent_role=execution.agent_role,
        confidence=execution.confidence,
        error=execution.error,
        worker_kind=execution.worker_kind,
        worker_language=execution.worker_language,
        grounding_satisfied=execution.grounding_satisfied,
        grounding_degraded=execution.grounding_degraded,
        cannot_answer_without_source=execution.cannot_answer_without_source,
        findings_count=len(output.findings) if output is not None else 0,
        worker_findings=list(execution.worker_findings),
        evidence_attachment_id=_str_or_none(output.evidence_attachment_id) if output is not None else None,
        evidence_excerpt_chars=len(output.evidence_excerpt) if output is not None else 0,
        measured=_worker_result_payload(execution),
    )


def _worker_result_payload(execution: ResearcherTaskResult) -> dict[str, object]:
    result = execution.worker_result
    if result is None:
        return {"available": False, "reason": "worker_result is None: ход без тела вложения (I7)"}
    return {
        "available": True,
        "status": result.status,
        "missing": list(result.missing),
        "coverage": result.coverage.model_dump(mode="json"),
        "findings": [
            {
                "claim": _clip(finding.claim, _MAX_CLAIM_CHARS),
                "kind": finding.kind,
                "legal_basis": finding.legal_basis,
                "requirement_ids": list(finding.requirement_ids),
                "evidence": [
                    {
                        "attachment_id": str(evidence.attachment_id),
                        "page": evidence.page,
                        "locator": evidence.locator,
                        "quote": _clip(evidence.quote, _MAX_QUOTE_CHARS),
                    }
                    for evidence in finding.evidence
                ],
            }
            for finding in result.findings
        ],
    }


def _verification_section(execution: ResearcherTaskResult | None) -> dict[str, object]:
    result = execution.worker_result if execution is not None else None
    if result is None:
        return _section(
            source="evidence_measure",
            available=False,
            reason="вложение не измерялось: нечего сверять (I7 — нет вердикта без данных)",
        )
    coverage = result.coverage
    return _section(
        source="evidence_measure",
        available=True,
        status=result.status,
        findings_total=coverage.findings_total,
        findings_with_evidence=coverage.findings_with_evidence,
        dropped=max(0, coverage.findings_total - coverage.findings_with_evidence),
        unit_kind=coverage.unit_kind,
        units_total=coverage.units_total,
        units_read=coverage.units_read,
        missing=list(result.missing),
        # Что именно проверяется кодом: цитата сверяется дословно ДО создания finding
        # (evidence_measure). Post-hoc verify_quotes в живом ходе не подключён — это факт,
        # который лучше прочитать в бандле, чем предполагать.
        quote_check="evidence_measure (до создания finding); verify_quotes не подключён в графе",
    )


def _gates_section(state: Mapping[str, object]) -> dict[str, object]:
    routing = _model(EffectiveRoutingIntent, state.get("routing_intent"))
    critic = _model(CriticTaskResult, state.get("critic"))
    # Секция составная: «нет данных» — когда нет ни routing_intent, ни critic, ни владельца
    # презентации. Иначе оператор читал бы нули как измеренные решения гейтов.
    has_owner = state.get("presentation_owner") is not None
    return _section(
        source="state.routing_intent / state.critic / state.presentation_owner",
        available=routing is not None or critic is not None or has_owner,
        grounding=routing.grounding if routing is not None else None,
        grounding_reason=routing.grounding_reason if routing is not None else "",
        task_kind=routing.task_kind if routing is not None else None,
        response_shape=routing.response_shape if routing is not None else None,
        file_reference=routing.file_reference if routing is not None else None,
        candidate_capabilities=list(routing.candidate_capabilities) if routing is not None else [],
        presentation_owner=state.get("presentation_owner"),
        presentation_owner_reason=state.get("presentation_owner_reason"),
        thread_file_named=bool(state.get("thread_file_named") or False),
        has_thread_files=bool(state.get("has_thread_files") or False),
        requires_clarification=bool(state.get("requires_clarification") or False),
        clarification_question=state.get("clarification_question"),
        refusal_reason=state.get("refusal_reason"),
        critic=_critic_payload(critic),
    )


def _critic_payload(critic: CriticTaskResult | None) -> dict[str, object]:
    if critic is None:
        return {"available": False, "reason": "критик в этом ходе не запускался"}
    output = critic.output
    return {
        "available": True,
        "severity": critic.verdict.severity if critic.verdict is not None else None,
        "verdict_summary": critic.verdict.summary if critic.verdict is not None else "",
        "requires_review": critic.requires_review,
        "accuracy_score": output.accuracy_score if output is not None else None,
        "safety_score": output.safety_score if output is not None else None,
        "violations": list(output.violations) if output is not None else [],
    }


def _answer_section(formatted: FormatterTaskResult | None) -> dict[str, object]:
    if formatted is None:
        return _section(source="state.formatted", available=False)
    document = formatted.output
    if document is None:
        return _section(
            source="state.formatted",
            available=False,
            reason=f"форматер не собрал документ (status={formatted.status})",
        )
    return _section(
        source="state.formatted",
        available=True,
        locale=document.locale,
        title=document.title,
        block_count=len(document.blocks),
        block_types=[block.type for block in document.blocks],
        hitl_cards=len(formatted.hitl_cards),
        # Ответ целиком: без него «почему отказ» не воспроизвести.
        text=_clip(redact_text(document.plain_text(limit=_MAX_ANSWER_CHARS)), _MAX_ANSWER_CHARS),
    )


def _tool_calls_section(tool_calls: Sequence[Mapping[str, object]]) -> dict[str, object]:
    if not tool_calls:
        return _section(
            source="mcp_tool_calls",
            available=False,
            reason="в снапшоте нет вызовов; в --live режиме читаются из mcp_tool_calls",
        )
    calls = list(tool_calls)[-_MAX_TOOL_CALLS:]
    return _section(
        source="mcp_tool_calls",
        available=True,
        count=len(tool_calls),
        truncated=len(tool_calls) > len(calls),
        calls=[dict(call) for call in calls],
    )


def _observability_section(observability: Mapping[str, object] | None) -> dict[str, object]:
    if observability is None:
        return _section(
            source="agent.turn.hops log event",
            available=False,
            reason="hop/token поля пишет лог; из checkpoint они не восстанавливаются (040)",
        )
    known = {key: value for key, value in observability.items() if key in _OBSERVABILITY_KEYS}
    section = _section(source="agent.turn.hops log event", available=True)
    # Update вместо `**known`: mypy не знает, что whitelist не содержит ключей секции.
    section.update(known)
    return section


def _absent_channels(state: Mapping[str, object]) -> list[str]:
    """Каналы, которых нет в снапшоте: пустой список — «всё, что нужно, на месте»."""
    expected = (
        "dialog_window",
        "turn_state",
        "attachment_context",
        "routing_intent",
        "execution",
        "critic",
        "formatted",
    )
    return [name for name in expected if state.get(name) is None]


# ── ввод: снапшот и живой ход ──────────────────────────────────────────────────────


def load_snapshot(path: Path) -> dict[str, object]:
    """Прочитать снапшот хода (``{turn, state, observability?, tool_calls?, resolution?}``)."""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise BundleError(f"snapshot {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise BundleError(f"snapshot {path}: invalid JSON: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("state"), dict):
        raise BundleError(f"snapshot {path}: ожидается объект с ключом 'state'")
    return dict(payload)


def bundle_from_snapshot(
    snapshot: Mapping[str, object],
    *,
    turn_id: str | None = None,
) -> dict[str, object]:
    """Снапшот → бандл; отсутствие необязательных секций не является ошибкой.

    ``turn_id`` — аргумент CLI: он авторитетнее снапшота, потому что оператор просил
    именно этот ход (а в файле мог остаться id, с которого снапшот снимали).
    """
    state = snapshot.get("state")
    if not isinstance(state, dict):
        raise BundleError("snapshot: 'state' обязан быть объектом")
    turn = snapshot.get("turn")
    merged_turn: dict[str, object] = dict(turn) if isinstance(turn, dict) else {}
    if turn_id:
        merged_turn["task_id"] = turn_id
    observability = snapshot.get("observability")
    resolution = snapshot.get("resolution")
    tool_calls = snapshot.get("tool_calls")
    return build_bundle(
        state,
        turn=merged_turn or None,
        observability=observability if isinstance(observability, dict) else None,
        tool_calls=_as_mappings(tool_calls),
        resolution=resolution if isinstance(resolution, dict) else None,
    )


def load_live_snapshot(turn_id: str, *, thread_id: str | None = None) -> dict[str, object]:
    """Собрать снапшот из Postgres-checkpointer (+ MCP-audit) для одного хода."""
    settings = _settings()
    state = _read_checkpoint_state(settings, turn_id=turn_id, thread_id=thread_id)
    resolved_thread = str(state.get("thread_id") or thread_id or "")
    return {
        "turn": {
            "task_id": turn_id,
            "thread_id": resolved_thread,
            "trace_id": str(state.get("trace_id") or turn_id),
        },
        "state": state,
        "tool_calls": _read_tool_calls(settings, thread_id=resolved_thread),
        # Резолвер пишет исход в канал `file_reference_resolution` (SPEC-002 §5), поэтому
        # живой бандл берёт секцию оттуда. Нет канала (ход старше волны) — секция честно
        # скажет, что источника нет; observability из checkpoint не восстанавливается (040).
        "resolution": _resolution_payload(state.get("file_reference_resolution")),
    }


def _resolution_payload(raw: object) -> dict[str, object] | None:
    """Канал состояния → плоский payload секции ``resolution`` (или ``None``)."""
    if raw is None:
        return None
    if isinstance(raw, Mapping):
        return dict(raw)
    dump = getattr(raw, "model_dump", None)
    if callable(dump):
        payload = dump(mode="json")
        if isinstance(payload, dict):
            return payload
    return None


def _settings() -> object:
    try:
        from palatium_ai.core.config import get_settings
    except ImportError as exc:  # pragma: no cover - package is a dependency of the script
        raise BundleError(f"palatium_ai не импортируется: {exc}") from exc
    try:
        return get_settings()
    except Exception as exc:  # boundary: config errors are the operator's problem
        raise BundleError(f"настройки не загружаются (проверьте DATABASE_URL/.env): {exc}") from exc


def _read_checkpoint_state(settings: object, *, turn_id: str, thread_id: str | None) -> dict[str, object]:
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg import Connection
    from psycopg.rows import DictRow, dict_row

    from palatium_ai.core.config.settings import Settings
    from palatium_ai.infrastructure.memory.checkpoint_serde import build_checkpoint_serde

    if not isinstance(settings, Settings):
        raise BundleError("settings: неожиданный тип конфигурации")
    dsn = settings.db.psycopg_dsn
    best: dict[str, object] | None = None
    best_step = -1
    # Платформенный serde, а не дефолтный JsonPlusSerializer: без allowlist каждая
    # доменная модель ревивается предупреждением (и в будущем будет блокироваться), а
    # бандл получил бы сырые dict'ы вместо типов, которые проверяет ``_model``.
    #
    # ``Connection[DictRow]``, а не ``Connection``: у psycopg параметр строки по умолчанию
    # ``TupleRow``, поэтому ``row_factory=dict_row`` на голом ``Connection`` — ошибка типов,
    # а ``PostgresSaver`` принимает только ``Connection[DictRow] | ConnectionPool[...]``.
    with Connection[DictRow].connect(dsn, autocommit=True, row_factory=dict_row) as conn:
        saver = PostgresSaver(conn, serde=build_checkpoint_serde())
        for item in saver.list(None, limit=_LIVE_CHECKPOINT_SCAN):
            values = item.checkpoint.get("channel_values", {})
            if not _is_target(values, turn_id=turn_id, thread_id=thread_id):
                continue
            step = int(item.metadata.get("step") or 0)
            if step >= best_step:
                best, best_step = dict(values), step
    if best is None:
        raise BundleError(f"чекпоинт хода {turn_id!r} не найден в последних {_LIVE_CHECKPOINT_SCAN} записях")
    return best


def _is_target(values: Mapping[str, object], *, turn_id: str, thread_id: str | None) -> bool:
    if str(values.get("task_id") or "") == turn_id:
        return True
    # Диагностика по trace-id — обычный сценарий (find_trace.py): trace_id равен task_id,
    # но при явном --trace принимается и префикс.
    if str(values.get("trace_id") or "").startswith(turn_id):
        return thread_id is None or str(values.get("thread_id") or "") == thread_id
    return False


def _read_tool_calls(settings: object, *, thread_id: str) -> list[dict[str, object]]:
    """MCP-вызовы треда из audit-таблицы; недоступность БД не ломает бандл."""
    from palatium_ai.core.config.settings import Settings

    if not isinstance(settings, Settings) or not thread_id:
        return []
    try:
        return asyncio.run(_fetch_tool_calls(settings, thread_id=thread_id))
    except Exception as exc:  # noqa: BLE001  # boundary: audit store is best-effort for a bundle
        print(
            f"turn_bundle: mcp_tool_calls недоступны ({type(exc).__name__}: {exc}); секция помечена unavailable",
            file=sys.stderr,
        )
        return []


async def _fetch_tool_calls(settings: object, *, thread_id: str) -> list[dict[str, object]]:
    from palatium_ai.core.config.settings import Settings
    from palatium_ai.infrastructure.database.repositories import McpToolCallRepository
    from palatium_ai.infrastructure.database.runtime import create_session_factory

    if not isinstance(settings, Settings):
        return []
    engine, factory = create_session_factory(settings)
    try:
        rows = await McpToolCallRepository(factory).list_by_thread_id(
            thread_id=thread_id,
            limit=_MAX_TOOL_CALLS,
        )
    finally:
        await engine.dispose()
    return [
        {
            "server": row.server_name,
            "tool": row.tool_name,
            "event": row.event,
            "is_error": row.is_error,
            "created_at": row.created_at.isoformat() if row.created_at is not None else None,
            "argument_keys": sorted((row.arguments or {}).keys()),
            "content_items": len(row.content or []),
        }
        for row in rows
    ]


# ── CLI ───────────────────────────────────────────────────────────────────────────


def _parse_args(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Сохранить один ход в JSON-бандл (SPEC-006 §5).")
    parser.add_argument("turn_id", help="task_id хода (он же trace_id) или его префикс")
    parser.add_argument("-o", "--output", type=Path, help=f"куда писать (по умолчанию {DEFAULT_OUTPUT_DIR}/<turn_id>.json)")
    parser.add_argument("--snapshot", type=Path, help="JSON-снапшот вместо живого Postgres")
    parser.add_argument("--thread", help="ограничить поиск тредом (полезно при общем trace_id)")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(argv)
    try:
        snapshot = (
            load_snapshot(args.snapshot)
            if args.snapshot
            else load_live_snapshot(
                args.turn_id,
                thread_id=args.thread,
            )
        )
        bundle = bundle_from_snapshot(snapshot, turn_id=args.turn_id)
    except BundleError as exc:
        print(f"turn_bundle: {exc}", file=sys.stderr)
        return 2

    output = args.output or DEFAULT_OUTPUT_DIR / f"{args.turn_id}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(bundle, ensure_ascii=False, indent=2)
    output.write_text(text, encoding="utf-8")
    absent = bundle.get("_absent_channels")
    names = [str(item) for item in absent] if isinstance(absent, list) else []
    print(f"bundle: {output} ({len(text)} chars); absent channels: {', '.join(names) or 'none'}")
    return 0


# ── мелкие помощники ─────────────────────────────────────────────────────────────


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else f"{text[:limit]}…"


def _str_or_none(value: object) -> str | None:
    return None if value is None else str(value)


def _as_sequence(value: object) -> Sequence[object]:
    if value is None or isinstance(value, str):
        return ()
    if isinstance(value, Sequence):
        return value
    return ()


def _as_mappings(value: object) -> list[Mapping[str, object]]:
    return [item for item in _as_sequence(value) if isinstance(item, dict)]


def _payload_attachment_ids(payload: Mapping[str, object] | None) -> list[str]:
    raw = (payload or {}).get(ATTACHMENT_IDS_PAYLOAD_KEY)
    return [str(item) for item in _as_sequence(raw)]


def _payload_attachment_names(payload: Mapping[str, object] | None) -> list[str]:
    raw = (payload or {}).get(ATTACHMENT_NAMES_PAYLOAD_KEY)
    return [str(item) for item in _as_sequence(raw)]


if __name__ == "__main__":
    raise SystemExit(main())
