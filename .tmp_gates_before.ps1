$ErrorActionPreference = "Continue"
$wt = "D:\project\palatium-ai-wt-base-gates"
$log = "D:\project\palatium-ai\.tmp_gates_before.txt"
$env:PYTHONIOENCODING = "utf-8"
Set-Location $wt
$py = Join-Path $wt ".venv\Scripts\python.exe"
Set-Content -Path $log -Value "=== BEFORE MERGE @ 4c6a545 ===" -Encoding utf8

function Gate([string]$name, [string[]]$argv) {
    Add-Content $log "`n=== $name ==="
    Write-Host "RUNNING $name"
    $sw = [Diagnostics.Stopwatch]::StartNew()
    & $py @argv >> $log 2>&1
    $code = $LASTEXITCODE
    $sw.Stop()
    Add-Content $log "EXIT=$code SECS=$([int]$sw.Elapsed.TotalSeconds)"
    Write-Host "DONE $name EXIT=$code SECS=$([int]$sw.Elapsed.TotalSeconds)"
    return $code
}

$r = @{}
$r["unit"] = Gate "unit" @("-m", "pytest", "tests/unit", "-q", "--tb=line")
$r["contract"] = Gate "contract" @("-m", "pytest", "tests/contract", "-q", "--tb=line")
$r["invariants"] = Gate "invariants" @("-m", "pytest", "tests/invariants", "-q", "--tb=line")
$r["ratchet"] = Gate "ratchet" @("scripts/check_invariant_ratchet.py", "--run")
$r["mypy"] = Gate "mypy" @("-m", "mypy", "--strict", "src/palatium_ai")
$r["ruff"] = Gate "ruff" @("-m", "ruff", "check", "src", "tests")
$r["secrets"] = "N/A (script introduced in I1)"
$r | ConvertTo-Json | Set-Content "D:\project\palatium-ai\.tmp_gates_before.json" -Encoding utf8
Write-Host "BEFORE GATES DONE"
$r | ConvertTo-Json
