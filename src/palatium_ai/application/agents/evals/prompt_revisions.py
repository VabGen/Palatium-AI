# src/palatium_ai/application/agents/evals/prompt_revisions.py

"""Pinned revisions for prompts touched by the 2026-11 CTCO / liveliness audit.

Runtime logging still uses ``prompt_file_version`` (sha16) via Harness (W8.7).
This registry is the audit SoT: ``prompt_id`` + full sha256 + change date + ADR/eval
pointer. Changing a listed file without updating the pin fails CI.

Hashing is line-ending agnostic (``hash_bytes``): a pin describes *content*, not the checkout
platform. Before 2026-11-18 pins were computed from raw bytes, so thirteen of them matched only
a Windows (CRLF) working copy and the gate was red on every Linux runner. All pins were
recomputed on LF-normalised bytes that day; ``memory_keeper`` (scope axis) and ``researcher``
(chunk-map prompt) also changed content, which is why their ``changed_on`` is that date.
"""

from __future__ import annotations

import hashlib

from pathlib import Path

from pydantic import BaseModel, Field

_REPO_ROOT = Path(__file__).resolve().parents[5]
_SRC = _REPO_ROOT / "src" / "palatium_ai"


class PromptRevision(BaseModel, frozen=True):
    """One audited prompt artifact."""

    prompt_id: str = Field(min_length=1)
    relative_path: str = Field(min_length=1)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    changed_on: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    adr_or_eval: str = Field(min_length=1)


