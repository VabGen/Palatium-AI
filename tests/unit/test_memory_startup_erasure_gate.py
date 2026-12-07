# tests/unit/test_memory_startup_erasure_gate.py

"""Design spec (2026-11-27): deployed environments must refuse a memory backend that
cannot delete.

``MEMORY_BACKEND=mem0|graphiti`` wires an adapter whose ``forget`` returns ``False`` and
whose ``clear_namespace`` returns ``0`` (``mem0_adapter.py:235-248``,
``graphiti_adapter.py:211-224``). In staging/production that is a memory store where the
user's "forget" and "clear all" HITL cards succeed while nothing is erased — the probe
only writes a warning (``presentation/api/routers/health.py:42-45``).

The gate is a cross-config ``Settings`` validator (``core/config/settings.py``): it is the
only place that sees both ``app.environment`` and ``memory.backend`` without ``core``
importing ``domain``. It also refuses ``MEMORY_CROSS_ENCODER_RERANK=true`` in
staging/production, because the only provider wired today is ``TokenOverlapCrossEncoder``
— a lexical stub (``bootstrap.py:241-245``) — so the flag would silently mean "stub on".

Implemented 2026-11-27 (``_deployed_environment_refuses_memory_that_cannot_erase``); the
allowed-environment controls below are the other half of the contract. No new env key is
involved: the gate reads existing flags.
"""

from __future__ import annotations

from typing import Literal

import pytest

from pydantic import ValidationError

from palatium_ai.core.config.app import AppConfig
from palatium_ai.core.config.memory import MemoryConfig
from palatium_ai.core.config.settings import Settings

_Environment = Literal["development", "staging", "production"]
_Backend = Literal["postgres", "mem0", "graphiti"]


@pytest.fixture(autouse=True)
def _deploy_valid_ambient_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Do not let the lab working profile decide a deployed-environment contract test.

    ``Settings`` builds its sub-configs from ``env/.env`` (working compose: loopback
    CORS, lab EDMS URL), which the deployed fail-closed gate rightly refuses. Pin only
    the deploy-required keys so this module tests the memory gate. Product gates stay.
    """
    monkeypatch.setenv("CORS_ORIGINS", "https://palatium.internal")
    monkeypatch.setenv("EDMS_SED_BEARER_SOURCE", "store")
    monkeypatch.setenv("EDMS_FORWARD_INBOUND_BEARER", "false")
    monkeypatch.setenv("EDMS_BASE_URL", "https://edms.palatium.internal")
    monkeypatch.setenv("EDMS_EXCHANGE_ORIGINS", "https://palatium.internal")
    monkeypatch.setenv("EDMS_SED_BEARER_TTL_CAP", "3600")


@pytest.mark.parametrize("backend", ("mem0", "graphiti"))
@pytest.mark.parametrize("environment", ("staging", "production"))
def test_deployed_environment_refuses_a_backend_without_erasure(backend: _Backend, environment: _Environment) -> None:
    with pytest.raises(ValidationError, match="MEMORY_BACKEND"):
        Settings(app=AppConfig(environment=environment), memory=MemoryConfig(backend=backend))


def test_development_still_allows_an_experimental_backend() -> None:
    settings = Settings(app=AppConfig(environment="development"), memory=MemoryConfig(backend="mem0"))
    assert settings.memory.backend == "mem0"


def test_deployed_environment_accepts_the_postgres_backend() -> None:
    settings = Settings(app=AppConfig(environment="production"), memory=MemoryConfig(backend="postgres"))
    assert settings.memory.backend == "postgres"


@pytest.mark.parametrize("environment", ("staging", "production"))
def test_deployed_environment_refuses_the_cross_encoder_stub(environment: _Environment) -> None:
    """No provider key exists today; the honest gate is "the stub is not a production CE"."""
    with pytest.raises(ValidationError, match="MEMORY_CROSS_ENCODER_RERANK"):
        Settings(app=AppConfig(environment=environment), memory=MemoryConfig(cross_encoder_rerank=True))


def test_development_still_allows_the_cross_encoder_stub() -> None:
    settings = Settings(app=AppConfig(environment="development"), memory=MemoryConfig(cross_encoder_rerank=True))
    assert settings.memory.cross_encoder_rerank is True


@pytest.mark.parametrize("typo", ("Prod", "production ", "stagingg", "prd", ""))
def test_environment_typo_cannot_switch_the_gate_off(typo: str) -> None:
    """``ENVIRONMENT`` is a closed ``Literal``: a typo fails the boot, it does not fall back.

    The gate keys off ``app.environment in {"staging", "production"}``. If an unknown value
    were coerced or defaulted to ``development``, ``ENVIRONMENT=Prod`` would silently
    re-enable mem0/graphiti — deleting nothing while the cards report success. So the
    unknown value must be a hard validation error, raised before the memory validator runs.
    """
    with pytest.raises(ValidationError, match="environment"):
        AppConfig(environment=typo)  # type: ignore[arg-type]  # the typo *is* the test input


def test_the_gate_cannot_be_reached_with_an_unvalidated_environment() -> None:
    """A settings object cannot be built with a typo even when the memory flag is unsafe."""
    with pytest.raises(ValidationError):
        Settings.model_validate(
            {"app": {"environment": "Prod"}, "memory": {"backend": "mem0"}},
        )


def test_a_bad_environment_error_names_the_value_but_never_a_secret(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The boot failure operator sees must quote the typo, not the secrets beside it.

    ``Settings()`` is built from the process environment plus ``env/.env``. Only the failing
    model is rendered, and its input is the offending ``ENVIRONMENT`` value itself — so the
    ``JWT_SECRET``/``POSTGRES_PASSWORD`` sitting in the same environment are not part of the
    message. This test pins that property: it is the difference between "the operator reads
    the typo" and "the operator reads the typo and pastes a credential into a ticket".
    """
    secrets_by_key = {
        "JWT_SECRET": "sk-live-empty-fjord-1234567890",
        "POSTGRES_PASSWORD": "pg-раз-два-три-0987654321",
        "HITL_SIGNING_SECRET": "hitl-sign-abcdef-000111222",
    }
    monkeypatch.setenv("ENVIRONMENT", "Prod")
    for key, value in secrets_by_key.items():
        monkeypatch.setenv(key, value)

    with pytest.raises(ValidationError) as caught:
        Settings()

    text = str(caught.value)
    assert "'Prod'" in text, "the operator must see the offending value"
    assert "literal_error" in text
    for value in secrets_by_key.values():
        assert value not in text
