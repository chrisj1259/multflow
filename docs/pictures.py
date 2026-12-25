#!/usr/bin/env python3
"""Draw the README pictures as HTML, then render each to a PNG with pictures.swift.

    swiftc -O docs/pictures.swift -o /tmp/shot
    python3 docs/pictures.py /tmp/pages          # writes the pages and logo.svg
    /tmp/shot /tmp/pages/hero.html 1000 470 docs/hero.png

It prints one render command per picture. PNGs come out at 2x, so shrink social.png
with `sips -z 640 1280 docs/social.png` and logo.png with `sips -z 512 512 docs/logo.png`.
"""
import pathlib
import sys

GROUND, SURFACE, RAISED, LINE = "#0b0b0c", "#151517", "#1f1f22", "#29292d"
TEXT, QUIET, BLUE = "#f4f4f5", "#9a9aa2", "#4d9fff"

CSS = f"""
*{{box-sizing:border-box;margin:0;padding:0}}
body{{font:13px/1.4 -apple-system,"SF Pro Text",sans-serif;color:{TEXT};background:transparent;
  overflow:hidden;-webkit-font-smoothing:antialiased;font-variant-numeric:tabular-nums}}
h1{{font-size:46px;line-height:1.06;font-weight:600;letter-spacing:-.025em}}
h2{{font-size:19px;font-weight:600}}
svg{{display:block;flex:none}}
.tile{{position:absolute;inset:0;background:#000;border:1px solid {RAISED};border-radius:16px}}
.row{{display:flex;align-items:center}}
.grow{{flex:1;min-width:0}}
.quiet{{color:{QUIET}}}
.strong{{font-weight:600}}
.medium{{font-weight:500}}
.small{{font-size:12px}}
.card{{background:{SURFACE};border-radius:12px}}
"""

ICONS = {
    "camera": '<path d="M4.5 7h15A1.5 1.5 0 0 1 21 8.5v9a1.5 1.5 0 0 1-1.5 1.5h-15A1.5 1.5 0 0 1 3 17.5v-9A1.5 1.5 0 0 1 4.5 7z"/>'
              '<path d="M8.5 7V5.2h4V7M17.3 7v12M18.3 5h1.7"/><circle cx="10.2" cy="13" r="3.9"/><circle cx="10.2" cy="13" r="1.5"/>',
    "folder": '<path d="M3.5 6.5h6l2 2.3h9v9.7h-17z"/>',
    "laptop": '<path d="M5 5.5h14v10H5zM2.5 19h19"/>',
    "film": '<path d="M3.5 5.5h17v13h-17zM8 5.5v13M16 5.5v13M3.5 12h17"/>',
    "note": '<path d="M9 17.5v-12l10-2v12"/><circle cx="6.5" cy="17.5" r="2.5"/><circle cx="16.5" cy="15.5" r="2.5"/>',
    "eject": '<path d="M12 5.5l6.5 7.5h-13zM5.5 17.5h13"/>',
    "stack": '<rect x="4" y="5" width="16" height="4" rx="1"/><rect x="4" y="11" width="16" height="4" rx="1"/><path d="M4 19h16"/>',
    "sliders": '<path d="M4 7h9M17 7h3M4 17h3M11 17h9"/><circle cx="15" cy="7" r="2"/><circle cx="9" cy="17" r="2"/>',
    "power": '<path d="M12 4v7M7.5 6.8a7 7 0 1 0 9 0"/>',
}


def icon(name, size=24, color="currentColor"):
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" fill="none" stroke="{color}" '
            f'stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>')


def mark(width, behind):
    """The two play shapes. `behind` is the color under them: it cuts the gap."""
    def shape(path, color, stroke):
        return f'<path d="{path}" fill="{color}" stroke="{color}" stroke-width="{stroke}" stroke-linejoin="round"/>'
    front = "M492 352V672L752 512Z"
    return (f'<svg width="{width}" height="{width * 440 / 566:.1f}" viewBox="250 292 566 440">'
            + shape("M300 352V672L560 512Z", TEXT, 76) + shape(front, behind, 150) + shape(front, BLUE, 76) + "</svg>")


