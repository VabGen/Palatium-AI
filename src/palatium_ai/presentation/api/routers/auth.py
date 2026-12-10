# src/palatium_ai/presentation/api/routers/auth.py

"""Auth helpers — development token mint + EDMS exchange + local IdP step-up stub."""

from __future__ import annotations

import html
import time

from typing import Any
from urllib.parse import urlparse

import httpx
import jwt

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, Field

from palatium_ai.infrastructure.security.sed_bearer_store import SedBearerStore, sed_exp_ttl_cap
from palatium_ai.presentation.security.deps import get_principal
from palatium_ai.presentation.security.jwt import JwtTokenService, JwtValidationError
from palatium_ai.presentation.security.principal import AuthPrincipal
from palatium_ai.presentation.security.sed_identity import (
    SedEmployeeProfile,
    SedMeIdentity,
    parse_sed_employee_profile,
    parse_sed_me_identity,
)

router = APIRouter()

# Same-origin avatar proxy: SED may return default bytes; keep a hard cap (Big Tech userinfo).
_EDMS_AVATAR_MAX_BYTES = 2 * 1024 * 1024
_EDMS_ME_AVATAR_PATH = "/api/auth/edms-me-avatar"


class DevTokenRequest(BaseModel):
    """Local UI bootstrap identity (development environment only)."""

    user_id: str = Field(min_length=1, max_length=128)
    org_id: str | None = Field(default=None, max_length=128)
    roles: tuple[str, ...] = Field(default_factory=tuple, max_length=16)


class DevTokenResponse(BaseModel):
    """Bearer access token for local chat shell."""

    access_token: str
    token_type: str = "bearer"  # noqa: S105 — OAuth token_type literal, not a secret
    expires_in: int


class DevHitlStepUpAssertion(BaseModel):
    """Minted step-up JWT for local IdP stub."""

    assertion: str
    card_id: str
    method: str


class EdmsExchangeUser(BaseModel):
    """Session userinfo from Канцлер ``/me`` + best-effort ``/employee/{id}`` (not JWT).

    ``displayName`` mirrors SED ``createFullNameWithInitial`` (e.g. ``Хомиченок А.В.``).
    ``avatarUrl`` is a same-origin Palatium proxy; the widget fetches it with the
    Palatium Bearer (SPA memory token — never put SED bearer in ``<img src>``).
    Phone/email/department come from ``EmployeeDto`` when ``GET api/employee/{id}``
    succeeds — used to fill Settings and to ground the assistant self-card.
    """

    id: str
    org_id: str = Field(serialization_alias="orgId")
    first_name: str | None = Field(default=None, serialization_alias="firstName")
    last_name: str | None = Field(default=None, serialization_alias="lastName")
    middle_name: str | None = Field(default=None, serialization_alias="middleName")
    display_name: str | None = Field(default=None, serialization_alias="displayName")
    avatar_url: str | None = Field(default=None, serialization_alias="avatarUrl")
    phone: str | None = None
    email: str | None = None
    extension_number: str | None = Field(default=None, serialization_alias="extensionNumber")
    office_room: str | None = Field(default=None, serialization_alias="officeRoom")
    department: str | None = None
    post: str | None = None
    full_post_name: str | None = Field(default=None, serialization_alias="fullPostName")


class EdmsExchangeResponse(BaseModel):
    """Palatium access JWT after SED live validation (ADR 0031)."""

    access_token: str
    token_type: str = "bearer"  # noqa: S105 — OAuth token_type literal, not a secret
    expires_in: int
    user: EdmsExchangeUser


class EdmsExchangeRequest(BaseModel):
    """Optional exchange body (SED bearer stays in Authorization)."""

    token_id: str | None = Field(default=None, alias="tokenId", max_length=128)
    access_token: str | None = Field(
        default=None,
        alias="accessToken",
        max_length=8192,
        description="Current Palatium JWT for actor fence on re-exchange",
    )

    model_config = {"populate_by_name": True}


def _sed_bearer_from_request(request: Request) -> str:
    header = request.headers.get("Authorization")
    if header is None or not header.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing SED bearer")
    sed_bearer = header[7:].strip()
    if not sed_bearer:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Empty SED bearer")
    return sed_bearer


