# src/palatium_ai/domain/turn/__init__.py

"""Состояние хода (SPEC-002): документ, по которому идёт работа, и требования хода."""

from .state import Requirement, TurnState

__all__ = ["Requirement", "TurnState"]
