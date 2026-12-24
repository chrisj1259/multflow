# False while something still has the file open for writing.
function Test-NoWriter([string]$path) {
    try { [IO.File]::Open($path, 'Open', 'Read', 'Read').Dispose(); $true } catch [IO.IOException] { $false }
}
# True when another video in the folder has the same base name, so both would use one proxy file.
function Test-SameName($file) {
    @([IO.Directory]::GetFiles($file.DirectoryName, "$($file.BaseName).*") |
        ? { $_ -match '\.(mp4|mov|mxf|m4v|mts|avi)$' -and [IO.Path]::GetFileNameWithoutExtension($_) -eq $file.BaseName }).Count -gt 1
}
# First scan baselines the archive. Track subsequent additions until a proxy exists.
function Get-NewUploads([string]$video, [string]$index, [switch]$DryRun) {
    $initial = -not (Test-Path -LiteralPath $index)
    $previous = @{}
    $lines = @()
    if (-not $initial) {
        $lines = [IO.File]::ReadAllLines($index)
        foreach ($line in $lines) {
            $path, $signature = $line.Split("`t")
            $previous[$path] = $signature
        }
    }
    $rows = New-Object 'Collections.Generic.List[string]'
    foreach ($file in ([IO.DirectoryInfo]$video).EnumerateFiles('*', 'AllDirectories')) {
        $path = $file.FullName
        if ($file.Extension -notmatch '^\.(mp4|mov|mxf|m4v|mts|avi)$' -or
            $path -match '\\(Proxy|ProxyMedia|CacheClip|\.resolve-backups)\\' -or
            $file.Name.StartsWith('.')) { continue }
        $sig = "$($file.Length):$($file.LastWriteTimeUtc.Ticks)"
        if ($initial -or $previous[$path] -eq 'done') {
            $sig = 'done'
        } elseif ($previous[$path] -eq $sig -and $file.Length -gt 0) {
            $proxy = Join-Path $file.DirectoryName ("Proxy\" + $file.BaseName + ".mov")
            if (Test-Path -LiteralPath $proxy) {
                $sig = 'done'
                if (Test-SameName $file) { $path }   # that proxy may belong to the other one: let the job report it
            } elseif (Test-NoWriter $path) {
                # Same size and timestamp twice, and no writer still holding the file.
                $path
            }
        }
        $rows.Add("$path`t$sig")
    }
    if (-not $DryRun -and -not $initial -and ($lines -join "`n").Equals(($rows -join "`n"))) {
        [IO.File]::SetLastWriteTimeUtc($index, [DateTime]::UtcNow)   # keep the scan time without rewriting the list
    } elseif (-not $DryRun) {
        [IO.File]::WriteAllLines("$index.part", $rows.ToArray())
        Move-Item -Force -LiteralPath "$index.part" -Destination $index
    }
}
