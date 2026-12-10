"""Unified diff between the pre-cut and post-cut schema prompt (step 0 report)."""

from __future__ import annotations

import difflib
import importlib.util

from pathlib import Path


def load(path: Path, name: str) -> str:
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module.FORMATTER_SCHEMA_PROMPT)


def main() -> int:
    head = load(Path(".tmp/prompts_head.py"), "prompts_head")
    post = load(Path("src/palatium_ai/application/agents/formatter/prompts.py"), "prompts_post")
    diff = difflib.unified_diff(
        head.splitlines(),
        post.splitlines(),
        fromfile="pre-cut",
        tofile="post-cut",
        lineterm="",
        n=1,
    )
    lines = list(diff)
    print("\n".join(lines) if lines else "no textual difference")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
