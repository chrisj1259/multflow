# Tests Updates.cs, --quit and --note. Builds a copy of the app with its own mutex and event names,
# so a running multflow is left alone. Works only inside -Work.
#   powershell -ExecutionPolicy Bypass -File app\test-updates.ps1 -Work $env:TEMP\mf-test
param([Parameter(Mandatory=$true)][string]$Work)
$ErrorActionPreference = 'Stop'
$failed = 0
function Check($name, $ok) { if ($ok) { "ok   $name" } else { "FAIL $name"; $script:failed++ } }

New-Item -ItemType Directory -Force $Work | Out-Null
$Work = (Resolve-Path $Work).Path
foreach ($d in 'src\app', 'out', 'home\local', 'home\roaming', 'feed', 'bin', 'ghconfig') {
    New-Item -ItemType Directory -Force "$Work\$d" | Out-Null
}
$env:USERPROFILE = "$Work\home"; $env:LOCALAPPDATA = "$Work\home\local"; $env:APPDATA = "$Work\home\roaming"
$env:GH_CONFIG_DIR = "$Work\ghconfig"; $env:GH_TOKEN = ''; $env:GITHUB_TOKEN = ''
$env:MF_BUSY = "$Work\busy"

$rsa = New-Object Security.Cryptography.RSACryptoServiceProvider 3072
$rsa.PersistKeyInCsp = $false
$other = New-Object Security.Cryptography.RSACryptoServiceProvider 3072
$other.PersistKeyInCsp = $false
$mod = [Convert]::ToBase64String($rsa.ExportParameters($false).Modulus)
Copy-Item "$PSScriptRoot\*" "$Work\src\app" -Include *.cs, *.xaml, build.ps1 -Force
Copy-Item "$PSScriptRoot\..\multflow.ico" "$Work\src" -Force
$code = [IO.File]::ReadAllText("$Work\src\app\App.cs")
$code = $code.Replace('Local\multflow-', 'Local\mftest-').Replace('return importer != null ||',
    'return System.IO.File.Exists(System.Environment.GetEnvironmentVariable("MF_BUSY") ?? "") || importer != null ||')
[IO.File]::WriteAllText("$Work\src\app\App.cs", $code)
# The app under test trusts the throwaway key, so its own check can run.
$code = [IO.File]::ReadAllText("$Work\src\app\Updates.cs")
$real = [regex]::Match($code, 'Modulus = "([^"]+)"').Groups[1].Value
[IO.File]::WriteAllText("$Work\src\app\Updates.cs", $code.Replace($real, $mod))
& "$Work\src\app\build.ps1" -Version 1.0.0 -Out "$Work\out"
$exe = "$Work\out\multflow.exe"
# A copy, so the loaded assembly does not lock the exe under test.
Copy-Item $exe "$Work\core.dll" -Force
[Reflection.Assembly]::LoadFrom("$Work\core.dll") | Out-Null
$U = [Multflow.Updates]

# ---- the core, with a throwaway key
function Bytes($s) { ,[Text.Encoding]::UTF8.GetBytes($s) }
function Envelope($version, $sha, $key = $rsa) {
    $m = Bytes "{""version"":""$version"",""sha256"":""$sha""}"
    ,(Bytes ('{"manifest":"' + [Convert]::ToBase64String($m) + '","signature":"' +
        [Convert]::ToBase64String($key.SignData($m, 'SHA256')) + '"}'))
}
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
Check 'built-in key refuses it' (-not (Accepts $good 'windows-v1.0.1' '1.0.0' $real))
Check 'older version' (-not (Accepts (Envelope '0.9.9' $sha) 'windows-v0.9.9'))
Check 'equal version' (-not (Accepts (Envelope '1.0.0' $sha) 'windows-v1.0.0'))
Check 'tag not matching' (-not (Accepts $good 'windows-v1.0.2'))
Check 'upper case hash' (-not (Accepts (Envelope '1.0.1' ('A' * 64)) 'windows-v1.0.1'))
Check 'garbage envelope' (-not (Accepts (Bytes 'not json {') 'windows-v1.0.1'))
Check '1.0.10 over 1.0.9' ($U::Newer('1.0.10', '1.0.9') -and -not $U::Newer('1.0.9', '1.0.10'))

