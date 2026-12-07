# mcp_servers/edms/edms_adapter/tools/create_correspondent.py

"""Tool: create_correspondent (write; Host HITL required)."""

from __future__ import annotations

from typing import Any

from mcp_servers.edms.edms_adapter.audit import audit_tool_call
from mcp_servers.edms.edms_adapter.auth import resolve_sed_actor_user_id
from mcp_servers.edms.edms_adapter.client.correspondents import CorrespondentsClient
from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import truncate_text
from mcp_servers.edms.edms_adapter.client.write_guard import (
    CORRESPONDENT_CREATE_IDEMPOTENCY,
    correspondent_create_idempotency_key,
)
from mcp_servers.edms.edms_adapter.config import EdmsAdapterConfig
from mcp_servers.edms.edms_adapter.tools._common import as_tool_error, config, require_live_token
from mcp_servers.edms.edms_adapter.tools._runtime import make_transport, owns_transport
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_FILTER_NAME_MAX_CHARS,
    EDMS_IDEMPOTENCY_KEY_MAX_CHARS,
    EDMS_QUERY_MAX_CHARS,
)

_STUB_FORBIDDEN_CODE = "__forbidden__"
_STUB_MISSING_CODE = "__missing__"


def _trim_create_args(
    *,
    name: str,
    code: str,
    address: str,
    mail: str,
    phone: str,
    idempotency_key: str,
) -> tuple[str, str, str, str, str, str, str, dict[str, object]]:
    nm = name.strip()[:EDMS_QUERY_MAX_CHARS]
    cd = code.strip()[:EDMS_FILTER_NAME_MAX_CHARS]
    addr = address.strip()[:EDMS_QUERY_MAX_CHARS]
    email = mail.strip()[:EDMS_FILTER_NAME_MAX_CHARS]
    ph = phone.strip()[:EDMS_FILTER_NAME_MAX_CHARS]
    idem = idempotency_key.strip()[:EDMS_IDEMPOTENCY_KEY_MAX_CHARS]
    actor = resolve_sed_actor_user_id() or ""
    params: dict[str, object] = {"name": nm, "code": cd}
    if addr:
        params["address"] = addr
    if email:
        params["mail"] = email
    if ph:
        params["phone"] = ph
    if idem:
        params["idempotency_key"] = idem
    if actor:
        params["actor_user_id"] = actor
    return nm, cd, addr, email, ph, idem, actor, params


async def create_correspondent(
    name: str,
    code: str,
    address: str = "",
    mail: str = "",
    phone: str = "",
    idempotency_key: str = "",
) -> dict[str, Any]:
    """Create one SED correspondent (Host must HITL before call)."""
    cfg = config()
    nm, cd, addr, email, ph, idem, actor, params = _trim_create_args(
        name=name,
        code=code,
        address=address,
        mail=mail,
        phone=phone,
        idempotency_key=idempotency_key,
    )
    audit_tool_call(tool="create_correspondent", principal="mcp", params=params, outcome="start")

    if not nm:
        raise ValueError("name is required")
    if not cd:
        raise ValueError("code is required")

    key = correspondent_create_idempotency_key(
        name=nm,
        code=cd,
        idempotency_key=idem,
        actor_user_id=actor,
    )

    async def _once() -> dict[str, Any]:
        if not cfg.live:
            return _stub_create(name=nm, code=cd, params=params)
        return await _live_create(
            cfg=cfg,
            name=nm,
            code=cd,
            address=addr,
            mail=email,
            phone=ph,
        )

    try:
        result = await CORRESPONDENT_CREATE_IDEMPOTENCY.run(key, _once)
        outcome = "replay" if result.get("idempotent_replay") else result.get("status", "ok")
        audit_tool_call(
            tool="create_correspondent",
            principal="user" if cfg.live else "stub",
            params=params,
            outcome=str(outcome),
        )
        return result
    except EdmsClientError as exc:
        audit_tool_call(tool="create_correspondent", principal="user", params=params, outcome=exc.code)
        return as_tool_error(exc)


def _stub_create(*, name: str, code: str, params: dict[str, object]) -> dict[str, Any]:
    """Stub write: never claim SED effect; deny sentinels return structured errors."""
    del params
    if code == _STUB_MISSING_CODE:
        raise EdmsClientError(
            code="sed_not_found",
            message="SED resource not found",
            hint="Verify the create payload",
            status_code=404,
        )
    if code == _STUB_FORBIDDEN_CODE:
        raise EdmsClientError(
            code="sed_forbidden",
            message="SED denied this operation for the user",
            hint="Need CREATE_CORRESPONDENT authority in Канцлер",
            status_code=403,
        )
    return {
        "stub": True,
        "tool": "create_correspondent",
        "name": name,
        "code": code,
        "status": "stub_noop",
        "effect_applied": False,
        "next_steps": ["search_directory", "search_documents"],
    }


async def _live_create(
    *,
    cfg: EdmsAdapterConfig,
    name: str,
    code: str,
    address: str,
    mail: str,
    phone: str,
) -> dict[str, Any]:
    """Live SED create; success only after 2xx + id in body."""
    transport = make_transport(cfg)
    try:
        token = require_live_token(cfg)
        raw = await CorrespondentsClient(transport).create(
            bearer_token=token,
            name=name,
            code=code,
            address=address,
            mail=mail,
            phone=phone,
        )
        corr_id = raw.get("id")
        if corr_id is None:
            raise EdmsClientError(
                code="sed_write_missing_id",
                message="SED create succeeded without correspondent id",
                hint="Inspect SED response; do not invent correspondent_id",
            )
        return {
            "stub": False,
            "tool": "create_correspondent",
            "correspondent_id": str(corr_id),
            "name": truncate_text(raw.get("name") or name, max_chars=cfg.title_max_chars),
            "code": truncate_text(raw.get("code") or code, max_chars=cfg.title_max_chars),
            "status": "created",
            "effect_applied": True,
            "next_steps": ["search_directory", "get_directory_item", "search_documents"],
            "hydrate_hint": (
                "Pass correspondent_id into document fields / search_documents filters; do not re-create the same name+code."
            ),
        }
    finally:
        if owns_transport():
            await transport.aclose()
