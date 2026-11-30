"""I21 — a trust guarantee is server state rendered at the boundary, never model material.

Constitution (ADR 0022/0023): the turn's trust state (provenance, assumption) is assigned
by the server and rendered as catalog copy at the document boundary. It must never enter a
model-facing channel — neither a provider schema field nor the Formatter's input prose —
because then the model owns the guarantee and can drop, reword or expand it.

The check is **structural**, not a phrase scan: a grep for the old Russian banner would pass
the moment someone writes an English one. Each assertion below is paired with a mutation
test proving the check goes red for the defect it names.

| Seam | Production point | Mutation that must turn this module red |
|---|---|---|
| provider schema | ``response_model=`` of every agent | add a ``provenance`` field to a wire model |
| catalog ownership | ``notices.TrustNotices`` | use a trust key literal outside the renderer |
| input channels | ``node_inputs.build_formatter_input`` | glue copy onto or derive ``worker_summary`` from trust state |
| document boundary | ``align_formatter_meta`` | skip ``TrustNotices.apply`` → unit tests go red |
"""

from __future__ import annotations

import importlib

from pathlib import Path

import pytest

from pydantic import BaseModel

from palatium_ai.application.agents.formatter.notices import NOTICE_KEYS, TrustNotices
from palatium_ai.application.i18n import DECLARED_LOCALES, catalog_keys
from palatium_ai.application.orchestration.node_inputs import build_formatter_input
from palatium_ai.domain.content import ContentDocument, DocumentMeta, ParagraphBlock
from tests.support.invariants import REPO_ROOT, SRC_ROOT, read_source, relative, source_files
from tests.support.trust_channels import (
    RENDERER_MODULE,
    TRUST_CATALOG_PREFIXES,
    catalog_key_outside_renderer,
    input_channel_mutations,
    response_model_names,
    schema_trust_fields,
)


def _dotted(path: Path) -> str:
    parts = path.relative_to(SRC_ROOT).with_suffix("").parts
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _provider_models() -> dict[str, type[BaseModel]]:
    """Every ``BaseModel`` an agent names as its provider ``response_model``."""
    models: dict[str, type[BaseModel]] = {}
    for path in source_files("palatium_ai/application/agents"):
        source = read_source(path)
        if "response_model=" not in source:
            continue
        names = [name for name in response_model_names(source) if name != "response_model"]
        if not names:
            continue
        module = importlib.import_module(_dotted(path))
        for name in names:
            candidate = getattr(module, name, None)
            assert isinstance(candidate, type), f"{relative(path)}: response_model={name} is not a class"
            assert issubclass(candidate, BaseModel), f"{relative(path)}: response_model={name} is not a pydantic model"
            models[f"{module.__name__}.{name}"] = candidate
    assert models, "no provider response models discovered: the I21 schema check would be empty"
    return models


def test_no_provider_schema_declares_a_trust_field() -> None:
    """A field listed in a strict provider schema becomes *required* — the model would claim it."""
    offenders: list[str] = []
    for name, model in _provider_models().items():
        offenders.extend(f"{name}: {path}" for path in schema_trust_fields(model.model_json_schema()))
    # The Formatter's own contract, whether it arrives via ROLE_OUTPUT_TYPES or an import.
    offenders.extend(f"ContentDocument: {path}" for path in schema_trust_fields(ContentDocument.model_json_schema()))
    assert offenders == [], f"I21: trust-state fields in provider schemas: {offenders}"


def test_the_trust_catalog_keys_live_only_in_the_renderer() -> None:
    """One owner for trust copy: the renderer. Any other literal is a second author."""
    offenders: list[str] = []
    for path in source_files():
        offenders.extend(catalog_key_outside_renderer(relative(path), read_source(path)))
    assert offenders == [], f"I21: trust catalog keys outside {RENDERER_MODULE}: {offenders}"


@pytest.mark.parametrize("locale", DECLARED_LOCALES)
def test_every_locale_ships_exactly_the_registered_trust_lines(locale: str) -> None:
    """No orphan key, no missing translation: the registry is the contract (ADR 0020)."""
    shipped = {key for key in catalog_keys(locale) if key.startswith(TRUST_CATALOG_PREFIXES)}
    assert shipped == set(NOTICE_KEYS), f"{locale}: trust keys {sorted(shipped)} != {sorted(NOTICE_KEYS)}"


def test_input_assembly_never_pours_copy_into_a_model_channel() -> None:
    """``worker_summary`` (and every prose channel) stays the worker's text, not our guarantee."""
    offenders: list[str] = []
    for path in source_files("palatium_ai/application/orchestration"):
        offenders.extend(f"{relative(path)}: {item}" for item in input_channel_mutations(read_source(path)))
    assert offenders == [], f"I21: trust copy in model input assembly: {offenders}"