#: Update pin + [constitution-update] when Critic changes (ADR-0010).
#: Update ADR-0012 when w9_judge changes.
AUDIT_PROMPT_REVISIONS: tuple[PromptRevision, ...] = (
    PromptRevision(
        prompt_id="analyst.system",
        relative_path="application/agents/analyst/prompts.py",
        sha256="12d1e619c2528c858b9149a004e9007b3c58e343761f923b1162450ce73f4642",
        changed_on="2026-11-16",
        adr_or_eval="golden_manifest:analyst + tests/unit/test_prompt_audit_closures.py",
    ),
    PromptRevision(
        prompt_id="coder.system",
        relative_path="application/agents/coder/prompts.py",
        sha256="848d5c16933a394e75a1c93f2875083fc58ae949a84141dc77852cd12217a7dc",
        changed_on="2026-11-16",
        adr_or_eval="golden_manifest:coder + tests/unit/test_prompt_audit_closures.py",
    ),
    PromptRevision(
        prompt_id="text_ingestor.system",
        relative_path="application/agents/text_ingestor/prompts.py",
        sha256="5ec84d12c8d103a82ecd60a5ea3c0d5ba74d1248bfe9061543a51b1a251defd0",
        changed_on="2026-11-24",
        adr_or_eval="golden_manifest:text_ingestor + tests/unit/test_prompt_audit_closures.py",
    ),
    PromptRevision(
        prompt_id="formatter.system",
        relative_path="application/agents/formatter/prompts.py",
        sha256="17fb7361e9e72902b0e48957a7722545ab2ae0fc09b074eacefa4fe055236711",
        changed_on="2026-11-25",
        adr_or_eval="golden_manifest:formatter + tests/unit/test_formatter_prompt_examples.py",
    ),
    # The shape section is composed into *both* Formatter prompts at import time, so a
    # change here changes model instructions while leaving ``prompts.py`` byte-identical.
    # Pinning it closes that hole: editing the registry now moves a pin (MASTER_PLAN P1).
    PromptRevision(
        prompt_id="formatter.shape_rules",
        relative_path="application/agents/formatter/shape_rules.py",
        sha256="7d37463192069b139c473a40c6db9aea3c161b4cc50971c0c7e8f079002df5ca",
        changed_on="2026-11-25",
        adr_or_eval="MASTER_PLAN §3.4 (T3/D2–D3) + tests/unit/test_formatter_shape_rules.py",
    ),
    PromptRevision(
        prompt_id="memory_keeper.system",
        relative_path="application/agents/memory_keeper/prompts.py",
        sha256="1179dc328d3342d2b3562fe65028684a02068c03f2a2828c0ecba86aca44eab0",
        changed_on="2026-11-25",
        adr_or_eval="ADR-0019 + tests/unit/test_memory_keeper_evidence.py",
    ),
    PromptRevision(
        prompt_id="contextualizer.system",
        relative_path="application/agents/context_enricher/continuation/prompts.py",
        sha256="8a0708566b897e34db39841df616794296cae3763e367be3beca0ff129b84ca7",
        changed_on="2026-11-25",
        adr_or_eval="golden_manifest:context_enricher + tests/unit/test_prompt_audit_closures.py",
    ),
    PromptRevision(
        prompt_id="critic.system",
        relative_path="application/agents/critic/prompts.py",
        sha256="0480e901858cbc05abc878cef36a573320307ea2826a694150a1e857da9a5571",
        changed_on="2026-11-25",
        adr_or_eval="ADR-0010 verify_prompts_sha256 + tests/eval/test_w78_observability_contracts.py",
    ),
    PromptRevision(
        prompt_id="researcher.system",
        relative_path="application/agents/researcher/prompts.py",
        sha256="0369b38c65efac2ab8bc8d072397ede64328b48464ce28bbd22d69c849f4eab7",
        changed_on="2026-11-25",
        adr_or_eval="golden_manifest:researcher + tests/unit/test_document_synthesis_policy.py",
    ),
    PromptRevision(
        prompt_id="intent_classifier.system",
        relative_path="application/agents/intent_classifier/prompts.py",
        sha256="5e0e1371f962e64242680c4d58e47f0c86ad462ef5a183a89492fd79fb852d70",
        changed_on="2026-11-25",
        adr_or_eval="golden_manifest:intent_classifier + tests/unit/test_intent_file_reference_bridge.py",
    ),
    PromptRevision(
        prompt_id="option_synthesizer.system",
        relative_path="application/services/option_synthesizer.py",
        sha256="0900595de99b0bb0b0261c5aa39e98227cf7b69b147eab2b4d2b87c77519a00c",
        changed_on="2026-11-25",
        adr_or_eval="tests/unit/test_prompt_audit_closures.py",
    ),
    PromptRevision(
        prompt_id="attachment_map.system",
        relative_path="application/wiring.py",
        sha256="c79a6a6d34cbbbe35778430d4274c9c60ac50bb23fe4a0438d1af1c08d068ee6",
        changed_on="2026-11-25",
        adr_or_eval="tests/unit/test_prompt_audit_closures.py",
    ),
    PromptRevision(
        prompt_id="image_ocr.system",
        relative_path="infrastructure/parsing/image_ocr.py",
        sha256="47b1dd426730cd1829fe0006ee0d1228f2efb5697a25adac8514eb3c94e51d56",
        changed_on="2026-11-16",
        adr_or_eval="tests/unit/test_prompt_audit_closures.py",
    ),
    PromptRevision(
        prompt_id="pdf_vision.system",
        relative_path="infrastructure/parsing/pdf_vision.py",
        sha256="1868588091155fab6374c6235a936a6a621aa80c12e64ca05d88d784ad402b8b",
        changed_on="2026-11-16",
        adr_or_eval="tests/unit/test_prompt_audit_closures.py",
    ),
    PromptRevision(
        prompt_id="judge.system",
        relative_path="application/agents/evals/judge_prompts.py",
        sha256="5d1754a11a427e14d25c3a8cb6ee15478f412f95407f2a25cd499b03ef25b986",
        changed_on="2026-11-25",
        adr_or_eval="tests/unit/test_prompt_audit_closures.py",
    ),
    PromptRevision(
        prompt_id="w9_judge.system",
        relative_path="application/agents/evals/product_quality/w9_judge_prompts.py",
        sha256="3edb90d57733d288f9788423361873cbc09f90c2ab46e653e08b02828dbe77b3",
        changed_on="2026-11-25",
        adr_or_eval="ADR-0012 w9_judge_prompts_sha256",
    ),
    PromptRevision(
        prompt_id="grounding_judge.system",
        relative_path="core/observability/grounding_guardrail.py",
        sha256="9a2670efa9f2e34f4fa41e42f4a25348d950dc10a0452e7a8f97e44de2e7e0ca",
        changed_on="2026-11-25",
        adr_or_eval="tests/unit/test_prompt_audit_closures.py",
    ),
)


def hash_bytes(data: bytes) -> str:
    """sha256 of ``data`` with line endings normalised to LF.

    A pin describes *content*, not the checkout platform. With ``core.autocrlf=true``
    (Windows default here) the working copy is CRLF while CI checks out LF, so hashing raw
    bytes made every pin pass on the machine that computed it and fail on ``ubuntu-latest``:
    the gate was red for all pins while claiming to protect prompts. Normalising makes the
    pin identical on Windows, Linux and in git (which stores LF).
    """
    return hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()


def file_sha256(relative_path: str) -> str:
    """sha256 of ``src/palatium_ai/<relative_path>``, line endings normalised (see ``hash_bytes``)."""
    return hash_bytes((_SRC / relative_path).read_bytes())


__all__ = ["AUDIT_PROMPT_REVISIONS", "PromptRevision", "file_sha256", "hash_bytes"]
