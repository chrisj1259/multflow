#!/usr/bin/python3 -I
"""Keep ~/ResolveLocal as Resolve's view of the PC share on this Mac.

Proxy files (any */Proxy/*) are real local copies, so playback never streams them.
Originals link to the share or a local read-only copy for pinned project folders.
Resolve maps the PC media folder <-> ~/ResolveLocal. The file list comes from the PC's
.manifest.tsv, so no slow directory walk over Wi-Fi.
Reads go over ssh/scp, not SMB: macOS (Network Volumes privacy) blocks launchd jobs from
reading /Volumes, and the symlinks only need the mount for Resolve, which has access.
"""
from pathlib import Path
import shutil, json, base64, hashlib, ipaddress, re, threading, urllib.parse, zlib
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import fcntl, os, signal, subprocess, sys, tempfile, time

CACHE = Path.home() / "Library/Application Support/FileFlow/originals"
PINS = CACHE.parent / "pins.txt"
MANIFEST = CACHE.parent / "manifest.tsv"
CONFIG = CACHE.parent / "config.json"
FARM = str(Path.home() / "ResolveLocal")
LOG = str(Path.home() / "Library/Logs/resolve-proxy-sync.log")
SKIP = ("CacheClip/", ".resolve-backups/")
PC = ADDRESS = REMOTE = SMB = ""  # configure() fills these from CONFIG
LEVELS = {}
TAILSCALE = "/usr/local/bin/tailscale"
RESERVE = 30 * 1024**3
PASS = 60       # seconds before a pass pauses its originals and lets the app in
SETTLE = 120    # seconds between the two observations of a new original
ACTIVE = 900    # keep listening this long after the PC's file list changed
WAIT = 30       # seconds one question to the PC stays open
SHARE = 0.25    # part of the measured speed originals may use while Resolve is open


class Offline(Exception):
    """The PC cannot be reached, so no other file can succeed either."""


def log(msg):
    with open(LOG, "a") as f:
        f.write(time.strftime("%m-%d %H:%M:%S ") + msg + "\n")


def configure():
    """Read this machine's settings. Any problem stops FileFlow before it changes something."""
    global PC, ADDRESS, REMOTE, SMB, LEVELS
    try:
        c = json.loads(CONFIG.read_text())
        name = r"[^\W_][\w. $-]*"
        for field, pattern in (("host", r"[A-Za-z0-9][A-Za-z0-9._-]*"), ("root", r"[A-Za-z]:(/[^/\\:*?\"<>|]+)+"),
                               ("share", name), ("user", name)):
            if not isinstance(c.get(field), str) or not re.fullmatch(pattern, c[field]) or "/.." in c[field]:
                raise ValueError(f'"{field}" is missing or not valid')
        address = str(ipaddress.IPv4Address(c.get("address")))
        levels = c.get("project_levels", {})
        if not isinstance(levels, dict) or not all(type(n) is int and 1 <= n <= 5 for n in levels.values()):
            raise ValueError('"project_levels" needs whole numbers from 1 to 5')
    except (OSError, ValueError, AttributeError) as e:
        sys.exit(f"FileFlow settings problem in {CONFIG}: {e}. Nothing was changed.")
    PC, ADDRESS, REMOTE, LEVELS = f"{c['host']}:{c['root']}/", address, "/Volumes/" + c["share"], levels
    SMB = f"smb://{urllib.parse.quote(c['user'])}@{address}/{urllib.parse.quote(c['share'])}"


def mount():
    """Connect the share with the password from the login Keychain. False while the PC is away."""
    if os.path.ismount(REMOTE):
        return True
    if subprocess.run(["/usr/bin/nc", "-z", "-G", "3", ADDRESS, "445"], capture_output=True).returncode:
        return False
    subprocess.run(["/usr/bin/osascript", "-e", "on run argv", "-e", "mount volume (item 1 of argv)", "-e", "end run",
                    SMB], capture_output=True)
    return os.path.ismount(REMOTE)


