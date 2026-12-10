# tests/unit/test_code_execute_service.py

"""HITL hash-bind + idempotent approve for CodeExecuteService (ADR 0029)."""

from __future__ import annotations

import pytest

from palatium_ai.application.agents.coder.config import CODER_CONFIG
from palatium_ai.application.services.code_execute_sanitize import (
    fence_sandbox_output,
    sanitize_sandbox_stream,
)
from palatium_ai.application.services.code_execute_service import (
    CODE_EXEC_TASK_PREFIX,
    CodeExecuteService,
)
from palatium_ai.application.services.hitl_respond_facade import HitlRespondFacade
from palatium_ai.application.services.hitl_service import HitlService
from palatium_ai.domain.code_execute.hashing import code_sha256
from palatium_ai.domain.code_execute.types import CodeExecuteLimits
from palatium_ai.domain.hitl.cards import HITLResolveRequest
from palatium_ai.domain.mcp.tool_policy import resolve_platform_pin
from palatium_ai.infrastructure.code_execute.fake_runner import FakeCodeSandboxRunner
from palatium_ai.infrastructure.hitl.memory_store import InMemoryHitlCardStore
from tests.conftest import make_platform_mcp_registry


@pytest.fixture()
def code_execute_stack() -> tuple[CodeExecuteService, FakeCodeSandboxRunner, HitlService]:
    runner = FakeCodeSandboxRunner()
    registry = make_platform_mcp_registry(code_runner=runner)
    hitl = HitlService(InMemoryHitlCardStore(), signing_secret="unit-test-hitl-hmac-key-32bytes!!")
    service = CodeExecuteService(
        hitl_service=hitl,
        mcp_registry=registry,
        enabled=True,
        image_digest="palatium-code-execute-dev",
        hitl_ttl_seconds=300,
        limits=CodeExecuteLimits(),
    )
    return service, runner, hitl


@pytest.mark.asyncio()
async def test_request_run_disabled_raises(
    code_execute_stack: tuple[CodeExecuteService, FakeCodeSandboxRunner, HitlService],
) -> None:
    _service, runner, hitl = code_execute_stack
    disabled = CodeExecuteService(
        hitl_service=hitl,
        mcp_registry=make_platform_mcp_registry(code_runner=runner),
        enabled=False,
        image_digest="palatium-code-execute-dev",
        hitl_ttl_seconds=300,
        limits=CodeExecuteLimits(),
    )
    with pytest.raises(PermissionError, match="disabled"):
        await disabled.request_run(
            thread_id="t1",
            owner_user_id="u1",
            org_id="org-1",
            source_text='print("x")',
        )


@pytest.mark.asyncio()
async def test_approve_runs_once_and_is_idempotent(
    code_execute_stack: tuple[CodeExecuteService, FakeCodeSandboxRunner, HitlService],
) -> None:
    service, _runner, _hitl = code_execute_stack
    source = 'print("hello-sandbox")'
    card = await service.request_run(
        thread_id="thread-ce-1",
        owner_user_id="user-ce-1",
        org_id="org-ce",
        source_text=source,
    )
    assert card.task_id.startswith(CODE_EXEC_TASK_PREFIX)
    assert card.purpose == "mcp_tool_approval"

    first = await service.execute_after_approval(task_id=card.task_id)
    assert first["outcome"] == "ok"
    assert "hello-sandbox" in str(first.get("stdout", ""))
    assert "UNTRUSTED_TOOL_OUTPUT" in str(first.get("fenced_output", ""))
    assert "UNTRUSTED_TOOL_OUTPUT" not in str(first.get("summary", ""))
    assert first.get("summary_code") == "off_graph_code_execute_result"
    job_id = first["job_id"]

    second = await service.execute_after_approval(task_id=card.task_id)
    assert second["job_id"] == job_id
    assert second["outcome"] == "ok"


@pytest.mark.asyncio()
async def test_hash_mismatch_after_mint_refuses_execute(
    code_execute_stack: tuple[CodeExecuteService, FakeCodeSandboxRunner, HitlService],
) -> None:
    service, _runner, _hitl = code_execute_stack
    card = await service.request_run(
        thread_id="thread-ce-2",
        owner_user_id="user-ce-2",
        org_id="org-ce",
        source_text='print("original")',
    )
    pending = await service._load_pending(card.task_id)
    assert pending is not None
    mutated = pending.model_copy(update={"source_text": 'print("mutated")'})
    await service._store_pending(mutated)
    assert code_sha256(mutated.source_text) != mutated.code_sha256
    with pytest.raises(ValueError, match="hash mismatch"):
        await service.execute_after_approval(task_id=card.task_id)


@pytest.mark.asyncio()
async def test_hitl_facade_dispatches_code_exec(
    code_execute_stack: tuple[CodeExecuteService, FakeCodeSandboxRunner, HitlService],
) -> None:
    from unittest.mock import AsyncMock

    service, _runner, hitl = code_execute_stack
    card = await service.request_run(
        thread_id="thread-ce-3",
        owner_user_id="user-ce-3",
        org_id="org-ce",
        source_text="print(1)",
    )
    approve = next(opt for opt in card.options if opt.action_id == "approve")
    facade = HitlRespondFacade(
        hitl_service=hitl,
        intent_service=AsyncMock(),
        code_execute_service=service,
    )
    outcome = await facade.respond(
        card.card_id,
        HITLResolveRequest(
            action_id="approve",
            action_token=approve.action_token,
            idempotency_key=f"idem-{card.card_id}",
        ),
        actor_subject="user-ce-3",
        actor_org_id="org-ce",
        is_admin=False,
    )
    assert outcome.resolve.card.status == "resolved"
    assert outcome.resumed is not None
    assert outcome.resumed.output is not None
    plain = outcome.resumed.output.plain_text()
    assert "UNTRUSTED_TOOL_OUTPUT" not in plain
    assert "1" in plain
    code_blocks = [b for b in outcome.resumed.output.blocks if getattr(b, "type", None) == "code"]
    assert code_blocks, "stdout must render as a code block"
    assert "1" in code_blocks[0].content


