#!/usr/bin/python3 -I
"""multflow on a storage Mac: makes 1080p proxies and keeps the file list the laptop reads.

The same job as pc/proxyjob.ps1 and pc/ingest.ps1, as one long-lived process (LaunchAgent local.multflow.proxyjob).
--folder PATH also proxies every video under PATH once (projects with no timeline backup yet).
"""
import argparse, contextlib, fcntl, json, os, re, stat, subprocess, sys, tempfile, time, unicodedata
from pathlib import Path

HERE = Path.home() / "Library/Application Support/multflow-storage"
CONFIG = HERE / "config.json"
STATE = HERE / "state"
LOG = Path.home() / "Library/Logs/multflow-proxyjob.log"
PASS_SECONDS = 7    # between scans; a clip is ready when two scans match and nothing is writing to it
QUIET = 30          # lsof does not see files arriving over SMB, so a fresh write time also means busy
REFRESH = 60        # the file list is looked at again this often, proxies or not
BEAT = 30           # .activity is rewritten after this long, so it is never a minute old
LOCK_WAIT = 120
VIDEO = (".mp4", ".mov", ".mxf", ".m4v", ".mts", ".avi")
MAGIC = b"\x28\xb5\x2f\xfd"   # zstd
clock, sleep = time.time, time.sleep


def read_config():
    try:
        if not CONFIG.exists():
            raise ValueError("the file is missing; copy config.example.json and fill it in")
        c = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
        if not isinstance(c, dict):
            raise ValueError("it must hold one { } object")
        root = c.get("mediaRoot")
        if not isinstance(root, str) or not root.startswith("/") or len(Path(os.path.normpath(root)).parts) < 3:
            raise ValueError("mediaRoot must be a full path like /Volumes/Media/multflow")
        share = c.get("share") or "ResolveMedia"
        if not isinstance(share, str) or "/" in share:
            raise ValueError("share must be the name of the SMB share")
        folders = c.get("backupFolders") or []
        if not isinstance(folders, list) or not all(isinstance(f, str) and (not f or f.startswith("/")) for f in folders):
            raise ValueError("every entry of backupFolders must be a full path")
        tools, folder = {}, c.get("toolsFolder")
        if folder and not (isinstance(folder, str) and folder.startswith("/")):
            raise ValueError("toolsFolder must be a full path")
        for name in ("ffmpeg", "ffprobe", "zstd"):
            places = [folder] if folder else ["/opt/homebrew/bin", "/usr/local/bin"]
            tools[name] = next((p for p in (os.path.join(d, name) for d in places) if os.access(p, os.X_OK)), None)
            if not tools[name]:
                raise ValueError(f"{name} not found; install it or set toolsFolder")
    except (OSError, ValueError) as e:
        sys.exit(f"multflow stopped, nothing was changed. {CONFIG}: {e}")
    return {"root": os.path.normpath(root), "share": share, "backups": [f for f in folders if f], "tools": tools}


def bad_name(name):
    """The laptop splits the list on lines and tabs, and reads it as UTF-8."""
    return any(unicodedata.category(ch) in ("Cc", "Cs", "Zl", "Zp") for ch in name)


def signature(s):
    return f"{s.st_size}:{s.st_mtime_ns}"


def proxy_of(path):
    folder, name = os.path.split(path)
    return os.path.join(folder, "Proxy", os.path.splitext(name)[0] + ".mov")


def same_name(path):
    """Another video in the folder has this base name, so both would use one proxy file."""
    folder, name = os.path.split(path)
    stem = lambda n: unicodedata.normalize("NFC", os.path.splitext(n)[0]).casefold()
    return sum(n.lower().endswith(VIDEO) and not n.startswith(".") and stem(n) == stem(name)
               for n in os.listdir(folder)) > 1


def fresh(s):
    return 0 <= clock() - s.st_mtime < QUIET


