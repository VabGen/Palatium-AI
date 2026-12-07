# 0030. EDMS MCP — тонкий адаптер Канцлер NEXT (не fat AI MCP)

- **Статус:** accepted
- **Дата:** 2026-12-02
- **Правило-владелец:** 090, 092, 070, 020

## Контекст

Черновик `.cursor/plans/EDMS_MCP_PLAN_FOR_CURSOR.md` предлагал MCP-сервер со слоем OCR/классификации/RAG/извлечения полей РКК и preview→confirm на самом MCP. В репозитории уже есть Host control plane (pins, HITL, JWT `aud=mcp:edms`), platform tools (`read_attachment`, ingest, scanner) и запрет раздувать stub / копипастить junior chat (`edms-ai-assistant`).

## Решение

1. EDMS MCP — **тонкий адаптер** к REST Канцлер NEXT (JavaEdms SoT): tools/resources только для SED I/O.
2. AI (OCR, classify, extract, RAG) — **Host / platform**, не MCP.
3. Запись — Host HITL + `PlatformToolPin` (не preview/confirm внутри MCP).
4. Новая структура: `mcp_servers/edms/edms_adapter/`; `edms_mcp_server.py` — **постоянный** thin entrypoint (`MCP_MODULE`), реализация только в `edms_adapter` (W5 cutover).
5. W1 closed tool set B: `get_current_user`, `search_documents`, `get_document`, `search_employees`, `archive_document`.
6. Optional gateway (`MCP_UPSTREAM_URL` → `mcp-edms`) — pin allowlist only; SED headers forwarded; Host pins remain SoT.

## Рассмотренные альтернативы

- **Fat MCP из черновика** — дублирует Host AI/HITL, смешивает слои как junior God-client; отвергнуто (050/092).
- **Один endpoint = один tool** — раздувает контекст LLM и Tool Proliferation; отвергнуто (AWS/Block 2026 + 050).
- **Наращивать `edms_mcp_server.py`** — запрещено 092.
- **Менять compose `MCP_MODULE` на внутренний `edms_adapter.server`** — ломает стабильный public path; отвергнуто (W5).

## Последствия

- Проще security/audit: один control plane на Host.
- Compose `mcp-edms` передаёт `EDMS_*` (пустой `EDMS_BASE_URL` = stub mode).
- Create RKK / page-context / BPMN — отдельные волны после подтверждения API.
- Документы: `docs/integration/edms/*`; волны — `.cursor/skills/edms-mcp-max-pro/waves.md`.
