"""Observability boundary redaction (PII / tokens)."""

from __future__ import annotations

import pytest

from palatium_ai.core.observability.redaction import bucket_len, hash8, redact


@pytest.mark.parametrize(
    "raw,expected",
    (
        ("пароль sk-abc123456789012345", "пароль <token>"),
        ("пиши ivan@example.com", "пиши <email>"),
        ("файл /Users/gena/x.txt", "файл <path>"),
        ("+375291234567", "<phone>"),
        ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.abcdefghij", "<jwt>"),
        ("УНП 123456789", "УНП <unp>"),
        ("BY12ABCD1234567890", "<iban_by>"),
    ),
)
def test_redact(raw: str, expected: str) -> None:
    assert redact(raw) == expected


def test_redact_idempotent() -> None:
    once = redact("sk-abc123456789012345")
    assert redact(once) == once


#: Every identifier shape the platform mints. The first two are the ones the phone/card
#: detectors used to eat: an all-digit first UUID group (``31143920-9965`` looks like a
#: 12-digit phone) and an all-digit ``uuid4().hex``.
_IDENTIFIERS = (
    "31143920-9965-42c6-914e-99dbedec11fd",
    "12345678-1234-1234-1234-123456789012",
    "00000000-0000-0000-0000-000000000000",
    "user-c8040a14-1f36-48ac-ab44-1d1628137b69",
    "extract-609a9c15-8e46-4bef-844a-8ecd496297ea",
    "80ed200aae6042aeb495b20fc6f3bb49",
    "12345678901234567890123456789012",
)


@pytest.mark.parametrize("identifier", _IDENTIFIERS)
def test_identifier_survives_redaction(identifier: str) -> None:
    """A join key must come back byte-identical: masking one splits a turn bundle."""
    assert redact(identifier) == identifier


def test_identifier_does_not_hide_pii_next_to_it() -> None:
    text = "31143920-9965-42c6-914e-99dbedec11fd тел +375291234567"

    assert redact(text) == "31143920-9965-42c6-914e-99dbedec11fd тел <phone>"


def test_digit_run_that_only_looks_uuidish_is_still_a_phone() -> None:
    """The guard is a UUID shape, not "any digits with a dash"."""
    assert redact("позвони 31143920-9965") == "позвони <phone>"


def test_redact_truncates() -> None:
    long = "a" * 1000
    assert len(redact(long) or "") == 256


def test_truncation_does_not_cut_an_identifier_in_half() -> None:
    """A cut inside a UUID removes the boundary guard and the phone mask eats the rest.

    C2 evidence: ``task_id=<phone>-42c6-914e-99dbedec11fd`` — the log line truncated at
    256 before scanning, so the identifier pattern could not match the severed tail.
    """
    identifier = "64031279-5966-42c6-914e-99dbedec11fd"
    text = "a" * 240 + " task_id=" + identifier + " tail"

    out = redact(text) or ""

    assert "<phone>" not in out
    assert identifier in out, "an identifier that straddles the limit is kept whole, not mangled"


def test_truncation_does_not_cut_a_phone_in_half() -> None:
    """The other direction: half a phone at the edge is masked as a 9-digit tax id."""
    text = "a" * 246 + "+375291234567"

    out = redact(text) or ""

    assert out.endswith("<phone>"), "a phone that straddles the limit is masked whole, not as a partial id"


def test_hash8_stable() -> None:
    assert hash8("same") == hash8("same")
    assert hash8("same") != hash8("other")
    assert len(hash8("x")) == 8


def test_bucket_len() -> None:
    assert bucket_len(None) == "empty"
    assert bucket_len("short") == "0-50"
    assert bucket_len("x" * 80) == "50-200"
