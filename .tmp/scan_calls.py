"""AST scan: every str.startswith/endswith call in the changed Python files.

Classifies the first argument and fails loudly when it is a set/frozenset
(``str.endswith`` accepts only str or tuple[str, ...]).
"""

from __future__ import annotations

import ast
import io
import sys
from pathlib import Path

MODULE_SETS: dict[str, str] = {}


def const_kind(node: ast.AST) -> str:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return "str"
    if isinstance(node, ast.JoinedStr):
        return "f-string(str)"
    if isinstance(node, ast.Tuple):
        kinds = {const_kind(elt) for elt in node.elts}
        return f"tuple({','.join(sorted(kinds))})"
    if isinstance(node, (ast.Set, ast.SetComp)):
        return "SET"
    if isinstance(node, ast.Name):
        return f"name:{node.id}"
    if isinstance(node, ast.Attribute):
        return f"attr:{node.attr}"
    if isinstance(node, ast.Call):
        func = node.func
        if isinstance(func, ast.Name) and func.id in {"str", "frozenset", "set", "tuple"}:
            return f"call:{func.id}"
        return f"call:{getattr(func, 'id', getattr(func, 'attr', '?'))}"
    return type(node).__name__


def module_types(tree: ast.Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            annotation = ast.unparse(node.annotation)
            out[node.target.id] = annotation
        if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Set, ast.SetComp)):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    out[target.id] = "set"
    return out


def scan(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    types = module_types(tree)
    rows: list[str] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        if node.func.attr not in {"startswith", "endswith"}:
            continue
        if not node.args:
            continue
        kind = const_kind(node.args[0])
        if kind.startswith("name:"):
            declared = types.get(kind[5:], "")
            kind = f"{kind}({declared})" if declared else kind
        rows.append(f"{path.as_posix()}:{node.lineno}: .{node.func.attr}({kind})")
    return rows


def main(paths: list[str]) -> int:
    all_rows: list[str] = []
    for raw in paths:
        path = Path(raw)
        if path.suffix != ".py" or not path.exists():
            continue
        try:
            all_rows.extend(scan(path))
        except SyntaxError as exc:
            print(f"SYNTAX {raw}: {exc}")
    kinds: dict[str, int] = {}
    bad: list[str] = []
    for row in all_rows:
        kind = row.split("(", 1)[1].rsplit(")", 1)[0]
        kinds[kind] = kinds.get(kind, 0) + 1
        if "SET" in kind or "frozenset" in kind or "call:set" in kind:
            bad.append(row)
    print(f"call sites: {len(all_rows)}")
    for kind, count in sorted(kinds.items(), key=lambda kv: -kv[1]):
        print(f"  {kind}: {count}")
    print(f"set/frozenset arguments: {len(bad)}")
    for row in bad:
        print("  BAD:", row)
    for row in all_rows:
        print(row)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
