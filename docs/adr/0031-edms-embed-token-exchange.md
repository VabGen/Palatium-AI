# 0031. Embed auth: exchange Канцлер bearer → Palatium JWT + server-bound SED bearer

- **Статус:** accepted
- **Дата:** 2026-12-03
- **Правило-владелец:** 020, 070, 090

## Контекст

Ассистент встраивается в СЭД (`<palatium-assistant>` на `next.edo.iba`). Хост уже держит
access JWT Канцлера в `localStorage.token` и профиль в `sessionStorage.me`. Виджет не
читает storage (контракт embed). Канцлер подписывает JWT через **HS256** с общим секретом
(`JwtTokenDeserializerImpl`), **без JWKS** и без claim `iss`. Доверять подписи Канцлера
в Palatium означало бы держать тот же HMAC-секрет и получить возможность выпускать
валидные токены СЭД — запрещённый service-account bypass.

Пробрасывать Palatium JWT в `X-EDMS-User-Bearer` ломает SED (`WRONG_TOKEN`). Lab-smoke
`EDMS_USER_BEARER` не годится для prod embed.

## Решение

1. **Модель B (exchange):** виджет/host передаёт Канцлер access как `SedContext.sedToken`.
2. Palatium `POST /api/auth/edms-exchange` валидирует bearer live-вызовом
   `GET {EDMS_BASE_URL}/api/employee/me` (не локальной проверкой подписи).
3. Mint короткого Palatium JWT (**Palatium-as-issuer**, `issue_access_token`:
   HS* + server-only `JWT_SECRET` ≥32, не lab-placeholder; `sub=me.id`,
   `org_id=me.orgId`, уникальный `jti`). HTTP `/auth/dev-token` — только
   `ENVIRONMENT=development` / Vite DEV; prod widget build не минтит.
   Канцлер bearer кладётся в Redis как `edms:sed_bearer:{sub}:{jti}` + ZSET-индекс
   `edms:sed_bearer_idx:{sub}` (до 5 сессий на sub, вытеснение старейшей).
   TTL записи = `min(EDMS_SED_BEARER_TTL_CAP, exp Канцлера − now)`.
   TTL Palatium JWT = `min(EDMS_EXCHANGE_TTL_SECONDS, TTL записи)`: виджет
   обновляет сессию только по 401, поэтому JWT не должен переживать привязку —
   иначе возникает окно, где сессия валидна, а все EDMS-инструменты получают
   `sed_token_missing` без 401 и без re-exchange.
4. Host→MCP: `X-EDMS-User-Bearer` из **store** по `(sub, jti)` принципала
   (`EDMS_SED_BEARER_SOURCE=store`); без `jti` / без записи → fail-closed.
   Mint `aud=mcp:edms` не смешивается с SED token.
5. Refresh: host обновляет Канцлер через свой `/auth/refresh-token`, шлёт
   `sed:auth-token-refreshed { sedToken }`; виджет делает re-exchange с
   `accessToken` (fence: `me.id` должен совпасть с Palatium `sub`).
6. Lab/CI: `EDMS_SED_BEARER_SOURCE=smoke` + `EDMS_USER_BEARER` (без store).
7. Host logout-события пока нет: срок жизни bearer = TTL; явный delete — при
   re-exchange того же `(sub, old jti)` и внутреннем `delete_all` (не HTTP logout).

## Рассмотренные альтернативы

- **A: JWKS/RS* Канцлера** — в JavaEdms нет; отвергнуто фактом кода.
- **Shared HS256 secret** — эскалация «Palatium выпускает SED JWT»; отвергнуто (020).
- **Один token в SedContext = Канцлер JWT** — Palatium API не примет без доверия к подписи.
- **Форвард inbound Palatium JWT в SED** — `WRONG_TOKEN`; отвергнуто live-проверкой.

## Последствия

- Контракт `@palatium/contract`: `sedToken` + опциональный Palatium `token` до/после exchange.
- Каждый exchange = один вызов SED `/api/employee/me`.
- **Session userinfo (additive):** тело exchange возвращает chrome-поля из `me`
  (`firstName`/`lastName`/`middleName`/`displayName` = SED
  `createFullNameWithInitial`, напр. `Хомиченок А.В.`) и `avatarUrl` =
  same-origin `GET /api/auth/edms-me-avatar` (прокси
  `GET api/employee/{id}/avatar_small` с store SED bearer). ФИО/фото **не**
  кладутся в JWT claims (Big Tech: identity payload ≠ access token; SPA
  Bearer в памяти → blob URL, не `<img src>` без Authorization).
- **I8 profile seed (additive):** после успешного exchange, если слот
  `user.preferred_name` пуст, пишется verified факт из `displayName` (source
  `sed_employee_me`). Иначе «как меня зовут?» снова спрашивает обращение, хотя
  chrome уже знает актора. Пользовательское имя не перезаписывается.
- **Employee card (additive):** после `/me` — best-effort
  `GET api/employee/{id}` (`EmployeeDto`: phone/email/department/post). Поля
  едут в exchange `user` (Settings) и в MCP `get_current_user` (self). Карточка
  *другого* сотрудника (`get_employee`) по-прежнему без phone/email.
- **Account switch (same tab):** host `user.id` ≠ session → drop Palatium JWT +
  chrome, primary exchange without `accessToken`. Backstop: `403 sed_actor_mismatch`
  → clear + one primary retry (same-actor refresh still fenced). Виджет при смене
  `userId` сбрасывает открытый тред, полку сообщений и local pins; список сессий
  на API уже scoped по JWT `sub`.
- **Окно рукопожатия (pending):** до первого контекста актор неизвестен, и `mode`
  ещё `standalone`. Виджет не начинает запись — ни ход, ни файл (`isActorReady`,
  `web/src/lib/actorReadiness.ts`); попытка получает `error.hostPending`. Иначе строка
  создаётся под сгенерированным `user-…` (lab dev-mint: осиротевшая сессия, которую
  потом не прочитать) либо падает в production-сборке, где минтить некому, хотя host
  ответит через доли секунды. Автономный режим (`standalone` после окна) пишет
  осознанно — под своим эфемерным актором.
- Хост-команда СЭД обязана реализовать listener'ы (snippet в `docs/embedded-assistant.md`).
- `edsAppToken` / plugin tokens не входят в контракт (не user bearer). Plugin-токен
  с повестки интеграции снят; `edsAppToken` — только security-вопрос хосту (ротация).
- **I1.1 (без trusted-proxy):** deployed+`store` требует непустой `EDMS_BASE_URL`
  (`https`, origin-only: без userinfo/path/query/fragment; host ≠ hosts из
  `EDMS_EXCHANGE_ORIGINS`); CORS без `*` / placeholder hosts (suffix-safe).
  Trusted-proxy — отдельный блок после эха IP.
- **I1.2 / I1.3:** гейт `scripts/check_env_secrets.py` (+ `--baseline` /
  `check_env_secrets.baseline.json`, цель — пустой список) и аудит
  `scripts/audit_env_history.py`. Baseline не хранит значения; смена значения у
  grandfathered-ключа не детектируется. История не переписывается.
