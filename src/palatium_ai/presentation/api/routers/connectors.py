# src/palatium_ai/presentation/api/routers/connectors.py

"""OAuth-вход в коннекторы: начать, вернуться, отключить (ADR-0043 S4.1).

Три эндпоинта и один браузерный редирект — весь «Kimi-сценарий»:

* ``POST /api/connectors/{id}/connect`` — вызывается из UI по кнопке «Подключить».
  Требует Bearer, возвращает ``authorize_url`` и ставит HttpOnly-cookie с отпечатком
  ``state``. Браузер уходит на страницу согласия провайдера.
* ``GET /api/connectors/{provider}/callback`` — приходит от провайдера **без Bearer**
  (это браузерная навигация), поэтому запись скоупится по ``state``+cookie, а не по
  заголовку. Cookie — защита от подмены: ссылку на вход нельзя переслать другому
  человеку и получить его токены в своём аккаунте. Вместо провайдера в пути можно
  назвать ``id`` коннектора (``/api/connectors/gmail/callback``): на стенде один клиент
  Google обслуживает три коннектора, и адрес возврата у них общий.
* ``DELETE /api/connectors/{id}/connection`` — отзывает токен у провайдера (если он это
  умеет), удаляет связь и шифротекст, идемпотентно.

Callback никогда не отдаёт текст ошибки провайдера в браузер: только машинный статус в
query (``connected`` / ``denied`` / ``invalid`` / ``failed``). Подробности — в лог, без
кода и токенов.
"""

from __future__ import annotations

import secrets

from typing import TYPE_CHECKING
from urllib.parse import urlencode, urlsplit

from fastapi import APIRouter, HTTPException, Query, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, SecretStr

from palatium_ai.application.services.connector_oauth_service import (
    ConnectorOAuthError,
    ConnectorOAuthService,
    OAuthExchangeFailedError,
    OAuthProviderDeniedError,
    OAuthStateInvalidError,
)
from palatium_ai.application.services.mailbox_credential_service import (
    MailboxCredentialInvalidError,
    MailboxCredentialService,
    MailboxProbeFailedError,
)
from palatium_ai.domain.integrations.catalog import plugin_spec
from palatium_ai.infrastructure.security.oauth_state_store import state_fingerprint
from palatium_ai.presentation.resources import get_app_resources
from palatium_ai.presentation.security.deps import get_principal

if TYPE_CHECKING:
    from palatium_ai.core.config.connectors import ConnectorsConfig

router = APIRouter()

#: Cookie-привязка входа к этому браузеру. Ограничен путём коннекторов: остальные
#: запросы API её не видят и не могут случайно переслать.
_STATE_COOKIE = "palatium_oauth_state"
_STATE_COOKIE_PATH = "/api/connectors"

#: Куда браузер возвращается после согласия, если ``CONNECTORS_POST_CONNECT_REDIRECT`` пуст.
#:
#: Это **два** факта в одном адресе, и нужны оба:
#:
#: * ``/ui/`` — куда смонтирован SPA: FastAPI отдаёт ``index.html`` на любой ``/ui*``
#:   (``presentation/app.py::_mount_chat_ui``);
#: * ``#/plugins`` — какую страницу открыть: веб-роутер читает только hash
#:   (``web/src/lib/shellView.ts::shellViewFromHash``), путь он не разбирает.
#:
#: Пока здесь стоял путь ``/ui/plugins``, браузер открывал ``/ui/plugins`` без hash,
#: роутер видел пустой hash и показывал чат: тост ``connector_status`` не появлялся,
#: а пользователь после входа оказывался не на карточке коннектора (дефект S4.1).
#: Контракт закреплён тестом ``tests/contract/test_connector_return_target.py`` —
#: он же читает фикстуру, которую проверяет веб-тест ``connector-return.test.ts``.
_DEFAULT_RETURN_TARGET = "/ui/#/plugins"

