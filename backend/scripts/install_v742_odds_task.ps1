param(
    [Parameter(Mandatory=$true)][string]$Python,
    [Parameter(Mandatory=$true)][string]$Backend,
    [switch]$Register
)
$ErrorActionPreference = 'Stop'
$root = Join-Path $env:LOCALAPPDATA 'MacAnaliz\v671'
$folder = Join-Path $root 'odds-v741'
$secret = Join-Path $folder 'auto-token.dpapi'
$name = 'MacAnaliz-Local-Odds-V742'
$runner = Join-Path $PSScriptRoot 'run_v742_odds.ps1'
$Python = (Resolve-Path -LiteralPath $Python).Path
$Backend = (Resolve-Path -LiteralPath $Backend).Path
$commit = (& git -C $Backend rev-parse HEAD).Trim()
if ($LASTEXITCODE -ne 0 -or $commit -notmatch '^[0-9a-f]{40}
if ($env:RENDER -eq 'true' -or -not (Test-Path (Join-Path $root 'state.json') -PathType Leaf)) { throw 'LOCAL_WORKER_REQUIRED' }
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { throw 'TASK_ALREADY_EXISTS_NO_OVERWRITE' }
if (-not $Register) {
    Write-Output "DRY_RUN: $name; 5-minute check; same worker.lock/quota.json; no registration"
    & $runner -Python $Python -Backend $Backend -Commit $commit -DryRun
    return
}
if ((Read-Host 'Confirm free account, no parallel backfill; type REGISTER LOCAL ODDS') -ne 'REGISTER LOCAL ODDS') { throw 'NOT_APPROVED' }
if (Test-Path $secret) { throw 'SECRET_EXISTS_NO_OVERWRITE' }
New-Item -ItemType Directory -Path $folder -Force | Out-Null
$token = Read-Host 'New or verified Bzzoiro token (hidden)' -AsSecureString
try { $token | ConvertFrom-SecureString | Set-Content -LiteralPath $secret -Encoding ASCII -NoNewline }
finally { $token.Dispose() }
# No elevated access, no stored Windows password, no modification of existing daily task.
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$args = '-NoProfile -NonInteractive -File "'+$runner+'" -Python "'+$Python+'" -Backend "'+$Backend+'" -Commit '+$commit
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $args
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 4)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings | Out-Null
Write-Output "REGISTERED $name; interactive user only; no R2 writes; existing task unchanged"
) { throw 'CHECKOUT_PIN_REQUIRED' }
$changes = & git -C $Backend status --porcelain --untracked-files=no
if ($LASTEXITCODE -ne 0 -or $changes) { throw 'TRACKED_CHANGES_PRESENT' }
if ($env:RENDER -eq 'true' -or -not (Test-Path (Join-Path $root 'state.json') -PathType Leaf)) { throw 'LOCAL_WORKER_REQUIRED' }
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { throw 'TASK_ALREADY_EXISTS_NO_OVERWRITE' }
if (-not $Register) {
    Write-Output "DRY_RUN: $name; 5-minute check; same worker.lock/quota.json; no registration"
    & $runner -Python $Python -Backend $Backend -DryRun
    return
}
if ((Read-Host 'Confirm free account, no parallel backfill; type REGISTER LOCAL ODDS') -ne 'REGISTER LOCAL ODDS') { throw 'NOT_APPROVED' }
if (Test-Path $secret) { throw 'SECRET_EXISTS_NO_OVERWRITE' }
New-Item -ItemType Directory -Path $folder -Force | Out-Null
$token = Read-Host 'New or verified Bzzoiro token (hidden)' -AsSecureString
try { $token | ConvertFrom-SecureString | Set-Content -LiteralPath $secret -Encoding ASCII -NoNewline }
finally { $token.Dispose() }
# No elevated access, no stored Windows password, no modification of existing daily task.
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$args = '-NoProfile -NonInteractive -File "'+$runner+'" -Python "'+$Python+'" -Backend "'+$Backend+'"'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument $args
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 4)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings | Out-Null
Write-Output "REGISTERED $name; interactive user only; no R2 writes; existing task unchanged"
