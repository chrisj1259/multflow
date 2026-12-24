# FileFlow

**Edit the same DaVinci Resolve project on a Windows desktop and a Mac laptop, with your media on your own machines.**

Copy a card to the desktop. Proxies are made there and land on the laptop by themselves. Open the project on either computer and the clips are online, with no relinking.

> **Status: early.** It runs on one real setup so far (Windows 11 with an NVIDIA card, Apple Silicon Mac, free Resolve 21). Setup is manual and expects you to be comfortable with a terminal.

## What it does

- **Automatic proxies.** The desktop spots new clips within seconds, waits until each copy is complete, and makes a 1080p proxy beside it. Resolve links it on its own.
- **Local playback.** The laptop downloads each proxy as it finishes, so editing doesn't stream over Wi-Fi.
- **No relinking.** Both computers share one folder layout, joined by Resolve's own Mapped Mounts.
- **Full-size files when there's time.** Originals of active shoots download after proxies, pause while a card is copying, slow down while Resolve is open, and resume after a dropped connection.
- **Safe cleanup.** Finishing a project checks every file against the desktop with SHA-256 before freeing space on the laptop. FileFlow never deletes footage on the desktop.

## How it works

```mermaid
flowchart LR
  card([SD card]) -->|copy in Finder| media[(Media folder)]
  subgraph PC[Windows desktop]
    media --> job[proxyjob.ps1<br/>makes proxies]
    job --> media
    db[(Resolve project library)]
  end
  media -->|proxies first,<br/>then originals| sync[resolve-proxy-sync.py]
  subgraph Mac[Mac laptop]
    sync --> local[(~/ResolveLocal)]
    local --> resolve[DaVinci Resolve]
  end
  db <--> resolve
```

## Measured

Two computers on the same home Wi-Fi, three 50–96 MB camera clips copied from the Mac to the desktop:

| Step | Time |
| --- | --- |
| Clip finished copying → its proxy is on the laptop | 13–23 s |
| Last clip copied → every proxy is on the laptop | 13 s |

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
