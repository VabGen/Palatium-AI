# src/palatium_ai/domain/dialog/__init__.py

"""Диалоговый слой: реплики, которые уходят модели (SPEC-003)."""

from .messages import Message, Origin, Role

__all__ = ["Message", "Origin", "Role"]
