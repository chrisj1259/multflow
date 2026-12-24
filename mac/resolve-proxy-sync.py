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
import shutil, json, base64, hashlib, ipaddress, re, threading, unicodedata, urllib.parse, zlib
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import contextlib, fcntl, os, signal, subprocess, sys, tempfile, time

CACHE = Path.home() / "Library/Application Support/FileFlow/originals"
PINS = CACHE.parent / "pins.txt"
MANIFEST = CACHE.parent / "manifest.tsv"
CONFIG = CACHE.parent / "config.json"
FARM = str(Path.home() / "ResolveLocal")
LOG = str(Path.home() / "Library/Logs/resolve-proxy-sync.log")
SKIP = ("CacheClip/", ".resolve-backups/")
PC = ADDRESS = REMOTE = SMB = ""  # configure() fills these from CONFIG
LEVELS, MAPPINGS, KEEP = {}, {}, ()
PREFS = Path.home() / "Library/Preferences/Blackmagic Design/DaVinci Resolve"
VIDEO = (".mp4", ".mov", ".mxf", ".avi", ".mts", ".m4v")
UPLOAD = VIDEO + (".mkv", ".webm", ".wav", ".mp3", ".aac", ".m4a", ".aif", ".aiff", ".flac", ".ogg", ".opus", ".wma",
                  ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".webp", ".gif", ".bmp", ".psd", ".exr", ".dpx",
                  ".dng", ".arw", ".srt", ".vtt", ".ass", ".cube", ".3dl")
SMALL = 200e6   # bytes; smaller uploads do not wait for a card copy. The PC reports them as one, too
QUIET = 10      # seconds a new local file must be unchanged before it is uploaded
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
    global PC, ADDRESS, REMOTE, SMB, LEVELS, MAPPINGS, KEEP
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
        mappings, keep = c.get("mappings", {}), c.get("keep_local", [])
        if not isinstance(mappings, dict) or not all(isinstance(v, str) for v in mappings.values()):
            raise ValueError('"mappings" needs a folder name for each folder')
        if not isinstance(keep, list) or not all(isinstance(k, str) and re.fullmatch(name, k) for k in keep):
            raise ValueError('"keep_local" needs a list of top folder names')
    except (OSError, ValueError, AttributeError) as e:
        sys.exit(f"FileFlow settings problem in {CONFIG}: {e}. Nothing was changed.")
    PC, ADDRESS, REMOTE, LEVELS = f"{c['host']}:{c['root']}/", address, "/Volumes/" + c["share"], levels
    MAPPINGS = {os.path.expanduser(k): v for k, v in mappings.items()}
    KEEP = tuple(k + "/" for k in keep)
    SMB = f"smb://{urllib.parse.quote(c['user'])}@{address}/{urllib.parse.quote(c['share'])}"


def server():
    """Address the share is mounted from, or None. Asks the mount table, since touching a dead share can hang."""
    table = subprocess.run(["/sbin/mount"], capture_output=True, text=True).stdout
    found = re.search(rf"^//(?:[^@/]*@)?([^/]+)/.* on {re.escape(REMOTE)} \(", table, re.M)
    return found and found.group(1)


def sharing(address, tries=1):
    return any(subprocess.run(["/usr/bin/nc", "-z", "-G", "3", address, "445"], capture_output=True).returncode == 0
               for _ in range(tries))


def mount():
    """Connect the share with the password from the login Keychain, directly at home and by Tailscale elsewhere.
    False while the PC is away."""
    now = server()
    if now and now != ADDRESS:
        if sharing(now, tries=3):
            return True
        # We left home, so this connection is dead. Without force the unmount would wait for the PC.
        subprocess.run(["/usr/sbin/diskutil", "unmount", "force", REMOTE], capture_output=True)
        now = None
    ip = lan()
    direct = ip if ip and sharing(ip) else None
    if now:
        # diskutil, since macOS denies umount to background jobs. It refuses while a copy or another program has a file open, and Resolve is never interrupted.
        if not direct or resolve_open() or subprocess.run(
                ["/usr/sbin/diskutil", "unmount", REMOTE], capture_output=True).returncode:
            return True
    for address in filter(None, (direct, ADDRESS)):
        if address == direct or sharing(address):
            with contextlib.suppress(subprocess.TimeoutExpired):  # a password question nobody answers
                subprocess.run(["/usr/bin/osascript", "-e", "on run argv", "-e", "mount volume (item 1 of argv)",
                                "-e", "end run", SMB.replace("@" + ADDRESS + "/", "@" + address + "/")],
                               capture_output=True, timeout=60)
            if server():
                return True
    return False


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


