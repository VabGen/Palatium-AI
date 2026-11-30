"""lib/secret_patterns.py — one pattern set for every Cursor hook.

A deliberate mirror of ``src/palatium_ai/core/security/secret_scanner.py``. The hooks run
under ``uv run --no-project python`` and cannot import the platform package, so the set is
duplicated here — and ``scripts/check_hooks_health.py`` asserts label/count parity with the
real scanner, which turns silent drift into a red health gate.

If a pattern is added in the scanner, add it here in the same PR (020).

Placeholders are not secrets
----------------------------
A gate that denies ``sk-aaaa…`` cannot be used: every fixture, every doc example and this
very file would be unreadable, and the natural reaction is to switch the gate off. So a
match is ignored when it is obviously a placeholder — four or fewer distinct characters, or
the ``…EXAMPLE`` suffix AWS documents for its sample key. Entropy is the discriminator real
key scanners use; a genuine key has far more than four distinct characters.
"""

from __future__ import annotations

import re

PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("openai_key", re.compile(r"(?i)\bsk-[a-z0-9]{16,}\b")),
    ("aws_access_key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    # GitHub tokens: classic (``ghp_``/``gho_``/``ghu_``/``ghs_``/``ghr_`` + 36) and
    # fine-grained (``github_pat_`` + 82). Mirrored in ``core/security/secret_scanner.py``;
    # ``check_hooks_health.py`` keeps the counts equal.
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36}|github_pat_[A-Za-z0-9_]{82})\b")),
    # A quoted RHS is matched whole (a template may contain spaces), an unquoted one stops
    # at punctuation: ``password="${X}"`` must not be truncated into a value.
    (
        "password_assignment",
        re.compile(r"(?i)\bpassword\s*=\s*(?:\"[^\"\n]*\"|'[^'\n]*'|[^\s,;]+)"),
    ),
    # Mirror of ``core/security/secret_scanner.py`` (parity gate). The floor keeps a
    # prose word (``Bearer token``) and a template (``Bearer ${token}``) out of the
    # deny path while still matching every token-shaped credential.
    ("bearer_token", re.compile(r"(?i)\bbearer\s+[a-z0-9\-._~+/]{12,}=*")),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC )?PRIVATE KEY-----")),
)

_PLACEHOLDER_MAX_DISTINCT = 4
_PLACEHOLDER_SUFFIXES: tuple[str, ...] = ("EXAMPLE", "example")
# Fixtures are written with sequential alphabets (``sk-abcdefghij…``) or counters. The same
# allowlist idea ships with gitleaks; without it, every scanner denies its own test data.
_FIXTURE_SEQUENCES: tuple[str, ...] = ("abcdefghijklmnop", "0123456789abcdef", "1234567890")

# --- ``password_*`` RHS classification (020) ----------------------------------------
# An RHS that names *where* a secret lives is not a secret. Passing a constructor a local
# variable (``password`` + ``=`` + an identifier) is the same false positive as
# ``Bearer ${token}``: it denied reading our own sources. The discriminator is structural
# — a bare identifier this document also **binds** is a reference; a quoted literal or an
# unbound word stays a value and is still denied.
_PASSWORD_REFERENCE_PREFIXES: tuple[str, ...] = ("{", "$", "%", "(", "!")
_PASSWORD_QUOTES: tuple[str, ...] = ("'", '"')
_PASSWORD_NULLS: frozenset[str] = frozenset({"none", "null", "nil", ""})
_IDENTIFIER_ONLY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")


def _password_rhs(matched_text: str) -> str:
    """RHS of a password-assignment match, without trailing call punctuation."""
    raw = matched_text.split("=", 1)[1].strip()
    return raw.rstrip(",;)]}")


def _unquote(rhs: str) -> str:
    """Strip one matching quote pair: ``"hunter2"`` carries a value, ``"${X}"`` a reference."""
    if len(rhs) >= 2 and rhs[0] == rhs[-1] and rhs[0] in _PASSWORD_QUOTES:
        return rhs[1:-1].strip()
    return rhs


def is_reference(matched_text: str, document: str) -> bool:
    """True when the matched RHS points at a secret instead of carrying one."""
    rhs = _unquote(_password_rhs(matched_text))
    if rhs.lower() in _PASSWORD_NULLS:
        return True
    if rhs.startswith(_PASSWORD_REFERENCE_PREFIXES):
        return True
    # Attribute / index / call access: the value is fetched, not written here.
    if any(marker in rhs for marker in (".", "[", "(")):
        return True
    if not _IDENTIFIER_ONLY.fullmatch(rhs):
        return False
    return re.search(rf"(?m)^\s*{re.escape(rhs)}\s*(?::\s*[^=\n]*)?=(?!=)", document) is not None


def labels() -> tuple[str, ...]:
    """Return the pattern labels in declaration order."""
    return tuple(label for label, _ in PATTERNS)


def is_placeholder(matched_text: str) -> bool:
    """Return True when a matched value is a fixture/example rather than a key."""
    lowered = matched_text.lower()
    if lowered.endswith(_PLACEHOLDER_SUFFIXES):
        return True
    if any(sequence in lowered for sequence in _FIXTURE_SEQUENCES):
        return True
    return len(set(matched_text)) <= _PLACEHOLDER_MAX_DISTINCT


def first_match_label(text: str) -> str | None:
    """Return the label of the first real match, or ``None`` when clean."""
    for label, pattern in PATTERNS:
        for match in pattern.finditer(text):
            if is_placeholder(match.group(0)):
                continue
            if label == "password_assignment" and is_reference(match.group(0), text):
                continue
            return label
    return None
