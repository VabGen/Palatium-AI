$ErrorActionPreference = 'Continue'
$env:PYTHONIOENCODING = 'utf-8'
Set-Location 'D:\project\palatium-ai'
$log = '.tmp\step0final\chain.log'
"=== L-test post-cut ===" | Add-Content $log
uv run python scripts/run_p8_diagnosis.py --dialogs conv d03 d12 d13 d13_contacts d13_dept d13_roles --states no_file thread_files --sed-modes valid --runs 5 --write-json-dir tests/fixtures/agent_p8/step0/test_post *>> $log
"=== G dev ===" | Add-Content $log
uv run python scripts/run_agent_g_live.py --mode live --runs 5 --suite dev --write docs/AGENT_G_AFTER_STEP0_DEV.md --write-trajectories *>> $log
"=== G test ===" | Add-Content $log
uv run python scripts/run_agent_g_live.py --mode live --runs 5 --suite test --write docs/AGENT_G_AFTER_STEP0_TEST.md --write-trajectories *>> $log
"=== N live ===" | Add-Content $log
uv run python scripts/run_agent_n_live.py --mode live --runs 5 --write docs/AGENT_N_AFTER_STEP0.md --write-trajectories *>> $log
"=== DONE ===" | Add-Content $log
