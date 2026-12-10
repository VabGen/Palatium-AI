from pathlib import Path
p=Path("tests/unit/test_sed_tool_errors.py")
t=p.read_text(encoding="utf-8")
t=t.replace(
"""from palatium_ai.domain.memory.ports import DialogTurn, DialogTurnWindow""",
"""from uuid import uuid4

from palatium_ai.domain.memory.ports import DialogTurn, DialogTurnWindow
from palatium_ai.domain.memory.replay import ReplayDecision, ReplayPlan, plan_turn_replay""")
p.write_text(t,encoding="utf-8")
print(t[:2600])