def options(ip=None):
    # ssh keeps the first value it sees, so the direct route goes first. %C differs per route.
    direct = ["-o", "HostName=" + ip, "-o", "HostKeyAlias=" + PC.partition(":")[0],
              "-o", "ConnectTimeout=2",
              "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=2",
              "-o", "ControlPersist=60"] if ip else []
    return direct + ["-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
                     "-o", "ServerAliveCountMax=3", "-o", "ControlMaster=auto",
                     "-o", "ControlPath=~/.ssh/ff-%C", "-o", "ControlPersist=20"]


def ssh(opts, command):
    return ["ssh", *opts, PC.partition(":")[0], command]


def reachable(ip=None):
    try:
        return subprocess.run(ssh(options(ip), "exit"), stdin=subprocess.DEVNULL,
                              capture_output=True, timeout=4 if ip else 20).returncode == 0
    except subprocess.TimeoutExpired:
        return False


route = {"ip": None, "until": 0}
route_lock = threading.Lock()


def lan():
    """The PC's address when it is on this Mac's own network, else None. Tailscale costs speed there."""
    with route_lock:
        if time.monotonic() >= route["until"]:
            ip = None
            try:
                status = subprocess.run([TAILSCALE, "status", "--json"], capture_output=True, check=True, timeout=5)
                peer = next(p for p in json.loads(status.stdout)["Peer"].values()
                            if ADDRESS in p["TailscaleIPs"])
                found = ipaddress.IPv4Address(peer["CurAddr"].rpartition(":")[0])
                path = subprocess.run(["/sbin/route", "-n", "get", str(found)], capture_output=True, text=True,
                                      check=True, timeout=5).stdout
                if (found.is_private and "gateway:" not in path and re.search(r"interface: en\d", path)
                        and reachable(str(found))):
                    ip = str(found)
            except (OSError, ValueError, AttributeError, KeyError, TypeError, StopIteration, subprocess.SubprocessError):
                pass
            route.update(ip=ip, until=time.monotonic() + 60)
        return route["ip"]


def transfer(send):
    ip = lan()
    if not ip:
        return send(options())
    try:
        return send(options(ip))
    except subprocess.SubprocessError:
        result = send(options())  # raises again when the file, not the route, is the problem
        route.update(ip=None, until=time.monotonic() + 60)
        return result


def fetch(rel, dest):
    # scp joins the shared connection but never starts one; lan() and Feed do.
    # It also expands remote globs, so "[x]" could silently fetch a sibling.
    source = PC + re.sub(r"([\[\]*?{}\\])", r"\\\1", rel)
    transfer(lambda opts: subprocess.run(["scp", "-q", *opts, source, dest], check=True,
                                         stdin=subprocess.DEVNULL, capture_output=True, timeout=4 * 3600))
    os.chmod(dest, 0o644)


def python(script):
    # Only constant scripts are executable. Paths travel as JSON over stdin.
    encoded = base64.b64encode(script.encode()).decode()
    return 'python -I -c "import base64;exec(base64.b64decode(\'' + encoded + '\'))"'


def ask(proc, **data):
    try:
        proc.stdin.write(json.dumps({"root": PC.partition(":")[2], **data}).encode() + b"\n")
        proc.stdin.close()
    except BrokenPipeError:
        pass  # ssh already failed; its exit code says so


def windows(script, paths, timeout=3600):
    result = subprocess.run(ssh(options(), python(script)), capture_output=True, text=True, check=True,
                            input=json.dumps({"root": PC.partition(":")[2], "paths": paths}), timeout=timeout)
    return json.loads(result.stdout)


