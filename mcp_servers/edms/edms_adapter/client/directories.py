# mcp_servers/edms/edms_adapter/client/directories.py

"""Generic GET for SED directory catalogs (SliceDto / list)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from mcp_servers.edms.edms_adapter.client.errors import EdmsClientError
from mcp_servers.edms.edms_adapter.client.normalize import clamp_page_size
from mcp_servers.edms.edms_adapter.client.transport import EdmsTransport
from mcp_servers.edms.edms_adapter.directories.types import DirectoryId, DirectorySpec
from mcp_servers.edms.edms_adapter.models.enums.document_category import DOCUMENT_CATEGORY_VALUES

_EMPLOYEE_DIRS = frozenset({DirectoryId.EMPLOYEES, DirectoryId.EMPLOYEES_FIRED})


def merge_directory_params(
    spec: DirectorySpec,
    *,
    search: str,
    page: int,
    size: int,
    doc_category_const: str,
) -> dict[str, Any]:
    """Merge DirectorySpec.default_query with call args (call wins on page/size/search)."""
    params: dict[str, Any] = dict(spec.default_query)
    if search.strip():
        params["search"] = search.strip()
    params["page"] = max(page, 0)
    params["size"] = clamp_page_size(size, default=20)
    if spec.requires_doc_category:
        cat = doc_category_const.strip().upper()
        if cat not in DOCUMENT_CATEGORY_VALUES:
            raise EdmsClientError(
                code="doc_category_required",
                message="doc_profile requires doc_category_const",
                hint="Pass INTERN|INCOMING|OUTGOING|MEETING|QUESTION|MEETING_QUESTION|APPEAL|CONTRACT|CUSTOM",
                allowed=DOCUMENT_CATEGORY_VALUES,
            )
        params["docCategoryConst"] = cat
    return params


class DirectoriesClient:
    """Thin directory list/search against JavaEdms controllers."""

    def __init__(self, transport: EdmsTransport) -> None:
        self._transport = transport

    async def search(
        self,
        spec: DirectorySpec,
        *,
        bearer_token: str,
        search: str = "",
        page: int = 0,
        size: int = 20,
        doc_category_const: str = "",
        parent_id: str = "",
    ) -> Any:
        """``GET {spec.path}`` or hierarchical child path when ``parent_id`` set."""
        if not spec.wired:
            raise EdmsClientError(
                code="directory_not_wired",
                message=f"Directory {spec.id.value} is not wired to a confirmed SED path",
                hint="Use list_directories; pick a wired catalog",
            )
        if page < 0:
            raise EdmsClientError(
                code="invalid_page",
                message="page must be >= 0",
                hint="Use page=0 for the first page",
            )
        parent = parent_id.strip()
        path = child_path_for_parent(spec, parent) if parent else _normalize_path(spec.path)
        params = merge_directory_params(
            spec,
            search=search,
            page=page,
            size=size,
            doc_category_const=doc_category_const,
        )
        # Child endpoints take parent in the path; keep BasicSearch page/size/search when useful.
        response = await self._transport.request(
            "GET",
            path,
            bearer_token=bearer_token,
            params=_stringify_params(params),
        )
        return response.json()

    async def search_fts_top_by_name(
        self,
        spec: DirectorySpec,
        *,
        bearer_token: str,
        query: str,
    ) -> Any:
        """``GET {detail_base}/fts-name?fts=`` — single top hit (SoT) or raise ``sed_not_found``."""
        if not spec.wired:
            raise EdmsClientError(
                code="directory_not_wired",
                message=f"Directory {spec.id.value} is not wired to a confirmed SED path",
                hint="Use list_directories; pick a wired catalog",
            )
        if not spec.supports_fts_name:
            raise EdmsClientError(
                code="fts_unsupported",
                message=f"directory_id={spec.id.value} has no /fts-name endpoint",
                hint="Use match_mode=list (default) with search=; check list_directories.supports_fts_name",
            )
        q = query.strip()
        if not q:
            raise EdmsClientError(
                code="fts_query_required",
                message="match_mode=fts requires a non-empty search query",
                hint="Pass the exact name extracted from the document/email",
            )
        if spec.id in _EMPLOYEE_DIRS:
            raise EdmsClientError(
                code="use_search_employees",
                message="Employee FTS is via search_employees (SED /fts-lastname), not search_directory",
                hint="Call search_employees with the last name fragment",
            )
        base = detail_base_path(spec)
        response = await self._transport.request(
            "GET",
            f"{_normalize_path(base)}/fts-name",
            bearer_token=bearer_token,
            params={"fts": q},
        )
        return response.json()

    async def get_by_id(
        self,
        spec: DirectorySpec,
        *,
        bearer_token: str,
        item_id: str,
        includes: str = "",
    ) -> Any:
        """``GET {detail_base}/{item_id}`` — employee catalogs redirect to get_employee."""
        if not spec.wired:
            raise EdmsClientError(
                code="directory_not_wired",
                message=f"Directory {spec.id.value} is not wired to a confirmed SED path",
                hint="Use list_directories; pick a wired catalog",
            )
        if spec.id in _EMPLOYEE_DIRS:
            raise EdmsClientError(
                code="use_get_employee",
                message="Employee catalog items hydrate via get_employee(employee_id)",
                hint="Pass the hit id to get_employee — not get_directory_item",
            )
        iid = item_id.strip()
        if not iid:
            raise EdmsClientError(
                code="item_id_required",
                message="item_id is required",
                hint="Take id from search_directory hits",
            )
        base = detail_base_path(spec)
        params: dict[str, Any] = {}
        if includes.strip() and spec.id is DirectoryId.DEPARTMENTS_ROOTS:
            # Department get-by-id accepts Include tokens (FE extended card).
            params["includes"] = [part.strip().upper() for part in includes.split(",") if part.strip()]
        kwargs: dict[str, Any] = {
            "bearer_token": bearer_token,
        }
        if params:
            kwargs["params"] = _stringify_params(params)
        response = await self._transport.request(
            "GET",
            f"{_normalize_path(base)}/{iid}",
            **kwargs,
        )
        return response.json()


def detail_base_path(spec: DirectorySpec) -> str:
    """Map list/search path to get-by-id base (e.g. department/roots → department)."""
    path = spec.path.strip().rstrip("/")
    if path.endswith("/roots"):
        return path[: -len("/roots")]
    if path.endswith("/parents"):
        return path[: -len("/parents")]
    return path


def child_path_for_parent(spec: DirectorySpec, parent_id: str) -> str:
    """Resolve hierarchical child list path for catalogs that support parent drill-down."""
    pid = parent_id.strip()
    if not pid or "*" in pid or "?" in pid:
        raise EdmsClientError(
            code="invalid_parent_id",
            message="parent_id must be an exact id",
            hint="Take parent_id from a prior search_directory hit",
        )
    if spec.id is DirectoryId.SUBJECT_PARENTS:
        return f"/api/subject/parent/{pid}"
    if spec.id is DirectoryId.DEPARTMENTS_ROOTS:
        return f"/api/department/child-departments/{pid}"
    raise EdmsClientError(
        code="parent_id_unsupported",
        message=f"directory_id={spec.id.value} does not support parent_id",
        hint="parent_id is only for subject_parents and departments_roots",
    )


def _normalize_path(path: str) -> str:
    text = path.strip()
    if not text.startswith("/"):
        return f"/{text}"
    return text


def _stringify_params(params: Mapping[str, Any]) -> dict[str, str | int | bool]:
    """httpx-friendly query values (drop Nones)."""
    out: dict[str, str | int | bool] = {}
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, (bool, int)):
            out[key] = value
        else:
            out[key] = str(value)
    return out
