# tests/contract/test_refusal_reason_parity.py

"""The refusal vocabulary has two halves and they must agree (F28/F29).

The API answers a refusal with a token (``presentation/api/refusal_reasons.py``) and the
web catalog turns that token into the sentence a person reads
(``web/src/lib/serverReasons.ts``). Each half alone is useless:

* a token the client does not know is printed **verbatim** — the person sees
  ``attachment_not_usable`` where the answer should be;
* a client mapping with no server token is dead copy that looks maintained.

So the gate compares the two lists in both directions by reading the TypeScript map. It is
a contract test rather than a unit test because the seam is between two languages: neither
side can import the other, and only a text-level comparison catches the drift.

The last case pins the *shape*: every token is machine-shaped. A refusal that slips a
sentence into this list would pass the parity check while breaking the rule the tokens
exist for.
"""

from __future__ import annotations

import re

from pathlib import Path
from typing import Final

import pytest

from palatium_ai.presentation.api.refusal_reasons import REFUSAL_REASONS

_REPO_ROOT: Final = Path(__file__).resolve().parents[2]
_CLIENT_MAP: Final = _REPO_ROOT / "web" / "src" / "lib" / "serverReasons.ts"

#: ``  token_name: 'i18n.key',`` — the object literal in the client map.
_CLIENT_ENTRY: Final = re.compile(r"^\s{2}(?P<token>[a-z][a-z0-9_]*):\s*'(?P<key>[^']+)',\s*$", re.MULTILINE)


def _client_tokens() -> dict[str, str]:
    source = _CLIENT_MAP.read_text(encoding="utf-8")
    body = source.split("const SERVER_REASON_COPY", 1)
    assert len(body) == 2, "the client map is gone or renamed; update this gate deliberately"
    entries = dict(_CLIENT_ENTRY.findall(body[1]))
    assert entries, "the client map is empty"
    return entries


def test_every_server_reason_is_translated_by_the_client() -> None:
    missing = sorted(REFUSAL_REASONS - set(_client_tokens()))
    assert missing == [], (
        f"a token the client cannot translate is printed verbatim at a person: {missing} — add it to web/src/lib/serverReasons.ts"
    )


def test_every_client_reason_exists_on_the_server() -> None:
    unknown = sorted(set(_client_tokens()) - REFUSAL_REASONS)
    assert unknown == [], (
        "the client maps a code the server never sends: dead copy that looks maintained: "
        f"{unknown} — add it to presentation/api/refusal_reasons.py or drop the mapping"
    )


@pytest.mark.parametrize("token", sorted(REFUSAL_REASONS))
def test_a_reason_is_a_token_not_a_sentence(token: str) -> None:
    assert token == token.strip()
    assert " " not in token
    assert token.replace("_", "").isalnum()
    assert token.islower()


def test_the_client_maps_each_token_to_a_catalog_key() -> None:
    """A mapping to a missing key renders ``''`` — the same silence as no mapping."""
    keys = _client_tokens().values()
    catalog = (_REPO_ROOT / "web" / "src" / "i18n" / "messages.ts").read_text(encoding="utf-8")
    for key in keys:
        assert f"'{key}'" in catalog, f"{key} is mapped but no catalog line exists for it"
