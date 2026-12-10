# src/palatium_ai/application/services/connector_oauth_service.py

"""OAuth-вход пользователя в коннектор: ``begin`` → провайдер → ``complete`` (ADR-0043 S4.1).

Kimi-сценарий, который этот сервис реализует: пользователь нажимает «Войти» — и уходит на
страницу согласия Google/Entra. Никаких env-переменных он не видит и не задаёт; клиент
приложения зарегистрирован администратором один раз на развёртывание.

Порядок в ``complete`` важен и является частью контракта:

1. ``state`` забирается **однократно** (``take``) — повторный callback его не найдёт;
2. ``error`` от провайдера превращается в отказ, а не в «пустую связь»;
3. обмен ``code`` идёт с PKCE-verifier'ом, сохранённым на ``begin``;
4. токены шифруются до записи (AAD = ``user_id:plugin_id``) — открытого текста не
   касается ни один слой хранения;
5. строка связи пишется **после** секрета: витрина не должна увидеть ``connected``,
   за которым нет токенов.

Сервис не логирует ни код, ни токены, ни тела ответов: только провайдер, plugin id и
тип ошибки. Текст ошибки провайдера обрезан и попадает в исключение (его показывают
только разработчику в логе, не пользователю).
"""

from __future__ import annotations

import json
import secrets

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Final

import httpx
import structlog

from sqlalchemy.exc import SQLAlchemyError

from palatium_ai.core.security.connector_secret_box import ConnectorSecretBox, ConnectorSecretError, secret_aad
from palatium_ai.domain.integrations.catalog import PluginSpec, plugin_spec
from palatium_ai.domain.integrations.connection import (
    ConnectorSecretStorePort,
    PluginConnection,
    PluginConnectionStorePort,
    secret_ref_for,
)
from palatium_ai.domain.integrations.oauth import (
    GOOGLE_AUTHORIZE_ENDPOINT,
    GOOGLE_REVOKE_ENDPOINT,
    GOOGLE_TOKEN_ENDPOINT,
    GOOGLE_USERINFO_ENDPOINT,
    OAuthClientSpec,
    OAuthError,
    OAuthTokens,
    authorize_url,
    connection_expires_at,
    microsoft_endpoints,
    microsoft_userinfo_endpoint,
    parse_token_response,
    parse_userinfo_email,
    refresh_request_form,
    token_request_form,
)
from palatium_ai.infrastructure.security.oauth_state_store import OAuthStateStorePort, state_fingerprint

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping
    from contextlib import AbstractAsyncContextManager

    from palatium_ai.core.config.connectors import ConnectorsConfig

logger = structlog.get_logger(__name__)

_DEFAULT_PROVIDER_ERROR_MAX: Final = 120
#: Запас перед истечением access token: обмен «в последнюю секунду» проиграет сети.
_ACCESS_TOKEN_SKEW: Final = timedelta(seconds=60)


class ConnectorOAuthError(RuntimeError):
    """Ошибка входа, у которой есть машинный код для API и безопасный текст."""

    code = "connector_error"
    http_status = 400


class ConnectorNotFoundError(ConnectorOAuthError):
    """Плагина с таким id нет в каталоге."""

    code = "connector_unknown"
    http_status = 404


class ConnectorNotConfiguredError(ConnectorOAuthError):
    """Вход этим способом невозможен: нет клиента или коннектор — форма ящика."""

    code = "connector_not_configured"
    http_status = 409


class ConnectorNotReadyError(ConnectorOAuthError):
    """Вход не начат: сервер не умеет хранить токены (нет ключа шифрования)."""

    code = "connector_not_ready"
    http_status = 503


class OAuthStateInvalidError(ConnectorOAuthError):
    """``state`` неизвестен, истёк, уже использован или относится к другому провайдеру."""

    code = "oauth_state_invalid"
    http_status = 400


class ConnectorNotConnectedError(ConnectorOAuthError):
    """У коннектора нет сохранённых токенов: сначала вход."""

    code = "connector_not_connected"
    http_status = 409


class ConnectorExpiredError(ConnectorOAuthError):
    """Связь больше не работает: провайдер отказал в обновлении токена."""

    code = "connector_expired"
    http_status = 409


class OAuthProviderDeniedError(ConnectorOAuthError):
    """Пользователь (или провайдер) отказал на странице согласия."""

    code = "oauth_denied"
    http_status = 403


