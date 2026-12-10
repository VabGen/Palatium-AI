from pathlib import Path
p=Path("src/palatium_ai/domain/memory/replay.py")
t=p.read_text(encoding="utf-8")
t=t.replace("""from collections.abc import Sequence
from dataclasses import dataclass""","""from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise""")
t=t.replace("""    contiguous = all(right == left + 1 for left, right in zip(seqs, seqs[1:], strict=False))""","""    contiguous = all(right == left + 1 for left, right in pairwise(seqs))""")
p.write_text(t,encoding="utf-8")
p=Path("tests/unit/test_sed_tool_errors.py")
t=p.read_text(encoding="utf-8")
t=t.replace("from palatium_ai.domain.memory.ports import DialogTurn, DialogTurnWindow","from palatium_ai.domain.memory.ports import DialogTurn")
p.write_text(t,encoding="utf-8")
