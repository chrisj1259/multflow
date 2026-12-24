# Setup

You need a Windows PC with an NVIDIA GPU and a Mac. The examples use `D:\Media` on the PC and `~/ResolveLocal` on the Mac. **Back up your Resolve preferences and project library first.**

## 1. Connect the two computers

1. Put both on a private network. FileFlow was built with [Tailscale](https://tailscale.com); check that its plan covers your use, since the free one is listed as non-commercial.
2. Turn on OpenSSH Server on the PC. Set up key login from the Mac, with a host alias such as `editpc` in `~/.ssh/config`. Connect once by hand to save the PC's host key.
3. Install the tools on the PC: `winget install Gyan.FFmpeg Meta.Zstandard Python.Python.3.11`. `python` must work in an SSH session.
4. Share the project library with Resolve's Project Server, and connect both computers to it.

## 2. Set up the PC

1. Copy `pc/` to a folder such as `D:\FileFlow`.
2. Copy `config.example.json` to `config.json` and fill in your paths. Remove `movedFolder` unless you moved old projects.
3. Create a local Windows user named `resolvemedia` with a strong password. In an admin PowerShell, run `setup\create-share.ps1`. It shares the media folder as `ResolveMedia`, encrypted, for that user.
4. Allow SMB only on your private network. For Tailscale:

   ```powershell
   New-NetFirewallRule -DisplayName "ResolveMedia SMB" -Direction Inbound -Protocol TCP -LocalPort 445 -RemoteAddress 100.64.0.0/10 -InterfaceAlias Tailscale -Action Allow
   ```

   Optional, for faster card copies at home: allow the Mac's own address on your home network too. Reserve that address in your router, so it doesn't change.

   ```powershell
   New-NetFirewallRule -DisplayName "FileFlow SMB (home, Mac only)" -Direction Inbound -Protocol TCP -LocalPort 445 -RemoteAddress <Mac address> -InterfaceAlias Wi-Fi -Action Allow
   ```

   Then turn off any wider SMB rule. Windows may have its own that allows every device on a private network.
5. Create an empty file named `watch-video` in the state folder. The first scan records existing clips and makes no proxies for them.
6. Start the job: `powershell -ExecutionPolicy Bypass -File setup\register-proxy-task.ps1`

## 3. Set up the Mac

1. In Finder press ⌘K, open `smb://resolvemedia@<PC address>/ResolveMedia`, and save the password in the Keychain.
2. Copy `mac/config.example.json` to `~/Library/Application Support/FileFlow/config.json` and fill it in. `project_levels` says how many folders deep a project sits inside a grouping folder. `keep_local` lists top folders to keep in full on the Mac; it's optional.
3. Run `zsh mac/install-app.sh`.

## 4. Join the folders in Resolve

This is what stops relinking. On each computer open **Preferences → System → Media Storage**, add the locations, and set **Mapped Mount**:

| Computer | Location | Mapped Mount |
| --- | --- | --- |
| Mac | a local folder for the render cache, first in the list | |
| Mac | `/Users/you/ResolveLocal` | `D:\Media` |
| Mac | `/Users/you/ResolveLocal/projects` | `/Volumes/ResolveMedia/projects` |
| PC | `D:\Media` | `/Users/you/ResolveLocal` |
| PC | `D:\Media\projects` | `/Volumes/ResolveMedia/projects` |

Restart Resolve on both. Check the PC with `check-mapping.ps1`.

## 5. Try it

Copy one clip into a new folder under `ResolveMedia/projects/video/`. Its proxy should appear under the same path in `~/ResolveLocal`. Import from there, save, close, and open the project on the PC.

Logs: `~/Library/Logs/resolve-proxy-sync.log` on the Mac, `proxyjob.log` in the PC's state folder.
