# tests/unit/test_memory_port_rls_gate.py

"""Static gate: no ``PostgresMemoryPort`` query may run outside an RLS user scope.

Why AST and not a mocked session: a mock asserts the shape of *one* statement and
passes for every method nobody wrote a mock for. The invariant is structural — "every
``async with self._session_factory()`` block binds ``palatium.user_id`` before its first
statement, and no ``session.*`` query lives outside such a block" — so it is checked on
the parsed module. Adding a sixteenth method that opens a session and forgets the bind
turns this file red, which is the point.

The mutation test at the bottom proves the gate is not decorative: it blanks the
``await set_rls_user_scope(...)`` line of one method in an **in-memory copy** of the
source (the file on disk is never modified) and asserts the checker names exactly that
method. A gate that cannot fail is a comment.
"""

from __future__ import annotations

import ast

from pathlib import Path

import pytest

from palatium_ai.infrastructure.memory import postgres_memory_port

_BINDING = "set_rls_user_scope"
_SESSION_FACTORY = "_session_factory"
_SESSION_METHODS = frozenset({"execute", "scalar", "scalars", "get", "commit", "flush", "delete", "add"})

#: Methods that must open a scoped session. Kept explicit (not derived from the source)
#: so deleting a block and reaching for a raw ``session`` is caught by the set comparison,
#: not silently removed from the gate's own input.
_SCOPED_METHODS = frozenset(
    {
        "put",
        "get",
        "list_entries",
        "forget",
        "clear_namespace",
        "bump_access",
        "list_promotion_candidates",
        "list_corroboration_entries",
        "claim_promotion",
        "release_promotion",
        "mark_promoted",
        "sweep_expired_for_user",
        "_search_fts",
        "_search_vector",
        "_search_token_overlap",
    }
)


def _is_session_factory_call(expr: ast.expr) -> bool:
    """``self._session_factory()`` as an ``async with`` context expression."""
    return isinstance(expr, ast.Call) and isinstance(expr.func, ast.Attribute) and expr.func.attr == _SESSION_FACTORY


def _is_binding_statement(stmt: ast.stmt) -> bool:
    """``await set_rls_user_scope(session, <owner>)`` as a bare statement."""
    if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Await):
        return False
    call = stmt.value.value
    return isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == _BINDING


def _class_methods(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    cls = next((node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "PostgresMemoryPort"), None)
    assert cls is not None, "PostgresMemoryPort class not found — rename the class or this gate"
    return [node for node in cls.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]


def _scoped_blocks(method: ast.FunctionDef | ast.AsyncFunctionDef) -> list[ast.AsyncWith]:
    return [
        node
        for node in ast.walk(method)
        if isinstance(node, ast.AsyncWith) and any(_is_session_factory_call(item.context_expr) for item in node.items)
    ]


def unbound_session_methods(source: str) -> list[str]:
    """Methods whose first statement inside a session block is not the RLS bind."""
    violations: list[str] = []
    for method in _class_methods(ast.parse(source)):
        for block in _scoped_blocks(method):
            if not block.body or not _is_binding_statement(block.body[0]):
                violations.append(method.name)
                break
    return violations


def queries_outside_bound_blocks(source: str) -> list[str]:
    """Methods that call ``session.execute``/``commit`` outside a bound session block."""
    violations: list[str] = []
    for method in _class_methods(ast.parse(source)):
        bound_nodes: set[int] = set()
        for block in _scoped_blocks(method):
            if not block.body or not _is_binding_statement(block.body[0]):
                continue
            for statement in block.body:
                for node in ast.walk(statement):
                    bound_nodes.add(id(node))
        for node in ast.walk(method):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in _SESSION_METHODS
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "session"
                and id(node) not in bound_nodes
            ):
                violations.append(method.name)
                break
    return violations


def _module_source() -> str:
    return Path(postgres_memory_port.__file__).read_text(encoding="utf-8")


def _remove_binding(source: str, method_name: str) -> str:
    """Blank the first ``await set_rls_user_scope(...)`` inside ``method_name``.

    Operates on text, never on the file: the mutation is how the gate is proved, not a
    product change. Stops at the next method so a stray search cannot edit a neighbour.
    """
    lines = source.splitlines(keepends=True)
    start = next(
        (
            index
            for index, line in enumerate(lines)
            if line.startswith((f"    async def {method_name}(", f"    def {method_name}("))
        ),
        None,
    )
    assert start is not None, f"method {method_name} not found"
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.startswith(("    async def ", "    def ", "class ")):
            break
        if line.strip().startswith(f"await {_BINDING}("):
            lines[index] = ""
            return "".join(lines)
    msg = f"binding not found in {method_name}"
    raise AssertionError(msg)


def test_every_session_block_binds_the_scope_before_its_first_statement() -> None:
    source = _module_source()
    assert unbound_session_methods(source) == []
    assert queries_outside_bound_blocks(source) == []


def test_the_gate_sees_exactly_the_methods_that_open_a_scoped_session() -> None:
    """A new DB method must consciously enter this set (and hence bind the scope)."""
    tree = ast.parse(_module_source())
    seen = {method.name for method in _class_methods(tree) if _scoped_blocks(method)}
    assert seen == set(_SCOPED_METHODS)


@pytest.mark.parametrize("method_name", ("put", "get", "forget", "clear_namespace", "bump_access", "_search_vector"))
def test_the_gate_turns_red_when_one_method_skips_the_binding(method_name: str) -> None:
    """Mutation proof: remove the bind from one method → that method is reported."""
    source = _module_source()
    assert unbound_session_methods(source) == []
    mutated = _remove_binding(source, method_name)
    assert unbound_session_methods(mutated) == [method_name]


def test_the_gate_flags_a_query_issued_outside_a_bound_session_block() -> None:
    """A helper that borrows someone else's session must not pass as "covered"."""
    synthetic = """
class PostgresMemoryPort:
    async def helper(self, session):
        await session.execute("select 1")
"""
    assert queries_outside_bound_blocks(synthetic) == ["helper"]


def test_the_gate_is_not_fooled_by_a_binding_placed_after_the_query() -> None:
    """Order matters: ``SELECT`` then ``set_config`` is the same as no scope at all."""
    synthetic = """
class PostgresMemoryPort:
    async def put(self, *args):
        async with self._session_factory() as session:
            await session.execute("select 1")
            await set_rls_user_scope(session, "u1")
"""
    assert unbound_session_methods(synthetic) == ["put"]
