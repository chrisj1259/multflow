# Setup with a Windows PC as the editing computer

> **Experimental.** The sync and installer are tested with test files on one Windows PC that played both computers, over real SSH. **Resolve on Windows opening these links has not been tested yet**, and neither have two Windows PCs over a real network. Try it with footage you have elsewhere, and check your first project closely.

This page replaces section 3 of the [normal setup](setup.md) and tells you what changes in section 4. The examples use `D:\Media` on the storage computer and `C:\Users\you\ResolveLocal` on this PC. **Back up your Resolve preferences and project library first.**

## What works

- Proxies are real local files. Full-size files are links to the share, or local copies of your active projects.
- New files you put in `ResolveLocal` upload to the storage computer.
- The notification area tray panel shows status and project progress, and lets you resume a project or confirm finishing one. It can open the configuration and log.
- Copy cards with Explorer into `ResolveLocal\projects\video\<project>`, compare the copy with the card, and keep the card until you have a second backup. Edit settings in the configuration file.
- Status, resume, size and finish are also available as [commands](#commands).
- Use it in place of the Mac. A Resolve location has one Mapped Mount, so the storage computer points to one editing computer.

## You need

- A storage computer set up as in [sections 1 and 2 of the normal setup](setup.md#1-connect-the-two-computers), or as in [Setup with a Mac as the storage computer](setup-mac-storage.md). Update its proxy job from this version of multflow, so it understands Windows paths.
- On this PC: Windows 10 or 11, Python 3.9 or newer, the OpenSSH client, Developer Mode, DaVinci Resolve, and this multflow folder.

## 1. Prepare this PC

1. Install Python from [python.org](https://www.python.org/downloads/) or with `winget install Python.Python.3.11`. Not from the Microsoft Store: the installer refuses it.
2. Turn on **Developer Mode** (search Settings for it). Windows needs it to make links without administrator rights.
3. In a normal PowerShell window, make a key if you have none: `ssh-keygen -t ed25519`. Press Enter for no passphrase, since the background task cannot type one (or load the key into `ssh-agent`).
4. Add the line in `%USERPROFILE%\.ssh\id_ed25519.pub` to the storage computer's `authorized_keys`. For a storage PC, see [section 1 of the normal setup](setup.md#1-connect-the-two-computers). Windows has no `ssh-copy-id`, so for a storage Mac run this, and type your password there. Answer `yes` only if the fingerprint it shows matches the one in step 6:

   ```powershell
   Get-Content "$env:USERPROFILE\.ssh\id_ed25519.pub" | ssh you@studio-mac.local "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
   ```
5. Add the storage computer to `%USERPROFILE%\.ssh\config` (a file without `.txt` at the end):

   ```
   Host editpc
       HostName <storage computer address>
       User <your user name there>
       IdentityFile ~/.ssh/id_ed25519
   ```

6. Run `ssh editpc`. Answer `yes` only if the `SHA256:` fingerprint is the one the storage computer shows. On a storage PC that is `ssh-keygen -lf C:\ProgramData\ssh\ssh_host_ed25519_key.pub`, on a storage Mac `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`. Then check that this signs in without asking for anything:

   ```powershell
   ssh -o BatchMode=yes editpc exit
   ```

7. Save the share login in Windows. It asks for the password itself:

   ```powershell
   cmdkey /add:<address> /user:resolvemedia /pass
   ```

   Use the same `<address>` as in `config.json`. With a storage Mac, use the account you gave access in File Sharing. That account also has to be ticked for Windows File Sharing, under **File Sharing → Options** on the Mac.

If the storage PC's firewall only allows one home address for SMB, allow this PC's address too.

## 2. Settings and install

1. Make the settings file:

   ```powershell
   New-Item -ItemType Directory -Force "$env:LOCALAPPDATA\multflow"
   Copy-Item windows-editor\config.example.json "$env:LOCALAPPDATA\multflow\config.json"
   notepad "$env:LOCALAPPDATA\multflow\config.json"
   ```

2. Fill it in:

   | Key | Meaning |
   | --- | --- |
   | `host` | the storage computer's name in `.ssh\config`, or its name or IP address |
   | `login` | your user name there, or `""` if the SSH config has it |
   | `address` | the address this PC uses for the shared folder: an IPv4 address, or a name such as `studio-pc.local` |
   | `share` | the share name, `ResolveMedia`. It must be the same folder as `root` |
   | `user` | the user for the share |
   | `root` | the media folder as the storage computer sees it, such as `D:/Media` or `/Users/you/ResolveMedia` |
   | `mappings` | one row: `"~/ResolveLocal"` to `root`, with `\\` for each backslash |
   | `project_levels` | for grouped projects, see below. `{}` if each folder in `projects/video` is a project |
   | `keep_local` | top folders whose full-size files always stay on this PC, such as `audio` |
   | `cache_new` | `true` copies the full-size files of new projects to this PC |
   | `reserve_gb` | disk space to leave free, 5 to 500 |
   | `slow_with_resolve` | `true` slows full-size downloads while Resolve is open |

   `project_levels` names folders directly under `projects/video`. `{"clients": 1}` makes each folder inside `clients` a project, and `2` goes one level deeper.

3. Install, in a normal PowerShell window, **not as administrator**:

   ```powershell
   powershell -ExecutionPolicy Bypass -File windows-editor\install.ps1
   ```

   It checks Python, the settings, the SSH login and one link to the share before it changes anything. Then it copies the sync and tray to `%LOCALAPPDATA%\multflow`, adds the task `multflow sync` (which runs at sign-in and every 2 minutes), and starts the tray. The tray also starts when you sign in. To update, wait for any project operation to finish, choose **Quit** in the tray, and run the installer again.

Find **multflow** in the notification area at the right of the taskbar. It may be under the hidden icons arrow. Open the panel to see status and project progress, resume a project, or review and confirm finishing it. Save and quit Resolve before finishing a project. Finish verifies the local full-size copies before clearing them. **Quit** closes the tray and leaves the sync task running. To open it again, choose **multflow** from the Start menu.

If the storage computer already has footage, its projects are listed but their full-size files stay links until you use `--resume`. Only projects that appear later are copied by themselves.

## 3. Join the folders in Resolve

On **both** computers open **Preferences → System → Media Storage**, add the location, and set **Mapped Mount**. Replace the rows that point to a Mac.

| Computer | Location | Mapped Mount |
| --- | --- | --- |
| This PC | a local folder for the render cache, first in the list | |
| This PC | `C:\Users\you\ResolveLocal` | `D:\Media` |
| Storage PC | `D:\Media` | `C:\Users\you\ResolveLocal` |

With a storage Mac, write `/Users/you/ResolveMedia` instead of `D:\Media`. Restart Resolve on both.

On a storage PC, also change `mappings` in its `config.json` to `"D:\\Media": "C:\\Users\\you\\ResolveLocal"`, so `check-mapping.ps1` checks the right row.

Then, in Resolve on this PC:

1. Connect to the storage computer's project library (Project Manager, network library).
2. Choose **Playback → Proxy Handling → Prefer Proxies**.
3. Timeline backups tell the storage computer which clips need proxies. Make the folder `\\<address>\ResolveMedia\.resolve-backups\windows`, and choose it as the backup location in **Preferences → User → Project Save and Load**.
4. On the storage computer, add the same folder to `backupFolders`, as it sees it: `D:\Media\.resolve-backups\windows`, or `/Users/you/ResolveMedia/.resolve-backups/windows`. On a storage Mac, run `zsh mac-storage/install.sh` again.

## Check it once

Copy one clip into a new folder in `ResolveLocal\projects\video` and wait for its proxy. In Resolve:

- A full-size file that is a link opens, with the right length.
- The **PXY** badge appears.
- The Mapped Mount is still there after you press **Save** in Preferences, and after a restart.
- The same project opens on the storage computer without offline clips.

## Commands

In PowerShell, set a short name first:

```powershell
$multflow = "$env:LOCALAPPDATA\multflow\multflow.cmd"
& $multflow --status
& $multflow --active                                  # projects copied to this PC
& $multflow --inactive                                # the others
& $multflow --resume "projects/video/<project>"       # copy full-size files here again
& $multflow --size "projects/video/<project>"         # what finishing would clear
& $multflow --finish "projects/video/<project>"
```

Write project names as `--active` and `--inactive` print them, with `/`.

`--finish` clears this PC's full-size copies of one project. **It does not ask again**, so run `--size` first. Save and quit Resolve before. It checks every file against the storage computer with SHA-256, and clears nothing if a check fails.

## If you move the media to another disk

Keep the same folder path and share name. multflow pauses because the media folder looks new. When you are sure it is the right one, delete `%LOCALAPPDATA%\multflow\library.txt`.

## Uninstall

1. Quit Resolve. Check `--status` for pending uploads. A zero count can miss recent, failed, unreadable or unsupported files.
2. Wait for any tray project operation to finish, then choose **Quit** in the tray. Remove its sign-in and Start menu shortcuts and the sync task:

   ```powershell
   Remove-Item "$([Environment]::GetFolderPath('Startup'))\multflow.lnk" -ErrorAction SilentlyContinue
   Remove-Item "$([Environment]::GetFolderPath('Programs'))\multflow.lnk" -ErrorAction SilentlyContinue
   Stop-ScheduledTask -TaskName "multflow sync"
   Unregister-ScheduledTask -TaskName "multflow sync" -Confirm:$false
   ```

3. **Keep `ResolveLocal` and the cache in `%LOCALAPPDATA%\multflow` by default.** Before deleting anything, compare the local files with the storage computer, back up anything missing or different, and verify the backup. Never use a recursive delete that can follow folder links into the share, including `Remove-Item -Recurse` in Windows PowerShell.
4. Remove the saved login with `cmdkey /delete:<address>`, and take the Mapped Mount rows out of Resolve.

## Troubleshooting

The sync log is `%LOCALAPPDATA%\multflow\resolve-proxy-sync.log`. If the tray fails to launch, check `%LOCALAPPDATA%\multflow\tray-launch.log` and start it again from the Start menu.

- **The installer says it runs as administrator:** open PowerShell from the Start menu without "Run as administrator".
- **It could not make a link:** turn on Developer Mode.
- **The share login is missing or wrong:** run the `cmdkey` line again. If Windows is already signed in to that computer as someone else, disconnect that first (`net use` lists connections). On a storage Mac, check the account is ticked for Windows File Sharing.
- **The manifest is missing:** the job on the storage computer has not run, or `share` is not the media folder.
- **ssh asks for a password:** check the key is in the right `authorized_keys` file, and `User` in the SSH config.
- **Long paths are off:** files with paths over 260 characters are skipped. To allow them, run in an administrator PowerShell, then sign in again: `Set-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem LongPathsEnabled 1`
- **A file from a Mac storage computer is missing:** Windows cannot hold some names, such as ones with `:` or `?`, or ones that end in a dot or a space. Rename it on the storage computer.
