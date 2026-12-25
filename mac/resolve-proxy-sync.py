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
import shutil, json, base64, hashlib, ipaddress, re, socket, threading, unicodedata, urllib.parse, zlib
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import contextlib, errno, functools, os, signal, stat, subprocess, sys, tempfile, time

WINDOWS = os.name == "nt"  # an editing computer that runs Windows (experimental)
if WINDOWS:
    import ctypes, msvcrt

    class Popen(subprocess.Popen):  # under pythonw every console program would open its own window
        def __init__(self, *args, **kwargs):
            kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
            super().__init__(*args, **kwargs)

    subprocess.Popen = Popen  # subprocess.run uses it too
    APP = Path(os.environ["LOCALAPPDATA"], "multflow")
else:
    import fcntl
    APP = Path.home() / "Library/Application Support/multflow"
HERE = "this computer" if WINDOWS else "this Mac"  # in messages
CACHE = APP / "originals"
PINS = CACHE.parent / "pins.txt"
MANIFEST = CACHE.parent / "manifest.tsv"
CONFIG = CACHE.parent / "config.json"
CONFIG_CODING = "utf-8-sig" if WINDOWS else None  # Notepad and PowerShell may add a BOM
FARM = str(Path.home() / "ResolveLocal")
LOG = str(APP / "resolve-proxy-sync.log" if WINDOWS else Path.home() / "Library/Logs/resolve-proxy-sync.log")
SKIP = ("CacheClip/", ".resolve-backups/")
PC = ADDRESS = REMOTE = SMB = ""  # configure() fills these from CONFIG
FIELDS = ("host", "login", "address", "root", "share", "user")  # the connection; only login may be empty
STRANGER = (f"The media folder on the storage computer is not the one {HERE} was using. Nothing was changed. "
            "If that is on purpose, accept it in Settings > Connection.")
UNHELD = set()  # names in the last file list that Windows cannot store
LEVELS, MAPPINGS, KEEP = {}, {}, ()
PROJECTS = frozenset()  # folded paths that are projects whatever LEVELS says
CONFIRMED = frozenset()  # top folders whose grouping the person has decided
NAME = r"[^\W_][\w. $-]*"  # a share, user or keep_local folder
# The behaviour keys of config.json: their defaults, and what each may be besides the default's type.
DEFAULTS = {"menu_icon": "always", "card_action": "notify", "notify_ready": True, "shoot_gap_hours": 4,
            "cache_new": True, "reserve_gb": 30, "slow_with_resolve": True}
CHOICES = {"menu_icon": ("always", "needed"), "card_action": ("notify", "import", "none"),
           "shoot_gap_hours": range(1, 25), "reserve_gb": range(5, 501)}
PREF = dict(DEFAULTS)
READ_AT = None  # config.json's time when configure() read it
PREFS = (Path(os.environ["APPDATA"], "Blackmagic Design/DaVinci Resolve/Preferences") if WINDOWS
         else Path.home() / "Library/Preferences/Blackmagic Design/DaVinci Resolve")
VIDEO = (".mp4", ".mov", ".mxf", ".avi", ".mts", ".m4v")
UPLOAD = VIDEO + (".mkv", ".webm", ".wav", ".mp3", ".aac", ".m4a", ".aif", ".aiff", ".flac", ".ogg", ".opus", ".wma",
                  ".jpg", ".jpeg", ".png", ".tif", ".tiff", ".heic", ".webp", ".gif", ".bmp", ".psd", ".exr", ".dpx",
                  ".dng", ".arw", ".srt", ".vtt", ".ass", ".cube", ".3dl")
SMALL = 200e6   # bytes; smaller uploads do not wait for a card copy. The PC reports them as one, too
QUIET = 10      # seconds a new local file must be unchanged before it is uploaded
# Tailscale is optional. Command line install, Homebrew, or inside the App Store app.
TAILSCALE = next((p for p in ("/usr/local/bin/tailscale", "/opt/homebrew/bin/tailscale",
                              "/Applications/Tailscale.app/Contents/MacOS/Tailscale") if os.path.exists(p)),
                 "/usr/local/bin/tailscale")
if WINDOWS:
    TAILSCALE = shutil.which("tailscale") or r"C:\Program Files\Tailscale\tailscale.exe"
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


def valid(key, value):
    # type(), since a bool would pass for a number
    return type(value) is type(DEFAULTS[key]) and (key not in CHOICES or value in CHOICES[key])


def preferences(c):
    """Every behaviour key. A missing or unusable one is its default: it must never stop a working setup."""
    return {k: c[k] if k in c and valid(k, c[k]) else d for k, d in DEFAULTS.items()}


def registered(c):
    """The usable entries of "projects". The rest are skipped: they must never stop a working sync."""
    listed, found = c.get("projects"), set()
    for path in listed if isinstance(listed, list) else ():
        parts = fold(path).split("/") if isinstance(path, str) else []
        if parts[:2] == ["projects", "video"] and len(parts) > 2 and not {"", ".", "..", "proxy"} & set(parts):
            found.add("/".join(parts))
    return frozenset(found)


def host_name(value):
    """An IPv4 address or a computer name. Nothing that could read as an option, a path or a command."""
    if not isinstance(value, str) or len(value) > 253:
        return False
    labels = value.split(".")
    if labels[-1].isdecimal():  # numbers must be a whole address, not a name
        try:
            return str(ipaddress.IPv4Address(value)) == value
        except ValueError:
            return False
    return all(re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9_-]*[A-Za-z0-9])?", part) for part in labels)


PART = r"/[^/\\:*?\"<>|\x00-\x1f]+"  # one folder of the media folder's path


def connection(c):
    """The connection keys, checked: they reach ssh, scp, mount and Python on the PC."""
    q = {k: c.get(k, "") if k == "login" else c.get(k) for k in FIELDS}
    good = {"host": lambda v: re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", v),
            "login": lambda v: not v or re.fullmatch(NAME, v), "address": host_name,
            "root": lambda v: re.fullmatch(rf"[A-Za-z]:({PART})+|({PART}){{2,}}", v) and "/.." not in v,
            "share": lambda v: re.fullmatch(NAME, v) and "/.." not in v,
            "user": lambda v: re.fullmatch(NAME, v) and "/.." not in v}
    for field, value in q.items():
        if not isinstance(value, str) or not good[field](value):
            raise ValueError(f'"{field}" is missing or not valid')
    return q


def checked(c):
    """Every key the sync cannot do without or must not guess."""
    q = connection(c)
    levels = c.get("project_levels", {})
    if not isinstance(levels, dict) or not all(type(n) is int and 1 <= n <= 5 for n in levels.values()):
        raise ValueError('"project_levels" needs whole numbers from 1 to 5')
    mappings, keep = c.get("mappings", {}), c.get("keep_local", [])
    if not isinstance(mappings, dict) or not all(isinstance(v, str) for v in mappings.values()):
        raise ValueError('"mappings" needs a folder name for each folder')
    if not isinstance(keep, list) or not all(isinstance(k, str) and re.fullmatch(NAME, k) for k in keep):
        raise ValueError('"keep_local" needs a list of top folder names')
    return q, levels, mappings, keep