SEND = r"""
import json, sys, time
q = json.loads(sys.stdin.readline())
out = sys.stdout.buffer.raw
begin, sent, rate = None, 0, None
with open(q['root'] + q['rel'], 'rb', 0) as f:
    f.seek(q['offset'])
    while block := f.read(65536 if q['share'] else 1048576):
        view = memoryview(block)
        while view:
            view = view[out.write(view):]
        sent += len(block)
        if not q['share']:
            continue
        # The first 2 MB only fill ssh's buffers. The next 4 MB show the real speed.
        if begin is None:
            if sent >= 2 << 20:
                begin, sent = time.monotonic(), 0
        elif rate is None:
            if sent >= 4 << 20:
                rate = sent / max(time.monotonic() - begin, 0.001) * q['share']
                begin, sent = time.monotonic(), 0
        else:
            time.sleep(max(0, begin + sent / rate - time.monotonic()))
"""


def stream(rel, part, stop, opts):
    """Append the rest of rel to part. False when stop() asked for a pause.

    Not sftp: Windows answers its parallel requests out of order, so an interrupted
    sftp keeps only 200 KB. This arrives in order, so every partial is a true prefix."""
    with open(part, "ab") as f:
        proc = subprocess.Popen(ssh(opts, python(SEND)), stdin=subprocess.PIPE, stdout=f, stderr=subprocess.PIPE)
        try:
            ask(proc, rel=rel, offset=f.tell(), share=SHARE if resolve_open() else 0)
            while proc.poll() is None:
                if stop():
                    return False
                time.sleep(0.1)
            if proc.returncode:
                raise subprocess.CalledProcessError(proc.returncode, "ssh", stderr=proc.stderr.read())
            return True
        finally:
            proc.kill()
            proc.wait()
            proc.stderr.close()


# Answers as soon as the file list has new content or a card copy starts or ends.
# .activity: "copying" or "idle", then the number of proxies still to make.
WATCH = r"""
import base64, hashlib, json, os, re, sys, time, zlib
q = json.loads(sys.stdin.readline())
end, last, answer = time.monotonic() + q['wait'], None, {'manifest': None}
while True:
    try:
        s = os.stat(q['root'] + '.manifest.tsv')
        if (s.st_size, s.st_mtime_ns) != last:
            with open(q['root'] + '.manifest.tsv', 'rb') as f:
                data = f.read()
            last = (s.st_size, s.st_mtime_ns)
            if hashlib.sha256(data).hexdigest() != q['seen']:
                answer['manifest'] = base64.b64encode(zlib.compress(data, 1)).decode()
    except OSError:  # being replaced
        if time.monotonic() >= end + 5:
            raise
    try:
        path = q['root'] + '.activity'
        with open(path, encoding='utf-8-sig') as f:
            text = f.read()
        busy = 'copying' in text.lower() or any(int(n) for n in re.findall(r'\d+', text)[:1])
        answer['paused'] = busy and time.time() - os.stat(path).st_mtime < 180
    except (OSError, ValueError):
        answer['paused'] = False
    if last and (answer['manifest'] or answer['paused'] != q['paused'] or time.monotonic() >= end):
        print(json.dumps(answer))
        break
    time.sleep(1)
"""


