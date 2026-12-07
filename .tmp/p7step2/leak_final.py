import sys, pathlib
sys.path.insert(0, ".tmp/p7step2")
import importlib.util
spec = importlib.util.spec_from_file_location("lr", ".tmp/p7step2/leak_rate.py")
lr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lr)
before = lr.turns_of(pathlib.Path("tests/fixtures/agent_p7/diagnosis"))
final = lr.turns_of(pathlib.Path(".tmp/p7step2/diagnosis_final"))
after = lr.turns_of(pathlib.Path(".tmp/p7step2/diagnosis_after"))
lr.report("BEFORE (frozen baseline set)", before)
lr.report("AFTER step-2 (19:40 run, full 7x7x5)", after)
lr.report("FINAL (A4 rule refinement, full 7x7x5)", final)
cells = {t["_combo"] for t in before}
lr.report("FINAL restricted to baseline cells", [t for t in final if t["_combo"] in cells])
