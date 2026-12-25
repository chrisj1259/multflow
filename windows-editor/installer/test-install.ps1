# End-to-end test of the Windows installer and self-update. Exit code 0 only if every check passed.
#
# How to run: put this file, test-gh.cs compiled as gh.exe (in-box csc.exe) and these in one folder:
#   old.exe                              an older multflow-setup.exe
#   feed\good.exe                        a newer multflow-setup.exe
#   feed\multflow-windows-update.json    its signed manifest
#   feed\releases.json                   GitHub's release list naming that version
# Then run it on the desktop as a normal user (a scheduled task, Interactive and Limited):
#   powershell -NoProfile -ExecutionPolicy Bypass -File test-install.ps1
# Results: result.txt, and one log per phase in logs\. The updater must not reach GitHub anonymously
# (private repository), so that it falls back to the stand-in gh.exe on PATH.
#
# What it touches, in the REAL profile: installs, updates and uninstalls multflow (program folder,
# shortcuts, task "multflow sync"); writes multflow's logs in %LOCALAPPDATA%\multflow (update.log is
# put back afterwards); and, only while the app is closed and the task disabled, seeds config.json,
# pins.txt, originals\test.mov and ResolveLocal\projects\video\multflow-test\clip.mov, then removes
# exactly those. It stops without touching anything if multflow is installed, running or configured,
# or ResolveLocal exists.
$ErrorActionPreference = 'Stop'
$w = $PSScriptRoot; $log = "$w\result.txt"; $logs = "$w\logs"; $feed = "$w\feed"
$app = "$env:LOCALAPPDATA\Programs\multflow"; $state = "$env:LOCALAPPDATA\multflow"; $exe = "$app\multflow.exe"
$farm = "$env:USERPROFILE\ResolveLocal"
$startup = [Environment]::GetFolderPath('Startup') + '\multflow.lnk'; $menu = [Environment]::GetFolderPath('Programs') + '\multflow.lnk'
$quiet = '/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART'
Set-Content $log "start $(Get-Date -f T)"
# retried: something watching result.txt must not end the run
function Say($t) { for ($i = 0; ; $i++) { try { [IO.File]::AppendAllText($log, "$t`r`n"); return } catch { if ($i -ge 50) { throw }; Start-Sleep -Milliseconds 100 } } }
# a failed check ends the run; cleanup still happens
function Check($name, $ok) { if ($ok) { Say "ok    $name" } else { throw "check failed: $name" } }
function Wait($seconds, [scriptblock]$until) { for ($i = 0; $i -lt $seconds * 5; $i++) { if (& $until) { return $true }; Start-Sleep -Milliseconds 200 }; $false }
function Ver($file) { if ((Get-Item $file).VersionInfo.FileVersion -match '\d+\.\d+\.\d+') { $Matches[0] } }
function Running { @(Get-Process multflow -EA SilentlyContinue | ? { $_.Path -eq $exe }) }
function Run($file, $arguments) { $p = Start-Process $file $arguments -PassThru; $null = $p.Handle; if (-not $p.WaitForExit(120000)) { return 'timeout' }; $p.ExitCode }
function Quit { Check 'quit ends the app (exit 0)' ((Run $exe '--quit') -eq 0 -and (Running).Count -eq 0) }

Add-Type @'
using System; using System.Collections.Generic; using System.Runtime.InteropServices;
public static class Win {
    delegate bool Each(IntPtr w, IntPtr p);
    [DllImport("user32.dll")] static extern bool EnumWindows(Each e, IntPtr p);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr w);
    [DllImport("user32.dll")] static extern int GetWindowThreadProcessId(IntPtr w, out int id);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr w, int m, IntPtr a, IntPtr b);
    public static IntPtr[] Visible(int process) {
        var found = new List<IntPtr>();
        EnumWindows((w, p) => { int id; GetWindowThreadProcessId(w, out id); if (id == process && IsWindowVisible(w)) found.Add(w); return true; }, IntPtr.Zero);
        return found.ToArray();
    }
}
'@
function Windows { foreach ($p in Running) { [Win]::Visible($p.Id) } }
# Without a config the app opens Settings, which would hold an update back.
function CloseWindows {
    Check 'the app opens its Settings window without a config' (Wait 20 { @(Windows).Count -gt 0 })
    foreach ($h in @(Windows)) { [void][Win]::PostMessage($h, 0x10, [IntPtr]::Zero, [IntPtr]::Zero) }
    Check 'that window closes' (Wait 10 { @(Windows).Count -eq 0 })
}

