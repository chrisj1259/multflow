# Setup

Is your desktop a Mac too? Start with [Setup with a Mac as the storage computer](setup-mac-storage.md).

Editing on a Windows PC instead of a Mac (experimental)? Do sections 1 and 2, then follow [Windows editor setup](setup-windows-editor.md).

You need a Windows PC with an NVIDIA GPU and a Mac on macOS 14 or later. The examples use `D:\Media` on the PC and `~/ResolveLocal` on the Mac. **Back up your Resolve preferences and project library first.**

## 1. Connect the two computers

1. Put both on the same private network. Your home network is enough. To edit away from home, use a VPN; multflow was built with [Tailscale](https://tailscale.com), whose free plan is listed as non-commercial. Never open these ports to the internet.
2. Turn on OpenSSH Server on the PC.
3. Install the tools on the PC: `winget install Gyan.FFmpeg Meta.Zstandard Python.Python.3.11`.
4. Share the project library with Resolve's Project Server, and connect both computers to it.
5. On the Mac, make a key if you have none (`ssh-keygen -t ed25519`) and add its `.pub` line to the PC's `authorized_keys`. For an administrator account, Windows reads `C:\ProgramData\ssh\administrators_authorized_keys` instead, and only Administrators and SYSTEM may have access to it. Set that in an admin PowerShell on the PC:

   ```powershell
   icacls.exe "$env:ProgramData\ssh\administrators_authorized_keys" /inheritance:r /grant "Administrators:F" /grant "SYSTEM:F"
   ```

   On a non-English Windows, write `*S-1-5-32-544` instead of `Administrators`.
6. Add the PC to `~/.ssh/config` on the Mac:

   ```
   Host editpc
       HostName <PC address>
       User <your Windows user name>
       IdentityFile ~/.ssh/id_ed25519
   ```

7. On the PC, read its host key fingerprint:

   ```powershell
   ssh-keygen -lf C:\ProgramData\ssh\ssh_host_ed25519_key.pub
   ```

   On the Mac, run `ssh editpc`. Answer `yes` only if the `SHA256:` fingerprint it shows is the same. Then check that this prints a version without asking for anything:

   ```bash
   ssh -o BatchMode=yes editpc "python --version"
   ```

   If it still wants a password, check that the key is in the right file for that account type, on one line, with the permissions above, and that `User` in the SSH config is that account. `ssh -v editpc` shows which key is offered.

## 2. Set up the PC

1. Copy `pc/` to a folder such as `D:\multflow`, and open an admin PowerShell there.
2. Copy `config.example.json` to `config.json` and fill in your paths. Remove `movedFolder` unless you moved old projects.
3. Create the media folder, its video folder and the state folder. Use the paths from your `config.json`:

   ```powershell
   New-Item -ItemType Directory -Force D:\Media\projects\video, D:\multflow\state
   ```

4. Create a local Windows user for the share, with a strong password, then share the media folder:

   ```powershell
   New-LocalUser -Name resolvemedia -Password (Read-Host -AsSecureString "Password")
   powershell -ExecutionPolicy Bypass -File setup\create-share.ps1
   ```

   It shares the media folder as `ResolveMedia`, encrypted, for that user. It stops if a `ResolveMedia` share already exists for another folder or without encryption.

   Uploads also arrive over SSH, so your SSH account needs write access to the media folder:

   ```powershell
   icacls D:\Media /grant "<your Windows user name>:(OI)(CI)M" /T
   ```
5. Allow SMB only on your private network. On a home network only, use just the second rule. For Tailscale:

   ```powershell
   New-NetFirewallRule -DisplayName "ResolveMedia SMB" -Direction Inbound -Protocol TCP -LocalPort 445 -RemoteAddress 100.64.0.0/10 -InterfaceAlias Tailscale -Action Allow
   ```

   For a home network: allow the Mac's own address. Reserve that address in your router, so it doesn't change. Find the PC's network name with `Get-NetConnectionProfile` and use its `InterfaceAlias`, such as `Ethernet` or `Wi-Fi`.

   ```powershell
   New-NetFirewallRule -DisplayName "multflow SMB (home, Mac only)" -Direction Inbound -Protocol TCP -LocalPort 445 -RemoteAddress <Mac address> -InterfaceAlias "<interface name>" -Action Allow
   ```

   Then turn off any wider SMB rule. Windows may have its own that allows every device on a private network.
6. Turn on watching. The first scan records existing clips and makes no proxies for them.

   ```powershell
   New-Item -ItemType File D:\multflow\state\watch-video
   ```

7. Start the job: `powershell -ExecutionPolicy Bypass -File setup\register-proxy-task.ps1`

## 3. Set up the Mac

1. In Finder press ⌘K, open `smb://resolvemedia@<PC address>/ResolveMedia`, and save the password in the Keychain.
2. Install the Xcode command line tools with `xcode-select --install` so the sync can use Apple's Python.
3. Download `multflow-macos.zip` from the [latest GitHub release](https://github.com/chrisj1259/multflow/releases/latest). Unzip it and run **Install-multflow.command**. The installer adds the app to `~/Applications` and starts the sync. This distribution is ad hoc signed and has no Apple notarization. If macOS blocks the download, see [Apple’s instructions for apps from unidentified developers](https://support.apple.com/guide/mac-help/open-a-mac-app-from-an-unidentified-developer-mh40616/mac).

   Release installs check for signed updates. Right-click the multflow menu bar icon and choose **Check for Updates** or turn on **Install Updates Automatically**. Automatic installation waits until multflow is idle. While the GitHub repository is private, install GitHub CLI with Homebrew and run `gh auth login` on the Mac to let the updater read releases your account can access.

   To build from a checkout, run `zsh mac/install-app.sh`. Run the same command again to update a source install.
4. **Settings → Connection** opens by itself the first time. Fill it in:

   | Field | Meaning |
   | --- | --- |
   | Storage computer | the PC's name in `~/.ssh/config`, such as `editpc`, or its name or IP address |
   | Login name | your Windows user name, if the SSH config doesn't have it |
   | Address | the address this Mac uses for the shared folder: an IPv4 address, or a name such as `studio-pc.local` |
   | Shared folder | the share name, `ResolveMedia`. It must be the same folder as the media folder |
   | Share user | the Windows user for the share, `resolvemedia` |
   | Media folder | the same folder as the PC sees it, such as `D:/Media` |

5. Choose **Test connection**, fix what it reports, then **Save**. multflow never asks for a password: SSH uses your key, and macOS asks for the share's password itself.
6. If the PC already has footage, multflow asks which folders are projects. For a folder with folders inside, choose **This whole folder is one project** or **Each folder inside is a project**.
7. The other pages are optional. **Organization** sets the folders inside every project, such as each camera's footage folder (`a6400footage`, `osmoaction5footage`), `music` and `final`. **Cameras** names your devices. **Storage** sets how much space stays free and which folders always stay on the Mac.

If you move the media to another disk, keep the same folder path and share name. multflow pauses until you choose **Use this library** in **Settings → Connection**. Once this Mac holds projects, the computer, media folder and share name can't be changed there.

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

With a Windows editing computer, the PC maps `D:\Media` to `C:\Users\you\ResolveLocal` instead. See [Windows editor setup](setup-windows-editor.md#3-join-the-folders-in-resolve).

## 5. Try it

Import one clip from a card with multflow, or copy it into a new folder under `ResolveMedia/projects/video/`. Its proxy should appear under the same path in `~/ResolveLocal`. In Resolve, import from there, save, close, and open the project on the PC.

Logs: `~/Library/Logs/resolve-proxy-sync.log` on the Mac, `proxyjob.log` in the PC's state folder.
