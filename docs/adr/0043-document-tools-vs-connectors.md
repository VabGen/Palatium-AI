# 0043. Документные инструменты и коннекторы — два разных трека

- **Статус:** proposed — контракт на реализацию, приёмка владельца не пройдена
- **Дата:** 2026-12-07
- **Правило-владелец:** [077-quality-gates](../../.cursor/rules/077-quality-gates.mdc),
  [020-attachments](../../.cursor/rules/020-attachments.mdc)
- **Уточняет:** [0018](0018-docx-export-parity.md) (паритет носителей),
  [0029](0029-server-python-code-execute.md) (песочница), [0040](0040-generated-document-attachments.md)
  (сгенерированный файл — attachment), [0041](0041-xlsx-export-and-chart-raster.md) (XLSX и растровые графики)
- **Основано на:** `domain/ports/attachment_connector.py`, `infrastructure/export/*`,
  `infrastructure/code_execute/*`, `mcp_servers/gateway/*`, `web/src/mocks/pluginsCatalog.ts`

## Контекст

Владелец просит паритет с меню Kimi и «полное форматирование» ответа в Word/Excel/PDF.
В Kimi восемь строк этого меню — **два разных механизма**, и смешивать их нельзя:

| Строка Kimi | Что это на самом деле |
|---|---|
| PDF document tool, Excel Advanced spreadsheet work, Word editing tool | файловые инструменты: генерация/правка документа и выдача файла |
| Gmail, Google Calendar, Google Drive, Outlook, Email (multi-account) | внешние коннекторы: OAuth-доступ к чужому сервису |

Файловые инструменты в Kimi работают через исполнение кода в песочнице
(`docs/kimi-knowledge/showcases/sheets.md` — «native Excel charts linked to cells»,
формулы, несколько листов). Коннекторы — обычные OAuth-интеграции.

В нашем репозитории на 2026-12-07:

1. Рендерер ответа в PDF/DOCX/XLSX уже есть и един для трёх носителей
   (`infrastructure/export/{pdf,docx,xlsx}.py`, ADR-0018/0041).
2. Экспорт доступен **только кнопкой UI**: `POST /api/documents/export/{format}` →
   `register_generated` (`presentation/api/routers/documents.py:350`). Инструмента,
   которым модель сама отдаёт файл, нет.
3. Песочница `platform.code_execute` (ADR-0029) возвращает `stdout`/`stderr` и
   **метаданные** артефактов без тел файлов (`domain/code_execute/types.py:29-37`,
   `infrastructure/mcp/code_execute_tool_ops.py:59-73`), а образ содержит только
   numpy/pandas (`deploy/code-execute/Dockerfile`). Файл из песочницы сейчас получить нельзя.
4. Коннекторы осознанно отложены: `domain/ports/attachment_connector.py:1-10`
   («Cloud connectors (Drive/SharePoint) stay deferred until tenant ACL + EDMS MCP»),
   реализация — `DisabledAttachmentConnector`.
5. Каталог плагинов во фронте — мок: `web/src/mocks/pluginsCatalog.ts`
   («Mock marketplace — UI only until backend lands»), но id уже те,
   что просит владелец: `pdf`, `excel`, `word`, `gmail`, `calendar`, `drive`, `outlook`, `email`.

## Решение

### Трек A — документные инструменты: наша продуктовая функция, плагин не нужен

Плагин нужен там, где ответ зависит от **чужого** сервиса. Формат ответа — наша
собственность: `ContentDocument` уже типизирован, носители уже написаны. Значит
«полное форматирование» — это три недостающих звена, а не установка плагина:

- **A1. Печатный вид.** A4/поля, повтор шапки таблицы, фон врезки и кода, формат
  чисел и параметры печати листа, нумерация страниц PDF. Сделано в этой итерации
  (`tests/unit/test_export_formatting.py`).