_PUBLIC_MESSAGES: dict[str, str] = {
    "connector_unknown": "Unknown connector",
    "connector_not_configured": "Sign-in for this connector is not configured on this deployment",
    "connector_not_ready": "Token storage is not configured on this deployment",
    "oauth_state_invalid": "The sign-in attempt has expired; start again",
    "oauth_denied": "The provider refused the sign-in",
    "oauth_exchange_failed": "The provider did not confirm the sign-in",
}

#: Тексты формы ящика. Ни один не повторяет введённое значение: поле называется
#: словами, а пароль остаётся только в запросе.
_MAILBOX_MESSAGES: dict[str, str] = {
    "mailbox_invalid_host": "The mail server address is not valid",
    "mailbox_invalid_port": "The mail server port is not supported",
    "mailbox_invalid_login": "The mailbox login is not valid",
    "mailbox_invalid_password": "The mailbox password is not valid",
    "mailbox_host_not_allowed": "The mail server address is not allowed",
    "mailbox_unreachable": "The mail server is unreachable",
    "mailbox_timeout": "The mail server did not respond in time",
    "mailbox_tls_failed": "The mail server certificate could not be verified",
    "mailbox_auth_rejected": "The mail server rejected the login or password",
}

#: HTTP-статус отказа пробника: «не пустили» — это не «сломался сервер».
_PROBE_STATUS: dict[str, int] = {
    "mailbox_host_not_allowed": status.HTTP_400_BAD_REQUEST,
    "mailbox_auth_rejected": status.HTTP_400_BAD_REQUEST,
    "mailbox_unreachable": status.HTTP_502_BAD_GATEWAY,
    "mailbox_tls_failed": status.HTTP_502_BAD_GATEWAY,
    "mailbox_timeout": status.HTTP_504_GATEWAY_TIMEOUT,
}


class ConnectResponse(BaseModel):
    """Куда браузеру идти за согласием. Токенов здесь нет и быть не может."""

    authorize_url: str


class DisconnectResponse(BaseModel):
    """``False`` — связи не было; повторное отключение не ошибка."""

    disconnected: bool


class MailboxCredentialsRequest(BaseModel):
    """Форма ящика IMAP/SMTP. ``SecretStr`` не печатается в логах и в ошибках модели."""

    model_config = {"extra": "forbid"}

    imap_host: str
    imap_port: int | None = None
    smtp_host: str
    smtp_port: int | None = None
    login: str
    password: SecretStr


class MailboxConnectResponse(BaseModel):
    """Ящик проверен и сохранён. Значения формы сюда не возвращаются — ни одного."""

    connected: bool
    account_label: str


@router.post("/{plugin_id}/connect", response_model=ConnectResponse)
async def start_connect(plugin_id: str, request: Request, response: Response) -> ConnectResponse:
    """Начать вход: state + PKCE, cookie-привязка, URL провайдера."""
    principal = get_principal(request)
    service = _service(request)
    try:
        started = await service.begin(
            plugin_id=plugin_id,
            user_id=principal.subject,
            org_id=principal.org_id or "",
        )
    except ConnectorOAuthError as exc:
        raise _http_error(exc) from exc
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        _STATE_COOKIE,
        started.state_fingerprint,
        max_age=_state_ttl(request),
        path=_STATE_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=_is_https(request),
    )
    return ConnectResponse(authorize_url=started.authorize_url)


