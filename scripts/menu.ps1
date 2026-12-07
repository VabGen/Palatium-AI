# scripts/menu.ps1 — Palatium-AI · Control Panel
# ===========================================================================
# Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" `
# >>     -Recurse -Filter "gum.exe" -ErrorAction SilentlyContinue |
# >>     Select-Object -ExpandProperty FullName
# ---------------------------------------------------------------------------
# $env:PATH = [Environment]::GetEnvironmentVariable("PATH","User") + ";" +
# >>          [Environment]::GetEnvironmentVariable("PATH","Machine")
# ---------------------------------------------------------------------------
# gum --version
# ===========================================================================
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

if (-not (Get-Command gum -ErrorAction SilentlyContinue)) {
    Write-Host "gum not found. Run: .\scripts\setup-gum-path.ps1" -ForegroundColor Red
    exit 1
}

# Repo helpers under scripts/ are stdlib-only, so they run through uv with --no-project:
# a cold `uv run` would sync the whole project venv just to print compose flags, and a
# bare `python` is not on PATH on a stock Windows box (the menu died on it before, 001).
$uvCmd = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uvCmd) {
    Write-Host "uv not found. Install uv (https://docs.astral.sh/uv/) and re-run." -ForegroundColor Red
    exit 1
}
$Uv = $uvCmd.Source

# ── Context ────────────────────────────────────────────────────────────────
$root    = Split-Path -Parent $PSScriptRoot
$envFile = if ($env:ENV_FILE) { $env:ENV_FILE } else { "env/.env" }

$masterKey = $env:LITELLM_MASTER_KEY
if (-not $masterKey -and (Test-Path (Join-Path $root $envFile))) {
    $line = Select-String -Path (Join-Path $root $envFile) `
        -Pattern '^LITELLM_MASTER_KEY=' | Select-Object -First 1
    if ($line) { $masterKey = ($line.Line -split '=', 2)[1].Trim('"').Trim("'") }
}
if (-not $masterKey) { $masterKey = "sk-palatium-master" }

function Invoke-Compose {
    param([Parameter(ValueFromRemainingArguments = $true)] [string[]] $Rest)
    # `memory-jobs` belongs to the running stack (promote loop, see `make up`), so `restart`,
    # `ps` and `logs all` must see it — otherwise the worker is invisible to this menu.
    docker compose --env-file $envFile --profile docker-mcp --profile docker-api --profile memory-jobs @Rest
}

function Invoke-ComposeExtra {
    param([string] $Profile, [Parameter(ValueFromRemainingArguments = $true)] [string[]] $Rest)
    docker compose --env-file $envFile --profile docker-mcp --profile docker-api --profile $Profile @Rest
}

function Invoke-ComposeAttachments {
    param([Parameter(ValueFromRemainingArguments = $true)] [string[]] $Rest)
    docker compose --env-file $envFile --profile docker-mcp --profile docker-api `
        --profile attachments --profile attachments-s3 @Rest
}

