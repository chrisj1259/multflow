# Tests Updates.cs, --quit and --note. Builds a copy of the app with test seams and its own mutex and
# event names, then runs the scenarios in parallel, each in its own folder. No network: GitHub is a
# local 404 and gh a stand-in. Works only inside -Work. Exit code 0 only if every scenario finished clean.
#   powershell -ExecutionPolicy Bypass -File app\test-updates.ps1 -Work $env:TEMP\mf-test
param([Parameter(Mandatory=$true)][string]$Work,
      [string]$Only,       # comma list of scenarios
      [string]$Scenario)   # set by the script for its own children
$ErrorActionPreference = 'Stop'
trap { "FAIL stopped early: $_ (line $($_.InvocationInfo.ScriptLineNumber))"; exit 1 }
$all = 'core', 'quit', 'note', 'start', 'install', 'badsetup', 'badmanifest', 'busy'
$failed = 0
function Check($name, $ok) { if ($ok) { "ok   $name" } else { "FAIL $name"; $script:failed++ } }

if (-not $Scenario) {
    New-Item -ItemType Directory -Force $Work | Out-Null
    # A new folder every run, so no marker of an earlier run can pass for this one.
    $run = Join-Path (Resolve-Path $Work).Path ('run-' + [guid]::NewGuid().ToString('N').Substring(0, 8))
    New-Item -ItemType Directory -Force "$run\src\app", "$run\out" | Out-Null
    Copy-Item "$PSScriptRoot\*" "$run\src\app" -Include *.cs, *.xaml, build.ps1
    Copy-Item "$PSScriptRoot\..\multflow.ico" "$run\src"

    $rsa = New-Object Security.Cryptography.RSACryptoServiceProvider 3072
    $rsa.PersistKeyInCsp = $false
    [IO.File]::WriteAllText("$run\key.xml", $rsa.ToXmlString($true))
    $mod = [Convert]::ToBase64String($rsa.ExportParameters($false).Modulus)

    # A seam that no longer matches the source stops the run instead of testing nothing.
    function Patch($file, $pattern, $with) {
        $path = "$run\src\app\$file"
        $code = [IO.File]::ReadAllText($path)
        if ($code -notmatch $pattern) { throw "no place for the test seam in ${file}: $pattern" }
        [IO.File]::WriteAllText($path, ($code -replace $pattern, $with))
    }
    $real = [regex]::Match([IO.File]::ReadAllText("$run\src\app\Updates.cs"), 'Modulus = "([^"]+)"').Groups[1].Value
    Patch 'Updates.cs' ([regex]::Escape($real)) $mod
    Patch 'Updates.cs' '"https://(api\.)?github\.com/' 'System.Environment.GetEnvironmentVariable("MF_API") + "'
    Patch 'Updates.cs' 'TimeSpan\.FromMinutes\(1\)' 'TimeSpan.FromSeconds(3)'
    Patch 'App.cs' 'const string (?=Instance)' 'static readonly string '
    Patch 'App.cs' '@"Local\\multflow-(\w+)"' '@"Local\mftest-$1" + System.Environment.GetEnvironmentVariable("MF_ID")'
    Patch 'App.cs' 'return importer != null \|\|' 'return System.IO.File.Exists(System.Environment.GetEnvironmentVariable("MF_BUSY")) || importer != null ||'
    # Proof that the quit event reached the app, whatever the app then does with it.
    Patch 'App.cs' '(public void Leave\(\)\s*\{)' '$1 File.AppendAllText(Path.Combine(Paths.Data, "quit-received"), "busy=" + state.Busy + "\n");'
    # What the balloon is given.
    Patch 'App.cs' 'icon\.ShowBalloonTip\(8000, "multflow", (.+?), WF\.ToolTipIcon\.None\);' 'var shown = $1; File.AppendAllText(Path.Combine(Paths.Data, "shown"), shown + "\n"); icon.ShowBalloonTip(8000, "multflow", shown, WF.ToolTipIcon.None);'
    & "$run\src\app\build.ps1" -Version 1.0.0 -Out "$run\out"
    Set-Content "$run\real-modulus" $real

    @'
using System; using System.IO;
class Fake {
    static int Main(string[] a) {
        var here = AppDomain.CurrentDomain.BaseDirectory;
        // No releases.json: exits non-zero, like a signed-out gh.
        if (a.Length > 1 && a[0] == "api") { Console.Write(File.ReadAllText(Path.Combine(here, "releases.json"))); return 0; }
        if (a.Length > 8 && a[1] == "download") {
            if (a[6].EndsWith(".exe")) {
                if (File.Exists(Path.Combine(here, "busy-on-download"))) File.WriteAllText(Environment.GetEnvironmentVariable("MF_BUSY"), "x");
                File.WriteAllText(Path.Combine(here, "setup-downloaded"), "x");
            }
            File.Copy(Path.Combine(here, a[6]), Path.Combine(a[8], a[6]));
            return 0;
        }
        File.WriteAllText(Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"), "started.txt"), string.Join("|", a));
        return 0;
    }
}
'@ | Set-Content "$run\fake.cs"
    & "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo "/out:$run\gh.exe" "$run\fake.cs"
    if ($LASTEXITCODE -ne 0) { throw 'the stand-in gh did not compile' }

    $listener = New-Object Net.Sockets.TcpListener ([Net.IPAddress]::Loopback), 0
    $listener.Start()
    $server = [PowerShell]::Create().AddScript({ param($listener)
        while ($true) {
            $client = $listener.AcceptTcpClient()
            $stream = $client.GetStream()
            $null = $stream.Read((New-Object byte[] 8192), 0, 8192)
            $reply = [Text.Encoding]::ASCII.GetBytes("HTTP/1.1 404 Not Found`r`nContent-Length: 0`r`nConnection: close`r`n`r`n")
            $stream.Write($reply, 0, $reply.Length)
            $client.Close()
        }
    }).AddArgument($listener)
    $null = $server.BeginInvoke()
    $env:MF_API = "http://127.0.0.1:$($listener.LocalEndpoint.Port)/"

    $names = if ($Only) { $Only -split ',' } else { $all }
    $children = foreach ($name in $names) {
        if ($all -notcontains $name) { throw "unknown scenario $name" }
        $p = Start-Process powershell -PassThru -NoNewWindow -RedirectStandardOutput "$run\$name.log" -RedirectStandardError "$run\$name.err" `
            -ArgumentList "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -Work `"$run`" -Scenario $name"
        $null = $p.Handle
        @{ name = $name; process = $p }
    }
    $bad = @()
    foreach ($child in $children) {
        $ended = $child.process.WaitForExit(150000)
        if (-not $ended) { & taskkill /T /F /PID $child.process.Id | Out-Null }
        "--- $($child.name)"
        $out = @(Get-Content "$run\$($child.name).log") + @(Get-Content "$run\$($child.name).err")
        $out
        # The last line proves it reached the end.
        if (-not $ended -or $child.process.ExitCode -ne 0 -or $out -notcontains 'done') { $bad += $child.name }
    }
    $listener.Stop()
    if ($bad) { "FAILED: $($bad -join ', ')"; exit 1 }
    "PASSED: $($names -join ', ')"
    exit 0
}

# ---- one scenario
$dir = "$Work\$Scenario"
New-Item -ItemType Directory -Force "$dir\home\local\multflow", "$dir\home\roaming", "$dir\bin" | Out-Null
$env:USERPROFILE = "$dir\home"; $env:LOCALAPPDATA = "$dir\home\local"; $env:APPDATA = "$dir\home\roaming"
$env:MF_BUSY = "$dir\busy"
$env:MF_ID = "-$(Split-Path $Work -Leaf)-$Scenario"
$env:PATH = "$dir\bin;$env:PATH"   # first, so a real gh is never asked
$exe = "$Work\out\multflow.exe"
$data = "$env:LOCALAPPDATA\multflow"
Copy-Item "$Work\gh.exe" "$dir\bin\gh.exe"

# A copy, so the loaded assembly does not lock the exe under test.
Copy-Item $exe "$dir\core.dll"
[Reflection.Assembly]::LoadFrom("$dir\core.dll") | Out-Null
$U = [Multflow.Updates]
$rsa = New-Object Security.Cryptography.RSACryptoServiceProvider
$rsa.PersistKeyInCsp = $false
$rsa.FromXmlString([IO.File]::ReadAllText("$Work\key.xml"))
$other = New-Object Security.Cryptography.RSACryptoServiceProvider 3072
$other.PersistKeyInCsp = $false
$mod = [Convert]::ToBase64String($rsa.ExportParameters($false).Modulus)

function Bytes($s) { ,[Text.Encoding]::UTF8.GetBytes($s) }
function Envelope($version, $sha, $key = $rsa) {
    $m = Bytes "{""version"":""$version"",""sha256"":""$sha""}"
    ,(Bytes ('{"manifest":"' + [Convert]::ToBase64String($m) + '","signature":"' +
        [Convert]::ToBase64String($key.SignData($m, 'SHA256')) + '"}'))
}
function Rel($tag, $draft = 'false', $assets = '{"name":"multflow-setup.exe"},{"name":"multflow-windows-update.json"}') {
    "{""tag_name"":""$tag"",""draft"":$draft,""assets"":[$assets]}"
}
# Release 1.0.1 in the stand-in gh. The setup is the stand-in itself: it writes started.txt.
function Publish($key = $rsa) {
    Copy-Item "$Work\gh.exe" "$dir\bin\multflow-setup.exe" -Force
    $hash = (Get-FileHash "$dir\bin\multflow-setup.exe" -Algorithm SHA256).Hash.ToLower()
    [IO.File]::WriteAllBytes("$dir\bin\multflow-windows-update.json", (Envelope '1.0.1' $hash $key))
    Set-Content "$dir\bin\releases.json" ('[' + (Rel 'windows-v1.0.1') + ']')
}
$apps = @()
function App($arguments = '--background') {
    $p = Start-Process $exe -ArgumentList $arguments -PassThru
    $null = $p.Handle
    $script:apps += $p
    $p
}
function Run($arguments) {
    $p = App $arguments
    if (-not $p.WaitForExit(45000)) { Stop-Process -Id $p.Id; return 'hung' }
    $p.ExitCode
}
function Until($test, $seconds = 30) {
    for ($i = 0; $i -lt $seconds * 5; $i++) { if (& $test) { return $true }; Start-Sleep -Milliseconds 200 }
    $false
}
function Text($file) { if (Test-Path $file) { [IO.File]::ReadAllText($file) } else { '' } }
function Downloads { (@(Get-ChildItem "$data\updates" -ErrorAction SilentlyContinue | ForEach-Object { $_.Name }) | Sort-Object) -join ',' }
function Ready { Until { (Text "$data\app.log") -match ' started' } }

try {
switch ($Scenario) {
'core' {
    function Accepts($envelope, $tag, $installed = '1.0.0', $modulus = $mod) {
        try { $U::Verify($envelope, $tag, $installed, $modulus) | Out-Null; $true }
        catch { if ($_.Exception.InnerException.Message -ne 'The update could not be verified.') { throw }; $false }
    }
    $sha = 'a' * 64
    $good = Envelope '1.0.1' $sha
    Check 'good manifest accepted' (Accepts $good 'windows-v1.0.1')
    $text = [Text.Encoding]::UTF8.GetString($good) | ConvertFrom-Json
    $changed = Bytes "{""version"":""1.0.1"",""sha256"":""$('b' * 64)""}"
    Check 'changed manifest' (-not (Accepts (Bytes ('{"manifest":"' + [Convert]::ToBase64String($changed) + '","signature":"' + $text.signature + '"}')) 'windows-v1.0.1'))
    $sig = [Convert]::FromBase64String($text.signature); $sig[0] = $sig[0] -bxor 1
    Check 'changed signature' (-not (Accepts (Bytes ('{"manifest":"' + $text.manifest + '","signature":"' + [Convert]::ToBase64String($sig) + '"}')) 'windows-v1.0.1'))
    Check 'other key' (-not (Accepts (Envelope '1.0.1' $sha $other) 'windows-v1.0.1'))
    Check 'built-in key refuses it' (-not (Accepts $good 'windows-v1.0.1' '1.0.0' (Get-Content "$Work\real-modulus")))
    Check 'older version' (-not (Accepts (Envelope '0.9.9' $sha) 'windows-v0.9.9'))
    Check 'equal version' (-not (Accepts (Envelope '1.0.0' $sha) 'windows-v1.0.0'))
    Check 'tag not matching' (-not (Accepts $good 'windows-v1.0.2'))
    Check 'upper case hash' (-not (Accepts (Envelope '1.0.1' ('A' * 64)) 'windows-v1.0.1'))
    Check 'garbage envelope' (-not (Accepts (Bytes 'not json {') 'windows-v1.0.1'))
    Check '1.0.10 over 1.0.9' ($U::Newer('1.0.10', '1.0.9') -and -not $U::Newer('1.0.9', '1.0.10'))
    $list = '[' + ((Rel 'windows-v1.0.9'), (Rel 'windows-v1.0.10'), (Rel 'windows-v2.0.0' 'true'),
        (Rel 'windows-v3.0.0' 'false' '{"name":"multflow-setup.exe"}'), (Rel 'v9.0.0'), (Rel 'windows-v1.0.11 & x') -join ',') + ']'
    Check 'picks the highest complete release' ($U::Pick($list) -eq 'windows-v1.0.10')
    Check 'empty list' ($null -eq $U::Pick('[]'))
    $threw = $false; try { $U::Pick('<html>') | Out-Null } catch { $threw = $true }
    Check 'garbage list is an error' $threw

    function Message($block) { try { & $block | Out-Null; 'no error' } catch { $_.Exception.InnerException.Message } }
    $said = Message { $U::Find('1.0.0', $mod) }
    Check "404 and a signed-out gh: $said" ($said -like '*gh auth login*')
    Publish
    $found = $U::Find('1.0.0', $mod)
    Check 'found 1.0.1 through gh after the 404' ($found.Version -eq '1.0.1' -and $found.ViaGh)
    Check 'up to date gives nothing' ($null -eq $U::Find('1.0.1', $mod))
    $held = $U::Download($found)
    # 0x80070020 is ERROR_SHARING_VIOLATION: any other failure does not count.
    function Shared($block) {
        try { & $block; $false }
        catch { $e = $_.Exception; while ($e.InnerException) { $e = $e.InnerException }; $e.HResult -eq -2147024864 }
    }
    $file = $held.Name
    Check 'held setup: write is a sharing violation' (Shared { [IO.File]::Open($file, 'Open', 'Write', 'ReadWrite,Delete').Dispose() })
    Check 'held setup: delete is a sharing violation' (Shared { [IO.File]::Delete($file) })
    Check 'held setup: rename is a sharing violation' (Shared { [IO.File]::Move($file, "$file.moved") })
    $p = $U::Launch($held); $held.Dispose()
    Check 'stand-in setup exits 0' ($p.WaitForExit(20000) -and $p.ExitCode -eq 0)
    $said = Text "$env:LOCALAPPDATA\started.txt"
    Check "and was started silently: $said" ($said -like '/VERYSILENT|/SUPPRESSMSGBOXES|/NORESTART|/LOG=*update.log')
    Add-Content "$dir\bin\multflow-setup.exe" 'tampered'
    $before = Downloads
    Check 'changed setup file refused' ((Message { $U::Download($found) }) -eq 'The update could not be verified.')
    Check "and its folder deleted ($before)" ((Downloads) -eq $before)
}
'quit' {
    Check 'quit with none running' ((Run '--quit') -eq 0)
    $app = App
    Check 'app is running' ((Ready) -and -not $app.HasExited)
    Set-Content $env:MF_BUSY 'x'
    Check 'quit while busy exits 1' ((Run '--quit') -eq 1)
    Check 'the quit event reached the busy app' ((Text "$data\quit-received") -match 'busy=True')
    Check 'and the app refused it' (-not $app.HasExited)
    Remove-Item $env:MF_BUSY
    Check 'quit when idle exits 0' ((Run '--quit') -eq 0)
    Check 'the event reached the idle app' ((Text "$data\quit-received") -match 'busy=False')
    Check 'and the app ended' ($app.WaitForExit(5000))
}
'note' {
    $app = App
    Check 'app is running' (Ready)
    Check 'note to the running app exits 0' ((Run '--note "Ready & <b>"') -eq 0)
    Check 'that text is shown' (Until { (Text "$data\shown") -ceq "Ready & <b>`n" } 10)
    Check 'quit' ((Run '--quit') -eq 0)
    Remove-Item "$data\shown" -ErrorAction SilentlyContinue
    $app = App '--note "Started by a note"'
    Check 'a note with none running starts the app and shows that text' (Until { (Text "$data\shown") -ceq "Started by a note`n" })
    Check 'and it stays' (-not $app.HasExited)
    Check 'quit it' ((Run '--quit') -eq 0)
}
'start' {
    New-Item -ItemType Directory -Force "$data\updates\seeded-old" | Out-Null
    Set-Content "$data\updates\seeded-old\multflow-setup.exe" 'old'
    Set-Content "$data\updating.txt" '1.0.0'   # as if this version was just installed
    $app = App
    Check 'start after an update says so' (Until { (Text "$data\shown") -ceq "multflow is now 1.0.0`n" })
    Check 'and clears the marker' (Until { -not (Test-Path "$data\updating.txt") } 5)
    Check 'and removes the old download' (-not (Test-Path "$data\updates\seeded-old"))
    Check 'quit' ((Run '--quit') -eq 0)
}
'install' {
    Publish
    $app = App
    Check 'the app installed on its own' (Until { Test-Path "$env:LOCALAPPDATA\started.txt" })
    Check 'and remembers the version' ((Text "$data\updating.txt") -eq '1.0.1')
    Check 'and does not exit by itself' (-not $app.HasExited)
    Check 'quit' ((Run '--quit') -eq 0)
}
{ $_ -in 'badsetup', 'badmanifest', 'busy' } {
    if ($Scenario -eq 'badmanifest') { Publish $other } else { Publish }
    if ($Scenario -eq 'badsetup') { Add-Content "$dir\bin\multflow-setup.exe" 'tampered' }
    if ($Scenario -eq 'busy') { Set-Content "$dir\bin\busy-on-download" 'x' }
    $app = App
    # First proof the app got as far as the point that must stop it.
    if ($Scenario -eq 'busy') {
        Check 'the setup was downloaded and the app became busy' (Until { (Test-Path "$dir\bin\setup-downloaded") -and (Test-Path $env:MF_BUSY) })
    } else {
        Check 'the app refused it as unverified' (Until { (Text "$data\app.log") -match 'could not be verified' })
    }
    Start-Sleep 5
    Check 'no setup process ran' (-not (Test-Path "$env:LOCALAPPDATA\started.txt"))
    Check 'no update marker' (-not (Test-Path "$data\updating.txt"))
    Check 'app still running' (-not $app.HasExited)
}
}
} finally { foreach ($p in $apps) { if (-not $p.HasExited) { Stop-Process -Id $p.Id } } }
if ($failed) { "$failed failed" }
'done'
exit [int]($failed -gt 0)
