#!/usr/bin/python3
"""Copy a camera card into ResolveLocal; resolve-proxy-sync.py then uploads it. Never writes to the card.

--cards | --config | --upload | --import (JSON on stdin) | --settings (JSON on stdin)
--connection | --test-connection (JSON) | --connect (JSON) | --folders | --mark-projects (JSON) | --accept-library (JSON)
"""
from pathlib import Path
import contextlib, errno, hashlib, importlib.util, io, json, os, plistlib, re, shlex, shutil, signal, stat
import subprocess, sys, tempfile, threading, time

spec = importlib.util.spec_from_file_location("sync", Path(__file__).with_name("resolve-proxy-sync.py"))
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)

MODELS = {"ILCE-6400": "a6400", "ILME-FX3": "fx3"}
CAMERA = ("DCIM", "PRIVATE/M4ROOT", "PRIVATE/AVCHD")
ICONS = ("mirrorless", "action", "cinema", "drone", "card", "drive")
EPOCH = 621355968000000000  # Windows ticks at 1970, as in the manifest stamps
HERE, Here = sync.HERE, sync.HERE[0].upper() + sync.HERE[1:]  # in messages
SHELL = "PowerShell" if sync.WINDOWS else "Terminal"
if sync.WINDOWS:
    import ctypes
    from ctypes import wintypes

    KERNEL = ctypes.WinDLL("kernel32", use_last_error=True)
    KERNEL.CreateFileW.restype = wintypes.HANDLE  # without the types a 64-bit handle is cut short
    KERNEL.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    KERNEL.CloseHandle.argtypes = [wintypes.HANDLE]
    KERNEL.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                       ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
else:
    import fcntl
    NOCACHE = getattr(fcntl, "F_NOCACHE", 48)


class Cancelled(BaseException):
    pass


def emit(answer):
    print(json.dumps(answer), flush=True)


def config():
    return json.loads(sync.CONFIG.read_text(encoding=sync.CONFIG_CODING))


def save_config(changes):
    """changes(current) returns the keys to replace. Reads again so nothing saved meanwhile is lost."""
    try:
        held = sync.lock("multflow-config.lock", 10)
    except BlockingIOError:
        raise ValueError("The settings are being saved by something else. Try again.")
    with held:
        current = config()
        current.update(changes(current))
        tmp = sync.CONFIG.with_name(sync.CONFIG.name + ".new")
        tmp.write_text(json.dumps(current, indent=2) + "\n")
        sync.replace(tmp, sync.CONFIG)


def legal(name):
    """One folder or device name that Windows can store and the sync will not skip."""
    return bool(isinstance(name, str) and name and not name.startswith(".") and name[-1] not in ". "
                and not re.search(r'[<>:"/|?*\\\x00-\x1f]', name)
                and not re.match(r"(con|prn|aux|nul|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])\s*(\.|$)", name, re.I)
                and name.lower() not in ("proxy", "proxymedia", "cacheclip"))


@contextlib.contextmanager
def open_volume(letter, access=0):
    """A handle on \\\\.\\X:. With access 0 it only answers questions about the device."""
    handle = KERNEL.CreateFileW("\\\\.\\" + letter + ":", access, 3, None, 3, 0, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield handle
    finally:
        KERNEL.CloseHandle(handle)


def ioctl(handle, code, data=b"", size=0):
    out, got = ctypes.create_string_buffer(size or 1), wintypes.DWORD()
    if not KERNEL.DeviceIoControl(handle, code, data or None, len(data), out, size, ctypes.byref(got), None):
        raise ctypes.WinError(ctypes.get_last_error())
    return out.raw[:got.value]


def on_usb(letter):
    try:
        with open_volume(letter) as handle:  # IOCTL_STORAGE_QUERY_PROPERTY; bus type 7 is USB
            found = ioctl(handle, 0x2D1400, bytes(12), 1024)
    except OSError:
        return False
    return len(found) >= 32 and int.from_bytes(found[28:32], "little") == 7


def volume_info(root):
    """(label, serial) of the volume at root, or None when there is none, as in an empty card reader."""
    name, serial = ctypes.create_unicode_buffer(261), wintypes.DWORD()
    if not KERNEL.GetVolumeInformationW(root, name, 261, ctypes.byref(serial), None, None, None, 0):
        return None
    return name.value, f"{serial.value >> 16:04X}-{serial.value & 0xFFFF:04X}"


def windows_volumes():
    """Removable drives and USB disks. Never a network drive, C:, or the disk holding ResolveLocal."""
    KERNEL.SetErrorMode(1)  # an empty card reader must not put up a dialog
    taken = {"C:", os.environ.get("SystemDrive", "C:").upper(), os.path.splitdrive(os.path.realpath(sync.FARM))[0].upper()}
    mask, found = KERNEL.GetLogicalDrives(), []
    for i, letter in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
        if not mask >> i & 1 or letter + ":" in taken:
            continue
        root = letter + ":\\"
        kind = KERNEL.GetDriveTypeW(root)  # 2 removable, 3 fixed: internal disks too, so ask for the bus
        if (kind == 2 or kind == 3 and on_usb(letter)) and volume_info(root):
            found.append(root)
    return found


def volumes():
    """Mounted external or removable drives and disk images."""
    if sync.WINDOWS:
        return windows_volumes()
    # The mount table first: touching a dead network share can hang.
    table = subprocess.run(["/sbin/mount"], capture_output=True, text=True, errors="replace").stdout
    found = []
    for path, flags in re.findall(r"^.+? on (/Volumes/.+) \(([^()]*)\)$", table, re.M):
        flags = flags.split(", ")
        if "local" not in flags or "nobrowse" in flags:
            continue
        try:
            info = plistlib.loads(subprocess.run(["/usr/sbin/diskutil", "info", "-plist", path],
                                                 capture_output=True, timeout=15, check=True).stdout)
        except (OSError, subprocess.SubprocessError, plistlib.InvalidFileException):
            continue
        if info.get("RemovableMediaOrExternalDevice") or info.get("RemovableMedia") or info.get("Internal") is False:
            found.append(path)
    return found


def label(volume):
    """What a card is called: its folder's name. A Windows drive has none, so its label, else its serial."""
    name = Path(volume).name
    if name or not sync.WINDOWS:
        return name
    found = volume_info(str(Path(volume)))
    return (found[0] or found[1]) if found else ""


def identify(volume):
    """An id that survives reformatting the card."""
    volume = Path(volume)
    clips = volume / "PRIVATE/M4ROOT/CLIP"
    for xml in [x for x in sorted(clips.glob("*M01.XML")) if not x.name.startswith(".") and not x.is_symlink()][:20]:
        with open(xml, "rb") as f:
            model = re.search(rb'<Device\b[^>]*\bmodelName="([^"]{1,64})"', f.read(65536))
        if model:
            return "sony:" + model.group(1).decode(errors="replace")
    if any(any(volume.glob(p)) for p in ("DJI_*", "DCIM/DJI*", "DCIM/*/DJI_*")):
        return "dji:" + label(volume)
    return "volume:" + label(volume)


def device(ident, volume, devices):
    kind, _, value = ident.partition(":")
    slug = re.sub(r"[^a-z0-9]", "", label(volume).lower())
    if kind == "sony" and value in MODELS:
        name, folder = MODELS[value], MODELS[value] + "footage"
    elif kind == "dji":
        name, folder = "DJI", "djifootage"
    else:
        name, folder = slug or "card", slug + "footage"
    saved = devices.get(ident, {})
    return saved.get("name", name), saved.get("folder", folder)


def icon(ident, devices, otherwise):
    """The saved icon, else by maker; otherwise is "card" or "drive" for what has no known maker."""
    saved = devices.get(ident, {}).get("icon")
    if saved in ICONS:
        return saved
    for prefix, found in (("sony:ILCE", "mirrorless"), ("sony:ILME", "cinema"), ("dji:", "action")):
        if ident.startswith(prefix):
            return found
    return otherwise


def remembered(c):
    """The saved devices, each complete: a hand-edited entry must not stop the app reading the answer."""
    stored, devices = c.get("devices"), {}
    for ident, saved in (stored.items() if isinstance(stored, dict) else ()):
        saved = saved if isinstance(saved, dict) else {}
        name, folder = device(ident, ident.partition(":")[2], {})
        devices[ident] = {"name": saved["name"] if legal(saved.get("name")) else name,
                          "folder": saved["folder"] if legal(saved.get("folder")) else folder}
        if saved.get("icon") in ICONS:
            devices[ident]["icon"] = saved["icon"]
    return devices


def stored(c):
    """config.json's device entries as they are, leaving out any that are damaged."""
    devices = c.get("devices")
    return {k: v for k, v in devices.items() if isinstance(v, dict)} if isinstance(devices, dict) else {}


def setup():
    """The settings alone, without looking at any drive."""
    c = config()
    devices = remembered(c)
    return {"categories": sync.LEVELS, "folders": c.get("project_folders", []),
            "keep_local": c.get("keep_local", []), "devices": devices, "settings": sync.preferences(c)}


def scan(volume):
    """([(path, name, stat)] to import, {extension: count} of everything left behind)."""
    files, other = [], {}

    def fail(error):
        raise error  # a card pulled halfway must not look like a smaller card

    for base, dirs, names in os.walk(volume, onerror=fail):
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and not (sync.WINDOWS and d.lower() in ("$recycle.bin", "system volume information")))
        parts = os.path.relpath(base, volume).upper().split(os.sep)
        extra = "M4ROOT" in parts and {"THMBNL", "SUB"} & set(parts[parts.index("M4ROOT") + 1:])
        for name in sorted(names):
            if name.startswith("."):
                continue
            path = os.path.join(base, name)
            info = os.lstat(path)
            ext = os.path.splitext(name)[1].lower()
            if not extra and ext in sync.UPLOAD and stat.S_ISREG(info.st_mode) and info.st_size:
                files.append((path, name, info))
            else:
                other[ext] = other.get(ext, 0) + 1
    return files, other


