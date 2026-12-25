#!/bin/zsh
# Install or update the proxy job on a Mac that stores the media, for this user.
# Needs config.json first (see config.example.json).
set -eu
cd "${0:A:h}"
dir="$HOME/Library/Application Support/multflow-storage"
agents="$HOME/Library/LaunchAgents"
log="$HOME/Library/Logs/multflow-proxyjob.log"
label=local.multflow.proxyjob
if [[ ! -e "$dir/config.json" ]]; then
    print -u2 "Copy config.example.json to $dir/config.json, fill it in, then install again."
    exit 1
fi
/usr/bin/python3 -I proxyjob.py --check   # stops here if the settings are bad
mkdir -p "$agents" "${log:h}"
install -m 755 proxyjob.py "$dir/proxyjob.py"

plist="$agents/$label.plist"
plutil -create xml1 "$plist"
plutil -insert Label -string "$label" "$plist"
plutil -insert ProgramArguments -json '["/usr/bin/python3", "-I"]' "$plist"
plutil -insert ProgramArguments.2 -string "$dir/proxyjob.py" "$plist"
plutil -insert RunAtLoad -bool true "$plist"
plutil -insert KeepAlive -bool true "$plist"
plutil -insert ThrottleInterval -integer 30 "$plist"
plutil -insert StandardErrorPath -string "$log" "$plist"

launchctl bootout "gui/$UID/$label" 2>/dev/null || true
for try in {1..30}; do   # a stopping agent needs a moment to leave
    launchctl bootstrap "gui/$UID" "$plist" 2>/dev/null && break
    (( try < 30 )) || { print -u2 "Could not start $label. See $log"; exit 1 }
    sleep 1
done
print "Installed. Log: $log"
