# mcp_servers/gateway/pin_allowlist.py

"""Pin allowlist for MCP gateway (must match Host PlatformToolPin names).

Platform is never proxied — Host executes via in-process PlatformToolHandler.
``MCP_UPSTREAM_URL`` points at the EDMS/analytics adapter (W5); gateway only
filters tool names — no invented Канцлер contracts here (090).
"""

from __future__ import annotations

# Keep in sync with domain PlatformToolPin keys (tests/unit/test_mcp_gateway.py).
GATEWAY_PINNED_TOOLS: dict[str, frozenset[str]] = {
    "edms": frozenset(
        {
            "get_current_user",
            "search_documents",
            "get_document",
            "search_employees",
            "get_employee",
            "list_directories",
            "search_directory",
            "get_directory_item",
            "list_document_attachments",
            "download_document_attachment",
            "search_tasks",
            "get_task",
            "list_document_tasks",
            "list_related_documents",
            "get_document_process_summary",
            "list_document_facets",
            "list_recent_documents",
            "list_saved_search_filters",
            "list_custom_views",
            "get_saved_search_filter",
            "list_document_recipients",
            "list_document_introductions",
            "list_document_additional_documents",
            "list_document_comments",
            "list_department_employees",
            "get_my_work_stats",
            "get_my_queue_counts",
            "archive_document",
            "create_correspondent",
            "create_document",
            "attach_document_file",
            "register_document",
            "free_register_document",
            "bpmn_start_before",
            "bpmn_start_after",
        }
    ),
    "analytics": frozenset({"get_sales_metrics"}),
}

GATEWAY_SERVERS: frozenset[str] = frozenset(GATEWAY_PINNED_TOOLS)


def allowlist_for(server_name: str) -> frozenset[str]:
    """Return pinned tool names for a gateway server or raise."""
    try:
        return GATEWAY_PINNED_TOOLS[server_name]
    except KeyError as exc:
        raise ValueError(f"MCP gateway does not proxy server {server_name!r}; allowed: {sorted(GATEWAY_SERVERS)}") from exc