class OAuthExchangeFailedError(ConnectorOAuthError):
    """Обмен ``code`` на токены не удался; повтор входа — единственное лечение."""

    code = "oauth_exchange_failed"
    http_status = 502


@dataclass(frozen=True, slots=True)
class ConnectStart:
    """Начатый вход: куда отправить браузер и чем привязать callback к этому браузеру."""

    authorize_url: str
    state_fingerprint: str


@dataclass(frozen=True, slots=True)
class ConnectResult:
    """Успешный вход: что подключили и когда связь умрёт (если провайдер сказал)."""

    plugin_id: str
    provider: str
    expires_at: datetime | None


def build_connector_oauth_service(
    settings: ConnectorsConfig,
    *,
    connections: PluginConnectionStorePort,
    secrets: ConnectorSecretStorePort,
    states: OAuthStateStorePort,
) -> ConnectorOAuthService:
    """Собрать сервис из конфига развёртывания; отсутствие ключа — законное состояние."""
    key_material = settings.secret_key_value()
    box = None if key_material is None else ConnectorSecretBox(key_material)
    return ConnectorOAuthService(
        settings=settings,
        connections=connections,
        secrets=secrets,
        states=states,
        box=box,
    )


class ConnectorOAuthService:
    """Authorize/callback/disconnect для коннекторов каталога."""

    def __init__(
        self,
        *,
        settings: ConnectorsConfig,
        connections: PluginConnectionStorePort,
        secrets: ConnectorSecretStorePort,
        states: OAuthStateStorePort,
        box: ConnectorSecretBox | None,
        now: Callable[[], datetime] | None = None,
        http_client_factory: Callable[[], AbstractAsyncContextManager[httpx.AsyncClient]] | None = None,
    ) -> None:
        self._settings = settings
        self._connections = connections
        self._secrets = secrets
        self._states = states
        self._box = box
        self._now = now or (lambda: datetime.now(UTC))
        self._http_client_factory = http_client_factory

    # ── begin ──────────────────────────────────────────────────────────────

    async def begin(self, *, plugin_id: str, user_id: str, org_id: str) -> ConnectStart:
        """Начать вход: state + PKCE + URL согласия. Ничего не пишет в БД."""
        spec = self._spec(plugin_id)
        if spec.credential_mode != "oauth" or spec.provider is None:
            raise ConnectorNotConfiguredError("connector does not use OAuth")
        client = self._client_spec(spec.provider)
        self._require_box()  # fail-closed: без ключа шифрования вход не начинается
        uid = _require(user_id, name="user_id")
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        await self._states.put(
            state=state,
            payload={
                "user_id": uid,
                "org_id": (org_id or "").strip() or uid,
                "plugin_id": spec.id,
                "provider": client.provider,
                "verifier": verifier,
                "redirect_uri": client.redirect_uri,
            },
        )
        return ConnectStart(
            authorize_url=authorize_url(
                client,
                state=state,
                code_verifier=verifier,
                scopes=spec.scopes,
            ),
            state_fingerprint=state_fingerprint(state),
        )

    # ── complete ───────────────────────────────────────────────────────────

    async def complete(
        self,
        *,
        provider: str,
        state: str,
        code: str | None,
        error: str | None,
    ) -> ConnectResult:
        """Завершить вход: проверить state, обменять код, сохранить зашифрованные токены."""
        payload = await self._states.take(state=state)
        if payload is None:
            raise OAuthStateInvalidError("OAuth state is unknown, expired or already used")
        if payload["provider"] != provider.strip():
            raise OAuthStateInvalidError("OAuth state belongs to another provider")
        if error is not None and error.strip():
            raise OAuthProviderDeniedError(f"provider refused the consent: {_clip(error)}")
        code_value = (code or "").strip()
        if not code_value:
            raise OAuthStateInvalidError("callback carries neither code nor error")

        spec = self._spec(payload["plugin_id"])
        if spec.provider != provider.strip():
            raise OAuthStateInvalidError("OAuth state does not match the connector")
        client = self._client_spec(spec.provider)
        if payload["redirect_uri"] != client.redirect_uri:
            # Администратор сменил redirect URI между началом входа и callback: код
            # выписан на старый адрес, и обмен всё равно откажет. Честнее не пробовать.
            raise OAuthStateInvalidError("redirect_uri changed between authorize and callback")

        tokens = await self._exchange(client=client, code=code_value, verifier=payload["verifier"])
        box = self._require_box()
        aad = secret_aad(user_id=payload["user_id"], plugin_id=spec.id)
        # Адрес аккаунта — подпись карточки. Провайдер может его не прислать, и это не
        # повод рвать вход: связь без подписи честнее выдуманного адреса.
        account_label = await self._account_label(client=client, access_token=tokens.access_token)
        sealed = box.seal(
            _encode_sealed(tokens, now=self._now()),
            aad=aad,
        )
        secret_ref = secret_ref_for(spec.id)
        await self._secrets.put_secret(
            user_id=payload["user_id"],
            secret_ref=secret_ref,
            sealed=sealed,
        )
        expires_at = connection_expires_at(tokens, now=self._now())
        connection = PluginConnection(
            plugin_id=spec.id,
            status="connected",
            connected_at=self._now(),
            expires_at=expires_at,
            scopes=tokens.scopes or spec.scopes,
            secret_ref=secret_ref,
            account_label=account_label,
        )
        try:
            await self._connections.upsert_connection(
                user_id=payload["user_id"],
                org_id=payload["org_id"],
                connection=connection,
            )
        except SQLAlchemyError:
            # Секрет уже записан, строки связи нет: без компенсации остался бы «мёртвый»
            # шифротекст без адреса. Удаляем и пробрасываем — пользователь повторит вход.
            await self._secrets.delete_secret(user_id=payload["user_id"], secret_ref=secret_ref)
            raise
        logger.info(
            "connectors.oauth.connected",
            plugin_id=spec.id,
            provider=provider,
            scopes_count=len(connection.scopes),
            has_account_label=account_label is not None,
            expires_at=expires_at.isoformat() if expires_at is not None else None,
        )
        return ConnectResult(plugin_id=spec.id, provider=provider, expires_at=expires_at)

    # ── disconnect ─────────────────────────────────────────────────────────

    async def disconnect(self, *, plugin_id: str, user_id: str) -> bool:
        """Отключить аккаунт: отозвать токен (если провайдер умеет), стереть секрет и связь.

        Отзыв — best effort и *до* удаления секрета: после него расшифровать токен уже
        нечем. Недоступность ``/revoke`` не оставляет пользователю доступа в Palatium —
        строка связи и шифротекст всё равно удаляются, а отказ пишется в лог без значений
        токена.
        """
        spec = self._spec(plugin_id)
        uid = _require(user_id, name="user_id")
        secret_ref = secret_ref_for(spec.id)
        await self._revoke(spec=spec, user_id=uid, secret_ref=secret_ref)
        removed = await self._connections.delete_connection(user_id=uid, plugin_id=spec.id)
        await self._secrets.delete_secret(user_id=uid, secret_ref=secret_ref)
        logger.info("connectors.disconnected", plugin_id=spec.id, removed=removed)
        return removed

    # ── access token ───────────────────────────────────────────────────────

    async def access_token(self, *, plugin_id: str, user_id: str) -> str:
        """Действующий access token связи; при истечении — обновить и сохранить.

        Единственная точка, где токен покидает секрет-стор, и она намеренно узкая: S4.4
        передаёт результат прямо в HTTP-вызов инструмента. Отказ провайдера обновить
        токен переводит связь в ``expired`` (витрина предлагает «Переподключить»), а не
        оставляет молчаливый сбой на каждом следующем вызове.
        """
        spec = self._spec(plugin_id)
        if spec.provider is None:
            raise ConnectorNotConfiguredError("connector does not use OAuth")
        client = self._client_spec(spec.provider)
        box = self._require_box()
        uid = _require(user_id, name="user_id")
        secret_ref = secret_ref_for(spec.id)
        sealed = await self._secrets.get_secret(user_id=uid, secret_ref=secret_ref)
        if sealed is None:
            raise ConnectorNotConnectedError("connector has no stored tokens")
        payload = _decode_sealed(box.open(sealed, aad=secret_aad(user_id=uid, plugin_id=spec.id)))
        access_token = _payload_str(payload, "access_token")
        if not access_token:
            raise ConnectorNotConnectedError("connector secret holds no access token")
        if _fresh(payload, now=self._now()):
            return access_token

        refresh_token = _payload_str(payload, "refresh_token")
        if not refresh_token:
            expired = await self._expire(spec=spec, user_id=uid, secret_ref=secret_ref, reason="no_refresh_token")
            raise expired
        try:
            tokens = await self._refresh(client=client, refresh_token=refresh_token)
        except ConnectorExpiredError:
            expired = await self._expire(
                spec=spec,
                user_id=uid,
                secret_ref=secret_ref,
                reason="refresh_rejected",
            )
            raise expired from None
        revived = tokens.refresh_token or refresh_token
        refreshed = OAuthTokens(
            access_token=tokens.access_token,
            refresh_token=revived,
            token_type=tokens.token_type or "Bearer",
            scopes=tokens.scopes or tuple(spec.scopes),
            expires_in=tokens.expires_in,
            refresh_expires_in=tokens.refresh_expires_in,
        )
        await self._secrets.put_secret(
            user_id=uid,
            secret_ref=secret_ref,
            sealed=box.seal(
                _encode_sealed(refreshed, now=self._now()),
                aad=secret_aad(user_id=uid, plugin_id=spec.id),
            ),
        )
        logger.info("connectors.oauth.refreshed", plugin_id=spec.id, scopes_count=len(refreshed.scopes))
        return refreshed.access_token

    async def _expire(
        self,
        *,
        spec: PluginSpec,
        user_id: str,
        secret_ref: str,
        reason: str,
    ) -> ConnectorExpiredError:
        """Пометить связь ``expired`` и стереть неработающий секрет."""
        await self._connections.mark_expired(user_id=user_id, plugin_id=spec.id, reason=reason)
        await self._secrets.delete_secret(user_id=user_id, secret_ref=secret_ref)
        logger.warning("connectors.oauth.expired", plugin_id=spec.id, reason=reason)
        return ConnectorExpiredError("connector access expired; sign in again")

    async def _revoke(self, *, spec: PluginSpec, user_id: str, secret_ref: str) -> None:
        """Отозвать токен у провайдера. Любой отказ — предупреждение, не ошибка."""
        if spec.provider is None:
            return
        endpoint = self._revoke_endpoint(spec.provider)
        if endpoint is None or self._box is None:
            return
        sealed = await self._secrets.get_secret(user_id=user_id, secret_ref=secret_ref)
        if sealed is None:
            return
        try:
            payload = _decode_sealed(self._box.open(sealed, aad=secret_aad(user_id=user_id, plugin_id=spec.id)))
        except ConnectorSecretError, ValueError:
            logger.warning("connectors.revoke.secret_unreadable", plugin_id=spec.id)
            return
        token = _payload_str(payload, "refresh_token") or _payload_str(payload, "access_token")
        if not token:
            return
        try:
            async with self._http() as http:
                response = await http.post(
                    endpoint,
                    data={"token": token},
                    headers={"Accept": "application/json"},
                )
        except httpx.HTTPError as exc:
            logger.warning(
                "connectors.revoke.transport_failed",
                provider=spec.provider,
                error_type=type(exc).__name__,
            )
            return
        if response.status_code >= 400:
            logger.warning(
                "connectors.revoke.rejected",
                provider=spec.provider,
                status=response.status_code,
            )
            return
        logger.info("connectors.revoke.ok", plugin_id=spec.id, provider=spec.provider)

    @staticmethod
    def _revoke_endpoint(provider: str) -> str | None:
        # Entra ID не публикует endpoint отзыва: согласие снимается в портале, поэтому
        # «отключение» для Outlook — локальное (секрет и связь удаляются).
        return GOOGLE_REVOKE_ENDPOINT if provider == "google" else None

    # ── helpers ────────────────────────────────────────────────────────────

    @staticmethod
    def _spec(plugin_id: str) -> PluginSpec:
        spec = plugin_spec(plugin_id)
        if spec is None:
            raise ConnectorNotFoundError(f"unknown plugin id {_clip(plugin_id)}")
        return spec

    def _require_box(self) -> ConnectorSecretBox:
        if self._box is None:
            raise ConnectorNotReadyError("CONNECTORS_SECRET_KEY is not configured")
        return self._box

    def _client_spec(self, provider: str) -> OAuthClientSpec:
        settings = self._settings
        if provider == "google":
            client_id = _secret(settings.google_client_id)
            client_secret = _secret(settings.google_client_secret)
            redirect_uri = (settings.google_redirect_uri or "").strip()
            if not (client_id and client_secret and redirect_uri):
                raise ConnectorNotConfiguredError("google OAuth client is not configured")
            return OAuthClientSpec(
                provider="google",
                client_id=client_id,
                client_secret=client_secret,
                redirect_uri=redirect_uri,
                authorize_endpoint=GOOGLE_AUTHORIZE_ENDPOINT,
                token_endpoint=GOOGLE_TOKEN_ENDPOINT,
                extra_authorize_params=(
                    ("access_type", "offline"),
                    ("prompt", "consent"),
                    ("include_granted_scopes", "true"),
                ),
                userinfo_endpoint=GOOGLE_USERINFO_ENDPOINT,
                revoke_endpoint=GOOGLE_REVOKE_ENDPOINT,
            )
        if provider == "microsoft":
            tenant = settings.ms_graph_tenant_or_common()
            client_id = _secret(settings.ms_graph_client_id)
            client_secret = _secret(settings.ms_graph_client_secret)
            if not (client_id and client_secret):
                raise ConnectorNotConfiguredError("microsoft OAuth client is not configured")
            authorize_endpoint, token_endpoint = microsoft_endpoints(tenant)
            redirect_uri = (settings.ms_graph_redirect_uri or "").strip()
            if not redirect_uri:
                raise ConnectorNotConfiguredError("microsoft redirect URI is not configured")
            return OAuthClientSpec(
                provider="microsoft",
                client_id=client_id,
                client_secret=client_secret,
                redirect_uri=redirect_uri,
                authorize_endpoint=authorize_endpoint,
                token_endpoint=token_endpoint,
                extra_authorize_params=(
                    ("response_mode", "query"),
                    ("prompt", "select_account"),
                ),
                userinfo_endpoint=microsoft_userinfo_endpoint(),
                # У Entra ID нет endpoint отзыва: согласие снимается в портале.
                revoke_endpoint=None,
            )
        raise ConnectorNotConfiguredError(f"unsupported OAuth provider {_clip(provider)!r}")

    async def _exchange(self, *, client: OAuthClientSpec, code: str, verifier: str) -> OAuthTokens:
        form = token_request_form(client, code=code, code_verifier=verifier)
        try:
            async with self._http() as http:
                response = await http.post(
                    client.token_endpoint,
                    data=form,
                    headers={"Accept": "application/json"},
                )
        except httpx.HTTPError as exc:
            logger.warning(
                "connectors.oauth.exchange_transport_failed",
                provider=client.provider,
                error_type=type(exc).__name__,
            )
            raise OAuthExchangeFailedError("token endpoint is unreachable") from exc
        if response.status_code != 200:
            logger.warning(
                "connectors.oauth.exchange_rejected",
                provider=client.provider,
                status=response.status_code,
            )
            raise OAuthExchangeFailedError(f"token endpoint returned HTTP {response.status_code}")
        try:
            payload = response.json()
        except ValueError as exc:
            raise OAuthExchangeFailedError("token endpoint returned a non-JSON body") from exc
        try:
            return parse_token_response(payload)
        except OAuthError as exc:
            logger.warning(
                "connectors.oauth.exchange_invalid",
                provider=client.provider,
                error_type=type(exc).__name__,
            )
            raise OAuthExchangeFailedError(str(exc)) from exc

    async def _account_label(self, *, client: OAuthClientSpec, access_token: str) -> str | None:
        """Адрес подключённого аккаунта из OIDC userinfo. Ошибка = пустая подпись.

        Токен уходит только провайдеру, которому он и принадлежит; тело ответа в лог не
        попадает — там бывает больше, чем адрес.
        """
        endpoint = client.userinfo_endpoint
        if not endpoint:
            return None
        try:
            async with self._http() as http:
                response = await http.get(
                    endpoint,
                    headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
                )
        except httpx.HTTPError as exc:
            logger.warning(
                "connectors.oauth.userinfo_transport_failed",
                provider=client.provider,
                error_type=type(exc).__name__,
            )
            return None
        if response.status_code != 200:
            logger.warning(
                "connectors.oauth.userinfo_rejected",
                provider=client.provider,
                status=response.status_code,
            )
            return None
        try:
            return parse_userinfo_email(response.json())
        except ValueError:
            logger.warning("connectors.oauth.userinfo_not_json", provider=client.provider)
            return None

    async def _refresh(self, *, client: OAuthClientSpec, refresh_token: str) -> OAuthTokens:
        """Обновить access token. Отказ провайдера — ``expired``, недоступность — ошибка."""
        form = refresh_request_form(client, refresh_token=refresh_token)
        try:
            async with self._http() as http:
                response = await http.post(
                    client.token_endpoint,
                    data=form,
                    headers={"Accept": "application/json"},
                )
        except httpx.HTTPError as exc:
            logger.warning(
                "connectors.oauth.refresh_transport_failed",
                provider=client.provider,
                error_type=type(exc).__name__,
            )
            raise OAuthExchangeFailedError("token endpoint is unreachable") from exc
        if response.status_code >= 500:
            # 5xx — провайдер лежит, согласие живо: связь не переводим в expired.
            logger.warning(
                "connectors.oauth.refresh_unavailable",
                provider=client.provider,
                status=response.status_code,
            )
            raise OAuthExchangeFailedError("token endpoint is unavailable")
        if response.status_code != 200:
            # 4xx у refresh — это invalid_grant: согласие снято или токен истёк.
            logger.warning(
                "connectors.oauth.refresh_rejected",
                provider=client.provider,
                status=response.status_code,
            )
            raise ConnectorExpiredError("provider rejected the refresh token")
        try:
            payload = response.json()
        except ValueError as exc:
            raise OAuthExchangeFailedError("token endpoint returned a non-JSON body") from exc
        try:
            return parse_token_response(payload)
        except OAuthError as exc:
            raise ConnectorExpiredError("refresh response holds no usable access token") from exc

    def _http(self) -> AbstractAsyncContextManager[httpx.AsyncClient]:
        if self._http_client_factory is not None:
            return self._http_client_factory()
        timeout = httpx.Timeout(self._settings.oauth_timeout_seconds)
        return httpx.AsyncClient(timeout=timeout)