def configure():
    """Read this machine's settings. Any problem stops multflow before it changes something."""
    global PC, ADDRESS, REMOTE, SMB, LEVELS, MAPPINGS, KEEP, PREF, RESERVE, READ_AT, PROJECTS, CONFIRMED
    try:
        READ_AT = CONFIG.stat().st_mtime_ns  # before reading: a save in between must still be seen
        c = json.loads(CONFIG.read_text(encoding=CONFIG_CODING))
        q, levels, mappings, keep = checked(c)
    except (OSError, ValueError, AttributeError) as e:
        sys.exit(f"multflow settings problem in {CONFIG}: {e}. Nothing was changed.")
    target = f"{q['login']}@{q['host']}" if q["login"] else q["host"]
    PC, ADDRESS, REMOTE, LEVELS = f"{target}:{q['root']}/", q["address"], "/Volumes/" + q["share"], levels
    if WINDOWS:  # nothing is mounted: links go straight to the share
        REMOTE = "\\\\" + q["address"] + "\\" + q["share"]
    MAPPINGS = {os.path.normpath(os.path.expanduser(k)) if WINDOWS else os.path.expanduser(k): v for k, v in mappings.items()}
    KEEP = tuple(k + "/" for k in keep)
    PREF, PROJECTS = preferences(c), registered(c)
    CONFIRMED = registered({"projects": c.get("confirmed")})
    RESERVE = PREF["reserve_gb"] * 1024**3
    SMB = f"smb://{urllib.parse.quote(q['user'])}@{ADDRESS}/{urllib.parse.quote(q['share'])}"


def server(remote=None):
    """Address the share is mounted from, or None. Asks the mount table, since touching a dead share can hang."""
    if WINDOWS:  # nothing is mounted, so the question is whether the storage computer answers
        return ADDRESS if sharing(ADDRESS) else None
    table = subprocess.run(["/sbin/mount"], capture_output=True, text=True).stdout
    found = re.search(rf"^//(?:[^@/]*@)?([^/]+)/.* on {re.escape(remote or REMOTE)} \(", table, re.M)
    return found and found.group(1)


def sharing(address, tries=1):
    return any(answers(address, 445) for _ in range(tries))


def answers(address, port):
    if WINDOWS:
        try:
            with socket.create_connection((address, port), 3):
                return True
        except (OSError, UnicodeError):
            return False
    try:  # -G bounds the connection, the timeout a name that never resolves
        return subprocess.run(["/usr/bin/nc", "-z", "-G", "3", address, str(port)],
                              capture_output=True, timeout=10).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def peer_address(address):
    """Where Tailscale currently reaches the computer at address, or None."""
    try:
        status = subprocess.run([TAILSCALE, "status", "--json"], capture_output=True, check=True, timeout=5)
        # A name is looked up only here, where Tailscale exists; a numeric address comes back as it is.
        address = socket.gethostbyname(address)
        peer = next(p for p in json.loads(status.stdout)["Peer"].values() if address in p["TailscaleIPs"])
        return str(ipaddress.IPv4Address(peer["CurAddr"].rpartition(":")[0]))
    except (OSError, ValueError, AttributeError, KeyError, TypeError, StopIteration, subprocess.SubprocessError):
        return None


# What the computer calls itself. Also part of the Connection test.
WHO = r"""
import socket, subprocess, sys
def names():
    name = socket.gethostname()
    try:
        found = [name, *socket.gethostbyname_ex(name)[2]]
    except OSError:
        found = [name]
    if sys.platform == 'darwin':  # a share mounted through the Finder shows this name
        try:
            run = subprocess.run(['/usr/sbin/scutil', '--get', 'ComputerName'], capture_output=True,
                                 encoding='utf-8', timeout=10)
            found += run.stdout.splitlines()[:1]
        except (OSError, subprocess.SubprocessError, UnicodeError):
            pass
    return found
"""


def pc_names():
    """The PC's own name and addresses, or None when it cannot be asked."""
    try:
        return windows(WHO + "import json\nprint(json.dumps({'names': names()}))\n", [], timeout=20)["names"]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return None


def same_server(mounted, address, host, names=()):
    """Whether the name in the mount table is the configured computer: by name, by address, through Tailscale
    or by what that computer calls itself."""
    def plain(name):
        name = urllib.parse.unquote(name).casefold().rstrip(".")
        return name.removesuffix("._smb._tcp.local").removesuffix(".local")

    def addresses(name):
        try:
            return {found[4][0] for found in socket.getaddrinfo(name, 445, socket.AF_INET)}
        except (OSError, UnicodeError):
            return set()

    if plain(mounted) in map(plain, (address, host, *names)):
        return True
    theirs = addresses(urllib.parse.unquote(mounted)) or addresses(plain(mounted))
    if theirs & set(names):
        return True
    return bool(theirs & (addresses(address) | addresses(host))) or peer_address(address) in theirs


def configured(now, names=()):
    return same_server(now, ADDRESS, PC.partition(":")[0].rpartition("@")[2], names)


def note_server(now):
    """Records, for the app, a share of this name that another computer serves. Says nothing when in doubt."""
    noted = PINS.with_name("othershare.txt")
    if not configured(now):
        names = pc_names()
        if names is None:
            return
        if not configured(now, names):
            if not noted.exists():
                write(noted, f"{os.path.basename(REMOTE)} is connected from {now}, not from {ADDRESS}. "
                             "Eject it in Finder, then connect it again.")
                log(noted.read_text())
            return
    noted.unlink(missing_ok=True)


def numeric(name):
    try:
        ipaddress.IPv4Address(name)
        return True
    except ValueError:
        return False


def mount():
    """Connect the share with the password from the login Keychain, directly at home and by Tailscale elsewhere.
    False while the PC is away."""
    if WINDOWS:  # never unmounts or asks for a password: Windows keeps the login the person saved
        return bool(server())
    now = server()
    # A computer name may come back in another case or with a final dot.
    if now and now.casefold().rstrip(".") != ADDRESS.casefold().rstrip("."):
        # Finder's "Name._smb._tcp.local" is nothing to probe, so it is never unmounted.
        if not host_name(now) or sharing(now, tries=3):
            note_server(now)
            return True
        # A numeric address is our own direct route. A name that is not ours is left alone under Resolve.
        if not numeric(now) and resolve_open() and not configured(now):
            note_server(now)
            return True
        # We left home, so this connection is dead. Without force the unmount would wait for the PC.
        subprocess.run(["/usr/sbin/diskutil", "unmount", "force", REMOTE], capture_output=True)
        now = None
    if not now or now.casefold().rstrip(".") == ADDRESS.casefold().rstrip("."):
        PINS.with_name("othershare.txt").unlink(missing_ok=True)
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
    direct = ["-o", "HostName=" + ip, "-o", "HostKeyAlias=" + PC.partition(":")[0].rpartition("@")[2],
              "-o", "ConnectTimeout=2",
              "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=2",
              "-o", "ControlPersist=60"] if ip else []
    found = direct + ["-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15",
                     "-o", "ServerAliveCountMax=3", "-o", "ControlMaster=auto",
                     "-o", "ControlPath=~/.ssh/ff-%C", "-o", "ControlPersist=20"]
    if WINDOWS:  # Windows OpenSSH cannot share connections, and can hang when asked to
        found = [a for i in range(0, len(found), 2) if not found[i + 1].startswith("Control") for a in found[i:i + 2]]
    return found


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
                found = peer_address(ADDRESS)
                if found and WINDOWS:  # a private address that ssh reaches with the pinned host key is enough
                    if ipaddress.IPv4Address(found).is_private and reachable(found):
                        ip = found
                elif found:
                    path = subprocess.run(["/sbin/route", "-n", "get", found], capture_output=True, text=True,
                                          check=True, timeout=5).stdout
                    if (ipaddress.IPv4Address(found).is_private and "gateway:" not in path
                            and re.search(r"interface: en\d", path) and reachable(found)):
                        ip = found
            except (OSError, ValueError, subprocess.SubprocessError):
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
    if WINDOWS:  # not scp: older ones split a name with spaces
        def send(opts):
            with open(dest, "wb") as f:  # from the start again on the other route
                subprocess.run(ssh(opts, python(SEND)), check=True, stdout=f, stderr=subprocess.PIPE, timeout=4 * 3600,
                               input=json.dumps({"root": PC.partition(":")[2], "rel": rel, "offset": 0,
                                                 "share": 0}).encode() + b"\n")
        transfer(send)
        return
    # scp joins the shared connection but never starts one; lan() and Feed do.
    # It also expands remote globs, so "[x]" could silently fetch a sibling.
    target, _, root = PC.partition(":")
    login, _, host = target.rpartition("@")
    who = ["-o", f'User="{login}"'] if login else []  # scp refuses a space in login@host
    source = host + ":" + re.sub(r"([\[\]*?{}\\])", r"\\\1", root + rel)
    transfer(lambda opts: subprocess.run(["scp", "-q", *who, *opts, source, dest], check=True,
                                         stdin=subprocess.DEVNULL, capture_output=True, timeout=4 * 3600))
    os.chmod(dest, 0o644)


