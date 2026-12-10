from pathlib import Path
p=Path("scripts/run_p8_g15_warm_expired.py")
t=p.read_text(encoding="utf-8")
t=t.replace("""from dataclasses import dataclass, field
from pathlib import Path""","""from dataclasses import dataclass
from pathlib import Path""")
t=t.replace("""def _sed_tool_called(turn: TurnRecord) -> bool:
    return any(str(call["tool"]).startswith(("get_", "list_", "search_", "read_")) for call in turn.tool_calls)""","""def _sed_tool_called(turn: TurnRecord) -> bool:
    \"\"\"Any tool call at all: the G15 defect is exactly ``tool_calls == []``.\"\"\"
    return bool(turn.tool_calls)""")
t=t.replace("""    stack: Any,
    redis: _MemRedis,
    store: SedBearerStore,
    capture: Any,
    sed_jwt: str,
) -> RunRecord:""","""    stack: Any,
    registry: StoreBoundRegistry,
    redis: _MemRedis,
    store: SedBearerStore,
    capture: Any,
    sed_jwt: str,
) -> RunRecord:""")
t=t.replace("""    registry = stack.registry
    if not isinstance(registry, StoreBoundRegistry):  # pragma: no cover - harness wiring
        raise RuntimeError("G15 needs the store-bound EDMS stub")

    registry.subject""","""    registry.subject""")
t=t.replace("""                stack=stack,
                redis=redis,""","""                stack=stack,
                registry=registry,
                redis=redis,""")
p.write_text(t,encoding="utf-8")
print("ok")
