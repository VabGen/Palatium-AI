from pathlib import Path
p=Path("tests/unit/test_sed_tool_errors.py")
t=p.read_text(encoding="utf-8")
t=t.replace("""import json

import pytest""","""import json

from uuid import uuid4

import pytest""")
t=t.replace("""from palatium_ai.domain.mcp.tool_errors import (
    SED_ANSWER_COPY,
    SED_AUTH_CODES,
    sed_answer_key,
    typed_tool_error,
)
from uuid import uuid4

from palatium_ai.domain.memory.ports import DialogTurn, DialogTurnWindow""","""from palatium_ai.domain.mcp.tool_errors import (
    SED_ANSWER_COPY,
    SED_AUTH_CODES,
    sed_answer_key,
    typed_tool_error,
)
from palatium_ai.domain.memory.ports import DialogTurn, DialogTurnWindow""")
p.write_text(t,encoding="utf-8")