- **A2. «Попросил формат → получил файл».** Детерминированный шаг после Formatter:
  если пользователь назвал носитель, сервер сам рендерит и регистрирует файл
  (`register_generated`, `origin="generated"`). Решение принимает сервер по тексту
  запроса, не LLM: экспорт — не творческий акт. Новый MCP-tool здесь не нужен и
  вреден — tool вызывается до того, как финальный `ContentDocument` существует.
- **A3. Правка/конвертация чужого файла** (`docx → pdf`, «переформатируй мой Word»):
  parse (уже есть на чтении: `infrastructure/preview/*`, `infrastructure/parsing`) →
  `ContentDocument` → рендер. Ограничение называем явно: конвертация сохраняет
  **содержание и структуру**, а не авторскую вёрстку исходника.

Песочница для A2/A3 не нужна: нужные библиотеки (`fpdf2`, `python-docx`, `openpyxl`)
уже core-зависимости (ADR-0039/0041). Тянуть их в sandbox-образ — лишняя
поверхность атаки и +размер образа.

### Трек B — коннекторы: внешние сервисы, OAuth, fail-closed

Каждый коннектор — отдельный MCP-сервер за gateway (`mcp_servers/gateway/`), с
пином на **каждый** tool (`domain/mcp/tool_policy.py`, `PlatformToolPin`):
`readOnly` не доверяем, fingerprint схемы обязателен. Правила:

| Правило | Почему |
|---|---|
| Read-tools (`list_*`, `get_*`, `search_*`) — без HITL | чтение не меняет чужой мир |
| Write-tools (`send_*`, `create_*`, `update_*`, `delete_*`) — HITL-карта + `irreversible` | письмо нельзя «отменить» после отправки |
| Токены per-user/per-org, refresh-токен шифруется, scope минимальный | чужой ящик — это PII и чужие полномочия |
| Без OAuth-конфигурации коннектор `unavailable` с причиной | UI не должен притворяться установленным |
| Тело письма/вложения не попадают в логи и трассы | whitelist полей, как у транскриптов |

`build_gateway` сейчас принимает только `edms|analytics`
(`mcp_servers/gateway/gateway_mcp_server.py:55-57`). Расширение списка — часть
слайса коннектора, вместе с allowlist пинов, а не «заодно».

### Восемь инструментов

| # | Инструмент | Трек | Что нужно |
|---|---|---|---|
| 1 | PDF document tool | A | A1 (есть), A3: parse PDF → `ContentDocument`; merge/split — отдельные операции |
| 2 | Excel Advanced spreadsheet work | A | A1 (есть), формулы/несколько листов — расширение `xlsx.py` вместе с `ContentDocument` |
| 3 | Word editing tool | A | A1 (есть), A3: docx → `ContentDocument` (parse уже читает docx для превью) |
| 4 | Gmail management tool | B | Google OAuth client, Gmail API scope |
| 5 | Google Calendar tool | B | тот же OAuth client, Calendar API scope |
| 6 | Google Drive tool | B | тот же OAuth client, Drive scope; импорт файла = `AttachmentConnectorPort` |
| 7 | Outlook mail tools | B | Entra ID app registration, Graph `Mail.*` |
| 8 | Email tool (multi-account) | B | IMAP/SMTP на ящик; пароль/токен шифруется, не в env |

## Слайсы (один PR = один слайс)

- **S1** — печатный вид выгрузок. *Сделано в этой итерации.*
- **S2** — A2: сервер сам отдаёт файл, когда носитель назван в запросе; ключ в
  payload аддитивный, старые клиенты его не читают. *Сделано:* носитель решает
  `domain/content/export_request.py`, рендерит `AnswerExportService`, файл
  регистрируется в треде (`tests/golden/test_requested_carrier_is_a_file.py`).