def _secret(value: object) -> str:
    getter = getattr(value, "get_secret_value", None)
    if callable(getter):
        return str(getter()).strip()
    return str(value or "").strip()


def _encode_sealed(tokens: OAuthTokens, *, now: datetime) -> bytes:
    """Тело секрета: токены + когда выписан + на сколько.

    ``expires_in`` хранится отдельно от ``expires_at`` связи: первое — срок access
    token (обновляется), второе — срок согласия (refresh token), и путать их значит
    просить вход заново каждый час.
    """
    payload = {
        "access_token": tokens.access_token,
        "refresh_token": tokens.refresh_token,
        "token_type": tokens.token_type,
        "scopes": list(tokens.scopes),
        "obtained_at": now.isoformat(),
        "expires_in": tokens.expires_in,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _decode_sealed(raw: bytes) -> dict[str, object]:
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        msg = "connector secret payload must be an object"
        raise ValueError(msg)
    return payload


def _payload_str(payload: Mapping[str, object], key: str) -> str:
    value = payload.get(key)
    return value.strip() if isinstance(value, str) else ""


def _fresh(payload: Mapping[str, object], *, now: datetime) -> bool:
    """Действует ли access token. Нет ``expires_in`` — считаем, что не истёк."""
    raw = payload.get("expires_in")
    obtained = payload.get("obtained_at")
    if not isinstance(raw, int) or raw <= 0 or not isinstance(obtained, str):
        return True
    try:
        issued_at = datetime.fromisoformat(obtained)
    except ValueError:
        return True
    if issued_at.tzinfo is None:
        issued_at = issued_at.replace(tzinfo=UTC)
    return now + _ACCESS_TOKEN_SKEW < issued_at + timedelta(seconds=raw)


def _require(value: str, *, name: str) -> str:
    cleaned = (value or "").strip()
    if not cleaned:
        raise ValueError(f"{name} must not be empty")
    return cleaned


def _clip(value: str) -> str:
    text = (value or "").strip()
    return text if len(text) <= _DEFAULT_PROVIDER_ERROR_MAX else text[:_DEFAULT_PROVIDER_ERROR_MAX]


__all__ = [
    "ConnectResult",
    "ConnectStart",
    "ConnectorExpiredError",
    "ConnectorNotConfiguredError",
    "ConnectorNotConnectedError",
    "ConnectorNotFoundError",
    "ConnectorNotReadyError",
    "ConnectorOAuthError",
    "ConnectorOAuthService",
    "OAuthExchangeFailedError",
    "OAuthProviderDeniedError",
    "OAuthStateInvalidError",
    "build_connector_oauth_service",
]
