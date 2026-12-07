"""EDMS domain enums — Nomenclature & Archive Enums."""

from __future__ import annotations

from enum import StrEnum


class StoreAttribute(StrEnum):
    PERMANENT = "PERMANENT"
    TEMPORARY = "TEMPORARY"
    END_OF_NEED = "END_OF_NEED"
    BY_STAFF = "BY_STAFF"


class StorageType(StrEnum):
    ARCHIVE = "ARCHIVE"
    OPERATIONAL = "OPERATIONAL"


class MethodAssemblyType(StrEnum):
    ED = "ED"
    GD = "GD"
    PAPER = "PAPER"
    IR = "IR"


class GroupByStoragePeriod(StrEnum):
    S_T_UP_TO_10_Y = "S_T_UP_TO_10_Y"
    S_T_OVER_10_Y = "S_T_OVER_10_Y"
    P_S = "P_S"


class YearPostfix(StrEnum):
    YEAR_1 = "год"
    YEAR_2 = "года"
    YEAR_5 = "лет"


class StoragePeriodType(StrEnum):
    NUMERIC = "Числовой"
    PERMANENT = "Постоянно"
    UNTIL_NEEDED = "До минования надобности"
    UNTIL_REPLACED = "До замены новыми"


class NomenclatureStatus(StrEnum):  # Status6
    FORMING = "FORMING"
    COMPLETED = "COMPLETED"
    CLOSED = "CLOSED"
    ARCHIVE = "ARCHIVE"
    DESTROYED = "DESTROYED"


class NomenclatureDepartmentStatus(StrEnum):
    NEW = "NEW"
    SIGNING = "SIGNING"
    SIGNED = "SIGNED"
    AGREEMENT = "AGREEMENT"
    AGREED = "AGREED"
    DELETED = "DELETED"
    CANCEL = "CANCEL"


class SummaryNomenclatureDepartmentStatus(StrEnum):
    DRAFT = "DRAFT"
    NEW = "NEW"
    SIGNING = "SIGNING"
    SIGNED = "SIGNED"
    STATEMENT = "STATEMENT"
    APPROVED = "APPROVED"
    REJECT = "REJECT"
    CANCEL = "CANCEL"


class DestructionActStatus(StrEnum):
    NEW = "NEW"
    AGREEMENT = "AGREEMENT"
    AGREED = "AGREED"
    SIGNING = "SIGNING"
    SIGNED = "SIGNED"
    STATEMENT = "STATEMENT"
    APPROVED = "APPROVED"
    CANCEL = "CANCEL"


class AcceptanceInventoryStatus(StrEnum):
    NEW = "NEW"
    SIGNING = "SIGNING"
    SIGNED = "SIGNED"
    STATEMENT = "STATEMENT"
    APPROVED = "APPROVED"
    AGREEMENT = "AGREEMENT"
    AGREED = "AGREED"
    REJECT = "REJECT"
    CANCEL = "CANCEL"


class NomenclatureType(StrEnum):
    MAIN = "MAIN"
    ADDITIONAL = "ADDITIONAL"


class ExpertiseType(StrEnum):
    EPK = "EPK"
    CEK = "CEK"
    EK = "EK"
