# proxyjob.ps1 - runs on the Windows PC every minute (task "ResolveProxyJob") and repeats its scan until the next run is due.
# Reads the newest Resolve timeline backup per timeline, finds the video clips used,
# and makes a 1080p NVENC proxy in a "Proxy" subfolder next to each source (Resolve's own convention).
# -Folder <path>: also proxy every video under that folder (for projects with no timeline backup yet).
param([switch]$DryRun, [string]$Folder)
$ErrorActionPreference = "Stop"
$PassSeconds = 7        # between scans; a clip is ready when two scans match and nothing is writing to it
$VideoExt    = '\.(mp4|mov|mxf|m4v|mts|avi)$'
. "$PSScriptRoot\config.ps1"
$config = Read-Config
$Root   = $config.mediaRoot
$Video  = $config.videoFolder
$State  = $config.stateFolder
$Tools  = $config.tools
New-Item -ItemType Directory -Force $State | Out-Null
$Log   = "$State\proxyjob.log"
function Log($m){ "$(Get-Date -f 'MM-dd HH:mm:ss') $m" | Add-Content $Log }
function Get-Sig($f) { "$($f.Length):$($f.LastWriteTimeUtc.Ticks)" }
# the Mac may be reading the old file for a moment
function Move-Shared([string]$from, [string]$to) {
  for ($i = 1; ; $i++) {
    try { Move-Item -Force -LiteralPath $from $to; return }
    catch { if ($i -ge 10) { throw }; Start-Sleep -Milliseconds 200 }
  }
}
# one line for the Mac: "copying" or "idle", then the number of proxies still to make
# The Mac ignores a file older than 3 minutes, so anything but "idle 0" is written again every minute.
function Set-Activity([string]$text) {
  $file = "$Root\.activity"
  try {
    if ((Test-Path $file) -and [IO.File]::ReadAllText($file) -eq $text -and
        ($text -eq "idle 0" -or [IO.File]::GetLastWriteTimeUtc($file) -gt [DateTime]::UtcNow.AddMinutes(-1))) { return }
    [IO.File]::WriteAllText("$file.part", $text)
    Move-Shared "$file.part" $file
  } catch { }   # the next pass writes it again
}

