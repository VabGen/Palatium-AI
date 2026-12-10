import sys, json
sys.path.insert(0,"scripts")
from pathlib import Path
from palatium_ai.application.agents.evals.agent_l import load_cases
from palatium_ai.application.agents.evals.agent_l.grader_v2 import failed_checks_v2
from agent_l_replay import build_replay
from agent_l_compare import DEFAULT_DEV_DIRS, DEFAULT_TEST2_DIRS, DEFAULT_TEST_DIRS
from grade_agent_l import collect_turns
replay=build_replay()
cases=load_cases(Path("tests/fixtures/agent_l/cases.jsonl"))+load_cases(Path("tests/fixtures/agent_l_test2/cases.jsonl"))
for c in cases:
    dirs={"dev":DEFAULT_DEV_DIRS,"test2":DEFAULT_TEST2_DIRS}.get(c["split"],DEFAULT_TEST_DIRS)
    turns=collect_turns(c,tuple(dirs))
    for i,t in enumerate(turns):
        f=failed_checks_v2(t,[str(s) for s in c["checks"]],replay)
        if "no_empty_claim" in f:
            print(c["id"],c["split"],"run",i,"answer:",repr(str(t.get("answer_text"))[:300]))
            print("  calls:",[(x.get("tool"),x.get("is_error"),x.get("arguments")) for x in (t.get("tool_calls") or [])])