- **S3** — реестр коннекторов: типизированный каталог + `GET /api/plugins` +
  статусы `installed|available|unavailable(reason)` (в S4.0 заменены на
  `admin_configured` + `connection` + `action`: одного флага не хватало, чтобы отличить
  «не настроен админ» от «пользователь не входил»); фронт перестаёт читать мок.
  *Сделано:* `domain/integrations/catalog.py` (каталог восьми инструментов, ключи и
  scope у каждого коннектора), `presentation/api/routers/plugins.py` (статус из
  `MCPRegistry.list_servers()`), `web/src/lib/pluginCatalog.ts` +
  `usePluginCatalog.ts`, витрина/поповер/`+`-меню читают API; мок
  `web/src/mocks/pluginsCatalog.ts` удалён.
- **S3.1** — действия витрины: кнопка обязана делать то, что обещает.
  *Сделано:* разделы и вкладки рельса без карточек не рисуются (пустой заголовок
  читался как сломанная вёрстка); «Использовать» у документного инструмента кладёт
  в composer просьбу с глаголом доставки (`web/src/lib/pluginPrompt.ts` совпадает
  по словарю с `requested_carriers`), у коннектора — ведёт в чат; «Установить»
  открывает диалог требований (`web/src/components/PluginInstallDialog.tsx`):
  недостающие ключи с копированием, scope провайдера и «Проверить снова», который
  перечитывает `GET /api/plugins`. Ввод секретов в UI не появился: это по-прежнему
  блокер S3, и диалог говорит об этом прямо, а не обещает установку.
- **S4** — Google: Drive (read) → Gmail (read, затем send за HITL) → Calendar.
- **S4.4** — фильтр инструментов коннектора по `user_id` + HITL на запись (см. ниже).
- **S4.5** — структурное действие «Подключить» в ответе: `open_plugins` в
  `ContentDocument` + рендер на фронтенде. Ответ S4.4 называет раздел словами; ссылки
  в прозе нет, пока нет контракта action-блоков (известный шов).
- **S5** — Microsoft Graph: Outlook mail/calendar.
- **S6** — IMAP/SMTP мультиящик.

## Решение по секретам и подключению (принято владельцем, 2026-12-07)

Блокер S3 «где хранить секреты» закрыт. Модель — три состояния карточки, и они не
смешиваются:

1. **Документные инструменты (PDF/Excel/Word)** — всегда `installed`, авторизации нет.
   «Использовать» кладёт в composer просьбу о носителе (S3.1).
2. **Коннекторы с OAuth (Gmail, Calendar, Drive, Outlook)** — двухуровневая настройка:
   - OAuth-клиент (`GOOGLE_OAUTH_CLIENT_ID/SECRET/REDIRECT_URI`, `MS_GRAPH_*`) задаёт
     **администратор в env**. Нет клиента → карточка `unavailable` с текстом
     «Недоступно, обратитесь к администратору» (не «Установить»).
   - Клиент есть → карточка предлагает **«Войти»**: пользователь проходит OAuth у
     провайдера, токены (access/refresh) шифруются и лежат в секрет-сторе **по user id**,
     не в env и не в профиле.
   - Токен есть и валиден → `installed`, кнопка «Использовать».
3. **Email (IMAP/SMTP)** — отдельная форма учётных данных ящика (host/port/login/
   пароль-приложения) с тем же шифрованием и той же привязкой к user id.

Следствия, которые нельзя обойти:

- Отзыв и переподключение — операции пользователя (`GET /api/connectors`,
  `POST /api/connectors/{id}/connect`, `DELETE /api/connectors/{id}/connection`), а не
  администратора.
- Токен в логах/трейсах запрещён: пишем только `connector_id` и статус.
- Write-инструменты коннектора (send mail, create event) требуют approved HITL-claim —
  подключение аккаунта не является разрешением на запись.
- `GET /api/plugins` перестаёт быть одним флагом `installed`: нужны `admin_configured`
  и `connection: not_connected|connected|expired` — иначе UI снова начнёт обещать
  несуществующее.

