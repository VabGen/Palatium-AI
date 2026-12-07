# src/palatium_ai/domain/mcp/edms_eval.py

"""EDMS eval facade: cases + Host HITL grader (W6).

Case table lives in ``edms_eval_cases`` so the MCP Docker image can import playbook
rows without pulling ``tool_policy`` / ``domain.types``.
"""

from __future__ import annotations

from palatium_ai.domain.mcp.edms_eval_cases import (
    EDMS_EVAL_CASES,
    EdmsBugClass,
    EdmsEvalCase,
    EdmsGradeResult,
    EdmsToolName,
    grade_search_payload,
    grade_tool_selection,
    grade_write_payload,
    playbook_chain_rows,
)
from palatium_ai.domain.mcp.external_schemas import (
    EDMS_ARCHIVE_DOCUMENT_SCHEMA,
    EDMS_ATTACH_DOCUMENT_FILE_SCHEMA,
    EDMS_BPMN_START_AFTER_SCHEMA,
    EDMS_BPMN_START_BEFORE_SCHEMA,
    EDMS_CREATE_CORRESPONDENT_SCHEMA,
    EDMS_CREATE_DOCUMENT_SCHEMA,
    EDMS_FREE_REGISTER_DOCUMENT_SCHEMA,
    EDMS_REGISTER_DOCUMENT_SCHEMA,
)
from palatium_ai.domain.mcp.models import MCPToolDescriptor
from palatium_ai.domain.mcp.tool_policy import (
    requires_interrupt_before_call,
    resolve_platform_pin,
)

__all__ = [
    "EDMS_EVAL_CASES",
    "EdmsBugClass",
    "EdmsEvalCase",
    "EdmsGradeResult",
    "EdmsToolName",
    "grade_host_hitl_for_archive",
    "grade_host_hitl_for_attach_document_file",
    "grade_host_hitl_for_bpmn_start_after",
    "grade_host_hitl_for_bpmn_start_before",
    "grade_host_hitl_for_create_correspondent",
    "grade_host_hitl_for_create_document",
    "grade_host_hitl_for_free_register_document",
    "grade_host_hitl_for_register_document",
    "grade_search_payload",
    "grade_tool_selection",
    "grade_write_payload",
    "playbook_chain_rows",
]


def grade_host_hitl_for_archive() -> EdmsGradeResult:
    """Archive write must interrupt on Host (pin requires_hitl), not MCP preview."""
    descriptor = MCPToolDescriptor(
        name="archive_document",
        description="Archive EDMS document",
        input_schema=EDMS_ARCHIVE_DOCUMENT_SCHEMA,
    )
    pin = resolve_platform_pin(descriptor, server_name="edms")
    if pin is None:
        return EdmsGradeResult(False, "archive pin missing")
    if not pin.requires_hitl or not pin.irreversible:
        return EdmsGradeResult(False, "archive pin must be HITL+irreversible")
    if not requires_interrupt_before_call("write", pin=pin):
        return EdmsGradeResult(False, "archive must interrupt before call")
    return EdmsGradeResult(True, "host_hitl_ok")


def grade_host_hitl_for_create_correspondent() -> EdmsGradeResult:
    """Correspondent create must interrupt on Host (HITL); not irreversible."""
    descriptor = MCPToolDescriptor(
        name="create_correspondent",
        description="Create SED correspondent",
        input_schema=EDMS_CREATE_CORRESPONDENT_SCHEMA,
    )
    pin = resolve_platform_pin(descriptor, server_name="edms")
    if pin is None:
        return EdmsGradeResult(False, "create_correspondent pin missing")
    if not pin.requires_hitl:
        return EdmsGradeResult(False, "create_correspondent pin must require HITL")
    if pin.irreversible:
        return EdmsGradeResult(False, "create_correspondent must not be marked irreversible")
    if not requires_interrupt_before_call("write", pin=pin):
        return EdmsGradeResult(False, "create_correspondent must interrupt before call")
    return EdmsGradeResult(True, "host_hitl_ok")


def grade_host_hitl_for_create_document() -> EdmsGradeResult:
    """Draft document create must interrupt on Host (HITL); not irreversible."""
    descriptor = MCPToolDescriptor(
        name="create_document",
        description="Create SED draft document",
        input_schema=EDMS_CREATE_DOCUMENT_SCHEMA,
    )
    pin = resolve_platform_pin(descriptor, server_name="edms")
    if pin is None:
        return EdmsGradeResult(False, "create_document pin missing")
    if not pin.requires_hitl:
        return EdmsGradeResult(False, "create_document pin must require HITL")
    if pin.irreversible:
        return EdmsGradeResult(False, "create_document must not be marked irreversible")
    if not requires_interrupt_before_call("write", pin=pin):
        return EdmsGradeResult(False, "create_document must interrupt before call")
    return EdmsGradeResult(True, "host_hitl_ok")


