$ErrorActionPreference = "Continue"
$integ = "D:\project\palatium-ai-wt-integration"
$log = "D:\project\palatium-ai\.tmp_gates_after.txt"
$env:PYTHONIOENCODING = "utf-8"
$env:UV_LINK_MODE = "copy"
Set-Location $integ
$head = git rev-parse --short HEAD
Set-Content -Path $log -Value "=== AFTER MERGE @ $head ===" -Encoding utf8

function Gate([string]$name, [string]$cmd) {
    Add-Content $log "`n=== $name ==="
    Write-Host "RUNNING $name"
    $sw = [Diagnostics.Stopwatch]::StartNew()
    cmd /c $cmd >> $log 2>&1
    $code = $LASTEXITCODE
    $sw.Stop()
    Add-Content $log "EXIT=$code SECS=$([int]$sw.Elapsed.TotalSeconds)"
    Write-Host "DONE $name EXIT=$code"
    return $code
}

$r = @{}
$r["unit"] = Gate "unit" "uv run pytest tests/unit -q --tb=line"
$r["contract"] = Gate "contract" "uv run pytest tests/contract -q --tb=line"
$r["invariants"] = Gate "invariants" "uv run pytest tests/invariants -q --tb=line"
$r["ratchet"] = Gate "ratchet" "uv run python scripts/check_invariant_ratchet.py --run"
$r["mypy"] = Gate "mypy" "uv run mypy --strict src/palatium_ai"
$r["ruff"] = Gate "ruff" "uv run ruff check src tests"
$r["secrets"] = Gate "secrets" "uv run python scripts/check_env_secrets.py --baseline"

# web
Set-Location "$integ\web"
Add-Content $log "`n=== vitest ==="
npm run test -- --run >> $log 2>&1
$r["vitest"] = $LASTEXITCODE
Add-Content $log "EXIT=$($r['vitest'])"
Add-Content $log "`n=== playwright embed (interaction.spec) ==="
npx playwright test e2e/interaction.spec.ts --reporter=line >> $log 2>&1
$r["playwright_embed"] = $LASTEXITCODE
Add-Content $log "EXIT=$($r['playwright_embed'])"

# N-series live (may skip if no stack)
Set-Location $integ
Add-Content $log "`n=== N live x5 N1,N2,N4,N6a,N6b,N7 ==="
uv run python scripts/run_agent_n_live.py --cases N1,N2,N4,N6a,N6b,N7 --runs 5 >> $log 2>&1
$r["N_live"] = $LASTEXITCODE
Add-Content $log "EXIT=$($r['N_live'])"

$r | ConvertTo-Json | Set-Content "D:\project\palatium-ai\.tmp_gates_after.json" -Encoding utf8
Write-Host "ALL DONE"
$r | ConvertTo-Json
