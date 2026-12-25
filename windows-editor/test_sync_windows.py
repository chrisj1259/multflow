"""The sync on a Windows editing computer. Run there: python -X utf8 -m unittest discover -s windows-editor

A temporary folder plays the storage computer: ssh runs its scripts here, and the admin share of the same
folder (\\\\localhost\\C$\\...) is the media share. Making links needs Developer Mode or an elevated prompt."""
import atexit
import base64
import contextlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parent.parent / "mac" / "resolve-proxy-sync.py"
TICKS = 621355968000000000
SHOOT = "projects/video/personal/Shoot 1"
CLIP, PROXY = SHOOT + "/Café [1] a.MP4", SHOOT + "/Proxy/Café [1] a.mov"
SONG = "audio/my song é.wav"

if os.name == "nt":
    if not sys.flags.utf8_mode:
        raise SystemExit("Run with python -X utf8")
    # %TEMP% can be a short 8.3 name, which would not compare equal to what links answer.
    SAFE = Path(tempfile.mkdtemp(prefix="multflow-test-")).resolve()
    atexit.register(shutil.rmtree, SAFE, True)
    # Python ignores HOME on Windows. Nothing below may reach this computer's real folders.
    ENV = {"USERPROFILE": str(SAFE / "home"), "LOCALAPPDATA": str(SAFE / "local"), "APPDATA": str(SAFE / "roaming")}
    os.environ.update(ENV)
    spec = importlib.util.spec_from_file_location("sync", SCRIPT)
    sync = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sync)
    for found in (sync.FARM, sync.CONFIG, sync.CACHE, sync.LOG, sync.PREFS):
        assert SAFE in Path(found).parents, f"{found} is outside the temporary folder"
    REQUIRE_CLOSED = sync.require_closed  # world() stands in for it


def ssh(opts, command):
    """The storage computer is this one: run its script here, without cmd in between."""
    script = re.fullmatch(r'python -I -c "import base64;exec\(base64\.b64decode\(\'(.*)\'\)\)"', command)
    if script:
        return [sys.executable, "-I", "-c", base64.b64decode(script[1]).decode()]
    return ["cmd", "/c", command]


def admin_share(path):
    return "\\\\localhost\\" + path.drive[0] + "$" + str(path)[len(path.drive):]


def is_folder_link(path):
    return os.path.islink(path) and bool(os.lstat(path).st_file_attributes & stat.FILE_ATTRIBUTE_DIRECTORY)


def plain(path):
    """A link target as written: without the \\\\?\\ that os.readlink puts in front. Not the product's own comparison."""
    path = str(path)
    path = "\\\\" + path[8:] if path.startswith("\\\\?\\UNC\\") else path.removeprefix("\\\\?\\")
    return os.path.normcase(os.path.normpath(path))


class World:
    def __init__(self, root):
        self.media, self.farm, self.app = root / "media", root / "ResolveLocal", root / "app"
        for folder in (self.media, self.farm, self.app):
            folder.mkdir()

    def put(self, rel, data, base=None):
        p = (base or self.media) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p

    def publish(self, extra=()):
        lines = [f"{p.relative_to(self.media).as_posix()}\t{p.stat().st_size}\t{p.stat().st_mtime_ns // 100 + TICKS}"
                 for p in sorted(self.media.rglob("*")) if p.is_file() and not p.name.startswith(".")]
        text = "".join(x + "\n" for x in [*lines, *extra]) or "\n"
        (self.media / ".manifest.tsv").write_text(text, encoding="utf-8", newline="\n")

    def sync(self, later=0, extra=()):
        """One pass, with the file list fetched the way a real run does it."""
        self.publish(extra)
        feed = sync.Feed()
        try:
            feed.ask(0)
            feed.take()
            now = time.time() + later
            with patch.object(sync.time, "time", return_value=now):
                return sync.sync(feed)
        finally:
            feed.close()

    def log(self):
        p = Path(sync.LOG)
        return p.read_text(encoding="utf-8") if p.exists() else ""


