$ErrorActionPreference = 'Stop'
. "$PSScriptRoot\ingest.ps1"
$testRoot = Join-Path $PSScriptRoot ([guid]::NewGuid().ToString())
$video = Join-Path $testRoot 'video'
$index = Join-Path $testRoot 'index.tsv'
$clip = Join-Path $video 'new.MP4'
New-Item -ItemType Directory "$video\Proxy" | Out-Null
try {
    Set-Content "$video\old.mp4" 'archive'
    function Check([int]$expected) {
        $ready = @(Get-NewUploads $video $index)
        if ($ready.Count -ne $expected -or ($expected -and $ready[0] -ne $clip)) { throw "Unexpected queue: $ready" }
    }
    Check 0
    Set-Content "$video\Proxy\x.mov" 'proxy'
    Set-Content $clip 'start'
    Check 0
    Add-Content $clip 'more'
    Check 0
    $writer = [IO.File]::Open($clip, 'Open', 'Write', 'Read')
    try { Check 0 } finally { $writer.Dispose() }
    Check 1
    Check 1
    Set-Content "$video\Proxy\new.mov" 'finished'
    Check 0
    'PASS'
} finally {
    [IO.Directory]::Delete($testRoot, $true)
}
