# tests/invariants/test_i22_rewrite_uses_only_trusted_memory.py

"""I22 — only `verified` facts and thread pins may rewrite the user's ask (ADR 0008 / 055).

The invariant is a *behaviour*, so the primary check is behavioural: a bundle built with
an ``inferred`` fact exposes it in ``hint_texts`` (Formatter/Researcher blocks keep every
hit) but never in ``rewrite_hint_texts`` (the only view the Contextualizer may read).
Everything else here is defence in depth:

| Layer | Test | What a regression would look like |
|---|---|---|
| Behaviour (primary) | ``test_*_only_verified_*`` | a filter that keeps ``inferred`` |
| Input model | ``test_the_contextualizer_input_has_no_raw_hint_field`` | a ``hint_texts`` field on the model |
| Assembly (AST) | ``test_the_contextualizer_node_reads_the_rewrite_view`` | ``recall.hint_texts`` in ``continuation_node`` |
| Whole path (AST) | ``test_the_contextualizer_path_never_reads_raw_hint_texts`` | any module on the path reading ``.hint_texts`` |

The AST checks are deliberately marked as a **guard against the obvious regression**, not
as the specification: they can only see a literal attribute access, so a renamed alias or
an indirection would slip past them. The behavioural test is the one that defines I22; the
AST tests exist because the mistake is cheap to make and expensive to notice in production.

Why ``hint_texts`` is legitimate elsewhere: the Formatter and the Researcher are allowed to
see every recalled hint (it is data in their prompt, not a rewrite of the user's words).
Only the Contextualizer turns a hint into a slot of the user's own request, so only that
path is closed.
"""

from __future__ import annotations

import ast

from pathlib import Path

import pytest

from palatium_ai.domain.memory.contextualizer import ContextualizerInput
from palatium_ai.domain.memory.recall import MemoryHit, MemoryRecallBundle
from tests.support.invariants import SRC_ROOT, read_source, relative, source_files

_PIN = "сравни эти два файла"
_VERIFIED = "Обращайся ко мне по имени Алексей"
_INFERRED = "Возможно, работает в Ромашке"
_GRAPH = "Аренда офиса в Минске обсуждалась в марте"

#: File names, not globs: «the Contextualizer path» must be nameable, otherwise the check
#: would scan the whole tree and fire on the Formatter, which is allowed to read hints.
_CONTEXTUALIZER_PATH: tuple[Path, ...] = (
    SRC_ROOT / "palatium_ai/application/orchestration/nodes.py",
    SRC_ROOT / "palatium_ai/application/orchestration/agent_bridge.py",
    SRC_ROOT / "palatium_ai/domain/memory/contextualizer.py",
)

#: The agent package that consumes ``ContextualizerInput`` (continuation + weaving).
_CONTEXTUALIZER_AGENTS = "palatium_ai/application/agents/context_enricher"


def _contextualizer_files() -> list[Path]:
    files = [*_CONTEXTUALIZER_PATH, *source_files(_CONTEXTUALIZER_AGENTS)]
    missing = [relative(path) for path in files if not path.is_file()]
    assert not missing, f"I22: the Contextualizer path names files that do not exist: {missing}"
    return files


def _bundle(*hits: MemoryHit) -> MemoryRecallBundle:
    return MemoryRecallBundle(thread_id="th-i22", hits=hits, max_items=8, max_chars=4000)


def _full_bundle() -> MemoryRecallBundle:
    return _bundle(
        MemoryHit(text=_PIN, kind="instruction", score=10_000, source="scratchpad"),
        MemoryHit(text=_VERIFIED, kind="preference", score=900, trust="verified"),
        MemoryHit(text=_INFERRED, kind="fact", score=800, trust="inferred"),
        MemoryHit(text=_GRAPH, kind="fact", score=700, source="graph"),
    )


#: Attributes that expose a *raw* hit on this path. Both are forbidden: reading
#: ``hint_texts`` or walking ``hits`` directly skips ``rewrite_hint_texts`` and lets an
#: ``inferred`` fact fill a slot of the user's own request (055).
_RAW_HIT_ATTRIBUTES: frozenset[str] = frozenset({"hint_texts", "hits"})


def _attributes_in_function(source: str, function: str) -> set[str]:
    """Every attribute read (``x.attr``) inside one function body, by exact name."""
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function:
            return {child.attr for child in ast.walk(node) if isinstance(child, ast.Attribute)}
    msg = f"function {function!r} not found: the seam was renamed, update the check"
    raise AssertionError(msg)