def test_a_build_input_function_really_has_no_prefix_glue() -> None:
    """Named check on the exact seam that carried both defects (banner and assumption mark)."""
    source = read_source(SRC_ROOT / "palatium_ai/application/orchestration/node_inputs.py")
    assert "build_formatter_input" in source
    assert input_channel_mutations(source) == []


def test_mutation_a_trust_field_in_a_wire_schema_is_detected() -> None:
    class _LeakyWire(BaseModel):
        text: str
        provenance: str = "verified"

    class _LeakyBasisWire(BaseModel):
        text: str
        assumption_basis: str = "optional_retrieval_empty"

    assert schema_trust_fields(_LeakyWire.model_json_schema()) == ["provenance"]
    assert schema_trust_fields(_LeakyBasisWire.model_json_schema()) == ["assumption_basis"]


def test_the_basis_field_is_outside_the_provider_schema() -> None:
    """I21 a: ``assumption_basis`` is server state; a wire field would make it model-required."""
    assert schema_trust_fields(ContentDocument.model_json_schema()) == []
    assert DocumentMeta.model_fields["assumption_basis"].annotation is not None
    assert "assumption_basis" not in str(ContentDocument.model_json_schema())


def test_mutation_a_trust_key_outside_the_renderer_is_detected() -> None:
    snippet = 'BANNER = "provenance_unverified"\n'

    assert catalog_key_outside_renderer("src/palatium_ai/application/orchestration/node_inputs.py", snippet)
    assert catalog_key_outside_renderer("src/palatium_ai/application/agents/formatter/notices.py", snippet) == []


def test_mutation_a_basis_key_outside_the_renderer_is_detected() -> None:
    """A second module quoting ``assumption_basis_*`` would be a second author of the reason."""
    snippet = 'BASIS = "assumption_basis_optional_retrieval_empty"\n'

    assert catalog_key_outside_renderer("src/palatium_ai/application/orchestration/node_inputs.py", snippet)
    assert catalog_key_outside_renderer("src/palatium_ai/application/agents/formatter/notices.py", snippet) == []


@pytest.mark.parametrize(
    "mutation",
    (
        'def build_formatter_input():\n    worker_summary = "banner\\n\\n" + worker_summary\n',
        'def build_formatter_input():\n    worker_summary = f"Предположение:\\n\\n{worker_summary}"\n',
        'def build_formatter_input():\n    worker_summary += "Ответ основан на допущении."\n',
        "from palatium_ai.application.agents.formatter.notices import TrustNotices\n"
        "def build_formatter_input():\n    worker_summary = TrustNotices.line('ru', 'x')\n",
        "def build_formatter_input():\n"
        "    worker_summary = UncertaintyPolicy.ensure_assumption_mark(worker_summary, detail='x')\n",
        'def build_formatter_input():\n    worker_summary = f"{provenance}: {worker_summary}"\n',
        # Seam 3 mutation: the raw reason becoming the model's prose is the defect the
        # closed ``AssumptionBasis`` type exists to prevent.
        "def build_formatter_input():\n    worker_summary = format_basis(uncertainty_reason)\n",
        'def build_formatter_input():\n    worker_summary = f"{assumption_basis}: {worker_summary}"\n',
    ),
)
def test_mutation_prefix_glue_in_input_assembly_is_detected(mutation: str) -> None:
    assert input_channel_mutations(mutation), f"I21 mutation survived: {mutation!r}"


def test_the_boundary_is_idempotent_for_both_axes() -> None:
    """Repair and re-render pass the same document through the boundary again (I21 at rest)."""
    document = ContentDocument(
        locale="ru-RU",
        blocks=(ParagraphBlock(text="тело"),),
        meta=DocumentMeta(confidence=0.7),
    )

    once = TrustNotices.apply(document, unverified=True, assumed=True)
    twice = TrustNotices.apply(once, unverified=True, assumed=True)

    assert twice == once
    assert [block.type for block in once.blocks] == ["callout", "callout", "paragraph"]


def test_the_measurement_overwrites_a_model_claim() -> None:
    """Even if a tolerant parser accepts a claimed state, the boundary assigns the real one."""
    claimed = ContentDocument(
        locale="ru-RU",
        blocks=(ParagraphBlock(text="тело"),),
        meta=DocumentMeta(confidence=0.7, provenance="verified", assumption="none"),
    )

    marked = TrustNotices.apply(claimed, unverified=True, assumed=True)

    assert marked.meta.provenance == "unverified"
    assert marked.meta.assumption == "assumed"


def test_the_formatter_input_builder_is_the_documented_seam() -> None:
    """A tripwire on the module the constitution names, so the seam cannot be renamed silently."""
    source = read_source(REPO_ROOT / "src/palatium_ai/application/orchestration/node_inputs.py")
    assert "def build_formatter_input" in source
    assert callable(build_formatter_input)
