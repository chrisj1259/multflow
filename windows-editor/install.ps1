# Install or update multflow on a Windows editing computer (experimental), for the signed-in person.
# Run it in a normal PowerShell window, not as administrator. Settings: %LOCALAPPDATA%\multflow\config.json
$ErrorActionPreference = "Stop"
$task = "multflow sync"
$repo = Split-Path $PSScriptRoot
$dir = Join-Path $env:LOCALAPPDATA "multflow"
$config = Join-Path $dir "config.json"
function Stop-Install($why) { Write-Host $why; exit 1 }

# Links and the share login must be tested as the person: an administrator may do what they cannot.
if ((whoami /groups) -match "S-1-16-12288") {
  Stop-Install "This window runs as administrator. Open a normal PowerShell window and run this again. Nothing was changed."
}

# 1. A real Python (a Store one can redirect %LOCALAPPDATA%) and ssh.
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch {}   # a user name with accents
$python = $null
foreach ($try in @{ exe = "python"; flags = @() }, @{ exe = "py"; flags = @("-3") }) {
  $flags = $try.flags
  try { $found = & $try.exe @flags -X utf8 -c "import sys; print(sys.executable if sys.version_info >= (3, 9) else '')" }
  catch { continue }
  if ($LASTEXITCODE -or -not $found -or $found -like "*\WindowsApps\*") { continue }
  if (Test-Path -LiteralPath (Join-Path (Split-Path $found) "pythonw.exe")) { $python = $found; break }
}
if (-not $python) {
  Stop-Install "No Python 3.9 or newer found. Install it from python.org or with winget, not the Microsoft Store."
}
$pythonw = Join-Path (Split-Path $python) "pythonw.exe"
if (-not (Get-Command ssh -ErrorAction SilentlyContinue)) {
  Stop-Install "ssh was not found. Add 'OpenSSH Client' in Settings (Optional features)."
}

# 2. Settings. The new script checks them, so both agree on what is valid.
if (-not (Test-Path -LiteralPath $config)) {
  New-Item -ItemType Directory -Force $dir | Out-Null
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot "config.example.json") -Destination $config
  Stop-Install ("Created $config`nFill in host, login, address, root, share, user and mappings " +
    "(see docs\setup-windows-editor.md), then run this again.")
}
& $python -I -X utf8 (Join-Path $repo "mac\resolve-proxy-sync.py") --active | Out-Null
if ($LASTEXITCODE) { Stop-Install "Fix $config, then run this again. Nothing was changed." }
$c = Get-Content -LiteralPath $config -Raw -Encoding UTF8 | ConvertFrom-Json

