# Settings of this PC, from config.json next to this file (config.example.json shows the format).
function Read-Config {
  $file = Join-Path $PSScriptRoot "config.json"
  try {
    if (-not (Test-Path -LiteralPath $file)) { throw "the file is missing; copy config.example.json and fill it in" }
    $c = [IO.File]::ReadAllText($file) | ConvertFrom-Json
    foreach ($key in "mediaRoot", "videoFolder", "stateFolder") {
      if ($c.$key -isnot [string] -or $c.$key -notmatch '^[A-Za-z]:\\') { throw "$key must be a full path like D:\\Media" }
      $c.$key = $c.$key.TrimEnd('\')
    }
    foreach ($key in "mediaRoot", "videoFolder") {
      if (-not (Test-Path -LiteralPath "$($c.$key)\" -PathType Container)) { throw "$key does not exist: $($c.$key)" }
    }
    if (-not $c.videoFolder.StartsWith("$($c.mediaRoot)\", 'OrdinalIgnoreCase')) { throw "videoFolder must be inside mediaRoot" }
    $c.backupFolders = @($c.backupFolders | ? { $_ })
    if ($c.backupFolders -notmatch '^[A-Za-z]:\\') { throw "every entry of backupFolders must be a full path" }
    if ($c.movedFolder -and -not ($c.movedFolder.from -and $c.movedFolder.to)) { throw "movedFolder needs both from and to" }
    $tools = @{}
    foreach ($name in "ffmpeg", "ffprobe", "zstd") {
      $places = if ($c.toolsFolder) { "$($c.toolsFolder)\$name.exe" }
                else { (Get-Command "$name.exe" -EA 0 | select -First 1).Source; "$env:LOCALAPPDATA\Microsoft\WinGet\Links\$name.exe" }
      $tools[$name] = $places | ? { $_ -and (Test-Path -LiteralPath $_) } | select -First 1
      if (-not $tools[$name]) { throw "$name.exe not found; install it or set toolsFolder" }
    }
    $c | Add-Member tools $tools -PassThru
  } catch {
    [Console]::Error.WriteLine("multflow stopped, nothing was changed. ${file}: $_")
    exit 1
  }
}