@router.get("/{provider}/callback", response_model=None)
async def oauth_callback(
    provider: str,
    request: Request,
    state: str = Query(default="", max_length=512),
    code: str | None = Query(default=None, max_length=4096),
    error: str | None = Query(default=None, max_length=512),
) -> RedirectResponse:
    """Принять возврат от провайдера и завершить вход (браузерная навигация).

    Путь называет либо провайдера (``google``), либо коннектор (``gmail``); второе —
    удобная форма того же самого: провайдер выводится из каталога, а identity всё равно
    берётся из одноразового ``state``, а не из URL.
    """
    service = _maybe_service(request)
    if service is None:
        # Callback — браузерная навигация: вместо белого JSON уводим в UI с отказом.
        return _finish(request, plugin_id=None, outcome="failed", clear_cookie=True)
    cookie = request.cookies.get(_STATE_COOKIE) or ""
    if not _state_matches(cookie=cookie, state=state):
        return _finish(request, plugin_id=None, outcome="invalid", clear_cookie=True)
    try:
        completed = await service.complete(
            provider=_provider_from_path(provider),
            state=state,
            code=code,
            error=error,
        )
    except OAuthProviderDeniedError:
        return _finish(request, plugin_id=None, outcome="denied", clear_cookie=True)
    except OAuthStateInvalidError:
        return _finish(request, plugin_id=None, outcome="invalid", clear_cookie=True)
    except OAuthExchangeFailedError:
        return _finish(request, plugin_id=None, outcome="failed", clear_cookie=True)
    except ConnectorOAuthError:
        return _finish(request, plugin_id=None, outcome="failed", clear_cookie=True)
    return _finish(request, plugin_id=completed.plugin_id, outcome="connected", clear_cookie=True)


@router.delete("/{plugin_id}/connection", response_model=DisconnectResponse)
async def disconnect(plugin_id: str, request: Request) -> DisconnectResponse:
    """Отключить аккаунт: отозвать токен, удалить связь и шифротекст.

    Повтор — ``disconnected=false``, а не 404: кнопка «Отключить» в двух вкладках не
    должна превращаться в ошибку.
    """
    principal = get_principal(request)
    service = _service(request)
    try:
        removed = await service.disconnect(plugin_id=plugin_id, user_id=principal.subject)
    except ConnectorOAuthError as exc:
        raise _http_error(exc) from exc
    return DisconnectResponse(disconnected=removed)


@router.post("/{plugin_id}/credentials", response_model=MailboxConnectResponse)
async def save_mailbox_credentials(
    plugin_id: str,
    payload: MailboxCredentialsRequest,
    request: Request,
    response: Response,
) -> MailboxConnectResponse:
    """Сохранить ящик IMAP/SMTP: форма → живой вход → шифрование → связь (S4.3).

    Пароль принимается только здесь и не возвращается: ответ — факт связи и подпись
    аккаунта. Проверка входа идёт **до** записи, поэтому отвергнутый ящик не оставляет
    в секрет-сторе ни шифротекста, ни строки связи.
    """
    principal = get_principal(request)
    service = _maybe_mailbox_service(request)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "connector_not_ready", "message": _PUBLIC_MESSAGES["connector_not_ready"]},
        )
    try:
        connected = await service.connect(
            plugin_id=plugin_id,
            user_id=principal.subject,
            org_id=principal.org_id or "",
            imap_host=payload.imap_host,
            imap_port=payload.imap_port,
            smtp_host=payload.smtp_host,
            smtp_port=payload.smtp_port,
            login=payload.login,
            password=payload.password.get_secret_value(),
        )
    except ConnectorOAuthError as exc:
        raise _http_error(exc) from exc
    except MailboxCredentialInvalidError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": exc.code,
                "field": exc.field,
                "message": _MAILBOX_MESSAGES.get(exc.code, _MAILBOX_MESSAGES["mailbox_invalid_login"]),
            },
        ) from exc
    except MailboxProbeFailedError as exc:
        raise HTTPException(
            status_code=_PROBE_STATUS.get(exc.code, status.HTTP_502_BAD_GATEWAY),
            detail={
                "code": exc.code,
                "message": _MAILBOX_MESSAGES.get(exc.code, _MAILBOX_MESSAGES["mailbox_unreachable"]),
            },
        ) from exc
    response.headers["Cache-Control"] = "no-store"
    return MailboxConnectResponse(connected=True, account_label=connected.account_label)


# ── helpers ────────────────────────────────────────────────────────────────