@pytest.mark.asyncio()
async def test_run_click_executes_without_second_approval(
    code_execute_stack: tuple[CodeExecuteService, FakeCodeSandboxRunner, HitlService],
) -> None:
    """ADR 0045: the Run click is the consent — one call, sandbox result, no card."""
    service, _runner, _hitl = code_execute_stack
    result = await service.run_now(
        thread_id="thread-ce-4",
        owner_user_id="user-ce-4",
        org_id="org-ce",
        source_text='print("clicked-run")',
    )

    assert result["outcome"] == "ok"
    assert str(result["task_id"]).startswith(CODE_EXEC_TASK_PREFIX)
    assert "clicked-run" in str(result["stdout"])
    # The same pending payload the card path used: hash-bound and idempotent.
    assert code_sha256('print("clicked-run")') == result["code_sha256"]
    replay = await service.execute_after_approval(task_id=str(result["task_id"]))
    assert replay["job_id"] == result["job_id"]


@pytest.mark.asyncio()
async def test_run_click_disabled_raises(
    code_execute_stack: tuple[CodeExecuteService, FakeCodeSandboxRunner, HitlService],
) -> None:
    _service, runner, hitl = code_execute_stack
    disabled = CodeExecuteService(
        hitl_service=hitl,
        mcp_registry=make_platform_mcp_registry(code_runner=runner),
        enabled=False,
        image_digest="palatium-code-execute-dev",
        hitl_ttl_seconds=300,
        limits=CodeExecuteLimits(),
    )
    with pytest.raises(PermissionError, match="disabled"):
        await disabled.run_now(
            thread_id="t1",
            owner_user_id="u1",
            org_id="org-1",
            source_text='print("x")',
        )


@pytest.mark.asyncio()
async def test_run_click_runs_even_when_step_up_is_mandatory(
    code_execute_stack: tuple[CodeExecuteService, FakeCodeSandboxRunner, HitlService],
) -> None:
    """ADR 0044 §2026-12-09: the Run click is consent for a no-network sandbox.

    Step-up exists so a person notices a *model-initiated* high-risk mutation; on this
    path the person pressed Run on their own fence, so the deployment-wide step-up flag
    must not turn the click into a second card.
    """
    _service, runner, _hitl = code_execute_stack
    step_up_hitl = HitlService(
        InMemoryHitlCardStore(),
        signing_secret="unit-test-hitl-hmac-key-32bytes!!",
        step_up_required=True,
    )
    guarded = CodeExecuteService(
        hitl_service=step_up_hitl,
        mcp_registry=make_platform_mcp_registry(code_runner=runner),
        enabled=True,
        image_digest="palatium-code-execute-dev",
        hitl_ttl_seconds=300,
        limits=CodeExecuteLimits(),
    )

    result = await guarded.run_now(
        thread_id="t-stepup",
        owner_user_id="u1",
        org_id="org-1",
        source_text='print("stepped-through")',
    )

    assert result["outcome"] == "ok"
    assert "stepped-through" in str(result["stdout"])
    # Isolation was applied by the real runner contract, not bypassed.
    assert runner.last_create_kwargs is not None


def test_code_execute_result_document_renders_stdout_for_run_click() -> None:
    from palatium_ai.application.services.hitl_respond_facade import code_execute_result_document

    payload: dict[str, object] = {
        "summary_code": "off_graph_code_execute_result",
        "summary_params": {"outcome": "ok", "detail": " (exit 0)"},
        "outcome": "ok",
        "exit_code": 0,
        "stdout": "click-stdout",
        "stderr": "",
    }
    rendered = code_execute_result_document(task_id="code-exec-click", payload=payload, locale="ru-RU")

    assert rendered is not None
    assert rendered.output is not None
    code_blocks = [b for b in rendered.output.blocks if getattr(b, "type", None) == "code"]
    assert code_blocks, "stdout must render as a code block"
    assert "click-stdout" in code_blocks[0].content


def test_coder_allow_list_excludes_code_execute() -> None:
    assert "mcp:platform.code_execute" not in CODER_CONFIG.allowed_tools


def test_code_execute_pin_requires_hitl() -> None:
    from palatium_ai.domain.mcp.models import MCPToolDescriptor
    from palatium_ai.domain.mcp.platform_schemas import PLATFORM_CODE_EXECUTE_SCHEMA

    pin = resolve_platform_pin(
        MCPToolDescriptor(
            name="code_execute",
            description="x",
            input_schema=PLATFORM_CODE_EXECUTE_SCHEMA,
        ),
        server_name="platform",
    )
    assert pin is not None
    assert pin.requires_hitl is True
    assert pin.risk_tier == "high"
    assert pin.side_effect == "write"


def test_sanitize_masks_secret_shaped_stdout() -> None:
    raw = "token sk-abcdefghijklmnopqrstuvwxyz012345"
    cleaned = sanitize_sandbox_stream(raw, max_bytes=65_536)
    assert "sk-abcdefghijklmnopqrstuvwxyz012345" not in cleaned
    fenced = fence_sandbox_output(stdout=cleaned, stderr="", job_id="job-x")
    assert "UNTRUSTED_TOOL_OUTPUT" in fenced