def open_for_writing(path):
    out = subprocess.run(["/usr/sbin/lsof", "-w", "-F", "a", "--", path],
                         capture_output=True, text=True, timeout=30).stdout
    return any(line in ("aw", "au") for line in out.splitlines())


def lines(path):
    try:
        return [line for line in path.read_text(encoding="utf-8").split("\n") if line]
    except FileNotFoundError:
        return []


def replace(path, data):
    """Write through a .part beside the file, only when the content changes: its time tells the laptop there is news."""
    path = Path(path)
    try:
        if path.read_bytes() == data:
            return False
    except FileNotFoundError:
        pass
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    os.replace(part, path)
    return True


class Job:
    def __init__(self, config, dry=False):
        self.root, self.share, self.backups, self.tools = (config[k] for k in ("root", "share", "backups", "tools"))
        self.video = os.path.join(self.root, "projects/video")
        self.dry = dry
        self.last = {}      # clip -> signature at the previous scan
        self.files = None   # the video folder at the previous scan
        self.pending = {}   # timeline backup -> its clips, until none of them waits or has tries left
        self.said = set()   # logged once
        self.publish_error = None
        self.published = float("-inf")
        self.dirty = True
        self.activity = "idle"

    def log(self, message):
        line = f"{time.strftime('%m-%d %H:%M:%S')} {message}"
        if self.dry:
            return print(line)
        with open(LOG, "a", encoding="utf-8", errors="backslashreplace") as f:
            f.write(line + "\n")

    def once(self, message):
        if message not in self.said:
            self.said.add(message)
            self.log(message)

    # The media folder ---------------------------------------------------------------------------------------------

    def root_id(self):
        parts = self.root.split("/")
        if parts[1] == "Volumes" and not os.path.ismount("/".join(parts[:3])):
            raise OSError(f"disk not connected: {'/'.join(parts[:3])}")  # a leftover folder looks like an empty library
        s = os.stat(self.root)
        if not stat.S_ISDIR(s.st_mode):
            raise OSError(f"not a folder: {self.root}")
        return s.st_dev, s.st_ino

    def check_root(self):
        """An unplugged disk makes files look deleted: ask again before anything is written from a listing."""
        if self.root_id() != self.ident:
            raise OSError(f"the media folder changed during the pass: {self.root}")

    def walk(self, top):
        """(path, stat) of every file worth listing. Raises instead of returning a partial list."""
        def fail(error):
            raise error
        for folder, dirs, names in os.walk(top, onerror=fail):
            keep = []
            for name in dirs:
                if not name.startswith(".") and name.casefold() != "cacheclip" and self.listable(folder, name):
                    keep.append(name)
            dirs[:] = keep
            for name in names:
                if name.startswith(".") or not self.listable(folder, name):
                    continue
                path = os.path.join(folder, name)
                try:
                    s = os.lstat(path)
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(s.st_mode):
                    yield path, s

    def listable(self, folder, name):
        if not bad_name(name):
            return True
        if name != "Icon\r":   # Finder makes these
            self.once(f"left out, its name cannot go in the list: {ascii(os.path.join(folder, name))}")
        return False

    def publish(self):
        try:
            rows = sorted(f"{os.path.relpath(path, self.root)}\t{s.st_size}\t{s.st_mtime_ns // 100 + 621355968000000000}"
                          for path, s in self.walk(self.root) if not path.lower().endswith(".part"))
            self.check_root()
            replace(os.path.join(self.root, ".manifest.tsv"), ("\r\n".join(rows) + "\r\n").encode("utf-8"))
            self.dirty, self.publish_error = False, None
        except OSError as e:
            if str(e) != self.publish_error:
                self.log(f"file list not published, trying again: {e}")
            self.publish_error = str(e)
        self.published = clock()

    def publish_due(self):
        return self.dirty or clock() - self.published >= REFRESH

    def set_activity(self, text):
        """One line for the laptop: copying or idle, then the proxies still to make."""
        if self.dry:
            return
        try:
            self.root_id()
            path = Path(self.root, ".activity")
            if not replace(path, text.encode()) and clock() - path.stat().st_mtime >= BEAT:
                os.utime(path)
        except OSError:
            pass   # the next pass writes it again

    # What needs a proxy -------------------------------------------------------------------------------------------

    def paths_in(self, text):
        prefixes = "|".join((re.escape(self.root) + "/", "/Volumes/" + re.escape(self.share) + "/",
                             r"/Users/[^/\x00-\x1f]+/ResolveLocal/"))
        # a Windows editing computer: C:\Users\<name>\ResolveLocal\ or \\<server>\<share>\
        name = r'[^\\/\x00-\x1f"<>|*?]+'
        windows = (rf"[A-Z]:[\\/]Users[\\/]{name}[\\/]ResolveLocal[\\/]|"
                   rf"\\\\{name}[\\/]{re.escape(self.share)}[\\/]")
        found = re.finditer(rf'(?i)(?:(?P<windows>{windows})|{prefixes})'
                            r'(?P<rest>[^\x00-\x1f"<>|*?]{1,400}?\.(?:mp4|mov|mxf|m4v|mts|avi))', text)
        inside = os.path.realpath(self.root) + os.sep
        for m in found:
            rest = m["rest"]
            if m["windows"]:   # only then: a Mac file name may hold a backslash
                rest = rest.replace("\\", "/")
            path = os.path.normpath(os.path.join(self.root, rest.lstrip("/")))
            parts = os.path.relpath(path, self.root).split(os.sep)
            if (os.path.realpath(path).startswith(inside) and not os.path.islink(path)
                    and not any(p.casefold() == "proxy" or bad_name(p) for p in parts)):
                yield path

    def find_backups(self):
        """Read the newest backup of each timeline folder, if it was touched in the last 30 days."""
        def entries(folder, want_dirs):
            try:
                with os.scandir(folder) as found:
                    return [e for e in found if not e.name.startswith(".")
                            and (e.is_dir() if want_dirs else e.is_file())]
            except FileNotFoundError:
                return []
            except OSError as e:
                self.once(f"backup folder not readable: {e}")
                return []

        for root in self.backups:
            for timeline in (t for p in entries(root, True) for t in entries(p.path, True)):
                try:
                    newest = max(entries(timeline.path, False), key=lambda e: e.stat().st_mtime, default=None)
                    if not newest or newest.stat().st_mtime < clock() - 30 * 86400:
                        continue
                    key = f"{newest.path}|{newest.stat().st_mtime_ns}"
                    if key in self.seen or key in self.pending or bad_name(key):
                        continue
                    data = Path(newest.path).read_bytes()
                except OSError:   # still being written: next pass
                    continue
                at = data.find(MAGIC, 0, 64)
                if at < 0:
                    self.once(f"skip (not zstd): {newest.path}")
                    continue
                done = subprocess.run([self.tools["zstd"], "-d", "-q", "-c"], input=data[at:], capture_output=True)
                if done.returncode:
                    self.once(f"zstd failed: {newest.path}")
                    continue
                text = done.stdout.decode("utf-8", "replace")
                self.pending[key] = list(dict.fromkeys(self.paths_in(text)))
                if self.dry:
                    print(f"backup {newest.name}: {len(self.pending[key])} clips")

    def scan_video(self):
        """One walk of the video folder: the new uploads, and whether a card copy is running."""
        index = STATE / "uploads.tsv"
        initial = not index.exists()
        previous = dict(line.split("\t", 1) for line in lines(index))
        rows, new, now = [], [], {}
        for path, s in self.walk(self.video):
            folders = os.path.relpath(path, self.video).split(os.sep)[:-1]
            if any(f.casefold() in ("proxy", "proxymedia") for f in folders):
                continue
            sig = now[path] = signature(s)
            if not path.lower().endswith(VIDEO):
                continue
            if initial or previous.get(path) == "done":   # the first scan only lists what is already there
                sig = "done"
            elif previous.get(path) == sig and s.st_size > 0:
                if os.path.exists(proxy_of(path)):
                    sig = "done"
                    if same_name(path):   # that proxy may belong to the other one: let the job report it
                        new.append(path)
                else:
                    new.append(path)
            rows.append(f"{path}\t{sig}")
        self.check_root()
        if self.dry:
            if initial:
                print(f"first scan: {len(rows)} videos are only listed, no proxies for them")
            return new
        if not replace(index, "".join(row + "\n" for row in sorted(rows)).encode("utf-8")):
            os.utime(index)   # keeps the scan time
        copying = STATE / "last-copy"   # its time is the last change
        if self.files is not None and any(self.files.get(path) != sig for path, sig in now.items()):
            copying.write_bytes(b"")
        self.files = now
        # a minute without a change is a finished or stalled copy
        self.activity = "copying" if copying.exists() and clock() - copying.stat().st_mtime < 60 else "idle"
        return new

    def set_clip(self, path, sig, tries):
        self.clips[path] = (sig, tries, clock())
        replace(STATE / "clips.tsv", "".join(
            f"{p}\t{s}\t{n}\t{at}\n" for p, (s, n, at) in self.clips.items()).encode("utf-8"))

    def needed(self, path, s):
        known = self.clips.get(path)
        if same_name(path):
            if not self.dry and (not known or known[0] != "same-name"):
                self.set_clip(path, "same-name", 0)
                self.log(f"no proxy, another video in the folder has the same name: {path}")
            return False
        out = proxy_of(path)
        if not known:
            return not (os.path.exists(out) and os.stat(out).st_mtime >= s.st_mtime)
        sig, tries, at = known
        if sig != signature(s):
            return True
        if tries == 0:
            return not os.path.exists(out)
        # second try after a minute, third 15 minutes later, so a short disk problem does not use up all three
        return tries < 3 and clock() - at >= (60, 900)[tries - 1]

    def scan(self, folder=None):
        """The clips to encode now, newest first. self.waiting also holds those still being written."""
        self.find_backups()
        want = dict.fromkeys(p for clips in self.pending.values() for p in clips)
        for path in self.scan_video():
            want[path] = None
            with contextlib.suppress(OSError):
                self.last[path] = signature(os.stat(path))   # already matched on two scans
        # sources that changed after their proxy was made, or after the job gave up on them
        for path, (sig, _, _) in self.clips.items():
            with contextlib.suppress(OSError):
                if signature(os.stat(path)) != sig:
                    want[path] = None
        if folder:
            for path, _ in self.walk(folder):
                parts = os.path.relpath(path, folder).split(os.sep)[:-1]
                if path.lower().endswith(VIDEO) and not any(p.casefold() == "proxy" for p in parts):
                    want[path] = None
        self.waiting, todo = set(), []
        for path in want:
            try:
                s = os.stat(path)
            except OSError:
                if self.dry:
                    print(f"missing: {path}")
                continue
            if not self.needed(path, s):
                continue
            self.waiting.add(path)
            sig = signature(s)
            steady = self.dry or ((folder or self.last.get(path) == sig) and not fresh(s))
            self.last[path] = sig
            if steady and path not in self.held:
                todo.append((s.st_mtime_ns, path))
        return [path for _, path in sorted(todo, reverse=True)]

    # Encoding -----------------------------------------------------------------------------------------------------

    def probe(self, path, *show):
        out = subprocess.run([self.tools["ffprobe"], "-v", "error", *show, "-of", "default=nw=1:nk=1", path],
                             capture_output=True, text=True, errors="replace").stdout
        return out.splitlines()

    def duration(self, path):
        """Seconds of video, or of the whole file when the format does not store it per stream."""
        found = self.probe(path, "-select_streams", "v:0", "-show_entries", "stream=duration:format=duration")
        return next((float(v) for v in found if re.fullmatch(r"[\d.]+", v)), None)

    def ffmpeg(self, src, part, activity):
        """None when the proxy is good, else why not."""
        timecode = self.probe(src, "-show_entries", "format_tags=timecode:stream_tags=timecode")[:1]
        # full range kept for Sony yuvj420p sources; limited-range sources (DJI) stay limited
        full = self.probe(src, "-select_streams", "v:0", "-show_entries", "stream=color_range")[:1] == ["pc"]
        vf = "scale=1920:-2:in_range=pc:out_range=pc,format=yuv420p" if full else "scale=1920:-2,format=yuv420p"
        # short GOP (-g 12) so scrubbing is smooth
        command = [self.tools["ffmpeg"], "-hide_banner", "-loglevel", "error", "-progress", "pipe:1",
                   "-stats_period", "20", "-nostdin", "-y", "-hwaccel", "videotoolbox", "-i", src,
                   "-map", "0:v:0", "-map", "0:a?", "-vf", vf, "-c:v", "h264_videotoolbox", "-allow_sw", "1",
                   "-b:v", "8M", "-maxrate", "12M", "-g", "12", "-bf", "0", *(["-color_range", "pc"] if full else []),
                   "-c:a", "pcm_s16le", *(["-timecode", timecode[0]] if timecode else []), "-f", "mov", part]
        # stderr goes to a file: two pipes can block each other on a noisy clip
        with tempfile.TemporaryFile() as errors:
            with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors) as process:
                for _ in process.stdout:   # progress lines only serve to keep .activity fresh
                    self.set_activity(activity)
            errors.seek(0)
            why = " / ".join(errors.read(2000).decode("utf-8", "replace").splitlines()[:3])
        if process.returncode:
            return why or f"ffmpeg ended with {process.returncode}"
        source, made = self.duration(src), self.duration(part)
        if source is not None and abs(source - (made or 0)) > 1:
            return f"proxy is {made} s, source is {source} s. {why}"

    def encode(self, src, activity):
        try:
            sig = signature(os.stat(src))
        except OSError:
            return
        # asked here, not at every scan: one lsof per queued clip would take too long
        if sig != self.last.get(src) or open_for_writing(src):
            self.held.add(src)   # not again in this pass, or a rescan would pick it straight back
            return
        self.waiting.discard(src)
        out = proxy_of(src)
        part = out + ".part"
        why = None
        try:
            os.mkdir(os.path.dirname(out))   # never makedirs: that would recreate a missing disk's folders
        except FileExistsError:
            pass
        except OSError as e:   # a folder this user may not write to must not hold up the others
            self.check_root()
            why = str(e)
        if why is None:
            why = self.ffmpeg(src, part, activity)
        try:
            after = signature(os.stat(src))
        except OSError:
            after = None
        if after != sig:
            # the proxy may be made from an incomplete copy; the next scans pick the clip up again once it is steady
            with contextlib.suppress(OSError):
                os.remove(part)
            if after:
                self.set_clip(src, sig, 0)
                self.waiting.add(src)
            self.log(f"source changed while encoding, not used: {src}")
        elif why is None:
            os.replace(part, out)
            self.made += 1
            self.log(f"made {out}")
            self.set_clip(src, sig, 0)
            self.dirty = True
        else:
            with contextlib.suppress(OSError):
                os.remove(part)
            known = self.clips.get(src)
            tries = known[1] + 1 if known and known[0] == sig else 1
            self.set_clip(src, sig, tries)
            if tries == 1:
                self.log(f"FAILED {src} : {why}")
            if tries >= 3:
                self.log(f"gave up after 3 tries until the file changes: {src}")

    # One pass -----------------------------------------------------------------------------------------------------

    def run(self, folder=None):
        self.ident = self.root_id()
        self.clips = {p: (s, int(n), float(at)) for p, s, n, at in
                      (line.split("\t") for line in lines(STATE / "clips.tsv"))}
        self.seen = set(lines(STATE / "seen-backups.txt"))
        self.pending = {k: v for k, v in self.pending.items() if k not in self.seen}
        self.made, self.held = 0, set()
        # a manual run may have scanned a moment ago
        with contextlib.suppress(FileNotFoundError):
            wait = PASS_SECONDS - (clock() - (STATE / "uploads.tsv").stat().st_mtime)
            if not self.dry and 0 < wait <= PASS_SECONDS:
                sleep(wait)
        todo, scanned = self.scan(folder), clock()
        if self.dry:
            for path in todo:
                print(f"would make: {proxy_of(path)}")
            return
        while todo:
            activity = f"{self.activity} {len(todo)}"
            self.set_activity(activity)
            src = todo.pop(0)
            # at most every 3 s, unless the next encode is long enough to hold back a finished proxy
            big = os.path.exists(src) and os.path.getsize(src) > 200e6
            if self.publish_due() and (big or clock() - self.published >= 3):
                self.publish()
            self.encode(src, activity)
            if not folder and clock() - scanned >= PASS_SECONDS:   # new uploads jump the queue
                todo, scanned = self.scan(), clock()
        if self.publish_due():
            self.publish()
        self.set_activity(f"{self.activity} 0")
        # mark a backup seen only when none of its clips is waiting or has tries left
        done = [key for key, clips in self.pending.items() if not any(
            p in self.waiting or (self.clips.get(p, ("", 0))[1] in (1, 2) and os.path.exists(p)) for p in clips)]
        if done:
            self.check_root()
            with open(STATE / "seen-backups.txt", "a", encoding="utf-8") as f:
                f.writelines(key + "\n" for key in done)
            for key in done:
                del self.pending[key]
        if self.made:
            self.log(f"run done: {self.made} new proxies")