def projects():
    """(active, finished) project paths."""
    pins = {sync.fold(p) for p in sync.read_set(sync.PINS)}
    known = sorted(sync.read_set(sync.PINS.with_name("projects.txt")))
    return [p for p in known if sync.fold(p) in pins], [p for p in known if sync.fold(p) not in pins]


def linked(rel):
    """The first part of rel that is a link in ResolveLocal, or None. Looks no further, so never at the share."""
    parts = rel.split("/")
    for i in range(1, len(parts) + 1):
        node = "/".join(parts[:i])
        if os.path.islink(os.path.join(sync.FARM, node)):
            return node


def local(rel):
    """Stat of a real file in ResolveLocal, without following a link to the share."""
    path = sync.FARM
    try:
        for part in rel.split("/"):
            path = os.path.join(path, part)
            info = os.lstat(path)
            if stat.S_ISLNK(info.st_mode):
                return None
    except OSError:
        return None
    return info if stat.S_ISREG(info.st_mode) else None


def pending():
    """{rel: size} of imported files the PC does not have yet."""
    seen = {sync.fold(r): u for r, u in sync.uploads().items()}
    found = {}
    for rel in sync.read_set(sync.PINS.with_name("imports.txt")):
        info, last = local(rel), seen.get(sync.fold(rel), {})
        if info and not (last.get("status") == "done"
                         and [last["size"], last["mtime"]] == [info.st_size, info.st_mtime_ns]):
            found[sync.fold(rel)] = rel, info.st_size
    return dict(found.values())


def upload_total():
    left = pending()
    return {"files": len(left), "bytes": sum(left.values())}


def original(name):
    """The card's name for a clip that choose() may have numbered."""
    return sync.fold(re.sub(r" \(\d+\)(?=\.[^.]*$)", "", name))


def imported():
    """{(name, size): [(mtime seconds, rel)]} of every clip in any project on the PC, or on its way there."""
    found, (entries, stamps) = {}, manifest()
    for rel, size in entries.items():
        if rel in stamps and rel.startswith("projects/video/") and not sync.is_proxy(rel) and not rel.endswith(".part"):
            found.setdefault((original(os.path.basename(rel)), size), []).append(((int(stamps[rel]) - EPOCH) / 1e7, rel))
    for rel, size in pending().items():
        info = local(rel)
        if info:
            found.setdefault((original(os.path.basename(rel)), size), []).append((info.st_mtime, rel))
    return found


def fresh(files, have):
    """The files of scan() that no project has yet. Look-alikes on one card count as there only if each has its copy."""
    def alike(info, times):
        return sum(abs(when - info.st_mtime) <= 2 for when, _ in times)

    card = {}
    for _, name, info in files:
        card.setdefault((original(name), info.st_size), []).append((info.st_mtime, None))
    return [(path, name, info) for path, name, info in files
            if alike(info, have.get((original(name), info.st_size), ()))
            < alike(info, card[original(name), info.st_size])]


def shoots(files):
    """The files of scan() in filming order, one list per shoot."""
    # A longer pause than this starts a new shoot: on sorted footage 4 hours never mixed two projects.
    groups, last, gap = [], float("-inf"), sync.PREF["shoot_gap_hours"] * 3600
    for item in sorted(files, key=lambda f: f[2].st_mtime):
        if item[2].st_mtime - last > gap:
            groups.append([])
        groups[-1].append(item)
        last = item[2].st_mtime
    return groups


def span(shoot):
    return [int(shoot[0][2].st_mtime), int(shoot[-1][2].st_mtime)]


def projects_of(shoot, have):
    """Short names of the projects that hold clips of this shoot."""
    rels = (rel for _, name, info in shoot for when, rel in have.get((original(name), info.st_size), ())
            if abs(when - info.st_mtime) <= 2)
    return sorted({p.rsplit("/", 1)[-1] for p in map(sync.project, rels) if p})


def described(shoot, new, have):
    added = [info.st_size for path, _, info in shoot if path in new]
    start, end = span(shoot)
    return {"start": start, "end": end, "count": len(shoot), "bytes": sum(i.st_size for _, _, i in shoot),
            "new_count": len(added), "new_bytes": sum(added), "projects": projects_of(shoot, have)}


def cards():
    c, have = config(), imported()
    devices, found, others, unreadable = remembered(c), [], [], []
    for path in volumes():
        ident, volume = None, Path(path)
        try:
            ident = identify(path)
            name, folder = device(ident, path, devices)
            camera = any((volume / d).is_dir() for d in CAMERA)
            if not (camera or ident in devices):
                others.append({"path": path, "name": label(volume), "id": ident, "icon": icon(ident, devices, "drive")})
                continue
            files, other = scan(path)
        except OSError:  # one unreadable drive must not hide the rest
            if os.path.isdir(path):  # else it was just pulled out
                try:
                    camera = any((volume / d).is_dir() for d in CAMERA)
                except OSError:
                    camera = False
                if camera or {ident, "volume:" + label(volume), "dji:" + label(volume)} & set(devices):
                    unreadable.append(label(volume))
            continue
        new = fresh(files, have)
        paths = {p for p, _, _ in new}
        found.append({"path": path, "name": name, "id": ident, "saved": ident in devices, "folder": folder,
                      "icon": icon(ident, devices, "card" if camera else "drive"),
                      "count": len(files), "bytes": sum(i.st_size for _, _, i in files), "other": other,
                      "new_count": len(new), "new_bytes": sum(i.st_size for _, _, i in new),
                      "shoots": [described(s, paths, have) for s in reversed(shoots(files))]})
    active, finished = projects()
    # A new shoot is a project here before the PC's file list names it, so a second camera can join it.
    known = set(map(sync.fold, active + finished))
    active += sorted({p for p in map(sync.project, pending()) if p and sync.fold(p) not in known})
    return {"cards": found, "others": others, "categories": sync.LEVELS, "folders": c.get("project_folders", []),
            "devices": devices, "settings": sync.preferences(c), "projects": active, "finished": finished, "upload": upload_total(),
            "filled": sorted({p for p in map(sync.project, manifest()[0]) if p}),
            "share": re.split(r"[/\\]", sync.REMOTE)[-1], "unreadable": unreadable}