function Invoke-ComposeObservability {
    param([Parameter(ValueFromRemainingArguments = $true)] [string[]] $Rest)
    # The metric stack lives in its own overlay; `--profile observability` alone only
    # resolves Langfuse v3 from docker-compose.yml.
    docker compose --env-file $envFile -f docker-compose.yml -f deploy/observability/compose.observability.yml `
        --profile observability @Rest
}

# Full-launch flags come from the probe so this menu and the Makefile cannot drift (010).
# The probe also decides whether `attachments-s3` can be added at all, from the store
# image's availability — a plain list of profiles here would silently skew from `make up`.
function Get-FullComposeArgs {
    $raw = & $Uv run --no-project python scripts/attachments_probe.py --compose-args
    if ($LASTEXITCODE -ne 0) {
        Write-Host "  attachments probe failed (exit $LASTEXITCODE) — refusing to start without its overlays (runbook §16.9)." `
            -ForegroundColor $C_ERR
        return $null
    }
    $flags = ($raw -join " ") -split "\s+" | Where-Object { $_ }
    if (-not $flags) {
        Write-Host "  attachments probe returned no flags — refusing to start without its overlays (runbook §16.9)." `
            -ForegroundColor $C_ERR
        return $null
    }
    return @($flags)
}

function Write-AttachmentsMode {
    param([switch] $Full)
    $modeArgs = @("--mode", "--env-file", $envFile)
    if ($Full) { $modeArgs += "--full" }
    Write-Host ""
    Write-Host "  Attachments mode ($envFile):" -ForegroundColor $C_ACC
    & $Uv run --no-project python scripts/attachments_probe.py @modeArgs | ForEach-Object {
        $color = if ($_ -like "warn:*") { $C_ERR } elseif ($_ -like "idle:*") { $C_MUTE } else { $C_TEXT }
        Write-Host ("    {0}" -f $_) -ForegroundColor $color
    }
}

# ── Palette ────────────────────────────────────────────────────────────────
$C_HEAD  = "White"
$C_ACC   = "Cyan"
$C_TEXT  = "Gray"
$C_MUTE  = "DarkGray"
$C_OK    = "Green"
$C_ERR   = "Red"

# ── Animations ─────────────────────────────────────────────────────────────
function Invoke-WithSpinner {
    param(
        [string]$Title,
        [scriptblock]$Action,
        [object[]]$ArgumentList = @()
    )
    $frames = @("|","/","-","\")
    $i = 0
    $job = Start-Job -ScriptBlock $Action -ArgumentList $ArgumentList
    while ($job.State -eq "Running") {
        Write-Host ("`r  {0} {1}   " -f $frames[$i % $frames.Length], $Title) `
            -NoNewline -ForegroundColor $C_ACC
        $i++
        Start-Sleep -Milliseconds 100
    }
    $out = Receive-Job $job -ErrorAction SilentlyContinue
    Remove-Job $job
    Write-Host ("`r  OK  {0}                    " -f $Title) -ForegroundColor $C_OK
    return $out
}

# ── Menu ───────────────────────────────────────────────────────────────────
$menu = @(
    @{ Type = "group"; Text = "STACK" }
    @{ Type = "item";  Text = "Start stack";            Hint = "up (no observability)";   Key = "start" }
    @{ Type = "item";  Text = "Start full stack";       Hint = "up + observability";      Key = "start-full" }
    @{ Type = "item";  Text = "Rebuild api + MCP";      Hint = "build+up api,mcp";        Key = "rebuild-app" }
    @{ Type = "item";  Text = "Restart";                Hint = "up -d";                   Key = "restart" }
    @{ Type = "item";  Text = "Stop stack";             Hint = "down";                    Key = "stop" }
    @{ Type = "item";  Text = "Full reset (volumes)";   Hint = "down -v";                 Key = "reset" }
    @{ Type = "group"; Text = "LOGS" }
    @{ Type = "item";  Text = "Logs  all";              Hint = "-f";            Key = "logs" }
    @{ Type = "item";  Text = "Logs  litellm";          Hint = "litellm";       Key = "logs-litellm" }
    @{ Type = "item";  Text = "Logs  api";              Hint = "api";           Key = "logs-api" }
    @{ Type = "group"; Text = "DIAGNOSTICS" }
    @{ Type = "item";  Text = "Service status";         Hint = "ps";            Key = "ps" }
    @{ Type = "item";  Text = "Check endpoints";        Hint = "health";        Key = "health" }
    @{ Type = "item";  Text = "Validate compose";       Hint = "config";        Key = "validate" }
    @{ Type = "item";  Text = "LiteLLM models";         Hint = "/v1/models";    Key = "models" }
    @{ Type = "item";  Text = "Test tier-mid";          Hint = "chat";          Key = "test-tier" }
    @{ Type = "item";  Text = "Alembic migrations";     Hint = "upgrade head";  Key = "migrate" }
    @{ Type = "item";  Text = "List Postgres DBs";      Hint = "psql";          Key = "list-dbs" }
    @{ Type = "group"; Text = "ATTACHMENTS" }
    @{ Type = "item";  Text = "Start AV engine";        Hint = "profile attachments";    Key = "attach-up" }
    @{ Type = "item";  Text = "Start S3 store";         Hint = "profile attachments-s3"; Key = "attach-s3-up" }
    @{ Type = "item";  Text = "Stop attachments";       Hint = "stop clamav+minio";      Key = "attach-down" }
    @{ Type = "item";  Text = "Probe attachments";      Hint = "api+clamd+s3";           Key = "attach-probe" }
    @{ Type = "item";  Text = "Logs  clamav";           Hint = "-f";                     Key = "attach-logs-av" }
    @{ Type = "item";  Text = "Logs  minio";            Hint = "-f";                     Key = "attach-logs-s3" }
    @{ Type = "group"; Text = "OBSERVABILITY  (Langfuse v3 + ClickHouse)" }
    @{ Type = "item";  Text = "Start observability";    Hint = "langfuse + prometheus/grafana/loki"; Key = "obs-up" }
    @{ Type = "item";  Text = "Stop observability";     Hint = "stop langfuse+clickhouse+metrics";   Key = "obs-down" }
    @{ Type = "item";  Text = "Logs  langfuse";         Hint = "-f";                      Key = "obs-logs" }
    @{ Type = "item";  Text = "Open Langfuse UI";       Hint = ":3000";                   Key = "obs-ui" }
    @{ Type = "group"; Text = "UTILITIES" }
    @{ Type = "item";  Text = "Shell  api";             Hint = "sh";            Key = "shell" }
    @{ Type = "item";  Text = "Open Swagger UI";        Hint = ":8000/docs";    Key = "swagger" }
    @{ Type = "item";  Text = "Open LiteLLM UI";        Hint = ":4000/ui";      Key = "litellm-ui" }
    @{ Type = "item";  Text = "Exit";                   Hint = "q";             Key = "exit" }
)

