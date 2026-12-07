"""Temporary diagnostic plugin: find the test that breaks Settings introspection."""

from __future__ import annotations

import sys

from pydantic import BaseModel
from pydantic.fields import FieldInfo

import palatium_ai.core.config.settings as settings_mod

from palatium_ai.core.config.settings import Settings


def _keys() -> set[str]:
    found: set[str] = set()

    def walk(model: type[BaseModel]) -> None:
        for info in model.model_fields.values():
            annotation = info.annotation
            if isinstance(annotation, type) and issubclass(annotation, BaseModel):
                walk(annotation)
                continue
            alias = info.validation_alias if isinstance(info, FieldInfo) else None
            if isinstance(alias, str):
                found.add(alias)

    walk(Settings)
    return found


_BASE: set[str] | None = None
_SETTINGS_ID = id(Settings)
_SKILLS_MOD_ID = id(sys.modules.get("palatium_ai.core.config.skills"))


def pytest_collection_finish(session: object) -> None:
    global _BASE
    _BASE = _keys()
    print(f"\n[diag] baseline={len(_BASE)} settings_id={_SETTINGS_ID}")


def pytest_runtest_teardown(item: object, nextitem: object) -> None:
    global _BASE
    assert _BASE is not None
    keys = _keys()
    skills_id = id(sys.modules.get("palatium_ai.core.config.skills"))
    settings_id = id(settings_mod.Settings)
    if keys != _BASE or skills_id != _SKILLS_MOD_ID or settings_id != _SETTINGS_ID:
        print(
            f"\n[diag] MUTATED after {getattr(item, 'nodeid', item)}: "
            f"keys {len(_BASE)}->{len(keys)} missing={sorted(_BASE - keys)[:4]} "
            f"settings_id_changed={settings_id != _SETTINGS_ID} "
            f"skills_mod_changed={skills_id != _SKILLS_MOD_ID}",
        )
        sys.stdout.flush()
        _BASE = keys
