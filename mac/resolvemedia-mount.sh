#!/bin/zsh
# LaunchAgent entry point. Connects the PC's share and syncs; settings are in multflow's config.json.
/usr/bin/python3 -I "$HOME/.local/bin/resolve-proxy-sync.py"
