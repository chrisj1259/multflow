# Builds multflow-setup.exe: build.ps1 -Version 1.0.0 -Out <folder>
param([Parameter(Mandatory = $true)][ValidatePattern('^\d+\.\d+\.\d+$')][string]$Version,
    [Parameter(Mandatory = $true)][string]$Out)
$ErrorActionPreference = "Stop"
$Out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)
New-Item -ItemType Directory -Force -Path $Out | Out-Null
$editor = Split-Path $PSScriptRoot
$repo = Split-Path $editor
$iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
if (-not (Test-Path -LiteralPath $iscc)) { throw "Inno Setup 6 is not installed." }
# beside the output, not in %TEMP%: that can be a short path such as EDITOR~1, which the app build's cleanup cannot remove
$stage = Join-Path $Out ("stage-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $stage | Out-Null
try {
    & "$editor\app\build.ps1" -Version $Version -Out $stage
    if (-not (Test-Path -LiteralPath "$stage\multflow.exe")) { throw "The app did not build." }
    Copy-Item -LiteralPath "$repo\mac\resolve-proxy-sync.py", "$repo\mac\card-import.py", "$repo\LICENSE",
        "$editor\multflow.ico", "$PSScriptRoot\multflow.cmd" -Destination $stage
    & "$PSScriptRoot\bundle-python.ps1" -Out "$stage\python"
    & $iscc /Qp "/DAppVersion=$Version" "/DStage=$stage" "/O$Out" "$PSScriptRoot\multflow.iss"
    if ($LASTEXITCODE) { throw "Inno Setup failed." }
} finally {
    [IO.Directory]::Delete($stage, $true)
}
$setup = Get-Item -LiteralPath "$Out\multflow-setup.exe"
"{0} {1:N1} MB" -f $setup.FullName, ($setup.Length / 1MB)