RECEIVE = r"""
import hashlib, json, os, re, shutil, sys, unicodedata
q = json.loads(sys.stdin.buffer.readline())
long = (lambda p: '\\\\?\\' + p) if os.name == 'nt' else (lambda p: p)
nfc = lambda n: unicodedata.normalize('NFC', n)
fold = lambda n: nfc(n).casefold()

def say(**answer):
    print(json.dumps(answer), flush=True)
    if 'status' in answer:
        sys.exit()

def sha(path):
    h = hashlib.sha256()
    with open(long(path), 'rb') as f:
        while block := f.read(1048576):
            h.update(block)
    return h.hexdigest()

def compare():
    same = os.path.isfile(long(target)) and os.path.getsize(long(target)) == q['size'] and sha(target) == q['sha']
    s = os.stat(long(target))
    say(status='done' if same else 'conflict', name='/'.join(names),
        pc=f'{s.st_size}\t{s.st_mtime_ns // 100 + 621355968000000000}')

parts = q['rel'].split('/')
for n in parts:
    if (n in ('', '.', '..') or re.search(r'[<>:"|?*\\\x00-\x1f]', n) or n[-1] in '. '
            or re.match(r'(con|prn|aux|nul|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])\s*(\.|$)', n, re.I)):
        say(status='refused', why='Windows cannot store the name "' + n + '"')
root = here = os.path.realpath(q['root'])
names = []
for i, n in enumerate(parts):
    # Windows keeps both forms of an accented name apart, so match what is there already.
    there = [e for e in os.listdir(long(here)) if fold(e) == fold(n)]
    names.append(n if n in there else there[0] if there else nfc(n))
    target = os.path.join(here, names[-1])
    if i == len(parts) - 1:
        break
    if not there:
        os.mkdir(long(target))
    if not os.path.isdir(long(target)) or os.path.commonpath([root, os.path.realpath(target)]) != root:
        say(status='refused', why='its folder is not inside the media folder')
    here = target
if os.path.lexists(long(target)):
    compare()
part = os.path.join(here, '.' + names[-1] + '.' + q['sha'][:16] + '.part')
for e in os.listdir(long(here)):  # older versions of this same upload
    if (e.startswith('.' + names[-1] + '.') and re.fullmatch(r'[0-9a-f]{16}\.part', e[len(names[-1]) + 2:])
            and e != os.path.basename(part)):
        os.remove(long(os.path.join(here, e)))
have = os.path.getsize(long(part)) if os.path.exists(long(part)) else 0
if have > q['size']:
    os.remove(long(part))
    have = 0
if shutil.disk_usage(long(here)).free < q['size'] - have + 5 * 1024**3:
    sys.exit('the PC disk is almost full')
say(offset=have)
with open(long(part), 'ab') as f:
    while have < q['size']:
        block = sys.stdin.buffer.read1(min(1048576, q['size'] - have))
        if not block:
            sys.exit()  # paused or cut off; the next try continues here
        f.write(block)
        have += len(block)
    f.flush()
    os.fsync(f.fileno())
if sha(part) != q['sha']:
    os.remove(long(part))
    sys.exit('the copy did not match, starting again')
os.utime(long(part), ns=(q['mtime'], q['mtime']))
if os.name != 'nt' and os.path.lexists(target):
    compare()
try:
    os.rename(long(part), long(target))  # on Windows this never replaces a file
except FileExistsError:
    os.remove(long(part))
compare()
"""


