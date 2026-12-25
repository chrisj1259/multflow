#!/bin/zsh
# Build a local app by default, or a universal release app when requested.
set -eu
app="${1:A}"
version="${2:-1.0}"
mode="${3:-native}"
cd "${0:A:h}"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
binary="$app/Contents/MacOS/multflow"
build() {
    swiftc -O -parse-as-library -swift-version 5 -target "$1-apple-macos14.0" -o "$2" *.swift
}
if [[ "$mode" == universal ]]; then
    scratch="$(mktemp -d)"
    trap 'rm -r -- "$scratch"' EXIT
    build arm64 "$scratch/arm64"
    build x86_64 "$scratch/x86_64"
    lipo -create "$scratch/arm64" "$scratch/x86_64" -output "$binary"
else
    build "$(uname -m)" "$binary"
fi
cp multflow.icns "$app/Contents/Resources/"
info="$app/Contents/Info.plist"
plutil -create xml1 "$info"
for key value in \
    CFBundleIdentifier local.multflow.app CFBundleName multflow CFBundleExecutable multflow \
    CFBundleIconFile multflow CFBundlePackageType APPL CFBundleShortVersionString "$version" \
    CFBundleVersion "$version" LSMinimumSystemVersion 14.0 \
    NSRemovableVolumesUsageDescription 'multflow copies footage from your camera cards.' \
    NSNetworkVolumesUsageDescription 'multflow checks that the shared media folder is connected.'; do
    plutil -insert "$key" -string "$value" "$info"
done
plutil -insert LSUIElement -bool true "$info"
if [[ -n ${MULTFLOW_UPDATE_PUBLIC_KEY:-} ]]; then
    plutil -insert MultflowUpdatePublicKey -string "$MULTFLOW_UPDATE_PUBLIC_KEY" "$info"
fi
codesign --force --sign - "$app"
codesign --verify --strict "$app"
