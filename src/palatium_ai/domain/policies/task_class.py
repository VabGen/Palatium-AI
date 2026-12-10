# src/palatium_ai/domain/policies/task_class.py

"""P9 C2/C3 — what the ``task_class`` axis is allowed to change.

The axis is a *decision*, not a route: ``TaskKind`` still routes. This policy is the single
place that answers "may a branch trust the label?" so routing, the value filter and the
formatter cannot each invent their own threshold.

Rules (owner 2026-12-10):
- Below ``TASK_CLASS_MIN_CONFIDENCE`` the label is ignored — the turn takes the safe
  general path (source-verified answer). It is never turned into a refusal: a classifier
  mistake must not cost the user an answer.
- Strict field-value checking (C3/P4) exists for ``extraction`` only. Analysis, retelling,
  legal check, comparison, draft, transformation and general tasks are answered by the
  model; a quoted value that is absent from the source is excised from the text (C1), the
  rest of the answer survives.
"""

from __future__ import annotations

from palatium_ai.domain.types.axes import (
    TASK_CLASS_DEFAULT,
    TASK_CLASS_MIN_CONFIDENCE,
    TaskClass,
)


class TaskClassPolicy:
    """Closed-set policy for the task class axis; no I/O, no model calls."""

    @staticmethod
    def effective(task_class: TaskClass, confidence: float) -> TaskClass:
        """The class a branch may act on; untrusted confidence collapses to the default."""
        if confidence < TASK_CLASS_MIN_CONFIDENCE:
            return TASK_CLASS_DEFAULT
        return task_class

    @classmethod
    def is_strict_extraction(cls, task_class: TaskClass, confidence: float) -> bool:
        """Only a trusted ``extraction`` may check every quoted value against the source."""
        return cls.effective(task_class, confidence) == "extraction"

    @staticmethod
    def is_dialog_meta(task_class: TaskClass, confidence: float) -> bool:
        """Complaint/meta turns read the dialog, not a document (§C8)."""
        return confidence >= TASK_CLASS_MIN_CONFIDENCE and task_class in {"complaint", "meta_question"}


__all__ = ["TaskClassPolicy"]
