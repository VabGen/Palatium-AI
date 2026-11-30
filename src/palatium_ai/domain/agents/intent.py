# src/palatium_ai/domain/agents/intent.py

"""Контракты агента IntentClassifier.

Сам выход классификатора (:class:`IntentClassifierOutput`) живёт в
``palatium_ai.domain.types.intent`` — его читают политики, и импорт через этот
пакет тянул бы eager-экспорты ``domain.agents`` (историческая причина lazy
``__getattr__``). Здесь остаются вход/результат задачи и реэкспорт выхода для
совместимости существующих импортов и checkpoint-пути.
"""

from pydantic import BaseModel, Field

from palatium_ai.domain.types import (
    AttachmentModality,
    ContinuationKind,
    IntentClassifierOutput,
    TaskKind,
    UnderspecificationKind,
)

from .contracts import TaskResult

__all__ = [
    "IntentClassifierInput",
    "IntentClassifierOutput",
    "IntentTaskResult",
    "TaskKind",
    "UnderspecificationKind",
]


class IntentClassifierInput(BaseModel):
    """Вход IntentClassifier (текст + continuity hints; history не дампим)."""

    model_config = {"frozen": True}

    task_id: str
    text: str = Field(min_length=1, max_length=32_000)
    continuation_kind: ContinuationKind | None = None
    has_prior_dialog: bool = False
    #: Dialog already holds uploads (turn payload ids). Structural precondition for
    #: ``file_reference="thread_file"`` — a re-read can only target an existing file.
    has_thread_files: bool = False
    #: Files attached to THIS turn (already resolved by the API). Gives the model the
    #: plurality it needs for ``attachment_scope`` without inventing a count (010).
    attachment_count: int = Field(default=0, ge=0)
    #: Modalities present in this turn ("image" / "document"), closed vocabulary.
    attachment_kinds: tuple[AttachmentModality, ...] = ()


class IntentTaskResult(TaskResult):
    """TaskResult с типизированным output для IntentClassifier."""

    output: IntentClassifierOutput | None = None