def manifest():
    """(entries, stamps) of the PC's last file list; empty before the first sync."""
    return sync.parse(sync.MANIFEST.read_bytes()) if sync.MANIFEST.exists() else ({}, {})


def spelled(parts, entries):
    """parts, spelled like the folders that already exist here, on the PC or in the settings."""
    pc = {}
    for rel in entries:
        names = rel.split("/")
        for i in range(1, len(names)):
            pc[sync.fold("/".join(names[:i]))] = names[i - 1]
    done, linked = [], False
    for part in parts:
        here = os.path.join(sync.FARM, *done)
        names = os.listdir(here) if not linked and os.path.isdir(here) else []  # never list through a link
        if part not in names:
            other = [n for n in names if sync.fold(n) == sync.fold(part)]
            known = pc.get(sync.fold("/".join(done + [part])))
            levels = [n for n in sync.LEVELS if len(done) == 2 and sync.fold(n) == sync.fold(part)]
            part = (other + ([known] if known else []) + levels + [part])[0]
        done.append(part)
        linked = linked or os.path.islink(os.path.join(sync.FARM, *done))
    return done


def holds(project):
    """Whether project has something in ResolveLocal. A link to the share counts and is never looked into."""
    node = linked(project)
    if node:
        return node == project  # below a linked folder nothing is known here
    path = os.path.join(sync.FARM, project)
    return os.path.isdir(path) and any(not name.startswith(".") for name in os.listdir(path))


def refuse_finished(project):
    if sync.fold(project) in map(sync.fold, projects()[1]):
        raise ValueError("This project is finished. Open Projects and choose Cache for it first, or use a new name.")


def on_pc(folder, entries, stamps):
    """{folded name: [(size, mtime seconds)]} of what the PC lists in folder."""
    found, wanted = {}, sync.fold(folder)
    for rel, size in entries.items():
        parent, _, name = rel.rpartition("/")
        if sync.fold(parent) == wanted:
            stamp = stamps.get(rel)
            found.setdefault(sync.fold(name), []).append((size, stamp and (int(stamp) - EPOCH) / 1e7))
    return found


def existing(folder, pc):
    """on_pc() plus what is in folder here."""
    found = {name: list(files) for name, files in pc.items()}
    here = os.path.join(sync.FARM, folder)
    if not linked(folder) and os.path.isdir(here):
        for item in os.scandir(here):
            # Windows lists sizes and times that can be old, so ask the file itself.
            info = os.lstat(item.path) if sync.WINDOWS else item.stat(follow_symlinks=False)
            # A link or folder holds its name; a link's size and time come from the PC's list.
            found.setdefault(sync.fold(item.name), []).append(
                (info.st_size, info.st_mtime) if stat.S_ISREG(info.st_mode) else (None, None))
    return found


def choose(name, info, there, claimed):
    """(name to use, already imported). Claimed names belong to other card files of this run."""
    stem, ext = os.path.splitext(name)
    candidate, n = name, 1
    while True:
        key = sync.fold(candidate)
        if key not in claimed:
            if key not in there:
                return candidate, False
            if any(size == info.st_size and when is not None and abs(when - info.st_mtime) <= 2
                   for size, when in there[key]):  # exFAT keeps times to 2 seconds
                return candidate, True
        n += 1
        candidate = f"{stem} ({n}){ext}"


@contextlib.contextmanager
def uncancelled():
    """Holds a cancel back until the block is done."""
    if sync.WINDOWS:  # no signal masks there
        caught = []
        before = signal.signal(signal.SIGTERM, lambda *a: caught.append(a))
        try:
            yield
        finally:
            signal.signal(signal.SIGTERM, before)
            if caught and callable(before):
                before(*caught[0])
    else:
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
        try:
            yield
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)


def expand(dest, project, pin=False):
    """Make dest a real folder inside ResolveLocal, keeping everything beside it linked to the share."""
    try:
        held = sync.lock("resolve-proxy-sync.lock", 180)
    except BlockingIOError:
        raise ValueError("multflow has been copying for 3 minutes without a break. Nothing was imported. "
                         "Try again shortly.")
    with held:
        sync.finish_regroup()
        refuse_finished(project)
        refuse_overlap(project)  # again: a pass may have added one since
        if pin:
            sync.save_set(sync.PINS, sync.read_set(sync.PINS) | {project})
        parts = dest.split("/")
        prefixes = ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]
        top = linked(dest)
        if top:
            if not sync.MANIFEST.exists():
                raise ValueError("Connect to the PC once before importing into this folder.")
            entries = manifest()[0]  # read before anything is unlinked
            sync.settled_path().unlink(missing_ok=True)  # the next pass repairs whatever a crash leaves
        if sync.project(project + "/clip.mp4") != project:
            # Saved while the sync's lock is held and before anything is copied, so it never
            # sees these clips without knowing their project.
            def register(c):
                listed = c.get("projects")
                return {"projects": [*(listed if isinstance(listed, list) else []), project]}

            save_config(register)
            sync.PROJECTS = sync.PROJECTS | {sync.fold(project)}
        with uncancelled():
            if top:
                os.unlink(os.path.join(sync.FARM, top))
            for prefix in prefixes:
                path = os.path.join(sync.FARM, prefix)
                if not os.path.isdir(path):
                    os.mkdir(path)
            if top:
                nodes = sync.plan({r: n for r, n in entries.items() if not sync.is_proxy(r)}, existing=prefixes)[1]
                for node in nodes:
                    if node.startswith(top + "/"):
                        # Windows must be told a link leads to a folder: one that is not in the file list.
                        sync.set_link(node, os.path.join(sync.REMOTE, node), node not in entries)
        real, inside = os.path.realpath(os.path.join(sync.FARM, dest)), os.path.join(os.path.realpath(sync.FARM), dest)
        if os.path.normcase(os.path.normpath(real)) != os.path.normcase(os.path.normpath(inside)):
            raise ValueError("The destination folder is not inside ResolveLocal. Nothing was imported.")


def digest(path):
    """SHA-256 of what is on the disk, not of what is still in memory."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        # shortcut: Windows may answer from its cache, so this check read can miss a bad write; open unbuffered
        # (FILE_FLAG_NO_BUFFERING) if that ever matters.
        if not sync.WINDOWS:
            fcntl.fcntl(f, NOCACHE, 1)
        while block := f.read(4 << 20):
            h.update(block)
    return h.hexdigest()


def copy(source, part, info, tick):
    """A verified copy of source at part, with the card's time."""
    h, size = hashlib.sha256(), 0
    # A leftover partial may be the same file as a published clip (killed between link and unlink): never rewrite it.
    if os.path.lexists(part):
        os.unlink(part)
    fd = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL
                 | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0), 0o644)
    with open(fd, "wb") as out, open(source, "rb") as f:
        if not sync.WINDOWS:
            fcntl.fcntl(out, NOCACHE, 1)
        while block := f.read(4 << 20):
            h.update(block)
            out.write(block)
            size += len(block)
            tick(len(block) / 2)  # the other half is the check below
        out.flush()
        os.fsync(out.fileno())
    if size != info.st_size or digest(part) != h.hexdigest():
        raise ValueError(f"The copy of {os.path.basename(source)} did not match the card. It was not kept.")
    tick(size / 2)
    os.utime(part, ns=(info.st_mtime_ns, info.st_mtime_ns))


def publish(part, rel, imports):
    """Give part its final name without replacing anything. False if the name was just taken."""
    listed = sync.PINS.with_name("imports.txt")
    added = sync.fold(rel) not in map(sync.fold, imports)
    if added:
        # Listed before the clip appears: the sync's uploader treats listed files as card imports.
        imports.add(rel)
        sync.save_set(listed, imports)
    try:
        os.link(part, os.path.join(sync.FARM, rel))
    except OSError as e:
        if added:
            imports.discard(rel)
            sync.save_set(listed, imports)
        if isinstance(e, FileExistsError):
            return False
        raise
    return True


