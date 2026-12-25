# Setup with a Mac as the storage computer

> **Experimental.** The code is tested on one Mac with test files, but not yet between two real Macs. Try it with footage you have elsewhere, and check your first project closely.

The storage Mac keeps the media, shares it, runs Resolve's Project Server and makes the proxies. This page replaces sections 1 and 2 of the [normal setup](setup.md). The examples use `/Users/you/ResolveMedia` as the media folder. **Back up your Resolve preferences and project library first.**

If your editing computer is a Windows PC (experimental), do sections 1 and 3 here, then follow [Windows editor setup](setup-windows-editor.md). The storage Mac's Mapped Mount is then `C:\Users\you\ResolveLocal`.

## 1. Prepare the storage Mac

1. Install the command line tools with `xcode-select --install`, then `brew install ffmpeg zstd` from [Homebrew](https://brew.sh).
2. Make the media folder: `mkdir -p ~/ResolveMedia/projects/video`. On an external disk, use a folder such as `/Volumes/Studio/ResolveMedia`, on a disk formatted as APFS. Avoid Desktop, Documents, Downloads and iCloud Drive, which macOS guards or moves.
3. In **System Settings → General → Sharing**:
   - Turn on **Remote Login**, for your account only. For an external disk, also turn on **Allow full disk access for remote users** there.
   - Turn on **File Sharing** and add the media folder itself, with **Read & Write** for your account and no access for everyone else. The share gets the folder's name, `ResolveMedia`.
4. macOS shares files on every network it joins. Never forward ports 22 or 445 on your router. To edit away from home, use a VPN such as [Tailscale](https://tailscale.com).
5. In **System Settings → Energy**, stop the Mac from sleeping by itself. Stay logged in: the proxy job runs in your login session.
6. Share the project library with Resolve's Project Server, and connect both Macs to it.
7. In Resolve on the storage Mac, turn on timeline backups in **Preferences → User → Project Save and Load**, and choose a folder outside Documents, such as `/Users/you/ResolveBackups`.

## 2. Let the laptop sign in

1. On the laptop, make a key if you have none (`ssh-keygen -t ed25519`), then add it: `ssh-copy-id you@studio-mac.local`. Answer `yes` only if the fingerprint matches what this prints on the storage Mac:

   ```bash
   ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub
   ```

2. Check that this prints a version without asking for anything:

   ```bash
   ssh -o BatchMode=yes you@studio-mac.local "/usr/bin/python3 --version"
   ```

## 3. Start the proxy job

On the storage Mac, from the multflow folder:

1. Copy the settings and fill in your paths:

   ```bash
   mkdir -p ~/Library/Application\ Support/multflow-storage && cp mac-storage/config.example.json ~/Library/Application\ Support/multflow-storage/config.json
   ```

   `share` is the name of the shared folder. `backupFolders` lists where Resolve saves timeline backups, on this Mac and for the laptop.
2. Run `zsh mac-storage/install.sh`. Run it again to update. If macOS asks whether `python3` may use files on a disk, allow it.

The first scan records existing clips and makes no proxies for them. To make them for a folder you already have:

```bash
/usr/bin/python3 ~/Library/Application\ Support/multflow-storage/proxyjob.py --folder ~/ResolveMedia/projects/video/<project>
```

## 4. Set up the laptop

Follow [section 3 of the normal setup](setup.md#3-set-up-the-mac), with these values:

| Field | Value |
| --- | --- |
| Storage computer | `studio-mac.local`, or its name in `~/.ssh/config` |
| Login name | your user name on the storage Mac |
| Address | `studio-mac.local` or its IPv4 address |
| Shared folder | `ResolveMedia` |
| Share user | the account you gave access in File Sharing |
| Media folder | `/Users/you/ResolveMedia` |

## 5. Join the folders in Resolve

On each Mac open **Preferences → System → Media Storage**, add the locations, and set **Mapped Mount**. `laptop` is your user name on the laptop.

| Computer | Location | Mapped Mount |
| --- | --- | --- |
| Laptop | a local folder for the render cache, first in the list | |
| Laptop | `/Users/laptop/ResolveLocal` | `/Users/you/ResolveMedia` |
| Laptop | `/Users/laptop/ResolveLocal/projects` | `/Volumes/ResolveMedia/projects` |
| Storage Mac | `/Users/you/ResolveMedia` | `/Users/laptop/ResolveLocal` |
| Storage Mac | `/Users/you/ResolveMedia/projects` | `/Volumes/ResolveMedia/projects` |

Restart Resolve on both, then [try it with one clip](setup.md#5-try-it).

## Good to know

- macOS can't tell multflow that a file is still arriving over the shared folder. A clip counts as complete when it hasn't changed for 30 seconds. If a copy stalls for longer, its proxy is made again once the rest arrives. Imports through multflow don't have this problem: they get their name only when complete.
- Logs: `~/Library/Logs/multflow-proxyjob.log` on the storage Mac, `~/Library/Logs/resolve-proxy-sync.log` on the laptop.
