# How it works

## On the PC

A scheduled task starts `proxyjob.ps1` every minute, and each run repeats its scan every 7 seconds.

- A clip is ready when two scans agree on its size and time and nothing has it open for writing.
- Proxies are 1920 wide H.264 with a short GOP. They keep the source's timecode, color range and audio, and are written as `.part`, then renamed.
- After encoding, the job checks the duration, and checks that the source didn't change meanwhile.
- A broken clip gets three spaced tries, then waits until the file changes.
- `.manifest.tsv` lists the files in the share, leaving out render cache, timeline backups and unfinished files. `.activity` tells the Mac when a copy is running.

A Mac as the desktop runs `mac-storage/proxyjob.py` instead: one long-lived job with the same rules, encoding with VideoToolbox. macOS doesn't show who else is writing a file, so it also waits until the file hasn't changed for 30 seconds.

## On the Mac

The multflow menu bar app, written in Swift, shows cards, transfers and projects. Importing a card copies the clips into `~/ResolveLocal` and checks them. The sync then uploads them to the PC. Other large uploads wait while the PC is busy; card imports don't.

A LaunchAgent runs `resolve-proxy-sync.py`, which asks the PC to answer when something changes.

- `~/ResolveLocal` mirrors the media folder. Proxies are real local files. Other files link to the share or to a local cache.
- It connects directly on the same network and falls back to the private network elsewhere. Host keys are always checked.
- The share itself uses the direct route at home when the PC allows it. multflow never switches it while Resolve is open or a file is in use, unless the connection is already dead.
- A resumed file must match the PC's SHA-256 before it is used.

## On a Windows editing computer

Experimental. The same `resolve-proxy-sync.py` runs from a scheduled task of the signed-in person, not elevated, every 2 minutes. The app runs the same scripts as the Mac app, with its own bundled Python. There is no mounted drive: links in `C:\Users\you\ResolveLocal` point at `\\<address>\<share>`, using the share login saved in Windows. They are real symbolic links, so Developer Mode must be on. The storage computer also reads these Windows paths in timeline backups.

## What we learned about Resolve 21

- Proxies in a `Proxy` folder beside the source link by themselves, even for clips already in a project.
- The PXY badge doesn't tell you *where* a proxy plays from. Check with `lsof` if playback feels slow.
- Mapped mounts are stored twice: in `config.dat` and in the hidden `.config.data`. Saving preferences rebuilds the first from the second, so a hand edit to only `config.dat` disappears.
- Timeline backups are an 8-byte header plus zstd-compressed data with plain-text paths. `tools/decode-timeline-backup.py` reads them.
- External scripting needs Resolve Studio.
