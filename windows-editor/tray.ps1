# Native tray companion for the Windows editor. Requires Windows PowerShell 5.1.
param([Parameter(Mandatory=$true)][string]$PythonPath)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
$created = $false
$mutexName = 'Global\multflow-tray-' + [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$mutex = New-Object System.Threading.Mutex($true, $mutexName, [ref]$created)
if (-not $created) { $mutex.Dispose(); exit 0 }
$script:worker = $null
$script:overview = $null
$script:nextPoll = [DateTime]::MinValue
$script:closing = $false
$script:confirming = $false
$sync = Join-Path $PSScriptRoot 'resolve-proxy-sync.py'
$config = Join-Path $PSScriptRoot 'config.json'
$log = Join-Path $PSScriptRoot 'resolve-proxy-sync.log'

# Quote one argument according to the Microsoft C runtime parsing rules used by Python.
function Quote-Arg([string]$s) {
    if ($s.Length -gt 0 -and $s -notmatch '[\s"]') { return $s }
    $b = New-Object System.Text.StringBuilder
    [void]$b.Append('"'); $slashes = 0
    foreach ($ch in $s.ToCharArray()) {
        if ($ch -eq '\') { $slashes++; continue }
        if ($ch -eq '"') { [void]$b.Append(('\' * (2 * $slashes + 1))); [void]$b.Append('"') }
        else { if ($slashes) { [void]$b.Append(('\' * $slashes)) }; [void]$b.Append($ch) }
        $slashes = 0
    }
    if ($slashes) { [void]$b.Append(('\' * (2 * $slashes))) }
    [void]$b.Append('"'); return $b.ToString()
}
function Start-Work([string]$kind, [string[]]$commandArgs, [object]$project = $null) {
    if ($script:worker) { return }
    try {
        $info = New-Object System.Diagnostics.ProcessStartInfo
        $info.FileName = $PythonPath
        $info.Arguments = (@('-I', '-X', 'utf8', $sync) + $commandArgs | ForEach-Object { Quote-Arg ([string]$_) }) -join ' '
        $info.WorkingDirectory = $PSScriptRoot
        $info.UseShellExecute = $false; $info.CreateNoWindow = $true
        $info.RedirectStandardOutput = $true; $info.RedirectStandardError = $true
        $info.StandardOutputEncoding = [Text.Encoding]::UTF8; $info.StandardErrorEncoding = [Text.Encoding]::UTF8
        $process = New-Object System.Diagnostics.Process
        $process.StartInfo = $info
        [void]$process.Start()
        $script:worker = @{ process=$process; output=$process.StandardOutput.ReadToEndAsync(); error=$process.StandardError.ReadToEndAsync(); kind=$kind; project=$project; started=[DateTime]::UtcNow; timedOut=$false }
        if ($kind -ne 'status') { $message.Text = if ($kind -eq 'size') { 'Checking project...' } else { 'Working on project...' } }
        Update-Buttons
    } catch { $message.Text = "Could not start multflow: $($_.Exception.Message)"; $script:nextPoll = [DateTime]::UtcNow.AddSeconds(20) }
}
function Update-Buttons {
    $p = if ($list.SelectedIndex -ge 0 -and $script:overview) { @($script:overview.projects)[$list.SelectedIndex] } else { $null }
    $resume.Enabled = [bool]($p -and -not $p.active -and -not $script:worker)
    $finish.Enabled = [bool]($p -and $p.active -and -not $script:worker)
}
function Render-Status($data) {
    $selectedPath = $null
    if ($script:overview -and $list.SelectedIndex -ge 0) { $selectedPath = @($script:overview.projects)[$list.SelectedIndex].path }
    $script:overview = $data
    $connection.Text = if ($data.connected) { 'Storage computer: connected' } else { 'Storage computer: offline' }
    $share.Text = if ($data.mounted) { 'Share: connected' } else { 'Share: unavailable' }
    $uploads.Text = "Pending uploads: $($data.waiting)"
    $selected = -1; $index = 0
    $list.BeginUpdate(); $list.Items.Clear()
    foreach ($p in @($data.projects | Where-Object { $null -ne $_ })) {
        $label = if ($p.group) { "$($p.group) / $($p.name)" } else { $p.name }
        if ($p.active) { $label += " - $($p.ready) of $($p.clips) clips ready; $($p.local_files) of $($p.files) full-size files" }
        else { $label += ' - not cached' }
        [void]$list.Items.Add($label)
        if ($selectedPath -and $p.path -eq $selectedPath) { $selected = $index }
        $index++
    }
    if ($selected -ge 0 -and $selected -lt $list.Items.Count) { $list.SelectedIndex = $selected }
    $list.EndUpdate()
    $message.Text = if (@($data.problems | Where-Object { $_ }).Count) { (@($data.problems | Where-Object { $_ }) -join "`r`n") } elseif (-not $data.connected -or -not $data.mounted) { 'Some status information may be unavailable while offline.' } elseif (-not @($data.projects | Where-Object { $_ }).Count) { 'No projects found.' } else { 'No warnings.' }
    Update-Buttons
}
function Finish-Work {
    $w = $script:worker; $p = $w.process
    if (-not $p.HasExited) {
        if ($w.kind -in @('status','size') -and -not $w.timedOut -and ([DateTime]::UtcNow - $w.started).TotalSeconds -gt 20) {
            $w.timedOut = $true
            try { $p.Kill() } catch {}
        }
        return
    }
    # The asynchronous readers drain both pipes while the process runs.
    if (-not $w.output.IsCompleted -or -not $w.error.IsCompleted) { return }
    try { $out = $w.output.Result.Trim(); $err = $w.error.Result.Trim(); $code = $p.ExitCode }
    catch { $out = ''; $err = $_.Exception.Message; $code = 1 }
    $p.Dispose(); $script:worker = $null
    $script:nextPoll = [DateTime]::UtcNow.AddSeconds(15)
    if ($w.kind -eq 'status' -and ($w.timedOut -or $code -ne 0)) {
        $script:overview = $null; $list.Items.Clear()
        $connection.Text = 'Storage computer: status unavailable'; $share.Text = 'Share: status unavailable'; $uploads.Text = 'Pending uploads: unknown'
    }
    if ($w.timedOut) { $message.Text = 'The request timed out. Try again when the storage computer is available.' }
    elseif ($code -ne 0) { $message.Text = if ($err) { $err } elseif ($out) { $out } else { 'multflow could not complete the request.' } }
    elseif ($w.kind -eq 'status') {
        try { Render-Status ($out | ConvertFrom-Json) } catch { $script:overview = $null; $list.Items.Clear(); $connection.Text = 'Storage computer: status unavailable'; $share.Text = 'Share: status unavailable'; $uploads.Text = 'Pending uploads: unknown'; $message.Text = 'Could not read multflow status.' }
    } elseif ($w.kind -eq 'size') {
        try {
            $size = $out | ConvertFrom-Json
            if ($null -eq $size.files -or $null -eq $size.bytes -or [long]$size.files -lt 0 -or [long]$size.bytes -lt 0) { throw 'Invalid size' }
            $prompt = "Finish $($w.project.name)?`r`n`r`nThis will clear $($size.files) local files ($($size.bytes) bytes) after checking them against the storage computer. Save and close Resolve first."
            $script:confirming = $true
            try { $answer = [Windows.Forms.MessageBox]::Show($form, $prompt, 'Finish project', 'YesNo', 'Question', 'Button2') }
            finally { $script:confirming = $false }
            if ($answer -eq [Windows.Forms.DialogResult]::Yes) { Start-Work 'finish' @('--finish', [string]$w.project.path, [string]$size.files, [string]$size.bytes) $w.project }
            else { $message.Text = 'Finish cancelled.' }
        } catch { $message.Text = 'Could not read the project size.' }
    } else { $message.Text = if ($out) { $out } else { 'Done.' }; $script:nextPoll = [DateTime]::UtcNow.AddSeconds(15) }
    Update-Buttons
}
$form = New-Object Windows.Forms.Form
$form.Text = 'multflow'; $form.Size = New-Object Drawing.Size(450, 500)
$form.StartPosition = 'Manual'; $form.ShowInTaskbar = $false; $form.KeyPreview = $true
$form.MinimumSize = New-Object Drawing.Size(390, 400)
$connection = New-Object Windows.Forms.Label; $connection.SetBounds(12, 12, 410, 20); $connection.Anchor = 'Top,Left,Right'
$share = New-Object Windows.Forms.Label; $share.SetBounds(12, 35, 410, 20); $share.Anchor = 'Top,Left,Right'
$uploads = New-Object Windows.Forms.Label; $uploads.SetBounds(12, 58, 410, 20); $uploads.Anchor = 'Top,Left,Right'
$heading = New-Object Windows.Forms.Label; $heading.Text = 'Projects'; $heading.SetBounds(12, 84, 410, 20)
$list = New-Object Windows.Forms.ListBox; $list.AccessibleName = 'Projects'; $list.SetBounds(12, 106, 410, 180); $list.Anchor = 'Top,Bottom,Left,Right'; $list.HorizontalScrollbar = $true
$resume = New-Object Windows.Forms.Button; $resume.Text = 'Resume'; $resume.SetBounds(12, 294, 95, 28); $resume.Anchor = 'Bottom,Left'; $resume.Enabled = $false
$finish = New-Object Windows.Forms.Button; $finish.Text = 'Finish...'; $finish.SetBounds(115, 294, 95, 28); $finish.Anchor = 'Bottom,Left'; $finish.Enabled = $false
$message = New-Object Windows.Forms.TextBox; $message.AccessibleName = 'Status and warnings'; $message.SetBounds(12, 330, 410, 120); $message.Anchor = 'Bottom,Left,Right'; $message.Multiline = $true; $message.ReadOnly = $true; $message.ScrollBars = 'Vertical'; $message.Text = 'Loading status...'
$form.Controls.AddRange([Windows.Forms.Control[]]@($connection,$share,$uploads,$heading,$list,$resume,$finish,$message))
$list.Add_SelectedIndexChanged({ Update-Buttons })
$resume.Add_Click({ if ($list.SelectedIndex -ge 0 -and -not $script:worker) { $p = @($script:overview.projects)[$list.SelectedIndex]; Start-Work 'resume' @('--resume', [string]$p.path) $p } })
$finish.Add_Click({ if ($list.SelectedIndex -ge 0 -and -not $script:worker) { $p = @($script:overview.projects)[$list.SelectedIndex]; Start-Work 'size' @('--size-json', [string]$p.path) $p } })
$form.Add_KeyDown({ if ($_.KeyCode -eq 'Escape') { $form.Hide(); $_.Handled = $true } })
$form.Add_FormClosing({ if (-not $script:closing) { $_.Cancel = $true; $form.Hide() } })
function Show-Panel {
    $cursor = [Windows.Forms.Cursor]::Position
    $area = [Windows.Forms.Screen]::FromPoint($cursor).WorkingArea
    $x = if ($cursor.X -lt ($area.Left + $area.Width / 2)) { $area.Left } else { $area.Right - $form.Width }
    $y = if ($cursor.Y -lt ($area.Top + $area.Height / 2)) { $area.Top } else { $area.Bottom - $form.Height }
    $form.Location = New-Object Drawing.Point([Math]::Max($area.Left, $x), [Math]::Max($area.Top, $y))
    $form.Show(); $form.Activate()
    if (-not $script:worker) { $script:nextPoll = [DateTime]::MinValue }
}
function Open-Path([string]$path) {
    try { Start-Process -FilePath $path | Out-Null } catch { [void][Windows.Forms.MessageBox]::Show($form, "Could not open $path`r`n$($_.Exception.Message)", 'multflow') }
}
$menu = New-Object Windows.Forms.ContextMenuStrip
[void]$menu.Items.Add('Open', $null, [EventHandler]{ Show-Panel })
[void]$menu.Items.Add('Open ResolveLocal', $null, [EventHandler]{ Open-Path (Join-Path $env:USERPROFILE 'ResolveLocal') })
[void]$menu.Items.Add('Open log', $null, [EventHandler]{ Open-Path $log })
[void]$menu.Items.Add('Open config', $null, [EventHandler]{ if (Test-Path -LiteralPath $config) { Open-Path $config } else { Open-Path $PSScriptRoot } })
[void]$menu.Items.Add('Quit', $null, [EventHandler]{
    if ($script:confirming) { return }
    if ($script:worker -and $script:worker.kind -in @('resume','finish')) {
        [void][Windows.Forms.MessageBox]::Show($form, 'A project operation is still running. Please wait for it to finish before quitting.', 'multflow')
        return
    }
    $script:closing = $true; [Windows.Forms.Application]::ExitThread()
})
$ownedIcon = $null
try { $ownedIcon = New-Object Drawing.Icon((Join-Path $PSScriptRoot 'multflow.ico')) } catch {}
$icon = if ($ownedIcon) { $ownedIcon } else { [Drawing.SystemIcons]::Application }
$form.Icon = $icon
$tray = New-Object Windows.Forms.NotifyIcon
$tray.Icon = $icon; $tray.Text = 'multflow'; $tray.ContextMenuStrip = $menu; $tray.Visible = $true
$tray.Add_MouseClick({ if ($_.Button -eq [Windows.Forms.MouseButtons]::Left) { Show-Panel } })
$timer = New-Object Windows.Forms.Timer; $timer.Interval = 250
$timer.Add_Tick({
    if ($script:confirming) { return }
    if (-not (Test-Path -LiteralPath $config) -and -not $script:worker) {
        $script:overview = $null; $list.Items.Clear()
        $connection.Text = 'Storage computer: status unavailable'; $share.Text = 'Share: status unavailable'; $uploads.Text = 'Pending uploads: unknown'
        $message.Text = 'Config is missing. Use Open config from the tray menu to find or create it, then reopen the panel.'
        Update-Buttons
        return
    }
    if ($script:worker) { Finish-Work }
    if ($form.Visible -and -not $script:confirming -and -not $script:worker -and [DateTime]::UtcNow -ge $script:nextPoll) { Start-Work 'status' @('--status-json') }
})
try { $timer.Start(); [Windows.Forms.Application]::Run() }
finally {
    $timer.Stop(); $timer.Dispose(); $tray.Visible = $false; $tray.Dispose(); $menu.Dispose(); $form.Dispose(); if ($ownedIcon) { $ownedIcon.Dispose() }
    if ($script:worker) { try { if (-not $script:worker.process.HasExited -and $script:worker.kind -in @('status','size')) { $script:worker.process.Kill() }; $script:worker.process.Dispose() } catch {} }
    $mutex.ReleaseMutex(); $mutex.Dispose()
}
