param(
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(Mandatory=$true)][string]$Backend,
    [Parameter(Mandatory=$true)][ValidatePattern('^[0-9a-f]{40}
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA 'MacAnaliz\v671'
$folder = Join-Path $root 'odds-v741'
$secret = Join-Path $folder 'auto-token.dpapi'
if ($env:RENDER -eq 'true' -or -not (Test-Path (Join-Path $root 'state.json') -PathType Leaf)) { throw 'LOCAL_WORKER_REQUIRED' }
if (-not (Test-Path $Python -PathType Leaf) -or -not (Test-Path (Join-Path $Backend 'app\jobs\v741_odds_daily.py') -PathType Leaf)) { throw 'PINNED_CHECKOUT_REQUIRED' }
$actual = (& git -C $Backend rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $actual -ne $Commit) { throw 'CHECKOUT_PIN_CHANGED' }
$changes = & git -C $Backend status --porcelain --untracked-files=no
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'TRACKED_CHANGES_PRESENT' }
Push-Location $Backend
try {
    if ($DryRun) {
        & $Python -m app.jobs.v741_odds_daily --worker-root $root --max-events 5
        if ($LASTEXITCODE -ne 0) { throw 'ODDS_DRY_RUN_FAILED' }
        return
    }
    if (-not (Test-Path $secret -PathType Leaf)) { throw 'LOCAL_TOKEN_NOT_CONFIGURED' }
    $secure = Get-Content -LiteralPath $secret -Raw | ConvertTo-SecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $env:MA_ANALIZ_V742_LOCAL_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
        $env:MA_ANALIZ_V742_AUTOMATIC_LOCAL = '1'
        $result = & $Python -m app.jobs.v741_odds_daily --worker-root $root --max-events 5 --automatic-local
        $code = $LASTEXITCODE
        # Keep only the latest status, not an unbounded log or credentials.
        $temp = Join-Path $folder 'auto-status.partial'
        $result | Set-Content -LiteralPath $temp -Encoding UTF8
        Move-Item -LiteralPath $temp -Destination (Join-Path $folder 'auto-status.json') -Force
        $result
        if ($code -ne 0) { throw 'ODDS_TICK_STOPPED' }
    } finally {
        Remove-Item Env:MA_ANALIZ_V742_LOCAL_TOKEN -ErrorAction SilentlyContinue
        Remove-Item Env:MA_ANALIZ_V742_AUTOMATIC_LOCAL -ErrorAction SilentlyContinue
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
        $secure.Dispose()
    }
} finally { Pop-Location }
)][string]$Commit,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA 'MacAnaliz\v671'
$folder = Join-Path $root 'odds-v741'
$secret = Join-Path $folder 'auto-token.dpapi'
if ($env:RENDER -eq 'true' -or -not (Test-Path (Join-Path $root 'state.json') -PathType Leaf)) { throw 'LOCAL_WORKER_REQUIRED' }
if (-not (Test-Path $Python -PathType Leaf) -or -not (Test-Path (Join-Path $Backend 'app\jobs\v741_odds_daily.py') -PathType Leaf)) { throw 'PINNED_CHECKOUT_REQUIRED' }
Push-Location $Backend
try {
    if ($DryRun) {
        & $Python -m app.jobs.v741_odds_daily --worker-root $root --max-events 5
        if ($LASTEXITCODE -ne 0) { throw 'ODDS_DRY_RUN_FAILED' }
        return
    }
    if (-not (Test-Path $secret -PathType Leaf)) { throw 'LOCAL_TOKEN_NOT_CONFIGURED' }
    $secure = Get-Content -LiteralPath $secret -Raw | ConvertTo-SecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try {
        $env:MA_ANALIZ_V742_LOCAL_TOKEN = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr)
        $env:MA_ANALIZ_V742_AUTOMATIC_LOCAL = '1'
        $result = & $Python -m app.jobs.v741_odds_daily --worker-root $root --max-events 5 --automatic-local
        $code = $LASTEXITCODE
        # Keep only the latest status, not an unbounded log or credentials.
        $temp = Join-Path $folder 'auto-status.partial'
        $result | Set-Content -LiteralPath $temp -Encoding UTF8
        Move-Item -LiteralPath $temp -Destination (Join-Path $folder 'auto-status.json') -Force
        $result
        if ($code -ne 0) { throw 'ODDS_TICK_STOPPED' }
    } finally {
        Remove-Item Env:MA_ANALIZ_V742_LOCAL_TOKEN -ErrorAction SilentlyContinue
        Remove-Item Env:MA_ANALIZ_V742_AUTOMATIC_LOCAL -ErrorAction SilentlyContinue
        [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr)
        $secure.Dispose()
    }
} finally { Pop-Location }
