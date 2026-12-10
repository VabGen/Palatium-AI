# Step-0 N and G series (reports only: the frozen G trajectories are not overwritten).
$ErrorActionPreference = "Continue"
$env:PYTHONIOENCODING = "utf-8"
Set-Location "D:\project\palatium-ai"
function Mark($text) { Add-Content -Path ".tmp\step0_g.markers" -Value "$(Get-Date -Format o) $text" }

uv run python scripts/run_agent_n_live.py --mode live --runs 5 --write .tmp\step0_n.md *>> .tmp\step0_n.log
Mark "n live done"

uv run python scripts/run_agent_g_live.py --mode live --suite dev --runs 5 --write .tmp\step0_g_dev.md *>> .tmp\step0_g_dev.log
Mark "g dev done"

uv run python scripts/run_agent_g_live.py --mode live --suite test --runs 5 --write .tmp\step0_g_test.md *>> .tmp\step0_g_test.log
Mark "g test done"

Mark "G CHAIN COMPLETE"