# ---- Connection

def holds_data():
    """Whether this Mac already has something from, or for, the storage computer."""
    lists = [sync.PINS] + [sync.PINS.with_name(n) for n in ("projects.txt", "imports.txt", "proxies.txt")]
    return bool(any(map(sync.read_set, lists)) or sync.uploads()
                or next(sync.cached(), None) or next(sync.cached(partial=True), None)
                or os.path.isdir(sync.FARM) and next(sync.local_files(), None))


def stored_config():
    """(config.json as a dict, whether it is there but damaged)."""
    try:
        c = json.loads(sync.CONFIG.read_text(encoding=sync.CONFIG_CODING))
    except FileNotFoundError:
        return {}, False
    except ValueError:
        return {}, True
    return (c, False) if isinstance(c, dict) else ({}, True)


def locks(c):
    """Whether this Mac is tied to the computer in c. Not to one it cannot name: the form must stay usable."""
    try:
        sync.connection(c)
    except ValueError:
        return False
    return holds_data()


def connection_state():
    c, damaged = stored_config()
    stranger = sync.PINS.with_name("stranger.txt")
    answer = {"configured": False, "locked": locks(c), "problem": None,
              "stranger": {"id": stranger.read_text(), "message": sync.STRANGER} if stranger.exists() else None,
              **{k: c[k] if isinstance(c.get(k), str) else "" for k in sync.FIELDS}}
    if damaged:
        answer["problem"] = "The settings file is damaged. Saving this page writes a new one and keeps the old beside it."
    elif c:
        try:
            sync.checked(c)
            answer["configured"] = True
        except (ValueError, AttributeError) as e:
            answer["problem"] = f"The saved settings have a problem: {e}."
    return answer


def asked(q):
    """The connection form, tidied and checked."""
    if not isinstance(q, dict) or set(q) - set(sync.FIELDS):
        raise ValueError("Unknown setting.")
    q = {k: v.strip() if isinstance(v, str) else v for k, v in q.items()}
    if isinstance(q.get("root"), str):
        root = q["root"]
        # A backslash in a Mac path is not a separator: leave it for the check to refuse.
        q["root"] = (root if sync.on_mac(root) else root.replace("\\", "/")).rstrip("/")
    return sync.connection(q)


def connect(q):
    q = asked(q)
    sync.CONFIG.parent.mkdir(parents=True, exist_ok=True)
    try:
        held = sync.lock("multflow-config.lock", 10)
    except BlockingIOError:
        raise ValueError("The settings are being saved by something else. Try again.")
    with held:
        old, damaged = stored_config()
        if locks(old):
            for key in ("host", "root", "share"):
                if old[key].casefold() != q[key].casefold():
                    raise ValueError(f"{Here} already holds projects from that computer, so the computer, its folder "
                                     "and the shared folder cannot be changed. Nothing was saved.")
                q[key] = old[key]  # the mounted folder's name is matched case and all
        first = not old and not damaged
        mappings = {"~/ResolveLocal": q["root"] if sync.on_mac(q["root"]) else q["root"].replace("/", "\\"),
                    "~/ResolveLocal/projects": f"/Volumes/{q['share']}/projects"}
        if sync.WINDOWS:  # nothing is mounted there, so there is no second row
            del mappings["~/ResolveLocal/projects"]
        fresh = {**sync.DEFAULTS, "project_folders": [], "devices": {}, "keep_local": [], "mappings": mappings}
        new = {**fresh, **old, **q}
        moved = (old.get("root"), old.get("share")) != (q["root"], q["share"])
        if moved and isinstance(new["mappings"], dict):
            new["mappings"] = {**new["mappings"], **mappings}
        try:
            sync.checked(new)
        except (ValueError, AttributeError):  # a key the form does not show is damaged
            damaged, new = True, {**fresh, **old, **q}
            for key in ("project_levels", "keep_local", "mappings"):
                try:
                    sync.checked({**fresh, **q, key: new.get(key, {})})
                except (ValueError, AttributeError):
                    new.pop(key, None)
                    if key in fresh:
                        new[key] = fresh[key]
        if damaged:
            shutil.copy2(sync.CONFIG, sync.CONFIG.with_name(f"config.json.damaged-{time.time_ns()}"))
        if not new["login"]:
            del new["login"]
        if first and not holds_data() and not sync.PINS.with_name("projects.txt").exists():
            # Before config.json, so the sync cannot run in between.
            sync.write(sync.PINS.with_name("fresh.txt"), "")
        tmp = sync.CONFIG.with_name(sync.CONFIG.name + ".new")
        tmp.write_text(json.dumps(new, indent=2) + "\n")
        sync.replace(tmp, sync.CONFIG)
    if first:
        kickstart()


def kickstart():
    """Fetch the first file list now instead of at the agent's next turn."""
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        command = (["schtasks", "/Run", "/TN", "multflow sync"] if sync.WINDOWS else
                   ["/bin/launchctl", "kickstart", f"gui/{os.getuid()}/local.multflow.sync"])
        subprocess.run(command, capture_output=True, timeout=10)


def accept_library(q):
    """The person says the other media folder is theirs. Only the one they were shown, and only if still there."""
    if not isinstance(q, dict) or set(q) != {"library"} or not isinstance(q["library"], str):
        raise ValueError("Unknown setting.")
    stranger = sync.PINS.with_name("stranger.txt")
    if not stranger.exists() or stranger.read_text() != q["library"]:
        raise ValueError("That is not the folder multflow is asking about. Nothing was changed.")
    try:
        now = sync.windows_library()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        raise ValueError("Could not ask the storage computer. Nothing was changed. Try again when it is on.")
    if now != q["library"]:
        raise ValueError("The storage computer now answers with a different folder. Nothing was changed.")
    sync.write(sync.PINS.with_name("library.txt"), now)
    stranger.unlink(missing_ok=True)
    sync.settled_path().unlink(missing_ok=True)


def remote(target, command, data="", timeout=15):
    """One question to the PC on a connection of its own, with the sync's host key rules."""
    opts = ["-o", "ControlMaster=no", "-o", "ControlPath=none", "-o", "ConnectTimeout=8", *sync.options()]
    try:
        # Windows ssh can hang on an input pipe that is already at its end.
        feed = {"input": data} if data else {"stdin": subprocess.DEVNULL}
        return subprocess.run(["ssh", *opts, target, command], **feed, capture_output=True, text=True,
                              errors="replace", timeout=timeout)
    except subprocess.TimeoutExpired:
        return subprocess.CompletedProcess([], 255, "", "timed out")


def unc(q):
    return "\\\\" + q["address"] + "\\" + q["share"]


def quoted(word):
    """word as one PowerShell or Terminal argument."""
    if not sync.WINDOWS:
        return shlex.quote(word)
    return word if re.fullmatch(r"[\w.@-]+", word) else "'" + word.replace("'", "''") + "'"


def windows_share(q, listed, step):
    """The share step on Windows: the share shows the media folder, and a link to a file there works."""
    share, signin = unc(q), f"cmdkey /add:{quoted(q['address'])} /user:{quoted(q['user'])} /pass"
    try:
        info = os.stat(os.path.join(share, ".manifest.tsv"))
        same = info.st_size == listed[0] and abs(info.st_mtime - listed[1]) <= 2
    except FileNotFoundError:
        same = False
    except OSError:
        return step("share", False, f"Windows could not open {share}. Run the command below in PowerShell to save the "
                    "password for the shared folder, then test again.", signin)
    if not same:
        return step("share", False, f"The shared folder {q['share']} does not match {q['root']}. On the storage "
                    "computer, share exactly that folder. If files are arriving there right now, test again in a minute.")
    try:
        with tempfile.TemporaryDirectory() as folder:
            link = os.path.join(folder, "link")
            os.symlink(os.path.join(share, ".manifest.tsv"), link)
            with open(link, "rb") as f:
                f.read(1)
    except OSError as e:
        if getattr(e, "winerror", None) == 1314:
            return step("share", False, "Windows did not allow a link to the shared folder. Turn on Developer Mode "
                        "(the command below opens that page), then test again.", "start ms-settings:developers")
        return step("share", False, f"A link to a file in {share} could not be read ({e.strerror or e}).",
                    "fsutil behavior query SymlinkEvaluation")
    return step("share", True, "The shared folder is connected.")


