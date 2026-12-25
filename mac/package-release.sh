#!/bin/zsh
set -eu
version="${1:?Pass the release version (for example 1.0.0)}"
output="${2:A}"
if [[ ! "$version" =~ '^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$' ]]; then
    print -u2 'The release version must have three numeric components.'
    exit 1
fi
cd "${0:A:h}"
mkdir -p "$output"
staging="$(mktemp -d)"
trap 'rm -r -- "$staging"' EXIT
payload="$staging/Install multflow"
mkdir "$payload"
MULTFLOW_UPDATE_PUBLIC_KEY="$(swift ../tools/sign-mac-release.swift public-key)"
export MULTFLOW_UPDATE_PUBLIC_KEY
./build-app.sh "$payload/multflow.app" "$version" universal
cp Install-multflow.command install-app.sh card-import.py resolve-proxy-sync.py \
    resolvemedia-mount.sh local.multflow.app.plist local.multflow.sync.plist "$payload/"
/usr/bin/ditto -c -k --keepParent "$payload" "$staging/multflow-macos.zip"
swift ../tools/sign-mac-release.swift "$staging/multflow-macos.zip" "$version" "$staging/multflow-macos-update.json"
mv "$staging/multflow-macos.zip" "$staging/multflow-macos-update.json" "$output/"
