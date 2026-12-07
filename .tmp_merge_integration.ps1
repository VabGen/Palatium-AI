# Sequential merge into integration/main-candidate
$ErrorActionPreference = "Stop"
$integ = "D:\project\palatium-ai-wt-integration"
$base = "D:\project\palatium-ai"
Set-Location $integ

# Merge order (independent → dependent):
# 1. i1 (secrets) — no overlap
# 2. i2a (sed bearer) — no overlap with i1
# 3. p1 @ 4c80f4d (evals only, NOT fe0c3cc/P4)
# 4. p2a (needs sed_identity from i2a)
# 5. p3 (needs address_preference from p2a; locales may conflict with p4 later)
# 6. p4 / fe0c3cc (value grounding)
# 7. adr-0033 (docs + tracing; locales-independent)

$steps = @(
  @{ name = "feature/i1-env-secrets"; ref = "feature/i1-env-secrets" },
  @{ name = "feature/i2a-sed-bearer"; ref = "feature/i2a-sed-bearer" },
  @{ name = "feature/agent-n-p1-p1c@4c80f4d"; ref = "4c80f4d" },
  @{ name = "feature/agent-n-p2a"; ref = "feature/agent-n-p2a" },
  @{ name = "feature/agent-n-p3-p3b"; ref = "feature/agent-n-p3-p3b" },
  @{ name = "feature/agent-n-p4"; ref = "feature/agent-n-p4" },
  @{ name = "feature/adr-0033-tracing"; ref = "feature/adr-0033-tracing" }
)

$log = "D:\project\palatium-ai\.tmp_merge_log.txt"
"MERGE START $(Get-Date -Format o)" | Set-Content $log -Encoding utf8

foreach ($s in $steps) {
  "`n==== MERGE $($s.name) ($($s.ref)) ====" | Tee-Object -FilePath $log -Append
  git merge --no-ff --no-edit $s.ref 2>&1 | Tee-Object -FilePath $log -Append
  if ($LASTEXITCODE -ne 0) {
    "CONFLICT on $($s.name)" | Tee-Object -FilePath $log -Append
    git status --porcelain | Tee-Object -FilePath $log -Append
    exit 2
  }
  "OK $($s.name) -> $(git rev-parse --short HEAD)" | Tee-Object -FilePath $log -Append
}
"MERGE DONE $(git rev-parse --short HEAD)" | Tee-Object -FilePath $log -Append
git log --oneline 4c6a545..HEAD | Tee-Object -FilePath $log -Append