def shared_list(folder):
    """(size, seconds) of the PC's file list as the share shows it. Through stat: a dead share must not hang us."""
    result = subprocess.run(["/usr/bin/stat", "-f", "%z %m", folder + "/.manifest.tsv"],
                            capture_output=True, text=True, timeout=8)
    if result.returncode:
        raise (PermissionError if "not permitted" in result.stderr else FileNotFoundError)(result.stderr)
    return tuple(int(n) for n in result.stdout.split())


# Runs on the PC. The one thing it writes is an empty test file, removed at once; ".part" keeps it out of the file list.
CHECK = sync.WHO + r"""
import json, os, subprocess, sys, time, uuid
root = json.loads(sys.stdin.readline())['root']
a = {'version': list(sys.version_info[:2]), 'folder': os.path.isdir(root), 'names': names()}
if a['folder']:
    probe = os.path.join(root, '.multflow-check-' + uuid.uuid4().hex + '.part')
    try:
        open(probe, 'x').close()
        a['writable'] = True
    except OSError:
        a['writable'] = False
    if os.path.exists(probe):
        try:
            os.remove(probe)
        except OSError:  # it may create but not delete
            a['left'] = os.path.basename(probe)
    try:
        s = os.stat(root + '.manifest.tsv')
        a['list'] = [s.st_size, int(s.st_mtime)]
    except OSError:
        pass
    a['ages'] = {}
    for n in ('.manifest.tsv', '.activity'):
        try:
            a['ages'][n] = time.time() - os.path.getmtime(root + n)
        except OSError:
            pass
    if '.manifest.tsv' in a['ages'] and min(a['ages'].values()) > 300 and os.name == 'nt':  # quiet: ask Windows
        q = ("$t = Get-ScheduledTask -TaskName ResolveProxyJob -ErrorAction Stop; $i = $t | Get-ScheduledTaskInfo; "
             "'{0} {1}' -f $t.State, [int]((Get-Date) - $i.LastRunTime).TotalSeconds")
        try:
            a['task'] = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', q],
                                       capture_output=True, text=True, timeout=15).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            a['task'] = ''
print(json.dumps(a))
"""


def login_problem(target, error, mac=False):
    """(message, command) for an ssh login that failed. Never a command that forgets a host key."""
    if "IDENTIFICATION HAS CHANGED" in error or "POSSIBLE DNS SPOOFING" in error:
        return (f"WARNING: the computer answering to this name is not the one {HERE} met before. That happens after "
                f"{'that computer' if mac else 'Windows'} is reinstalled, but it can also be another "
                "computer pretending. Do not continue until you know why it changed.", None)
    if "Host key verification failed" in error or "host key is known" in error:
        return (f"{Here} has not met that computer yet. On {HERE}, open {SHELL} and run the command below. "
                "Check that the fingerprint matches the storage computer, type yes, then test again.",
                "ssh " + quoted(target))
    if "Permission denied" in error:
        key = Path.home() / ".ssh/id_ed25519.pub"
        where = ("On the storage computer, turn on Remote Login (System Settings > General > Sharing) and add "
                 f"{HERE}'s public key to ~/.ssh/authorized_keys there." if mac else
                 f"Add {HERE}'s public key to the allowed keys on the storage computer (OpenSSH Server; for a Windows "
                 "administrator account that file is C:\\ProgramData\\ssh\\administrators_authorized_keys).")
        show, hint = "cat ~/.ssh/id_ed25519.pub", ""
        if sync.WINDOWS:
            show = 'Get-Content "$env:USERPROFILE\\.ssh\\id_ed25519.pub"'
            hint = "" if key.exists() else " Press Enter when it asks for a passphrase: the sync cannot type one."
        return (f"The storage computer did not accept {HERE}'s key. {where} The command below shows the key, or "
                f"makes one first.{hint}", show if key.exists() else "ssh-keygen -t ed25519")
    last = (error.strip().splitlines() or ["no answer"])[-1][:200]
    return (f"Signing in to the storage computer did not work ({last}). Check the sign-in name, and that "
            f"{'Remote Login is on' if mac else 'OpenSSH Server is running'} on the storage "
            "computer.", None)


def test_connection(q):
    """One line per step. Saves nothing. The only write is the test file of the folder step."""
    def step(name, ok, message, command=None):
        emit({"step": name, "ok": ok, "message": message, "command": command})
        return ok

    try:
        q = asked(q)
    except ValueError as e:
        return step("reach", False, f"Check what you typed on this page: {e}.")
    target = f"{q['login']}@{q['host']}" if q["login"] else q["host"]
    mac = sync.on_mac(q["root"])
    server_up = ("Remote Login is on (System Settings > General > Sharing)" if mac else
                 "OpenSSH Server is running on it")
    # ssh knows what an alias in its own settings stands for.
    found = subprocess.run(["ssh", "-G", target], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                           timeout=8).stdout
    ssh_config = dict(line.partition(" ")[::2] for line in found.splitlines())
    jumps = any(ssh_config.get(k, "none") != "none" for k in ("proxyjump", "proxycommand"))
    if not (jumps or sync.answers(ssh_config.get("hostname", q["host"]), ssh_config.get("port", 22))):
        return step("reach", False, f"{Here} cannot find {q['host']}. Check that the storage computer is on and on "
                    f"the same network (or Tailscale), and that {server_up}.")
    step("reach", True, "The storage computer answers.")
    result = remote(target, "exit")
    if result.returncode:
        return step("login", False, *login_problem(target, result.stderr, mac))
    step("login", True, f"{Here} can sign in.")
    result = remote(target, sync.python(CHECK, q["root"]), json.dumps({"root": q["root"] + "/"}) + "\n", 45)
    try:
        pc = json.loads(result.stdout)
    except ValueError:
        pc = {}
    if result.returncode or pc.get("version", [0]) < ([3, 9] if mac else [3, 11]):
        if mac:
            return step("tools", False, "On the storage computer, open Terminal and run the command below to get "
                        "Python. Then test again.", "xcode-select --install")
        return step("tools", False, "On the storage computer, install Python 3.11 or newer and tick \"Add python.exe "
                    "to PATH\" while installing. Then restart it.")
    step("tools", True, "The storage computer has what it needs.")
    access = "Read & Write access" if mac else "Modify rights"
    disk = (" For a folder on an external disk or in Documents, also turn on \"Allow full disk access for remote "
            "users\" under Remote Login there." if mac else "")
    if not pc.get("folder"):
        return step("folder", False, f"The storage computer has no folder {q['root']}. Check the spelling, or make "
                    f"that folder there.{disk}")
    if not pc.get("writable"):
        return step("folder", False, f"The sign-in {HERE} uses cannot write in {q['root']}: making a small test file "
                    f"(.multflow-check-…) failed. On the storage computer, give that account {access} to the folder."
                    f"{disk}")
    if pc.get("left"):
        return step("folder", False, f"The sign-in {HERE} uses can create files in {q['root']} but not delete them. On "
                    f"the storage computer, give that account {access}, and delete the test file {pc['left']}.{disk}")
    step("folder", True, "The media folder is there and can be written to.")

    mounted = "/Volumes/" + q["share"]
    server = not sync.WINDOWS and sync.sharing(q["address"]) and sync.server(mounted)
    if not sync.sharing(q["address"]):
        how = ("turn on File Sharing (System Settings > General > Sharing) and add the media folder" if mac else
               "share the media folder and allow file sharing through its firewall")
        step("share", False, f"File sharing does not answer at {q['address']}. On the storage computer, {how}.")
    elif sync.WINDOWS and "list" in pc:
        windows_share(q, pc["list"], step)
    elif not sync.WINDOWS and not server:
        step("share", False, f"The shared folder {q['share']} is not connected yet. Connect it in Finder "
             "(the button below does that) and sign in there.")
    elif not sync.WINDOWS and not sync.same_server(server, q["address"], q["host"], pc.get("names", [])):
        step("share", False, f"{q['share']} is connected from another computer ({server}). Eject it in Finder, then "
             f"connect the one at {q['address']}.")
    elif "list" not in pc:
        step("share", False, "The shared folder can only be checked once the proxy job has run on the storage computer.")
    else:
        try:
            size, seconds = shared_list(mounted)
            same = size == pc["list"][0] and abs(seconds - pc["list"][1]) <= 2
        except PermissionError:
            step("share", False, f"This Mac could not look inside {q['share']}. Allow multflow in System Settings > "
                 "Privacy & Security > Files and Folders, then test again.")
        except (OSError, ValueError, subprocess.SubprocessError):
            same = False
            step("share", False, f"The shared folder {q['share']} is not the folder {q['root']}. On the storage "
                 "computer, share exactly that folder.")
        else:
            step("share", same, "The shared folder is connected." if same else
                 f"The shared folder {q['share']} does not match {q['root']}. On the storage computer, share exactly "
                 "that folder. If files are arriving there right now, test again in a minute.")

    ages, task = pc.get("ages", {}), pc.get("task", "").split()
    log = ("check ~/Library/Logs/multflow-proxyjob.log. Also check that the computer is not asleep and someone is "
           "logged in.")
    if ".manifest.tsv" not in ages:
        step("proxies", False, "The proxy job has not run yet. On the storage computer, " +
             (f"install it with mac-storage/install.sh, then {log}" if mac else
              "install it and check the task ResolveProxyJob."))
    elif min(ages.values()) <= 300 or len(task) == 2 and (task[0] == "Running" or int(task[1]) <= 600):
        step("proxies", True, "The proxy job is running.")
    else:
        step("proxies", False, "The proxy job looks stopped. On the storage computer, " +
             (log if mac else "open Task Scheduler and run ResolveProxyJob. Also check that the computer is not "
              "asleep."))


