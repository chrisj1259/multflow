<div align="center">

<img src="docs/hero.png" width="100%" alt="multflow. Edit on either computer, relink nothing. Its menu bar panel shows an a6400 card ready to import and three projects on the Mac.">

**One DaVinci Resolve project. Two computers. Nothing to relink.**

[Download for macOS](https://github.com/chrisj1259/multflow/releases/latest) · [Set up](docs/setup.md) · [Edit a shoot](docs/workflow.md) · [How it works](docs/how-it-works.md) · [Limits](#limits)

</div>

Plug a camera card into your Mac laptop. multflow copies the clips, checks them and uploads them to your desktop, a Windows PC or another Mac. Proxies are made there and come back by themselves. Your media stays on your own machines, and it works with the free version of Resolve.

> **Status: early.** It runs on one real setup so far (Windows 11 with an NVIDIA card, Apple Silicon Mac, free Resolve 21). A Mac as the desktop, or a Windows PC as the editing computer, is new and experimental. Media and Resolve setup use a terminal.

## Features

- **Card import.** A menu bar app copies your card, checks each clip and uploads it. It never erases a card. Copying in Finder works too.
- **Automatic proxies.** The desktop spots new clips within seconds, waits until each copy is complete, then makes a proxy, 1920 wide, beside the clip. Resolve links it on its own.
- **Local playback.** Proxies live on the laptop, so editing doesn't stream over Wi-Fi.
- **No relinking.** Both computers share one folder layout, joined by Resolve's Mapped Mounts, and one project library.
- **Music and effects too.** Sounds you save on the laptop upload to the desktop, checked byte for byte.
- **Full-size files when there's time.** They come after proxies, pause while a card is copying, slow down while Resolve is open and resume after a dropped connection.
- **Status at a glance.** The app shows what's ready and what's left, and warns if a folder mapping disappears.
- **Safe cleanup.** Finishing a project checks each file against the desktop with SHA-256 before freeing space on the laptop. multflow never deletes footage on the desktop.

## Screenshots

<div align="center">

<img src="docs/app-panel.png" width="320" alt="The multflow menu bar panel: connected cards, transfers and the projects on this Mac">

<img src="docs/app-import.png" width="460" alt="The import window: the camera, its shoots, the project and the folders that will be made">

<img src="docs/app-projects.png" width="680" alt="The Projects window: projects on this Mac and on your PC, with their status and size">

<img src="docs/app-connection.png" width="760" alt="The Connection page in Settings: the storage computer, its address and the shared folder, with a Test connection button">

<img src="docs/app-settings.png" width="760" alt="The Settings window, with General, Organization, Cameras and Storage">

</div>

## How it works

<img src="docs/flow.png" width="100%" alt="Your card is imported on the Mac laptop and uploads to the media folder on the Windows desktop. The desktop makes proxies, which come back to the laptop first. Music and effects sync both ways.">

Both computers open the same project library. Resolve swaps the start of each path, so there is nothing to relink.

<img src="docs/paths.png" width="100%" alt="A clip, a song and a sound effect, each with its Windows path under D:\Media and its matching Mac path under ~/ResolveLocal">

## Measured

<img src="docs/timing.png" width="100%" alt="Seconds from a clip finishing its copy to the desktop to its proxy being on the laptop: 13 for a 50 MB clip, 23 for 55 MB and 13 for 96 MB. One test on home Wi-Fi.">

Your network and footage will change these numbers. Uploading the originals still runs at Wi-Fi speed.

## Get started

You need a Mac laptop on macOS 14 or later (Apple silicon or Intel) with the Xcode command line tools, and a desktop: a Windows PC with an NVIDIA GPU, or another Mac (experimental).

The editing computer can also be a Windows PC instead of a Mac. That is experimental, has its own [installer](https://github.com/chrisj1259/multflow/releases?q=windows&expanded=true), and Resolve on Windows has not been tested with it.

1. [Set it up](docs/setup.md), or [with a Mac as the desktop](docs/setup-mac-storage.md). Editing on Windows: [Windows editor setup](docs/setup-windows-editor.md)
2. [Edit a shoot](docs/workflow.md)
3. [How it works, and what we learned about Resolve](docs/how-it-works.md)

## Limits

- The desktop must be on and reachable to open a project. There is no offline editing.
- Open a project on one computer at a time.
- On a Windows editing computer, the check after a card copy can be answered from Windows' cache. Keep the card until you have a second backup.
- On a Windows PC, proxies need an NVIDIA GPU (NVENC) for now.
- `.mkv` and `.webm` files import, but get no proxies.
- Files imported into Resolve from outside the shared folder, such as Downloads, stay on that computer.
- Don't move a project's folder after importing from it. Resolve will lose the clips.

## Tests

```bash
/usr/bin/python3 -m unittest discover -s mac
/usr/bin/python3 -m unittest discover -s mac-storage
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File pc\test-proxyjob.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File pc\test-ingest.ps1
```

On Windows, for a Windows editing computer:

```powershell
python -X utf8 -m unittest discover -s windows-editor
```

---

[MIT license](LICENSE). Works with DaVinci Resolve. Not affiliated with or endorsed by Blackmagic Design.
