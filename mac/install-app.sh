#!/bin/zsh
# Install or update multflow for this user: scripts, LaunchAgents and the menu bar app.
# Replaced files go to a backup folder. Connection settings can be entered after installation.
set -eu
cd "${0:A:h}"
app="$HOME/Applications/multflow.app"
bin="$HOME/.local/bin"
agents="$HOME/Library/LaunchAgents"
label=local.multflow.sync
menu=local.multflow.app
support="$HOME/Library/Application Support/multflow"
mkdir -p "$support"
touch "$support/install.lock"
zmodload zsh/system
zsystem flock -t 0 "$support/install.lock" || { print -u2 "Another multflow install is running."; exit 1; }
if ! /usr/bin/xcode-select -p >/dev/null 2>&1; then
    print -u2 'Install the Apple command line tools with xcode-select --install, then try again.'
    exit 1
fi
/usr/bin/python3 -I resolve-proxy-sync.py --active >/dev/null   # stops here if the settings are bad
idle() {
    if pgrep -f 'card-import[.]py --import' >/dev/null ||
       pgrep -f 'resolve-proxy-sync[.]py --finish' >/dev/null; then
        print -u2 'multflow is busy. Let it finish, then install again.'
        exit 1
    fi
}
idle
mkdir -p "$HOME/Applications" "$bin" "$agents"

# Stage the app and agents before touching the running install.
new="$(mktemp -d "$HOME/Applications/.multflow-install.XXXXXX")"
trap 'rm -r -- "$new"' EXIT
if [[ -d multflow.app ]]; then
    /usr/bin/ditto multflow.app "$new/multflow.app"
    /usr/bin/codesign --verify --strict "$new/multflow.app"
else
    ./build-app.sh "$new/multflow.app"
fi
cp "$label.plist" "$menu.plist" "$new/"
plutil -replace ProgramArguments -json '[]' "$new/$menu.plist"
plutil -insert ProgramArguments.0 -string "$app/Contents/MacOS/multflow" "$new/$menu.plist"
plutil -replace ProgramArguments -json '[]' "$new/$label.plist"
plutil -insert ProgramArguments.0 -string "$bin/resolvemedia-mount.sh" "$new/$label.plist"

# For an in-app update, give the running app time to exit normally first.
if [[ ${1:-} == --after-exit ]]; then
    for try in {1..30}; do
        kill -0 "$2" 2>/dev/null || break
        sleep 1
    done
    if kill -0 "$2" 2>/dev/null; then
        print -u2 'multflow did not quit. Try updating again.'
        exit 1
    fi
fi
idle
backup="$(mktemp -d "$support/backup-$(date +%Y%m%d-%H%M%S).XXXXXX")"
scripts=(resolve-proxy-sync.py card-import.py resolvemedia-mount.sh)
old_sync=()
for plist in "$agents"/*.plist(N); do
    grep -q '/resolvemedia-mount\.sh<' "$plist" || continue
    old_sync+=("$plist")
done
for plist in "${old_sync[@]}" "$agents/$menu.plist"; do
    [[ ! -e "$plist" ]] || cp -p "$plist" "$backup/"
done
for script in "${scripts[@]}"; do
    [[ ! -e "$bin/$script" ]] || cp -p "$bin/$script" "$backup/"
done

bootstrap() {
    for try in {1..30}; do
        launchctl bootstrap "gui/$UID" "$1" 2>/dev/null && return 0
        (( try < 30 )) || return 1
        sleep 1
    done
}

replaced_app=false
installed_app=false
rollback() {
    trap - EXIT
    set +e
    for agent in "$label" "$menu"; do
        launchctl bootout "gui/$UID/$agent" 2>/dev/null
        rm -f -- "$agents/$agent.plist"
    done
    if $installed_app; then
        mv "$app" "$new/failed.app"
    fi
    if $replaced_app; then
        /usr/bin/ditto "$backup/multflow.app" "$app"
    fi
    for script in "${scripts[@]}"; do
        if [[ -f "$backup/$script" ]]; then
            install -m 755 "$backup/$script" "$bin/$script"
        else
            rm -f -- "$bin/$script"
        fi
    done
    for plist in "$backup"/*.plist(N); do
        target="$agents/${plist:t}"
        cp -p "$plist" "$target"
        launchctl bootstrap "gui/$UID" "$target" 2>/dev/null ||
            print -u2 "Could not restart the previous agent at $target."
    done
    rm -r -- "$new"
    print -u2 "Installation failed. Previous files: $backup"
    exit 1
}
trap rollback EXIT

# Stop every agent that runs this sync, whatever its label, so two never run side by side.
for plist in "${old_sync[@]}"; do
    launchctl bootout "gui/$UID/$(plutil -extract Label raw "$plist")" 2>/dev/null || true
    rm -- "$plist"
done
launchctl bootout "gui/$UID/$menu" 2>/dev/null || true
# Terminate an older copy opened by hand. Match its full executable path literally.
for pid in $(pgrep -x multflow 2>/dev/null || true); do
    [[ "$(ps -p "$pid" -o comm=)" != "$app/Contents/MacOS/multflow" ]] || kill "$pid" 2>/dev/null || true
done
for script in "${scripts[@]}"; do
    install -m 755 "$script" "$bin/$script"
done
if [[ -e "$app" ]]; then
    mv "$app" "$backup/"
    replaced_app=true
fi
mv "$new/multflow.app" "$app"
installed_app=true
mv "$new/$label.plist" "$new/$menu.plist" "$agents/"
for agent in "$label" "$menu"; do
    bootstrap "$agents/$agent.plist" || { print -u2 "Could not start $agent."; exit 1; }
done
trap 'rm -r -- "$new"' EXIT
print "Installed. Previous files: $backup"