# ---- Folders as projects

def folders():
    """What to ask about, once the PC's file list is here."""
    if not sync.MANIFEST.exists():
        return {"ready": False, "folders": []}
    rels = set(manifest()[0])
    if os.path.isdir(sync.FARM):
        rels |= {rel for rel, _ in sync.local_files()}
    return {"ready": True, "folders": sync.questions(rels, sync.registered({"projects": config().get("confirmed")}))}


def mark_projects(q):
    if not isinstance(q, dict) or set(q) - {"projects", "confirmed"}:
        raise ValueError("Unknown setting.")
    chosen, confirmed = q.get("projects", []), q.get("confirmed", [])
    for paths, deepest in ((chosen, 5), (confirmed, 99)):
        if not isinstance(paths, list) or not all(
                isinstance(p, str) and p.split("/")[:2] == ["projects", "video"] and 3 <= len(p.split("/")) <= deepest
                and all(map(legal, p.split("/"))) for p in paths):
            raise ValueError("Choose folders inside projects/video.")
    try:
        only = sync.lock("card-import.lock", 0)
    except BlockingIOError:
        raise ValueError("A card import or a Finish is running. Try again when it is done. Nothing was changed.")
    with only:
        try:
            held = sync.lock("resolve-proxy-sync.lock", 180)
        except BlockingIOError:
            raise ValueError("multflow is busy copying. Try again shortly. Nothing was changed.")
        with held:
            regroup(chosen, confirmed)


def refuse_partial_split(top, videos, after, registry):
    """Splitting means every folder with videos becomes a project: the siblings would anyway."""
    name, depth = top.rsplit("/", 1)[-1], top.count("/") + 1
    inside = [v.split("/") for v in videos if v.startswith(top + "/")]
    if any(len(parts) == depth + 1 for parts in inside):
        raise ValueError(f"{name} has videos directly in it, so it can only be one project. Nothing was changed.")
    for child in {"/".join(parts[:depth + 1]) for parts in inside}:
        if child in after or any(p.startswith(child + "/") for p in registry):
            continue
        below = [parts for parts in inside if "/".join(parts[:depth + 1]) == child]
        grand = {"/".join(parts[:depth + 2]) for parts in below}
        if any(len(parts) == depth + 2 for parts in below) or not grand <= after:
            raise ValueError(f"Choose every folder in {name}, or keep it as one project. Nothing was changed.")


def regroup(chosen, confirmed):
    """Register chosen: whole top folders, or all the folders inside one. A project around them is replaced,
    and its parts keep its state."""
    sync.finish_regroup()
    c = config()
    registry = sync.PROJECTS | sync.registered(c)
    # What is on this Mac, and everything there is. Partials count: they are copies too.
    here = [rel for rel, _ in sync.local_files()] + [rel for _, rel in sync.cached()]
    here += [rel[:-len(".part")] for _, rel in sync.cached(partial=True)]
    everything = [r for r in manifest()[0] if not sync.is_proxy(r) and not r.endswith(".part")] + here
    videos = {sync.fold(r) for r in everything if r.lower().endswith(sync.VIDEO)
              and not {"proxy", "proxymedia"} & {p.casefold() for p in r.split("/")[:-1]}}
    levels = {k.casefold() for k in sync.LEVELS}
    known, pins = sync.read_set(sync.PINS.with_name("projects.txt")), sync.read_set(sync.PINS)
    current = {sync.fold(p) for p in known if sync.project(p + "/clip.mp4") == p} | registry
    chosen = list({sync.fold(p): p for p in chosen}.values())
    keys = {sync.fold(p) for p in chosen}
    for path in chosen:
        key = sync.fold(path)
        if path.split("/")[2].casefold() in levels:
            raise ValueError(f"{path} is already grouped by its category. Nothing was changed.")
        if not any(v.startswith(key + "/") for v in videos):
            raise ValueError(f"{path} holds no videos. Nothing was changed.")
        if any(key.startswith(other + "/") for other in registry | keys):
            raise ValueError(f"{path} is inside another project. Nothing was changed.")
        if any(other.startswith(key + "/") for other in current):
            raise ValueError(f"{path} holds other projects. Nothing was changed.")
    after = registry | keys
    for top in {"/".join(k.split("/")[:3]) for k in keys if k.count("/") > 2}:
        refuse_partial_split(top, videos, after, registry)
    split = [p for p in known | pins if any(r.startswith(sync.fold(p) + "/") for r in after)]
    add_known, add_pins = {}, {}
    before, sync.PROJECTS = sync.PROJECTS, frozenset(after)
    try:
        for parent in split:
            inside = [r for r in everything if sync.fold(r).startswith(sync.fold(parent) + "/")]
            # Only folders with videos become projects.
            parts = {sync.fold(sync.project(r) or "") for r in inside if sync.fold(r) in videos}
            for rel in inside:
                part = sync.project(rel)
                if part is None or sync.fold(part) not in parts:
                    if rel in here:
                        name = parent.rsplit("/", 1)[-1]
                        raise ValueError(f"{name} has files on this Mac that are not in any of its video folders, "
                                         f"such as {rel.rsplit('/', 1)[-1]}. Choose Finish for {name} first, then "
                                         "pick its folders. Nothing was changed.")
                    continue
                add_known.setdefault(sync.fold(part), part)
                if parent in pins:
                    add_pins.setdefault(sync.fold(part), part)
    except ValueError:
        sync.PROJECTS = before
        raise

    def more(current):
        def listed(key, paths):
            old = current.get(key) if isinstance(current.get(key), list) else []
            seen = {sync.fold(p) for p in old if isinstance(p, str)}
            return old + [p for p in paths if sync.fold(p) not in seen]

        return {"projects": listed("projects", chosen), "confirmed": listed("confirmed", confirmed)}

    if split:  # what still has to follow the config.json write, should we be stopped in between
        sync.write(sync.PINS.with_name("regroup.json"), json.dumps(
            {"chosen": chosen, "split": split, "known": list(add_known.values()), "pins": list(add_pins.values())}))
    save_config(more)
    sync.finish_regroup()


