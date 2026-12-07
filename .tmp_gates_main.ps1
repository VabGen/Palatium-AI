$ErrorActionPreference = "Continue"
$wt = "D:\project\palatium-ai"
$log = "D:\project\palatium-ai\.tmp_gates_main.txt"
$env:PYTHONIOENCODING = "utf-8"
Set-Location $wt
$py = Join-Path $wt ".venv\Scripts\python.exe"
Set-Content -Path $log -Value "=== OWNER BASE WORKTREE (uncommitted) unit ===" -Encoding utf8
$sw = [Diagnostics.Stopwatch]::StartNew()
cmd /c "`"$py`" -m pytest tests/unit -q --tb=no --continue-on-collection-errors >> `"$log`" 2>&1"
$code = $LASTEXITCODE
$sw.Stop()
Add-Content $log "EXIT=$code SECS=$([int]$sw.Elapsed.TotalSeconds)" -Encoding utf8
Write-Host "MAIN UNIT DONE EXIT=$code"

