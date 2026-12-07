# mcp_servers/edms/edms_adapter/models/enums/doc_archive.py

"""Archive slice for full-search ``docInArchive`` query param."""

from __future__ import annotations

from typing import Literal

# Java ``eu.iba.edms.report.common.DocArchiveStatus`` source absent in tree;
# FE SoT: frontend/src/constants/content/directories/filter/docArchiveFilter.js:1-12
DocArchiveStatus = Literal["BASE", "ARCHIVE", "ALL"]

DOC_ARCHIVE_STATUS_VALUES: tuple[DocArchiveStatus, ...] = ("BASE", "ARCHIVE", "ALL")