def confirm(path):
    old = config().get("confirmed")
    if sync.fold(path) not in sync.registered({"projects": old}):
        save_config(lambda c: {"confirmed": [*(c["confirmed"] if isinstance(c.get("confirmed"), list) else []), path]})


def unregister(project, unpin):
    """An import that copied nothing leaves no project behind."""
    with contextlib.suppress(BlockingIOError), sync.lock("resolve-proxy-sync.lock", 180):
        key = sync.fold(project)
        # Cancelled between a clip appearing and being counted: it is a project after all.
        if any(sync.fold(rel).startswith(key + "/") for rel, _ in sync.local_files()):
            return
        save_config(lambda c: {"projects": [p for p in c.get("projects", [])
                                            if not (isinstance(p, str) and sync.fold(p) == key)]})
        sync.PROJECTS = sync.PROJECTS - {key}
        if unpin:
            sync.save_set(sync.PINS, sync.read_set(sync.PINS) - {project})


def refuse_overlap(project):
    """A project neither lies inside another nor holds one."""
    sync.PROJECTS = sync.PROJECTS | sync.registered(config())  # another import may have added one
    key = sync.fold(project)
    known = sync.read_set(sync.PINS.with_name("projects.txt"))
    taken = {p for p in known if sync.project(p + "/clip.mp4") == p} | set(filter(None, map(sync.project, pending())))
    taken = {sync.fold(p) for p in taken} | sync.PROJECTS
    if key not in taken and any(p.startswith(key + "/") or key.startswith(p + "/") for p in taken):
        raise ValueError("That folder is inside another project, or holds one. Choose a different folder.")


def requested(q):
    """Check everything in an import request; returns (project, device folder) in existing spelling."""
    if not isinstance(q, dict) or not all(isinstance(q.get(k), str) for k in ("path", "id", "name", "folder", "project")):
        raise ValueError("The import request is incomplete.")
    parts, folder = q["project"].split("/"), q["folder"]
    for name in parts + [folder, q["name"]]:
        if not legal(name):
            raise ValueError(f'"{name}" cannot be used as a name.')
    entries = manifest()[0]
    *parts, folder = spelled(parts + [folder], entries)
    project = "/".join(parts)
    if parts[:2] != ["projects", "video"] or len(parts) < 3:
        raise ValueError("Choose a folder inside projects/video.")
    refuse_overlap(project)
    refuse_finished(project)
    if "shoots" in q:  # never by truthiness: an empty list must not mean the whole card
        pairs = q["shoots"]
        if not (isinstance(pairs, list) and pairs and all(
                isinstance(p, list) and len(p) == 2 and all(type(n) is int for n in p) and p[0] <= p[1] for p in pairs)):
            raise ValueError("The list of shoots to import is empty or damaged.")
    if q["path"] not in volumes() or identify(q["path"]) != q["id"]:
        raise ValueError("That card is no longer connected.")
    return project, folder


def importing(q):
    if os.path.islink(sync.FARM):
        raise ValueError("ResolveLocal is a link, not a folder. Nothing was changed.")
    project, folder = requested(q)
    dest, volume = f"{project}/{folder}", q["path"]
    files = scan(volume)[0]
    wanted = {path for path, _, _ in (files if q.get("all") is True else fresh(files, imported()))}
    if "shoots" in q:
        there_now = {tuple(span(s)): s for s in shoots(files)}
        if not all(tuple(p) in there_now for p in q["shoots"]):
            raise ValueError("The shoots on this card have changed. Close this window and choose Import again.")
        chosen_shoots = {path for p in q["shoots"] for path, _, _ in there_now[tuple(p)]}
        files = [f for f in files if f[0] in chosen_shoots]  # before naming: the others claim nothing
    entries, stamps = manifest()
    new = not (holds(project)  # an empty folder just made in the Import window is still new
               or sync.fold(project) in map(sync.fold, sum(projects(), []))
               or any(sync.fold(r).startswith(sync.fold(project) + "/") for r in entries))
    pc = on_pc(dest, entries, stamps)
    there, claimed, kept, todo = existing(dest, pc), set(), set(), []
    for path, name, info in files:
        chosen, done = choose(name, info, there, claimed)
        if not done and path not in wanted:
            continue  # another project has it
        claimed.add(sync.fold(chosen))
        if done:
            kept.add(sync.fold(chosen))  # stays that card file's name
        else:
            todo.append((path, name, info))
    for _, name, _ in todo:
        if not legal(name):
            raise ValueError(f'The PC cannot store a file named "{name}". Nothing was imported.')
    total, skipped = sum(i.st_size for _, _, i in todo), len(files) - len(todo)
    os.makedirs(sync.FARM, exist_ok=True)
    if shutil.disk_usage(sync.FARM).free < total + sync.RESERVE:
        raise ValueError(f"Not enough space on {HERE}: {total / 1e9:.1f} GB to copy, "
                         f"plus {sync.RESERVE / 1024**3:.0f} GB kept free. Nothing was imported.")
    copied, done, last = 0, 0, float("-inf")  # monotonic() can start near zero

    def tick(n, name):
        nonlocal done, last
        done += n
        if time.monotonic() - last >= 0.25:
            last = time.monotonic()
            emit({"done": int(done), "total": total, "file": name})

    registers = sync.project(project + "/clip.mp4") != project
    pinned = project in sync.read_set(sync.PINS)
    finished = False
    try:
        # With cache_new off the sync could list it as finished, and refuse the next card of this shoot.
        expand(dest, project, pin=not sync.PREF["cache_new"])
        if len(project.split("/")) == 3:
            confirm(project)  # chosen in Import, so its footage folders are not asked about
        if new:
            for extra in config().get("project_folders", []):
                if all(map(legal, extra.split("/"))):
                    os.makedirs(os.path.join(sync.FARM, project, extra), exist_ok=True)
        if q.get("remember") is True:
            save_config(lambda c: {"devices": {**stored(c), q["id"]: {
                **stored(c).get(q["id"], {}), "name": q["name"], "folder": folder}}})  # keeps its icon
        imports = set(pending())
        sync.save_set(sync.PINS.with_name("imports.txt"), imports)
        claimed = kept
        for path, name, info in todo:
            part = os.path.join(sync.FARM, dest, f".{name}.part")
            try:
                copy(path, part, info, lambda n: tick(n, name))
                while True:
                    chosen, already = choose(name, info, existing(dest, pc), claimed)
                    if already:
                        skipped += 1
                    elif publish(part, f"{dest}/{chosen}", imports):
                        copied += 1
                    else:
                        continue
                    claimed.add(sync.fold(chosen))
                    break
            finally:
                if os.path.lexists(part):
                    os.unlink(part)
        finished = True
    except (Cancelled, OSError) as e:
        sofar = f"{copied} of {len(todo)} files were copied. Importing again continues."
        if isinstance(e, Cancelled):
            raise ValueError("Import cancelled. " + sofar)
        if not os.path.isdir(volume):
            raise ValueError("The card was removed. " + sofar)
        if e.errno == errno.ENOSPC:
            raise ValueError(f"{Here} ran out of space. " + sofar)
        raise ValueError(f"Could not copy: {e.strerror or e}. " + sofar)
    finally:
        if registers and not finished and not copied and sync.fold(project) in sync.PROJECTS:
            unregister(project, unpin=not pinned)
    result = f"Copied {copied} file{'s' * (copied != 1)} from {q['name']}."
    if skipped:
        result += f" {skipped} already imported."
    emit({"result": result, "copied": copied, "skipped": skipped, "project": project})


