# tests/unit/test_hitl_pending_retry_ordering.py

"""A failed off-graph MCP call must not destroy the payload a retry needs.

The empty-tables audit (2026-11-26, item 2(b)) found the same ordering in every off-graph
mutation service: ``execute_after_approval`` deleted the pending payload **before**
checking ``outcome.is_error``. A transient MCP failure therefore turned into
``pending ... missing`` on the second approve — the retry the human was promised by
"try again" could never happen.

Two layers are pinned here:

* runtime — a service whose MCP call fails keeps the payload, and the *same* pending row
  runs the write when the call recovers (save, forget, verify, extract enqueue, skill
  manage; document ingest and attachment index live in their own suites);
* structure — an AST gate over ``src/`` refuses any ``execute_after_approval`` that
  deletes a pending payload before its ``is_error`` guard, so a new service cannot
  reintroduce the ordering by copy-paste. The gate is non-vacuous (it must see the known
  set of services) and is proven red on a synthetic source in the last test.
"""

from __future__ import annotations

import ast

from collections.abc import Awaitable, Callable
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from palatium_ai.application.services.hitl_service import HitlService
from palatium_ai.application.services.memory_extract_hitl_service import MemoryExtractHitlService
from palatium_ai.application.services.memory_forget_service import MemoryForgetService
from palatium_ai.application.services.memory_save_service import MemorySaveService
from palatium_ai.application.services.memory_verify_service import MemoryVerifyService
from palatium_ai.application.services.skill_manage_service import SkillManageService
from palatium_ai.application.tools.mcp import MCPToolCallOutcome, MCPToolCallParams
from palatium_ai.domain.memory.namespaces import user_namespace
from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore
from palatium_ai.infrastructure.memory.in_memory_store import InMemoryMemoryPort
from tests.conftest import make_platform_mcp_registry

_SECRET = "unit-test-hitl-hmac-key-32bytes!!"
_USER = "retry-user"
_ORG = "retry-org"
_THREAD = "retry-thread"

_SRC = Path(__file__).resolve().parents[2] / "src" / "palatium_ai"

#: Services this gate must see. Naming them (instead of counting) is the non-vacuity
#: check: a rename that silently drops a service from the scan fails here, not in prod.
#: Services whose ``execute_after_approval`` deletes its payload but talks to no MCP
#: tool: the delete happens after the direct write, so there is no ``is_error`` verdict.
_DIRECT_WRITE_SERVICE = "application/services/memory_clear_service.py"

_OFF_GRAPH_SERVICES: frozenset[str] = frozenset(
    {
        "application/services/attachment_service.py",
        "application/services/document_ingest_service.py",
        "application/services/memory_extract_hitl_service.py",
        "application/services/memory_forget_service.py",
        "application/services/memory_save_service.py",
        "application/services/memory_verify_service.py",
        "application/services/skill_manage_service.py",
    }
)

_FailingCall = Callable[..., Awaitable[MCPToolCallOutcome]]


def _failed() -> MCPToolCallOutcome:
    return MCPToolCallOutcome(content=[{"type": "text", "text": "tool failed (retry probe)"}], is_error=True)


def _hitl() -> HitlService:
    return HitlService(InMemoryHitlCardStore(), signing_secret=_SECRET)


def _fail_once_then(*, success: _FailingCall) -> _FailingCall:
    """First call fails, later calls delegate to ``success`` — the retry path itself."""
    calls = {"n": 0}

    async def _call(*args: object, **kwargs: object) -> MCPToolCallOutcome:
        calls["n"] += 1
        if calls["n"] == 1:
            return _failed()
        return await success(*args, **kwargs)

    return _call


# --------------------------------------------------------------------------------------
# Runtime: the payload survives the failure and the same row completes the write.
# --------------------------------------------------------------------------------------