def upload(rel, stop, opts):
    """Send one new local file. The PC names it only when all of it matches. Returns the PC's answer, or None when stop() asked for a pause."""
    with open(os.open(os.path.join(FARM, rel), os.O_RDONLY | os.O_NOFOLLOW), "rb") as f:
        info, h = os.fstat(f.fileno()), hashlib.sha256()
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
        proc = subprocess.Popen(ssh(opts, python(RECEIVE)), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE)
        try:
            proc.stdin.write(json.dumps({"root": PC.partition(":")[2], "rel": rel, "size": info.st_size,
                                         "mtime": info.st_mtime_ns, "sha": h.hexdigest()}).encode() + b"\n")
            proc.stdin.flush()
            answer = json.loads(proc.stdout.readline())
            if "offset" in answer:
                f.seek(answer["offset"])
                share, begin, sent, rate = SHARE if resolve_open() else 0, None, 0, None
                for block in iter(lambda: f.read(65536), b""):
                    if stop():
                        return None
                    current = os.fstat(f.fileno())
                    if (current.st_size, current.st_mtime_ns) != (info.st_size, info.st_mtime_ns):
                        raise OSError("changed while it was being sent")
                    proc.stdin.write(block)
                    sent += len(block)
                    # Same measuring as SEND: 2 MB fill the buffers, 4 MB show the speed.
                    if share and rate:
                        time.sleep(max(0, begin + sent / rate - time.monotonic()))
                    elif share and sent >= (2 << 20 if begin is None else 4 << 20):
                        rate = begin and sent / max(time.monotonic() - begin, 0.001) * share
                        begin, sent = time.monotonic(), 0
                proc.stdin.flush()
                answer = json.loads(proc.stdout.readline())
            return {**answer, "size": info.st_size, "mtime": info.st_mtime_ns}
        except (BrokenPipeError, ValueError):
            proc.kill()
            raise subprocess.CalledProcessError(proc.wait(), "ssh", stderr=proc.stderr.read())
        finally:
            proc.kill()
            proc.wait()
            for pipe in (proc.stdout, proc.stderr):
                pipe.close()
            with contextlib.suppress(BrokenPipeError):
                proc.stdin.close()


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
    current = {project(r) for r in entries if r.lower().endswith(VIDEO) and not is_proxy(r)}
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
    # Files made on this Mac go too, once the PC has them, under the PC's spelling of their names.
    seen, own = uploads(), {}
    for rel, info in local_files():
        if fold(rel).startswith(fold(folder) + "/"):
            last = seen.get(rel, {})
            ok = last.get("status") == "done" and [last["size"], last["mtime"]] == [info.st_size, info.st_mtime_ns]
            if action == "--finish" and not ok:
                raise ValueError(f"{rel} has not reached the PC yet. Nothing was cleared. Check Status.")
            own[Path(FARM, rel)] = rel, (info.st_size, info.st_mtime_ns)
            files.append((Path(FARM, rel), last.get("name", rel)))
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
    for path, (rel, before) in own.items():
        if (path.stat().st_size, path.stat().st_mtime_ns) != before:
            raise ValueError(f"{rel} changed during the check. Nothing was cleared.")
    for path, rel in files:
        link = Path(FARM) / rel
        if path not in own and link.is_symlink() and os.readlink(link) == str(path):
            set_link(rel, os.path.join(REMOTE, rel))
    for path, name in files + originals(folder, partial=True):
        path.unlink()
        if path in own:
            set_link(own[path][0], os.path.join(REMOTE, name))
    save_set(PINS, pins - {folder})
    log(f"finished {folder}, cleared {size} bytes of local originals")
    print(f"Finished. Cleared {size / 1e9:.2f} GB of local copies. Windows files and proxies are unchanged.")