def _normalize_sed_id(value: object) -> str | None:
    """Normalize SED ``id`` / ``orgId`` from raw JSON (not via CurrentUser wire model)."""
    from palatium_ai.presentation.security.sed_identity import normalize_sed_id

    return normalize_sed_id(value)


def _sed_me_invalid() -> HTTPException:
    """Upstream me body unusable — not a token rejection (avoids widget refresh loops)."""
    return HTTPException(
        status_code=status.HTTP_502_BAD_GATEWAY,
        detail={"code": "sed_me_invalid", "message": "SED identity response is incomplete"},
    )


def _parse_sed_me(payload: object) -> SedMeIdentity:
    """Read actor + chrome identity from raw ``/api/employee/me`` JSON."""
    identity = parse_sed_me_identity(payload)
    if identity is None:
        raise _sed_me_invalid()
    return identity


def _exchange_user_from_me(
    identity: SedMeIdentity,
    profile: SedEmployeeProfile | None = None,
) -> EdmsExchangeUser:
    """Map me + optional EmployeeDto whitelist to exchange userinfo."""
    card = profile or SedEmployeeProfile()
    return EdmsExchangeUser(
        id=identity.user_id,
        org_id=identity.org_id,
        first_name=identity.first_name,
        last_name=identity.last_name,
        middle_name=identity.middle_name,
        display_name=identity.display_name,
        avatar_url=_EDMS_ME_AVATAR_PATH,
        phone=card.phone,
        email=card.email,
        extension_number=card.extension_number,
        office_room=card.office_room,
        department=card.department,
        post=card.post,
        full_post_name=card.full_post_name,
    )


async def _fetch_sed_me(*, base: str, sed_bearer: str, timeout_seconds: float, tls_verify: bool) -> object:
    me_url = f"{base}/api/employee/me"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds), verify=tls_verify) as client:
            response = await client.get(
                me_url,
                headers={"Authorization": f"Bearer {sed_bearer}", "Accept": "application/json"},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SED unreachable during exchange",
        ) from exc
    # Token / ACL failures must stay distinct from sed_me_invalid (502) so the widget
    # only refreshes on true 401 from SED auth — not on a broken me payload.
    if response.status_code == 401:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "sed_unauthorized", "message": "SED rejected the user token"},
        )
    if response.status_code == 403:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "sed_forbidden", "message": "SED denied employee/me"},
        )
    if response.status_code >= 500:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SED error during exchange",
        )
    if response.status_code != 200:
        raise _sed_me_invalid()
    try:
        return response.json()
    except ValueError as exc:
        raise _sed_me_invalid() from exc


async def _fetch_sed_employee_profile(
    *,
    base: str,
    sed_bearer: str,
    employee_id: str,
    timeout_seconds: float,
    tls_verify: bool,
) -> SedEmployeeProfile | None:
    """Best-effort ``GET api/employee/{id}`` for Settings/self card; never fails exchange."""
    eid = employee_id.strip()
    if not eid:
        return None
    url = f"{base}/api/employee/{eid}"
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds), verify=tls_verify) as client:
            response = await client.get(
                url,
                headers={"Authorization": f"Bearer {sed_bearer}", "Accept": "application/json"},
            )
    except httpx.HTTPError:
        return None
    if response.status_code != 200:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    return parse_sed_employee_profile(payload)


def _profile_from_me_fallback(me_payload: object) -> SedEmployeeProfile | None:
    """When employee/{id} is unavailable, still surface departmentName from /me."""
    if not isinstance(me_payload, dict):
        return None
    dept = me_payload.get("departmentName")
    full_post = me_payload.get("fullPostName")
    dept_s = dept.strip() if isinstance(dept, str) and dept.strip() else None
    post_s = full_post.strip() if isinstance(full_post, str) and full_post.strip() else None
    if dept_s is None and post_s is None:
        return None
    return SedEmployeeProfile(department=dept_s, full_post_name=post_s)


def _optional_palatium_principal(tokens: JwtTokenService, access_token: str | None) -> AuthPrincipal | None:
    """Verify optional Palatium JWT for fence; invalid/expired → treat as primary exchange."""
    raw = (access_token or "").strip()
    if not raw:
        return None
    try:
        return tokens.verify_bearer(raw)
    except JwtValidationError:
        return None


