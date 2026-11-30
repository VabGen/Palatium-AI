"""``ENVIRONMENT`` must not be able to *switch off* a guard by being misspelled.

Two different layers enforce the same rule, and they fail differently:

* ``Settings`` (``AppConfig.environment``) is a ``Literal`` — a typo raises at load, so the
  API cannot boot with ``ENVIRONMENT=prodction`` and silently skip every staging/production
  check in ``presentation/app.py`` / ``blob/factory.py`` / ``scanning/factory.py``.
* The standalone MCP stubs do not load ``Settings`` (separate processes), so they read the
  variable directly. Their old predicate was ``environment not in {staging, production}`` —
  a misspelled value therefore *allowed* anonymous MCP when ``MCP_ALLOW_ANON=1``. The
  predicate is now allow-listed to explicit local values, so anything unknown denies.
"""

from __future__ import annotations

import pytest

from pydantic import ValidationError

from mcp_servers import mcp_stub_auth
from palatium_ai.core.config.app import AppConfig
from palatium_ai.core.config.memory import MemoryConfig
from palatium_ai.core.config.settings import Settings


@pytest.mark.parametrize("value", ("prod", "prodction", "stagin", "Production!"))
def test_settings_rejects_environment_typos(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("ENVIRONMENT", value)
    with pytest.raises(ValidationError, match="ENVIRONMENT"):
        AppConfig()


@pytest.mark.parametrize("value", ("development", "staging", "production"))
def test_settings_accepts_the_closed_set(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("ENVIRONMENT", value)
    assert AppConfig().environment == value


def test_settings_environment_is_a_literal_field() -> None:
    """Guard the guard: a plain ``str`` here would re-open the typo hole."""
    annotation = Settings.model_fields["app"].annotation
    assert annotation is AppConfig
    assert "Literal" in str(AppConfig.model_fields["environment"].annotation)


_SECRET_SENTINELS = {
    "JWT_SECRET": "sent-jwt-5b1d4c",
    "POSTGRES_PASSWORD": "sent-pg-9a7e2f",
    "HITL_SIGNING_SECRET": "sent-hitl-3c8d1a",
    "HITL_NOTIFY_SMTP_PASSWORD": "sent-smtp-6e2b4d",
}


def test_an_environment_typo_never_prints_a_secret(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail-closed must not trade a guard for a credential in the boot log.

    A field-level error renders ``input_value`` for the *failing* field only — here the
    typo — so it is safe to let this ``ValidationError`` reach the console. The property is
    pinned structurally (one entry, ``loc == ('ENVIRONMENT',)``, ``input`` is the string)
    *and* negatively (none of the configured secrets appear in ``str`` or in the payload).
    """
    for key, value in _SECRET_SENTINELS.items():
        monkeypatch.setenv(key, value)
    monkeypatch.setenv("ENVIRONMENT", "prodction")

    with pytest.raises(ValidationError) as caught:
        Settings()

    errors = caught.value.errors()
    assert [(error["loc"], error["type"]) for error in errors] == [(("ENVIRONMENT",), "literal_error")]
    assert errors[0]["input"] == "prodction"

    rendered = str(caught.value) + repr(errors)
    for value in _SECRET_SENTINELS.values():
        assert value not in rendered, "a secret reached the configuration-failure message"


def test_the_cross_config_refusal_does_not_dump_the_settings_source(monkeypatch: pytest.MonkeyPatch) -> None:
    """A model-level gate must not hand back the env surface that produced it.

    For a model-level ``ValueError`` pydantic attaches the **whole merged source dict** as
    ``input``: every key of ``env/.env`` plus the process env, secret values in plaintext.
    ``str(exc)`` abbreviates that dict past recognition, but ``exc.errors()`` and
    ``exc.json()`` — which a logger, a crash reporter or an ``except`` block will happily
    serialize — carry it verbatim. ``BaseConfig`` rebuilds such errors without ``input``;
    a field-level typo keeps its value, because one typed value is not a dump.
    """
    monkeypatch.setenv("ENVIRONMENT", "production")
    monkeypatch.setenv("MEMORY_BACKEND", "mem0")

    with pytest.raises(ValidationError) as caught:
        Settings()

    entry = caught.value.errors()[0]
    assert entry["type"] == "value_error"
    assert entry["input"] is None, "the settings source dict survived into the error payload"

    dumped = caught.value.json()
    assert "JWT_SECRET" not in dumped
    assert "POSTGRES_PASSWORD" not in dumped


@pytest.mark.parametrize("value", ("production", "prod", "staging", "stage"))
def test_mcp_stub_denies_anon_on_hardened_env(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("MCP_ALLOW_ANON", "1")
    monkeypatch.setenv("ENVIRONMENT", value)
    assert mcp_stub_auth.anon_mcp_allowed() is False


@pytest.mark.parametrize("value", ("prodction", "stagin", "unknown", "PRD"))
def test_mcp_stub_denies_anon_on_typo(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    """The defect: an unknown value used to mean "not hardened", i.e. anonymous allowed."""
    monkeypatch.setenv("MCP_ALLOW_ANON", "1")
    monkeypatch.setenv("ENVIRONMENT", value)
    assert mcp_stub_auth.anon_mcp_allowed() is False


@pytest.mark.parametrize("value", ("development", "dev", "local", "test"))
def test_mcp_stub_allows_anon_on_explicit_local(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("MCP_ALLOW_ANON", "1")
    monkeypatch.setenv("ENVIRONMENT", value)
    assert mcp_stub_auth.anon_mcp_allowed() is True


def test_mcp_stub_unset_environment_stays_local_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MCP_ALLOW_ANON", "1")
    for key in ("ENVIRONMENT", "PALATIUM_ENVIRONMENT", "APP_ENVIRONMENT"):
        monkeypatch.delenv(key, raising=False)
    assert mcp_stub_auth.anon_mcp_allowed() is True


def test_memory_config_still_exposes_hosted_backends() -> None:
    """The backend enum is not the gate; the refusal is the cross-config ``Settings`` check.

    Pinned here so the report stays honest about *where* the guard is: ``MemoryConfig`` alone
    still accepts ``mem0`` (it has no idea about the environment), and
    ``test_memory_startup_erasure_gate.py`` is the test that proves a deployed
    ``Settings`` refuses it before the process serves a turn.
    """
    assert MemoryConfig().backend == "postgres"