def on_mac(root):
    """The storage computer's system, from its media folder: a Mac path or a drive letter."""
    return root.startswith("/")


def python(script, root=None):
    # Only constant scripts are executable. Paths travel as JSON over stdin.
    encoded = base64.b64encode(script.encode()).decode()
    program = "/usr/bin/python3" if on_mac(PC.partition(":")[2] if root is None else root) else "python"
    return program + ' -I -c "import base64;exec(base64.b64decode(\'' + encoded + '\'))"'


def broken(e):
    """A write to a program that already ended. Windows calls that an invalid argument."""
    return isinstance(e, BrokenPipeError) or WINDOWS and isinstance(e, OSError) and e.errno == errno.EINVAL


def ask(proc, **data):
    try:
        proc.stdin.write(json.dumps({"root": PC.partition(":")[2], **data}).encode() + b"\n")
        proc.stdin.close()
    except OSError as e:  # ssh already failed; its exit code says so
        if not broken(e):
            raise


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
            ask(proc, rel=rel, offset=f.tell(), share=SHARE if PREF["slow_with_resolve"] and resolve_open() else 0)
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
import errno, hashlib, json, os, re, shutil, sys, unicodedata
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
        say(status='refused', why='The storage computer cannot store the name "' + n + '"')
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
try:
    if os.name == 'nt':
        os.rename(long(part), long(target))  # on Windows this never replaces a file
    else:  # elsewhere a rename would, so publish with a link
        try:
            os.link(part, target)
            os.remove(part)
        except OSError as e:
            if e.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP):
                raise
            if os.path.lexists(target):  # exFAT has no links: look, then rename
                compare()
            os.rename(part, target)
except FileExistsError:
    os.remove(long(part))
compare()
"""


def upload(rel, stop, opts):
    """Send one new local file. The PC names it only when all of it matches. Returns the PC's answer, or None when stop() asked for a pause."""
    with open(os.open(os.path.join(FARM, rel), os.O_RDONLY | (os.O_BINARY if WINDOWS else os.O_NOFOLLOW)), "rb") as f:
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
                share, begin, sent, rate = SHARE if PREF["slow_with_resolve"] and resolve_open() else 0, None, 0, None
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
        except (OSError, ValueError) as e:
            if not (isinstance(e, ValueError) or broken(e)):
                raise
            proc.kill()
            raise subprocess.CalledProcessError(proc.wait(), "ssh", stderr=proc.stderr.read())
        finally:
            proc.kill()
            proc.wait()
            for pipe in (proc.stdout, proc.stderr):
                pipe.close()
            with contextlib.suppress(OSError if WINDOWS else BrokenPipeError):
                proc.stdin.close()


# Answers as soon as the file list has new content or a card copy starts or ends.
# .activity: "copying" or "idle", then the number of proxies still to make.
# Which media folder this is: its disk and folder number. A new disk, folder or computer changes it.
LIBRARY = r"""
import os, sys
volumes = {}
def library(root):
    try:
        r = os.stat(root)
    except OSError:
        return None
    if sys.platform != 'darwin':
        return f'{r.st_dev & 0xffffffff}:{r.st_ino & 0xffffffffffffffff}'  # as before Python 3.12
    # A Mac renumbers disks at restart, so name the volume. Asked once: WATCH comes here every second.
    if r.st_dev not in volumes:
        import plistlib, subprocess
        def out(*command):
            return subprocess.run(command, capture_output=True, check=True, timeout=30).stdout
        try:
            disk = out('/usr/bin/stat', '-f', '%Sd', root).decode().strip()
            volumes[r.st_dev] = plistlib.loads(out('/usr/sbin/diskutil', 'info', '-plist', disk))['VolumeUUID']
        except Exception:  # no name for the volume: no answer, never a guess
            return None
    return f'{volumes[r.st_dev]}:{r.st_ino}'
"""


IDENTIFY = LIBRARY + r"""
import json, sys
print(json.dumps({'library': library(json.load(sys.stdin)['root'])}))
"""


WATCH = LIBRARY + r"""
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
    answer['library'] = library(q['root'])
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


def replace(src, dst):
    """os.replace. On Windows virus scanners and readers hold a file for a moment, so try again."""
    for pause in (0.1, 0.3, 1) if WINDOWS else ():
        try:
            return os.replace(src, dst)
        except PermissionError:
            time.sleep(pause)
    os.replace(src, dst)


def write(path, text):
    """All of text or the old file, never half of it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".new")
    tmp.write_text(text)
    replace(tmp, path)


def same_library(seen):
    """A new, emptied or different computer behind the same name must not thin out this Mac's copies.
    seen is what the PC answers now, or None; a new one is only ever taken on by --accept-library."""
    mine, stranger = PINS.with_name("library.txt"), PINS.with_name("stranger.txt")
    if mine.exists() and mine.read_text() != seen:
        if seen and not (stranger.exists() and stranger.read_text() == seen):
            write(stranger, seen)
            log(STRANGER)
            notify(STRANGER)
        raise Offline
    if not mine.exists() and seen:
        write(mine, seen)
    stranger.unlink(missing_ok=True)


def windows_library():
    return windows(IDENTIFY, [], timeout=60)["library"]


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
        same_library(answer.get("library"))
        if self.paused and not answer["paused"]:
            settled_path().unlink(missing_ok=True)  # originals may continue
        self.paused = answer["paused"]
        if self.paused or resolve_open():
            self.until = max(self.until, time.monotonic() + WAIT + 10)
        if not answer["manifest"]:
            return False
        data = zlib.decompress(base64.b64decode(answer["manifest"]))
        if not data or not data.strip() and MANIFEST.exists() and MANIFEST.read_bytes().strip():
            raise ValueError("empty manifest")  # never "PC has nothing": that would delete every proxy
        MANIFEST.parent.mkdir(parents=True, exist_ok=True)
        tmp = MANIFEST.with_suffix(".new")
        tmp.write_bytes(data)
        replace(tmp, MANIFEST)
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


@functools.lru_cache(maxsize=4)
def parents(projects):
    """Every folder under projects/video that holds a registered project."""
    return frozenset("/".join(p.split("/")[:i]) for p in projects for i in range(3, p.count("/") + 1))