def grade_host_hitl_for_attach_document_file() -> EdmsGradeResult:
    """Attachment upload must interrupt on Host (HITL); not irreversible."""
    descriptor = MCPToolDescriptor(
        name="attach_document_file",
        description="Attach file to SED document",
        input_schema=EDMS_ATTACH_DOCUMENT_FILE_SCHEMA,
    )
    pin = resolve_platform_pin(descriptor, server_name="edms")
    if pin is None:
        return EdmsGradeResult(False, "attach_document_file pin missing")
    if not pin.requires_hitl:
        return EdmsGradeResult(False, "attach_document_file pin must require HITL")
    if pin.irreversible:
        return EdmsGradeResult(False, "attach_document_file must not be marked irreversible")
    if not requires_interrupt_before_call("write", pin=pin):
        return EdmsGradeResult(False, "attach_document_file must interrupt before call")
    return EdmsGradeResult(True, "host_hitl_ok")


def grade_host_hitl_for_register_document() -> EdmsGradeResult:
    """Registration assigns official number — HITL + irreversible like archive."""
    descriptor = MCPToolDescriptor(
        name="register_document",
        description="Register SED document",
        input_schema=EDMS_REGISTER_DOCUMENT_SCHEMA,
    )
    pin = resolve_platform_pin(descriptor, server_name="edms")
    if pin is None:
        return EdmsGradeResult(False, "register_document pin missing")
    if not pin.requires_hitl or not pin.irreversible:
        return EdmsGradeResult(False, "register_document pin must be HITL+irreversible")
    if not requires_interrupt_before_call("write", pin=pin):
        return EdmsGradeResult(False, "register_document must interrupt before call")
    return EdmsGradeResult(True, "host_hitl_ok")


def grade_host_hitl_for_free_register_document() -> EdmsGradeResult:
    """Free registration assigns arbitrary number — HITL + irreversible."""
    descriptor = MCPToolDescriptor(
        name="free_register_document",
        description="Free-register SED document",
        input_schema=EDMS_FREE_REGISTER_DOCUMENT_SCHEMA,
    )
    pin = resolve_platform_pin(descriptor, server_name="edms")
    if pin is None:
        return EdmsGradeResult(False, "free_register_document pin missing")
    if not pin.requires_hitl or not pin.irreversible:
        return EdmsGradeResult(False, "free_register_document pin must be HITL+irreversible")
    if not requires_interrupt_before_call("write", pin=pin):
        return EdmsGradeResult(False, "free_register_document must interrupt before call")
    return EdmsGradeResult(True, "host_hitl_ok")


def grade_host_hitl_for_bpmn_start_before() -> EdmsGradeResult:
    """BPMN process move is irreversible — HITL + irreversible."""
    descriptor = MCPToolDescriptor(
        name="bpmn_start_before",
        description="BPMN start-before process move",
        input_schema=EDMS_BPMN_START_BEFORE_SCHEMA,
    )
    pin = resolve_platform_pin(descriptor, server_name="edms")
    if pin is None:
        return EdmsGradeResult(False, "bpmn_start_before pin missing")
    if not pin.requires_hitl or not pin.irreversible:
        return EdmsGradeResult(False, "bpmn_start_before pin must be HITL+irreversible")
    if not requires_interrupt_before_call("write", pin=pin):
        return EdmsGradeResult(False, "bpmn_start_before must interrupt before call")
    return EdmsGradeResult(True, "host_hitl_ok")


def grade_host_hitl_for_bpmn_start_after() -> EdmsGradeResult:
    """BPMN start-after process move is irreversible — HITL + irreversible."""
    descriptor = MCPToolDescriptor(
        name="bpmn_start_after",
        description="BPMN start-after process move",
        input_schema=EDMS_BPMN_START_AFTER_SCHEMA,
    )
    pin = resolve_platform_pin(descriptor, server_name="edms")
    if pin is None:
        return EdmsGradeResult(False, "bpmn_start_after pin missing")
    if not pin.requires_hitl or not pin.irreversible:
        return EdmsGradeResult(False, "bpmn_start_after pin must be HITL+irreversible")
    if not requires_interrupt_before_call("write", pin=pin):
        return EdmsGradeResult(False, "bpmn_start_after must interrupt before call")
    return EdmsGradeResult(True, "host_hitl_ok")