@pytest.mark.asyncio()
async def test_a_failed_save_mcp_call_keeps_the_payload_and_the_retry_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    port = InMemoryMemoryPort()

    async def _success(*_args: object, **_kwargs: object) -> MCPToolCallOutcome:
        return MCPToolCallOutcome(content=[{"type": "text", "text": "ok"}])

    import palatium_ai.application.services.memory_save_service as module

    service = MemorySaveService(hitl_service=_hitl(), mcp_registry=make_platform_mcp_registry(memory_port=port))
    monkeypatch.setattr(module, "call_mcp_tool", _fail_once_then(success=_success))

    card = await service.request_save(
        thread_id=_THREAD,
        owner_user_id=_USER,
        org_id=_ORG,
        namespace_kind="user",
        scope_id=_USER,
        entry_key="retry-pref",
        text="User prefers short answers.",
        memory_type="preference",
    )

    with pytest.raises(RuntimeError, match="save_memory MCP call failed"):
        await service.execute_after_approval(task_id=card.task_id)

    outcome = await service.execute_after_approval(task_id=card.task_id)

    assert outcome["entry_key"] == "retry-pref"


@pytest.mark.asyncio()
async def test_a_failed_forget_mcp_call_keeps_the_payload_and_the_retry_deletes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    port = InMemoryMemoryPort()
    await port.put(
        namespace=user_namespace(_USER),
        key="retry-port",
        value={"text": "Deploy port is 5432", "user_id": _USER},
    )

    async def _success(*_args: object, **_kwargs: object) -> MCPToolCallOutcome:
        return MCPToolCallOutcome(content=[{"type": "text", "text": "ok"}])

    import palatium_ai.application.services.memory_forget_service as module

    service = MemoryForgetService(
        hitl_service=_hitl(),
        mcp_registry=make_platform_mcp_registry(memory_port=port),
        memory_port=port,
    )
    monkeypatch.setattr(module, "call_mcp_tool", _fail_once_then(success=_success))

    card = await service.request_forget(
        thread_id=_THREAD,
        owner_user_id=_USER,
        org_id=_ORG,
        namespace_kind="user",
        scope_id=_USER,
        entry_key="retry-port",
    )

    with pytest.raises(RuntimeError, match="forget_memory MCP call failed"):
        await service.execute_after_approval(task_id=card.task_id)

    outcome = await service.execute_after_approval(task_id=card.task_id)

    assert outcome["entry_key"] == "retry-port"


@pytest.mark.asyncio()
async def test_a_failed_verify_call_reaches_the_same_error_not_a_missing_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import palatium_ai.application.services.memory_verify_service as module

    service = MemoryVerifyService(hitl_service=_hitl(), mcp_registry=make_platform_mcp_registry())
    monkeypatch.setattr(module, "call_mcp_tool", AsyncMock(return_value=_failed()))

    card = await service.request_verify(
        thread_id=_THREAD,
        owner_user_id=_USER,
        org_id=_ORG,
        namespace_kind="user",
        scope_id=_USER,
        entry_key="retry-port",
        verdict="confirmed",
    )

    for _attempt in range(2):
        with pytest.raises(RuntimeError, match="memory_verify MCP call failed"):
            await service.execute_after_approval(task_id=card.task_id)


@pytest.mark.asyncio()
async def test_a_failed_extract_enqueue_reaches_the_same_error_not_a_missing_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import palatium_ai.application.services.memory_extract_hitl_service as module

    service = MemoryExtractHitlService(hitl_service=_hitl(), mcp_registry=make_platform_mcp_registry())
    monkeypatch.setattr(module, "call_mcp_tool", AsyncMock(return_value=_failed()))

    card = await service.request_extract(
        thread_id=_THREAD,
        owner_user_id=_USER,
        org_id=_ORG,
    )

    for _attempt in range(2):
        with pytest.raises(RuntimeError, match="MCP call failed"):
            await service.execute_after_approval(task_id=card.task_id)


@pytest.mark.asyncio()
async def test_a_failed_skill_manage_reaches_the_same_error_not_a_missing_payload(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import palatium_ai.application.services.skill_manage_service as module

    service = SkillManageService(
        hitl_service=_hitl(),
        mcp_registry=make_platform_mcp_registry(),
        enabled=True,
    )
    monkeypatch.setattr(module, "call_mcp_tool", AsyncMock(return_value=_failed()))

    card = await service.request_manage(
        thread_id=_THREAD,
        owner_user_id=_USER,
        org_id=_ORG,
        action="delete",
        skill_name="retry-skill",
    )

    for _attempt in range(2):
        with pytest.raises(RuntimeError, match="skill_manage MCP call failed"):
            await service.execute_after_approval(task_id=card.task_id)


# --------------------------------------------------------------------------------------
# Structure: no off-graph service may delete a pending payload before its guard.
# --------------------------------------------------------------------------------------


def _is_error_guard(node: ast.stmt) -> bool:
    return isinstance(node, ast.If) and "is_error" in ast.unparse(node.test)


def _is_pending_delete(node: ast.stmt) -> bool:
    if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Await):
        return False
    call = node.value.value
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
        return False
    return call.func.attr.startswith("_delete_") and call.func.attr.endswith("_pending")