$selectable = 0..($menu.Count - 1) | Where-Object { $menu[$_].Type -eq "item" }

# ── Rendering ──────────────────────────────────────────────────────────────
function Write-MenuFrame {
    param([array]$Menu, [int[]]$Selectable, [int]$Pos, [int]$HintCol = 50)

    $w = [Math]::Max(60, [Console]::WindowWidth - 1)

    # Header
    Write-Host "  " -NoNewline
    Write-Host "▎ " -NoNewline -ForegroundColor $C_ACC
    Write-Host "PALATIUM-AI" -NoNewline -ForegroundColor $C_HEAD
    Write-Host "  ·  " -NoNewline -ForegroundColor $C_MUTE
    Write-Host "Control Panel" -ForegroundColor $C_HEAD
    Write-Host "  " -NoNewline
    Write-Host ("─" * ($w - 2)) -ForegroundColor $C_MUTE

    for ($i = 0; $i -lt $Menu.Count; $i++) {
        $row = $Menu[$i]

        if ($row.Type -eq "group") {
            Write-Host "  " -NoNewline
            Write-Host $row.Text -ForegroundColor $C_ACC
            continue
        }

        $isSelected = ($Selectable[$Pos] -eq $i)
        $pad   = [Math]::Max(1, $HintCol - 4 - $row.Text.Length)
        $trail = [Math]::Max(0, $w - 6 - $row.Text.Length - $pad - $row.Hint.Length)

        if ($isSelected) {
            Write-Host "  " -NoNewline
            Write-Host "> " -NoNewline -ForegroundColor $C_ACC
            Write-Host $row.Text -NoNewline -ForegroundColor $C_ACC
            Write-Host (" " * $pad) -NoNewline
            Write-Host $row.Hint -NoNewline -ForegroundColor $C_MUTE
            Write-Host (" " * $trail)
        } else {
            Write-Host "    " -NoNewline
            Write-Host $row.Text -NoNewline -ForegroundColor $C_TEXT
            Write-Host (" " * $pad) -NoNewline
            Write-Host $row.Hint -NoNewline -ForegroundColor $C_MUTE
            Write-Host (" " * $trail)
        }
    }

    Write-Host "  " -NoNewline
    Write-Host ("─" * ($w - 2)) -ForegroundColor $C_MUTE
    Write-Host "  " -NoNewline
    Write-Host "Up/Down" -NoNewline -ForegroundColor $C_ACC
    Write-Host " navigate   " -NoNewline -ForegroundColor $C_MUTE
    Write-Host "Enter" -NoNewline -ForegroundColor $C_ACC
    Write-Host " submit   " -NoNewline -ForegroundColor $C_MUTE
    Write-Host "q" -NoNewline -ForegroundColor $C_ACC
    Write-Host " quit" -ForegroundColor $C_MUTE
}

