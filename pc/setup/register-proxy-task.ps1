# Runs proxyjob.ps1 (one folder up) every minute as the current user.
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\..\config.ps1"
$config = Read-Config
$job = (Resolve-Path "$PSScriptRoot\..\proxyjob.ps1").Path
$a = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -NonInteractive -ExecutionPolicy Bypass -File `"$job`""
$t = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
$p = New-ScheduledTaskPrincipal -UserId ([Security.Principal.WindowsIdentity]::GetCurrent().Name) -LogonType S4U -RunLevel Highest
$s = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Hours 6) -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName "ResolveProxyJob" -Action $a -Trigger $t -Principal $p -Settings $s -Force | Out-Null
Start-ScheduledTask ResolveProxyJob
Start-Sleep 20
(Get-ScheduledTask ResolveProxyJob).State
Get-Content "$($config.stateFolder)\proxyjob.log" -EA 0 | select -Last 3
