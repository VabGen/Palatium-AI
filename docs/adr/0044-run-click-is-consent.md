# 0044. Run-клик в Python-фенсе — это и есть согласие

- **Статус:** accepted (решение владельца, чат 2026-12-07)
- **Дата:** 2026-12-07
- **Уточняет:** [0029](0029-server-python-code-execute.md) (не отменяет песочницу и её лимиты)
- **Правило-владелец:** 020 (HITL/security), 030 (agent contracts)

## Контекст

ADR 0029 сделал Run двухшаговым: клик «Запустить» в Smart Code Block минтил
HITL-карточку `mcp_tool_approval` (risk `high`, side_effect `write`), и только
approve во второй карточке запускал песочницу. На практике пользователь нажимал
«Запустить», получал «Нужно ваше разрешение — Запустить Python?» и должен был
подтвердить то же самое второй раз. Владелец продукта зафиксировал: повторное
подтверждение того же намерения — лишний шаг; клик Run должен запускать код, а
результат — сразу появляться в ответе.

При этом нельзя потерять то, что давала карточка: привязку approve к
`code_sha256`, TTL pending, owner/RLS-гейт вложений, изоляцию и лимиты песочницы,
санитайз потоков, идемпотентность и аудит. И нельзя молча отключить step-up (MFA):
это не «лишний клик», а повторная аутентификация.

## Решение

1. Новый путь `POST /api/code-execute/execute` → `CodeExecuteService.run_now`.
   Клик Run и есть согласие: сервис валидирует запрос, кладёт pending payload под
   тот же TTL, пишет в аудит `code_execute_user_click_approved`
   (`task_id`, `code_sha256`, `user_id`, `org_id`, `attachment_count`,
   `approval_source=user_run_click` — без кода и файлов) и вызывает тот же
   `execute_after_approval`, что и карточный approve.
2. Карточка на этом пути **не минтится** и в ленту не попадает. Ветка
   `POST /api/code-execute/run` (карточка) остаётся для вызовов без клика и как
   fallback для step-up.
3. Ответ `/execute` — `CodeExecuteRunView`: `outcome`, `exit_code`, `stdout`,
   `stderr`, `task_id`, `job_id` и готовый `ContentDocument` из того же
   маппера, которым пользуется approve-резюм (`code_execute_result_document`).
   Второй рендерер не вводится.
4. **Step-up fail-closed.** Если деплой требует MFA для high-risk approve
   (`step_up_required`, по умолчанию staging/production), `run_now` отказывает
   до любой записи (`CodeExecuteStepUpRequiredError` → 409
   `code_execute_step_up_required`), клиент открывает карточку и проводит
   step-up. В local/dev (`hmac_stub`, step-up off) клик исполняется сразу.

## Что НЕ ослаблено

| Инвариант 0029 | Состояние |
|---|---|
| Изоляция: rootless, read-only rootfs, network none, cap_drop ALL, no-new-privileges, лимиты CPU/RAM/PIDs/времени | без изменений (`docker_runner`, `docker_create_kwargs`) |
| `code_sha256` bind: исполняется только тот код, что заапрувлен | без изменений (`execute_after_approval` сверяет хеш) |
| TTL pending = TTL approve; reject/expire не исполняют | без изменений (`CODE_EXECUTE_HITL_TTL_SECONDS`) |
| Owner gate вложений + read-only копии в `/work/in` | без изменений (`AttachmentOwnerGate`) |
| stdout/stderr/artifacts: UNTRUSTED envelope + sanitize + cap | без изменений |
| Kill-switch `CODE_EXECUTE_ENABLED=false` | без изменений |
| Coder **не** получает `mcp:platform.code_execute` | без изменений (пин `requires_hitl=True` остаётся) |
| Аудит approve | сохраняется: событие клика вместо `hitl_tool_approval_created` |
| Step-up / MFA на high-risk approve | сохраняется: путь карточки, 409 на клик-путь |

## Отклонённые альтернативы

- **Клиент сразу отправляет approve после минтинга карточки** — это подделка
  человеческого клика в интерфейсе; аудит перестаёт что-либо доказывать.
- **Кликать «Запустить», но убрать pending/аудит** — исполнение без привязки к
  хешу и без следа согласия.
- **Убрать step-up вместе с карточкой** — снятие MFA с произвольного исполнения
  кода; step-up остаётся на карточном пути.
- **Короче TTL вместо второго подтверждения** — не отвечает на вопрос «почему
  два раза», только сокращает окно.

## Последствия

- Run в local/dev = одно нажатие → результат в чате.
- В staging/production с step-up Run = клик → карточка → MFA-подтверждение;
  это ожидаемое поведение, а не регрессия.
- Метрики исходов песочницы не менялись; менялся только вход в исполнение.