# app.log lines written since the phase began, also kept as logs\<phase>.log
$appLog = "$state\app.log"; $script:seen = 0; $script:phase = ''
function Lines { if (Test-Path $appLog) { @(Get-Content $appLog) } else { @() } }
function Fresh { @(Lines | Select-Object -Skip $script:seen) }
function EndPhase { if ($script:phase) { Fresh | Set-Content "$logs\$($script:phase).log" } }
function Phase($name) { EndPhase; $script:phase = $name; $script:seen = (Lines).Count; Say "-- $name" }
function Setups { @(Get-Event -SourceIdentifier setup -EA SilentlyContinue) }
function GhCalls { if (Test-Path "$feed\log.txt") { @(Get-Content "$feed\log.txt") } else { @() } }

function CheckShortcuts {
    $shell = New-Object -ComObject WScript.Shell
    $s = $shell.CreateShortcut($startup); $m = $shell.CreateShortcut($menu)
    Check "Startup shortcut: multflow.exe --background (got '$($s.Arguments)')" ((Test-Path $startup) -and $s.TargetPath -eq $exe -and $s.Arguments -eq '--background')
    Check 'Start menu shortcut: multflow.exe, no arguments' ((Test-Path $menu) -and $m.TargetPath -eq $exe -and $m.Arguments -eq '')
}
function CheckTask($since) {
    $t = Get-ScheduledTask 'multflow sync' -EA SilentlyContinue
    Check 'task multflow sync exists' ($null -ne $t)
    Check 'task action is the bundled pythonw and sync script' (@($t.Actions).Count -eq 1 -and $t.Actions[0].Execute -eq "$app\python\pythonw.exe" -and $t.Actions[0].Arguments -eq "-I -X utf8 `"$app\resolve-proxy-sync.py`"")
    Check 'task is enabled, limited, interactive' ($t.Settings.Enabled -and "$($t.State)" -ne 'Disabled' -and "$($t.Principal.RunLevel)" -eq 'Limited' -and "$($t.Principal.LogonType)" -eq 'Interactive')
    $fresh = Wait 30 { $i = Get-ScheduledTaskInfo 'multflow sync'; $i.LastRunTime -ge $since.AddSeconds(-2) -and $i.LastTaskResult -eq 0 }
    $i = Get-ScheduledTaskInfo 'multflow sync'
    Check "task ran in this phase with result 0 (last run $($i.LastRunTime.ToString('T')), result $($i.LastTaskResult))" $fresh
}

$seeds = [ordered]@{
    "$state\config.json"                             = '{"seed":"multflow-test"}'  # not a usable config: the sync could do nothing with it
    "$state\pins.txt"                                = "projects/video/multflow-test`n"
    "$state\originals\test.mov"                      = 'multflow-test original 0123456789'
    "$farm\projects\video\multflow-test\clip.mov"    = 'multflow-test clip 9876543210'
}

$busy = [Threading.Mutex]$null
$present = @(
    if (Test-Path $app) { 'program folder' }
    if (Get-ScheduledTask 'multflow sync' -EA SilentlyContinue) { 'sync task' }
    if (Test-Path $farm) { 'ResolveLocal' }
    foreach ($f in @($seeds.Keys) -like "$state\*") { if (Test-Path $f) { Split-Path $f -Leaf } }
    if ([Threading.Mutex]::TryOpenExisting('Local\multflow-app', [ref]$busy)) { 'a running multflow' }
)
if ($present) { Say "STOP  already present: $($present -join ', ')"; Say 'RESULT FAIL'; Say 'done'; exit 1 }

$failed = $true; $mine = $false; $seeded = @(); $madeDirs = @(); $oldPath = $env:PATH
try {
    New-Item -ItemType Directory -Force $logs | Out-Null
    Get-ChildItem $logs -File | Remove-Item
    if (Test-Path "$state\update.log") { Copy-Item "$state\update.log" "$logs\previous-update.log" }
    Check 'runs unelevated' (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(544))
    $old = Ver "$w\old.exe"
    $envelope = Get-Content "$feed\multflow-windows-update.json" -Raw | ConvertFrom-Json
    $new = ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($envelope.manifest)) | ConvertFrom-Json).version
    Check "two versions to test ($old, $new)" ($old -and $new -and $old -ne $new)
    Set-Content "$feed\expected-tag.txt" "windows-v$new"
    if (Test-Path "$feed\log.txt") { Remove-Item "$feed\log.txt" }
    Register-CimIndicationEvent -SourceIdentifier setup -Query "SELECT * FROM __InstanceCreationEvent WITHIN 0.2 WHERE TargetInstance ISA 'Win32_Process' AND TargetInstance.Name LIKE 'multflow-setup%'"

    Phase '1-install'
    $since = Get-Date; $mine = $true
    Check 'installer exit code 0' ((Run "$w\old.exe" ($quiet + "`"/LOG=$logs\1-setup.log`"")) -eq 0)
    Check "installed version is $old" ((Ver $exe) -eq $old)
    CheckShortcuts
    CheckTask $since
    Check 'app runs after a silent install' (Wait 15 { (Running).Count -eq 1 })
    Check 'connection answers without a config' ((& "$app\python\python.exe" -I -X utf8 "$app\card-import.py" --connection | ConvertFrom-Json).configured -eq $false)
    & "$app\multflow.cmd" --selftest | Out-Null; Check 'multflow.cmd runs' ($LASTEXITCODE -eq 0)
    Quit

    $env:PATH = "$w;$env:PATH"
    Phase '2-tampered'
    Copy-Item "$feed\good.exe" "$feed\multflow-setup.exe" -Force
    $f = [IO.File]::OpenWrite("$feed\multflow-setup.exe"); [void]$f.Seek(0, 'End'); $f.WriteByte(1); $f.Close()
    $setupLog = (Get-Item "$state\update.log" -EA SilentlyContinue).LastWriteTimeUtc
    Get-Event -SourceIdentifier setup -EA SilentlyContinue | Remove-Event
    Start-Process $exe '--background'
    CloseWindows
    [void](Wait 100 { Fresh | Select-String 'update: ' -Quiet })
    Check 'the app logged that the update could not be verified' ([bool](Fresh | Select-String 'update: System\.IO\.InvalidDataException: The update could not be verified'))
    Check 'it did download the setup file first' ([bool](GhCalls | Select-String "^release download windows-v$new .*--pattern multflow-setup\.exe"))
    Start-Sleep 5
    Check 'no setup process started' ((Setups).Count -eq 0)
    Check 'no setup log was written' ((Get-Item "$state\update.log" -EA SilentlyContinue).LastWriteTimeUtc -eq $setupLog)
    Check 'still the old version, still running' ((Ver $exe) -eq $old -and (Running).Count -eq 1)
    Check 'the refused download is gone' (-not (Get-ChildItem "$state\updates" -Recurse -File -EA SilentlyContinue))
    Quit

    Phase '3-update'
    Copy-Item "$feed\good.exe" "$feed\multflow-setup.exe" -Force
    Get-Event -SourceIdentifier setup -EA SilentlyContinue | Remove-Event
    $since = Get-Date
    Start-Process $exe '--background'
    CloseWindows
    $first = (Running)[0].Id
    Check "updated itself to $new" (Wait 150 { (Test-Path $exe) -and (Ver $exe) -eq $new })
    Check 'a setup process was seen starting (so the watcher works)' ((Setups).Count -gt 0)
    Check 'every setup process has ended' (Wait 60 { -not (Get-Process multflow-setup* -EA SilentlyContinue) })
    $setup = Get-Content "$state\update.log" -Raw
    Copy-Item "$state\update.log" "$logs\3-setup.log"
    Check 'setup log: installation succeeded and closed' ($setup -match 'Installation process succeeded' -and $setup -match 'Log closed' -and $setup -notmatch 'The background sync could not be set up|\bTask: ')
    Check 'a new app process replaced the old one' (Wait 30 { $r = Running; $r.Count -eq 1 -and $r[0].Id -ne $first })
    CheckShortcuts
    CheckTask $since
    Check 'the stand-in gh refused no call' (-not (GhCalls | Select-String '^REFUSED'))

    Phase '4-second-start'
    CloseWindows
    $first = (Running)[0].Id
    Start-Process $menu
    Check 'a second start shows a window of the first app' (Wait 10 { @([Win]::Visible($first)).Count -gt 0 })
    Start-Sleep 2
    Check 'and only the first app keeps running' ((Running).Count -eq 1 -and (Running)[0].Id -eq $first)

    Phase '5-uninstall'
    Quit
    Disable-ScheduledTask 'multflow sync' | Out-Null
    Stop-ScheduledTask 'multflow sync'
    Check 'no config and no ResolveLocal before seeding' (-not (Test-Path "$state\config.json") -and -not (Test-Path $farm))
    foreach ($file in $seeds.Keys) {
        $dir = Split-Path $file
        $missing = @(); while (-not (Test-Path $dir)) { $missing += $dir; $dir = Split-Path $dir }
        [array]::Reverse($missing)
        foreach ($d in $missing) { [void][IO.Directory]::CreateDirectory($d); $madeDirs += $d }
        [IO.File]::WriteAllText($file, $seeds[$file]); $seeded += $file
    }
    Check 'uninstaller exit code 0' ((Run "$app\unins000.exe" ($quiet + "`"/LOG=$logs\5-uninstall.log`"")) -eq 0)
    Check 'program folder is gone' (Wait 30 { -not (Test-Path $app) })
    Check 'shortcuts and task are gone' (-not (Test-Path $startup) -and -not (Test-Path $menu) -and -not (Get-ScheduledTask 'multflow sync' -EA SilentlyContinue))
    foreach ($file in $seeds.Keys) {
        $same = (Test-Path $file) -and [Convert]::ToBase64String([IO.File]::ReadAllBytes($file)) -eq [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($seeds[$file]))
        Check "uninstall kept $(Split-Path $file -Leaf) byte for byte" $same
    }
    $failed = $false
} catch {
    Say "FAIL  $_"
} finally {
    $ErrorActionPreference = 'Continue'
    EndPhase
    Unregister-Event -SourceIdentifier setup -EA SilentlyContinue
    $env:PATH = $oldPath
    if ($mine) {
        if (Test-Path $exe) { [void](Run $exe '--quit') }
        if (Test-Path "$app\unins000.exe") { Say "cleanup: uninstall exit $(Run "$app\unins000.exe" $quiet)" }
    }
    # exactly what was seeded, and only the folders made for it, if empty
    foreach ($file in $seeded) { if (Test-Path $file) { [IO.File]::Delete($file) } }
    [array]::Reverse($madeDirs)
    foreach ($d in $madeDirs) { try { [IO.Directory]::Delete($d) } catch { Say "cleanup: kept $d (not empty)" } }
    if (Test-Path "$logs\previous-update.log") { Copy-Item "$logs\previous-update.log" "$state\update.log" -Force }
    Say $(if ($failed) { 'RESULT FAIL' } else { 'RESULT PASS' })
    Say 'done'
}
exit [int]$failed