### Слайсы S4–S6 после решения

- **S4.0** — состояния карточки: `admin_configured` из env, `connection` из
  per-user хранилища связей; UI получает три кнопки вместо одной. Без OAuth-обмена.
  *Сделано (2026-12-07):*
  - `domain/integrations/connection.py` — `PluginConnection` (`status`, `connected_at`,
    `expires_at`, `scopes`, `secret_ref`) и `effective_state(now)`: `connected` с
    прошедшим `expires_at` читается как `expired`.
  - `domain/integrations/catalog.py` — `admin_configured: bool | None` (**`None` у Email:
    администратора там нет, форму заполняет пользователь**), `connection`, и
    `plugin_action(...)` — единственное место таблицы состояний:
    `false` → `unavailable`, `not_connected` → `sign_in`, `connected` → `use`,
    `expired` → `reconnect`, плюс `connect_account` для ящика.
  - `core/config/connectors.py` — `GOOGLE_OAUTH_*`, `MS_GRAPH_*` (`SecretStr`, пусто =
    не задано). В S4.0 `admin_configured` требовал **обе** половины: клиент в env **и**
    зарегистрированный MCP-сервер; клиент без сервера давал «Недоступно». S4.1 это
    развёл (`admin_configured` — клиент, `tools_ready` — сервер): вход возможен раньше
    сервера, иначе пользователь не может ничего сделать в ожидании публикации.
  - миграция `v3w4x5y6z7a8`: `palatium_ai.plugin_connections` с FORCE RLS по
    `palatium.user_id`, CHECK на закрытый словарь статусов, PK `(user_id, plugin_id)`.
    Токенов в таблице нет — только `secret_ref` из секрет-стора (пишет S4.1), поэтому
    схема не потребует второй миграции под токены.
  - **S4.1 переименовала таблицу в `user_connections`** (миграция `x5y6z7a8b9c0`):
    «plugin_connections» читалось как связи плагинов вообще, хотя это личный аккаунт
    пользователя. Та же PK `(user_id, plugin_id)`, плюс `account_label` (адрес из OIDC
    userinfo) и `last_error` (машинный код отказа, например `refresh_rejected`).
  - репозиторий **только читает**: в S4.0 нет продового пути, который сделал бы связь
    `connected`; состояние появляется лишь в тестовой фикстуре
    (`tests/integration/test_plugin_connections_postgres.py`: изоляция A/B, `WITH CHECK`
    на чужого владельца, CHECK статуса, истёкший `expires_at`).
  - `GET /api/plugins` отдаёт `admin_configured`, `connection`, `action`; имена
    env-ключей видит **только администратор** — остальным список вырезается, а карточка
    говорит «Настраивает администратор развёртывания». Поля ящика (IMAP/SMTP) остаются
    пользователю: он их и вводит.
  - фронт: одна кнопка с состоянием (`plugins.use|signIn|connectAccount|reconnect|
    unavailable`), «Недоступно» выключена, «Войти»/«Переподключить» открывают диалог
    со scope и причиной. Вход у провайдера в этой сборке не включён, и диалог это
    говорит прямо, вместо кнопки, которая ничего не делает.