def _jti_from_access_token(access_token: str) -> str:
    """Read ``jti`` from a just-minted Palatium JWT (signature already under our key)."""
    try:
        claims = jwt.decode(access_token, options={"verify_signature": False})
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Minted token missing jti",
        ) from exc
    jti = claims.get("jti")
    if not isinstance(jti, str) or not jti.strip():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Minted token missing jti",
        )
    return jti.strip()


async def _read_exchange_body(request: Request) -> EdmsExchangeRequest:
    """Parse optional JSON body; empty / non-JSON → defaults (Authorization carries SED)."""
    from pydantic import ValidationError

    raw = await request.body()
    if not raw.strip():
        return EdmsExchangeRequest()
    try:
        return EdmsExchangeRequest.model_validate_json(raw)
    except ValidationError, ValueError, UnicodeError:
        return EdmsExchangeRequest()


def _apply_actor_fence(prior: AuthPrincipal | None, *, user_id: str) -> str | None:
    """Return prior jti when fence passes; raise on actor mismatch."""
    if prior is None:
        return None
    if prior.subject.strip() != user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "sed_actor_mismatch",
                "message": "SED identity does not match current Palatium session",
            },
        )
    jti = prior.token_id
    return jti.strip() if isinstance(jti, str) and jti.strip() else None


def _session_ttl_seconds(*, exchange_ttl: int, sed_binding_ttl: int) -> int:
    """Palatium session TTL bounded by the SED binding it can actually use (ADR 0031).

    The widget re-exchanges on a Palatium 401 only. If the JWT outlived the Redis
    binding, there would be a window where the session looks valid but every EDMS tool
    gets ``sed_token_missing`` — no 401, hence no re-exchange. Minting with
    ``min(exchange_ttl, binding_ttl)`` turns the 401 into the rebind trigger that fires
    before (or with) the old binding's death.
    """
    return max(1, min(int(exchange_ttl), int(sed_binding_ttl)))


def _reject_token_id_mismatch(*, token_id_hint: str | None, user_id: str) -> None:
    if token_id_hint is None:
        return
    normalized_hint = _normalize_sed_id(token_id_hint)
    if normalized_hint is None or normalized_hint != user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "sed_token_mismatch",
                "message": "tokenId does not match SED identity",
            },
        )


def _enforce_subject_rate_limit(request: Request, *, user_id: str) -> None:
    subject_limiter = getattr(request.app.state, "edms_exchange_subject_limiter", None)
    if subject_limiter is None:
        return
    allowed, retry_after = subject_limiter.allow(f"sub:{user_id}")
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too Many Requests",
            headers={"Retry-After": str(retry_after)},
        )


def _require_store(request: Request) -> SedBearerStore:
    resources = getattr(request.app.state, "resources", None)
    store: SedBearerStore | None = getattr(resources, "sed_bearer_store", None) if resources else None
    if store is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SED bearer store unavailable",
        )
    return store


