"""Scan modified .py files for `str.startswith/endswith` called with a set/frozenset.

AST-only: resolves literal args, names bound to module-level constants, and
`tuple(...)`/`sorted(...)` wrappers. A set/frozenset literal or a name whose
annotation/value is a set is reported. This is the P7 step 3 B audit for the
`file_reference.py` defect (`token.endswith(_DOC_ROLE_PREFIXES)` with a frozenset).
"""

from __future__ import annotations

import ast
import io
import sys
from pathlib import Path

SET_CTORS = {"set", "frozenset"}


def _module_consts(tree: ast.Module) -> dict[str, ast.expr]:
    found: dict[str, ast.expr] = {}
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
            found[node.target.id] = node.value
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node.value
    return found


def _kind(expr: ast.expr | None, consts: dict[str, ast.expr], depth: int = 0) -> str:
    if expr is None or depth > 6:
        return "unknown"
    if isinstance(expr, ast.Constant):
        return "str" if isinstance(expr.value, str) else type(expr.value).__name__
    if isinstance(expr, ast.Name):
        return _kind(consts.get(expr.id), consts, depth + 1)
    if isinstance(expr, (ast.Tuple, ast.List)):
        return "tuple" if isinstance(expr, ast.Tuple) else "list"
    if isinstance(expr, ast.Set):
        return "set"
    if isinstance(expr, ast.Call):
        name = ""
        if isinstance(expr.func, ast.Name):
            name = expr.func.id
        elif isinstance(expr.func, ast.Attribute):
            name = expr.func.attr
        if name in SET_CTORS:
            return "set"
        if name in {"tuple", "list", "sorted"}:
            return "tuple" if name != "list" else "list"
        if name == "Final" and expr.args:
            return _kind(expr.args[0], consts, depth + 1)
    if isinstance(expr, ast.Subscript):
        return _kind(expr.value, consts, depth + 1)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.BitOr):
        left = _kind(expr.left, consts, depth + 1)
        return left
    return "unknown"


def scan(path: Path) -> list[tuple[int, str, str]]:
    tree = ast.parse(io.open(path, encoding="utf-8").read(), filename=str(path))
    consts = _module_consts(tree)
    hits: list[tuple[int, str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in {"startswith", "endswith"}:
            continue
        for arg in node.args:
            kind = _kind(arg, consts)
            if kind in {"set", "list"}:
                hits.append((node.lineno, node.func.attr, kind))
            elif kind == "unknown":
                hits.append((node.lineno, node.func.attr, "unresolved"))
    return hits


def main(argv: list[str]) -> int:
    total = 0
    for raw in argv[1:]:
        path = Path(raw)
        hits = scan(path)
        if hits:
            print(f"{path}:")
            for lineno, method, kind in hits:
                print(f"  L{lineno}: .{method}(...) -> {kind}")
                total += 1
    print(f"TOTAL findings: {total}")
    return 1 if total else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
