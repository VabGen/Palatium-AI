"""``password`` RHS classification (020): a reference is not a secret, a literal is.

The read hook denied our own sources because a constructor kwarg received a **local
variable** (the ``password`` argument bound to an identifier). The same class of false
positive as ``Bearer ${token}``. These tests pin the discriminator on both implementations
— the platform scanner and the hook mirror — so the next widening cannot go one-sided.
"""

from __future__ import annotations

import importlib.util
import sys

from pathlib import Path

import pytest

from palatium_ai.core.security.secret_scanner import (
    SecretScanError,
    redact_text,
    scan_text,
    secret_pattern_labels,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PATTERNS_PATH = _REPO_ROOT / ".cursor" / "hooks" / "lib" / "secret_patterns.py"

_REFERENCE_SOURCE = """\
neo4j_password = load_secret("neo4j")
store = Store(user="neo4j", password=neo4j_password)
"""


def _load_hook_patterns():
    spec = importlib.util.spec_from_file_location("hook_secret_patterns", _PATTERNS_PATH)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["hook_secret_patterns"] = module
    spec.loader.exec_module(module)
    return module


def test_bound_identifier_rhs_is_not_a_secret() -> None:
    """The false positive that blocked reading our own sources (020)."""
    scan_text(_REFERENCE_SOURCE)

    assert secret_pattern_labels(_REFERENCE_SOURCE) == ()
    assert redact_text(_REFERENCE_SOURCE) == _REFERENCE_SOURCE


@pytest.mark.parametrize(
    "source",
    (
        "store = Store(password=hunter2)",  # unbound word: indistinguishable from a value
        'store = Store(password="hunter2")',  # quoted literal
        "dsn = 'postgresql://app:hunter2@db/app'  # password=hunter2",
    ),
)
def test_credential_values_are_still_denied(source: str) -> None:
    with pytest.raises(SecretScanError):
        scan_text(source)

    assert "password_assignment" in secret_pattern_labels(source)


@pytest.mark.parametrize(
    "source",
    (
        "store = Store(password=settings.db_password)",
        "store = Store(password=os.environ['DB_PASSWORD'])",
        "store = Store(password=${DB_PASSWORD})",
        'store = Store(password="{{ db_password }}")',
        "store = Store(password=None)",
    ),
)
def test_reference_shapes_are_not_secrets(source: str) -> None:
    scan_text(source)


def test_hook_mirror_agrees_with_the_scanner_on_every_vector() -> None:
    """One rule, two implementations: a verdict may never differ (020 parity gate)."""
    hook = _load_hook_patterns()
    vectors = (
        _REFERENCE_SOURCE,
        "store = Store(password=hunter2)",
        'store = Store(password="hunter2")',
        "store = Store(password=settings.db_password)",
        "store = Store(password=${DB_PASSWORD})",
    )

    for vector in vectors:
        scanned = "password_assignment" in secret_pattern_labels(vector)
        assert (hook.first_match_label(vector) == "password_assignment") is scanned, vector
