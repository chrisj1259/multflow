#!/bin/zsh
# Build the Windows installer on a Windows PC over SSH, sign its update manifest here, and check both.
# Usage: release.sh <version> <build PC, an SSH name> <signing key .pem> <output folder>
# The key never leaves this computer. Publishing is a separate step: see docs/releasing-windows.md.
set -eu
setopt pipefail
version="${1:?version, for example 1.0.0}" pc="${2:?SSH name of the build PC}" key="${3:?signing key}" out="${4:?output folder}"
if [[ ! "$version" =~ '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$' ]]; then
    print -u2 'The release version must have three numeric components.'
    exit 1
fi
key="${key:A}" out="${out:A}"
cd "${0:A:h}/.."
modulus="$(openssl rsa -in "$key" -noout -modulus | cut -d= -f2 | xxd -r -p | base64 | tr -d '\n')"
# An app built with another key could never update itself.
grep -qF "$modulus" windows-editor/app/Updates.cs || { print -u2 'Updates.cs holds another public key.'; exit 1 }
mkdir -p "$out"
build="multflow-build-$$"
remote="AppData/Local/Temp/$build"
ssh "$pc" "mkdir %LOCALAPPDATA%\\Temp\\$build" < /dev/null
trap 'ssh "$pc" "rmdir /s /q %LOCALAPPDATA%\\Temp\\$build" < /dev/null' EXIT
COPYFILE_DISABLE=1 tar cf - mac/resolve-proxy-sync.py mac/card-import.py windows-editor LICENSE |
    ssh "$pc" "tar xf - -C %LOCALAPPDATA%\\Temp\\$build"
ssh "$pc" "cd /d %LOCALAPPDATA%\\Temp\\$build && powershell -NoProfile -ExecutionPolicy Bypass -File windows-editor\\installer\\build.ps1 -Version $version -Out out" < /dev/null
scp -q "$pc:$remote/out/multflow-setup.exe" "$out/"
manifest="{\"version\":\"$version\",\"sha256\":\"$(shasum -a 256 "$out/multflow-setup.exe" | cut -d' ' -f1)\"}"
signature="$(print -rn -- "$manifest" | openssl dgst -sha256 -sign "$key" | base64 | tr -d '\n')"
print -r -- "{\"manifest\":\"$(print -rn -- "$manifest" | base64 | tr -d '\n')\",\"signature\":\"$signature\"}" > "$out/multflow-windows-update.json"
print "Built $out/multflow-setup.exe"