def local_files():
    """(relative path, stat) of media that lives in ResolveLocal itself: not links, caches or proxies."""
    folders = [FARM]
    while folders:
        with os.scandir(folders.pop()) as items:
            for item in items:
                if item.name.startswith(".") or item.name.lower() in ("proxy", "proxymedia", "cacheclip"):
                    continue
                if item.is_dir(follow_symlinks=False):
                    folders.append(item.path)
                elif item.is_file(follow_symlinks=False) and item.name.lower().endswith(UPLOAD):
                    info = item.stat(follow_symlinks=False)
                    if info.st_size:  # some programs create an empty file first
                        yield os.path.relpath(item.path, FARM), info


def fold(rel):
    return unicodedata.normalize("NFC", rel).casefold()


def uploads(new=None):
    """What happened to each local file, by relative path. Saves new when given."""
    path = PINS.with_name("uploads.json")
    if new is not None:
        new = {rel: u for rel, u in new.items() if os.path.lexists(os.path.join(FARM, rel))}
        path.with_suffix(".new").write_text(json.dumps(new, indent=1))
        path.with_suffix(".new").replace(path)
    return json.loads(path.read_text()) if path.exists() else {}


def being_written(path):
    out = subprocess.run(["/usr/sbin/lsof", "-w", "-F", "a", "--", path], capture_output=True, text=True).stdout
    return any(line in ("aw", "au") for line in out.splitlines())


def to_upload(entries, stamps):
    """(size, path) of local files the PC may not have, or may have with other content. Smallest first."""
    on_pc = {fold(r): f"{entries[r]}\t{stamps.get(r, 0)}" for r in entries}
    seen, now, found = uploads(), time.time(), []
    for rel, info in local_files():
        last, there = seen.get(rel), on_pc.get(fold(rel))
        if last and [last["size"], last["mtime"]] == [info.st_size, info.st_mtime_ns]:
            if last["status"] == "failed":
                if now < last["retry"]:
                    continue
            # A finished upload that later vanishes from the PC was removed there on purpose.
            elif last.get("pc") == there or last["status"] == "done" and there is None:
                continue
        if now - info.st_ctime >= QUIET and not being_written(os.path.join(FARM, rel)):
            found.append((info.st_size, rel))
    return sorted(found)


def mapping_problems():
    """Resolve rewrites config.dat from .config.data, so a row must be in both to last."""
    problems = []
    for name, pattern in (("config.dat", r"Site\.1\.FS\.(\d+)\.(Mapped)?Root = (.*)"),
                          (".config.data", r"IoFs(Mapped)?Mount_(\d+) = (.*)")):
        rows = {}
        with contextlib.suppress(OSError):
            for line in (PREFS / name).read_text(errors="replace").splitlines():
                m = re.fullmatch(pattern, line)
                if m:
                    number, mapped = m.group(1, 2) if name == "config.dat" else m.group(2, 1)
                    rows.setdefault(number, {})[bool(mapped)] = m.group(3).strip()
        for folder, target in MAPPINGS.items():
            if {False: folder, True: target} not in rows.values():
                problems.append(f"Resolve on this Mac lost its folder mapping {folder} to {target} ({name}). "
                                "Clips may show as offline.")
    return problems


def warnings():
    text = {"conflict": "The PC already has a different file with this name. Rename yours to upload it:",
            "refused": "This file cannot go to the PC:", "failed": "Not uploaded yet, will retry:"}
    found = [f"{text[u['status']]} {rel}" + (f" ({u['why']})" if u.get("why") else "")
             for rel, u in sorted(uploads().items())
             if u["status"] in text and u.get("tries", 3) >= 3 and os.path.lexists(os.path.join(FARM, rel))]
    return mapping_problems() + found


def notify(text):
    # Never worth failing or delaying a sync for.
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        # The app shows it, so it carries FileFlow's name and icon instead of Script Editor's.
        subprocess.run(["/usr/bin/open", "-gjn", "--env", "FILEFLOW_NOTE=" + text,
                        str(Path.home() / "Applications/FileFlow.app")], capture_output=True, timeout=10)