- **S4.1** — OAuth Google (authorize/callback, state/PKCE, шифрование токенов,
  `disconnect`), затем вызов read-инструмента Drive через MCP.
  *Сделано (2026-12-08) — вход у провайдера из UI, без env для пользователя:*
  - `domain/integrations/oauth.py` — чистый OAuth: `authorize_url` (`S256`,
    фиксированный порядок параметров, `access_type=offline`/`prompt=consent` у Google,
    `offline_access` у Entra), `token_request_form`, `parse_token_response`
    (`error` в теле — отказ, `token_type` только bearer), `connection_expires_at`
    (срок связи = срок refresh token).
  - `core/security/connector_secret_box.py` — AES-256-GCM, ключ из
    `CONNECTORS_SECRET_KEY` через HKDF-SHA256, AAD `user_id:plugin_id`; формат
    `v1.<nonce>.<ciphertext>`. Без ключа `begin` не начинается
    (`ConnectorNotReadyError`): незашифрованный токен в базе хуже отказа.
  - миграция `w4x5y6z7a8b9`: `palatium_ai.connector_secrets` (`(user_id, secret_ref)`
    PK, `ciphertext`, `key_version >= 1`, `FORCE RLS` + fail-closed предикат).
  - `presentation/api/routers/connectors.py`: `POST /{id}/connect` (Bearer → URL
    согласия + HttpOnly-cookie с **отпечатком** state), `GET /{provider}/callback`
    (public: браузерная навигация без Bearer; скоуп берётся из одноразового state,
    cookie защищает от пересылки ссылки), `DELETE /{id}/connection` (идемпотентно).
    Callback отдаёт только машинный статус `connected|denied|invalid|failed` —
    текст провайдера в URL не попадает. Отключение сначала отзывает токен у провайдера
    (`GOOGLE_REVOKE_ENDPOINT`), потом удаляет шифротекст и строку связи.
  - подпись аккаунта: после обмена кода `ConnectorOAuthService.complete` спрашивает
    OIDC userinfo (`openid email`) и пишет `account_label`; недоступность userinfo не
    валит вход — связь остаётся без подписи, а не без токена.
  - `access_token()` обновляет access token по refresh token сам; отказ провайдера
    (`invalid_grant`/`refresh_rejected`) переводит связь в `expired` с `last_error`,
    а не оставляет `connected` со сломанным доступом.
  - state — `connectors:oauth_state:<sha256>` в Redis, `GETDEL` (повтор не проходит),
    TTL `CONNECTORS_OAUTH_STATE_TTL_SECONDS`.
  - `ConnectorOAuthService.complete` пишет секрет **до** строки связи и удаляет его,
    если запись связи упала: витрина не должна увидеть `connected` без токенов.
  - фронт: «Войти» вызывает `POST /connect` и уходит на `authorize_url`; возврат
    читает `?connector=<id>&connector_status=<status>`, показывает тост и снимает
    параметры из адреса, чтобы F5 не повторил «подключено».
  - **Изменение S4.0:** `admin_configured` теперь означает только OAuth-клиент
    администратора; опубликован ли MCP-сервер — отдельный факт `tools_ready`.
    Смешивать их значило запирать вход до появления сервера; `connected` без сервера
    даёт `unavailable/reason=tool_not_published`, но связь сохраняется и станет
    `use` без повторного согласия.
  - решение «callback — public endpoint» записано в `AuthMiddleware`
    (`_PUBLIC_OAUTH_CALLBACK`) и проверено `tests/unit/test_api_auth_week0.py`.
