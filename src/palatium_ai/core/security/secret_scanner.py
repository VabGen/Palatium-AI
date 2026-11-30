# src/palatium_ai/core/security/secret_scanner.py

"""Central secret pattern scanner (020) — before LLM, logging, and audit.

Two operations over the same pattern set, chosen by the call site:

* :func:`scan_text` — **fail closed**. For durable writes (memory, knowledge, audit
  metadata) a credential-shaped value must stop the write, not be stored masked.
* :func:`redact_text` — **mask and continue**. For content that merely passes *through*
  the platform (a user instruction, an assembled dialog window, an error string).
  The contract of 020 is that a secret never reaches the model, a log or an audit
  record — not that one matching message must abort the caller's whole turn.
"""

from __future__ import annotations

import re

from collections.abc import Iterator

_REDACTED = "[REDACTED]"

#: ``(rule_id, pattern)`` — rule ids are safe to log, the matched span never is.
_SECRET_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("openai_key", re.compile(r"(?i)\bsk-[a-z0-9]{16,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    # GitHub tokens: classic (``ghp_``/``gho_``/``ghu_``/``ghs_``/``ghr_`` + 36) and
    # fine-grained (``github_pat_`` + 82). The prefix and the length are the discriminator,
    # so a repo URL or the word "github" is not a match.
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{82})\b")),
    # A quoted RHS is matched whole (a template may contain spaces), an unquoted one stops
    # at punctuation: ``password="${X}"`` must not be truncated into a value.
    (
        "password_assignment",
        re.compile(r"(?i)\bpassword\s*=\s*(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s,;]+)"),
    ),
    # A credential is a token-shaped run, not the next English word: ``Bearer token``
    # in prose and ``Bearer ${token}`` in code are not secrets, and denying them made
    # the read gate block our own sources (020). Real bearer credentials are JWTs or
    # opaque strings far longer than a word; 12 is a conservative floor (the red-team
    # corpus value is 16, an ``sk-`` key is 19+, an AWS key id is 20).
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[a-z0-9\-._~+/]{12,}=*")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----")),
)

_SECRET_VALUE_PATTERNS: tuple[re.Pattern[str], ...] = tuple(pattern for _, pattern in _SECRET_RULES)

#: ``password=<rhs>``: an RHS that names *where* a secret lives is not a secret. Passing a
#: local variable to a constructor (``password=neo4j_password``) is the same class of false
#: positive as ``Bearer ${token}`` below — it blocked reading our own sources (020). The
#: discriminator is structural: a **bound** bare identifier is a reference, everything else
#: (a quoted literal, an unbound word, a dotted template) stays a value.
_PASSWORD_REFERENCE_PREFIXES: tuple[str, ...] = ("{", "$", "%", "(", "!")
_PASSWORD_QUOTES: tuple[str, ...] = ("'", '"')
_PASSWORD_NULLS: frozenset[str] = frozenset({"none", "null", "nil", ""})
_IDENTIFIER_ONLY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def _password_rhs(match: re.Match[str]) -> str:
    """RHS of a ``password=…`` match, without trailing call punctuation."""
    raw = match.group(0).split("=", 1)[1].strip()
    return raw.rstrip(",;)]}")


def _unquote(rhs: str) -> str:
    """Strip one matching quote pair: ``"hunter2"`` carries a value, ``"${X}"`` a reference."""
    if len(rhs) >= 2 and rhs[0] == rhs[-1] and rhs[0] in _PASSWORD_QUOTES:
        return rhs[1:-1].strip()
    return rhs


def _password_rhs_is_reference(match: re.Match[str], text: str) -> bool:
    """True when the RHS is a reference/template, not a credential value."""
    rhs = _unquote(_password_rhs(match))
    if rhs.lower() in _PASSWORD_NULLS:
        return True
    if rhs.startswith(_PASSWORD_REFERENCE_PREFIXES):
        return True
    # Attribute / index / call access: the value is fetched, not written here.
    if any(marker in rhs for marker in (".", "[", "(")):
        return True
    if not _IDENTIFIER_ONLY.fullmatch(rhs):
        return False
    # A bare identifier is a reference only when this text also binds it.
    binding = re.compile(rf"(?m)^\s*{re.escape(rhs)}\s*(?::\s*[^=\n]*)?=(?!=)")
    return binding.search(text) is not None


def _iter_matches(text: str) -> Iterator[tuple[str, re.Match[str]]]:
    """Every non-reference match, in rule declaration order."""
    for rule_id, pattern in _SECRET_RULES:
        for match in pattern.finditer(text):
            if rule_id == "password_assignment" and _password_rhs_is_reference(match, text):
                continue
            yield rule_id, match


def secret_value_patterns() -> tuple[re.Pattern[str], ...]:
    """Shared patterns for scanner and log redaction."""
    return _SECRET_VALUE_PATTERNS


def redact_text(value: str, *, replacement: str = _REDACTED) -> str:
    """Return ``value`` with every secret-shaped substring replaced (020).

    The replacement must stay a plain literal — callers may be redacting inside
    JSON, where introducing a quote or backslash would corrupt the payload.
    """
    redacted = value
    for rule_id, pattern in _SECRET_RULES:

        def _replace(match: re.Match[str], *, _rid: str = rule_id, _text: str = redacted) -> str:
            if _rid == "password_assignment" and _password_rhs_is_reference(match, _text):
                return match.group(0)
            return replacement

        redacted = pattern.sub(_replace, redacted)
    return redacted


def secret_pattern_labels(value: str) -> tuple[str, ...]:
    """Rule ids matching ``value``, for diagnostics.

    Only the *rule* names are returned, never the matched span, so the result is
    safe to put in a log or a metric label.
    """
    seen: dict[str, None] = {}
    for rule_id, _match in _iter_matches(value):
        seen.setdefault(rule_id, None)
    return tuple(seen)


class SecretScanError(ValueError):
    """Raised when input contains a blocked secret pattern."""


def scan_text(text: str, *, field: str = "input") -> None:
    """Raise SecretScanError if text matches a secret pattern."""
    for _rule_id, _match in _iter_matches(text):
        msg = f"Secret pattern detected in {field}"
        raise SecretScanError(msg)


def scan_text_fields(values: dict[str, str], *, prefix: str = "context") -> None:
    """Scan string dict values (e.g. AgentInput.context or audit metadata)."""
    for key, value in values.items():
        if value:
            scan_text(value, field=f"{prefix}.{key}")


def extract_string_fields(payload: object) -> dict[str, str]:
    """Collect top-level string fields from a pydantic model dump for scanning."""
    dump = getattr(payload, "model_dump", None)
    if not callable(dump):
        return {}
    raw = dump(mode="python")
    if not isinstance(raw, dict):
        return {}
    return {str(k): v for k, v in raw.items() if isinstance(v, str) and v.strip()}