def logo():
    inner = mark(330, GROUND).replace("<svg ", '<svg x="95" y="128" ', 1)
    return ('<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="0 0 512 512">'
            f'<rect x="2" y="2" width="508" height="508" rx="114" fill="{GROUND}" stroke="{LINE}" stroke-width="4"/>'
            f"{inner}</svg>")


def project(name, state, percent=None):
    bar = ""
    if percent:
        bar = (f'<div style="height:3px;border-radius:2px;background:{LINE};margin-top:6px">'
               f'<div style="height:3px;border-radius:2px;width:{percent}%;background:{BLUE}"></div></div>')
    return (f'<div style="padding:8px 0"><div class="row"><span class="grow medium">{name}</span>'
            f'<span class="quiet small">{state}</span></div>{bar}</div>')


def panel():
    button = "height:32px;border-radius:8px;display:flex;align-items:center;justify-content:center;font-weight:600"
    foot = "height:32px;padding:0 9px;gap:7px"
    return f"""
<div style="width:320px;background:{GROUND};border:1px solid {LINE};border-radius:16px;overflow:hidden">
  <div class="row" style="padding:14px 16px 12px;gap:9px">{mark(22.7, GROUND)}<span class="grow strong">multflow</span>
    <span style="width:7px;height:7px;border-radius:50%;background:{TEXT};margin-right:-3px"></span><span class="quiet small">PC connected</span></div>
  <div class="card" style="margin:0 10px;padding:12px">
    <div class="row" style="gap:12px">
      <div class="row" style="width:40px;height:40px;border-radius:10px;background:{RAISED};justify-content:center">{icon("camera")}</div>
      <div><p class="strong" style="font-size:14px">a6400</p><p class="quiet">20 new clips, 0.5 GB</p></div></div>
    <div class="row" style="gap:8px;margin-top:12px">
      <span class="grow" style="{button};background:{TEXT};color:{GROUND}">Import</span>
      <span style="{button};width:32px;background:{RAISED}">{icon("eject", 17)}</span></div></div>
  <div style="padding:14px 16px 6px"><p class="quiet small" style="margin-bottom:2px">Projects on this Mac</p>
    {project("Coast drive", "78 clips ready")}{project("Harbor detail", "102 of 103 ready", 99)}{project("Test shoot", "6 clips ready")}</div>
  <div class="row" style="padding:6px 8px;border-top:1px solid {RAISED};color:#c9c9ce">
    <span class="row grow" style="{foot}">{icon("stack", 16)}Projects</span>
    <span class="row" style="{foot}">{icon("sliders", 16)}Settings</span>
    <span class="row" style="{foot}">{icon("power", 16)}</span></div>
</div>"""


def banner():
    """1000 x 470, without its tile, so the README banner and the social card share it."""
    return f"""
<div style="position:relative;width:1000px;height:470px">
  <div style="position:absolute;left:56px;top:0;bottom:0;width:480px;display:flex;flex-direction:column;justify-content:center">
    {mark(71.3, "#000")}
    <h1 style="margin-top:30px">Edit on either computer.<br>Relink nothing.</h1>
    <p class="quiet" style="font-size:18px;margin-top:16px;max-width:430px">Automatic proxies and one shared DaVinci Resolve project, on your own machines.</p>
  </div>
  <div style="position:absolute;right:72px;top:50%;transform:translateY(-50%)">{panel()}</div>
</div>"""


def arrow(left=False, right=False):
    heads = ("M16 8l-7 6 7 6" if left else "") + ("M284 8l7 6-7 6" if right else "")
    return (f'<svg width="100%" height="28" viewBox="0 0 300 28" fill="none" stroke="{BLUE}" stroke-width="2" '
            f'stroke-linecap="round" stroke-linejoin="round"><path d="M9 14H291"/><path d="{heads}"/></svg>')


def node(name, title, sub):
    return (f'<div class="card row" style="gap:14px;padding:13px 16px;width:272px"><span class="quiet">{icon(name)}</span>'
            f'<div><p class="medium" style="font-size:16px">{title}</p><p class="quiet" style="font-size:14px">{sub}</p></div></div>')


