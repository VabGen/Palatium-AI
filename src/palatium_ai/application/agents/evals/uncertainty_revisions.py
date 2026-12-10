# src/palatium_ai/application/agents/evals/uncertainty_revisions.py

"""§4 uncertainty fixture pin — silent swap of manifest fails CI (F3)."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from pydantic import BaseModel, Field

from palatium_ai.application.agents.evals.canonical_hash import sha256_canonical_file

_REPO_ROOT = Path(__file__).resolve().parents[5]
_MANIFEST = _REPO_ROOT / "tests" / "fixtures" / "uncertainty" / "manifest.json"


class UncertaintyRevision(BaseModel, frozen=True):
    """Pinned uncertainty fixture artifact."""

    case_id: str = Field(min_length=1)
    relative_path: str = Field(min_length=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    changed_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")


#: Single-file manifest (8 cases). Update pin when editing the JSON.
#: The digest is canonical (LF-normalised), so a CRLF checkout and a clean LF checkout agree.
UNCERTAINTY_REVISIONS: tuple[UncertaintyRevision, ...] = (
    UncertaintyRevision(
        case_id="uncertainty.manifest",
        relative_path="tests/fixtures/uncertainty/manifest.json",
        sha256="e8b20f55ddcb7f1a563780a96d25561e7163df539d274df26f70e011997545d6",
        changed_on="2026-11-17",
    ),
)

UNCERTAINTY_FIXTURE_FLOOR: Final[int] = 8


def uncertainty_manifest_sha256() -> str:
    """Canonical (LF-normalised) sha256 of the uncertainty fixture manifest on disk."""
    return sha256_canonical_file(_MANIFEST)


__all__ = [
    "UNCERTAINTY_FIXTURE_FLOOR",
    "UNCERTAINTY_REVISIONS",
    "UncertaintyRevision",
    "uncertainty_manifest_sha256",
]
