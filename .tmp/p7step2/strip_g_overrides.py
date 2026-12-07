"""One-shot: drop the empty `forbidden_needles=()` override from non-control G cases."""

import re
import pathlib

path = pathlib.Path("src/palatium_ai/domain/mcp/agent_g_eval.py")
text = path.read_text(encoding="utf-8")
blocks = text.split("    AgentGCase(")
out = [blocks[0]]
removed = []
for block in blocks[1:]:
    case_id = re.search(r'case_id="(G\d+)"', block).group(1)
    is_control = 'task_kind="control"' in block
    if not is_control and "        forbidden_needles=(),\n" in block:
        block = block.replace("        forbidden_needles=(),\n", "", 1)
        removed.append(case_id)
    out.append(block)
path.write_text("    AgentGCase(".join(out), encoding="utf-8")
print("removed override from:", removed)
