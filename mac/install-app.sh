#!/bin/zsh
# Install or update multflow for this user: scripts, LaunchAgents and the menu bar app.
# Needs config.json first (see config.example.json). Replaced files go to a backup folder.
set -eu
cd "${0:A:h}"
app="$HOME/Applications/multflow.app"
bin="$HOME/.local/bin"
agents="$HOME/Library/LaunchAgents"
label=local.multflow.sync
menu=local.multflow.app
backup="$HOME/Library/Application Support/multflow/backup-$(date +%Y%m%d-%H%M%S)"
/usr/bin/python3 -I resolve-proxy-sync.py --active >/dev/null   # stops here if the settings are bad
idle() {
    if pgrep -f "$app/Contents/MacOS/applet" >/dev/null || pgrep -f "$bin/card-import.py --import" >/dev/null ||
       pgrep -f "$bin/resolve-proxy-sync.py --finish" >/dev/null; then
        print -u2 'multflow is busy. Let it finish, then install again.'
        exit 1
    fi
}
idle
mkdir -p "$HOME/Applications" "$bin" "$agents" "$backup"

# Build everything that can fail before touching the running sync.
new="$(mktemp -d)"
mkdir -p "$new/multflow.app/Contents/MacOS" "$new/multflow.app/Contents/Resources"
swiftc -O -parse-as-library -swift-version 5 -target "$(uname -m)-apple-macos14.0" \
    -o "$new/multflow.app/Contents/MacOS/multflow" *.swift
cp multflow.icns "$new/multflow.app/Contents/Resources/"
plutil -create xml1 "$new/multflow.app/Contents/Info.plist"
for key value in \
    CFBundleIdentifier local.multflow.app CFBundleName multflow CFBundleExecutable multflow \
    CFBundleIconFile multflow CFBundlePackageType APPL CFBundleShortVersionString 1.0 CFBundleVersion 1 \
    LSMinimumSystemVersion 14.0 \
    NSRemovableVolumesUsageDescription 'multflow copies footage from your camera cards.' \
    NSNetworkVolumesUsageDescription 'multflow checks that the shared media folder is connected.'; do
    plutil -insert "$key" -string "$value" "$new/multflow.app/Contents/Info.plist"
done
plutil -insert LSUIElement -bool true "$new/multflow.app/Contents/Info.plist"   # menu bar only, no Dock icon
codesign --force --sign - "$new/multflow.app"
codesign --verify "$new/multflow.app"
cp "$label.plist" "$menu.plist" "$new/"
plutil -replace ProgramArguments -json '[]' "$new/$menu.plist"
plutil -insert ProgramArguments.0 -string "$app/Contents/MacOS/multflow" "$new/$menu.plist"
plutil -replace ProgramArguments -json '[]' "$new/$label.plist"
plutil -insert ProgramArguments.0 -string "$bin/resolvemedia-mount.sh" "$new/$label.plist"

idle   # building takes a while: something may have started since
[[ ! -e "$agents/$menu.plist" ]] || cp -p "$agents/$menu.plist" "$backup/"

# Stop every agent that runs this sync, whatever its label, so two never run side by side.
for plist in "$agents"/*.plist(N); do
    grep -q '/resolvemedia-mount\.sh<' "$plist" || continue
    launchctl bootout "gui/$UID/$(plutil -extract Label raw "$plist")" 2>/dev/null || true
    mv "$plist" "$backup/"
done
launchctl bootout "gui/$UID/$menu" 2>/dev/null || true
pkill -f "$app/Contents/MacOS/multflow" || true   # a copy opened by hand
for script in resolve-proxy-sync.py card-import.py resolvemedia-mount.sh; do
    [[ ! -e "$bin/$script" ]] || cp -p "$bin/$script" "$backup/"
    install -m 755 "$script" "$bin/$script"
done
[[ ! -e "$app" ]] || mv "$app" "$backup/"

mv "$new/multflow.app" "$app"
mv "$new/$label.plist" "$new/$menu.plist" "$agents/"
for agent in "$label" "$menu"; do
    for try in {1..30}; do   # a stopping agent needs a moment to leave
        launchctl bootstrap "gui/$UID" "$agents/$agent.plist" 2>/dev/null && break
        (( try < 30 )) || { print -u2 "Could not start $agent. Previous files: $backup"; exit 1 }
        sleep 1
    done
done
print "Installed. Previous files: $backup"