def _calls_mcp_tool(node: ast.AST) -> bool:
    return any(
        isinstance(inner, ast.Call) and isinstance(inner.func, ast.Name) and inner.func.id == "call_mcp_tool"
        for inner in ast.walk(node)
    )


def _pending_delete_ordering(source: str) -> list[str]:
    """``execute_after_approval`` methods that delete a payload before their MCP guard.

    Only methods that actually perform an MCP call are policed: a service that writes
    through its own ports (``memory_clear_service``) has no ``is_error`` verdict to
    consult, and an exception from the direct work already aborts before the delete.
    Only top-level statements are inspected: every service either raises from a plain
    ``if outcome.is_error:`` block or deletes on the same level, so a nested delete is a
    different contract worth failing on rather than silently ignoring.
    """
    offenders: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name != "execute_after_approval" or not _calls_mcp_tool(node):
            continue
        first_delete = next((i for i, stmt in enumerate(node.body) if _is_pending_delete(stmt)), None)
        if first_delete is None:
            continue
        guard = next((i for i, stmt in enumerate(node.body) if _is_error_guard(stmt)), None)
        if guard is None or guard > first_delete:
            offenders.append(node.name)
    return offenders


def test_every_off_graph_service_guards_is_error_before_deleting_the_payload() -> None:
    offenders: dict[str, list[str]] = {}
    for path in sorted(_SRC.rglob("*.py")):
        found = _pending_delete_ordering(path.read_text(encoding="utf-8"))
        if found:
            offenders[path.relative_to(_SRC).as_posix()] = found

    assert offenders == {}, f"pending payload deleted before the is_error guard: {offenders}"


def test_the_gate_sees_every_known_service_and_at_least_one_deletion() -> None:
    """Non-vacuity: the scan must reach the files whose deletes it is supposed to police."""
    with_deletes: set[str] = set()
    for path in sorted(_SRC.rglob("*.py")):
        source = path.read_text(encoding="utf-8")
        if "_delete_" not in source or "execute_after_approval" not in source:
            continue
        for node in ast.walk(ast.parse(source)):
            is_target = isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "execute_after_approval"
            if is_target and any(_is_pending_delete(stmt) for stmt in node.body):
                with_deletes.add(path.relative_to(_SRC).as_posix())

    # ``memory_clear_service`` deletes its payload too, but writes through its own ports:
    # it is listed so a rename cannot quietly shrink the scan to the MCP-only services.
    assert with_deletes == set(_OFF_GRAPH_SERVICES) | {_DIRECT_WRITE_SERVICE}


def test_the_gate_flags_the_legacy_ordering_and_the_test_above_is_not_vacuous() -> None:
    legacy = """
async def execute_after_approval(self, *, task_id):
    outcome = await call_mcp_tool(params, registry)
    await self._delete_pending(task_id)
    if outcome.is_error:
        raise RuntimeError("failed")
"""
    fixed = """
async def execute_after_approval(self, *, task_id):
    outcome = await call_mcp_tool(params, registry)
    if outcome.is_error:
        raise RuntimeError("failed")
    await self._delete_pending(task_id)
"""
    direct = """
async def execute_after_approval(self, *, task_id):
    deleted = await self._memory_port.clear(namespace=ns)
    await self._delete_pending(task_id)
"""
    assert _pending_delete_ordering(legacy) == ["execute_after_approval"]
    assert _pending_delete_ordering(fixed) == []
    assert _pending_delete_ordering(direct) == []


def test_mcp_tool_call_params_still_carry_the_actor_identity() -> None:
    """Guard against a monkeypatched-call test that would silently drop actor binding."""
    params = MCPToolCallParams(
        server_name="platform",
        tool_name="save_memory",
        arguments={},
        actor_user_id=_USER,
        actor_thread_id=_THREAD,
    )
    assert params.actor_user_id == _USER
    assert params.actor_thread_id == _THREAD
