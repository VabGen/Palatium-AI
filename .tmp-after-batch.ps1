$ErrorActionPreference = "Continue"
Set-Location "d:\project\palatium-ai"
$sw = [Diagnostics.Stopwatch]::StartNew()

function Run($name, $cmd) {
  $t = [Diagnostics.Stopwatch]::StartNew()
  Invoke-Expression $cmd *> ".tmp-after-$name.log"
  $code = $LASTEXITCODE
  "$name exit=$code sec=$([int]$t.Elapsed.TotalSeconds)" | Out-File -Append -Encoding utf8 .tmp-after-progress.txt
}

Run "s-dev"  "uv run python scripts/run_agent_s_live.py --runs 5 --out artifacts/agent_s/after_b_dev --summary artifacts/agent_s/after_b_dev.json"
Run "s-test" "uv run python scripts/run_agent_s_live.py --test-only --runs 5 --out artifacts/agent_s/after_b_test --summary artifacts/agent_s/after_b_test.json"
Run "g-dev"  "uv run python scripts/run_agent_g_live.py --suite dev --runs 5 --write docs/AGENT_G_AFTER_STEP3_DEV.md"
Run "g-test" "uv run python scripts/run_agent_g_live.py --suite test --runs 5 --write docs/AGENT_G_AFTER_STEP3_TEST.md"

"ALLDONE total=$([int]$sw.Elapsed.TotalSeconds)" | Out-File -Append -Encoding utf8 .tmp-after-progress.txt