class Feed:
    """What the PC last said: its file list, and whether originals must give way."""
    def __init__(self):
        self.proc, self.paused, self.until = None, False, 0

    def ask(self, seconds):
        self.proc = subprocess.Popen(ssh(options(), python(WATCH)), stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        ask(self.proc, seen=digest(MANIFEST) if MANIFEST.exists() else None, paused=self.paused, wait=seconds)
        # A finished answer larger than the pipe would block ssh, so collect it on the side.
        self.answer = []
        self.reader = threading.Thread(target=lambda out, into: into.append(out.read()),
                                       args=(self.proc.stdout, self.answer), daemon=True)
        self.reader.start()
        self.overdue = time.monotonic() + seconds + 60

    def poll(self):
        """True when the PC's file list has new content, now saved in MANIFEST."""
        if self.proc is None:
            self.ask(WAIT)
        if self.reader.is_alive() and time.monotonic() < self.overdue:
            return False
        return self.take()

    def take(self):
        self.reader.join(max(0, self.overdue - time.monotonic()))
        if self.reader.is_alive():
            raise Offline
        code = self.proc.wait()
        self.proc.stdout.close()
        self.proc = None
        if code:
            raise Offline
        answer = json.loads(self.answer[0])
        if self.paused and not answer["paused"]:
            settled_path().unlink(missing_ok=True)  # originals may continue
        self.paused = answer["paused"]
        if self.paused or resolve_open():
            self.until = max(self.until, time.monotonic() + WAIT + 10)
        if not answer["manifest"]:
            return False
        data = zlib.decompress(base64.b64decode(answer["manifest"]))
        if not data.strip():
            raise ValueError("empty manifest")  # never "PC has nothing": that would delete every proxy
        MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        tmp = MANIFEST.with_suffix(".new")
        tmp.write_bytes(data)
        tmp.replace(MANIFEST)
        self.until = time.monotonic() + ACTIVE
        return True

    def close(self):
        if self.proc:
            self.proc.kill()
            self.proc.wait()


def is_proxy(rel):
    return "/Proxy/" in "/" + rel


def plan(entries, pinned=(), existing=()):
    """entries: {rel: size}. Returns (real_dirs, links) where links are rels to symlink."""
    real_dirs = {"", *existing}
    for rel in entries:
        if is_proxy(rel) or rel in pinned:
            parts = rel.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                real_dirs.add("/".join(parts[:i]))
    links = set()
    for rel in entries:
        if is_proxy(rel):
            continue
        parts = rel.split("/")
        for i in range(1, len(parts) + 1):
            node = "/".join(parts[:i])
            if node not in real_dirs:  # highest ancestor with no proxies below it
                links.add(node)
                break
    return real_dirs, links


def project(rel):
    parts = rel.split("/")
    if parts[:2] != ["projects", "video"] or len(parts) < 4:
        return None
    depth = 3 + LEVELS.get(parts[2], 0)
    if len(parts) <= depth or "Proxy" in parts[:depth]:
        return None
    return "/".join(parts[:depth])


def read_set(path):
    return set(path.read_text().splitlines()) if path.exists() else set()


def save_set(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".new")
    tmp.write_text("".join(x + "\n" for x in sorted(values)))
    tmp.replace(path)


def discover(entries):
    # Remember old folders permanently so a finished shoot stays finished.
    known = PINS.with_name("projects.txt")
    previous = read_set(known)
    current = {project(r) for r in entries if r.lower().endswith(
        (".mp4", ".mov", ".mxf", ".avi", ".mts", ".m4v")) and not is_proxy(r)}
    current.discard(None)
    pins = read_set(PINS)
    if known.exists() and current - previous:
        pins.update(current - previous)
        save_set(PINS, pins)
    if current - previous or not known.exists():
        save_set(known, previous | current)
    return pins


def cached(partial=False):
    # The cache is timestamp / share-relative path. Never follow a symlink.
    if CACHE.is_symlink():
        raise ValueError("Unexpected cache link")
    for base, dirs, files in os.walk(CACHE):
        for name in files:
            path = Path(base, name)
            stamp, _, rel = path.relative_to(CACHE).as_posix().partition("/")
            if (stamp.isdecimal() and not is_proxy(rel) and name.endswith(".part") == partial
                    and not path.is_symlink() and path.is_file()):
                yield path, rel


def originals(folder, partial=False):
    return [(path, rel) for path, rel in cached(partial) if rel.startswith(folder + "/")]


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def windows_hashes(paths):
    return windows(r"""
import hashlib, json, pathlib, sys
q = json.load(sys.stdin)
root = pathlib.Path(q['root']).resolve()
result = {}
for rel in q['paths']:
    p = (root / rel).resolve(strict=True)
    if not p.is_relative_to(root):
        raise ValueError(rel)
    with p.open('rb') as f:
        result[rel] = hashlib.file_digest(f, 'sha256').hexdigest()
print(json.dumps(result))
""", paths)


def windows_stable(paths):
    """{rel: "size<tab>ticks"} read from the files themselves. Leaves out files still open for writing."""
    return windows(r"""
import ctypes, json, os, sys
q = json.load(sys.stdin)
k = ctypes.WinDLL('kernel32')
k.CreateFileW.restype = ctypes.c_void_p
result = {}
for rel in q['paths']:
    p = '\\\\?\\' + os.path.abspath(q['root'] + rel)
    h = k.CreateFileW(ctypes.c_wchar_p(p), 0x80000000, 1, None, 3, 0, None)  # read, share read only
    if h in (None, ctypes.c_void_p(-1).value):
        continue
    k.CloseHandle(ctypes.c_void_p(h))
    s = os.stat(p)
    result[rel] = f'{s.st_size}\t{s.st_mtime_ns // 100 + 621355968000000000}'
print(json.dumps(result))
""", paths, timeout=120)


def resolve_open():
    return subprocess.run(["/usr/bin/pgrep", "-x", "Resolve"], stdout=subprocess.DEVNULL).returncode == 0


def require_closed():
    if subprocess.run(["/usr/bin/pgrep", "-x", "Resolve"], stdout=subprocess.DEVNULL).returncode != 1:
        raise ValueError("Save and quit Resolve on the Mac first.")


def manage(action, folder):
    known = read_set(PINS.with_name("projects.txt"))
    pins = read_set(PINS)
    if (folder not in known or project(folder + "/clip.mp4") != folder
            or any(p in ("", ".", "..") for p in folder.split("/"))):
        raise ValueError("Choose a known project folder.")
    if action == "--resume":
        save_set(PINS, pins | {folder})
        print("Full-resolution copies will start downloading within a minute.")
        return
    if folder not in pins:
        raise ValueError("This project is no longer active.")
    files = originals(folder)
    size = sum(p.stat().st_size for p, _ in files)
    if action == "--size":
        print(f"{len(files)} local files ({size / 1e9:.2f} GB)")
        return
    if action != "--finish":
        raise ValueError("Unknown action")
    require_closed()
    if not os.path.ismount(REMOTE):
        raise ValueError("Connect ResolveMedia first.")
    # Ask Windows last, so its answer is as fresh as possible when the copies go.
    local = {path: digest(path) for path, _ in files}
    hashes = windows_hashes([rel for _, rel in files])
    for path, rel in files:
        if local[path] != hashes.get(rel):
            raise ValueError(f"Windows copy differs for {rel}. Cleanup stopped.")
        if (Path(FARM) / rel).parent.resolve() != (Path(FARM) / rel).parent:
            raise ValueError("Unexpected link in the local folder. Cleanup stopped.")
    require_closed()
    for path, rel in files:
        link = Path(FARM) / rel
        if link.is_symlink() and os.readlink(link) == str(path):
            set_link(rel, os.path.join(REMOTE, rel))
    for path, _ in files + originals(folder, partial=True):
        path.unlink()
    save_set(PINS, pins - {folder})
    log(f"finished {folder}, cleared {size} bytes of local originals")
    print(f"Finished. Cleared {size / 1e9:.2f} GB of local copies. Windows files and proxies are unchanged.")


def set_link(node, target):
    p = os.path.join(FARM, node)
    if os.path.islink(p):
        if os.readlink(p) == str(target):
            return
    elif os.path.exists(p):
        return  # Leave files Resolve created alone.
    with tempfile.TemporaryDirectory(dir=os.path.dirname(p)) as staging:
        tmp = os.path.join(staging, "link")
        os.symlink(target, tmp)
        os.replace(tmp, p)


def settled_path():
    return PINS.with_name("settled.txt")


def state(manifest):
    return hashlib.sha256(manifest + (PINS.read_bytes() if PINS.exists() else b"")).hexdigest()


def needed():
    """A pass is due: new file list, changed projects, or the time the last pass asked for."""
    try:
        done, due = settled_path().read_text().split()
        return done != state(MANIFEST.read_bytes()) or time.time() >= float(due)
    except (FileNotFoundError, ValueError):
        return True


def parse(manifest):
    lines = manifest.decode("utf-8").splitlines()
    if not lines:
        raise ValueError("empty manifest")
    entries, stamps = {}, {}
    for line in lines:
        rel, size, *stamp = line.split("\t")
        if not rel or any(part in ("", ".", "..") for part in rel.split("/")):
            raise ValueError("invalid manifest path")
        if rel.startswith(SKIP) or os.path.basename(rel).startswith((".DS_Store", "._")):
            continue
        entries[rel] = int(size)
        if stamp:
            stamps[rel] = str(int(stamp[0]))
    return entries, stamps


def sync(feed):
    """One pass over MANIFEST. True while originals wait for time, a pause or their second check."""
    deadline = time.monotonic() + PASS
    manifest = MANIFEST.read_bytes()
    entries, stamps = parse(manifest)
    pins = tuple(x.rstrip("/") + "/" for x in discover(entries) if x)
    pinned = {rel: CACHE / stamp / rel for rel, stamp in stamps.items()
              if rel.startswith(pins) and not is_proxy(rel) and not rel.endswith(".part")}

    # Keep previously expanded directories usable when unpinning or when the
    # last proxy disappears. Never descend into symlinks or Resolve's caches.
    existing = set()
    for rel in entries:
        parts = rel.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            node = "/".join(parts[:i])
            if node in existing:
                continue
            path = os.path.join(FARM, node)
            if os.path.islink(path) or not os.path.isdir(path):
                break
            existing.add(node)
    real_dirs, links = plan(entries, pinned, existing)

    for d in sorted(real_dirs):
        p = os.path.join(FARM, d)
        if os.path.islink(p):
            os.unlink(p)
        os.makedirs(p, exist_ok=True)
    missing = []
    for node in links:
        target = os.path.join(REMOTE, node)
        if node in pinned:
            local = pinned[node]
            if local.is_file() and local.stat().st_size == entries[node]:
                target = local
            else:
                missing.append(node)
        set_link(node, target)

    key = lambda rel: f"{entries[rel]}\t{stamps.get(rel, 0)}\t{rel}"
    newest = lambda rel: -int(stamps.get(rel, 0))
    # Failures outlive this process, or every launch would retry and log them again.
    failed_path = PINS.with_name("failed.txt")
    failed = {}
    for line in read_set(failed_path):
        name, retry, tries = line.rsplit("\t", 2)
        if name.split("\t", 2)[2] in entries and name == key(name.split("\t", 2)[2]):
            failed[name] = (float(retry), int(tries))
    resting = lambda rel: failed.get(key(rel), (0, 0))[0] > time.time()

    def failure(rel, error):
        if not reachable():
            raise Offline
        tries = failed.get(key(rel), (0, 0))[1] + 1
        failed[key(rel)] = (time.time() + min(60 * 2**tries, 6 * 3600), tries)
        if tries == 1:
            detail = getattr(error, "stderr", None) or b""
            log(f"copy failed, will retry {rel}: {error if not detail else detail.decode(errors='replace').strip()}")
        save_set(failed_path, {f"{k}\t{at}\t{n}" for k, (at, n) in failed.items()})

    interrupted = False

    def stop():
        nonlocal interrupted
        if not interrupted and feed.poll():
            new = parse(MANIFEST.read_bytes())[0]
            interrupted = any(is_proxy(r) and entries.get(r) != size for r, size in new.items())
        return interrupted or time.monotonic() >= deadline

    def in_place(rel):
        p = pinned.get(rel) or os.path.join(FARM, rel)
        return not os.path.islink(p) and os.path.isfile(p) and os.path.getsize(p) == entries[rel]

    def copy_proxy(rel):
        p = os.path.join(FARM, rel)
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(p), suffix=".part", delete=False) as f:
            tmp = f.name
        try:
            fetch(rel, tmp)
            if os.path.getsize(tmp) != entries[rel]:
                raise OSError("size differs from manifest")
            os.replace(tmp, p)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def copy_original(rel):
        """True when in place, False when paused. An error leaves only a partial that may be resumed."""
        p, size = pinned[rel], entries[rel]
        part = p.with_name(p.name + ".part")
        if part.exists() and part.stat().st_size > size:
            part.unlink()
        resumed = False

        def send(opts):
            nonlocal resumed
            resumed = resumed or part.exists() and part.stat().st_size > 0
            return stream(rel, part, lambda: stop() or feed.paused, opts)

        if not (part.exists() and part.stat().st_size == size):
            if not transfer(send):
                return False
        else:
            resumed = True
        if part.stat().st_size != size:
            part.unlink()
            raise OSError("size differs from manifest")
        if resumed and windows_hashes([rel])[rel] != digest(part):
            part.unlink()
            raise OSError("resumed copy differs from Windows, starting again")
        os.chmod(part, 0o444)
        os.replace(part, p)
        return True

    # Overlap SSH handshakes and transfers without flooding the PC.
    copied, busy = 0, False
    todo = sorted((r for r in entries if is_proxy(r) and not in_place(r)), key=newest)
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {pool.submit(copy_proxy, r): r for r in todo if not resting(r)}
        try:
            waiting = set(jobs)
            while waiting:
                done, waiting = wait(waiting, timeout=0.5, return_when=FIRST_COMPLETED)
                for job in done:
                    try:
                        job.result()
                        copied += 1
                        failed.pop(key(jobs[job]), None)
                    except (OSError, subprocess.SubprocessError) as e:
                        failure(jobs[job], e)
                if waiting and stop():
                    dropped = {job for job in waiting if job.cancel()}
                    waiting -= dropped
                    busy = busy or bool(dropped)
        finally:
            for job in jobs:
                job.cancel()

    # A Finder copy can appear on the PC before it is complete. Look at new project
    # originals twice, minutes apart: here, then at the file itself on the PC. The
    # manifest cannot be the second look, since the PC rewrites it only on a change.
    pending_path = PINS.with_name("pending.txt")
    now = time.time()
    # Lines from older versions have no time and never match, so their wait starts over.
    previous = dict(line.rpartition("\t")[::2] for line in read_set(pending_path))
    pending = {}
    for r in missing:
        if project(r) and not pinned[r].with_name(pinned[r].name + ".part").exists():
            pending[r] = min(float(previous.get(key(r), now)), now)
    due = {r for r in pending if now - pending[r] >= SETTLE and not feed.paused}
    if due:
        try:
            stable = windows_stable(sorted(due))
        except subprocess.SubprocessError:
            raise Offline
        due = {r for r in due if stable.get(r) == f"{entries[r]}\t{stamps[r]}"}
    if {key(r) for r in pending} != set(previous):
        save_set(pending_path, {f"{key(r)}\t{at}" for r, at in pending.items()})
    unsettled = [r for r in pending if r not in due]
    missing = [r for r in missing if r not in pending or r in due]

    # A partial whose source changed or left the project is useless.
    current = {str(p) + ".part" for p in pinned.values()}
    for path, _ in list(cached(partial=True)):
        if str(path) not in current:
            path.unlink()

    # Proxies always go first. Warm audio first, then video.
    warmed = 0
    todo = [r for r in missing if not resting(r)]
    for rel in sorted(todo, key=lambda r: (not r.lower().endswith((".wav", ".mp3")), newest(r), r)):
        if busy or feed.paused or stop():
            busy = True
            break
        part = pinned[rel].with_name(pinned[rel].name + ".part")
        try:
            part.parent.mkdir(parents=True, exist_ok=True)
            before = part.stat().st_size if part.exists() else 0
            if shutil.disk_usage(part.parent).free < entries[rel] - before + RESERVE:
                continue  # keep the reserve free; a smaller file may still fit
            if not copy_original(rel):
                busy = True
                break
        except (OSError, subprocess.SubprocessError) as e:
            if part.exists() and part.stat().st_size > before and reachable():
                busy = True  # the connection dropped but the file is moving
                continue
            failure(rel, e)
            continue
        failed.pop(key(rel), None)
        set_link(rel, pinned[rel])
        warmed += 1
    if warmed:
        log(f"cached {warmed} originals, {len(missing) - warmed + len(unsettled)} remaining")

    # os.walk checks whether each symlink points to a directory, causing SMB
    # round trips for originals. Inspect only the local side of each link.
    removed = 0
    folders = [FARM]
    while folders:
        with os.scandir(folders.pop()) as items:
            for item in items:
                rel = os.path.relpath(item.path, FARM)
                if item.is_symlink():
                    if rel in links:
                        continue
                elif item.is_dir(follow_symlinks=False):
                    folders.append(item.path)
                    continue
                elif (not item.is_file(follow_symlinks=False) or not is_proxy(rel)
                      or rel in entries or rel.endswith(".part")):
                    continue
                os.unlink(item.path)
                removed += 1
    if copied or removed:
        log(f"synced: {copied} proxies copied, {removed} stale entries removed")

    save_set(failed_path, {f"{k}\t{at}\t{n}" for k, (at, n) in failed.items()})
    # Look again at the latest after 15 minutes, so a deleted local file comes back.
    again = [now + ACTIVE, *(at for at, _ in failed.values() if at > now)]
    if busy:
        again.append(time.time() + (WAIT if feed.paused else 0))
    again += [pending[r] + SETTLE if pending[r] + SETTLE > now else time.time() + WAIT for r in unsettled]
    save_set(settled_path(), {f"{state(manifest)} {min(again)}"})
    return busy or bool(unsettled)