@router.post("/edms-exchange", response_model=EdmsExchangeResponse, response_model_by_alias=True)
async def exchange_edms_bearer(request: Request) -> EdmsExchangeResponse:
    """Validate Канцлер access via live ``/api/employee/me``, mint Palatium JWT, store SED bearer.

    Order after middlewares (Origin → IP rate limit): SED bearer → me → fence →
    per-subject limit → mint → store. Identity only from raw me JSON.
    """
    settings = request.app.state.settings
    base = (settings.mcp.edms_base_url or "").strip().rstrip("/")
    if not base:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="EDMS_BASE_URL is not configured for exchange",
        )
    payload_body = await _read_exchange_body(request)
    sed_bearer = _sed_bearer_from_request(request)
    me_payload = await _fetch_sed_me(
        base=base,
        sed_bearer=sed_bearer,
        timeout_seconds=float(settings.mcp.timeout_seconds),
        tls_verify=settings.mcp.edms_tls_verify,
    )
    identity = _parse_sed_me(me_payload)
    employee_profile = await _fetch_sed_employee_profile(
        base=base,
        sed_bearer=sed_bearer,
        employee_id=identity.user_id,
        timeout_seconds=float(settings.mcp.timeout_seconds),
        tls_verify=settings.mcp.edms_tls_verify,
    )
    if employee_profile is None:
        employee_profile = _profile_from_me_fallback(me_payload)

    tokens: JwtTokenService = request.app.state.token_service
    prior = _optional_palatium_principal(tokens, payload_body.access_token)
    prior_jti = _apply_actor_fence(prior, user_id=identity.user_id)
    _reject_token_id_mismatch(token_id_hint=payload_body.token_id, user_id=identity.user_id)
    _enforce_subject_rate_limit(request, user_id=identity.user_id)
    store = _require_store(request)

    bind_ttl = sed_exp_ttl_cap(sed_bearer, fallback_ttl=settings.mcp.edms_sed_bearer_ttl_cap)
    if bind_ttl <= 0:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "sed_unauthorized", "message": "SED rejected the user token"},
        )

    try:
        access_token, expires_in = tokens.issue_access_token(
            subject=identity.user_id,
            org_id=identity.org_id,
            roles=(),
            ttl_seconds=_session_ttl_seconds(
                exchange_ttl=settings.mcp.edms_exchange_ttl_seconds,
                sed_binding_ttl=bind_ttl,
            ),
        )
    except JwtValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    new_jti = _jti_from_access_token(access_token)
    await store.put(
        subject=identity.user_id,
        jti=new_jti,
        sed_bearer=sed_bearer,
        ttl_seconds=bind_ttl,
    )
    if prior_jti is not None and prior_jti != new_jti:
        await store.delete(subject=identity.user_id, jti=prior_jti)

    # I8: chrome already has FIO; profile slot must too or «как меня зовут?» re-asks.
    resources = getattr(request.app.state, "resources", None)
    memory_port = getattr(resources, "memory_port", None) if resources is not None else None
    if memory_port is not None:
        from palatium_ai.application.services.sed_profile_seed import seed_preferred_name_from_sed

        await seed_preferred_name_from_sed(memory_port, identity=identity)

    return EdmsExchangeResponse(
        access_token=access_token,
        expires_in=expires_in,
        user=_exchange_user_from_me(identity, employee_profile),
    )


async def _sed_bearer_for_principal(request: Request, principal: AuthPrincipal) -> str | None:
    """Resolve Канцлер bearer for the actor (store/smoke). Avoid ContextVar across BaseHTTPMiddleware."""
    settings = request.app.state.settings
    source = settings.mcp.resolve_sed_bearer_source()
    if source == "smoke":
        secret = settings.mcp.edms_user_bearer
        if secret is None:
            return None
        text = secret.get_secret_value().strip()
        return text or None
    if source != "store":
        return None
    jti = principal.token_id
    if not isinstance(jti, str) or not jti.strip():
        return None
    store = _require_store(request)
    return await store.get(subject=principal.subject, jti=jti.strip())


@router.get("/edms-me-avatar")
async def edms_me_avatar(request: Request) -> Response:
    """Proxy SED ``GET api/employee/{id}/avatar_small`` for the authenticated actor.

    SPA Bearer stays in memory — ``<img src>`` cannot attach Authorization, so the
    widget fetches this path with the Palatium JWT and materializes a blob URL.
    """
    principal = get_principal(request)
    sed_bearer = await _sed_bearer_for_principal(request, principal)
    if not sed_bearer:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "sed_token_missing", "message": "SED bearer not bound for avatar"},
        )
    settings = request.app.state.settings
    base = (settings.mcp.edms_base_url or "").strip().rstrip("/")
    if not base:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="EDMS_BASE_URL is not configured for avatar proxy",
        )
    employee_id = principal.subject.strip()
    if not employee_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing subject")
    avatar_url = f"{base}/api/employee/{employee_id}/avatar_small"
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(float(settings.mcp.timeout_seconds)),
            verify=settings.mcp.edms_tls_verify,
        ) as client:
            upstream = await client.get(
                avatar_url,
                headers={"Authorization": f"Bearer {sed_bearer}", "Accept": "*/*"},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="SED unreachable during avatar fetch",
        ) from exc
    if upstream.status_code in {401, 403}:
        raise HTTPException(
            status_code=upstream.status_code,
            detail={"code": "sed_forbidden", "message": "SED denied avatar"},
        )
    if upstream.status_code == 404:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Avatar not found")
    if upstream.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="SED avatar response unusable",
        )
    body = upstream.content
    if len(body) == 0:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Avatar empty")
    if len(body) > _EDMS_AVATAR_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="SED avatar exceeds size cap",
        )
    media = upstream.headers.get("content-type") or "application/octet-stream"
    return Response(
        content=body,
        media_type=media.split(";")[0].strip() or "application/octet-stream",
        headers={"Cache-Control": "private, max-age=300"},
    )


