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
from pydantic import BaseModel

from palatium_ai.application.services.connector_oauth_service import (
    ConnectorOAuthError,
    ConnectorOAuthService,
    OAuthExchangeFailedError,
    OAuthProviderDeniedError,
    OAuthStateInvalidError,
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

_PUBLIC_MESSAGES: dict[str, str] = {
    "connector_unknown": "Unknown connector",
    "connector_not_configured": "Sign-in for this connector is not configured on this deployment",
    "connector_not_ready": "Token storage is not configured on this deployment",
    "oauth_state_invalid": "The sign-in attempt has expired; start again",
    "oauth_denied": "The provider refused the sign-in",
    "oauth_exchange_failed": "The provider did not confirm the sign-in",
}


class ConnectResponse(BaseModel):
    """Куда браузеру идти за согласием. Токенов здесь нет и быть не может."""

    authorize_url: str


class DisconnectResponse(BaseModel):
    """``False`` — связи не было; повторное отключение не ошибка."""

    disconnected: bool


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
    base = settings.post_connect_redirect_or_none() or "/ui/plugins"
    parts = urlsplit(base)
    params: list[tuple[str, str]] = [("connector_status", outcome)]
    if plugin_id is not None:
        params.insert(0, ("connector", plugin_id))
    query = parts.query
    suffix = urlencode(params)
    rebuilt = f"{parts.scheme}://{parts.netloc}{parts.path}" if parts.scheme else parts.path
    return f"{rebuilt}?{query}&{suffix}" if query else f"{rebuilt}?{suffix}"


def _state_ttl(request: Request) -> int:
    settings: ConnectorsConfig = request.app.state.settings.connectors
    return int(settings.oauth_state_ttl_seconds)


def _is_https(request: Request) -> bool:
    forwarded = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return forwarded == "https" or request.url.scheme == "https"


__all__ = ["router"]
