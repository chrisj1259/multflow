<div align="center">

<img src="docs/logo.png" width="112" alt="FileFlow logo: two overlapping play buttons">

# FileFlow

**One DaVinci Resolve project. Two computers. Nothing to relink.**

Copy a card to your Windows desktop. Proxies are made there and land on your Mac laptop by themselves.<br>
Your media stays on your own machines, and it works with the free version of Resolve.

[Set up](docs/setup.md) · [Edit a shoot](docs/workflow.md) · [How it works](docs/how-it-works.md) · [Limits](#limits)

<img src="docs/hero.png" width="100%" alt="The same six clips on a Windows desktop and a Mac laptop. The desktop makes proxies while the card copies, and finished ones are ready to edit on the laptop.">

<sub>An illustration with sample clips. FileFlow runs in the background and has no window like this.</sub>

</div>

> **Status: early.** It runs on one real setup so far (Windows 11 with an NVIDIA card, Apple Silicon Mac, free Resolve 21). Setup is manual and expects you to be comfortable with a terminal.

## What it does

- **Automatic proxies.** The desktop spots new clips within seconds, waits until each copy is complete, and makes a 1080p proxy beside it. Resolve links it on its own.
- **Local playback.** The laptop downloads each proxy as it finishes, so editing doesn't stream over Wi-Fi.
- **No relinking.** Both computers share one folder layout, joined by Resolve's own Mapped Mounts.
- **Music and effects too.** Save a sound in the shared folder on the laptop and it uploads to the desktop, checked byte for byte.
- **Status at a glance.** The FileFlow app says what's ready and what's left, and warns if a folder mapping disappears.
- **Full-size files when there's time.** Originals of active shoots download after proxies, pause while a card is copying, slow down while Resolve is open, and resume after a dropped connection.
- **Safe cleanup.** Finishing a project checks every file against the desktop with SHA-256 before freeing space on the laptop. FileFlow never deletes footage on the desktop.

## No relinking

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/paths-dark.png">
  <img src="docs/paths-light.png" width="760" alt="A clip, a song and a sound effect, each with its Windows path and matching Mac path">
</picture>

</div>

## How it works

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/flow-dark.png">
  <img src="docs/flow-light.png" width="100%" alt="How files move. 1: the SD card is copied from the Mac to the desktop's media folder. 2: proxies go to the laptop first. 3: full-size files follow when there is time. 4: sounds added on the laptop go to the desktop. 5: both computers open the same project library.">
</picture>

</div>

## Measured

<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/timing-dark.png">
  <img src="docs/timing-light.png" width="760" alt="Seconds from a clip finishing its copy to its proxy being on the laptop: 13 for a 50 MB clip, 23 for 55 MB and 13 for 96 MB">
</picture>

</div>

Your network and footage will change these numbers. The card copy itself still runs at Wi-Fi speed.

## Get started

1. [Set it up](docs/setup.md)
2. [Edit a shoot](docs/workflow.md)
3. [How it works, and what we learned about Resolve](docs/how-it-works.md)

## Limits

- The desktop must be on and reachable. The project lives there, so there is no offline editing.
- Open a project on one computer at a time.
- Proxies need an NVIDIA GPU (NVENC) for now.
- Files imported from outside the shared folder, such as Downloads, stay on that computer.
- Don't move a project's folder after importing from it. Resolve will lose the clips.

## Tests

```bash
/usr/bin/python3 -m unittest discover -s mac
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File pc\test-proxyjob.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File pc\test-ingest.ps1
```

---

Works with DaVinci Resolve. Not affiliated with or endorsed by Blackmagic Design.