def lock(name, seconds):
    f = open(os.path.join(os.path.dirname(LOG), name), "w")
    end = time.monotonic() + seconds
    while True:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return f
        except BlockingIOError:
            if time.monotonic() >= end:
                f.close()
                raise
            time.sleep(0.1)


def run():
    """Keep passing while there is work or recent activity; otherwise one cheap question and out."""
    try:
        only = lock("resolve-proxy-sync.run.lock", 0)
    except BlockingIOError:
        return
    feed, busy = Feed(), False
    with only:
        try:
            if not mount():
                return
            feed.ask(0)
            feed.take()
            # Each launch remounts a lost share, so leave when it is gone.
            while os.path.ismount(REMOTE):
                if needed():
                    with lock("resolve-proxy-sync.lock", float("inf")):
                        busy = sync(feed)
                elif not busy and time.monotonic() >= feed.until:
                    break
                feed.poll()
                time.sleep(0.5)  # lets the app take the lock
        except Offline:
            pass  # the next launch tries again
        finally:
            feed.close()


def selftest():
    e = {"a/b/Proxy/x.mov": 1, "a/b/x.MP4": 2, "a/c/y.MP4": 3, "audio/s.wav": 4}
    real, links = plan(e)
    assert real == {"", "a", "a/b", "a/b/Proxy"}, real
    assert links == {"a/b/x.MP4", "a/c", "audio"}, links


if __name__ == "__main__":
    selftest()
    if sys.argv[1:] == ["--selftest"]:
        print("ok"); sys.exit()
    configure()
    if sys.argv[1:] in (["--active"], ["--inactive"]):
        known = read_set(PINS.with_name("projects.txt"))
        pins = read_set(PINS)
        print("\n".join(sorted(known & pins if sys.argv[1] == "--active" else known - pins)))
        sys.exit()
    if os.path.islink(FARM):
        sys.exit("ResolveLocal is a link, not a folder. Nothing was changed.")
    os.makedirs(FARM, exist_ok=True)
    if len(sys.argv) == 1:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit())  # launchd stopping us: still end transfers cleanly
        run()
        sys.exit()
    try:
        held = lock("resolve-proxy-sync.lock", 180)
    except BlockingIOError:
        sys.exit("FileFlow has been copying for 3 minutes without a break. Nothing was changed. Try again shortly.")
    with held:
        if len(sys.argv) == 3:
            try:
                manage(*sys.argv[1:])
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                sys.exit(str(e) if isinstance(e, ValueError) else "Could not complete the operation. Check the PC and your Mac cache.")
        else:
            sys.exit("Invalid arguments")
