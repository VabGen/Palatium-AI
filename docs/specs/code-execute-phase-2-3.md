# Code execute — фазы 2–3 (вне MVP, отдельные PR)

Ссылка: [ADR 0029](../adr/0029-server-python-code-execute.md).

## Фаза 2 — пул one-shot

- Warm pool контейнеров с тем же isolation-контрактом (`network none`, read-only, …).
- Очередь: существующий Postgres SKIP LOCKED + lease + fencing (новый брокер не вводим).
- Метрики: `code_execute_queue_depth`, wait time; backpressure при `CODE_EXECUTE_MAX_CONCURRENT`.
- Ротация image digest без простоя HITL pending (drain + dual-allowlist на TTL карточки).

## Фаза 3 — квоты

- Per-user / per-org concurrent + rate caps (поверх hard concurrency MVP).
- Алерты: denied spikes, timeout/oom rate, queue depth.

## Не в этих фазах (отдельный ADR)

- Egress allow-list, pip, persistent REPL/sessions.