# one run at a time; a manual one waits for the gap between two scheduled runs
for ($i = 1; ; $i++) {
  try { $lock = [IO.File]::Open("$State\lock", 'OpenOrCreate', 'ReadWrite', 'None'); break }
  catch [IO.IOException] {
    if (($_.Exception.HResult -band 0xffff) -ne 32) { throw }
    if (-not $DryRun -and -not $Folder) { return }
    if ($i -ge 240) { throw "the scheduled job is busy making proxies; try again later" }
    Start-Sleep -Milliseconds 500
  }
}
try {
  . "$PSScriptRoot\ingest.ps1"
  $index = "$State\uploads.tsv"
  # manifest for the Mac cache: every file under the share (relative path, size, UTC write ticks), written atomically
  # and only when it changed, so its own time tells the Mac there is news
  $manifest = "$Root\.manifest.tsv"
  $script:published = if (Test-Path $manifest) { [IO.File]::ReadAllText($manifest) }
  function Publish-Manifest {
    $m = foreach ($f in ([IO.DirectoryInfo]"$Root\").EnumerateFiles('*', 'AllDirectories')) {
      if ($f.FullName -notmatch '\\CacheClip\\|\\\.resolve-backups\\|\\\.manifest|\\\.activity|\.part$') {
        $f.FullName.Substring($Root.Length + 1).Replace('\','/') + "`t" + $f.Length + "`t" + $f.LastWriteTimeUtc.Ticks
      }
    }
    $text = ($m -join "`r`n") + "`r`n"
    try {
      if (-not $text.Equals($script:published)) {
        [IO.File]::WriteAllText("$manifest.part", $text, (New-Object Text.UTF8Encoding $false))
        Move-Shared "$manifest.part" $manifest
        $script:published = $text
      }
      $script:dirty = $false
    } catch {
      if (-not $script:publishFailed) { Log "manifest not published, trying again: $_" }
      $script:publishFailed = $true
    }
    $script:publishTimer = [Diagnostics.Stopwatch]::StartNew()
  }
  # clips handled so far: path -> size:ticks of the source, failed tries (0 = proxy made), UTC ticks of the last try
  $clipFile = "$State\clips.tsv"
  $clips = @{}
  if (Test-Path $clipFile) {
    foreach ($line in [IO.File]::ReadAllLines($clipFile)) { $path, $sig, $n, $at = $line.Split("`t"); $clips[$path] = @($sig, [int]$n, [long]$at) }
  }
  function Set-Clip([string]$path, [string]$sig, [int]$tries) {
    $clips[$path] = @($sig, $tries, [DateTime]::UtcNow.Ticks)
    [IO.File]::WriteAllLines("$clipFile.part", [string[]]($clips.Keys | % { "$_`t" + ($clips[$_] -join "`t") }))
    Move-Item -Force "$clipFile.part" $clipFile
  }
  $clipsOf = @{}   # timeline backup -> its clips
  $last = @{}      # clip -> size:ticks at the previous scan
  $script:newSeen = @()
  $doneFile = "$State\seen-backups.txt"
  $seen = @{}; if (Test-Path $doneFile) { Get-Content $doneFile | % { $seen[$_] = 1 } }
  # a Windows editing computer writes C:\Users\<name>\ResolveLocal\ or \\<server>\ResolveMedia\
  $rx = [regex]'(?i)(?:[A-Z]:[\\/]Users[\\/][^\\/\x00-\x1f"<>|*?]+[\\/]ResolveLocal[\\/]|\\\\[^\\/\x00-\x1f"<>|*?]+[\\/]ResolveMedia[\\/]|[A-Z]:\\|/Volumes/ResolveMedia/|/Users/[^/\x00-\x1f]+/ResolveLocal/)[^\x00-\x1f"<>|*?]{1,400}?\.(?:mp4|mov|mxf|m4v|mts|avi)'
  $want = [ordered]@{}
  function Find-Clips {
    foreach ($r in $config.backupFolders) {
      if (-not (Test-Path $r)) { continue }
      # newest backup per timeline folder, touched in the last 30 days
      Get-ChildItem $r -Directory | % { Get-ChildItem $_.FullName -Directory } | % {
        $f = Get-ChildItem $_.FullName -File | sort LastWriteTime -desc | select -First 1
        if (-not $f -or $f.LastWriteTime -lt (Get-Date).AddDays(-30)) { return }
        $key = "$($f.FullName)|$($f.LastWriteTimeUtc.Ticks)"
        if ($seen[$key]) { return }
        try { $b = [IO.File]::ReadAllBytes($f.FullName) } catch [IO.IOException] { return }   # still being written: next pass
        $seen[$key] = 1
        $i = -1; for ($k = 0; $k -lt [Math]::Min(64, $b.Length - 4); $k++) { if ($b[$k] -eq 0x28 -and $b[$k+1] -eq 0xB5 -and $b[$k+2] -eq 0x2F -and $b[$k+3] -eq 0xFD) { $i = $k; break } }
        if ($i -lt 0) { Log "skip (not zstd): $($f.FullName)"; return }
        $tmp = "$State\tl.zst"; [IO.File]::WriteAllBytes($tmp, $b[$i..($b.Length-1)])
        & $Tools.zstd -d -q -f $tmp -o "$State\tl.bin" 2>$null
        if ($LASTEXITCODE) { Log "zstd failed: $($f.FullName)"; return }
        $txt = [Text.Encoding]::UTF8.GetString([IO.File]::ReadAllBytes("$State\tl.bin"))
        if ($DryRun) { "backup $($f.Name): text $($txt.Length), matches $($rx.Matches($txt).Count)" }
        foreach ($m in $rx.Matches($txt)) {
          # only at the start: a folder with these names deeper down stays as it is
          $p = $m.Value -replace '^(?:/Volumes/ResolveMedia|(?:[A-Z]:)?[\\/]Users[\\/][^\\/]+[\\/]ResolveLocal|\\\\[^\\/]+[\\/]ResolveMedia)[\\/]', "$Root\" -replace '/', '\'
          if ($p -notlike "$Root\*" -or $p -match '\\(Proxy|\.\.)\\') { continue }
          # older timelines still name the folder the projects were moved from
          $moved = $config.movedFolder
          if ($moved -and $p -like "$($moved.from)\*" -and -not (Test-Path -LiteralPath $p)) {
            $alt = $moved.to + $p.Substring($moved.from.Length)
            if (Test-Path -LiteralPath $alt) { $p = $alt }
          }
          $want[$p] = 1
          $clipsOf[$key] += ,$p
        }
        $script:newSeen += ,$key
      }
    }
    if (Test-Path "$State\watch-video") {
      foreach ($upload in Get-NewUploads $Video $index -DryRun:$DryRun) {
        $want[$upload] = 1
        $last[$upload] = Get-Sig (Get-Item -LiteralPath $upload)   # already matched on two scans
      }
    }
    # sources that changed after their proxy was made, or after the job gave up on them
    foreach ($path in $clips.Keys) {
      $f = [IO.FileInfo]$path
      if ($f.Exists -and (Get-Sig $f) -ne $clips[$path][0]) { $want[$path] = 1 }
    }
  }
  # a card copy is running while files of any type in the video folder keep appearing or changing
  $copyFile = "$State\last-copy"   # its time is the last change, so the next run knows it too
  $day = [DateTime]::UtcNow.AddDays(-1)
  function Find-Copies {
    $now = @{}; $moving = $false
    foreach ($f in ([IO.DirectoryInfo]$Video).EnumerateFiles('*', 'AllDirectories')) {
      if ($f.Name.StartsWith('.') -or $f.FullName -match '\\(Proxy|ProxyMedia|CacheClip)\\') { continue }
      # a listing shows the old size and time of a file that is still open; asking for the file itself does not
      if ($f.CreationTimeUtc -gt $day -or $f.LastWriteTimeUtc -gt $day) { $f.Refresh(); if (-not $f.Exists) { continue } }
      $now[$f.FullName] = Get-Sig $f
      if ($script:files -and $script:files[$f.FullName] -ne $now[$f.FullName]) { $moving = $true }
    }
    $script:files = $now
    if ($moving) { [IO.File]::WriteAllText($copyFile, '') }
    # a minute without a change is a finished or stalled copy
    $script:activity = if ((Test-Path $copyFile) -and (Get-Item $copyFile).LastWriteTimeUtc -gt [DateTime]::UtcNow.AddMinutes(-1)) { "copying" } else { "idle" }
  }
  function Get-ProxyPath($s) { Join-Path $s.DirectoryName "Proxy\$($s.BaseName).mov" }
  function Test-Needed($s) {
    $path = $s.FullName; $known = $clips[$path]
    if (Test-SameName $s) {
      # both would use the same proxy file, so one would show the other's picture
      if (-not $DryRun -and (-not $known -or $known[0] -ne 'same-name')) {
        Set-Clip $path 'same-name' 0
        Log "no proxy, another video in the folder has the same name: $path"
      }
      return $false
    }
    $out = Get-ProxyPath $s
    $exists = Test-Path -LiteralPath $out
    if (-not $known) { return -not ($exists -and (Get-Item -LiteralPath $out).LastWriteTime -ge $s.LastWriteTime) }
    if ($known[0] -ne (Get-Sig $s)) { return $true }
    if ($known[1] -eq 0) { return -not $exists }
    # second try after a minute, third 15 minutes later, so a short GPU or disk problem does not use up all three
    $known[1] -lt 3 -and [DateTime]::UtcNow.Ticks - $known[2] -ge [TimeSpan]::FromMinutes(@(0, 1, 15)[$known[1]]).Ticks
  }
  # seconds of video, or of the whole file when the format does not store it per stream
  function Get-Duration([string]$file) {
    & $Tools.ffprobe -v error -select_streams v:0 -show_entries stream=duration:format=duration -of default=nw=1:nk=1 $file |
      ? { $_ -match '^[\d.]+$' } | select -First 1
  }
  function Invoke-Encode {
    $ErrorActionPreference = "Continue"   # ffmpeg's stderr would otherwise end the run
    # short GOP (-g 12) so scrubbing is smooth
    # collect every line first: cutting the pipe short would stop ffmpeg
    # the progress lines on stdout only serve to keep .activity fresh during a long encode
    $said = @(& $Tools.ffmpeg -hide_banner -loglevel error -progress pipe:1 -stats_period 20 -y -hwaccel cuda -i $src -map 0:v:0 -map "0:a?" `
      -vf $vf -c:v h264_nvenc -preset p4 -rc vbr -cq 23 -b:v 8M -maxrate 12M -g 12 -bf 0 `
      @rngArg -c:a pcm_s16le @tcArg -f mov "$out.part" 2>&1 |
      % { if ($_ -is [Management.Automation.ErrorRecord]) { "$_".Trim() } else { Set-Activity $busy } })
    $script:why = ($said | select -First 3) -join ' / '
    if ($LASTEXITCODE) { return $false }
    $srcSec = Get-Duration $src; $outSec = Get-Duration "$out.part"
    if ($srcSec -and [Math]::Abs([double]$srcSec - [double]$outSec) -gt 1) {
      $script:why = "proxy is $outSec s, source is $srcSec s. $script:why"; return $false
    }
    $true
  }
  if ($Folder) {
    Get-ChildItem -LiteralPath $Folder -Recurse -File | ? { $_.Extension -match $VideoExt -and $_.FullName -notmatch '\\Proxy\\' } | % { $want[$_.FullName] = 1 }
  }
  $made = 0
  $script:dirty = $true
  $script:publishTimer = [Diagnostics.Stopwatch]::StartNew()
  $scanTimer = $null
  $born = (Get-Process -Id $PID).StartTime
  # the previous run may have scanned a moment ago
  if (-not $DryRun -and (Test-Path $index)) {
    $wait = $PassSeconds - ((Get-Date) - (Get-Item $index).LastWriteTime).TotalSeconds
    if ($wait -gt 0 -and $wait -le $PassSeconds) { Start-Sleep -Milliseconds ($wait * 1000) }
  }
  while ($true) {
    if (-not $scanTimer -or (-not $Folder -and $scanTimer.Elapsed.TotalSeconds -ge $PassSeconds)) {
      $scanTimer = [Diagnostics.Stopwatch]::StartNew()
      Find-Clips
      if ($DryRun) { "clips referenced: $($want.Count)"; $want.Keys | ? { -not (Test-Path -LiteralPath $_) } | % { "missing: $_" } }
      $todo = @(foreach ($path in @($want.Keys)) {
        $s = Get-Item -LiteralPath $path -EA 0
        if (-not $s -or -not (Test-Needed $s)) { $want.Remove($path); continue }
        $sig = Get-Sig $s
        $steady = $DryRun -or (($Folder -or $last[$path] -eq $sig) -and (Test-NoWriter $path))
        $last[$path] = $sig
        if ($steady) { $s }
      }) | sort LastWriteTime -desc
      if ($DryRun) { $todo | % { "would make: $(Get-ProxyPath $_)" }; break }
      Find-Copies
    }
    if (-not $todo) {
      if ($script:dirty) { Publish-Manifest }
      Set-Activity "$script:activity 0"
      # stop just before a trigger is due: one that fires while this run is alive is skipped, leaving a minute without scans
      $second = ((Get-Date) - $born).TotalSeconds % 60
      if ($Folder -or ($second -ge 50 -and $second -lt 57)) { break }
      Start-Sleep -Milliseconds ([Math]::Max(0, $PassSeconds * 1000 - $scanTimer.ElapsedMilliseconds))
      continue
    }
    $busy = "$script:activity $(@($todo).Count)"
    Set-Activity $busy
    $s, $todo = $todo
    # at most every 3 s, unless the next encode is long enough to hold back a finished proxy
    if ($script:dirty -and ($script:publishTimer.Elapsed.TotalSeconds -ge 3 -or $s.Length -gt 200MB)) { Publish-Manifest }
    $src = $s.FullName; $sig = Get-Sig $s; $out = Get-ProxyPath $s
    $want.Remove($src)
    New-Item -ItemType Directory -Force (Split-Path $out) | Out-Null
    $tc = & $Tools.ffprobe -v error -show_entries format_tags=timecode:stream_tags=timecode -of default=nw=1:nk=1 $src | select -First 1
    $tcArg = @(); if ($tc) { $tcArg = @("-timecode", $tc) }
    # full range kept for Sony yuvj420p sources; limited-range sources (DJI) stay limited
    $rng = & $Tools.ffprobe -v error -select_streams v:0 -show_entries stream=color_range -of default=nw=1:nk=1 $src | select -First 1
    if ($rng -eq "pc") { $vf = "scale=1920:-2:in_range=pc:out_range=pc"; $rngArg = @("-color_range", "pc") }
    else { $vf = "scale=1920:-2,format=yuv420p"; $rngArg = @() }
    $ok = Invoke-Encode
    $s.Refresh()
    if (-not $s.Exists -or (Get-Sig $s) -ne $sig) {
      # the proxy may be made from an incomplete copy; the next scans pick the clip up again once it is steady
      Remove-Item -Force -EA 0 -LiteralPath "$out.part"
      if ($s.Exists) { Set-Clip $src $sig 0; $want[$src] = 1 }
      Log "source changed while encoding, not used: $src"
    } elseif ($ok) {
      Move-Item -Force -LiteralPath "$out.part" $out; $made++; Log "made $out"
      Set-Clip $src $sig 0
      $script:dirty = $true
    } else {
      Remove-Item -Force -EA 0 -LiteralPath "$out.part"
      $n = 1; if ($clips[$src] -and $clips[$src][0] -eq $sig) { $n += $clips[$src][1] }
      Set-Clip $src $sig $n
      if ($n -eq 1) { Log "FAILED $src : $script:why" }
      if ($n -ge 3) { Log "gave up after 3 tries until the file changes: $src" }
    }
  }
  # mark a backup seen only when none of its clips is waiting or has tries left
  $done = @($script:newSeen | ? {
    -not ($clipsOf[$_] | ? { $_ -and ($want.Contains($_) -or ($clips[$_] -and $clips[$_][1] -in 1, 2 -and (Test-Path -LiteralPath $_))) })
  })
  if (-not $DryRun -and $done) { $done | Add-Content $doneFile }
  if ($made) { Log "run done: $made new proxies" }
} catch {
  if (-not $DryRun) { Set-Activity "idle 0" }   # a broken job must not keep the Mac waiting
  throw
} finally { $lock.Close() }
