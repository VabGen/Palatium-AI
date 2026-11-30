# tests/unit/test_memory_reason_tokens.py

"""Memory API answers with a typed refusal, not with its own English prose (F28).

Before the fix the router chose ``403`` over ``400`` by matching English substrings
(``"must match authenticated"``) in the exception message, and the message itself went
to the person verbatim: a Russian UI showed ``scope_id must match authenticated user``
or ``Secret pattern detected in memory_save_text``. Two pins follow from that:

* the status comes from the exception *class* — rewording the message changes nothing;
* the body is a token from a closed list — the client catalog owns the sentence.

The prose stays available to operators through the exception and the structured log.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Final
from unittest.mock import AsyncMock

import pytest

from fastapi import FastAPI, status
from fastapi.testclient import TestClient

from palatium_ai.core.security.secret_scanner import SecretScanError
from palatium_ai.domain.policies.memory_namespace import (
    MEMORY_SCOPE_DENIED,
    MemoryNamespaceBinding,
    MemoryNamespacePolicy,
    MemoryScopeDeniedError,
)
from palatium_ai.presentation.api.routers import memory
from palatium_ai.presentation.security.principal import AuthPrincipal

_OWNER: Final = "user-1"
_ORG: Final = "org-1"
_THREAD: Final = "thread-1"
_REASONS: Final = (
    memory.MEMORY_UNAVAILABLE,
    memory.MEMORY_DISABLED_FOR_SESSION,
    memory.MEMORY_REQUEST_INVALID,
    memory.MEMORY_TEXT_SECRET_DETECTED,
    MEMORY_SCOPE_DENIED,
)


def _bind(**overrides: object) -> MemoryNamespaceBinding:
    kwargs: dict[str, object] = {
        "namespace_kind": "user",
        "requested_scope_id": "",
        "owner_user_id": _OWNER,
        "org_id": _ORG,
        "thread_id": _THREAD,
    }
    kwargs.update(overrides)
    return MemoryNamespacePolicy.bind_scope(**kwargs)  # type: ignore[arg-type]


# ── Domain: the security refusal has a type ───────────────────────────────────


@pytest.mark.parametrize(
    "kind,requested,org_id",
    (
        ("user", "user-victim", _ORG),
        ("thread", "thread-other", _ORG),
        ("org", "org-other", _ORG),
        ("org", "", None),
        ("org", "org-other", None),
    ),
)
def test_every_scope_mismatch_is_the_typed_denial(kind: str, requested: str, org_id: str | None) -> None:
    """A client naming another tenant/user/thread is a denial, not a malformed request."""
    with pytest.raises(MemoryScopeDeniedError) as raised:
        _bind(namespace_kind=kind, requested_scope_id=requested, org_id=org_id)
    assert raised.value.code == MEMORY_SCOPE_DENIED


@pytest.mark.parametrize(
    "kind,owner,thread",
    (
        ("folder", _OWNER, _THREAD),
        ("user", "   ", _THREAD),
        ("thread", _OWNER, "   "),
    ),
)
def test_a_malformed_request_stays_a_plain_value_error(kind: str, owner: str, thread: str) -> None:
    """Input mistakes are ``400``; the denial class must not swallow them."""
    with pytest.raises(ValueError) as raised:
        _bind(namespace_kind=kind, owner_user_id=owner, thread_id=thread)
    assert not isinstance(raised.value, MemoryScopeDeniedError)


def test_the_denial_is_still_a_value_error_for_existing_callers() -> None:
    """Three services catch ``ValueError``; typing the kind must not break them."""
    with pytest.raises(ValueError):
        _bind(requested_scope_id="user-victim")


def test_a_bound_scope_is_untouched_by_the_new_type() -> None:
    """The happy path still binds the authenticated identity, not the requested one."""
    binding = _bind(namespace_kind="user", requested_scope_id=_OWNER)
    assert binding.scope_id == _OWNER


def test_an_empty_org_scope_still_binds_the_tenant_claim() -> None:
    """Control: omitting ``scope_id`` for the org namespace is valid, not a denial."""
    binding = _bind(namespace_kind="org", requested_scope_id="")
    assert binding.scope_id == _ORG


# ── Router: status from the type, detail from the token list ──────────────────


def test_a_reworded_denial_still_answers_403() -> None:
    """Guard against bringing the substring decision back.

    The message no longer contains ``must match authenticated``; the status must not
    depend on it.
    """
    err = memory._http_error_for_memory_request(MemoryScopeDeniedError("совсем другой текст отказа"))
    assert err.status_code == status.HTTP_403_FORBIDDEN
    assert err.detail == MEMORY_SCOPE_DENIED


def test_the_old_sentence_alone_no_longer_grants_403() -> None:
    """A plain ``ValueError`` whose prose used to match is an invalid request now."""
    err = memory._http_error_for_memory_request(ValueError("scope_id must match authenticated user"))
    assert err.status_code == status.HTTP_400_BAD_REQUEST
    assert err.detail == memory.MEMORY_REQUEST_INVALID


def test_a_secret_in_the_payload_has_its_own_reason() -> None:
    """The scanner's internal field name must not become the person's explanation."""
    err = memory._http_error_for_memory_request(SecretScanError("Secret pattern detected in memory_save_text"))
    assert err.status_code == status.HTTP_400_BAD_REQUEST
    assert err.detail == memory.MEMORY_TEXT_SECRET_DETECTED


@pytest.mark.parametrize("reason", _REASONS)
def test_every_reason_is_a_token_not_a_sentence(reason: str) -> None:
    """The vocabulary is machine-shaped: lowercase snake case, no spaces."""
    assert reason == reason.strip()
    assert " " not in reason
    assert reason.replace("_", "").isalnum()


# ── Router surface: what actually reaches the HTTP body ───────────────────────


def _api(monkeypatch: pytest.MonkeyPatch, *, service: object | None, session: object | None = None) -> TestClient:
    app = FastAPI()
    app.include_router(memory.router, prefix="/api/memory")
    resources = SimpleNamespace(
        session_service=AsyncMock(),
        memory_save_service=service,
        memory_forget_service=service,
        memory_consolidate_service=service,
        memory_clear_service=service,
    )
    monkeypatch.setattr(memory, "get_app_resources", lambda _app: resources)
    monkeypatch.setattr(
        memory,
        "get_principal",
        lambda _req: AuthPrincipal(subject=_OWNER, org_id=_ORG, roles=frozenset({"user"})),
    )
    monkeypatch.setattr(memory, "ensure_session_for_principal", AsyncMock(return_value=session))
    return TestClient(app)


def test_a_missing_facade_answers_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """503 used to say ``Memory clear unavailable``; the token is what the client maps."""
    client = _api(monkeypatch, service=None)
    response = client.post("/api/memory/save", json={"thread_id": _THREAD, "text": "x", "entry_key": "k"})
    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    assert response.json()["detail"] == memory.MEMORY_UNAVAILABLE


def test_a_typed_denial_reaches_the_body_as_the_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """End to end: the person's client receives ``memory_scope_denied``, not the sentence."""
    service = SimpleNamespace(
        request_save=AsyncMock(side_effect=MemoryScopeDeniedError("scope_id must match authenticated user"))
    )
    client = _api(monkeypatch, service=service)
    response = client.post(
        "/api/memory/save",
        json={
            "thread_id": _THREAD,
            "text": "x",
            "entry_key": "k",
            "namespace_kind": "user",
            "scope_id": "user-victim",
        },
    )
    assert response.status_code == status.HTTP_403_FORBIDDEN
    assert response.json()["detail"] == MEMORY_SCOPE_DENIED


def test_the_invalid_request_body_carries_no_service_prose(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stage ``ValueError`` used to leak ``memory_type must be …`` into the toast."""
    service = SimpleNamespace(
        request_save=AsyncMock(side_effect=ValueError("memory_type must be preference|fact|incident|episode"))
    )
    client = _api(monkeypatch, service=service)
    response = client.post("/api/memory/save", json={"thread_id": _THREAD, "text": "x", "entry_key": "k"})
    assert response.status_code == status.HTTP_400_BAD_REQUEST
    body = response.json()
    assert body["detail"] == memory.MEMORY_REQUEST_INVALID
    assert "memory_type" not in str(body)


def test_a_disabled_memory_session_answers_a_token(monkeypatch: pytest.MonkeyPatch) -> None:
    """The 409 used to print ``use_memory is disabled for this session``."""
    service = SimpleNamespace(request_extract=AsyncMock())
    client = _api(monkeypatch, service=service, session=SimpleNamespace(context={"use_memory": False}))
    response = client.post("/api/memory/extract", json={"thread_id": _THREAD})
    assert response.status_code == status.HTTP_409_CONFLICT
    assert response.json()["detail"] == memory.MEMORY_DISABLED_FOR_SESSION
    service.request_extract.assert_not_awaited()