def project(rel):
    parts = rel.split("/")
    if parts[:2] != ["projects", "video"] or len(parts) < 4:
        return None
    if PROJECTS:
        folded = fold(rel).split("/")
        for i in range(len(parts) - 1, 2, -1):  # the longest match
            if "/".join(folded[:i]) in PROJECTS:
                return "/".join(parts[:i])
    level = LEVELS.get(parts[2])
    if level is None:  # the app matches categories without case; an exact name still wins
        level = next((n for k, n in LEVELS.items() if k.casefold() == parts[2].casefold()), 0)
    depth = 3 + level
    if PROJECTS:  # never a project around a registered one: go down until beside it
        while depth < len(parts) and "/".join(folded[:depth]) in parents(PROJECTS):
            depth += 1
    if len(parts) <= depth or "Proxy" in parts[:depth]:
        return None
    return "/".join(parts[:depth])


def read_set(path):
    return set(path.read_text().splitlines()) if path.exists() else set()


def save_set(path, values):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".new")
    tmp.write_text("".join(x + "\n" for x in sorted(values)))
    replace(tmp, path)


def finish_regroup():
    """Completes a regrouping that was interrupted. The config.json write is what decides it: without it nothing
    else had changed yet. Call under the sync's lock, before touching pins."""
    journal = PINS.with_name("regroup.json")
    if not journal.exists():
        return
    j = json.loads(journal.read_text())
    if {fold(p) for p in j["chosen"]} <= registered(json.loads(CONFIG.read_text(encoding=CONFIG_CODING))):
        known = PINS.with_name("projects.txt")
        save_set(known, read_set(known) - set(j["split"]) | set(j["known"]))
        save_set(PINS, read_set(PINS) - set(j["split"]) | set(j["pins"]))
    journal.unlink()


def questions(rels, confirmed):
    """Top folders with videos in folders of their own that nobody has decided about."""
    levels = {k.casefold() for k in LEVELS}  # a level already groups those
    tops = {}
    for rel in rels:
        parts = rel.split("/")
        if (len(parts) < 4 or parts[:2] != ["projects", "video"] or parts[2].casefold() in levels
                or not rel.lower().endswith(VIDEO) or {"proxy", "proxymedia"} & {p.casefold() for p in parts[:-1]}):
            continue
        top = tops.setdefault("/".join(parts[:3]), {"videos": 0, "loose": 0, "children": {}})
        top["videos"] += 1
        if len(parts) == 4:
            top["loose"] += 1
            continue
        child = top["children"].setdefault("/".join(parts[:4]), {"videos": 0, "direct": 0, "children": {}})
        child["videos"] += 1
        if len(parts) == 5:
            child["direct"] += 1
        else:
            grand = "/".join(parts[:5])
            child["children"][grand] = child["children"].get(grand, 0) + 1
    found = []
    for path, top in sorted(tops.items()):
        children = []
        for name, child in sorted(top["children"].items()):
            # Not the ones that are a project already, or hold one.
            if any(p == fold(name) or p.startswith(fold(name) + "/") for p in PROJECTS):
                continue
            deep = not child["direct"]
            children.append({"path": name, "videos": child["videos"], "deep": deep, "children": [
                {"path": g, "videos": n} for g, n in sorted(child["children"].items())] if deep else []})
        if children and fold(path) not in confirmed | PROJECTS:
            found.append({"path": path, "videos": top["videos"], "loose": top["loose"], "children": children})
    return found


def discover(entries):
    # Remember old folders permanently so a finished shoot stays finished.
    known = PINS.with_name("projects.txt")
    previous = read_set(known)
    current = {project(r) for r in entries if r.lower().endswith(VIDEO) and not is_proxy(r)}
    current.discard(None)
    pins = read_set(PINS)
    fresh = PINS.with_name("fresh.txt")  # this Mac was just connected for the first time
    if fresh.exists():
        if questions(entries, CONFIRMED):
            return pins  # nothing is grouped or pinned until the person has said what the projects are
        if os.path.isdir(FARM):  # what is on this Mac already is not part of the old archive
            pins |= set(filter(None, (project(rel) for rel, _ in local_files())))
            save_set(PINS, pins)
        fresh.unlink()
    if PREF["cache_new"] and known.exists() and current - previous:
        pins.update(current - previous)
        save_set(PINS, pins)
    if current - previous or not known.exists():
        save_set(known, previous | current)
    return pins


def cached(partial=False):
    # The cache is timestamp / share-relative path. Never follow a symlink.
    if CACHE.is_symlink() or junction(CACHE):
        raise ValueError("Unexpected cache link")
    for base, dirs, files in os.walk(CACHE):
        if WINDOWS:
            dirs[:] = [d for d in dirs if not junction(os.path.join(base, d))]
        for name in files:
            path = Path(base, name)
            stamp, _, rel = path.relative_to(CACHE).as_posix().partition("/")
            if (stamp.isdecimal() and not is_proxy(rel) and name.endswith(".part") == partial
                    and not path.is_symlink() and path.is_file()):
                yield path, rel


@contextlib.contextmanager
def replacing(path):
    # Windows refuses to delete or replace a read-only copy.
    if WINDOWS and path.exists() and path.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
        path.chmod(stat.S_IWRITE)
        try:
            yield
        except OSError:
            path.chmod(stat.S_IREAD)
            raise
    else:
        yield


def remove_original(path):
    with replacing(path):
        path.unlink()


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
        h = hashlib.sha256()  # file_digest needs Python 3.11; a Mac has 3.9
        while block := f.read(1048576):
            h.update(block)
        result[rel] = h.hexdigest()
print(json.dumps(result))
""", paths)


def windows_stable(paths):
    """{rel: "size<tab>ticks"} read from the files themselves. Leaves out files still open for writing."""
    return windows(r"""
import json, os, re, subprocess, sys, time
q = json.load(sys.stdin)
result = {}
def add(rel, s):
    result[rel] = f'{s.st_size}\t{s.st_mtime_ns // 100 + 621355968000000000}'
if os.name == 'nt':
    import ctypes
    k = ctypes.WinDLL('kernel32')
    k.CreateFileW.restype = ctypes.c_void_p
    for rel in q['paths']:
        p = '\\\\?\\' + os.path.abspath(q['root'] + rel)
        h = k.CreateFileW(ctypes.c_wchar_p(p), 0x80000000, 1, None, 3, 0, None)  # read, share read only
        if h in (None, ctypes.c_void_p(-1).value):
            continue
        k.CloseHandle(ctypes.c_void_p(h))
        add(rel, os.stat(p))
