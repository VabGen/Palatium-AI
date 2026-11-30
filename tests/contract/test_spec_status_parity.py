"""The spec index must name exactly the invariants the ratchet enforces.

``docs/specs/README.md`` is the human answer to "what is green today". The ratchet grew to
I20 after the status block was written, so the block said I1..I13 while ``--run`` enforced
twenty invariants. A stale status block is an audit lie even when every gate is green:
the next reader believes six ratified guards do not exist.

Two axes, because the defect had two shapes:

* the ratified list in README must cover every id in ``tests/invariants/ratchet.json``;
* SPEC-001 must keep the corrected quote rule (``min_length=8`` + verbatim verification)
  and the corrected Pydantic rationale (class-kwargs work; ``ConfigDict`` is chosen for
  explicitness), never the old ``min_length=20`` / unsupported-kwargs story.

This is a documentation contract, not a product behaviour: it reads files and pins the
text a reviewer would quote. It does not weaken any threshold.
"""

from __future__ import annotations

import json
import re

from pathlib import Path

_ROOT = Path(__file__).resolve().parents[2]
_RATCHET = _ROOT / "tests" / "invariants" / "ratchet.json"
_README = _ROOT / "docs" / "specs" / "README.md"
_SPEC_001 = _ROOT / "docs" / "specs" / "SPEC-001.md"

_INVARIANT = re.compile(r"\bI(\d+)\b")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _ratchet_ids() -> set[int]:
    payload = json.loads(_read(_RATCHET))
    return {int(str(item).removeprefix("I")) for item in payload["invariants"]}


def _ratified_block() -> str:
    """The bullet that answers "what is ratified today", continuation lines included."""
    text = _read(_README)
    start = text.index("- Ратифицировано")
    end = text.find("\n- ", start + 1)
    return text[start:] if end == -1 else text[start:end]


def test_readme_ratified_block_names_every_ratcheted_invariant() -> None:
    named = {int(match) for match in _INVARIANT.findall(_ratified_block())}
    missing = sorted(_ratchet_ids() - named)
    assert missing == [], (
        "docs/specs/README.md: the ratified list omits "
        + ", ".join(f"I{number}" for number in missing)
        + " while tests/invariants/ratchet.json enforces them"
    )


def test_spec_001_pins_the_corrected_quote_rule_and_rationale() -> None:
    text = _read(_SPEC_001)
    assert "quote: str = Field(min_length=8" in text, "SPEC-001: the quote model must stay at min_length=8"
    assert "уникальность вхождения" in text, "SPEC-001: the short-quote rule is uniqueness, not length"
    assert "Class-kwargs в Pydantic v2 **работают**" in text, (
        "SPEC-001: the old claim that class-kwargs do not work is false in Pydantic v2"
    )
    assert "`ConfigDict` выбран не из-за несовместимости, а ради явности" in text, (
        "SPEC-001: ConfigDict is a readability choice, not a compatibility workaround"
    )