function Rel($tag, $draft = 'false', $assets = '{"name":"multflow-setup.exe"},{"name":"multflow-windows-update.json"}') {
    "{""tag_name"":""$tag"",""draft"":$draft,""assets"":[$assets]}"
}
$list = '[' + ((Rel 'windows-v1.0.9'), (Rel 'windows-v1.0.10'), (Rel 'windows-v2.0.0' 'true'),
    (Rel 'windows-v3.0.0' 'false' '{"name":"multflow-setup.exe"}'), (Rel 'v9.0.0'), (Rel 'windows-v1.0.11 & x') -join ',') + ']'
Check 'picks the highest complete release' ($U::Pick($list) -eq 'windows-v1.0.10')
Check 'empty list' ($null -eq $U::Pick('[]'))
$threw = $false; try { $U::Pick('<html>') | Out-Null } catch { $threw = $true }
Check 'garbage list is an error' $threw

# ---- the whole path: real GitHub request, then a stand-in gh, then a stand-in setup
@'
using System; using System.IO;
class Fake {
    static int Main(string[] a) {
        var here = AppDomain.CurrentDomain.BaseDirectory;
        if (a.Length > 1 && a[0] == "api") { Console.Write(File.ReadAllText(Path.Combine(here, "releases.json"))); return 0; }
        if (a.Length > 8 && a[1] == "download") { File.Copy(Path.Combine(here, a[6]), Path.Combine(a[8], a[6])); return 0; }
        File.WriteAllText(Path.Combine(Environment.GetEnvironmentVariable("LOCALAPPDATA"), "started.txt"), string.Join("|", a));
        return 0;
    }
}
'@ | Set-Content "$Work\fake.cs"
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo "/out:$Work\bin\gh.exe" "$Work\fake.cs"

function Message($block) { try { & $block | Out-Null; 'no error' } catch { $_.Exception.InnerException.Message } }
$said = Message { $U::Find('1.0.0', $mod) }
Check "real request, no usable gh: $said" ($said -like '*gh auth login*')

Copy-Item "$Work\bin\gh.exe" "$Work\feed\multflow-setup.exe" -Force
$hash = (Get-FileHash "$Work\feed\multflow-setup.exe" -Algorithm SHA256).Hash.ToLower()
[IO.File]::WriteAllBytes("$Work\bin\multflow-windows-update.json", (Envelope '1.0.1' $hash))
Copy-Item "$Work\feed\multflow-setup.exe" "$Work\bin\multflow-setup.exe" -Force
Set-Content "$Work\bin\releases.json" ('[' + (Rel 'windows-v1.0.1') + ']')
$path = $env:PATH; $env:PATH = "$Work\bin;$path"
$found = $U::Find('1.0.0', $mod)
Check 'found 1.0.1 through gh after the real 404' ($found.Version -eq '1.0.1' -and $found.ViaGh)
Check 'up to date gives nothing' ($null -eq $U::Find('1.0.1', $mod))
$held = $U::Download($found)
$locked = $false; try { [IO.File]::WriteAllText($held.Name, 'x') } catch { $locked = $true }
Check 'verified setup cannot be swapped' $locked
$p = $U::Launch($held); $held.Dispose(); $p.WaitForExit()
$args1 = Get-Content "$env:LOCALAPPDATA\started.txt" -ErrorAction SilentlyContinue
Check "stand-in setup started: $args1" ($args1 -like '/VERYSILENT|/SUPPRESSMSGBOXES|/NORESTART|/LOG=*update.log')
Add-Content "$Work\bin\multflow-setup.exe" 'tampered'
$before = @(Get-ChildItem "$env:LOCALAPPDATA\multflow\updates").Count
Check 'changed setup file refused' ((Message { $U::Download($found) }) -eq 'The update could not be verified.')
Check 'and deleted' (@(Get-ChildItem "$env:LOCALAPPDATA\multflow\updates").Count -eq $before)
$env:PATH = $path

