# Runs copies of proxyjob.ps1 on dummy folders with stand-ins for ffmpeg and ffprobe: no video, no GPU, about a minute.
# A dummy clip is a text file: "ok 10" = 10 s of video, "bad 10" fails, "short 10" makes a proxy that is too short, "slow 10" takes 4 s,
# "noisy 10" prints many warnings and works, "long 10" takes 6 s and reports progress.
$ErrorActionPreference = 'Stop'
$testRoot = Join-Path $PSScriptRoot ([guid]::NewGuid().ToString())
New-Item -ItemType Directory "$testRoot\bin" | Out-Null
$tool = @'
using System; using System.IO; using System.Threading;
class Tool { static int Main(string[] a) {
  string last = a[a.Length - 1];
  if (AppDomain.CurrentDomain.FriendlyName.StartsWith("ffprobe")) {
    if (string.Join(" ", a).Contains("duration")) Console.WriteLine(File.ReadAllText(last).Split(' ')[1]);
    return 0;
  }
  string src = a[Array.IndexOf(a, "-i") + 1]; string[] w = File.ReadAllText(src).Split(' ');
  if (w[0] == "bad") { Console.Error.WriteLine("moov atom not found"); return 1; }
  if (w[0] == "slow") Thread.Sleep(4000);
  if (w[0] == "long") for (int i = 0; i < 6; i++) { Console.WriteLine("progress=continue"); Thread.Sleep(1000); }
  if (w[0] == "noisy") for (int i = 0; i < 50; i++) { Console.Error.WriteLine("warning " + i); Thread.Sleep(5); }
  File.WriteAllText(last, "proxy " + (w[0] == "short" ? "1" : w[1])); return 0;
} }
'@
$jobs = @()
function Assert($ok, [string]$what) { if (-not $ok) { throw "FAILED: $what" }; "ok  $what" }
function Wait-For([scriptblock]$test, [int]$seconds, [string]$what) {
  $end = (Get-Date).AddSeconds($seconds)
  while (-not (& $test)) { if ((Get-Date) -gt $end) { throw "FAILED (timeout): $what" }; Start-Sleep -Milliseconds 100 }
  "ok  $what"
}
# a job copy with its own share and state
function New-Box([string]$name) {
  $box = "$testRoot\$name"
  New-Item -ItemType Directory "$box\share\projects\video", "$box\state" | Out-Null
  Set-Content "$box\state\watch-video" ''
  Copy-Item "$PSScriptRoot\ingest.ps1", "$PSScriptRoot\config.ps1" $box
  @{ mediaRoot = "$box\share"; videoFolder = "$box\share\projects\video"; stateFolder = "$box\state"; toolsFolder = "$testRoot\bin"
     backupFolders = @("$box\none", "$box\share\.resolve-backups\mac")
     movedFolder = @{ from = "$box\share\projects"; to = "$box\share\projects\video" } } | ConvertTo-Json | Set-Content "$box\config.json" -Encoding UTF8
  $code = [IO.File]::ReadAllText("$PSScriptRoot\proxyjob.ps1")
  if ($code -notmatch '\$PassSeconds = 7 ') { throw 'pass time not found' }
  [IO.File]::WriteAllText("$box\proxyjob.ps1", $code.Replace('$PassSeconds = 7 ', '$PassSeconds = 2 '))
  $box
}
function Start-Job1([string]$box, [string]$more) {
  $p = Start-Process powershell.exe "-NoProfile -ExecutionPolicy Bypass -File `"$box\proxyjob.ps1`" $more" -NoNewWindow -PassThru -RedirectStandardError "$box\err.txt"
  $null = $p.Handle   # keeps ExitCode readable
  $script:jobs += $p; $p
}
function Get-Log([string]$box) { if (Test-Path "$box\state\proxyjob.log") { [IO.File]::ReadAllText("$box\state\proxyjob.log") } else { '' } }
function Count([string]$text, [string]$part) { [regex]::Matches($text, [regex]::Escape($part)).Count }
function Put([string]$file, [string]$text) { [IO.File]::WriteAllText($file, $text) }
function Age-Activity([string]$box) { [IO.File]::SetLastWriteTimeUtc("$box\share\.activity", [DateTime]::UtcNow.AddMinutes(-2)) }
function Test-Fresh([string]$box) { [IO.File]::GetLastWriteTimeUtc("$box\share\.activity") -gt [DateTime]::UtcNow.AddMinutes(-1) }
function Read-Clip([string]$file) { if (Test-Path -LiteralPath $file) { [IO.File]::ReadAllText($file) } }
function Get-Activity([string]$box) { Read-Clip "$box\share\.activity" }

try {
  Add-Type -TypeDefinition $tool -OutputAssembly "$testRoot\bin\ffmpeg.exe" -OutputType ConsoleApplication
  Copy-Item "$testRoot\bin\ffmpeg.exe" "$testRoot\bin\ffprobe.exe"
  $zstd = @((Get-Command zstd.exe -EA 0).Source; "$env:LOCALAPPDATA\Microsoft\WinGet\Links\zstd.exe") | ? { $_ -and (Test-Path $_) } | select -First 1
  Copy-Item $zstd "$testRoot\bin\zstd.exe"

  # --- one full run, with files arriving while it works
  $a = New-Box 'a'; $v = "$a\share\projects\video"; $p = "$v\Proxy"
  Put "$v\archive.mp4" 'ok 5'
  $run = Start-Job1 $a
  Wait-For { Test-Path "$a\state\uploads.tsv" } 15 'first scan'
  Wait-For { (Get-Activity $a) -eq 'idle 0' } 10 'idle before any copy'

  $writer = [IO.File]::Open("$v\stalled.mp4", 'Create', 'Write', 'Read')
  $writer.SetLength(50); $writer.Flush()
  $half = [Text.Encoding]::ASCII.GetBytes('ok 3 '); $writer.Write($half, 0, $half.Length); $writer.Flush()
  Put "$v\good.mp4" 'ok 10'
  Put "$v\[a] b.mp4" 'ok 11'
  Put "$v\noisy.mp4" 'noisy 12'
  Put "$v\C001.MP4" 'ok 1'; Put "$v\C001.MXF" 'ok 2'
  Put "$v\bad.mp4" 'bad 10'
  Put "$v\short.mp4" 'short 10'
  Wait-For { (Get-Activity $a) -like 'copying *' } 10 'copying while files arrive'
  Wait-For { (Read-Clip "$p\good.mov") -eq 'proxy 10' } 15 'proxy for a new clip'
  Wait-For { (Read-Clip "$p\noisy.mov") -eq 'proxy 12' } 15 'warnings from ffmpeg do not stop it'
  Wait-For { (Read-Clip "$p\[a] b.mov") -eq 'proxy 11' } 15 'proxy for a name with brackets'
  Wait-For { (Read-Clip "$a\share\.manifest.tsv") -match 'Proxy/good\.mov' } 5 'proxy reaches the manifest'
  Assert (-not (Test-Path "$p\stalled.mov")) 'no proxy while a stalled copy holds the file'

  # open, no writes: a stalled copy counts as idle; writing again counts as copying
  [IO.File]::SetLastWriteTimeUtc("$a\state\last-copy", [DateTime]::UtcNow.AddMinutes(-2))
  Wait-For { (Get-Activity $a) -like 'idle *' } 8 'stalled copy turns idle'
  $writer.Write($half, 0, $half.Length); $writer.Flush()
  Wait-For { (Get-Activity $a) -like 'copying *' } 10 'resumed copy, same size, turns copying'
  # cut off: the partial file looks complete, then the rest arrives and Finder restores the old time
  $writer.Dispose()
  Wait-For { (Read-Clip "$p\stalled.mov") -eq 'proxy 3' } 10 'partial file got a proxy'
  Put "$v\stalled.mp4" 'ok 9'
  (Get-Item "$v\stalled.mp4").LastWriteTime = '2020-01-01'
  Wait-For { (Read-Clip "$p\stalled.mov") -eq 'proxy 9' } 15 'finished file with an older time is redone'

  Put "$v\good.MXF" 'ok 20'
  Wait-For { (Get-Log $a) -match 'same name: .*good\.MXF' } 10 'same name arriving after the first proxy is reported'
  Put "$v\slow.mp4" 'slow 7'
  Wait-For { Test-Path "$p\slow.mov" } 20 'slow clip'
  Wait-For { (Get-Activity $a) -like '* 0' } 8 'nothing left to make'
  Put "$v\edited.mp4" 'slow 5'
  Wait-For { (Get-Activity $a) -like '* 1' } 10 'one proxy still to make'
  Start-Sleep 1; Put "$v\edited.mp4" 'ok 6'
  Wait-For { (Get-Log $a) -match 'source changed while encoding, not used: .*edited' } 8 'change during encoding is noticed'

  Wait-For { (Read-Clip "$p\edited.mov") -eq 'proxy 6' -and (Get-Activity $a) -eq 'copying 0' } 15 'and the clip is made again'
  Age-Activity $a
  Wait-For { Test-Fresh $a } 8 'activity stays fresh while copying'
  Put "$v\long.mp4" 'long 14'
  Wait-For { (Get-Activity $a) -like '* 1' } 10 'long encode started'
  Start-Sleep -Milliseconds 500; Age-Activity $a
  Wait-For { Test-Fresh $a } 4 'activity stays fresh during a long encode'
  Assert (-not (Test-Path "$p\long.mov")) 'while that encode was still running'

  $manual = Start-Job1 $a '-DryRun'; Start-Sleep 1
  Assert (-not $run.HasExited -and -not $manual.HasExited) 'manual run waits for the scheduled one'
  Assert ($run.WaitForExit(60000)) 'run ended'
  Assert ($manual.WaitForExit(20000) -and $manual.ExitCode -eq 0) 'then runs'
  $life = ($run.ExitTime - $run.StartTime).TotalSeconds
  Assert ($run.ExitCode -eq 0 -and $life -ge 49 -and $life -lt 59) "run ended just before the next trigger ($([int]$life) s)"
  $log = Get-Log $a
  Assert ((Count $log 'FAILED') -eq 2 -and $log -match 'bad\.mp4 : moov atom not found' -and $log -match 'proxy is 1 s, source is 10 s') 'each bad clip tried once in a run, with the reason'
  Assert ((Count $log 'has the same name') -eq 3 -and -not (Test-Path "$p\C001.mov")) 'same-name pair: no proxy, logged once each'
  Assert (-not (Test-Path "$p\archive.mov") -and -not (Get-ChildItem $p -Filter *.part)) 'archive untouched, no .part left'
  $rows = [IO.File]::ReadAllLines("$a\share\.manifest.tsv")
  Assert (-not ($rows -notmatch '^[^\t\\]+\t\d+\t\d{18}$') -and -not ($rows -match '^\.activity|^\.manifest')) 'manifest keeps its 3 columns'

  # --- short single passes
  $b = New-Box 'b'; $v = "$b\share\projects\video"; $p = "$v\Proxy"
  $timeline = "$b\share\.resolve-backups\mac\project\timeline"
  New-Item -ItemType Directory $timeline, "$b\share\empty", "$v\moved" | Out-Null
  Put "$v\old.mp4" 'ok 1'; (Get-Item "$v\old.mp4").LastWriteTime = '2024-01-01'
  Put "$v\new.mp4" 'ok 2'
  Put "$v\bad.mp4" 'bad 10'; (Get-Item "$v\bad.mp4").LastWriteTime = '2023-01-01'
  Put "$v\moved\clip.mp4" 'ok 4'; (Get-Item "$v\moved\clip.mp4").LastWriteTime = '2022-01-01'
  [IO.File]::WriteAllText("$testRoot\t.txt", (("$v\old.mp4", "$v\new.mp4", "$v\bad.mp4", "$b\share\projects\moved\clip.mp4", "$v\missing.mp4") -join "`n"))
  & "$testRoot\bin\zstd.exe" -q -f "$testRoot\t.txt" -o "$testRoot\t.zst"
  [IO.File]::WriteAllBytes("$timeline\Timeline.1", [byte[]](,0 * 8 + [IO.File]::ReadAllBytes("$testRoot\t.zst")))
  # a timeline without video, such as a music edit
  New-Item -ItemType Directory "$timeline-music" | Out-Null; Put "$testRoot\t.txt" 'no clips here'
  & "$testRoot\bin\zstd.exe" -q -f "$testRoot\t.txt" -o "$testRoot\t.zst"
  [IO.File]::WriteAllBytes("$timeline-music\Timeline.2", [byte[]](,0 * 8 + [IO.File]::ReadAllBytes("$testRoot\t.zst")))
  function Pass { $r = Start-Job1 $b "-Folder `"$b\share\empty`""; if (-not $r.WaitForExit(30000) -or $r.ExitCode) { throw "single pass failed: $([IO.File]::ReadAllText("$b\err.txt"))" } }
  function Get-Tries { foreach ($line in [IO.File]::ReadAllLines("$b\state\clips.tsv")) { if ($line -like '*bad.mp4*') { $line.Split("`t")[2] } } }
  # pretend the last try was long ago
  function Age { [IO.File]::WriteAllLines("$b\state\clips.tsv", [string[]]([IO.File]::ReadAllLines("$b\state\clips.tsv") | % { $c = $_.Split("`t"); $c[3] = '1'; $c -join "`t" })) }
  function Test-Seen { (Test-Path "$b\state\seen-backups.txt") -and (Read-Clip "$b\state\seen-backups.txt") -match 'Timeline\.1' }
  $hold = [IO.File]::Open("$timeline\Timeline.1", 'Open', 'Write', 'None')
  $hold2 = [IO.File]::Open("$timeline-music\Timeline.2", 'Open', 'Write', 'None')
  Pass; $hold2.Dispose()
  Assert (-not (Test-Path "$b\state\seen-backups.txt")) 'backup that is still being written waits'
  $hold.Dispose(); Pass
  $log = Get-Log $b
  Assert ($log -match '(?s)made [^\r\n]*new\.mov.*made [^\r\n]*old\.mov.*FAILED [^\r\n]*bad\.mp4.*made [^\r\n]*clip\.mov') 'newest source first, moved project found'
  Assert ((Get-Tries) -eq '1' -and -not (Test-Seen)) 'backup stays unseen while a clip has tries left'
  Assert ((Read-Clip "$b\state\seen-backups.txt") -match 'Timeline\.2') 'timeline without video is done'
  $before = [IO.File]::GetLastWriteTimeUtc("$b\share\.manifest.tsv")
  Age-Activity $b; Pass
  Assert ((Get-Activity $b) -eq 'idle 0' -and -not (Test-Fresh $b)) 'idle is not written again'
  Assert ((Get-Tries) -eq '1') 'no second try right away'
  Assert ([IO.File]::GetLastWriteTimeUtc("$b\share\.manifest.tsv") -eq $before) 'nothing changed, nothing published'
  Age; Pass; Assert ((Get-Tries) -eq '2' -and -not (Test-Seen)) 'second try'
  Age; Pass; Assert ((Get-Tries) -eq '3' -and (Test-Seen)) 'third try, then the backup counts as seen'
  Age; Pass; $log = Get-Log $b
  Assert ((Get-Tries) -eq '3' -and (Count $log 'gave up') -eq 1 -and (Count $log 'FAILED') -eq 1) 'gives up once and stays quiet'
  Put "$v\bad.mp4" 'ok 8'
  # a reader holds the manifest without sharing deletes, longer than one publish retries
  $reader = [IO.File]::Open("$b\share\.manifest.tsv", 'Open', 'Read', 'Read')
  try { $r = Start-Job1 $b "-Folder `"$b\share\empty`""; Start-Sleep 1; Wait-For { Test-Path "$p\bad.mov" } 15 'changed file is tried again'; Start-Sleep 1 } finally { $reader.Dispose() }
  Assert ($r.WaitForExit(30000) -and $r.ExitCode -eq 0) 'run survives a busy manifest'
  Assert ((Read-Clip "$b\share\.manifest.tsv") -match 'Proxy/bad\.mov') 'and publishes once the reader is done'
  Put "$b\share\.activity" 'copying 3'
  Set-Content "$b\state\clips.tsv" "x`ty`tnot-a-number`t1"
  $r = Start-Job1 $b; $null = $r.WaitForExit(30000)
  Assert ($r.ExitCode -ne 0 -and (Get-Activity $b) -eq 'idle 0') 'a broken job reports idle'

  # --- timeline paths written by a Windows editing computer
  $w = New-Box 'w'; $share = "$w\share"
  $timeline = "$share\.resolve-backups\mac\project\timeline"
  New-Item -ItemType Directory $timeline, "$share\empty", "$share\clips", "$share\sub\Users\x\ResolveLocal" | Out-Null
  $made = 'clips\local', 'clips\mixed', 'clips\forward', 'clips\unc', 'clips\ip', 'clips\mac', 'sub\Users\x\ResolveLocal\deep'
  $left = 'clips\other', 'clips\videos', 'deep'
  foreach ($n in $made + $left + '..\outside') { Put "$share\$n.mp4" 'ok 1' }
  [IO.File]::WriteAllText("$testRoot\t.txt", ((
    'C:\Users\you\ResolveLocal\clips\local.mp4', 'C:\Users\you\ResolveLocal/clips/mixed.mp4',
    'c:/users/Some One/resolvelocal/clips/forward.mp4', '\\editpc\ResolveMedia\clips\unc.mp4',
    '\\100.64.0.10\resolvemedia\clips\ip.mp4', '/Users/someone/ResolveLocal/clips/mac.mp4',
    "$share\sub\Users\x\ResolveLocal\deep.mp4", '\\editpc\Other\clips\other.mp4',
    'C:\Users\you\Videos\clips\videos.mp4', '\\editpc\ResolveMedia\..\outside.mp4') -join "`n"))
  & "$testRoot\bin\zstd.exe" -q -f "$testRoot\t.txt" -o "$testRoot\t.zst"
  [IO.File]::WriteAllBytes("$timeline\Timeline.1", [byte[]](,0 * 8 + [IO.File]::ReadAllBytes("$testRoot\t.zst")))
  $r = Start-Job1 $w "-Folder `"$share\empty`""
  Assert ($r.WaitForExit(60000) -and $r.ExitCode -eq 0) 'pass over Windows paths'
  function Test-Proxy($n) { Test-Path ("$share\" + (Split-Path "$n.mp4") + "\Proxy\" + (Split-Path $n -Leaf) + '.mov') }
  foreach ($n in $made) { Assert (Test-Proxy $n) "proxy for $n" }
  foreach ($n in $left) { Assert (-not (Test-Proxy $n)) "no proxy for $n" }
  Assert (-not (Test-Path "$w\Proxy")) 'a path with .. stays inside the media folder'

  # --- bad settings: one message, nothing written
  $c = New-Box 'c'; Remove-Item "$c\state\watch-video"; Remove-Item "$c\state"
  $good = [IO.File]::ReadAllText("$c\config.json")
  $none = $good | ConvertFrom-Json; $none.videoFolder = "$c\nowhere"; $bare = $good | ConvertFrom-Json; $bare.toolsFolder = "$c\nowhere"
  foreach ($case in @($null, 'is missing'), @('{ not json', 'config.json'), @(($none | ConvertTo-Json), 'videoFolder does not exist'),
                    @(($bare | ConvertTo-Json), 'ffmpeg.exe not found')) {
    if ($case[0]) { Put "$c\config.json" $case[0] } else { Remove-Item "$c\config.json" }
    $r = Start-Job1 $c; $null = $r.WaitForExit(20000); $said = [IO.File]::ReadAllText("$c\err.txt")
    Assert ($r.ExitCode -eq 1 -and $said -match 'nothing was changed' -and $said.Contains($case[1]) -and
            -not (Test-Path "$c\state") -and -not (Get-ChildItem "$c\share" -Recurse -File -Force)) "bad settings: $($case[1])"
  }

  # --- mapping check on made-up preferences
  Copy-Item "$PSScriptRoot\check-mapping.ps1" $c
  Put "$c\config.json" ($good | ConvertFrom-Json | Add-Member mappings @{ 'D:\Media' = '/Users/you/ResolveLocal' } -PassThru | ConvertTo-Json)
  function Check-Mapping { powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$c\check-mapping.ps1" -Preferences $c; $LASTEXITCODE }
  Put "$c\config.dat" "Site.1.FS.2.Root = D:\Media`nSite.1.FS.2.MappedRoot = /Users/you/ResolveLocal`n"
  Put "$c\.config.data" "IoFsMount_2 = D:\Media`nIoFsMappedMount_2 = `n"
  $said = @(Check-Mapping)
  Assert ($said[-1] -eq 1 -and $said[0] -like 'ok *config.dat*' -and $said[1] -like 'MISSING*.config.data*') 'mapping check finds a row missing from one file'
  Put "$c\.config.data" "IoFsMount_2 = D:\Media`nIoFsMappedMount_2 = /Users/you/ResolveLocal`n"
  Assert (@(Check-Mapping)[-1] -eq 0) 'mapping check passes with both rows'
  'PASS'
} catch {
  Get-ChildItem $testRoot -Recurse -Include proxyjob.log, err.txt | % { "== $($_.FullName)"; Get-Content $_.FullName }
  throw
} finally {
  foreach ($open in $writer, $hold, $hold2) { if ($open) { $open.Dispose() } }
  foreach ($j in $jobs) { if (-not $j.HasExited) { $j.Kill(); $j.WaitForExit() } }
  [IO.Directory]::Delete($testRoot, $true)
}