else:
    # One lsof per file takes too long for a whole shoot, so ask about many and halve on a hit.
    def look(rels):
        command = ['/usr/sbin/lsof', '-w', '-F', 'a', '--', *(q['root'] + rel for rel in rels)]
        if not re.search('^a[wu]$', subprocess.run(command, capture_output=True, text=True).stdout, re.M):
            for rel in rels:
                try:
                    add(rel, os.stat(q['root'] + rel))
                except OSError:
                    pass
        elif len(rels) > 1:
            look(rels[:len(rels) // 2])
            look(rels[len(rels) // 2:])
    quiet = []
    for rel in q['paths']:
        try:
            # lsof does not see files arriving over SMB, but those were changed just now.
            if not 0 <= time.time() - os.stat(q['root'] + rel).st_mtime < 30:
                quiet.append(rel)
        except OSError:
            pass
    for i in range(0, len(quiet), 200):
        look(quiet[i:i + 200])
print(json.dumps(result))
""", paths, timeout=120)


def tasklist():
    """Windows' list of running Resolve programs, as bytes: its other words are in the system's language."""
    return subprocess.run(["tasklist", "/nh", "/fi", "imagename eq Resolve.exe"], stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=60)


def resolve_open():
    if WINDOWS:
        return b"resolve.exe" in tasklist().stdout.lower()
    return subprocess.run(["/usr/bin/pgrep", "-x", "Resolve"], stdout=subprocess.DEVNULL).returncode == 0


def require_closed():
    if WINDOWS:  # tasklist succeeds with and without a match, so both must be looked at
        found = tasklist()
        if found.returncode or not found.stdout.strip() or b"resolve.exe" in found.stdout.lower():
            raise ValueError("Save and quit Resolve on this computer first.")
        return
    if subprocess.run(["/usr/bin/pgrep", "-x", "Resolve"], stdout=subprocess.DEVNULL).returncode != 1:
        raise ValueError("Save and quit Resolve on the Mac first.")


def manage(action, folder, *confirmed):
    """confirmed: the file count and bytes the person agreed to clear."""
    if action != "--finish":
        return change(action, folder)
    try:  # never wait: an import holds this while it waits for our own lock
        only = lock("card-import.lock", 0)
    except BlockingIOError:
        raise ValueError("A card import is running. Nothing was cleared. Try Finish again when it is done.")
    with only:
        change(action, folder, *confirmed)


def change(action, folder, *confirmed):
    finish_regroup()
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
    def mine(rel):  # never a project registered inside this folder
        return fold(project(rel) or "") == fold(folder)

    files = [f for f in originals(folder) if mine(f[1])]
    # Files made on this Mac go too, once the PC has them, under the PC's spelling of their names.
    seen, own = uploads(), {}
    for rel, info in local_files(strict=True):
        if fold(rel).startswith(fold(folder) + "/") and mine(rel):
            last = seen.get(rel, {})
            ok = last.get("status") == "done" and [last["size"], last["mtime"]] == [info.st_size, info.st_mtime_ns]
            if action == "--finish" and not ok:
                why = "Open Projects to see why."
                raise ValueError(f"{rel} has not reached the PC yet. Nothing was cleared. {why}")
            own[Path(FARM, rel)] = rel, (info.st_size, info.st_mtime_ns)
            files.append((Path(FARM, rel), last.get("name", rel)))
    size = sum(p.stat().st_size for p, _ in files)
    if action == "--size":
        print(f"{len(files)} local files ({size / 1e9:.2f} GB)")
        return
    if action == "--size-json":
        print(json.dumps({"files": len(files), "bytes": size}))
        return
    if action != "--finish":
        raise ValueError("Unknown action")
    if confirmed and [int(n) for n in confirmed] != [len(files), size]:
        raise ValueError("This project changed since you checked it. Nothing was cleared. Try Finish again.")
    require_closed()
    # A Windows share name always looks mounted, so ask for the file that only a media folder has.
    if not (os.path.isfile(os.path.join(REMOTE, ".manifest.tsv")) if WINDOWS else os.path.ismount(REMOTE)):
        raise ValueError(f"Connect {os.path.basename(REMOTE.replace(os.sep, '/'))} first.")
    try:
        library = windows_library()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        library = None
    if not library:
        raise ValueError("Could not check which media folder the storage computer has. Nothing was cleared.")
    try:
        same_library(library)
    except Offline:
        raise ValueError(STRANGER)
    def version(path):
        info = path.lstat()
        return info.st_size, info.st_mtime_ns

    # Each file's size and time as it was hashed.
    seen = {path: own[path][1] if path in own else version(path) for path, _ in files}
    # Ask Windows last, so its answer is as fresh as possible when the copies go.
    local = {path: digest(path) for path, _ in files}
    hashes = windows_hashes([rel for _, rel in files])
    for path, rel in files:
        if local[path] != hashes.get(rel):
            raise ValueError(f"The copy on the storage computer differs for {rel}. Cleanup stopped.")
        if (Path(FARM) / rel).parent.resolve() != (Path(FARM) / rel).parent:
            raise ValueError("Unexpected link in the local folder. Cleanup stopped.")
    require_closed()
    for path, rel in files:
        if version(path) != seen[path]:
            raise ValueError(f"{rel} changed during the check. Nothing was cleared.")
    partials, cleared = [f for f in originals(folder, partial=True) if mine(f[1])], 0
    try:
        for path, rel in files:
            if version(path) != seen[path]:  # again, right before it goes
                raise ValueError(f"{rel} changed during the cleanup.")
            link = Path(FARM) / rel
            if path not in own and link.is_symlink() and same_target(link, path):
                set_link(rel, os.path.join(REMOTE, rel))
            remove_original(path)
            cleared += seen[path][0]
            if path in own:
                set_link(own[path][0], os.path.join(REMOTE, rel))
        for path, _ in partials:
            remove_original(path)
    except (OSError, ValueError) as e:
        settled_path().unlink(missing_ok=True)  # the next pass repairs the links
        raise ValueError(f"Cleanup stopped: {e} Cleared {cleared / 1e9:.2f} GB of local copies before that. "
                         "Nothing on the PC changed.")
    save_set(PINS, pins - {folder})
    log(f"finished {folder}, cleared {size} bytes of local originals")
    print(f"Finished. Cleared {size / 1e9:.2f} GB of local copies. Files and proxies on the storage computer are unchanged.")


def junction(path):
    """A Windows junction. Python before 3.12 takes it for a plain folder, yet it can lead anywhere."""
    if not WINDOWS:
        return False
    try:
        return os.lstat(path).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT
    except OSError:
        return False


def local_files(strict=False):
    """(relative path, stat) of media that lives in ResolveLocal itself: not links, caches or proxies."""
    folders = [FARM]
    while folders:
        folder = folders.pop()
        with skipping(folder, strict), os.scandir(folder) as items:
            for item in items:
                if item.name.startswith(".") or item.name.lower() in ("proxy", "proxymedia", "cacheclip"):
                    continue
                with skipping(item.path, strict):
                    if junction(item.path):
                        continue
                    if item.is_dir(follow_symlinks=False):
                        folders.append(item.path)
                    elif item.is_file(follow_symlinks=False) and item.name.lower().endswith(UPLOAD):
                        # Windows lists sizes and times that can be old.
                        info = os.lstat(item.path) if WINDOWS else item.stat(follow_symlinks=False)
                        if info.st_size:  # some programs create an empty file first
                            yield os.path.relpath(item.path, FARM).replace(os.sep, "/"), info


def fold(rel):
    return unicodedata.normalize("NFC", rel).casefold()


def owner(rel, info):
    """A proxy as multflow left it. Anything else at that path is someone else's."""
    return f"{fold(rel)}\t{info.st_size}\t{info.st_mtime_ns}"


def uploads(new=None):
    """What happened to each local file, by relative path. Saves new when given."""
    path = PINS.with_name("uploads.json")
    if new is not None:
        new = {rel: u for rel, u in new.items() if os.path.lexists(os.path.join(FARM, rel))}
        path.with_suffix(".new").write_text(json.dumps(new, indent=1))
        replace(path.with_suffix(".new"), path)
    return json.loads(path.read_text()) if path.exists() else {}


def gives_way():
    """waits(size, rel): whether an upload waits while the PC is busy. The app's card imports never do:
    each clip starts proxy work on the PC, so the next one would wait for it."""
    imports = {fold(rel) for rel in read_set(PINS.with_name("imports.txt"))}
    return lambda size, rel: size >= SMALL and fold(rel) not in imports


def being_written(path):
    if WINDOWS:  # only reading is shared, so this open fails while anyone has the file open for writing
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = ctypes.c_void_p
        name = ctypes.c_wchar_p("\\\\?\\" + os.path.abspath(path))
        handle = k.CreateFileW(name, 0x80000000, 1, None, 3, 0, None)
        if handle == ctypes.c_void_p(-1).value:
            return ctypes.get_last_error() == 32
        k.CloseHandle(ctypes.c_void_p(handle))
        return False
    out = subprocess.run(["/usr/sbin/lsof", "-w", "-F", "a", "--", path], capture_output=True, text=True).stdout
    return any(line in ("aw", "au") for line in out.splitlines())


def to_upload(entries, stamps, uploading=True):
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
        # Only counting skips lsof: one process per file is far too slow after a card import.
        if WINDOWS and 0 <= now - info.st_mtime < QUIET:  # there st_ctime is when the file was created
            continue
        if now - info.st_ctime >= QUIET and not (uploading and being_written(os.path.join(FARM, rel))):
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
        if WINDOWS:  # Resolve may write the local folder with other slashes or another case
            for row in rows.values():
                if False in row:
                    row[False] = os.path.normcase(os.path.normpath(row[False]))
        for folder, target in MAPPINGS.items():
            local = os.path.normcase(os.path.normpath(folder)) if WINDOWS else folder
            if {False: local, True: target} not in rows.values():
                problems.append(f"Resolve on {HERE} lost its folder mapping {folder} to {target} ({name}). "
                                "Clips may show as offline.")
    return problems


def warnings():
    text = {"conflict": "The PC already has a different file with this name. Rename yours to upload it:",
            "refused": "This file cannot go to the PC:", "failed": "Not uploaded yet, will retry:"}
    found = [f"{text[u['status']]} {rel}" + (f" ({u['why']})" if u.get("why") else "")
             for rel, u in sorted(uploads().items())
             if u["status"] in text and u.get("tries", 3) >= 3 and os.path.lexists(os.path.join(FARM, rel))]
    other = PINS.with_name("othershare.txt")
    return ([STRANGER] * PINS.with_name("stranger.txt").exists() + ([other.read_text()] if other.exists() else [])
            + mapping_problems() + found
            + [f"Windows cannot store this name, so it is not here: {rel}" for rel in sorted(UNHELD)])


def notify(text):
    # Never worth failing or delaying a sync for.
    if WINDOWS:  # the app, when it is installed beside this script; without it the log and --status have it
        app = Path(__file__).with_name("multflow.exe")
        if app.is_file():
            with contextlib.suppress(OSError, subprocess.SubprocessError):
                subprocess.Popen([str(app), "--note", text], stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # not waited for
        return
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        # The app shows it, so it carries multflow's name and icon instead of Script Editor's.
        subprocess.run(["/usr/bin/open", "-gjn", "--env", "MULTFLOW_NOTE=" + text,
                        str(Path.home() / "Applications/multflow.app")], capture_output=True, timeout=10)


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
        if not first and PREF["notify_ready"]:
            count = len(batch)
            notify(f"{os.path.basename(folder)}: {count} new clip{'s are' if count > 1 else ' is'} ready to edit.")
    if first:
        save_set(path, known)
    return again


def real(rel):
    """Whether rel is a file really in ResolveLocal. Never follows a link, so never touches the share."""
    path, mode = FARM, 0
    for part in rel.split("/"):
        path = os.path.join(path, part)
        try:
            mode = os.lstat(path).st_mode
        except OSError:
            return False
        if stat.S_ISLNK(mode) or junction(path):
            return False
    return stat.S_ISREG(mode)


def count(folders, entries, stamps):
    """{folder: its clips, ready proxies, full-size files and those on this Mac}, in one walk of the list."""
    found = {f: {"clips": 0, "ready": 0, "files": 0, "local_files": 0, "local_bytes": 0, "left_bytes": 0}
             for f in folders}
    proxies = set()  # C1.MP4 and C1.MOV share one proxy name: only one of them has it
    for folder, _, proxy, ready in clips(entries):
        if folder in found:
            found[folder]["clips"] += 1
            found[folder]["ready"] += ready and proxy not in proxies
            proxies.add(proxy)
    for rel in stamps:
        if is_proxy(rel) or rel.endswith(".part"):
            continue
        parts = rel.split("/")
        inside = [c for c in (found.get("/".join(parts[:i])) for i in range(1, len(parts))) if c]
        if not inside:
            continue
        here = any(there and os.path.getsize(p) == entries[rel] for p, there in
                   ((CACHE / stamps[rel] / rel, os.path.isfile(CACHE / stamps[rel] / rel)),
                    (os.path.join(FARM, rel), real(rel))))
        for c in inside:
            c["files"] += 1
            c["local_files"] += here
            c["local_bytes" if here else "left_bytes"] += entries[rel]
    return found


def survey():
    """What --status says and --status-json sends: (connected, mounted, entries, stamps, problems, waiting)."""
    connected, mounted = bool(reachable()), bool(server())  # ismount can hang on a dead share
    entries, stamps = parse(MANIFEST.read_bytes()) if MANIFEST.exists() else ({}, {})
    stuck = [line.split("\t")[2] for line in sorted(read_set(PINS.with_name("failed.txt")))]
    problems = warnings() + [f"Could not copy yet, will retry: {rel}" for rel in stuck if rel in entries]
    if len(problems) > 10:
        problems[10:] = [f"And {len(problems) - 10} more, listed in {LOG}."]
    try:
        waiting = len(to_upload(entries, stamps, uploading=False))
    except OSError:
        waiting = 0
    return connected, mounted, entries, stamps, problems, waiting


def status():
    connected, mounted, entries, stamps, problems, waiting = survey()
    lines = ["The PC is connected." if connected else
             f"The PC cannot be reached. Clips already on {HERE} still work, and multflow carries on when it is back."]
    if not mounted:
        lines.append(f"{os.path.basename(REMOTE.replace(os.sep, '/'))} is not connected.")
    folders = sorted(read_set(PINS)) + [k.rstrip("/") for k in KEEP]
    counts = count(folders, entries, stamps)
    for folder in folders:
        c = counts[folder]
        if not c["files"]:
            continue
        text = f"{os.path.basename(folder)}: "
        if c["clips"]:
            text += f"{c['ready']} of {c['clips']} clips ready to edit. "
        text += f"{c['local_files']} of {c['files']} full-size files on {HERE}"
        lines.append(text + (f", about {c['left_bytes'] / 1e9:.1f} GB to go." if c["local_files"] < c["files"] else "."))
    if waiting:
        lines.append(f"{waiting} new file{'s' if waiting > 1 else ''} on {HERE} still to upload.")
    return "\n\n".join(lines + problems)


def overview():
    """The app's Overview: every known project, then the folders always kept here."""
    connected, mounted, entries, stamps, problems, waiting = survey()
    known, pins = sorted(read_set(PINS.with_name("projects.txt"))), read_set(PINS)
    keep = [k.rstrip("/") for k in KEEP]
    counts = count(known + keep, entries, stamps)
    projects = [{"path": p, "name": p.rsplit("/", 1)[-1], "group": " / ".join(p.split("/")[2:-1]),
                 "active": p in pins, **counts[p], "left_bytes": counts[p]["left_bytes"] if p in pins else 0}
                for p in known]
    kept = [{"name": k, **{f: counts[k][f] for f in ("files", "local_files", "local_bytes")}} for k in keep]
    return {"connected": connected, "mounted": mounted, "projects": projects, "keep": kept,
            "problems": problems, "waiting": waiting}


def same_target(link, target):
    r"""Whether link points at target. Windows answers with a \\?\ prefix, and its names have no case."""
    found = os.readlink(link)
    if not WINDOWS:
        return found == str(target)

    def plain(path):
        path = str(path)
        if path.startswith("\\\\?\\UNC\\"):
            path = "\\\\" + path[8:]
        elif path.startswith("\\\\?\\"):
            path = path[4:]
        return os.path.normcase(os.path.normpath(path))

    return plain(found) == plain(target)


def set_link(node, target, folder=False):
    p = os.path.join(FARM, node)
    # Windows has two kinds of link and must be told which, also while the share is away.
    folder, was_folder = WINDOWS and folder, False
    if os.path.islink(p):
        was_folder = WINDOWS and bool(os.lstat(p).st_file_attributes & stat.FILE_ATTRIBUTE_DIRECTORY)
        if same_target(p, target) and folder == was_folder:
            return
    elif os.path.exists(p):
        return  # Leave files Resolve created alone.
    with tempfile.TemporaryDirectory(dir=os.path.dirname(p)) as staging:
        tmp = os.path.join(staging, "link")
        if WINDOWS:
            os.symlink(os.path.normpath(target), tmp, target_is_directory=folder)
            # A folder link cannot replace or be replaced. Made first, so a refusal keeps the old one.
            if (folder or was_folder) and os.path.islink(p):
                os.unlink(p)
        else:
            os.symlink(target, tmp)
        os.replace(tmp, p)


@contextlib.contextmanager
def skipping(what, strict=False):
    """On Windows one path that is too long or in use must not end the whole pass."""
    try:
        yield
    except OSError as e:
        if strict or not WINDOWS or getattr(e, "winerror", None) == 1314:  # no right to make links: that is every path
            raise
        log(f"skipped {what}: {e}")


def settled_path():
    return PINS.with_name("settled.txt")


def state(manifest):
    settings = repr((LEVELS, MAPPINGS, KEEP, RESERVE, sorted(PROJECTS), sorted(CONFIRMED))).encode()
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
    UNHELD.clear()
    for line in lines:
        if not line:
            continue  # all an empty library's list holds
        rel, size, *stamp = line.split("\t")
        if not rel or any(part in ("", ".", "..") for part in rel.split("/")):
            raise ValueError("invalid manifest path")
        if rel.startswith(SKIP) or os.path.basename(rel).startswith((".DS_Store", "._")):
            continue
        # Only a Mac storage computer can hold these. "C:/x" would even leave ResolveLocal.
        if WINDOWS and any(re.search(r'[<>:"|?*\\\x00-\x1f]', n) or n[-1] in ". "
                           or re.match(r"(con|prn|aux|nul|com[0-9\u00b9\u00b2\u00b3]|lpt[0-9\u00b9\u00b2\u00b3])\s*(\.|$)",
                                       n, re.I) for n in rel.split("/")):
            UNHELD.add(rel)
            continue
        entries[rel] = int(size)
        if stamp:
            stamps[rel] = str(int(stamp[0]))
    return entries, stamps


def sync(feed):
    """One pass over MANIFEST. True while originals wait for time, a pause or their second check."""
    deadline = time.monotonic() + PASS
    finish_regroup()
    manifest = MANIFEST.read_bytes()
    entries, stamps = parse(manifest)
    owned_path = PINS.with_name("proxies.txt")  # proxies multflow put here: path, size, time
    filtered = WINDOWS and not entries and bool(UNHELD)
    if not entries and not filtered and (read_set(PINS.with_name("projects.txt")) or read_set(owned_path)):
        raise ValueError("empty manifest")
    pins = tuple(x.rstrip("/") + "/" for x in discover(entries) if x) + KEEP
    pinned = {rel: CACHE / stamp / rel for rel, stamp in stamps.items()
              if rel.startswith(pins) and not is_proxy(rel) and not rel.endswith(".part")}

    # Keep previously expanded directories usable when unpinning or when the
    # last proxy disappears. Never descend into symlinks or Resolve's caches.
    existing, junctions = set(), set()
    for rel in entries:
        parts = rel.split("/")[:-1]
        for i in range(1, len(parts) + 1):
            node = "/".join(parts[:i])
            if node in existing:
                continue
            path = os.path.join(FARM, node)
            if junction(path):
                junctions.add(node + "/")
                break
            if os.path.islink(path) or not os.path.isdir(path):
                break
            existing.add(node)
    if junctions:  # the person's own junction: nothing is written through it
        entries = {r: n for r, n in entries.items() if not r.startswith(tuple(junctions))}
    if WINDOWS:
        for node in ("projects", "projects/video"):
            if junction(os.path.join(FARM, node)):
                junctions.add(node + "/")
                break
            existing.add(node)  # copies made in Explorer go there, so never a link
    real_dirs, links = plan(entries, pinned, existing)

    blocked = tuple(fold(d) for d in junctions)
    for d in sorted(real_dirs, key=fold if WINDOWS else None):
        if blocked and (fold(d) + "/").startswith(blocked):
            continue
        p = os.path.join(FARM, d)
        with skipping(d):
            if os.path.islink(p):
                os.unlink(p)
            os.makedirs(p, exist_ok=True)
            continue
        blocked += (fold(d) + "/",)  # a folder link may still lead into the share
    if blocked:
        entries = {r: n for r, n in entries.items() if not fold(r).startswith(blocked)}
        links = {r for r in links if not (fold(r) + "/").startswith(blocked)}
    missing = []
    for node in links:
        target = os.path.join(REMOTE, node)
        own = os.path.join(FARM, node)
        with skipping(node):
            # The link test first: isfile() on a link would ask the storage computer.
            if not os.path.islink(own) and os.path.isfile(own):
                continue  # made on this Mac; the upload step compares it with the PC
            if node in pinned:
                local = pinned[node]
                if WINDOWS:
                    # Direct downloads must avoid the same links as the cache walk.
                    parent = CACHE
                    for name in local.relative_to(CACHE).parts:
                        if parent.is_symlink() or junction(parent):
                            raise OSError("Unexpected cache link")
                        parent /= name
                    if local.is_symlink() or local.with_name(local.name + ".part").is_symlink():
                        raise OSError("Unexpected cache link")
                if local.is_file() and local.stat().st_size == entries[node]:
                    if WINDOWS and not local.stat().st_file_attributes & stat.FILE_ATTRIBUTE_READONLY:
                        local.chmod(stat.S_IREAD)  # copies from earlier versions
                    target = local
                else:
                    missing.append(node)
            set_link(node, target, node not in entries)
    if not WINDOWS and not any(os.path.islink(os.path.join(FARM, d)) for d in ("projects", "projects/video")):
        os.makedirs(os.path.join(FARM, "projects/video"), exist_ok=True)

    # Only a file recorded here may be replaced or deleted under Proxy.
    if not owned_path.exists():
        save_set(owned_path, {owner(r, os.lstat(os.path.join(FARM, r))) for r in entries
                              if is_proxy(r) and real(r) and os.path.getsize(os.path.join(FARM, r)) == entries[r]})
    owned, owned_lock = read_set(owned_path), threading.Lock()

    def ours(rel):
        p = os.path.join(FARM, rel)
        return not os.path.lexists(p) or owner(rel, os.lstat(p)) in owned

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
            line = owner(rel, os.lstat(tmp))
            with owned_lock:
                if not ours(rel):
                    return False
                # Recorded before it appears, so a stop in between leaves no unknown file.
                with open(owned_path, "a") as record:
                    record.write(line + "\n")
                owned.add(line)
                replace(tmp, p)
            return True
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def copy_original(rel):
        """True when in place, False when paused. An error leaves only a partial that may be resumed."""
        p, size = pinned[rel], entries[rel]
        part = p.with_name(p.name + ".part")
        if part.exists() and part.stat().st_size > size:
            remove_original(part)
        elif WINDOWS and part.exists() and part.stat().st_size < size:
            part.chmod(stat.S_IWRITE)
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
            remove_original(part)
            raise OSError("size differs from manifest")
        if resumed and windows_hashes([rel])[rel] != digest(part):
            remove_original(part)
            raise OSError("resumed copy differs from the storage computer, starting again")
        os.chmod(part, 0o444)
        with replacing(p):
            replace(part, p)
        return True

    # Overlap SSH handshakes and transfers without flooding the PC.
    copied, busy = 0, False
    todo = sorted((r for r in entries if is_proxy(r) and not in_place(r) and ours(r)), key=newest)
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {pool.submit(copy_proxy, r): r for r in todo if not resting(r)}
        try:
            waiting = set(jobs)
            while waiting:
                done, waiting = wait(waiting, timeout=0.5, return_when=FIRST_COMPLETED)
                for job in done:
                    try:
                        copied += job.result()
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

    waits = gives_way()
    held = False  # one large upload that waits must not block a card import behind it
    for size, rel in to_upload(entries, stamps):
        if feed.paused and waits(size, rel):
            held = True
            continue
        halt = lambda: stop() or feed.paused and waits(size, rel)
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
    busy = busy or held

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
        if not filtered and str(path) not in current:
            with skipping(path):
                remove_original(path)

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
        with skipping(rel):
            set_link(rel, pinned[rel])
        warmed += 1
    if warmed:
        log(f"cached {warmed} originals, {len(missing) - warmed + len(unsettled)} remaining")

    # os.walk checks whether each symlink points to a directory, causing SMB
    # round trips for originals. Inspect only the local side of each link.
    # A folder made here may be spelled in another case or accent form than on the PC.
    keep_links, keep_files = {fold(r) for r in links}, {fold(r) for r in entries}
    removed, present = 0, set()  # present: our proxies that are still here
    folders = [] if filtered else [FARM]
    while folders:
        folder = folders.pop()
        with skipping(folder), os.scandir(folder) as items:
            for item in items:
                if item.name in ("CacheClip", ".gallery"):
                    continue  # Resolve's own
                if junction(item.path):
                    continue  # never enter or delete one
                rel = os.path.relpath(item.path, FARM).replace(os.sep, "/")
                if blocked and (fold(rel) + "/").startswith(blocked):
                    continue
                if item.is_symlink():
                    if fold(rel) in keep_links or is_proxy(rel):  # multflow makes no links under Proxy
                        continue
                elif item.is_dir(follow_symlinks=False):
                    folders.append(item.path)
                    continue
                elif not item.is_file(follow_symlinks=False) or not is_proxy(rel) or rel.endswith(".part"):
                    continue
                else:
                    line = owner(rel, os.lstat(item.path) if WINDOWS else item.stat(follow_symlinks=False))
                    if line not in owned:
                        continue
                    if fold(rel) in keep_files:
                        present.add(line)
                        continue
                try:
                    os.unlink(item.path)
                    removed += 1
                except OSError as e:
                    if not WINDOWS:
                        raise
                    if not item.is_symlink():
                        present.add(line)  # open in Resolve: still ours, so try again next pass
                    log(f"could not remove yet {rel}: {e}")
            continue
        present |= owned  # a skipped folder may still contain our proxies
    if not filtered and present != read_set(owned_path):  # drops the lines of files that are gone or replaced
        save_set(owned_path, present)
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
            notify(fresh[0] if len(fresh) == 1 else f"{len(fresh)} things need attention. Open multflow and choose Projects.")
        if current_warnings != read_set(told):
            save_set(told, current_warnings)
    save_set(settled_path(), {f"{state(manifest)} {min(again)}"})
    return busy or bool(unsettled)


def lock(name, seconds):
    f = open(os.path.join(os.path.dirname(LOG), name), "a" if WINDOWS else "w")  # "w" would cut a file another holds locked
    end = time.monotonic() + seconds
    while True:
        try:
            if WINDOWS:
                f.seek(0)
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                except OSError:
                    raise BlockingIOError from None
            else:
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
            settings = READ_AT or (CONFIG.stat().st_mtime_ns if CONFIG.exists() else 0)
            while settings == (CONFIG.stat().st_mtime_ns if CONFIG.exists() else 0):
                local = False
                if time.monotonic() >= scan:
                    if not server():
                        break
                    scan = time.monotonic() + QUIET
                    waits = gives_way()
                    local = MANIFEST.exists() and any(not (feed.paused and waits(size, rel)) for size, rel in
                                                      to_upload(*parse(MANIFEST.read_bytes())))
                if local or needed():
                    with lock("resolve-proxy-sync.lock", float("inf")):
                        # An import registers its project under this lock, before copying: never pass without it.
                        if settings != (CONFIG.stat().st_mtime_ns if CONFIG.exists() else 0):
                            break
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
    if WINDOWS:
        APP.mkdir(parents=True, exist_ok=True)  # the log and the locks live there
        if sys.stdout is None or sys.stderr is None:  # pythonw has neither: a crash must still leave a trace
            sys.stdout = sys.stderr = open(LOG, "a", encoding="utf-8", errors="replace", buffering=1)
        if not sys.flags.utf8_mode:  # state files would be written in the old Windows code page
            sys.exit("Start multflow with python -X utf8, as multflow.cmd does. Nothing was changed.")
    selftest()
    if sys.argv[1:] == ["--selftest"]:
        print("ok"); sys.exit()
    # A new Mac, before the Connection page: the background sync stays quiet.
    if not CONFIG.exists() and sys.argv[1:] in ([], ["--active"], ["--inactive"]):
        sys.exit()
    configure()
    if sys.argv[1:] in (["--active"], ["--inactive"]):
        known = read_set(PINS.with_name("projects.txt"))
        pins = read_set(PINS)
        print("\n".join(sorted(known & pins if sys.argv[1] == "--active" else known - pins)))
        sys.exit()
    if sys.argv[1:] == ["--status"]:
        print(status())
        sys.exit()
    if sys.argv[1:] == ["--status-json"]:
        print(json.dumps(overview()))
        sys.exit()
    if os.path.islink(FARM) or junction(FARM):
        sys.exit("ResolveLocal is a link, not a folder. Nothing was changed.")
    os.makedirs(FARM, exist_ok=True)
    if len(sys.argv) == 1:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit())  # launchd stopping us: still end transfers cleanly
        run()
        sys.exit()
    try:
        held = lock("resolve-proxy-sync.lock", 180)
    except BlockingIOError:
        sys.exit("multflow has been copying for 3 minutes without a break. Nothing was changed. Try again shortly.")
    with held:
        extra = sys.argv[3:]
        if len(sys.argv) == 3 or (len(extra) == 2 and sys.argv[1] == "--finish" and all(n.isdecimal() for n in extra)):
            try:
                manage(*sys.argv[1:])
            except (OSError, ValueError, subprocess.SubprocessError) as e:
                cache = "local" if WINDOWS else "Mac"
                sys.exit(str(e) if isinstance(e, ValueError) else
                         f"Could not complete the operation. Check the PC and your {cache} cache.")
        else:
            sys.exit("Invalid arguments")
