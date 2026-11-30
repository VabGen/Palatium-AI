# src/palatium_ai/domain/types/locale_repair.py

"""How one cosmetic locale-repair pass ended (F1/F2, ``formatter/repair.py``).

Own module rather than an entry in :mod:`palatium_ai.domain.types.axes`: the axis is the
label set of one counter, and the F1/F2 commit must not carry the whole registry (whose
other vocabularies belong to different tasks). ``axes`` re-exports this name, so every
existing import path (``domain.types``, ``domain.policies.types``) keeps working.

The set is closed because the values are the whole decision space of a *cosmetic* repair:
it may fix the language, fail and leave the valid document in place, not run at all
because the turn's hop budget is spent, or be refused because the document carries a block
whose GFM projection is lossy (chart/widget) — rewriting it would cost structure the
repair is not allowed to touch. ``repaired`` is only the first: a repair that ran but did
not reach the requested locale is a failed repair, not a success ("it returned a document"
is true of every outcome and says nothing about the language).
"""

from __future__ import annotations

from typing import Literal

LocaleRepairOutcome = Literal["repaired", "failed_kept_document", "skipped_budget", "skipped_unsupported_block"]

__all__ = ["LocaleRepairOutcome"]
