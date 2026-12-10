from pathlib import Path
p=Path("src/palatium_ai/application/services/intent_service.py")
lines=p.read_text(encoding="utf-8").splitlines()
start=next(i for i,l in enumerate(lines) if "async def _discard_failed_sed_turn" in l)
end=next(i for i,l in enumerate(lines[start:], start) if "async def _commit_turn_state" in l)
print(start+1,end+1)