def _attributes_in_module(source: str) -> set[str]:
    return {node.attr for node in ast.walk(ast.parse(source)) if isinstance(node, ast.Attribute)}


# --- behaviour (the invariant itself) -------------------------------------------------


def test_only_verified_facts_and_thread_pins_rewrite_the_ask() -> None:
    """Primary check: the guess stays a hint, the confirmed fact may shape the request."""
    bundle = _full_bundle()

    assert bundle.rewrite_hint_texts == (_PIN, _VERIFIED)


def test_an_inferred_fact_survives_for_prompts_but_never_reaches_the_rewrite() -> None:
    """Narrowing, not amnesia: ``inferred`` is still a hint for the Formatter/Researcher."""
    bundle = _full_bundle()

    assert _INFERRED in bundle.hint_texts
    assert _INFERRED not in bundle.rewrite_hint_texts


def test_a_graph_fact_without_provenance_cannot_rewrite_the_ask() -> None:
    """No provenance is still ``inferred``: the adapters now stamp it, the default stays closed."""
    bundle = _bundle(MemoryHit(text=_GRAPH, kind="fact", score=1, source="graph"))

    assert bundle.rewrite_hint_texts == ()
    assert bundle.rewrite_dropped_hint_sources == ("graph",)


def test_a_graph_fact_with_recorded_provenance_may_rewrite_the_ask() -> None:
    """The invariant is about trust, not about the layer a hit came from (ADR 0008 §16)."""
    bundle = _bundle(MemoryHit(text=_GRAPH, kind="fact", score=1, source="graph", trust="verified"))

    assert bundle.rewrite_hint_texts == (_GRAPH,)


# --- structure (defence in depth) -----------------------------------------------------


def test_the_contextualizer_input_has_no_raw_hint_field() -> None:
    """A ``hint_texts`` field would let a caller bypass the narrowing at the model edge."""
    assert "hint_texts" not in ContextualizerInput.model_fields
    assert "rewrite_hint_texts" not in ContextualizerInput.model_fields, (
        "the narrowed view is a property of the bundle, not a caller-supplied field"
    )


def test_the_contextualizer_node_reads_the_rewrite_view() -> None:
    """AST guard: the node must name ``rewrite_hint_texts`` explicitly."""
    attrs = _attributes_in_function(read_source(_CONTEXTUALIZER_PATH[0]), "continuation_node")

    assert "rewrite_hint_texts" in attrs
    raw = attrs & _RAW_HIT_ATTRIBUTES
    assert not raw, f"I22: continuation_node reads raw recall attributes {sorted(raw)} — an inferred fact would rewrite the ask"


def test_the_contextualizer_path_never_reads_raw_hit_attributes() -> None:
    """AST guard over the whole path: no module may narrow later than the node does.

    Scoped to the path, not the repository: the Formatter and the Researcher legitimately
    read ``hint_texts`` (every hit is data for them, not a rewrite of the user's words).
    """
    offenders: list[str] = []
    for path in _contextualizer_files():
        raw = _attributes_in_module(read_source(path)) & _RAW_HIT_ATTRIBUTES
        if raw:
            offenders.append(f"{relative(path)}: {sorted(raw)}")

    assert offenders == [], f"I22: raw recall attributes read on the Contextualizer path: {offenders}"


@pytest.mark.parametrize(
    "mutation",
    (
        "async def continuation_node(state):\n    hints = recall.hint_texts\n",
        "async def continuation_node(state):\n    hints = (recall.hint_texts or ())\n",
        "async def continuation_node(state):\n    hints = tuple(h.text for h in recall.hits)\n",
    ),
)
def test_mutation_reading_raw_hints_is_detected(mutation: str) -> None:
    """The AST guard is only worth having if it goes red for the defect it names."""
    attrs = _attributes_in_function(mutation, "continuation_node")

    assert attrs & _RAW_HIT_ATTRIBUTES, f"I22 mutation survived: {mutation!r}"


def test_the_rewrite_view_is_not_mistaken_for_the_raw_one() -> None:
    """Exact attribute matching: ``rewrite_hint_texts`` must not trip the ``hint_texts`` check."""
    attrs = _attributes_in_function(
        "async def continuation_node(state):\n    hints = recall.rewrite_hint_texts\n",
        "continuation_node",
    )

    assert "rewrite_hint_texts" in attrs
    assert not attrs & _RAW_HIT_ATTRIBUTES