def clips(entries):
    """(project, video, its proxy, whether that proxy is in place on this Mac)"""
    for rel in entries:
        folder = project(rel)
        if folder and rel.lower().endswith(VIDEO) and "Proxy" not in rel.split("/") and "ProxyMedia" not in rel.split("/"):
            proxy = f"{os.path.dirname(rel)}/Proxy/{os.path.splitext(os.path.basename(rel))[0]}.mov"
            local = os.path.join(FARM, proxy)
            yield folder, rel, proxy, (proxy in entries and os.path.isfile(local)
                                       and os.path.getsize(local) == entries[proxy])


def announce(entries):
    """One notification per finished batch of new clips. Returns when to look again, if one is still growing."""
    path = PINS.with_name("ready.txt")
    first, known = not path.exists(), read_set(path)
    fresh, waiting = {}, set()
    for folder, rel, proxy, ready in clips(entries):
        if not ready:
            waiting.add(folder)
        elif rel not in known:
            fresh.setdefault(folder, []).append((rel, os.path.getmtime(os.path.join(FARM, proxy))))
    again = []
    for folder, batch in fresh.items():
        # A clip that never gets a proxy must not hold back the rest for good.
        settled = max(at for _, at in batch) + 180
        if not first and folder in waiting and time.time() < settled:
            again.append(settled)
            continue
        known.update(rel for rel, _ in batch)
        save_set(path, known)
        if not first:
            count = len(batch)
            notify(f"{os.path.basename(folder)}: {count} new clip{'s are' if count > 1 else ' is'} ready to edit.")
    if first:
        save_set(path, known)
    return again