def flow():
    rows = [
        (("camera", "Your card", "Imported by multflow"), "Uploads by itself", arrow(right=True),
         ("folder", "Media folder", "Every original lives here")),
        (("laptop", "Ready to edit", "Plays locally, off the Wi-Fi"), "Proxies, always first", arrow(left=True),
         ("film", "Proxy maker", "A light copy of each clip")),
        (("note", "New sounds", "Saved while you edit"), "Both ways", arrow(True, True),
         ("note", "Shared sounds", "Music and effects")),
    ]
    body = "".join(
        f'<div class="row" style="gap:18px;margin-top:12px">{node(*mac)}<div class="grow" style="text-align:center">'
        f'<p style="font-size:15px">{label}</p>{line}</div>{node(*pc)}</div>' for mac, label, line, pc in rows)
    return (f'<div class="tile" style="padding:30px 36px"><div class="row" style="margin-bottom:6px">'
            f'<h2 class="grow">Mac laptop</h2><h2 style="width:272px">Windows desktop</h2></div>{body}</div>')


def heading(title, sub):
    return f'<h2 style="font-size:24px">{title}</h2><p class="quiet" style="font-size:16px;margin-top:4px">{sub}</p>'


def paths():
    files = ["coast-drive/card01/C0101.MP4", "coast-drive/music/theme.wav", "coast-drive/sfx/whoosh.wav"]
    cell = f'<div class="grow quiet" style="font:15px/1.6 ui-monospace,Menlo,monospace"><span style="color:{TEXT}">%s</span>%s<br>%s</div>'
    swap = (f'<svg width="44" height="20" viewBox="0 0 44 20" fill="none" stroke="{QUIET}" stroke-width="1.5" '
            'stroke-linecap="round" stroke-linejoin="round"><path d="M5 10h34M33 4l6 6-6 6M11 4l-6 6 6 6"/></svg>')
    rows = "".join(
        '<div class="card row" style="gap:24px;padding:13px 20px;margin-top:10px">'
        + cell % ("D:\\Media\\", "projects\\video\\", path.replace("/", "\\")) + swap
        + cell % ("~/ResolveLocal/", "projects/video/", path) + "</div>" for path in files)
    head = ('<div class="row quiet" style="gap:92px;padding:0 20px;margin-top:22px;font-size:15px">'
            '<span class="grow">On Windows</span><span class="grow">On the Mac</span></div>')
    return ('<div class="tile" style="padding:30px 36px">'
            + heading("One project, two computers, nothing to relink",
                      "Resolve swaps the start of each path, so both computers find the same file.")
            + head + rows + "</div>")


def timing():
    measured = [("50 MB clip", 13.1), ("55 MB clip", 22.6), ("96 MB clip", 13.0)]
    rows = "".join(
        f'<div class="row" style="gap:20px;margin-top:18px;font-size:16px"><span style="width:100px">{name}</span>'
        f'<div class="grow" style="height:8px;border-radius:4px;background:{RAISED}">'
        f'<div style="height:8px;border-radius:4px;width:{seconds / 25 * 100:.1f}%;background:{TEXT}"></div></div>'
        f'<span class="strong" style="width:48px;text-align:right">{seconds:.0f} s</span></div>'
        for name, seconds in measured)
    return ('<div class="tile" style="padding:30px 36px">'
            + heading("From copied to ready in seconds",
                      "Time from a clip finishing its copy to the desktop to its proxy being on the laptop.")
            + f'<div style="margin-top:12px">{rows}</div><p class="quiet" style="font-size:14px;margin-top:24px">'
            "One test: three camera clips, both computers on home Wi-Fi.</p></div>")


# name: (width, height, body)
PICTURES = {
    "hero": (1000, 470, f'<div class="tile"></div><div style="position:relative">{banner()}</div>'),
    "flow": (1000, 334, flow()),
    "paths": (1000, 414, paths()),
    "timing": (1000, 276, timing()),
    "social": (1280, 640, f'<div style="width:1280px;height:640px;background:#000;display:flex;align-items:center">'
                          f'<div style="zoom:1.28">{banner()}</div></div>'),
    "logo": (512, 512, logo()),
}

if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("usage: pictures.py OUTPUT_DIR")
    out = pathlib.Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    docs = pathlib.Path(__file__).resolve().parent
    (docs / "logo.svg").write_text(logo() + "\n")
    for name, (width, height, body) in PICTURES.items():
        page = out / f"{name}.html"
        page.write_text(f"<!doctype html><meta charset=utf-8><style>{CSS}</style><body>{body}")
        print(f'shot "{page}" {width} {height} "{docs / name}.png"')