@contextlib.contextmanager
def locked(wait=0, create=True):
    """One run at a time. Yields False when another one holds the lock for longer than wait."""
    if create:
        STATE.mkdir(parents=True, exist_ok=True)
    elif not (STATE / "lock").exists():
        yield True
        return
    with open(STATE / "lock", "a" if create else "r") as f:
        end = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= end:
                    yield False
                    return
                time.sleep(0.5)
        yield True


def serve(job, passes=None):
    """A pass every few seconds, for ever. An error is logged once until it changes."""
    error = None
    while passes is None or passes > 0:
        try:
            with locked() as free:
                if free:
                    job.run()
                    error = None
        except Exception as e:  # a disk unplugged, a permission: the next pass may work
            if str(e) != error:
                job.log(f"pass failed: {e}")
            error = str(e)
            job.set_activity("idle 0")   # a broken job must not keep the laptop waiting
        passes = passes and passes - 1
        sleep(PASS_SECONDS)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Make proxies and the file list for the laptop.")
    parser.add_argument("--folder", help="also proxy every video under this folder, once")
    parser.add_argument("--dry-run", action="store_true", help="only print what would be done")
    parser.add_argument("--check", action="store_true", help="check the settings and tools")
    args = parser.parse_args(argv)
    job = Job(read_config(), args.dry_run)
    folder = args.folder and os.path.abspath(args.folder)
    try:
        if folder and (bad_name(folder) or not os.path.isdir(folder)):
            raise OSError(f"no such folder: {ascii(folder)}")
        if args.check:
            job.root_id()
            if not os.path.isdir(job.video):
                raise OSError(f"create this folder first: {job.video}")
            print("Settings are good.")
        elif folder or args.dry_run:
            with locked(LOCK_WAIT, create=not args.dry_run) as free:
                if not free:
                    raise OSError("the scheduled job is busy making proxies; try again later")
                try:
                    job.run(folder)
                except Exception:
                    job.set_activity("idle 0")
                    raise
            if not args.dry_run:
                print(f"{job.made} proxies made, {len(job.waiting)} files still being written. Log: {LOG}")
        else:
            serve(job)
    except OSError as e:
        sys.exit(f"multflow stopped: {e}")


if __name__ == "__main__":
    main()