- **S4.4** — набор инструментов коннектора по `user_id` сессии + HITL на запись.
  *Сделано (2026-12-08):*
  - правило доступа — домен `domain/integrations/tool_access.py`: строка каталога
    (`action == "use"`) открывает инструменты, остальные строки дают машинный код
    `connector_not_connected | connector_expired | connector_not_configured |
    connector_unavailable`; порт — `domain/ports/connector_access.py`, чтение связей —
    application-сервис `application/services/connector_tool_access.py` (пустой `user_id` →
    всё закрыто и в БД не ходим; падение хранилища → `connector_unavailable`, текст
    исключения не логируется);
  - фильтр стоит на **всех** путях выбора: `MCPCapabilityIndex.discover/resolve_best(
    allowed_servers=…)` фильтрует выдачу, а не кэш (инвентарь один на развёртывание,
    права — на пользователя), `ExecutionPlanner` и bounded loop передают множество из
    личности хода; повторная проверка в `execute_mcp_capability` закрывает план,
    построенный в прошлом ходе или восстановленный из checkpoint;
  - HITL: read-глаголы коннектора (`search/list/get/read/fetch/find/download/export/
    count/query/whoami/profile/labels/folders/status/me`) подтверждения не требуют,
    всё остальное и **любое незнакомое имя** — требуют (fail-closed); список закрытый и
    живёт в домене, а не в промпте;
  - отказ отвечает шаблоном каталога (`locales/ru.ftl`, `en.ftl`) и попадает в
    терминальные отказы, поэтому ревизия не повторяет заведомо невозможный вызов;
  - токены в гейт не попадают: `PluginConnection` хранит только `secret_ref`, карточка
    HITL редактирует аргументы, текст инструмента чистится до промпта;
  - тесты: `tests/unit/test_connector_tool_access.py`,
    `tests/unit/test_connector_agent_security.py`, golden
    `tests/golden/test_connector_tool_is_never_invented.py`.
  - пин `attachment_map.system` пересчитан
    (`uv run python scripts/refresh_prompt_pins.py --write`): проводка S4.4 добавила в
    `application/wiring.py` импорт и аргументы `build_intent_service`, а пин хэширует
    **файл целиком**, поэтому пофайловый sha разошёлся при неизменном тексте промпта
    (константа `_ATTACHMENT_MAP_SYSTEM_PROMPT` сверена с HEAD дословно). Ловится
    `tests/unit/test_prompt_pin_hygiene.py`; без пересчёта красным падал весь
    `tests/unit`.
  - **Исправлен дефект S4.1 на этом же пути:** callback уводил браузер на `/ui/plugins`
    без hash, а веб-роутер читает только hash — пользователь после входа оказывался в
    чате, `PluginsPage` не монтировался. Адрес возврата теперь
    `/ui/?connector=<id>&connector_status=<status>#/plugins` (`/ui/` — точка
    монтирования SPA, `#/plugins` — вид), контракт закреплён
    `tests/contract/test_connector_return_target.py` + `web/tests/unit/connector-return.test.ts`
    на общей фикстуре.
  - **Известный шов (задача S4.5):** ответ агента про неподключённый коннектор называет
    действие словами («Подключите в разделе „Плагины“»), но **не содержит ссылки**.
    Встраивать URL в прозу нельзя: контракта action-ссылок в `ContentDocument` нет, а
    link-gate может срезать адрес. Нужен структурный блок
    `{"type": "open_plugins", "connector": "<id>"}` в `ContentDocument` и обработка на
    фронтенде — отдельным PR, вместе с тестом на то, что ссылка не потеряется в
    preview/PDF/DOCX.
- **S4.2** — Gmail read → send за HITL.
- **S4.3** — форма ящика IMAP/SMTP (Email). *Бэкенд сделан (2026-12-09):*
  - домен `domain/integrations/mailbox.py` проверяет форму до любого I/O: голый DNS-адрес
    без схемы/пути/порта, только почтовые порты (993/143/465/587), логин и пароль без
    управляющих символов; отказ называет поле и машинный код, но **не значение**;
  - `domain/integrations/mailbox_probe.py` — контракт живой проверки; инфраструктура
    (`infrastructure/connectors/mailbox_probe.py`) выполняет IMAP LOGIN и SMTP AUTH
    **до** сохранения и отвергает приватные/loopback адреса (`is_global`), чтобы форма
    не стала сканером внутренней сети;
  - `application/services/mailbox_credential_service.py` шифрует полезную нагрузку тем же
    `ConnectorSecretBox` (AAD = `user_id:plugin_id`) и пишет связь последней; отказ
    пробника/записи не оставляет ни секрета, ни строки (компенсация);
  - `POST /api/connectors/{id}/credentials` принимает `SecretStr`, возвращает только
    `connected` + подпись аккаунта, ставит `Cache-Control: no-store`; владелец берётся из
    принципала, не из тела; в логах только plugin id и код отказа;
  - тесты: `tests/unit/test_mailbox_credentials.py`,
    `tests/unit/test_mailbox_credential_service.py` (изоляция A/B по `user_id`),
    `tests/unit/test_mailbox_router.py`.
  - **Осталось (S4.3b):** форма ввода в UI — `PluginInstallDialog` пока показывает
    «Скоро»; бэкенд уже принимает и проверяет данные.
