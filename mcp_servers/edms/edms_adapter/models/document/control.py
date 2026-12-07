"""Document control / contract / nomenclature / appeal DTOs facade."""

from __future__ import annotations

from mcp_servers.edms.edms_adapter.models.document.control_appeal import (
    DocumentAppealDto,
    RepeatIdenticalAppealDto,
)
from mcp_servers.edms.edms_adapter.models.document.control_contract import (
    ContractControlPointAttachmentDto,
    ContractControlPointDto,
    ContractControlPointFilter,
    ContractControlPointLinkDto,
    ContractControlPointResponsibleDto,
    ContractVersionAttachmentDto,
    ContractVersionInfoDto,
    ControlPointMainFields,
    ControlPointRevisionRequest,
    ControlPointWithPermission,
)
from mcp_servers.edms.edms_adapter.models.document.control_core import (
    ControlDto,
    ControlTypeDto,
)
from mcp_servers.edms.edms_adapter.models.document.control_nomenclature import (
    DocumentPreNomenclatureDto,
    NomenclatureAffairDto,
)

__all__ = [
    "ContractControlPointAttachmentDto",
    "ContractControlPointDto",
    "ContractControlPointFilter",
    "ContractControlPointLinkDto",
    "ContractControlPointResponsibleDto",
    "ContractVersionAttachmentDto",
    "ContractVersionInfoDto",
    "ControlDto",
    "ControlPointMainFields",
    "ControlPointRevisionRequest",
    "ControlPointWithPermission",
    "ControlTypeDto",
    "DocumentAppealDto",
    "DocumentPreNomenclatureDto",
    "NomenclatureAffairDto",
    "RepeatIdenticalAppealDto",
]
