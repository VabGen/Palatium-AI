"""EDMS reference / directory DTOs."""

from __future__ import annotations

import warnings

from mcp_servers.edms.edms_adapter.models.reference.archive import (
    ArchiveFundDto,
    NomenclatureShelvingShelveDto,
    StoragePeriodDto,
)
from mcp_servers.edms.edms_adapter.models.reference.catalog import (
    AdditionalDocumentTypeDto,
    BasicSearchRequest,
    CitizenTypeDto,
    CitizenTypeRequest,
    CurrencyDto,
    DeliveryMethodDto,
    DocumentLanguageDto,
    InvestmentProgramDto,
    OrgDto,
    ReferenceItemDto,
    RegistrationJournalDto,
    SolutionResultDto,
    SubjectDto,
    UnifiedDocumentationSystemDto,
)
from mcp_servers.edms.edms_adapter.models.reference.geo import (
    CityDto,
    CityFilter,
    CityHierarchyDto,
    CountryDto,
    DistrictDto,
    RegionDto,
)
from mcp_servers.edms.edms_adapter.models.reference.setup import (
    ControlTypeRequest,
    GeneralSetupDto,
    RemindersRulesDto,
)
from mcp_servers.edms.edms_adapter.models.reference.subscriber import SubscriberDto
from mcp_servers.edms.edms_adapter.models.reference.typical import (
    TypicalControlPointDto,
    TypicalSummaryDto,
    TypicalSummaryTaskDto,
)

_REBUILD_MODELS: tuple[type, ...] = (
    ReferenceItemDto,
    CityHierarchyDto,
    SubjectDto,
    CountryDto,
    RegionDto,
    DistrictDto,
    CityDto,
    CurrencyDto,
    DeliveryMethodDto,
    ArchiveFundDto,
    NomenclatureShelvingShelveDto,
    StoragePeriodDto,
    RegistrationJournalDto,
    DocumentLanguageDto,
    CitizenTypeDto,
    CitizenTypeRequest,
    BasicSearchRequest,
    CityFilter,
    AdditionalDocumentTypeDto,
    SolutionResultDto,
    UnifiedDocumentationSystemDto,
    OrgDto,
    InvestmentProgramDto,
    SubscriberDto,
    TypicalSummaryDto,
    TypicalSummaryTaskDto,
    TypicalControlPointDto,
    RemindersRulesDto,
    ControlTypeRequest,
)

_types_namespace: dict[str, type] = {cls.__name__: cls for cls in _REBUILD_MODELS}
_incomplete: list[str] = []
for _cls in _REBUILD_MODELS:
    rebuilt = _cls.model_rebuild(_types_namespace=_types_namespace, raise_errors=False)
    if rebuilt is False:
        _incomplete.append(_cls.__name__)
if _incomplete:
    warnings.warn(
        "reference model_rebuild incomplete for: " + ", ".join(sorted(_incomplete)),
        stacklevel=1,
    )
del _types_namespace, _cls, _incomplete, rebuilt

__all__ = [
    "AdditionalDocumentTypeDto",
    "ArchiveFundDto",
    "BasicSearchRequest",
    "CitizenTypeDto",
    "CitizenTypeRequest",
    "CityDto",
    "CityFilter",
    "CityHierarchyDto",
    "ControlTypeRequest",
    "CountryDto",
    "CurrencyDto",
    "DeliveryMethodDto",
    "DistrictDto",
    "DocumentLanguageDto",
    "GeneralSetupDto",
    "InvestmentProgramDto",
    "NomenclatureShelvingShelveDto",
    "OrgDto",
    "ReferenceItemDto",
    "RegionDto",
    "RegistrationJournalDto",
    "RemindersRulesDto",
    "SolutionResultDto",
    "StoragePeriodDto",
    "SubjectDto",
    "SubscriberDto",
    "TypicalControlPointDto",
    "TypicalSummaryDto",
    "TypicalSummaryTaskDto",
    "UnifiedDocumentationSystemDto",
]