def request(pipe):
    """The request from an unbuffered pipe, so that a later "cancel" line is still in it."""
    text = b""
    for line in iter(pipe.readline, b""):
        text += line
        with contextlib.suppress(ValueError):
            return json.loads(text.decode("utf-8-sig"))
    return json.loads(text.decode("utf-8-sig"))


def watch(pipe):
    """Windows cannot send SIGTERM to a program, so the app writes "cancel" instead. End of input is not one."""
    for line in iter(pipe.readline, b""):
        if line.strip() == b"cancel":
            if callable(signal.getsignal(signal.SIGTERM)):  # not once the import is over
                signal.raise_signal(signal.SIGTERM)
            return


def run_import(q, pipe=None):
    def cancel(*_):
        raise Cancelled

    try:
        only = sync.lock("card-import.lock", 0)
    except BlockingIOError:
        raise ValueError("Another import or a Finish is already running. Try again when it is done.")
    with only:
        before = signal.signal(signal.SIGTERM, cancel)
        try:
            if pipe:
                threading.Thread(target=watch, args=(pipe,), daemon=True).start()
            importing(q)
        except Cancelled:  # before the first file
            raise ValueError("Import cancelled. Nothing was copied.")
        finally:
            signal.signal(signal.SIGTERM, before)


def settings(q):
    if not isinstance(q, dict) or set(q) - {"project_levels", "project_folders", "devices", "keep_local", *sync.DEFAULTS}:
        raise ValueError("Unknown setting.")
    for key in set(q) & set(sync.DEFAULTS):
        if not sync.valid(key, q[key]):
            raise ValueError(f'"{key}" has a value multflow cannot use.')
    keep = q.get("keep_local", [])
    if isinstance(keep, list) and all(isinstance(k, str) for k in keep):
        if any(sync.fold(k) == "projects" for k in keep):
            raise ValueError("The projects folder cannot be always kept. Cache and Finish decide that per project.")
        if "keep_local" in q:  # the sync compares names exactly, so take the PC's spelling
            tops = {sync.fold(r.split("/")[0]): r.split("/")[0] for r in manifest()[0] if "/" in r}
            keep = list(dict.fromkeys(tops.get(sync.fold(k), k) for k in keep))
            q = {**q, "keep_local": keep}
    # Anything configure() would not accept would stop the sync.
    if not isinstance(keep, list) or not all(legal(k) and re.fullmatch(sync.NAME, k) for k in keep):
        raise ValueError("An always-kept folder needs the plain name of a top folder.")
    levels = q.get("project_levels", {})
    if not isinstance(levels, dict) or not all(legal(k) and type(n) is int and 1 <= n <= 5 for k, n in levels.items()):
        raise ValueError("Each category needs a plain folder name and a level from 1 to 5.")
    folders = q.get("project_folders", [])
    if not isinstance(folders, list) or not all(isinstance(f, str) and all(map(legal, f.split("/"))) for f in folders):
        raise ValueError("A project folder name cannot be used.")
    devices = q.get("devices", {})
    if not isinstance(devices, dict) or not all(
            k and isinstance(d, dict) and set(d) - {"icon"} == {"name", "folder"}
            and legal(d["name"]) and legal(d["folder"]) and ("icon" not in d or d["icon"] in ICONS)
            for k, d in devices.items()):
        raise ValueError("A device needs a usable name and folder.")

    def changes(current):
        if "project_levels" in q:
            old = sync.LEVELS
            known = sync.read_set(sync.PINS.with_name("projects.txt"))
            # Projects still on their way to the PC count too.
            known |= {p for p in map(sync.project, pending()) if p}
            for path in known:
                before = sync.project(path + "/clip.mp4")
                sync.LEVELS = levels
                after = sync.project(path + "/clip.mp4")
                sync.LEVELS = old
                if before != after:
                    raise ValueError(f"That level would change which folder counts as the project for {path}. "
                                     "Nothing was saved.")
        if "devices" not in q:
            return q
        old_entries = stored(current)
        kept = {k: {f: v for f, v in old_entries.get(k, {}).items() if f not in ("name", "folder", "icon")} for k in devices}
        return {**q, "devices": {k: {**kept[k], **d} for k, d in devices.items()}}

    save_config(changes)


IN_USE = "The card is in use. Close any window or program that shows it, then try again."


def shell_eject(path):
    """Explorer's Eject, which needs no administrator rights. It reports nothing, so look whether the card left."""
    command = ("(New-Object -ComObject Shell.Application).Namespace(17).ParseName('" + path[0] + ":\\')"
               ".InvokeVerb('Eject'); Start-Sleep 3")  # the shell stops the eject if its caller leaves at once
    with contextlib.suppress(subprocess.TimeoutExpired):
        subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
    end = time.monotonic() + 10
    while path in volumes():
        if time.monotonic() >= end:
            raise ValueError(IN_USE)
        time.sleep(0.5)


def eject(q):
    """Windows only: the Mac app ejects by itself."""
    if not isinstance(q, dict) or not all(isinstance(q.get(k), str) for k in ("path", "id")):
        raise ValueError("The eject request is incomplete.")
    # A drive letter is soon given to the next card, so both must still match.
    if q["path"] not in volumes() or identify(q["path"]) != q["id"]:
        raise ValueError("That card is no longer connected.")
    remove = "Use Safely Remove Hardware in the taskbar instead."
    handle = None
    try:
        with open_volume(q["path"][0], 0xC0000000) as handle:
            for attempt in range(10):
                try:
                    ioctl(handle, 0x90018)  # FSCTL_LOCK_VOLUME: refused while anything has a file open
                    break
                except OSError:
                    if attempt == 9:
                        raise ValueError(IN_USE)
                    time.sleep(0.3)
            ioctl(handle, 0x90020)  # FSCTL_DISMOUNT_VOLUME
            ioctl(handle, 0x2D4804, b"\0")  # IOCTL_STORAGE_MEDIA_REMOVAL: allow it
            ioctl(handle, 0x2D4808)  # IOCTL_STORAGE_EJECT_MEDIA
    except OSError as e:
        if getattr(e, "winerror", None) == 5 and not handle:  # opening it takes an administrator on many drives
            return shell_eject(q["path"])
        raise ValueError(f"Windows could not eject the card ({e.strerror or e}). {remove}")


def main(args):
    # The Connection page works before there is a usable config.json.
    if args == ["--connection"]:
        return emit(connection_state())
    if args == ["--test-connection"]:
        return test_connection(json.load(sys.stdin))
    if args == ["--connect"]:
        connect(json.load(sys.stdin))
        return emit({"ok": True})
    sync.configure()
    if args == ["--folders"]:
        emit(folders())
    elif args == ["--accept-library"]:
        accept_library(json.load(sys.stdin))
        emit({"ok": True})
    elif args == ["--mark-projects"]:
        mark_projects(json.load(sys.stdin))
        emit({"ok": True})
    elif args == ["--cards"]:
        emit(cards())
    elif args == ["--config"]:
        emit(setup())
    elif args == ["--upload"]:
        emit(upload_total())
    elif args == ["--import"]:
        if sync.WINDOWS:
            pipe = io.FileIO(0, closefd=False)
            run_import(request(pipe), pipe)
        else:
            run_import(json.load(sys.stdin))
    elif args == ["--eject"] and sync.WINDOWS:
        eject(json.load(sys.stdin))
        emit({"ok": True})
    elif args == ["--settings"]:
        settings(json.load(sys.stdin))
        emit({"ok": True})
    else:
        raise ValueError("Invalid arguments")


if __name__ == "__main__":
    if sync.WINDOWS and not sys.flags.utf8_mode:  # state files would be written in the old Windows code page
        sys.exit("Start multflow with python -X utf8. Nothing was changed.")
    try:
        main(sys.argv[1:])
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        sys.exit(str(e))
