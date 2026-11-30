"""Pin hygiene: hashes must not depend on the checkout platform, refreshes must be explicit.

Background: ``file_sha256`` used to hash raw bytes. With ``core.autocrlf=true`` (Windows) the
working copy is CRLF while CI checks out LF, so every pin passed only on the machine that
computed it — the prompt gate was red for all 15 entries on ``ubuntu-latest``. Two pins had
additionally gone stale after a prompt edit. These tests make both failures impossible to
reintroduce silently.
"""

from __future__ import annotations

import importlib.util
import sys

from types import ModuleType

import pytest

from palatium_ai.application.agents.evals.prompt_revisions import (
    _SRC,
    AUDIT_PROMPT_REVISIONS,
    file_sha256,
    hash_bytes,
)
from tests.support.invariants import REPO_ROOT

_SCRIPT = REPO_ROOT / "scripts" / "refresh_prompt_pins.py"


def _load_tool() -> ModuleType:
    spec = importlib.util.spec_from_file_location("refresh_prompt_pins", _SCRIPT)
    assert spec is not None, f"cannot load {_SCRIPT}"
    assert spec.loader is not None, f"cannot load {_SCRIPT}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


tool = _load_tool()


def test_hash_bytes_ignores_line_endings() -> None:
    assert hash_bytes(b"line one\r\nline two\r\n") == hash_bytes(b"line one\nline two\n")


def test_hash_bytes_still_distinguishes_content() -> None:
    """Normalising line endings must not normalise the words: that would defeat the gate."""
    assert hash_bytes(b"allow the request\n") != hash_bytes(b"deny the request\n")


def test_every_pin_matches_both_checkout_flavours() -> None:
    """A pin is a property of the content, so it must hold on Linux and on Windows alike."""
    drifted = []
    for revision in AUDIT_PROMPT_REVISIONS:
        raw = (_SRC / revision.relative_path).read_bytes()
        lf = raw.replace(b"\r\n", b"\n")
        crlf = lf.replace(b"\n", b"\r\n")
        if not (file_sha256(revision.relative_path) == hash_bytes(lf) == hash_bytes(crlf) == revision.sha256):
            drifted.append(revision.prompt_id)
    assert drifted == [], f"pins drift between checkout flavours: {drifted}"


def test_no_pin_is_stale() -> None:
    assert tool.stale(AUDIT_PROMPT_REVISIONS) == [], "run scripts/refresh_prompt_pins.py --write after reviewing the diff"


_REGISTRY_TEMPLATE = """\
AUDIT_PROMPT_REVISIONS: tuple[PromptRevision, ...] = (
    PromptRevision(
        prompt_id="{prompt_id}",
        relative_path="{relative_path}",
        sha256="{sha256}",
        changed_on="2026-11-16",
        adr_or_eval="tests/unit/test_prompt_pin_hygiene.py",
    ),
)
"""


def _entry(prompt_id: str, sha256: str) -> str:
    return _REGISTRY_TEMPLATE.format(prompt_id=prompt_id, relative_path=f"{prompt_id}/prompts.py", sha256=sha256)


class _FakeRevision:
    """Stand-in for ``PromptRevision`` — the tool only reads these three fields."""

    def __init__(self, prompt_id: str, sha256: str) -> None:
        self.prompt_id = prompt_id
        self.relative_path = f"{prompt_id}/prompts.py"
        self.sha256 = sha256


def test_refresh_rewrites_pin_but_leaves_the_date_alone() -> None:
    revisions = (_FakeRevision("a.system", "0" * 64),)
    text, changed = tool.refresh(
        _entry("a.system", "0" * 64),
        revisions,  # type: ignore[arg-type]
        hasher=lambda _rel: "1" * 64,
        dates={},
    )
    assert changed == ["a.system"]
    assert '"1' + "0" * 63 + '"' in text or "1" * 64 in text
    assert 'changed_on="2026-11-16"' in text, "a basis-only recompute is not a prompt change"


def test_refresh_updates_the_date_only_when_asked() -> None:
    revisions = (_FakeRevision("b.system", "0" * 64),)
    text, _ = tool.refresh(
        _entry("b.system", "0" * 64),
        revisions,  # type: ignore[arg-type]
        hasher=lambda _rel: "2" * 64,
        dates={"b.system": "2026-11-18"},
    )
    assert 'changed_on="2026-11-18"' in text
    assert "2" * 64 in text


def test_refresh_is_a_no_op_for_current_pins() -> None:
    revisions = (_FakeRevision("c.system", "3" * 64),)
    text = _entry("c.system", "3" * 64)
    rewritten, changed = tool.refresh(text, revisions, hasher=lambda _rel: "3" * 64)  # type: ignore[arg-type]
    assert changed == []
    assert rewritten == text


def test_refresh_refuses_when_the_entry_is_missing() -> None:
    revisions = (_FakeRevision("ghost.system", "0" * 64),)
    with pytest.raises(SystemExit):
        tool.refresh("no entries here\n", revisions, hasher=lambda _rel: "4" * 64)  # type: ignore[arg-type]


@pytest.mark.parametrize("pair,ok", (("a.system=2026-11-18", True), ("a.system=18.11.2026", False), ("nope", False)))
def test_date_argument_validation(pair: str, ok: bool) -> None:
    if ok:
        assert tool._parse_dates([pair]) == {"a.system": "2026-11-18"}
    else:
        with pytest.raises(SystemExit):
            tool._parse_dates([pair])
