# Copies the parts of this computer's Python 3.11 that multflow needs into a private, isolated folder.
param([Parameter(Mandatory = $true)][string]$Out, [string]$From)
$ErrorActionPreference = "Stop"
if (-not $From) { $From = & py -3.11 -c "import sys; print(sys.base_prefix)" }
if (-not $From -or -not (Test-Path -LiteralPath "$From\python311.dll")) { throw "No Python 3.11 found to bundle." }
$Out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)
if ((Test-Path -LiteralPath $Out) -and (Get-ChildItem -LiteralPath $Out -Force)) { throw "$Out is not empty." }
New-Item -ItemType Directory -Force -Path $Out | Out-Null

$root = "python.exe", "pythonw.exe", "python3.dll", "python311.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"
$dlls = "_bz2.pyd", "_ctypes.pyd", "_hashlib.pyd", "_lzma.pyd", "_queue.pyd", "_socket.pyd", "_ssl.pyd", "_uuid.pyd",
    "pyexpat.pyd", "select.pyd", "unicodedata.pyd", "libcrypto-3.dll", "libffi-8.dll", "libssl-3.dll"
foreach ($f in $root) { Copy-Item -LiteralPath "$From\$f" -Destination $Out }
foreach ($f in $dlls) { Copy-Item -LiteralPath "$From\DLLs\$f" -Destination $Out }

$lib = Join-Path $env:TEMP ("multflow-lib-" + [Guid]::NewGuid().ToString("N"))
try {
    robocopy "$From\Lib" $lib /E /NFL /NDL /NJH /NJS /XF *.pyc /XD __pycache__ site-packages test tests idle_test idlelib tkinter turtledemo ensurepip venv lib2to3 pydoc_data | Out-Null
    if ($LASTEXITCODE -ge 8) { throw "Copying the standard library failed." }
    # -s keeps this computer's folder names out of the compiled files
    & "$From\python.exe" -I -m compileall -qq -b --invalidation-mode unchecked-hash -s $lib $lib
    if ($LASTEXITCODE) { throw "Compiling the standard library failed." }
    & "$From\python.exe" -I -c "import sys,zipfile,pathlib; r=pathlib.Path(sys.argv[1]); z=zipfile.ZipFile(sys.argv[2],'w',zipfile.ZIP_DEFLATED); [z.write(p,p.relative_to(r).as_posix()) for p in sorted(r.rglob('*.pyc'))]; z.close()" $lib "$Out\python311.zip"
    if ($LASTEXITCODE) { throw "Zipping the standard library failed." }
} finally {
    if (Test-Path -LiteralPath $lib) { [IO.Directory]::Delete($lib, $true) }
}
# a ._pth file makes Python ignore the registry, PYTHONPATH and any other installed Python
Set-Content -LiteralPath "$Out\python311._pth" -Encoding Ascii -Value "python311.zip", "."

& "$Out\python.exe" -I -X utf8 -c "import shutil,json,base64,hashlib,ipaddress,re,socket,ssl,threading,unicodedata,urllib.parse,zlib,concurrent.futures,contextlib,errno,functools,os,signal,stat,subprocess,sys,tempfile,time,ctypes,msvcrt,uuid,plistlib,shlex,importlib.util,pathlib; [''.encode(c) for c in ('idna','cp437','mbcs')]; plistlib.loads(plistlib.dumps({}))"
if ($LASTEXITCODE) { throw "The bundled Python does not work." }
