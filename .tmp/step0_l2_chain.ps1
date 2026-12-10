# Step-0 L-test2 artifacts + G15 lifecycle, run in parallel with the L-dev/test rerun.
$ErrorActionPreference = "Continue"
$env:PYTHONIOENCODING = "utf-8"
Set-Location "D:\project\palatium-ai"
function Mark($text) { Add-Content -Path ".tmp\step0_l2.markers" -Value "$(Get-Date -Format o) $text" }

uv run python scripts/run_p8_diagnosis.py --dialogs p_role p_post p_dept_colloquial p_contacts_typo p_self_summary --states no_file --sed-modes valid --runs 5 --write-json-dir tests/fixtures/agent_p8/step0/test2_profile_valid *>> .tmp\step0_l2_profile_valid.log
Mark "l2 profile valid done"

uv run python scripts/run_p8_diagnosis.py --dialogs p_dept_colloquial p_self_summary --states no_file --sed-modes expired --runs 5 --write-json-dir tests/fixtures/agent_p8/step0/test2_profile_expired *>> .tmp\step0_l2_profile_expired.log
Mark "l2 profile expired done"

uv run python scripts/run_p8_diagnosis.py --dialogs f_extract f_analysis f_control f_objection f_three f_summary --states thread_files --sed-modes valid --runs 5 --write-json-dir tests/fixtures/agent_p8/step0/test2_files *>> .tmp\step0_l2_files.log
Mark "l2 files done"

uv run python scripts/run_p8_diagnosis.py --dialogs c_code c_interactive d_letter --states no_file --sed-modes valid --runs 5 --write-json-dir tests/fixtures/agent_p8/step0/test2_code *>> .tmp\step0_l2_code.log
Mark "l2 code done"

foreach ($i in 1..5) {
    uv run python scripts/run_p8_g1_token_lifecycle.py --wait-seconds 21 --write-json ".tmp/g15_run$i.json" *>> .tmp\step0_g15.log
    Mark "g15 run $i"
}

Mark "L2 CHAIN COMPLETE"
