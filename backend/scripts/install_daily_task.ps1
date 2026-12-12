[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$EnvFile,
    [Parameter(Mandatory)][string]$StateDirectory,
    [string]$PythonWindowless = (Get-Command pythonw.exe).Source
)
$ErrorActionPreference = 'Stop'
$name = 'MacAnaliz-Local-Daily'
$backend = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$envPath = (Resolve-Path -LiteralPath $EnvFile).Path
$state = (Resolve-Path -LiteralPath $StateDirectory).Path
$pythonPath = (Resolve-Path -LiteralPath $PythonWindowless).Path
$user = [System.Security.Principal.WindowsIdentity]::GetCurrent().Name
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
    throw 'Task already exists. No settings changed.'
}
$now = Get-Date
$start = $now.Date.AddMinutes(5 * ([Math]::Floor($now.TimeOfDay.TotalMinutes / 5) + 1))
$repeat = New-ScheduledTaskTrigger -Once -At $start -RepetitionInterval (New-TimeSpan -Minutes 5)
$login = New-ScheduledTaskTrigger -AtLogOn -User $user
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 15)
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$action = New-ScheduledTaskAction -Execute $pythonPath -Argument ('-X utf8 local_tick.py "{0}" "{1}"' -f $state, $envPath) -WorkingDirectory $backend
Register-ScheduledTask -TaskName $name -Action $action -Trigger @($repeat,$login) -Principal $principal -Settings $settings -Description 'MacAnaliz: local 5-minute check, R2 read only.'
