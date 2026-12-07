# src/palatium_ai/domain/turn/__init__.py

"""Состояние хода (SPEC-002): документ, по которому идёт работа, и требования хода.

``TaskState`` — соседний слой: цель сессии (user_goal), не замена ``TurnState``.
"""

from .state import AddressFormality, Requirement, TurnState
from .task_state import TASK_STATE_CONTEXT_KEY, USER_GOAL_MAX_CHARS, Subgoal, TaskState, TaskStatePolicy

__all__ = [
    "TASK_STATE_CONTEXT_KEY",
    "USER_GOAL_MAX_CHARS",
    "AddressFormality",
    "Requirement",
    "Subgoal",
    "TaskState",
    "TaskStatePolicy",
    "TurnState",
]
