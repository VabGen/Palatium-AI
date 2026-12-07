$ErrorActionPreference = "Continue"
$integ = "D:\project\palatium-ai-wt-integration"
$log = "D:\project\palatium-ai\.tmp_gates_after.txt"
$env:PYTHONIOENCODING = "utf-8"
Set-Location $integ
$py = Join-Path $integ ".venv\Scripts\python.exe"
$head = git rev-parse --short HEAD
Set-Content -Path $log -Value "=== AFTER MERGE @ $head (deps completed + P4 social row deferred) ===" -Encoding utf8

function Gate([string]$name, [string[]]$argv) {
    Add-Content $log "`n=== $name ===" -Encoding utf8
    Write-Host "RUNNING $name"
    $sw = [Diagnostics.Stopwatch]::StartNew()
    $joined = ($argv | ForEach-Object { if ($_ -match '\s') { '"{0}"' -f $_ } else { $_ } }) -join ' '
    cmd /c "`"$py`" $joined >> `"$log`" 2>&1"
    $code = $LASTEXITCODE
    $sw.Stop()
    Add-Content $log "EXIT=$code SECS=$([int]$sw.Elapsed.TotalSeconds)" -Encoding utf8
    Write-Host "DONE $name EXIT=$code SECS=$([int]$sw.Elapsed.TotalSeconds)"
    return $code
}

$r = [ordered]@{}
$r["unit"] = Gate "unit" @("-m", "pytest", "tests/unit", "-q", "--tb=line")
$r["contract"] = Gate "contract" @("-m", "pytest", "tests/contract", "-q", "--tb=line")
$r["invariants"] = Gate "invariants" @("-m", "pytest", "tests/invariants", "-q", "--tb=line")
$r["ratchet"] = Gate "ratchet" @("scripts/check_invariant_ratchet.py", "--run")
$r["mypy"] = Gate "mypy" @("-m", "mypy", "--strict", "src/palatium_ai")
$r["ruff"] = Gate "ruff" @("-m", "ruff", "check", "src", "tests")
$r["secrets"] = Gate "secrets" @("scripts/check_env_secrets.py", "--baseline")

$r | ConvertTo-Json | Set-Content "D:\project\palatium-ai\.tmp_gates_after.json" -Encoding utf8
Write-Host "PY GATES DONE"
$r | ConvertTo-Json
