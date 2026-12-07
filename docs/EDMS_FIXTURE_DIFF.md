# EDMS fixture diff (recorded vs W1 models)

Models are **not** auto-expanded. Extra recorded fields stay ignored by WireDto.

Пока нет импортированного capture со стенда — разделы ниже **не определены**.

После import из **корня репо** этот файл перезапишется:

```bash
uv run python scripts/edms_capture_import.py <capture.json>
```

Другой cwd → `PYTHONPATH=<repo-root>`, иначе `ModuleNotFoundError: mcp_servers`.
Проверьте глазами `id`/`orgId` на `employee/me` и типы полей до коммита фикстур.
