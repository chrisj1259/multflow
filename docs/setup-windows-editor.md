# Setup with a Windows PC as the editing computer

> **Experimental.** The sync is tested with test files on one Windows PC that played both computers, over real SSH. **Resolve on Windows opening these links has not been tested yet**, and neither have two Windows PCs over a real network. Try it with footage you have elsewhere, and check your first project closely.

This page replaces section 3 of the [normal setup](setup.md) and tells you what changes in section 4. The examples use `D:\Media` on the storage computer and `C:\Users\you\ResolveLocal` on this PC. **Back up your Resolve preferences and project library first.**

<img src="windows-panel.png" width="320" alt="The multflow panel on Windows: two camera cards and the projects on this PC">

## What works

- multflow sits in the notification area. Its icon opens a panel, and **Projects**, **Import** and **Settings** work like on the Mac.
- Camera cards are found by themselves, imported and checked. The check after copying can be answered from Windows' cache, so keep the card until you have a second backup. multflow never erases a card.
- Proxies are real local files. Full-size files are links to the share, or local copies of your active projects.
- New files you put in `ResolveLocal` upload to the storage computer.
- Use it in place of the Mac. A Resolve location has one Mapped Mount, so the storage computer points to one editing computer.

## You need

- A storage computer set up as in [sections 1 and 2 of the normal setup](setup.md#1-connect-the-two-computers), or as in [Setup with a Mac as the storage computer](setup-mac-storage.md). Update its proxy job from this version of multflow, so it understands Windows paths.
- On this PC: Windows 10 (1809 or later) or Windows 11, 64-bit, the OpenSSH client, Developer Mode and DaVinci Resolve.

## 1. Prepare this PC

1. Turn on **Developer Mode** (search Settings for it). Windows needs it to make links without administrator rights.
2. In a normal PowerShell window, make a key if you have none: `ssh-keygen -t ed25519`. Press Enter for no passphrase, since the background task cannot type one (or load the key into `ssh-agent`). If Windows does not know `ssh-keygen`, add **OpenSSH Client** under optional features in Settings.
3. Add the line in `%USERPROFILE%\.ssh\id_ed25519.pub` to the storage computer's `authorized_keys`. For a storage PC, see [section 1 of the normal setup](setup.md#1-connect-the-two-computers). Windows has no `ssh-copy-id`, so for a storage Mac run this, and type your password there. Answer `yes` only if the fingerprint it shows matches the one in step 4:

   ```powershell
   Get-Content "$env:USERPROFILE\.ssh\id_ed25519.pub" | ssh you@studio-mac.local "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys"
   ```
4. Run `ssh <user>@<storage computer>`. Answer `yes` only if the `SHA256:` fingerprint is the one the storage computer shows. On a storage PC that is `ssh-keygen -lf C:\ProgramData\ssh\ssh_host_ed25519_key.pub`, on a storage Mac `ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`. Use the same name or address in multflow.
5. Save the share login in Windows. It asks for the password itself:

   ```powershell
   cmdkey /add:<address> /user:resolvemedia /pass
   ```

   Use the same `<address>` as **Address** in multflow. With a storage Mac, use the account you gave access in File Sharing. That account also has to be ticked for Windows File Sharing, under **File Sharing → Options** on the Mac.

If the storage PC's firewall only allows one home address for SMB, allow this PC's address too.

## 2. Install and connect

1. Download `multflow-setup.exe` from the newest `windows-v…` [release](https://github.com/chrisj1259/multflow/releases?q=windows&expanded=true) and run it. It installs for your account only. It needs no administrator rights and no Python: it brings its own.
2. The installer is not code signed, so Windows says **Windows protected your PC**. Choose **More info**, then **Run anyway**.
3. **Settings → Connection** opens. Fill it in:

   | Field | Meaning |
   | --- | --- |
   | Storage computer | its name, IP address or SSH name |
   | Login name | your user name there, if the SSH config doesn't have it |
   | Address | the address this PC uses for the shared folder: an IPv4 address, or a name such as `studio-pc.local` |
   | Shared folder | the share name, `ResolveMedia`. It must be the same folder as the media folder |
   | Share user | the user for the share |
   | Media folder | the same folder as the storage computer sees it, such as `D:/Media` or `/Users/you/ResolveMedia` |

4. Choose **Test connection**. Each step that fails shows what is wrong and the command that fixes it. Then **Save**.
5. If the storage computer already has footage, multflow asks which folders are projects. Their full-size files stay links until you cache a project. Only projects that appear later are copied by themselves.

multflow starts when you sign in. Its background sync, the task `multflow sync`, runs at sign-in and every 2 minutes. Find the icon at the right of the taskbar, maybe under the hidden icons arrow. Save and quit Resolve before you finish a project: finishing checks every file against the storage computer before it clears the local full-size copies.

## Updates

multflow looks for a new version every 12 hours. Updates are signed, and install by themselves when multflow is idle. Turn this off in **Settings → General** or in the icon's menu. **Check for updates** is in both.

While the GitHub repository is private, the updater needs [GitHub CLI](https://cli.github.com) signed in on this PC (`gh auth login`).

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

The app does all of this. For the command line, in PowerShell:

```powershell
$multflow = "$env:LOCALAPPDATA\Programs\multflow\multflow.cmd"
& $multflow --status
& $multflow --active                                  # projects copied to this PC
& $multflow --inactive                                # the others
& $multflow --resume "projects/video/<project>"       # copy full-size files here again
& $multflow --size "projects/video/<project>"         # what finishing would clear
& $multflow --finish "projects/video/<project>"
```

Write project names as `--active` and `--inactive` print them, with `/`. `--finish` **does not ask again**, so run `--size` first, and save and quit Resolve.

## If you move the media to another disk

Keep the same folder path and share name. multflow pauses because the media folder looks new. When you are sure it is the right one, choose **Use this library**.

## Uninstall

1. Quit Resolve. Check **Projects** for pending uploads. A zero count can miss recent, failed, unreadable or unsupported files.
2. Uninstall multflow in Windows **Settings → Apps**. It removes the app and the sync task. It refuses while multflow is finishing, resuming or importing.
3. Your settings, logs and cached originals in `%LOCALAPPDATA%\multflow` stay, and so does `ResolveLocal`. **Keep them by default.** Before deleting anything, compare the local files with the storage computer, back up anything missing or different, and verify the backup. Never use a recursive delete that can follow folder links into the share, including `Remove-Item -Recurse` in Windows PowerShell.
4. Remove the saved login with `cmdkey /delete:<address>`, and take the Mapped Mount rows out of Resolve.

## Troubleshooting

The logs are `resolve-proxy-sync.log` and `app.log` in `%LOCALAPPDATA%\multflow`. Start with **Test connection** in **Settings → Connection**.

- **It could not make a link:** turn on Developer Mode.
- **The share login is missing or wrong:** run the `cmdkey` line again. If Windows is already signed in to that computer as someone else, disconnect that first (`net use` lists connections). On a storage Mac, check the account is ticked for Windows File Sharing.
- **The manifest is missing:** the job on the storage computer has not run, or `share` is not the media folder.
- **ssh asks for a password:** check the key is in the right `authorized_keys` file, and `User` in the SSH config.
- **Long paths are off:** files with paths over 260 characters are skipped. To allow them, run in an administrator PowerShell, then sign in again: `Set-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Control\FileSystem LongPathsEnabled 1`
- **A file from a Mac storage computer is missing:** Windows cannot hold some names, such as ones with `:` or `?`, or ones that end in a dot or a space. Rename it on the storage computer.
