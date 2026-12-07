from __future__ import annotations

from enum import StrEnum


class DocumentFilterInclude(StrEnum):
    """HTTP ``DocumentFilter.Include`` tokens for ``GET api/document?includes=…``.

    SoT: ``JavaEdms/.../controller/request/DocumentFilter.java`` nested enum.
    Do not invent DAO-only tokens (ATTACHMENT/PROCESS/AUTHOR) — those are not
    accepted on the list HTTP surface; get-by-id hardcodes its own fetch set.
    """

    DOCUMENT_TYPE = "DOCUMENT_TYPE"
    DELIVERY_METHOD = "DELIVERY_METHOD"
    CORRESPONDENT = "CORRESPONDENT"
    RECIPIENT = "RECIPIENT"
    USER_COLOR = "USER_COLOR"
    PRE_NOMENCLATURE_AFFAIRS = "PRE_NOMENCLATURE_AFFAIRS"
    CITIZEN_TYPE = "CITIZEN_TYPE"
    CURRENCY = "CURRENCY"
    PARENT_SUBJECT = "PARENT_SUBJECT"
    REGISTRATION_JOURNAL = "REGISTRATION_JOURNAL"
    SOLUTION_RESULT = "SOLUTION_RESULT"
    ADDITIONAL_DOCUMENT_AND_TYPE = "ADDITIONAL_DOCUMENT_AND_TYPE"
    SOCIAL_GROUP = "SOCIAL_GROUP"


class DocumentFilterIoOption(StrEnum):
    SELF = "SELF"
    IO = "IO"
    SUBORDINATES = "SUBORDINATES"
    SELF_AND_IO = "SELF_AND_IO"
    SUBORDINATES_AND_SELF_AND_IO = "SUBORDINATES_AND_SELF_AND_IO"
