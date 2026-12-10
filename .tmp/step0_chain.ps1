# Step-0 measurement chain (owner item 2). Runs detached; each step appends a marker.
$ErrorActionPreference = "Continue"
$env:PYTHONIOENCODING = "utf-8"
Set-Location "D:\project\palatium-ai"
function Mark($text) { Add-Content -Path ".tmp\step0_chain.markers" -Value "$(Get-Date -Format o) $text" }

Mark "waiting for pid 5692"
try { Wait-Process -Id 5692 -Timeout 7200 } catch { Mark "wait timeout/absent" }
Mark "old harness finished"

# L-test2 profile, valid token
uv run python scripts/run_p8_diagnosis.py --dialogs p_role p_post p_dept_colloquial p_contacts_typo p_self_summary --states no_file --sed-modes valid --runs 5 --write-json-dir tests/fixtures/agent_p8/step0/test2_profile_valid *>> .tmp\step0_l2_profile_valid.log
Mark "l2 profile valid done"

# L-test2 profile, expired token (same dialogs, separate artifacts + manifest)
uv run python scripts/run_p8_diagnosis.py --dialogs p_dept_colloquial p_self_summary --states no_file --sed-modes expired --runs 5 --write-json-dir tests/fixtures/agent_p8/step0/test2_profile_expired *>> .tmp\step0_l2_profile_expired.log
Mark "l2 profile expired done"

# L-test2 thread files
uv run python scripts/run_p8_diagnosis.py --dialogs f_extract f_analysis f_control f_objection f_three f_summary --states thread_files --sed-modes valid --runs 5 --write-json-dir tests/fixtures/agent_p8/step0/test2_files *>> .tmp\step0_l2_files.log
Mark "l2 files done"

# L-test2 code, interactive, document
uv run python scripts/run_p8_diagnosis.py --dialogs c_code c_interactive d_letter --states no_file --sed-modes valid --runs 5 --write-json-dir tests/fixtures/agent_p8/step0/test2_code *>> .tmp\step0_l2_code.log
Mark "l2 code done"

# G15: same-thread expiry lifecycle, 5 runs
foreach ($i in 1..5) {
    uv run python scripts/run_p8_g1_token_lifecycle.py --wait-seconds 21 --write-json ".tmp/g15_run$i.json" *>> .tmp\step0_g15.log
    Mark "g15 run $i"
}

# N (natural) live x5
uv run python scripts/run_agent_n_live.py --mode live --runs 5 --write .tmp\step0_n.md *>> .tmp\step0_n.log
Mark "n live done"

# G dev and G test, live x5 (reports only; frozen trajectories untouched)
uv run python scripts/run_agent_g_live.py --mode live --suite dev --runs 5 --write .tmp\step0_g_dev.md *>> .tmp\step0_g_dev.log
Mark "g dev done"
uv run python scripts/run_agent_g_live.py --mode live --suite test --runs 5 --write .tmp\step0_g_test.md *>> .tmp\step0_g_test.log
Mark "g test done"

Mark "CHAIN COMPLETE"