@router.post("/dev-token", response_model=DevTokenResponse)
async def issue_dev_token(body: DevTokenRequest, request: Request) -> DevTokenResponse:
    """Mint HS* JWT for local UI. Disabled outside `development`."""
    settings = request.app.state.settings
    if settings.app.environment != "development":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dev token endpoint is only available in development",
        )
    tokens: JwtTokenService = request.app.state.token_service
    admin_roles = settings.security.admin_role_set
    manager_roles = settings.security.manager_role_set
    privileged = admin_roles | manager_roles
    safe_roles = tuple(role for role in body.roles if role.strip() not in privileged)
    try:
        token, ttl = tokens.issue_dev_token(
            subject=body.user_id,
            org_id=body.org_id,
            roles=safe_roles,
        )
    except JwtValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    return DevTokenResponse(access_token=token, expires_in=ttl)


@router.get("/dev-hitl-step-up", response_model=None)
async def issue_dev_hitl_step_up(
    request: Request,
    card_id: str = Query(min_length=1, max_length=64),
    subject: str = Query(min_length=1, max_length=128),
    challenge: str = Query(default="", max_length=512),
    required_acr: str = Query(default="urn:palatium:acr:step-up", max_length=256),
    card_claim: str = Query(default="hitl_card_id", max_length=64),
    method: str = Query(default="idp_acr", max_length=32),
    return_origin: str | None = Query(default=None, max_length=512),
) -> HTMLResponse | JSONResponse:
    """Local IdP stand-in: mint bound step-up JWT (HTML postMessage or JSON).

    Disabled outside ``development``. Production must use a real IdP authorize URL.
    """
    _ = challenge
    settings = request.app.state.settings
    if settings.app.environment != "development":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Dev HITL step-up stub is only available in development",
        )
    if settings.security.jwt_secret is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="JWT_SECRET required to mint dev step-up assertions",
        )
    if not settings.security.jwt_algorithm.startswith("HS"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Dev HITL step-up stub requires HS* JWT_ALGORITHM",
        )

    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": subject.strip(),
        "iat": now,
        "exp": now + min(300, settings.security.hitl_step_up_max_age_seconds),
        "acr": required_acr.strip() or "urn:palatium:acr:step-up",
        card_claim.strip() or "hitl_card_id": card_id.strip(),
    }
    if method.strip().lower() == "webauthn":
        claims["amr"] = ["webauthn"]
    if settings.security.jwt_issuer:
        claims["iss"] = settings.security.jwt_issuer
    if settings.security.jwt_audience:
        claims["aud"] = settings.security.jwt_audience

    assertion = jwt.encode(
        claims,
        settings.security.jwt_secret.get_secret_value(),
        algorithm=settings.security.jwt_algorithm,
    )
    accept = (request.headers.get("accept") or "").lower()
    if "application/json" in accept:
        return JSONResponse(
            DevHitlStepUpAssertion(
                assertion=assertion,
                card_id=card_id,
                method=method,
            ).model_dump()
        )

    target_origin = _safe_return_origin(return_origin)
    safe_assertion = html.escape(assertion, quote=True)
    safe_origin = html.escape(target_origin or "", quote=True)
    page = f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"/><title>Dev HITL step-up</title></head>
<body>
<p>Dev IdP stub — posting step-up assertion to opener…</p>
<script>
(function () {{
  var assertion = "{safe_assertion}";
  var target = "{safe_origin}";
  var payload = {{ type: "palatium.hitl.step_up", assertion: assertion }};
  if (window.opener && target) {{
    window.opener.postMessage(payload, target);
  }}
  document.body.insertAdjacentHTML("beforeend", "<p>Done. You can close this window.</p>");
}})();
</script>
</body></html>
"""
    return HTMLResponse(content=page)


def _safe_return_origin(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    cleaned = value.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return None
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        # Origin must be scheme://host[:port] only.
        return f"{parsed.scheme}://{parsed.netloc}"
    return cleaned
