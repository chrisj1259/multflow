# Reports whether Resolve on this PC still translates the editing computer's folder names. Read only.
# Resolve keeps the list in two files and rewrites the first from the second when preferences are saved.
param([string]$Preferences = "$env:APPDATA\Blackmagic Design\DaVinci Resolve\Preferences")
$ErrorActionPreference = "Stop"
. "$PSScriptRoot\config.ps1"
$expected = [ordered]@{}
foreach ($row in (Read-Config).mappings.PSObject.Properties) { $expected[$row.Name] = $row.Value }
if (-not $expected.Count) { "config.json has no mappings to check"; exit 1 }
$files = [ordered]@{
  "config.dat"   = '^Site\.1\.FS\.(?<n>\d+)\.(?<key>Root|MappedRoot) = (?<value>.*)$'
  ".config.data" = '^IoFs(?<key>Mount|MappedMount)_(?<n>\d+) = (?<value>.*)$'
}
$missing = 0
foreach ($name in $files.Keys) {
  $file = Join-Path $Preferences $name
  $from = @{}; $to = @{}
  if (Test-Path -LiteralPath $file) {
    foreach ($line in [IO.File]::ReadAllLines($file)) {
      if ($line -notmatch $files[$name]) { continue }
      if ($Matches.key -like "Mapped*") { $to[$Matches.n] = $Matches.value.Trim() } else { $from[$Matches.n] = $Matches.value.Trim() }
    }
  }
  foreach ($path in $expected.Keys) {
    $ok = $from.Keys | ? { $from[$_] -eq $path -and $to[$_] -ceq $expected[$path] }
    if (-not $ok) { $missing++ }
    "$(if ($ok) { 'ok     ' } else { 'MISSING' }) $name : $path -> $($expected[$path])"
  }
}
exit [int]($missing -gt 0)