def status():
    lines = ["The PC is connected." if reachable() else
             "The PC cannot be reached. Clips already on this Mac still work, and FileFlow carries on when it is back."]
    if not os.path.ismount(REMOTE):
        lines.append(f"{os.path.basename(REMOTE)} is not connected.")
    entries, stamps = parse(MANIFEST.read_bytes()) if MANIFEST.exists() else ({}, {})
    done = {}
    for folder, _, _, ready in clips(entries):
        done.setdefault(folder, []).append(ready)
    for folder in sorted(read_set(PINS)) + [k.rstrip("/") for k in KEEP]:
        full = [r for r in stamps if r.startswith(folder + "/") and not is_proxy(r) and not r.endswith(".part")]
        if not full:
            continue
        left = [r for r in full if not (os.path.isfile(CACHE / stamps[r] / r) or
                                        os.path.isfile(f"{FARM}/{r}") and
                                        os.path.realpath(f"{FARM}/{r}").startswith(os.path.realpath(FARM) + "/"))]
        text = f"{os.path.basename(folder)}: "
        if folder in done:
            text += f"{sum(done[folder])} of {len(done[folder])} clips ready to edit. "
        text += f"{len(full) - len(left)} of {len(full)} full-size files on this Mac"
        lines.append(text + (f", about {sum(entries[r] for r in left) / 1e9:.1f} GB to go." if left else "."))
    stuck = [line.split("\t")[2] for line in sorted(read_set(PINS.with_name("failed.txt")))]
    problems = warnings() + [f"Could not copy yet, will retry: {rel}" for rel in stuck if rel in entries]
    try:
        waiting = len(to_upload(entries, stamps))
    except OSError:
        waiting = 0
    if waiting:
        lines.append(f"{waiting} new file{'s' if waiting > 1 else ''} on this Mac still to upload.")
    if len(problems) > 10:
        problems[10:] = [f"And {len(problems) - 10} more, listed in {LOG}."]
    return "\n\n".join(lines + problems)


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
    settings = repr((LEVELS, MAPPINGS, KEEP)).encode()
    return hashlib.sha256(manifest + settings + (PINS.read_bytes() if PINS.exists() else b"")).hexdigest()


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
    pins = tuple(x.rstrip("/") + "/" for x in discover(entries) if x) + KEEP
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
        own = os.path.join(FARM, node)
        if os.path.isfile(own) and not os.path.islink(own):
            continue  # made on this Mac; the upload step compares it with the PC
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

    for size, rel in to_upload(entries, stamps):
        halt = lambda: stop() or feed.paused and size >= SMALL
        if busy or halt():
            busy = True
            break
        seen = uploads()
        try:
            answer = transfer(lambda opts: upload(rel, halt, opts))
        except (OSError, subprocess.SubprocessError) as e:
            if not reachable():
                raise Offline
            info = Path(FARM, rel).lstat() if os.path.lexists(os.path.join(FARM, rel)) else None
            if info is None:
                continue  # removed or renamed meanwhile
            tries = (seen.get(rel, {}).get("tries", 0) if seen.get(rel, {}).get("status") == "failed" else 0) + 1
            why = (getattr(e, "stderr", None) or b"").decode(errors="replace").strip()[-200:]
            answer = {"status": "failed", "size": info.st_size, "mtime": info.st_mtime_ns, "tries": tries, "why": why,
                      "retry": time.time() + min(60 * 2**tries, 6 * 3600)}
        if answer is None:
            busy = True
            break
        if answer["status"] != "failed" or answer["tries"] == 1:
            log(f"upload {answer['status']}: {rel} {answer.get('why', '')}".rstrip())
        if answer["status"] == "refused":
            answer["pc"] = None
        uploads({**seen, rel: answer})

    # A Finder copy can appear on the PC before it is complete. Look at new project
    # originals twice, minutes apart: here, then at the file itself on the PC. The
    # manifest cannot be the second look, since the PC rewrites it only on a change.
    pending_path = PINS.with_name("pending.txt")
    now = time.time()
    # Lines from older versions have no time and never match, so their wait starts over.
    previous = dict(line.rpartition("\t")[::2] for line in read_set(pending_path))
    pending = {}
    for r in missing:
        if (project(r) or r.startswith(KEEP)) and not pinned[r].with_name(pinned[r].name + ".part").exists():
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
    # A folder made here may be spelled in another case or accent form than on the PC.
    keep_links, keep_files = {fold(r) for r in links}, {fold(r) for r in entries}
    removed = 0
    folders = [FARM]
    while folders:
        with os.scandir(folders.pop()) as items:
            for item in items:
                if item.name in ("CacheClip", ".gallery"):
                    continue  # Resolve's own
                rel = os.path.relpath(item.path, FARM)
                if item.is_symlink():
                    if fold(rel) in keep_links:
                        continue
                elif item.is_dir(follow_symlinks=False):
                    folders.append(item.path)
                    continue
                elif (not item.is_file(follow_symlinks=False) or not is_proxy(rel)
                      or fold(rel) in keep_files or rel.endswith(".part")):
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
    if not feed.paused:  # a batch is complete once the PC has nothing left to copy or make
        again += announce(entries)
    if not resolve_open():  # it may be rewriting its settings
        told, current_warnings = PINS.with_name("warned.txt"), set(warnings())
        fresh = sorted(current_warnings - read_set(told))
        for text in fresh:
            log(text)
        if fresh:
            notify(fresh[0] if len(fresh) == 1 else f"{len(fresh)} things need attention. Open FileFlow and choose Status.")
        if current_warnings != read_set(told):
            save_set(told, current_warnings)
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
    feed, busy, scan = Feed(), False, 0
    with only:
        try:
            if not mount():
                return
            feed.ask(0)
            feed.take()
            # Each launch remounts a lost share and reads the settings, so leave when either changes.
            settings = CONFIG.stat().st_mtime_ns if CONFIG.exists() else 0
            while settings == (CONFIG.stat().st_mtime_ns if CONFIG.exists() else 0):
                local = False
                if time.monotonic() >= scan:
                    if not server():
                        break
                    scan = time.monotonic() + QUIET
                    local = MANIFEST.exists() and any(size < SMALL or not feed.paused for size, _ in
                                                      to_upload(*parse(MANIFEST.read_bytes())))
                if local or needed():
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
    if sys.argv[1:] == ["--status"]:
        print(status())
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