function Read-Menu {
    param([array]$Menu, [int[]]$Selectable)

    $pos = 0
    $prevCursor = [Console]::CursorVisible
    [Console]::CursorVisible = $false

    try {
        while ($true) {
            Clear-Host
            Write-MenuFrame -Menu $Menu -Selectable $Selectable -Pos $pos

            $wh = try { $Host.UI.RawUI.WindowSize.Height } catch { 40 }
            if ($wh -lt 30) {
                Write-Host ""
                Write-Host "  Window height $wh < 30. Enlarge window to avoid clipping." `
                    -ForegroundColor DarkYellow
            }

            $key = [Console]::ReadKey($true)

            switch ($key.Key) {
                'UpArrow'   { $pos = ($pos - 1 + $Selectable.Count) % $Selectable.Count }
                'DownArrow' { $pos = ($pos + 1) % $Selectable.Count }
                'Enter'     { return $Menu[$Selectable[$pos]].Key }
                'Escape'    { return "exit" }
                'Q'         { return "exit" }
            }
        }
    } finally {
        [Console]::CursorVisible = $prevCursor
    }
}

# ── Main loop ──────────────────────────────────────────────────────────────
Push-Location $root
try {
    :MainLoop while ($true) {
        $choice = Read-Menu -Menu $menu -Selectable $selectable

        switch ($choice) {
            "start"        {
                $composeArgs = Get-FullComposeArgs
                if (-not $composeArgs) { break }
                $withS3 = $composeArgs -contains "attachments-s3"
                $title = if ($withS3) { "Starting stack (api+mcp+av+s3+memory-jobs+knowledge-tei)..." } else { "Starting stack (api+mcp+av+memory-jobs+knowledge-tei)..." }
                Invoke-WithSpinner -Title $title -ArgumentList @($root, $envFile, $composeArgs) -Action {
                    param($rootDir, $envFileArg, $composeFlagArgs)
                    Set-Location $rootDir
                    docker compose --env-file $envFileArg @composeFlagArgs up -d --build
                }
                Write-AttachmentsMode -Full
            }
            "start-full"   {
                $fullArgs = Get-FullComposeArgs
                if (-not $fullArgs) { break }
                # The metric stack (Prometheus/Grafana/Loki/Alertmanager) is a separate
                # overlay — `--profile observability` alone starts only Langfuse v3.
                $composeArgs = @("--profile", "observability") + $fullArgs + `
                    @("-f", "deploy/observability/compose.observability.yml")
                Invoke-WithSpinner -Title "Starting full stack (+observability)..." -ArgumentList @($root, $envFile, $composeArgs) -Action {
                    param($rootDir, $envFileArg, $composeFlagArgs)
                    Set-Location $rootDir
                    docker compose --env-file $envFileArg @composeFlagArgs up -d --build
                }
                Write-AttachmentsMode -Full
                # Same check as `make up-full`: measure, do not announce a fixed number.
                & $Uv run --no-project python scripts/make_helpers.py vm-budget --env-file $envFile `
                    --compose-args ($composeArgs -join " ")
                Write-Host ""
                Write-Host "  Langfuse http://localhost:3000 · Grafana http://localhost:3001 · Prometheus http://localhost:9090" -ForegroundColor $C_MUTE
            }
            "rebuild-app"  {
                Invoke-Compose build api mcp-edms mcp-analytics
                if ($LASTEXITCODE -eq 0) {
                    # memory-consolidate runs the same image: leaving it up would keep the
                    # previous build serving promote/retention.
                    Invoke-Compose up -d --no-deps api mcp-edms mcp-analytics memory-consolidate
                } else {
                    Write-Host "  build failed — nothing restarted" -ForegroundColor $C_ERR
                }
            }
            "restart"      { Invoke-Compose up -d }
            "stop"         { Invoke-Compose down }
            "reset"        {
                if (gum confirm "Delete volumes? This is irreversible.") {
                    Invoke-Compose down -v
                }
            }
            "logs"         { Invoke-Compose logs -f }
            "logs-litellm" { Invoke-Compose logs -f litellm }
            "logs-api"     { Invoke-Compose logs -f api }
            "ps"           { Invoke-Compose ps }
            "health" {
                # Single source of truth: `make verify` runs the same helper, so the two
                # entry points cannot drift on which endpoints count as "up" (010).
                & $Uv run --no-project python scripts/make_helpers.py verify
                if ($LASTEXITCODE -ne 0) {
                    Write-Host ""
                    Write-Host "  Some endpoints are down — check 'Service status' / 'Logs all'." -ForegroundColor $C_ERR
                }
            }
            "validate" {
                Invoke-Compose config --quiet
                if ($LASTEXITCODE -eq 0) {
                    Write-Host "  OK    docker-compose.yml is valid" -ForegroundColor $C_OK
                } else {
                    Write-Host "  FAIL  docker-compose.yml is invalid" -ForegroundColor $C_ERR
                }
            }
            "models" {
                $raw = curl.exe -sf -H "Authorization: Bearer $masterKey" http://localhost:4000/v1/models
                if ($raw) { $raw | ConvertFrom-Json | ConvertTo-Json -Depth 20 } `
                    else { Write-Host "  LiteLLM is not answering on :4000" -ForegroundColor $C_ERR }
            }
            "test-tier" {
                $json = '{"model":"tier-mid","messages":[{"role":"user","content":"Say OK"}]}'
                $raw = curl.exe -sf http://localhost:4000/v1/chat/completions `
                    -H "Authorization: Bearer $masterKey" `
                    -H "Content-Type: application/json" `
                    -d $json
                if ($raw) { $raw | ConvertFrom-Json | ConvertTo-Json -Depth 20 } `
                    else { Write-Host "  LiteLLM is not answering on :4000" -ForegroundColor $C_ERR }
            }
            "migrate"      { Invoke-Compose exec api alembic upgrade head }
            "list-dbs"     { Invoke-Compose exec postgres psql -U postgres -c "\l" }
            "attach-up"    { Invoke-ComposeExtra "attachments" up -d clamav }
            "attach-s3-up" {
                & $Uv run --no-project python scripts/attachments_probe.py --preflight-image --skip-s3 --skip-clamav --skip-api
                if ($LASTEXITCODE -eq 0) {
                    Invoke-ComposeExtra "attachments-s3" up -d minio
                } else {
                    Write-Host ""
                    Write-Host "  S3 image is not pullable — check the minio image pin in docker-compose.yml (runbook §16.9)." `
                        -ForegroundColor $C_ERR
                    Write-Host "  Local dev needs no object store: ATTACHMENTS_BLOB_BACKEND=filesystem." `
                        -ForegroundColor $C_MUTE
                }
            }
            "attach-down"  { Invoke-ComposeAttachments stop clamav minio }
            "attach-probe" { & $Uv run --no-project python scripts/attachments_probe.py }
            "attach-logs-av" { Invoke-ComposeExtra "attachments" logs -f clamav }
            "attach-logs-s3" { Invoke-ComposeExtra "attachments-s3" logs -f minio }
            "obs-up"       { Invoke-ComposeObservability up -d minio silo-init clickhouse langfuse-web langfuse-worker prometheus alertmanager grafana loki }
            "obs-down"     { Invoke-ComposeObservability stop langfuse-web langfuse-worker clickhouse prometheus alertmanager grafana loki }
            "obs-logs"     { Invoke-ComposeObservability logs -f langfuse-web langfuse-worker }
            "obs-ui"       { Start-Process "http://localhost:3000" }
            "shell"        { Invoke-Compose exec api sh }
            "swagger"      { Start-Process "http://localhost:8000/docs" }
            "litellm-ui"   { Start-Process "http://localhost:4000/ui" }
            "exit"         { break MainLoop }
        }

        if ($choice -ne "exit") {
            Write-Host ""
            Write-Host "  Press Enter to return..." -ForegroundColor $C_MUTE
            Read-Host | Out-Null
        }
    }
} finally {
    Pop-Location
    Write-Host ""
    Write-Host "  Session ended." -ForegroundColor $C_MUTE
}