# 3. The ssh login, then one real link to the share: Developer Mode, the saved login and the folder in one step.
$target = if ($c.login) { "$($c.login)@$($c.host)" } else { $c.host }
ssh -n -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=10 -o ServerAliveInterval=5 `
  -o ServerAliveCountMax=2 $target exit
if ($LASTEXITCODE) {
  Stop-Install ("ssh could not sign in to $target without asking. Run 'ssh $target' once, check the fingerprint, " +
    "and make sure your key is on the storage computer. Nothing was changed.")
}
$manifest = "\\$($c.address)\$($c.share)\.manifest.tsv"
$probe = @'
import os, sys, tempfile
target, folder = sys.argv[1], tempfile.mkdtemp()
link = os.path.join(folder, 'link')
def code(e): return getattr(e, 'winerror', None) or e.errno
try:
    try: os.symlink(target, link)
    except OSError as e: print('link', code(e)); sys.exit()
    try:
        with open(link, 'rb') as f: f.read(1)
    except OSError as failed:
        try: os.stat(target); print('follow', code(failed))
        except OSError as e: print('share', code(e))
    else: print('ok')
finally:
    if os.path.lexists(link): os.remove(link)
    os.rmdir(folder)
'@
$result = "$(& $python -I -X utf8 -c $probe $manifest)"
if ($result -ne "ok") {
  $login = "cmdkey /add:$($c.address) /user:$($c.user) /pass"
  $why = switch -regex ($result) {
    "^link 1314$" { "Windows did not allow a link. Turn on Developer Mode (search Settings for 'Developer Mode')." }
    "^follow |^link 1463$" { "The link was made but Windows will not follow it. Check that " +
      "'fsutil behavior query SymlinkEvaluation' shows local to remote links as enabled." }
    "^share (2|3)$" { "$manifest is missing. Start the job on the storage computer first, and check the share name." }
    "^share (5|86|1326)$" { "The share login is missing or wrong. Run: $login (it asks for the password)." }
    "^share 1219$" { "Windows is already signed in to $($c.address) as someone else. Disconnect that, then run: $login" }
    "^share (53|67)$" { "$manifest cannot be reached. Check the address and the share name." }
    default { "The link to $manifest failed ($result). If it is the share login, run: $login" }
  }
  Stop-Install "$why Nothing was changed."
}

# 4. Only a warning: short paths work without it.
$long = Get-ItemProperty "HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem" -ErrorAction SilentlyContinue
if ($long.LongPathsEnabled -ne 1) {
  Write-Warning "Long paths are off: files with paths over 260 characters are skipped. See docs\setup-windows-editor.md."
}

# 5. Hold the tray guard throughout the update. Never interrupt its project actions.
$mutexName = "Global\multflow-tray-" + [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$created = $false
$trayGuard = New-Object System.Threading.Mutex($true, $mutexName, [ref]$created)
if (-not $created) {
  $trayGuard.Dispose()
  Stop-Install "The multflow tray is running. Wait for its project operation to finish, choose Quit, then run the installer again. Nothing was changed."
}

# Replace the scripts, shortcuts and task.
$old = Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue
$stage = Join-Path $dir ([IO.Path]::GetRandomFileName())
New-Item -ItemType Directory -Path $stage | Out-Null
$script = Join-Path $dir "resolve-proxy-sync.py"
$changed = @()
$shortcutTemps = @()
$registered = $false
$stopped = $false
try {
  Copy-Item -LiteralPath (Join-Path $repo "mac\resolve-proxy-sync.py") -Destination $stage
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot "tray.ps1") -Destination $stage
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot "tray-launch.py") -Destination $stage
  Copy-Item -LiteralPath (Join-Path $PSScriptRoot "multflow.ico") -Destination $stage
  # Both shortcuts launch the same installed runner without opening a console.
  $shell = New-Object -ComObject WScript.Shell
  $shortcut = $shell.CreateShortcut((Join-Path $stage "multflow.lnk"))
  $shortcut.TargetPath = $pythonw
  $shortcut.Arguments = '"' + (Join-Path $dir "tray-launch.py") + '" "' + $python + '"'
  $shortcut.WorkingDirectory = $dir
  $shortcut.Description = "multflow tray"
  $shortcut.IconLocation = (Join-Path $dir "multflow.ico") + ",0"
  $shortcut.Save()
  Copy-Item -LiteralPath (Join-Path $stage "multflow.lnk") -Destination (Join-Path $stage "multflow-startup.lnk")
  # Keep both paths out of cmd's code page. Windows PowerShell needs the UTF-8 BOM.
  [IO.File]::WriteAllText((Join-Path $stage "multflow.ps1"),
    ("& '" + $python.Replace("'", "''") + "' -I -X utf8 (Join-Path `$PSScriptRoot 'resolve-proxy-sync.py') @args`r`nexit `$LASTEXITCODE"),
    [Text.Encoding]::UTF8)
  Set-Content -LiteralPath (Join-Path $stage "multflow.cmd") -Encoding Ascii -Value @(
    "@echo off", 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0multflow.ps1" %*')
  if ($old) { $xml = Export-ScheduledTask -TaskName $task }
  if ($old.State -eq "Running") {
    Stop-ScheduledTask -TaskName $task
    for ($i = 0; (Get-ScheduledTask -TaskName $task).State -eq "Running"; $i++) {
      if ($i -ge 30) { throw "The running '$task' task did not stop. Try again shortly." }
      Start-Sleep -Seconds 1
    }
    $stopped = $true
  }
  $files = @(
    @{ Name = "resolve-proxy-sync.py"; Path = (Join-Path $dir "resolve-proxy-sync.py") },
    @{ Name = "multflow.ps1"; Path = (Join-Path $dir "multflow.ps1") },
    @{ Name = "multflow.cmd"; Path = (Join-Path $dir "multflow.cmd") },
    @{ Name = "tray.ps1"; Path = (Join-Path $dir "tray.ps1") },
    @{ Name = "tray-launch.py"; Path = (Join-Path $dir "tray-launch.py") },
    @{ Name = "multflow.ico"; Path = (Join-Path $dir "multflow.ico") },
    @{ Name = "multflow.lnk"; Path = (Join-Path ([Environment]::GetFolderPath("Programs")) "multflow.lnk") },
    @{ Name = "multflow-startup.lnk"; Path = (Join-Path ([Environment]::GetFolderPath("Startup")) "multflow.lnk") }
  )
  foreach ($file in $files) {
    $name = $file.Name
    $path = $file.Path
    $new = Join-Path $stage $name
    $backup = Join-Path $stage "$name.old"
    if ($name -like "*.lnk") {
      # Redirected Start menu folders may be on another volume. Replace and
      # restore each shortcut using files next to its destination.
      $tempBase = Join-Path (Split-Path $path) (".multflow-" + [Guid]::NewGuid().ToString("N"))
      $new = "$tempBase.new"
      $backup = "$tempBase.old"
      $shortcutTemps += $new, $backup
      [IO.File]::Copy((Join-Path $stage $name), $new, $false)
    }
    if (Test-Path -LiteralPath $path) {
      [IO.File]::Replace($new, $path, $backup)
    } else { [IO.File]::Move($new, $path) }
    $changed += @{ Path = $path; Backup = $backup }
  }
  # interactive, not S4U: only a signed-in session has the share login
  $me = [Security.Principal.WindowsIdentity]::GetCurrent().Name
  Register-ScheduledTask -TaskName $task -Force `
    -Action (New-ScheduledTaskAction -Execute $pythonw -Argument "-I -X utf8 `"$script`"") `
    -Trigger @((New-ScheduledTaskTrigger -AtLogOn -User $me),
      (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 2))) `
    -Principal (New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited) `
    -Settings (New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) `
      -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries) | Out-Null
  $registered = $true
  Start-ScheduledTask -TaskName $task
} catch {
  $why = $_
  try {
    foreach ($file in $changed) {
      $backup = $file.Backup
      $path = $file.Path
      if (Test-Path -LiteralPath $backup) { [IO.File]::Replace($backup, $path, [NullString]::Value) }
      elseif (Test-Path -LiteralPath $path) { Remove-Item -LiteralPath $path -Force }
    }
    if ($registered) {
      if ($old) { Register-ScheduledTask -TaskName $task -Xml $xml -Force | Out-Null }
      else { Unregister-ScheduledTask -TaskName $task -Confirm:$false }
    }
    if ($stopped) { Start-ScheduledTask -TaskName $task }
  } catch {
    Stop-Install "Installing failed: $why. Restore failed: $_. Backups kept in $stage and beside the Start menu shortcuts (as .multflow-*.old)."
  }
  foreach ($temp in $shortcutTemps) { Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue }
  Remove-Item -LiteralPath $stage -Recurse -Force
  Stop-Install "Installing failed: $why"
}
foreach ($temp in $shortcutTemps) { Remove-Item -LiteralPath $temp -Force -ErrorAction SilentlyContinue }
Remove-Item -LiteralPath $stage -Recurse -Force
$trayGuard.ReleaseMutex()
$trayGuard.Dispose()
try {
  Start-Process -FilePath $pythonw -ArgumentList ('"' + (Join-Path $dir "tray-launch.py") + '" "' + $python + '"') | Out-Null
} catch {
  Write-Warning "Installed, but could not start the tray. Open multflow from the Start menu. $_"
}

# 6. What is left to do by hand.
Write-Host "`nInstalled. In Resolve, Preferences > System > Media Storage, set Mapped Mount on both computers:"
foreach ($row in $c.mappings.PSObject.Properties) {
  $local = ($row.Name -replace "^~", $env:USERPROFILE).Replace("/", "\")
  Write-Host "  This PC:           Location $local   Mapped Mount $($row.Value)"
  Write-Host "  Storage computer:  Location $($row.Value)   Mapped Mount $local"
}
Write-Host "`nOpen multflow from the notification area (check the hidden icons arrow)."
Write-Host "Status: & `"$dir\multflow.cmd`" --status"