# ---- --quit and --note
function Run($arguments) {
    $p = Start-Process $exe -ArgumentList $arguments -PassThru
    $null = $p.Handle
    if (-not $p.WaitForExit(45000)) { Stop-Process -Id $p.Id; return 'hung' }
    $p.ExitCode
}
Check 'quit with none running' ((Run '--quit') -eq 0)
$app = Start-Process $exe -ArgumentList '--background' -PassThru
try {
    Start-Sleep 4
    Check 'app is running' (-not $app.HasExited)
    Check 'note to the running app exits 0' ((Run '--note "Ready & <b>"') -eq 0)
    Start-Sleep 2
    Check 'note taken' (@(Get-ChildItem "$env:LOCALAPPDATA\multflow\notes").Count -eq 0)
    Set-Content $env:MF_BUSY 'x'
    Check 'quit while busy exits 1' ((Run '--quit') -eq 1)
    Check 'and the app stays' (-not $app.HasExited)
    Remove-Item $env:MF_BUSY
    Check 'quit when idle exits 0' ((Run '--quit') -eq 0)
    Check 'and the app ended' ($app.WaitForExit(2000))
} finally { if (-not $app.HasExited) { Stop-Process -Id $app.Id } }
$app = Start-Process $exe -ArgumentList '--note "Started by a note"' -PassThru
try {
    Start-Sleep 4
    Check 'note with none running starts the app' (-not $app.HasExited)
    Check 'and shows it' (@(Get-ChildItem "$env:LOCALAPPDATA\multflow\notes").Count -eq 0)
    Check 'quit it' ((Run '--quit') -eq 0)
} finally { if (-not $app.HasExited) { Stop-Process -Id $app.Id } }

# ---- the app's own check, a minute after start: download, verify, start the setup
Copy-Item "$Work\feed\multflow-setup.exe" "$Work\bin\multflow-setup.exe" -Force
Remove-Item "$env:LOCALAPPDATA\started.txt"
$env:PATH = "$Work\bin;$path"
$app = Start-Process $exe -ArgumentList '--background' -PassThru
try {
    for ($i = 0; $i -lt 90 -and -not (Test-Path "$env:LOCALAPPDATA\started.txt"); $i++) { Start-Sleep 1 }
    Check 'the app installed on its own' (Test-Path "$env:LOCALAPPDATA\started.txt")
    Check 'and remembers the version' ((Get-Content "$env:LOCALAPPDATA\multflow\updating.txt") -eq '1.0.1')
    Check 'and does not exit by itself' (-not $app.HasExited)
    Check 'quit' ((Run '--quit') -eq 0)
    # As if the installed version were this one.
    Set-Content "$env:LOCALAPPDATA\multflow\updating.txt" '1.0.0'
    $app = Start-Process $exe -ArgumentList '--background' -PassThru
    Start-Sleep 5
    Check 'start after an update clears the marker' (-not (Test-Path "$env:LOCALAPPDATA\multflow\updating.txt"))
    Check 'and old downloads' (@(Get-ChildItem "$env:LOCALAPPDATA\multflow\updates").Count -eq 0)
    Check 'quit again' ((Run '--quit') -eq 0)
} finally { if (-not $app.HasExited) { Stop-Process -Id $app.Id }; $env:PATH = $path }

if (Test-Path "$env:LOCALAPPDATA\multflow\app.log") { '--- app.log'; Get-Content "$env:LOCALAPPDATA\multflow\app.log" -Tail 8 }
"$failed failed"
exit $failed
