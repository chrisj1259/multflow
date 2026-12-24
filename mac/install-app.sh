#!/bin/zsh
# Install or update FileFlow for this user: scripts, LaunchAgent and app.
# Needs config.json first (see config.example.json). Replaced files go to a backup folder.
set -eu
cd "${0:A:h}"
app="$HOME/Applications/FileFlow.app"
bin="$HOME/.local/bin"
agents="$HOME/Library/LaunchAgents"
label=local.fileflow.sync
backup="$HOME/Library/Application Support/FileFlow/backup-$(date +%Y%m%d-%H%M%S)"
/usr/bin/python3 -I resolve-proxy-sync.py --active >/dev/null   # stops here if the settings are bad
if pgrep -f "$app/Contents/MacOS/applet" >/dev/null; then
    print -u2 'Close FileFlow before installing.'
    exit 1
fi
mkdir -p "$HOME/Applications" "$bin" "$agents" "$backup"

# Build everything that can fail before touching the running sync.
new="$(mktemp -d)"
osacompile -o "$new/FileFlow.app" FileFlow.applescript
plutil -replace CFBundleIdentifier -string local.fileflow.app "$new/FileFlow.app/Contents/Info.plist"
# Our icon. Assets.car holds the default script icon and would win over it.
cp FileFlow.icns "$new/FileFlow.app/Contents/Resources/applet.icns"
rm -f "$new/FileFlow.app/Contents/Resources/Assets.car"
plutil -remove CFBundleIconName "$new/FileFlow.app/Contents/Info.plist" 2>/dev/null || true
plutil -replace LSUIElement -bool true "$new/FileFlow.app/Contents/Info.plist"   # no Dock icon for a notification
codesign --force --sign - "$new/FileFlow.app"
codesign --verify "$new/FileFlow.app"
cp "$label.plist" "$new/"
plutil -replace ProgramArguments -json '[]' "$new/$label.plist"
plutil -insert ProgramArguments.0 -string "$bin/resolvemedia-mount.sh" "$new/$label.plist"

# Stop every agent that runs this sync, whatever its label, so two never run side by side.
for plist in "$agents"/*.plist(N); do
    grep -q '/resolvemedia-mount\.sh<' "$plist" || continue
    launchctl bootout "gui/$UID/$(plutil -extract Label raw "$plist")" 2>/dev/null || true
    mv "$plist" "$backup/"
done
for script in resolve-proxy-sync.py resolvemedia-mount.sh; do
    [[ ! -e "$bin/$script" ]] || cp -p "$bin/$script" "$backup/"
    install -m 755 "$script" "$bin/$script"
done
[[ ! -e "$app" ]] || mv "$app" "$backup/"

mv "$new/FileFlow.app" "$app"
mv "$new/$label.plist" "$agents/"
for try in {1..30}; do   # a stopping agent needs a moment to leave
    launchctl bootstrap "gui/$UID" "$agents/$label.plist" 2>/dev/null && break
    (( try < 30 )) || { print -u2 "Could not start the sync. Previous files: $backup"; exit 1 }
    sleep 1
done
print "Installed. Previous files: $backup"
