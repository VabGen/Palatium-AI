# 0029. Серверное исполнение Python только через HITL-bound sandbox

- **Статус:** proposed
- **Дата:** 2026-12-01
- **Уточнено:** [0044](0044-run-click-is-consent.md) — Run-клик пользователя сам является
  согласием; карточка минтится только когда деплой требует step-up (MFA).
- **Правило-владелец:** 020 (HITL/security), 030 (agent contracts), 000 (architecture), 070 (MCP pins)

## Контекст

Пользователю нужен Run для Python в Smart Code Block. Coder сегодня draft-only
(`requires_sandbox_exec` без runtime). HTML Preview в iframe не переносится на
Python: произвольный код по 020 требует HITL и изоляции. Pyodide в браузере
ускоряет демо, но не закрывает серверный SoT и не даёт единого контроля
вложений/аудита.

## Решение владельца (MVP defaults)

Зафиксировано для первой поставки (можно ужесточить без смены ADR; ослабление —
новый ADR):

| Параметр | Значение |
|---|---|
| Хостинг runner | тот же docker-compose profile (`code-execute-runner`), отдельный контейнер |
| Timeout | 10 s wall-clock |
| RAM | 512 MiB (`memory-swap` = memory) |
| CPU | 1.0 |
| PIDs | 64 |
| stdout/stderr cap | 64 KiB combined |
| artifacts cap | 2 MiB total |
| HITL TTL | 5 min (card ≡ pending payload) |
| Kill-switch | `CODE_EXECUTE_ENABLED` default **false** |
| Step-up | да: `risk_tier=high` → существующий step-up порог `mcp_tool_approval` |
| Образ | digest-pinned; owner = platform team; CVE SLA = 7 дней на HIGH/CRITICAL |
| UI | Run только user-click в CodeView (не свободный tool-call coder) |
| Пакеты | stdlib + numpy/pandas (версии в образе); без pip/сети |

## Решение

1. Исполнение — отдельный one-shot контейнер (rootless / user-ns, read-only rootfs,
   tmpfs `/work`, network none, cap_drop ALL, no-new-privileges, seccomp/AppArmor,
   лимиты CPU/RAM/PIDs/диска/времени). Runner **вне** процесса API.
2. MCP-пин `mcp:platform.code_execute` с `requires_hitl=True`, `risk_tier=high`.
   Coder **не** получает инструмент в `allowed_tools`; запуск — HITL-сервисный путь
   (user Run → approve).
3. HITL-карточка показывает код, входные `attachment_id`, лимиты; approve связан с
   `code_sha256`; TTL card ≡ TTL pending payload; reject/expire не исполняют;
   повторный approve идемпотентен (один job / fencing).
4. Вложения — только явно выбранные, RLS/owner check, read-only копии в `/work/in`.
5. Образ: stdlib + зафиксированные numpy/pandas (digest); без pip/сети в runtime.
6. stdout/stderr/artifacts — UNTRUSTED envelope + secret/PII sanitize + size cap.
7. Метрики исходов закрытым enum; audit без содержимого кода/файлов.

## Отклонённые альтернативы

- **Pyodide-only** — нет серверного контроля вложений/квот; расходится с ADR 0009
  «готовность песочницы».
- **exec в процессе API** — общая судьба с секретами и FS API; запрещено.
- **Свободный tool-call coder → code_execute** — обход явного user intent; coder
  остаётся draft-only.
- **pip/сеть в v1** — поверхность атаки и недетерминизм образа; отдельный ADR.

## Фазы после MVP (отдельные PR / ADR)

1. **Пул** one-shot контейнеров + backpressure очереди.
2. **Квоты** per-user/org concurrent + rate.
3. **Позже отдельным ADR:** сеть (egress allow-list), pip, persistent sessions/REPL.

## Последствия

- Нужны runner-сервис, образ, пин, HITL UI Run, метрики, красные isolation-тесты.
- Новые env-ключи — только вместе со всеми env-шаблонами (parity).
- Сеть, pip, persistent sessions — следующие ADR, не расширение этого молча.

## Staging вложений и remote runner (MVP+)

- Owner gate + blob copy → host staging dir; Engine injects via `put_archive` into
  `/work/in` (bind of API-tmp paths is nest-invisible). CLI still uses `:ro` binds.
- `CODE_EXECUTE_RUNNER_URL` nonempty → API uses `HttpCodeSandboxRunner` (no local
  docker.sock). Remote ASGI: `palatium_ai.infrastructure.code_execute.http_runner_app`.
- Live escape suite: `tests/live/test_code_execute_docker_escape.py`
  (`PALATIUM_CODE_EXECUTE_LIVE=1`, marker `code_execute_live`).