- **S5** — тот же механизм для Entra ID (общий код OAuth, разный провайдер).

### Решено заранее для S4.1: redirect URI и минимальные scopes

Redirect URI (регистрируется у провайдера и в env, совпадение байт в байт, иначе
провайдер откажет):

| Среда | Google | Microsoft Entra |
|---|---|---|
| dev (Vite на 5173) | `http://localhost:5173/api/connectors/google/callback` | `http://localhost:5173/api/connectors/microsoft/callback` |
| стенд | `https://<stand-host>/api/connectors/google/callback` | `https://<stand-host>/api/connectors/microsoft/callback` |
| прод | `https://<prod-host>/api/connectors/google/callback` | `https://<prod-host>/api/connectors/microsoft/callback` |

Почему браузерный origin, а не порт API: redirect выполняет браузер, и адрес в
`GOOGLE_OAUTH_REDIRECT_URI` должен указывать туда, где пользователь реально находился.
В dev Vite проксирует `/api` на 8000, поэтому 5173 — верный origin.

Минимальные права (уже в каталоге, `catalog.py`) — по умолчанию **только чтение**:

- Gmail — `openid email https://www.googleapis.com/auth/gmail.readonly`;
- Drive — `https://www.googleapis.com/auth/drive.readonly`;
- Calendar — `https://www.googleapis.com/auth/calendar.events.readonly`;
- Outlook — delegated `openid profile email Mail.Read Calendars.Read`.

`openid email` нужны не инструменту, а карточке: «Аккаунт: user@gmail.com» берётся из
userinfo, а не угадывается по scope. Запись (send mail, create event, изменение файла)
— отдельное явное расширение scope + approved HITL-claim, а не тот же вход.

Верификация провайдеров (блокер не разработки, а сроков):

- Google: `gmail.modify` и `drive.readonly` — **restricted scopes**, приложению нужна
  верификация (недели). До неё — режим Testing: только тестовые пользователи, refresh
  token живёт **7 дней** — ровно поэтому `expires_at` в `user_connections` означает
  смерть связи, а не срок access token.
- Entra ID: delegated `Mail.*` требует **admin consent** арендатора; согласие даёт
  администратор заказчика, поэтому `admin_configured` для Outlook — это ещё и
  подтверждение, что consent получен.


## Блокеры приёмки (нужны от владельца)

1. **Google Cloud**: OAuth client (Gmail API, Drive API, Calendar API), redirect URI,
   тестовые пользователи. Без client id/secret S4 не запускается.
2. **Microsoft Entra ID**: app registration с delegated `Mail.Read`, `Mail.Send`,
   `Calendars.ReadWrite`.
3. **S2**: подтвердить, что файл, созданный по просьбе пользователя в его же треде,
   не требует HITL-карты (это не внешняя запись).
4. ~~**S3**: где хранить секреты коннекторов~~ — решено: OAuth-клиент в env
   (администратор), пользовательские токены и креденшелы ящика — в секрет-сторе
   по user id (см. «Решение по секретам и подключению»). Осталось от владельца
   только сами OAuth-приложения (пункты 1–2).

## Последствия

- Плагины не становятся «вторым писателем» ответа: формат остаётся у рендерера.
- Коннекторы не могут появиться «молча»: без конфигурации — `unavailable`, без
  HITL — отказ на write.
- Песочница не используется для документов; её артефакты (Slice D из ADR-0040)
  остаются отдельной задачей и этим решением не блокируются.