def _provider_from_path(segment: str) -> str:
    """Провайдер OAuth из сегмента пути: ``google`` или ``gmail`` → ``google``.

    Неизвестное значение возвращается как есть: ``complete`` сравнит его с ``state`` и
    откажет, поэтому лишний сегмент не может выдать себя за чужой провайдер.
    """
    raw = (segment or "").strip().lower()
    if raw in {"google", "microsoft"}:
        return raw
    spec = plugin_spec(raw)
    if spec is not None and spec.provider:
        return spec.provider
    return raw


def _maybe_service(request: Request) -> ConnectorOAuthService | None:
    """Сервис входа или ``None``: POST обязан отказать JSON-ом, callback — редиректом."""
    return get_app_resources(request.app).connector_oauth_service


def _maybe_mailbox_service(request: Request) -> MailboxCredentialService | None:
    """Сервис формы ящика или ``None``: без ключа шифрования форма не принимается."""
    return getattr(get_app_resources(request.app), "mailbox_credential_service", None)


def _service(request: Request) -> ConnectorOAuthService:
    service = _maybe_service(request)
    if service is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "connector_not_ready", "message": _PUBLIC_MESSAGES["connector_not_ready"]},
        )
    return service


def _http_error(exc: ConnectorOAuthError) -> HTTPException:
    return HTTPException(
        status_code=exc.http_status,
        detail={
            "code": exc.code,
            "message": _PUBLIC_MESSAGES.get(exc.code, _PUBLIC_MESSAGES["oauth_exchange_failed"]),
        },
    )


def _state_matches(*, cookie: str, state: str) -> bool:
    """Сравнить отпечаток из cookie с отпечатком пришедшего ``state`` (постоянное время)."""
    received = (state or "").strip()
    expected = (cookie or "").strip()
    if not received or not expected:
        return False
    try:
        actual = state_fingerprint(received)
    except ValueError:
        return False
    return secrets.compare_digest(actual, expected)


def _finish(
    request: Request,
    *,
    plugin_id: str | None,
    outcome: str,
    clear_cookie: bool,
) -> RedirectResponse:
    """Увести браузер назад в UI с машинным статусом; cookie входа больше не нужна."""
    response = RedirectResponse(url=_return_url(request, plugin_id=plugin_id, outcome=outcome), status_code=302)
    if clear_cookie:
        response.delete_cookie(_STATE_COOKIE, path=_STATE_COOKIE_PATH, httponly=True, samesite="lax")
    response.headers["Cache-Control"] = "no-store"
    return response


def _return_url(request: Request, *, plugin_id: str | None, outcome: str) -> str:
    settings: ConnectorsConfig = request.app.state.settings.connectors
    base = settings.post_connect_redirect_or_none() or _DEFAULT_RETURN_TARGET
    parts = urlsplit(base)
    params: list[tuple[str, str]] = [("connector_status", outcome)]
    if plugin_id is not None:
        params.insert(0, ("connector", plugin_id))
    query = parts.query
    suffix = urlencode(params)
    rebuilt = f"{parts.scheme}://{parts.netloc}{parts.path}" if parts.scheme else parts.path
    # Query идёт **до** fragment: `/ui/?connector=…#/plugins`. Иначе браузер отправит
    # `#/plugins?connector_status=…` целиком во fragment, а `PluginsPage` читает статус
    # из `window.location.search` (см. `_DEFAULT_RETURN_TARGET`).
    target = f"{rebuilt}?{query}&{suffix}" if query else f"{rebuilt}?{suffix}"
    if parts.fragment:
        target = f"{target}#{parts.fragment}"
    return target


def _state_ttl(request: Request) -> int:
    settings: ConnectorsConfig = request.app.state.settings.connectors
    return int(settings.oauth_state_ttl_seconds)


def _is_https(request: Request) -> bool:
    forwarded = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return forwarded == "https" or request.url.scheme == "https"


__all__ = ["router"]