@contextlib.contextmanager
def world():
    with tempfile.TemporaryDirectory(dir=SAFE) as root:
        w = World(Path(root))
        with patch.multiple(sync, ssh=ssh, PC="x:" + w.media.as_posix() + "/", ADDRESS="localhost",
                            REMOTE=admin_share(w.media), FARM=str(w.farm), LOG=str(w.app / "resolve-proxy-sync.log"),
                            PINS=w.app / "pins.txt", CACHE=w.app / "originals", MANIFEST=w.app / "manifest.tsv",
                            CONFIG=w.app / "config.json", RESERVE=0, SETTLE=0, QUIET=-1, MAPPINGS={}, KEEP=(),
                            LEVELS={"clients": 2, "personal": 1}, PROJECTS=frozenset(), CONFIRMED=frozenset(),
                            lan=lambda: None, resolve_open=lambda: False, require_closed=lambda: None):
            yield w


@unittest.skipUnless(os.name == "nt", "Windows only")
class WindowsSyncTest(unittest.TestCase):
    def files(self, w):
        w.put(CLIP, b"original" * 1000)
        w.put(PROXY, b"proxy one")
        w.put(SONG, b"music" * 100)

    def linked(self, w, rel, target=None):
        link = w.farm / rel
        self.assertTrue(link.is_symlink(), rel)
        self.assertEqual(plain(os.readlink(link)), plain(target or os.path.join(sync.REMOTE, rel)))

    def snapshot(self, w):
        found, folders = {}, [w.farm]
        while folders:
            for item in os.scandir(folders.pop()):
                info = os.lstat(item.path)
                if item.is_dir(follow_symlinks=False):
                    folders.append(item.path)
                    found[item.path] = info.st_ino
                else:
                    found[item.path] = info.st_ino, info.st_mtime_ns, info.st_size
        return found

    def test_first_pass_then_nothing_changes(self):
        with world() as w:
            self.files(w)
            w.sync()
            self.assertEqual((w.farm / PROXY).read_bytes(), b"proxy one")
            self.assertFalse((w.farm / PROXY).is_symlink())
            self.linked(w, CLIP)
            self.assertEqual((w.farm / CLIP).read_bytes(), b"original" * 1000)
            self.assertFalse(is_folder_link(w.farm / CLIP))
            self.assertTrue(is_folder_link(w.farm / "audio"))
            self.assertEqual((w.farm / SONG).read_bytes(), b"music" * 100)
            before, log = self.snapshot(w), w.log()
            with patch.object(sync.os, "symlink", side_effect=AssertionError("made a link again")):
                w.sync()
            self.assertEqual(self.snapshot(w), before)
            self.assertEqual(w.log(), log)  # nothing copied, removed or skipped
            self.assertIn(PROXY.casefold(), (w.app / "proxies.txt").read_text(encoding="utf-8"))

    def test_empty_library(self):
        with world() as w:
            w.sync()
            for rel in ("projects", "projects/video"):
                self.assertTrue((w.farm / rel).is_dir())
                self.assertFalse((w.farm / rel).is_symlink())

    def test_projects_stay_real_without_proxies(self):
        with world() as w:
            w.put(CLIP, b"o")
            w.sync()
            self.assertFalse((w.farm / "projects").is_symlink())
            self.assertFalse((w.farm / "projects/video").is_symlink())
            self.assertTrue(is_folder_link(w.farm / "projects/video/personal"))

    def test_updated_and_held_proxy(self):
        with world() as w:
            self.files(w)
            w.sync()
            w.put(PROXY, b"proxy two, longer")
            w.sync()
            self.assertEqual((w.farm / PROXY).read_bytes(), b"proxy two, longer")
            w.put(PROXY, b"three")
            with open(w.farm / PROXY, "rb"):
                w.sync()  # Resolve has it open
                self.assertEqual((w.farm / PROXY).read_bytes(), b"proxy two, longer")
            w.sync(later=3600)
            self.assertEqual((w.farm / PROXY).read_bytes(), b"three")
            self.assertEqual([p.name for p in (w.farm / PROXY).parent.iterdir()], [Path(PROXY).name])
            (w.media / PROXY).unlink()
            with open(w.farm / PROXY, "rb"):
                w.sync()  # cannot be removed yet, and stays ours
                self.assertEqual((w.farm / PROXY).read_bytes(), b"three")
            self.assertIn(PROXY.casefold(), (w.app / "proxies.txt").read_text(encoding="utf-8"))
            w.sync()
            self.assertFalse((w.farm / PROXY).exists())

    def test_upload_and_upload_while_written(self):
        with world() as w:
            self.files(w)
            w.sync()
            new, busy = SHOOT + "/new clip ü [2].MP4", "projects/video/personal/Shoot 2/busy.MP4"
            w.put(new, b"n" * 300000, w.farm)
            (w.farm / busy).parent.mkdir(parents=True)
            with open(w.farm / busy, "wb") as f:
                f.write(b"half")
                f.flush()
                self.assertTrue(sync.being_written(str(w.farm / busy)))
                w.sync()
                self.assertFalse((w.media / busy).exists())
            self.assertFalse(sync.being_written(str(w.farm / busy)))
            self.assertEqual((w.media / new).read_bytes(), b"n" * 300000)
            w.sync()
            self.assertEqual((w.media / busy).read_bytes(), b"half")
            w.sync()
            self.assertTrue((w.farm / new).is_file() and not (w.farm / new).is_symlink())
            self.assertEqual(sync.uploads()[new]["status"], "done")

    def test_fresh_file_waits(self):
        with world() as w:
            w.put(CLIP, b"o", w.farm)
            with patch.object(sync, "QUIET", 10):
                self.assertEqual(sync.to_upload({}, {}), [])
                later = time.time() + 60
                # An old creation time is not enough while the file was changed just now.
                with patch.object(sync.time, "time", return_value=later):
                    self.assertEqual([r for _, r in sync.to_upload({}, {})], [CLIP])
                    os.utime(w.farm / CLIP, (later - 5,) * 2)
                    self.assertEqual(sync.to_upload({}, {}), [])

    def cache(self, w):
        sync.save_set(sync.PINS, {SHOOT})
        w.sync()
        stamp = (w.media / CLIP).stat().st_mtime_ns // 100 + TICKS
        return w.app / "originals" / str(stamp) / CLIP

    def test_cached_original_and_finish(self):
        with world() as w:
            self.files(w)
            copy = self.cache(w)
            self.assertEqual(copy.read_bytes(), b"original" * 1000)
            self.assertFalse(os.access(copy, os.W_OK))
            with self.assertRaises(PermissionError):
                (w.farm / CLIP).write_bytes(b"changed")
            self.linked(w, CLIP, copy)
            new = SHOOT + "/mine.MP4"
            w.put(new, b"made here", w.farm)
            with self.assertRaisesRegex(ValueError, "Open Projects to see why"):
                sync.manage("--finish", SHOOT)
            w.sync()
            w.sync()

            def refused(message, *confirmed):
                """Finish says no and leaves every file, link and pin as it was."""
                before = self.snapshot(w), copy.read_bytes(), sync.read_set(sync.PINS)
                with self.assertRaisesRegex(ValueError, message):
                    sync.manage("--finish", SHOOT, *confirmed)
                self.assertEqual((self.snapshot(w), copy.read_bytes(), sync.read_set(sync.PINS)), before)

            count, size = 2, 8000 + len(b"made here")  # the cached clip and the one made here
            refused("changed since you checked", count - 1, size)
            refused("changed since you checked", count, size - 1)
            running = subprocess.CompletedProcess([], 0, b"Resolve.exe   1234 Console   1   10 K\r\n", b"")
            with patch.object(sync, "require_closed", REQUIRE_CLOSED), patch.object(sync, "tasklist", lambda: running):
                refused("quit Resolve", count, size)
            (w.media / ".manifest.tsv").rename(w.media / "kept")
            with self.assertRaisesRegex(ValueError, "^Connect media first"):
                sync.manage("--finish", SHOOT)
            (w.media / "kept").rename(w.media / ".manifest.tsv")
            part = copy.with_name("other.MP4.part")
            part.write_bytes(b"unfinished")
            part.chmod(stat.S_IREAD)
            sync.manage("--finish", SHOOT, count, size)
            self.assertFalse(part.exists())
            self.assertFalse(copy.exists())
            self.linked(w, CLIP)
            self.linked(w, new)
            self.assertEqual((w.farm / new).read_bytes(), b"made here")
            self.assertEqual((w.media / CLIP).read_bytes(), b"original" * 1000)
            self.assertNotIn(SHOOT, sync.read_set(sync.PINS))

    def test_read_only_cache_replacement_and_cleanup(self):
        with world() as w:
            self.files(w)
            copy = self.cache(w)
            copy.chmod(stat.S_IWRITE)
            w.sync()
            self.assertFalse(os.access(copy, os.W_OK))
            copy.chmod(stat.S_IWRITE)
            copy.write_bytes(b"short")
            copy.chmod(stat.S_IREAD)
            stale = copy.with_name("old.MP4.part")
            stale.write_bytes(b"old")
            stale.chmod(stat.S_IREAD)
            w.sync()
            self.assertFalse(stale.exists())
            self.assertEqual(copy.read_bytes(), (w.media / CLIP).read_bytes())
            self.assertFalse(os.access(copy, os.W_OK))

    def test_resumed_original(self):
        with world() as w:
            self.files(w)
            w.sync()
            stamp = (w.media / CLIP).stat().st_mtime_ns // 100 + TICKS
            copy = w.app / "originals" / str(stamp) / CLIP
            copy.parent.mkdir(parents=True)
            copy.with_name(copy.name + ".part").write_bytes((b"original" * 1000)[:3001])
            asked, ask = [], sync.ask

            def spy(proc, **data):
                asked.append(data)
                ask(proc, **data)

            with patch.object(sync, "ask", spy):
                self.cache(w)
            self.assertIn(3001, [d.get("offset") for d in asked])
            self.assertEqual(copy.read_bytes(), b"original" * 1000)
            self.linked(w, CLIP, copy)

    def test_resumed_original_that_is_wrong_is_thrown_away(self):
        with world() as w:
            self.files(w)
            w.sync()
            stamp = (w.media / CLIP).stat().st_mtime_ns // 100 + TICKS
            copy = w.app / "originals" / str(stamp) / CLIP
            part = copy.with_name(copy.name + ".part")
            copy.parent.mkdir(parents=True)
            part.write_bytes(b"x" * 8000)  # the right length, the wrong bytes
            self.cache(w)
            self.assertFalse(copy.exists())
            self.assertFalse(part.exists())
            w.sync(later=24 * 3600)
            self.assertEqual(copy.read_bytes(), b"original" * 1000)

    def test_folder_link_becomes_a_real_folder_and_links_change_kind(self):
        with world() as w:
            self.files(w)
            w.sync()
            self.assertTrue(is_folder_link(w.farm / "audio"))
            w.put("audio/Proxy/x.mov", b"p")
            w.sync()
            self.assertFalse((w.farm / "audio").is_symlink())
            self.assertEqual((w.farm / "audio/Proxy/x.mov").read_bytes(), b"p")
            self.linked(w, SONG)
            self.assertEqual((w.media / SONG).read_bytes(), b"music" * 100)
            # A name can change from a file to a folder and back, also while the share is away.
            gone = "\\\\localhost\\no-such-share-here\\thing"
            for folder in (False, True, False):
                sync.set_link("thing", gone, folder)
                self.assertEqual(is_folder_link(w.farm / "thing"), folder)
                self.assertEqual(plain(os.readlink(w.farm / "thing")), plain(gone))
            self.assertEqual([p.name for p in w.farm.iterdir() if p.name.startswith("tmp")], [])

    def test_held_folder_link_blocks_descendants(self):
        with world() as w:
            outside = w.app / "outside"
            outside.mkdir()
            link = w.farm / "audio"
            os.symlink(outside, link, target_is_directory=True)
            w.put(SONG, b"music")
            w.put("audio/Proxy/x.mov", b"proxy")
            w.put(PROXY, b"ok")
            unlink = os.unlink

            def held(path, *args, **kwargs):
                if Path(path) == link:
                    raise PermissionError("held")
                return unlink(path, *args, **kwargs)

            with patch.object(os, "unlink", held):
                w.sync()
            self.assertTrue(link.is_symlink())
            self.assertEqual(list(outside.iterdir()), [])
            self.assertEqual((w.farm / PROXY).read_bytes(), b"ok")
            self.assertIn("skipped audio", w.log())

    def test_mandatory_folder_junctions(self):
        for rel in ("projects", "projects/video"):
            with self.subTest(rel=rel), world() as w:
                outside = w.app / "outside"
                outside.mkdir()
                link = w.farm / rel
                link.parent.mkdir(exist_ok=True)
                subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
                w.put(PROXY, b"p")
                w.sync()
                self.assertTrue(sync.junction(link))
                self.assertEqual(list(outside.iterdir()), [])

    def test_cache_junctions(self):
        with world() as w:
            outside = w.app / "outside"
            part = w.put("old.MP4.part", b"keep", outside)
            link = sync.CACHE / "123" / "nested"
            link.parent.mkdir(parents=True)
            subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(outside)], check=True, capture_output=True)
            w.sync()
            self.assertEqual(part.read_bytes(), b"keep")
            root = w.app / "root"
            subprocess.run(["cmd", "/c", "mklink", "/J", str(root), str(outside)], check=True, capture_output=True)
            with patch.object(sync, "CACHE", root), self.assertRaisesRegex(ValueError, "cache link"):
                list(sync.cached(partial=True))

    def test_upload_scan_skips_inaccessible_paths(self):
        with world() as w:
            denied = w.put("closed/a.MP4", b"a", w.farm).parent
            bad = w.put("bad.MP4", b"b", w.farm)
            w.put(CLIP, b"ok", w.farm)
            scan, info = os.scandir, os.lstat

            def scandir(path):
                if Path(path) == denied:
                    raise PermissionError("cannot scan")
                return scan(path)

            def lstat(path, *args, **kwargs):
                if Path(path) == bad:
                    raise PermissionError("cannot stat")
                return info(path, *args, **kwargs)

            with patch.object(os, "scandir", scandir), patch.object(os, "lstat", lstat):
                self.assertEqual(sync.to_upload({}, {}), [(2, CLIP)])
                w.sync()
            self.assertIn("cannot scan", w.log())
            self.assertIn("cannot stat", w.log())
            self.assertEqual((w.media / CLIP).read_bytes(), b"ok")

    def test_entire_manifest_filtered(self):
        with world() as w:
            self.files(w)
            w.sync()
            owned = sync.read_set(w.app / "proxies.txt")
            for rel in (CLIP, PROXY, SONG):
                (w.media / rel).unlink()
            with self.assertRaisesRegex(ValueError, "empty manifest"):
                w.sync()
            part = w.put("123/old.MP4.part", b"keep", sync.CACHE)
            w.put("new.MP4", b"upload", w.farm)
            w.sync(extra=["bad?.MP4\t1\t1"])
            self.assertEqual((w.media / "new.MP4").read_bytes(), b"upload")
            self.assertTrue(part.exists())
            self.assertTrue(is_folder_link(w.farm / "audio"))
            self.assertEqual((w.farm / PROXY).read_bytes(), b"proxy one")
            self.assertEqual(sync.read_set(w.app / "proxies.txt"), owned)

    def test_junctions_are_left_alone(self):
        with world() as w:
            outside = w.app.parent / "outside"
            w.put("mine.MP4", b"mine", outside)
            os.symlink(outside / "nothing", outside / "stale link")
            mine = w.farm / "projects/video/personal/linked"
            mine.parent.mkdir(parents=True)
            subprocess.run(["cmd", "/c", "mklink", "/J", str(mine), str(outside)], check=True, capture_output=True)
            self.assertTrue(sync.junction(mine))
            w.put("projects/video/personal/linked/Proxy/y.mov", b"y")
            w.sync()
            w.sync()
            self.assertTrue(sync.junction(mine))
            self.assertEqual(sorted(p.name for p in outside.iterdir()), ["mine.MP4", "stale link"])
            self.assertEqual([r for r, _ in sync.local_files()], [])
            self.assertFalse(sync.real("projects/video/personal/linked/mine.MP4"))

    def test_one_bad_path_does_not_end_the_pass(self):
        with world() as w:
            self.files(w)
            deep = "long/" + "d" * 300  # no Windows setting allows a name this long
            w.sync(extra=[f"{deep}/x.MP4\t1\t1", f"{deep}/Proxy/x.mov\t1\t1"])
            self.assertEqual((w.farm / PROXY).read_bytes(), b"proxy one")
            self.linked(w, CLIP)
            self.assertIn("skipped long/", w.log())
            self.assertTrue((w.app / "settled.txt").exists())

    def test_no_right_to_make_links_ends_the_pass(self):
        with world() as w:
            self.files(w)
            with patch.object(sync.os, "symlink", side_effect=OSError(None, "not held", None, 1314)):
                with self.assertRaises(OSError) as raised:
                    w.sync()
            self.assertEqual(raised.exception.winerror, 1314)

    def test_lock_between_processes(self):
        with world():
            code = ("import importlib.util, sys\n"
                    f"s = importlib.util.spec_from_file_location('sync', {str(SCRIPT)!r})\n"
                    "m = importlib.util.module_from_spec(s); s.loader.exec_module(m)\n"
                    f"m.LOG = {sync.LOG!r}\n"
                    "try:\n    m.lock('l', 0)\nexcept BlockingIOError:\n    sys.exit(3)\n")

            def other():
                return subprocess.run([sys.executable, "-I", "-X", "utf8", "-c", code]).returncode

            with sync.lock("l", 0):
                self.assertEqual(other(), 3)
                with self.assertRaises(BlockingIOError):
                    sync.lock("l", 0.2)
            self.assertEqual(other(), 0)
            sync.lock("l", 0).close()

    def test_config_with_bom(self):
        with world(), patch.multiple(sync, PREF=sync.PREF, READ_AT=None, SMB=""):
            q = {"host": "editpc", "login": "", "address": "100.64.0.10", "root": "D:/Media", "share": "Media",
                 "user": "you", "mappings": {"~/ResolveLocal": "D:\\Media"}}
            sync.CONFIG.write_text(json.dumps(q), encoding="utf-8-sig")
            sync.configure()
            self.assertEqual(sync.REMOTE, r"\\100.64.0.10\Media")
            self.assertEqual(list(sync.MAPPINGS.values()), ["D:\\Media"])
            self.assertEqual(sync.PC, "editpc:D:/Media/")

    def test_mapping_problems(self):
        with world() as w:
            prefs, local = w.app / "prefs", str(w.farm)
            prefs.mkdir()
            with patch.multiple(sync, PREFS=prefs, MAPPINGS={local.replace("\\", "/"): "D:\\Media"}):
                self.assertEqual(len(sync.mapping_problems()), 2)
                self.assertIn("this computer", sync.mapping_problems()[0])
                (prefs / "config.dat").write_text(f"Site.1.FS.1.Root = {local.upper()}\\\n"
                                                  "Site.1.FS.1.MappedRoot = D:\\Media\n")
                (prefs / ".config.data").write_text(f"IoFsMount_1 = {local.replace(os.sep, '/')}\n"
                                                    "IoFsMappedMount_1 = D:\\Media\n")
                self.assertEqual(sync.mapping_problems(), [])

    def test_names_windows_cannot_hold(self):
        bad = ["C:/x/a.mp4", "a/con.txt", "a/b?.mp4", "a/dot./x.mp4", "a\\b.mp4"]
        entries, _ = sync.parse("".join(f"{r}\t1\t1\n" for r in [*bad, "a/console.mp4"]).encode())
        self.assertEqual(list(entries), ["a/console.mp4"])
        self.assertEqual(sync.UNHELD, set(bad))
        with world():
            self.assertEqual(sum("cannot store" in t for t in sync.warnings()), len(bad))
        sync.UNHELD.clear()

    def test_resolve_and_ssh_options(self):
        def answer(code, out):
            return patch.object(sync.subprocess, "run", return_value=subprocess.CompletedProcess([], code, out, b""))

        with answer(0, b"Resolve.exe   1234 Console   1   10 K\r\n"):
            self.assertTrue(sync.resolve_open())
            with self.assertRaises(ValueError):
                sync.require_closed()
        with answer(0, "Information : aucune tâche".encode("cp850")):
            self.assertFalse(sync.resolve_open())
            sync.require_closed()
        for code, out in ((1, b""), (0, b"")):
            with answer(code, out), self.assertRaisesRegex(ValueError, "this computer"):
                sync.require_closed()
        self.assertTrue(sync.tasklist().stdout.strip())  # the real one answers there even without a match
        with patch.object(sync, "PC", "you@editpc:D:/"):
            for found in (sync.options(), sync.options("192.168.1.5")):
                self.assertFalse([a for a in found if "Control" in a])
                self.assertEqual(found[::2], ["-o"] * (len(found) // 2))
                self.assertLessEqual({"StrictHostKeyChecking=yes", "BatchMode=yes", "UpdateHostKeys=no", "ConnectTimeout=10",
                                      "ServerAliveInterval=15", "ServerAliveCountMax=3"}, set(found[1::2]))
            self.assertLessEqual({"HostName=192.168.1.5", "HostKeyAlias=editpc"}, set(sync.options("192.168.1.5")[1::2]))

    def test_command_line(self):
        app = Path(ENV["LOCALAPPDATA"], "multflow")
        app.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, ENV["LOCALAPPDATA"], True)
        env = {**os.environ, **ENV}

        def run(*args, mode=("-I", "-X", "utf8")):
            return subprocess.run([sys.executable, *mode, str(SCRIPT), *args], env=env, capture_output=True,
                                  stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace", timeout=120)

        def logged():
            log = app / "resolve-proxy-sync.log"
            return log.read_text(encoding="utf-8") if log.exists() else ""

        refused = run("--selftest", mode=("-I", "-X", "utf8=0"))  # started without UTF-8 mode
        self.assertEqual((refused.returncode, "-X utf8" in refused.stderr), (1, True), refused.stderr)
        passed = run("--selftest")
        self.assertEqual((passed.returncode, passed.stdout.strip()), (0, "ok"), passed.stderr)
        self.assertEqual(run("--active").returncode, 0)  # not set up yet: quiet
        q = {"host": "editpc.invalid", "login": "", "address": "127.0.0.1", "root": "D:/Media",
             "share": "Media", "user": "you"}
        (app / "config.json").write_text(json.dumps(q), encoding="utf-8-sig")
        sync.save_set(app / "projects.txt", {SHOOT + " é", "projects/video/personal/Other"})
        sync.save_set(app / "pins.txt", {SHOOT + " é"})
        self.assertEqual(run("--active").stdout.strip(), SHOOT + " é")
        self.assertEqual(run("--inactive").stdout.strip(), "projects/video/personal/Other")
        done = run("--status")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("cannot be reached", done.stdout)
        self.assertNotIn("this Mac", done.stdout)
        def background():
            """The way the scheduled task starts it: pythonw with no stdin, stdout or stderr at all."""
            nothing = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESTDHANDLES)
            pythonw = str(Path(sys.executable).with_name("pythonw.exe"))
            return subprocess.run([pythonw, "-I", "-X", "utf8", str(SCRIPT)], env=env, startupinfo=nothing,
                                  timeout=120).returncode

        self.assertEqual(background(), 0, logged())  # the storage computer is away: a quiet end
        self.assertNotIn("Traceback", logged())
        self.assertTrue((app / "resolve-proxy-sync.run.lock").exists())
        (app / "config.json").write_text("{", encoding="utf-8")
        self.assertEqual(background(), 1)
        self.assertIn("settings problem", logged())


if __name__ == "__main__":
    unittest.main()
