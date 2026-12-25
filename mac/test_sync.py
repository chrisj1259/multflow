import atexit
import base64
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import threading
import time
import types
import unittest
import urllib.parse
from unittest.mock import patch
import zlib

spec = importlib.util.spec_from_file_location("sync", Path(__file__).with_name("resolve-proxy-sync.py"))
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)
sync.PC, sync.ADDRESS, sync.REMOTE = "editpc:D:/media/", "100.64.0.10", "/Volumes/Media"
sync.LEVELS = {"clients": 2, "personal": 1}
EXAMPLE = Path(__file__).with_name("config.example.json")


# No test may reach this Mac's real state, whatever it forgets to patch.
SAFE = Path(tempfile.mkdtemp(prefix="multflow-test-"))
atexit.register(shutil.rmtree, SAFE, True)
sync.CACHE, sync.PINS, sync.MANIFEST = SAFE / "originals", SAFE / "pins.txt", SAFE / "manifest.tsv"
sync.CONFIG, sync.LOG, sync.FARM = SAFE / "config.json", str(SAFE / "log"), str(SAFE / "farm")

FAIL = subprocess.CalledProcessError(1, "ssh")
MOUNT = sync.mount  # mac() replaces it, as STREAM below
STREAM = sync.stream  # mac() replaces it
HASHES, STABLE = sync.windows_hashes, sync.windows_stable  # mac() replaces them
CLIP = "projects/video/personal/Shoot 1/footage/C1.MP4"
SHOOT = "projects/video/personal/Shoot 1"


class Mac:
    """Temporary Mac folders and a pretend PC: files maps rel to (bytes, stamp)."""
    def __init__(self, root, files, pins=()):
        self.root, self.files = Path(root).resolve(), dict(files)
        self.farm, self.cache = self.root / "local", self.root / "cache"
        self.farm.mkdir()
        self.pins = self.root / "pins.txt"
        self.pins.write_text("".join(p + "\n" for p in pins))
        self.feed = types.SimpleNamespace(poll=lambda: False, paused=False)
        self.sent, self.up, self.unstable, self.bad = [], True, set(), {}
        self.chunk = None  # bytes per stream before it pauses

    def fetch(self, rel, dest):
        self.sent.append(rel)
        if rel in self.bad:
            raise self.bad[rel]
        Path(dest).write_bytes(self.files[rel][0])

    def stream(self, rel, part, stop, opts):
        self.sent.append(rel)
        if rel in self.bad:
            raise self.bad[rel]
        with open(part, "ab") as f:
            rest = self.files[rel][0][f.tell():]
            f.write(rest[:self.chunk])
        return self.chunk is None or len(rest) <= self.chunk

    def hashes(self, rels):
        return {r: hashlib.sha256(self.files[r][0]).hexdigest() for r in rels}

    def stable(self, rels):
        return {r: f"{len(self.files[r][0])}\t{self.files[r][1]}" for r in rels if r not in self.unstable}

    def publish(self):
        (self.root / "manifest.tsv").write_text(
            "".join(f"{r}\t{len(b)}\t{t}\n" for r, (b, t) in self.files.items()))

    def sync(self, later=0):
        self.sent.clear()
        self.publish()
        now = time.time() + later
        with patch.object(sync.time, "time", return_value=now):
            return sync.sync(self.feed)

    def cached(self, rel):
        return self.cache / str(self.files[rel][1]) / rel

    def part(self, rel):
        p = self.cached(rel)
        return p.with_name(p.name + ".part")


@contextlib.contextmanager
def mac(files, pins=()):
    with tempfile.TemporaryDirectory() as root:
        m = Mac(root, files, pins)
        with patch.multiple(sync, FARM=str(m.farm), LOG=str(m.root / "log"), PINS=m.pins, CACHE=m.cache,
                            MANIFEST=m.root / "manifest.tsv", fetch=m.fetch, stream=m.stream, RESERVE=0,
                            lan=lambda: None, reachable=lambda ip=None: m.up, windows_hashes=m.hashes,
                            windows_stable=m.stable, resolve_open=lambda: False, windows_library=lambda: "1:2",
                            notify=lambda text: None, MAPPINGS={}, mount=lambda: True, PROJECTS=frozenset(), CONFIRMED=frozenset(),
                            server=lambda: "100.64.0.10"), \
                patch("os.path.ismount", return_value=True):
            yield m


class SyncTest(unittest.TestCase):
    def test_incomplete_transfer_never_reaches_resolve(self):
        proxy = "shoot/Proxy/C1.mov"
        with mac({"shoot/C1.MP4": (b"x" * 10, 1), proxy: (b"ready", 1)}) as m:
            m.publish()
            clip = m.farm / proxy
            with patch.object(sync, "fetch", lambda rel, dest: Path(dest).write_bytes(b"half")):
                sync.sync(m.feed)
            self.assertFalse(clip.exists())
            self.assertEqual(list(clip.parent.iterdir()), [])
            m.sync()  # too soon after a failure
            self.assertEqual(m.sent, [])
            m.sync(later=121)
            self.assertEqual(clip.read_bytes(), b"ready")
            self.assertTrue((m.farm / "shoot/C1.MP4").is_symlink())

    def test_pinned_clip_refresh_and_fallback(self):
        rel = "shoot/C1.MP4"
        with mac({rel: (b"ready", 1)}, ["shoot"]) as m:
            clip = m.farm / rel
            m.sync()
            self.assertEqual(clip.read_bytes(), b"ready")
            m.files[rel], m.bad[rel] = (b"newer", 2), FAIL
            m.sync()
            self.assertEqual(str(clip.readlink()), sync.REMOTE + "/" + rel)
            m.bad.clear()
            m.sync(later=121)
            self.assertEqual(clip.read_bytes(), b"newer")
            m.pins.write_text("")
            m.sync()
            self.assertEqual(str(clip.readlink()), sync.REMOTE + "/" + rel)

    def test_manual_finish(self):
        with tempfile.TemporaryDirectory() as root:
            farm = Path(root, "local").resolve()
            cache = Path(root, "cache")
            pins = Path(root, "pins.txt")
            old = "projects/video/archive"
            new = "projects/video/clients/A/Red Car"
            rel = new + "/camera/C1.MP4"
            entries = {old + "/old.mov": 1}
            with patch.multiple(sync, FARM=str(farm), LOG=root + "/log", PINS=pins, CACHE=cache), \
                    patch("os.path.ismount", return_value=True), patch.object(sync, "require_closed"), \
                    patch.object(sync, "windows_library", lambda: "1:2"), patch.object(sync, "windows_hashes") as hashes:
                self.assertFalse(sync.discover(entries))
                entries[rel] = 4
                self.assertEqual(sync.discover(entries), {new})
                local = cache / "123" / rel
                local.parent.mkdir(parents=True)
                local.write_bytes(b"clip")
                link = farm / rel
                link.parent.mkdir(parents=True)
                link.symlink_to(local)
                proxy = link.parent / "Proxy/C1.mov"
                proxy.parent.mkdir()
                proxy.write_bytes(b"proxy")
                hashes.return_value = {}
                with self.assertRaises(ValueError):
                    sync.manage("--finish", new)
                self.assertEqual(link.read_bytes(), b"clip")
                self.assertIn(new, sync.read_set(pins))
                hashes.return_value = {rel: sync.digest(local)}
                sync.manage("--finish", new)
                self.assertFalse(local.exists())
                self.assertEqual(str(link.readlink()), sync.REMOTE + "/" + rel)
                self.assertEqual(proxy.read_bytes(), b"proxy")
                self.assertFalse(sync.discover(entries))
                sync.manage("--resume", new)
                self.assertEqual(sync.discover(entries), {new})

    def test_new_upload_waits_for_a_second_look_at_the_pc(self):
        with mac({CLIP: (b"ready", 7)}, [SHOOT]) as m:
            pending = m.root / "pending.txt"
            pending.write_text(f"5\t7\t{CLIP}\n")  # format before timed observations
            for later in (0, 1, 60, 119):
                self.assertTrue(m.sync(later))
                self.assertEqual(m.sent, [], later)
            m.unstable.add(CLIP)  # still open for writing
            m.sync(121)
            self.assertEqual(m.sent, [])
            m.unstable.clear()
            with patch.object(sync, "windows_stable", return_value={CLIP: "9\t8"}):  # grew since the manifest
                m.sync(122)
            self.assertEqual(m.sent, [])
            m.feed.paused = True
            with patch.object(sync, "windows_stable", side_effect=AssertionError):
                m.sync(123)
            self.assertEqual(m.sent, [])
            m.feed.paused = False
            m.sync(124)
            self.assertEqual((m.farm / CLIP).read_bytes(), b"ready")

    def test_changed_upload_starts_its_wait_again(self):
        with mac({CLIP: (b"part", 7)}, [SHOOT]) as m:
            m.sync()
            m.files[CLIP] = (b"parts", 7)
            m.sync(121)
            self.assertEqual(m.sent, [])
            m.sync(121 + 121)
            self.assertEqual(m.sent, [CLIP])

    def test_paused_original_resumes_and_must_match_windows(self):
        rel = "shoot/C1.MP4"
        with mac({rel: (b"0123456789", 1)}, ["shoot"]) as m:
            m.chunk = 4
            for size in (4, 8):
                self.assertTrue(m.sync())
                self.assertEqual(m.part(rel).stat().st_size, size)
                self.assertTrue((m.farm / rel).is_symlink())
                self.assertFalse(m.cached(rel).exists())
            self.assertFalse(m.sync())
            self.assertEqual((m.farm / rel).read_bytes(), b"0123456789")
            self.assertFalse(m.part(rel).exists())

    def test_damaged_partial_is_thrown_away(self):
        rel = "shoot/C1.MP4"
        for damage in (b"01\0\0", b"01\0\0456789", b"0123456789 too long"):
            with self.subTest(damage), mac({rel: (b"0123456789", 1)}, ["shoot"]) as m:
                m.part(rel).parent.mkdir(parents=True)
                m.part(rel).write_bytes(damage)
                m.sync()
                if len(damage) <= 10:
                    self.assertFalse(m.part(rel).exists())
                    self.assertFalse(m.cached(rel).exists())
                    m.sync(later=121)
                self.assertEqual((m.farm / rel).read_bytes(), b"0123456789")

    def test_changed_source_never_resumes_an_old_partial(self):
        rel = "shoot/C1.MP4"
        with mac({rel: (b"0123456789", 1)}, ["shoot"]) as m:
            m.chunk = 4
            m.sync()
            old = m.part(rel)
            m.files[rel], m.chunk = (b"abcdefghij", 2), None
            m.sync()
            self.assertFalse(old.exists())
            self.assertEqual((m.farm / rel).read_bytes(), b"abcdefghij")

    def test_bad_files_do_not_block_retry_storm_or_spam(self):
        files = {f"shoot/{n}.MP4": (b"clip", i) for i, n in enumerate("abc")}
        files["shoot/Proxy/a.mov"] = (b"proxy", 9)
        with mac(files, ["shoot"]) as m:
            m.bad = {"shoot/c.MP4": FAIL, "shoot/Proxy/a.mov": FAIL}
            self.assertFalse(m.sync())
            self.assertTrue(m.cached("shoot/a.MP4").exists() and m.cached("shoot/b.MP4").exists())
            for later, tries in ((1, 0), (119, 0), (121, 2), (240, 0), (362, 2)):
                m.sync(later)  # each call stands for a new process
                self.assertEqual(len(m.sent), tries, later)
            self.assertEqual((m.root / "log").read_text().count("copy failed"), 2)
            m.files["shoot/c.MP4"] = (b"fixed", 5)
            m.bad.clear()
            m.sync(363)
            self.assertEqual(m.sent, ["shoot/c.MP4"])

    def test_unreachable_pc_stops_the_pass_without_blaming_files(self):
        with mac({"shoot/Proxy/a.mov": (b"p", 1), "shoot/b.MP4": (b"o", 1)}, ["shoot"]) as m:
            m.up = False
            for bad in ("shoot/Proxy/a.mov", "shoot/b.MP4"):
                m.bad = {bad: FAIL}
                with self.assertRaises(sync.Offline):
                    m.sync()
                self.assertFalse((m.root / "failed.txt").exists() and (m.root / "failed.txt").read_text())
                m.bad.clear()

    def test_newest_first_proxies_before_audio_before_video(self):
        files = {"s/old.MP4": (b"o", 1), "s/new.MP4": (b"n", 5), "s/song.wav": (b"w", 2),
                 "s/Proxy/old.mov": (b"o", 1), "s/Proxy/mid.mov": (b"m", 3), "s/Proxy/new.mov": (b"n", 5)}
        with mac(files, ["s"]) as m, patch.object(sync, "ThreadPoolExecutor",
                                                  lambda max_workers: real(max_workers=1)):
            m.sync()
        self.assertEqual(m.sent, ["s/Proxy/new.mov", "s/Proxy/mid.mov", "s/Proxy/old.mov",
                                  "s/song.wav", "s/new.MP4", "s/old.MP4"])

    def test_new_proxy_interrupts_an_original_but_other_changes_do_not(self):
        rel = "s/a.MP4"
        for name, interrupted in (("s/Proxy/a.mov", True), ("s/notes.txt", False)):
            with self.subTest(name), mac({rel: (b"clip", 1)}, ["s"]) as m:
                asked = []

                def poll():
                    if not started or asked:
                        return False
                    asked.append(1)
                    m.files[name] = (b"new", 2)
                    m.publish()
                    return True

                def stream(rel, part, stop, opts):
                    started.append(1)
                    return m.stream(rel, part, stop, opts) if not stop() else False

                started, m.feed.poll = [], poll
                with patch.object(sync, "stream", stream):
                    self.assertEqual(m.sync(), interrupted)
                self.assertTrue(sync.needed())  # the new list gets its own pass
                self.assertEqual(m.cached(rel).exists(), not interrupted)

    def test_originals_give_way_while_the_pc_is_busy(self):
        with mac({"s/a.MP4": (b"clip", 1), "s/Proxy/a.mov": (b"p", 1)}, ["s"]) as m:
            m.feed.paused = True
            self.assertTrue(m.sync())
            self.assertEqual(m.sent, ["s/Proxy/a.mov"])
            self.assertFalse(sync.needed())
            m.feed.paused = False
            m.sync()
            self.assertEqual(m.sent, ["s/a.MP4"])

    def test_reserve_counts_only_what_is_left_and_lets_smaller_files_fit(self):
        with mac({"s/big.MP4": (b"0123456789", 2), "s/small.MP4": (b"abc", 1)}, ["s"]) as m, \
                patch.object(sync, "RESERVE", 100), patch.object(sync.shutil, "disk_usage") as disk:
            disk.return_value.free = 105
            self.assertFalse(m.sync())
            self.assertEqual(m.sent, ["s/small.MP4"])
            m.part("s/big.MP4").write_bytes(b"012345")
            m.sync()
            self.assertEqual(m.cached("s/big.MP4").read_bytes(), b"0123456789")

    def test_nothing_to_do_until_something_changes(self):
        with mac({"s/a.MP4": (b"clip", 1)}, ["s"]) as m:
            m.sync()
            self.assertFalse(sync.needed())
            m.pins.write_text("")
            self.assertTrue(sync.needed())
            m.sync()
            m.files["s/b.txt"] = (b"b", 1)
            m.publish()
            self.assertTrue(sync.needed())
            m.sync()
            with patch.object(sync.time, "time", return_value=time.time() + 901):
                self.assertTrue(sync.needed())

    def test_finish_removes_partials_only_after_everything_matches(self):
        done, half = SHOOT + "/a.MP4", SHOOT + "/b.MP4"
        other = "projects/video/personal/Shoot 10/c.MP4"
        with mac({r: (b"clip", 1) for r in (done, half, other)}, [SHOOT]) as m:
            (m.root / "projects.txt").write_text(SHOOT + "\n")
            for path in (m.cached(done), m.part(half), m.part(other)):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"clip")
            order = []
            real_digest = sync.digest
            with patch.object(sync, "require_closed"), \
                    patch.object(sync, "digest", lambda p: order.append("mac") or real_digest(p)), \
                    patch.object(sync, "windows_hashes", lambda r: order.append("windows") or {done: "different"}):
                with self.assertRaises(ValueError):
                    sync.manage("--finish", SHOOT)
                self.assertEqual(order, ["mac", "windows"])
                self.assertTrue(m.cached(done).exists() and m.part(half).exists())
                with patch.object(sync, "windows_hashes", m.hashes):
                    sync.manage("--finish", SHOOT)
            self.assertFalse(m.cached(done).exists() or m.part(half).exists())
            self.assertTrue(m.part(other).exists())

    def test_strange_names_are_literal(self):
        names = ["c [ab] {x,y} it's.mov", "c a {x,y} it's.mov", "q*?.mov", "qzz.mov", 'b\\s".mov']
        with tempfile.TemporaryDirectory() as root:
            root = os.path.realpath(root)
            for name in names:
                Path(root, name).write_text(name)
            ssh = Path(root, "ssh")  # real scp, talking to a local server
            ssh.write_text("#!/bin/sh\nexec /usr/libexec/sftp-server\n")
            ssh.chmod(0o755)
            with patch.multiple(sync, PC="x:" + root + "/", lan=lambda: None, options=lambda ip=None: ["-S", str(ssh)]):
                for name in names:
                    sync.fetch(name, root + "/out")
                    self.assertEqual(Path(root, "out").read_text(), name)

    def test_direct_route_falls_back_and_rests(self):
        used = []

        def send(opts):
            used.append("lan" if "HostName=10.0.0.5" in opts else "tailscale")
            if used[-1] == "lan":
                raise FAIL
            return "sent"

        with patch.object(sync, "route", {"ip": "10.0.0.5", "until": time.monotonic() + 60}):
            self.assertEqual(sync.transfer(send), "sent")
            self.assertEqual(sync.transfer(send), "sent")
        self.assertEqual(used, ["lan", "tailscale", "tailscale"])

    def test_direct_route_only_on_our_own_network(self):
        on_link, routed = "  interface: en0\n", "  gateway: 10.0.0.1\n  interface: en0\n"
        for addr, path, alive, expected in (
                ("192.168.1.9:41641", on_link, True, "192.168.1.9"), ("192.168.1.9:41641", routed, True, None),
                ("192.168.1.9:41641", "  interface: utun4\n", True, None), ("8.8.8.8:41641", on_link, True, None),
                ("[fd00::1]:41641", on_link, True, None), ("", on_link, True, None),
                ("192.168.1.9:41641", on_link, False, None)):
            status = json.dumps({"Peer": {"k": {"TailscaleIPs": ["100.64.0.10"], "CurAddr": addr}}}).encode()

            def run(cmd, **kw):
                return subprocess.CompletedProcess(cmd, 0, status if "status" in cmd else path)

            with self.subTest(addr=addr, path=path), patch.object(sync, "route", {"ip": None, "until": 0}), \
                    patch.object(sync.subprocess, "run", run), patch.object(sync, "reachable", lambda ip=None: alive):
                self.assertEqual(sync.lan(), expected)

    def test_run_is_single_exits_when_idle_and_refuses_an_empty_list(self):
        answers = []

        class Feed(sync.Feed):
            def ask(self, seconds):
                self.overdue = time.monotonic() + 5
                self.answer = [json.dumps(answers.pop(0) if answers else {"manifest": None, "paused": False}).encode()]
                self.reader = threading.Thread(target=lambda: None)
                self.reader.start()
                self.proc = subprocess.Popen(["true"], stdout=subprocess.PIPE)

        def packed(data):
            return {"manifest": base64.b64encode(zlib.compress(data)).decode(), "paused": False}

        with mac({"s/Proxy/a.mov": (b"p", 1)}) as m, patch.object(sync, "Feed", Feed), \
                patch.object(sync, "ACTIVE", 1):
            answers.append(packed(b"s/Proxy/a.mov\t1\t1\n"))
            with sync.lock("resolve-proxy-sync.run.lock", 0):
                sync.run()
                self.assertEqual(len(answers), 1)  # a second copy leaves at once
            sync.run()
            self.assertEqual((m.farm / "s/Proxy/a.mov").read_bytes(), b"p")
            answers.append(packed(b""))
            with self.assertRaises(ValueError):
                sync.run()
            self.assertTrue((m.farm / "s/Proxy/a.mov").exists())

    def test_app_waits_for_the_lock_but_not_forever(self):
        with tempfile.TemporaryDirectory() as root, patch.object(sync, "LOG", root + "/log"):
            held = sync.lock("l", 0)
            with self.assertRaises(BlockingIOError):
                sync.lock("l", 0.2)
            threading.Timer(0.3, held.close).start()
            sync.lock("l", 5).close()

    def test_refuses_a_linked_resolvelocal(self):
        with tempfile.TemporaryDirectory() as home:
            Path(home, "elsewhere").mkdir()
            Path(home, "ResolveLocal").symlink_to(Path(home, "elsewhere"))
            settings = Path(home, "Library/Application Support/multflow/config.json")
            settings.parent.mkdir(parents=True)
            settings.write_text(EXAMPLE.read_text())
            for args in ([], ["--finish", "x"]):
                result = subprocess.run(["/usr/bin/python3", "-I", sync.__file__, *args], env={"HOME": home},
                                        capture_output=True, text=True)
                self.assertIn("is a link", result.stderr)


    def test_settings_must_be_complete_and_plain(self):
        good = json.loads(EXAMPLE.read_text())
        with tempfile.TemporaryDirectory() as home:
            settings = Path(home, "Library/Application Support/multflow/config.json")
            settings.parent.mkdir(parents=True)
            command = ["/usr/bin/python3", "-I", sync.__file__]
            bad = [None, "{", "[]", {**good, "address": "-nope"}, {**good, "login": "-oProxyCommand=x"}, {**good, "root": "D:/a/../b"}, {**good, "root": "/x"},
                   {**good, "host": "-oProxyCommand=x"}, {**good, "share": "a/b"}, {**good, "user": 'a"b'},
                   {**good, "project_levels": {"clients": "2"}}, {**good, "keep_local": ["../x"]},
                   {**good, "mappings": ["x"]},
                   *({k: v for k, v in good.items() if k != gone} for gone in ("host", "address", "root", "share", "user"))]
            for value in bad:
                if value is not None:
                    settings.write_text(value if isinstance(value, str) else json.dumps(value))
                for args in ([], ["--finish", "x"], ["--active"]):
                    if value is None and args != ["--finish", "x"]:
                        continue  # no config yet: the next test
                    with self.subTest(value=value, args=args):
                        result = subprocess.run(command + args, env={"HOME": home}, capture_output=True, text=True)
                        self.assertEqual(result.returncode, 1)
                        self.assertEqual(result.stderr.count("\n"), 1, result.stderr)
                        self.assertFalse(Path(home, "ResolveLocal").exists())
            settings.write_text(json.dumps(good))
            self.assertEqual(subprocess.run(command + ["--active"], env={"HOME": home}).returncode, 0)

    def test_a_new_mac_stays_quiet(self):
        with tempfile.TemporaryDirectory() as home:
            for args in ([], ["--active"], ["--inactive"]):
                result = subprocess.run(["/usr/bin/python3", "-I", sync.__file__, *args], env={"HOME": home},
                                        capture_output=True, text=True)
                self.assertEqual((result.returncode, result.stdout, result.stderr, os.listdir(home)), (0, "", "", []))

    def test_project_folders_follow_the_settings(self):
        for folder in ("projects/video/clients/A/Red Car", "projects/video/personal/Trip", "projects/video/Plain"):
            self.assertEqual(sync.project(folder + "/card/C1.MP4"), folder)
        with patch.object(sync, "LEVELS", {}):
            self.assertEqual(sync.project("projects/video/clients/A/C1.MP4"), "projects/video/clients")


@contextlib.contextmanager
def shared(files=(), pins=()):
    """Like mac(), with the real upload code talking to a folder that plays the PC."""
    with mac({"readme.txt": (b"x", 1), **dict(files)}, pins) as m:
        m.pc, m.notes = m.root / "pc", []
        m.pc.mkdir()
        local = lambda opts, command: ["/bin/sh", "-c", command]
        with patch.multiple(sync, PC=f"x:{m.pc}/", ssh=local, QUIET=0, notify=m.notes.append, MAPPINGS={}):
            yield m


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def tree(folder):
    return {p.relative_to(folder).as_posix(): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


class UploadTest(unittest.TestCase):
    SONG = SHOOT + "/music/song [1].wav"

    def test_a_mac_storage_computer_answers_every_question(self):
        with shared() as m:
            song = put(m.pc / "s/a b.wav", b"song")
            os.utime(song, ns=(1600000000123456789, 1600000000123456789))
            ticks = 16000000001234567 + 621355968000000000
            listed = f"s/a b.wav\t4\t{ticks}\r\n".encode()
            put(m.pc / ".manifest.tsv", listed)

            name = subprocess.check_output(["/usr/sbin/scutil", "--get", "ComputerName"], text=True).strip()
            names = sync.pc_names()
            self.assertIn(name, names)
            mounted = urllib.parse.quote(name) + "._smb._tcp.local"
            self.assertTrue(sync.same_server(mounted, "studio-pc.local", "alias", names))

            device = subprocess.check_output(["/usr/bin/stat", "-f", "%Sd", str(m.pc)], text=True).strip()
            info = plistlib.loads(subprocess.check_output(["/usr/sbin/diskutil", "info", "-plist", device]))
            library = sync.windows(sync.IDENTIFY, [])["library"]
            self.assertEqual(library, f"{info['VolumeUUID']}:{os.stat(sync.PC.partition(':')[2]).st_ino}")
            self.assertEqual(sync.windows(sync.IDENTIFY, [])["library"], library)

            put(m.pc / ".activity", b"copying 2")
            feed = sync.Feed()
            feed.ask(0)
            self.assertTrue(feed.take())
            self.assertTrue(feed.paused)
            self.assertEqual(sync.MANIFEST.read_bytes(), listed)
            self.assertEqual((m.root / "library.txt").read_text(), library)

            got = m.root / "got"
            self.assertTrue(STREAM("s/a b.wav", got, lambda: False, []))
            self.assertEqual(got.read_bytes(), b"song")
            self.assertEqual(HASHES(["s/a b.wav"]), {"s/a b.wav": hashlib.sha256(b"song").hexdigest()})
            self.assertEqual(STABLE(["s/a b.wav", "s/gone.wav"]), {"s/a b.wav": f"4\t{ticks}"})

    def test_a_mac_without_a_volume_name_or_an_address_of_its_own(self):
        broken = "import subprocess\ndef run(*a, **k): raise OSError\nsubprocess.run = run\n"
        with shared() as m:
            self.assertIsNone(sync.windows(broken + sync.IDENTIFY, [])["library"])
            lost = "import socket\ndef f(n): raise OSError\nsocket.gethostbyname_ex = f\n"
            names = sync.windows(lost + sync.WHO + "import json\nprint(json.dumps(names()))\n", [])
            self.assertEqual(len(names), 2)  # hostname and ComputerName

    def test_a_mac_leaves_out_files_still_being_written(self):
        with shared() as m:
            for name in ("old.wav", "open.wav", "new.wav"):
                put(m.pc / name, b"x")
            with open(m.pc / "open.wav", "ab"):
                for name in ("old.wav", "open.wav"):
                    os.utime(m.pc / name, (1600000000, 1600000000))
                self.assertEqual(list(STABLE(["old.wav", "open.wav", "new.wav"])), ["old.wav"])

    def test_a_file_appearing_during_an_upload_is_not_replaced(self):
        with shared() as m:
            put(m.farm / "s/a.wav", b"mine")

            def appears():
                put(m.pc / "s/a.wav", b"theirs")
                return False

            self.assertEqual(sync.upload("s/a.wav", appears, [])["status"], "conflict")
            self.assertEqual(tree(m.pc), {"s/a.wav": b"theirs"})

    def test_a_disk_without_hard_links_still_takes_uploads(self):
        exfat = "import errno, os\ndef link(*a): raise OSError(errno.ENOTSUP, 'no links')\nos.link = link\n"
        with shared() as m, patch.object(sync, "RECEIVE", exfat + sync.RECEIVE):
            put(m.farm / "s/a.wav", b"mine")
            self.assertEqual(sync.upload("s/a.wav", lambda: False, [])["status"], "done")
            self.assertEqual(tree(m.pc), {"s/a.wav": b"mine"})

    def test_new_file_reaches_the_pc_and_stays_here(self):
        with shared({SHOOT + "/a.MP4": (b"clip", 1)}, [SHOOT]) as m:
            song = put(m.farm / self.SONG, b"song")
            os.utime(song, ns=(1600000000123456789, 1600000000123456789))
            m.sync(121)
            self.assertEqual(tree(m.pc), {self.SONG: b"song"})
            self.assertEqual(os.stat(m.pc / self.SONG).st_mtime_ns, 1600000000123456789)
            size, ticks = sync.uploads()[self.SONG]["pc"].split("\t")
            self.assertEqual((size, ticks), ("4", str(16000000001234567 + 621355968000000000)))
            m.files[self.SONG] = (b"song", int(ticks))  # now the PC lists it
            with patch.object(sync, "upload", side_effect=AssertionError):
                m.sync(300)
            self.assertNotIn(self.SONG, m.sent)
            self.assertFalse(song.is_symlink())
            self.assertEqual(song.read_bytes(), b"song")
            del m.files[self.SONG]  # deleted on the PC: neither sent back nor deleted here
            with patch.object(sync, "upload", side_effect=AssertionError):
                m.sync(301)
            self.assertEqual(song.read_bytes(), b"song")

    def test_an_existing_file_is_never_replaced(self):
        with shared() as m:
            put(m.pc / "s/same.wav", b"same")
            put(m.pc / "s/other.wav", b"theirs")
            put(m.farm / "s/same.wav", b"same")
            put(m.farm / "s/other.wav", b"mine!!")
            m.sync()
            m.sync()
            self.assertEqual(tree(m.pc), {"s/same.wav": b"same", "s/other.wav": b"theirs"})
            self.assertEqual(tree(m.farm), {"s/same.wav": b"same", "s/other.wav": b"mine!!"})
            self.assertEqual({r: u["status"] for r, u in sync.uploads().items()},
                             {"s/same.wav": "done", "s/other.wav": "conflict"})
            self.assertEqual(len(m.notes), 1)
            self.assertIn("s/other.wav", m.notes[0])
            # listed by the PC, the local version still stays
            m.files["s/other.wav"] = (b"theirs", 9)
            m.sync()
            self.assertEqual((m.farm / "s/other.wav").read_bytes(), b"mine!!")
            (m.pc / "s/other.wav").unlink()
            del m.files["s/other.wav"]
            m.sync()
            self.assertEqual((m.pc / "s/other.wav").read_bytes(), b"mine!!")

    def test_changed_after_upload_is_a_conflict_not_an_overwrite(self):
        with shared() as m:
            put(m.farm / "s/a.wav", b"one")
            m.sync()
            put(m.farm / "s/a.wav", b"two!")
            m.sync()
            self.assertEqual(tree(m.pc), {"s/a.wav": b"one"})
            self.assertEqual(sync.uploads()["s/a.wav"]["status"], "conflict")

    def test_only_finished_media_files_are_sent(self):
        with shared() as m:
            for name in ("s/Proxy/a.mov", "CacheClip/a.wav", "s/CacheClip/a.wav", ".gallery/a.png", "s/.a.wav",
                         "s/a.wav.part", "s/a.wav.crdownload", "s/Project.db", "s/a.drp", "s/notes"):
                put(m.farm / name, b"x")
            put(m.farm / "s/placeholder.wav", b"")
            outside = put(m.root / "elsewhere/a.wav", b"x")
            (m.farm / "s/link.wav").symlink_to(outside)
            (m.farm / "linked").symlink_to(outside.parent)
            busy = open(put(m.farm / "s/busy.wav", b"x"), "ab")
            self.assertEqual(sync.to_upload({}, {}), [])
            busy.close()
            with open(m.farm / "s/busy.wav", "rb"):  # playing it is fine
                self.assertEqual(sync.to_upload({}, {}), [(1, "s/busy.wav")])
            with patch.object(sync, "QUIET", 10):
                self.assertEqual(sync.to_upload({}, {}), [])

    def test_names_windows_cannot_store_are_reported_not_renamed(self):
        names = ["s/a:b.wav", "s/what?.wav", 's/a"b.wav', "s/a|b.wav", "s/a\\b.wav", "s/CON.wav", "s/com1.x.wav",
                 "end. /a.wav", "dot./a.wav"]
        with shared() as m:
            for name in names:
                put(m.farm / name, b"x")
            put(m.farm / "s/console.wav", b"x")
            m.sync()
            self.assertEqual(tree(m.pc), {"s/console.wav": b"x"})
            self.assertEqual({r for r, u in sync.uploads().items() if u["status"] == "refused"}, set(names))
            self.assertEqual(len(sync.warnings()), len(names))
            with patch.object(sync, "upload", side_effect=AssertionError):
                m.sync()
            self.assertEqual(m.notes, [f"{len(names)} things need attention. Open multflow and choose Projects."])
            m.publish()
            with patch.object(sync, "warnings", return_value=["w"] * 25):
                self.assertIn("And 15 more", sync.status())

    def test_status_ignores_files_seen_through_a_linked_folder(self):
        with mac({"audio/a.wav": (b"s", 1)}) as m, patch.object(sync, "KEEP", ("audio/",)):
            (m.root / "share").mkdir()
            (m.root / "share/a.wav").write_bytes(b"s")
            (m.farm / "audio").symlink_to(m.root / "share")
            m.publish()
            self.assertIn("audio: 0 of 1 full-size files", sync.status())
            (m.farm / "audio").unlink()
            (m.farm / "audio").mkdir()
            (m.farm / "audio/a.wav").write_bytes(b"s")
            self.assertIn("audio: 1 of 1 full-size files", sync.status())

    def test_share_uses_the_direct_route_at_home_and_never_breaks_a_copy(self):
        home, away = "192.168.1.9", "100.64.0.10"

        def go(now, lan, up, busy=False, resolve=False, refuse=()):
            state, did = {"at": now}, []

            def run(cmd, **_):
                if "diskutil" in cmd[0]:
                    did.append("force" if "force" in cmd else "umount")
                    if busy and "force" not in cmd:
                        return subprocess.CompletedProcess(cmd, 1)
                    state["at"] = None
                elif "osascript" in cmd[0]:
                    address = cmd[-1].partition("@")[2].partition("/")[0]
                    did.append(address)
                    if address not in refuse:
                        state["at"] = address
                return subprocess.CompletedProcess(cmd, 0)

            with patch.multiple(sync, server=lambda: state["at"], lan=lambda: lan, resolve_open=lambda: resolve,
                                sharing=lambda a, tries=1: a in up, SMB=f"smb://u@{away}/Media"), \
                    patch.object(sync.subprocess, "run", run):
                return sync.mount(), state["at"], did

        both = (home, away)
        self.assertEqual(go(None, home, both), (True, home, [home]))
        self.assertEqual(go(None, None, both), (True, away, [away]))
        self.assertEqual(go(None, home, both, refuse=[home]), (True, away, [home, away]))
        self.assertEqual(go(None, None, ()), (False, None, []))
        self.assertEqual(go(home, None, both), (True, home, []))  # Tailscale has no news, the share works
        self.assertEqual(go(home, None, (away,), resolve=True), (True, away, ["force", away]))
        self.assertEqual(go(away, home, both), (True, home, ["umount", home]))
        self.assertEqual(go(away, home, both, busy=True), (True, away, ["umount"]))
        self.assertEqual(go(away, home, both, resolve=True), (True, away, []))
        self.assertEqual(go(away, home, (away,)), (True, away, []))

    def test_server_reads_the_mount_table(self):
        table = ("//u@100.64.0.10/Media on /Volumes/Media-1 (smbfs)\n"
                 "//u@192.168.1.9/Media on /Volumes/Media (smbfs, nodev)\n")
        with patch.object(sync.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, table)):
            self.assertEqual(sync.server(), "192.168.1.9")
            with patch.object(sync, "REMOTE", "/Volumes/Other"):
                self.assertIsNone(sync.server())

    def test_changed_settings_end_a_run(self):
        with mac({}) as m:
            config, polls = m.root / "config.json", []
            config.write_text("{}")

            class Feed:
                until, paused = float("inf"), False
                ask = lambda self, seconds: None
                take = close = lambda self: None

                def poll(self):
                    polls.append(1)
                    if len(polls) > 3:
                        raise AssertionError("still running")
                    os.utime(config, ns=(1, 1))

            with patch.object(sync, "Feed", Feed), patch.object(sync, "CONFIG", config), \
                    patch.object(sync, "needed", return_value=False):
                sync.run()
            self.assertEqual(len(polls), 1)

    def test_receiver_stays_inside_the_media_folder(self):
        with shared() as m:
            (m.root / "outside").mkdir()
            (m.pc / "s").symlink_to(m.root / "outside")
            put(m.farm / "s/a.wav", b"x")
            m.sync()
            self.assertEqual(sync.uploads()["s/a.wav"]["status"], "refused")
            put(m.root / "up.wav", b"x")
            self.assertEqual(sync.upload("../up.wav", lambda: False, [])["status"], "refused")
            self.assertEqual(tree(m.root / "outside"), {})

    def test_case_and_accents_do_not_make_duplicates(self):
        composed, split = "Caf\u00e9", "Cafe\u0301"
        with shared() as m:
            put(m.pc / f"Music/{composed}/Song.WAV", b"song")
            put(m.farm / f"music/{split}/song.wav", b"song")
            put(m.farm / f"music/{split}/new{split}.wav", b"new")
            m.sync()
            self.assertEqual({os.fsencode(n) for n in tree(m.pc)},
                             {f"Music/{composed}/Song.WAV".encode(), f"Music/{composed}/new{composed}.wav".encode()})
            self.assertEqual({u["status"] for u in sync.uploads().values()}, {"done"})
            stamp = int(sync.uploads()[f"music/{split}/song.wav"]["pc"].split("\t")[1])
            m.files[f"Music/{composed}/Song.WAV"] = (b"song", stamp)
            with patch.object(sync, "upload", side_effect=AssertionError):
                m.sync()

    def test_paused_upload_resumes_and_a_damaged_one_starts_again(self):
        data = os.urandom(300000)
        with shared() as m:
            put(m.farm / "s/a.wav", data)
            calls = iter([False, False, True])
            self.assertIsNone(sync.upload("s/a.wav", lambda: next(calls), []))
            deadline = time.time() + 5
            while not (parts := [p for p in tree(m.pc) if p.endswith(".part")]) and time.time() < deadline:
                time.sleep(0.05)
            self.assertEqual(len(parts), 1)
            part = m.pc / parts[0]
            time.sleep(0.3)
            self.assertEqual(part.read_bytes(), data[:len(part.read_bytes())])
            self.assertFalse((m.pc / "s/a.wav").exists())
            part.write_bytes(b"damaged")
            m.sync()
            self.assertEqual(tree(m.pc), {})
            self.assertEqual(sync.uploads()["s/a.wav"]["status"], "failed")
            part.write_bytes(data[:100000])
            m.sync()  # resting after a failure
            self.assertFalse((m.pc / "s/a.wav").exists())
            m.sync(later=121)
            self.assertEqual(tree(m.pc), {"s/a.wav": data})

    def test_uploads_wait_for_a_card_copy_and_for_an_unreachable_pc(self):
        with shared() as m:
            put(m.farm / "s/small.wav", b"x")
            m.feed.paused = True
            m.sync()  # the PC calls our own uploads a copy, so small ones must not wait for it
            self.assertEqual(tree(m.pc), {"s/small.wav": b"x"})
            put(m.farm / "s/a.wav", b"large")
            with patch.object(sync, "SMALL", 5):
                self.assertTrue(m.sync())
            self.assertNotIn("s/a.wav", tree(m.pc))
            m.feed.paused, m.up = False, False
            with patch.object(sync, "ssh", lambda opts, command: ["/usr/bin/false"]), self.assertRaises(sync.Offline):
                m.sync()
            self.assertNotIn("s/a.wav", {**tree(m.pc), **sync.uploads()})

    def test_card_imports_upload_while_the_pc_is_busy(self):
        with shared() as m, patch.object(sync, "SMALL", 5):
            put(m.farm / "s/a.wav", b"large")
            put(m.farm / "s/Caf\u00e9.MP4", b"card clip")  # larger, so it comes after the one that waits
            (m.root / "imports.txt").write_text("s/cafe\u0301.mp4\n", encoding="utf-8")
            m.feed.paused = True
            self.assertTrue(m.sync())
            self.assertEqual(tree(m.pc), {"s/Caf\u00e9.MP4": b"card clip"})
            m.feed.paused = False
            m.sync()
            self.assertIn("s/a.wav", tree(m.pc))

    def test_finish_clears_local_files_only_when_the_pc_has_them(self):
        with shared({SHOOT + "/a.MP4": (b"clip", 1)}, [SHOOT]) as m, patch.object(sync, "require_closed"):
            (m.root / "projects.txt").write_text(SHOOT + "\n")
            song = put(m.farm / self.SONG, b"song")
            with self.assertRaisesRegex(ValueError, "not reached the PC"):
                sync.manage("--finish", SHOOT)
            m.sync()
            with patch.object(sync, "windows_hashes", lambda rels: {r: "different" for r in rels}), \
                    self.assertRaises(ValueError):
                sync.manage("--finish", SHOOT)
            self.assertEqual(song.read_bytes(), b"song")
            m.files[self.SONG] = (b"song", 5)
            sync.manage("--finish", SHOOT)
            self.assertEqual(os.readlink(song), f"{sync.REMOTE}/{self.SONG}")
            self.assertEqual((m.pc / self.SONG).read_bytes(), b"song")


    def test_a_file_that_grows_while_sent_never_gets_its_name(self):
        for start in (b"small", os.urandom(300000)):
            with self.subTest(len(start)), shared() as m:
                song = put(m.farm / "s/a.wav", start)

                def grow():
                    with open(song, "ab") as f:
                        f.write(b"more")
                    return False

                with self.assertRaises(OSError):
                    sync.upload("s/a.wav", grow, [])
                time.sleep(0.5)
                self.assertFalse((m.pc / "s/a.wav").exists())
                m.sync()
                self.assertEqual(tree(m.pc), {"s/a.wav": song.read_bytes()})

    def test_finish_notices_an_edit_during_the_check(self):
        with shared({SHOOT + "/a.MP4": (b"clip", 1)}, [SHOOT]) as m, patch.object(sync, "require_closed"):
            (m.root / "projects.txt").write_text(SHOOT + "\n")
            song = put(m.farm / self.SONG, b"song")
            m.sync()
            cached = put(m.cached(SHOOT + "/a.MP4"), b"clip")
            m.files[self.SONG] = (b"song", 5)

            def edited(rels):
                song.write_bytes(b"edited")
                return m.hashes(rels)

            with patch.object(sync, "windows_hashes", edited), self.assertRaisesRegex(ValueError, "changed"):
                sync.manage("--finish", SHOOT)
            self.assertEqual(song.read_bytes(), b"edited")
            self.assertTrue(cached.exists())

    def test_folder_spelled_differently_here_keeps_its_links_and_proxies(self):
        for ours, theirs in (("music", "Music"), ("Cafe\u0301", "Caf\u00e9")):
            other, proxy, song = (f"{SHOOT}/{theirs}/{n}" for n in ("other.wav", "Proxy/x.mov", "song.wav"))
            with self.subTest(theirs), shared({other: (b"o", 1), proxy: (b"p", 1)}, [SHOOT]) as m, \
                    patch.object(sync, "require_closed"):
                (m.root / "projects.txt").write_text(SHOOT + "\n")
                put(m.farm / SHOOT / ours / "song.wav", b"song")
                (m.pc / SHOOT / theirs).mkdir(parents=True)
                for later in (0, 121, 122):
                    m.sync(later)
                    self.assertTrue((m.farm / other).is_symlink(), later)
                    self.assertEqual((m.farm / proxy).read_bytes(), b"p")
                self.assertEqual(m.sent, [])
                m.files[song] = (b"song", 5)
                sync.manage("--finish", SHOOT)
                m.sync(123)
                self.assertEqual(os.readlink(m.farm / song), f"{sync.REMOTE}/{song}")
                self.assertTrue((m.farm / other).is_symlink())
                self.assertEqual((m.farm / proxy).read_bytes(), b"p")

    def test_changed_settings_apply_at_once(self):
        with shared() as m:
            m.sync()
            self.assertFalse(sync.needed())
            with patch.object(sync, "KEEP", ("audio/",)):
                self.assertTrue(sync.needed())


class AppTest(unittest.TestCase):
    def test_mapping_rows_must_be_in_both_files(self):
        rows = {"/m/Local": "D:\\media", "/m/Local/projects": "/Volumes/Media/projects"}
        dat = "".join(f"Site.1.FS.{n}.Root = {a}\nSite.1.FS.{n}.MappedRoot = {b}\n"
                      for n, (a, b) in enumerate([("/x", ""), *rows.items()], 1))
        hidden = "".join(f"IoFsMount_{n} = {a}\nIoFsMappedMount_{n} = {b}\n"
                         for n, (a, b) in enumerate([("/x", ""), *rows.items()], 1))
        with tempfile.TemporaryDirectory() as root, patch.multiple(sync, PREFS=Path(root), MAPPINGS=rows):
            self.assertEqual(len(sync.mapping_problems()), 4)
            Path(root, "config.dat").write_text(dat)
            Path(root, ".config.data").write_text(hidden)
            self.assertEqual(sync.mapping_problems(), [])
            Path(root, ".config.data").write_text(hidden.replace("IoFsMappedMount_3 = /Volumes/Media/projects", ""))
            self.assertEqual(len(sync.mapping_problems()), 1)
            Path(root, "config.dat").write_text(dat.replace("D:\\media", ""))
            self.assertEqual(len(sync.mapping_problems()), 2)

    def test_one_notification_per_batch_from_files_in_place(self):
        clip = lambda n: (f"{SHOOT}/{n}.MP4", (b"clip", 1))
        proxy = lambda n: (f"{SHOOT}/Proxy/{n}.mov", (b"proxy", 1))
        with shared([clip("old"), proxy("old")]) as m:
            m.sync()
            self.assertEqual(m.notes, [])  # what was there before multflow is not news
            m.files.update([clip("a"), clip("b"), proxy("a")])
            m.sync()
            self.assertEqual(m.notes, [])
            m.files.update([proxy("b")])
            m.bad[proxy("b")[0]] = FAIL
            m.sync()
            self.assertEqual(m.notes, [])  # listed, but not on this Mac
            m.bad.clear()
            m.feed.paused = True
            m.sync(121)
            self.assertEqual(m.notes, [])  # the card is still copying
            m.feed.paused = False
            m.sync(122)
            self.assertEqual(m.notes, ["Shoot 1: 2 new clips are ready to edit."])
            m.sync(123)
            m.files.update([clip("c"), clip("bad"), proxy("c")])
            m.sync(124)
            self.assertEqual(len(m.notes), 1)
            m.sync(124 + 181)  # one clip never gets a proxy
            self.assertEqual(m.notes[1:], ["Shoot 1: 1 new clip is ready to edit."])

    def test_a_broken_notification_changes_nothing(self):
        for error in (OSError(), subprocess.TimeoutExpired("osascript", 10)):
            with patch.object(sync.subprocess, "run", side_effect=error) as run:
                sync.notify("x")
            self.assertEqual(run.call_count, 1)  # it was tried

    def test_status_counts_files_in_place(self):
        files = {f"{SHOOT}/a.MP4": (b"x" * 10, 1), f"{SHOOT}/b.MP4": (b"x" * 10, 1), f"{SHOOT}/Proxy/a.mov": (b"p", 1),
                 f"{SHOOT}/Proxy/b.mov": (b"p", 1)}
        with shared(files, [SHOOT]) as m:
            m.bad = {f"{SHOOT}/Proxy/b.mov": FAIL, f"{SHOOT}/b.MP4": FAIL}
            m.sync(-300)
            m.sync(-100)
            put(m.farm / "s/a:b.wav", b"x")
            m.publish()
            text = sync.status()
            self.assertIn("The PC is connected.", text)
            self.assertIn("Shoot 1: 1 of 2 clips ready to edit. 1 of 2 full-size files", text)
            self.assertIn(f"will retry: {SHOOT}/b.MP4", text)
            self.assertIn("1 new file on this Mac still to upload", text)
            m.up = False
            self.assertIn("cannot be reached", sync.status())

    def test_status_json_counts_every_known_project_without_following_links(self):
        other = "projects/video/clients/Acme/Old"
        files = {CLIP: (b"x" * 10, 1), f"{SHOOT}/footage/Proxy/C1.mov": (b"p", 1), f"{other}/b.MP4": (b"x" * 7, 2),
                 "audio/a.wav": (b"aaa", 1)}
        with shared(files, [SHOOT]) as m, patch.object(sync, "KEEP", ("audio/",)):
            (m.root / "projects.txt").write_text(f"{SHOOT}\n{other}\n")
            m.sync()
            m.sync(121)
            # A link to the share is not a copy here, even when the file is there.
            put(m.root / "share/Acme/Old/b.MP4", b"x" * 7)
            (m.farm / "projects/video/clients").unlink()
            (m.farm / "projects/video/clients").symlink_to(m.root / "share")
            answer = json.loads(json.dumps(sync.overview()))
        self.assertEqual(sorted(answer), ["connected", "keep", "mounted", "problems", "projects", "waiting"])
        old, shoot = answer["projects"]
        self.assertEqual(old, {"path": other, "name": "Old", "group": "clients / Acme", "active": False, "clips": 1,
                               "ready": 0, "files": 1, "local_files": 0, "local_bytes": 0, "left_bytes": 0})
        self.assertEqual(shoot, {"path": SHOOT, "name": "Shoot 1", "group": "personal", "active": True, "clips": 1,
                                 "ready": 1, "files": 1, "local_files": 1, "local_bytes": 10, "left_bytes": 0})
        self.assertEqual(answer["keep"], [{"name": "audio", "files": 1, "local_files": 1, "local_bytes": 3}])
        self.assertEqual((answer["connected"], answer["waiting"]), (True, 0))

    def test_behaviour_keys_fall_back_to_their_defaults(self):
        good = json.loads(EXAMPLE.read_text())
        bad = {"menu_icon": "never", "card_action": 1, "notify_ready": 0, "shoot_gap_hours": True,
               "cache_new": "no", "reserve_gb": 4, "slow_with_resolve": None}
        with tempfile.TemporaryDirectory() as root:
            config = Path(root, "config.json")
            names = ("CONFIG", "PC", "ADDRESS", "REMOTE", "SMB", "LEVELS", "MAPPINGS", "KEEP", "PREF", "RESERVE", "READ_AT", "PROJECTS",
                     "CONFIRMED")
            with patch.multiple(sync, **{n: getattr(sync, n) for n in names}):
                sync.CONFIG = config
                for values, expected, reserve in (
                        ({}, sync.DEFAULTS, 30), (bad, sync.DEFAULTS, 30),
                        ({"reserve_gb": 100, "cache_new": False, "shoot_gap_hours": 24},
                         {**sync.DEFAULTS, "reserve_gb": 100, "cache_new": False, "shoot_gap_hours": 24}, 100)):
                    config.write_text(json.dumps({**{k: v for k, v in good.items() if k not in bad}, **values}))
                    sync.configure()
                    self.assertEqual((sync.PREF, sync.RESERVE), (expected, reserve * 1024**3))

    def test_notifications_off_still_remember_the_clips(self):
        files = {CLIP: (b"v", 1), f"{SHOOT}/footage/Proxy/C1.mov": (b"p", 1)}
        with shared(files) as m:
            (m.root / "ready.txt").write_text("")
            with patch.dict(sync.PREF, notify_ready=False):
                m.sync()
            self.assertEqual(sync.read_set(m.root / "ready.txt"), {CLIP})
            m.sync()
            self.assertEqual(m.notes, [])

    def test_new_projects_can_stay_on_the_pc(self):
        entries = {CLIP: 1}
        with mac({}) as m, patch.dict(sync.PREF, cache_new=False):
            (m.root / "projects.txt").write_text("")
            self.assertEqual(sync.discover(entries), set())
            self.assertEqual(sync.read_set(m.root / "projects.txt"), {SHOOT})
            with patch.dict(sync.PREF, cache_new=True):
                self.assertEqual(sync.discover(entries), set())  # it stays as it was

    def test_slowing_down_for_resolve_can_be_turned_off(self):
        shares = []
        with mac({}) as m, patch.multiple(sync, resolve_open=lambda: True, ssh=lambda o, c: ["/usr/bin/true"],
                                          ask=lambda proc, **q: shares.append(q["share"])):
            for slow in (True, False):
                with patch.dict(sync.PREF, slow_with_resolve=slow):
                    STREAM("a", m.root / "a.part", lambda: False, [])
        self.assertEqual(shares, [sync.SHARE, 0])

    def test_dropping_a_kept_folder_loses_nothing_and_adding_one_neither(self):
        with shared({"audio/a.wav": (b"a", 1)}) as m:
            with patch.object(sync, "KEEP", ("audio/",)):
                m.sync()
                m.sync(121)
            put(m.farm / "audio/mine.wav", b"not uploaded yet")
            with patch.object(sync, "KEEP", ()), patch.object(sync, "QUIET", 10**9):
                m.sync()
            self.assertFalse((m.pc / "audio/mine.wav").exists())
            self.assertEqual((m.farm / "audio/mine.wav").read_bytes(), b"not uploaded yet")
            self.assertEqual(os.readlink(m.farm / "audio/a.wav"), "/Volumes/Media/audio/a.wav")
            self.assertEqual(m.cached("audio/a.wav").read_bytes(), b"a")
            with patch.object(sync, "KEEP", ()):
                m.sync()
            self.assertEqual((m.pc / "audio/mine.wav").read_bytes(), b"not uploaded yet")
            put(m.farm / "audio/more.wav", b"more")
            with patch.object(sync, "KEEP", ("audio/",)):
                m.sync()
            self.assertEqual((m.farm / "audio/more.wav").read_bytes(), b"more")
            self.assertFalse((m.farm / "audio/more.wav").is_symlink())
            self.assertEqual(os.readlink(m.farm / "audio/a.wav"), str(m.cached("audio/a.wav")))

    def test_finish_stops_at_a_file_that_changed_and_says_how_far_it_got(self):
        files = {f"{SHOOT}/a.MP4": (b"a" * 10, 1), f"{SHOOT}/b.MP4": (b"b" * 10, 1)}
        with mac(files, [SHOOT]) as m, patch.object(sync.os.path, "ismount", lambda p: True), \
                patch.object(sync, "require_closed", lambda: None):
            (m.root / "projects.txt").write_text(SHOOT + "\n")
            m.sync()
            m.sync(121)
            link, touched = sync.set_link, []

            def change_the_next(node, target):
                link(node, target)
                if not touched:
                    other = m.cached(f"{SHOOT}/b.MP4" if node.endswith("a.MP4") else f"{SHOOT}/a.MP4")
                    os.utime(other, ns=(1, 1))
                    touched.append(other)

            with patch.object(sync, "set_link", change_the_next), self.assertRaisesRegex(
                    ValueError, "changed during the cleanup.*Cleared 0.00 GB.*Nothing on the PC changed"):
                sync.manage("--finish", SHOOT)
            self.assertTrue(touched[0].exists())
            self.assertEqual(sync.read_set(m.pins), {SHOOT})

    def test_finish_only_clears_what_was_confirmed_and_waits_for_no_import(self):
        with mac({CLIP: (b"a" * 10, 1)}, [SHOOT]) as m, patch.object(sync.os.path, "ismount", lambda p: True), \
                patch.object(sync, "require_closed", lambda: None), contextlib.redirect_stdout(io.StringIO()) as out:
            (m.root / "projects.txt").write_text(SHOOT + "\n")
            m.sync()
            m.sync(121)
            sync.manage("--size-json", SHOOT)
            self.assertEqual(json.loads(out.getvalue()), {"files": 1, "bytes": 10})
            for confirmed in (("2", "10"), ("1", "11")):
                with self.assertRaisesRegex(ValueError, "changed since you checked it. Nothing was cleared"):
                    sync.manage("--finish", SHOOT, *confirmed)
            with sync.lock("card-import.lock", 0), self.assertRaisesRegex(ValueError, "card import is running"):
                sync.manage("--finish", SHOOT, "1", "10")
            self.assertTrue(m.cached(CLIP).exists())
            sync.manage("--finish", SHOOT, "1", "10")
            self.assertFalse(m.cached(CLIP).exists())

    def test_proxies_that_are_not_ours_are_never_replaced_or_deleted(self):
        folder = f"{SHOOT}/footage/Proxy"
        ours, theirs, mine = f"{folder}/a.mov", f"{folder}/b.mov", f"{folder}/render.mov"
        with mac({ours: (b"one", 1), theirs: (b"two", 1), f"{folder}/old.mov": (b"old", 1)}) as m:
            put(m.farm / mine, b"my render")
            put(m.farm / theirs, b"my own proxy b")  # not the PC's size, so never seeded
            (m.farm / folder / "link.mov").symlink_to("/nowhere")
            m.sync()
            self.assertEqual((m.farm / ours).read_bytes(), b"one")
            self.assertEqual((m.farm / theirs).read_bytes(), b"my own proxy b")
            m.files[ours] = (b"newer", 2)  # the PC made it again
            del m.files[f"{folder}/old.mov"]
            m.sync()
            self.assertEqual((m.farm / ours).read_bytes(), b"newer")
            self.assertFalse((m.farm / folder / "old.mov").exists())  # ours, and gone from the PC
            put(m.farm / ours, b"rendered over ours")
            m.files[ours] = (b"newest!", 3)
            m.sync()
            del m.files[ours], m.files[theirs]
            m.files[CLIP] = (b"v", 1)
            m.sync()
            self.assertEqual((m.farm / ours).read_bytes(), b"rendered over ours")
            self.assertEqual((m.farm / theirs).read_bytes(), b"my own proxy b")
            self.assertEqual((m.farm / mine).read_bytes(), b"my render")
            self.assertTrue((m.farm / folder / "link.mov").is_symlink())

    def test_proxies_already_here_are_taken_as_ours_once(self):
        proxy = f"{SHOOT}/footage/Proxy/a.mov"
        with mac({proxy: (b"one", 1), CLIP: (b"v", 1)}) as m:
            put(m.farm / proxy, b"one")
            m.sync()
            self.assertEqual(m.sent, [])
            del m.files[proxy]
            m.sync()
            self.assertFalse((m.farm / proxy).exists())

    def test_an_empty_library_is_accepted_only_on_a_new_mac(self):
        with mac({}) as m:
            (m.root / "manifest.tsv").write_bytes(b"\r\n")  # what the PC writes then
            self.assertEqual(sync.parse(b"\r\n"), ({}, {}))
            sync.sync(m.feed)
            self.assertTrue((m.farm / "projects/video").is_dir())
            (m.root / "projects.txt").write_text(SHOOT + "\n")
            with self.assertRaises(ValueError):
                sync.sync(m.feed)

        def answer(data):
            feed = sync.Feed()
            reply = {"manifest": base64.b64encode(zlib.compress(data)).decode(), "paused": False}
            feed.answer, feed.overdue = [json.dumps(reply).encode()], time.monotonic()
            feed.reader = types.SimpleNamespace(join=lambda t: None, is_alive=lambda: False)
            feed.proc = types.SimpleNamespace(wait=lambda: 0, stdout=io.BytesIO())
            return feed.take()

        with mac({}) as m:
            self.assertTrue(answer(b"\r\n"))  # nothing here yet
            (m.root / "manifest.tsv").write_bytes(b"a\t1\t1\r\n")
            for data in (b"\r\n", b""):
                with self.assertRaises(ValueError):
                    answer(data)

    def test_categories_match_without_case_but_an_exact_name_wins(self):
        self.assertEqual(sync.project("projects/video/Clients/A/B/c.mp4"), "projects/video/Clients/A/B")
        with patch.object(sync, "LEVELS", {"clients": 2, "Clients": 1}):
            self.assertEqual(sync.project("projects/video/Clients/A/B/c.mp4"), "projects/video/Clients/A")

    def test_counts_only_whole_files_and_one_clip_per_proxy(self):
        base = f"{SHOOT}/footage"
        entries = {f"{base}/C1.MP4": 2, f"{base}/C1.MOV": 2, f"{base}/Proxy/C1.mov": 1}
        with mac({}) as m:
            put(m.farm / f"{base}/C1.MP4", b"xx")
            put(m.farm / f"{base}/C1.MOV", b"x")
            put(m.farm / f"{base}/Proxy/C1.mov", b"p")
            c = sync.count([SHOOT], entries, {r: "1" for r in entries})[SHOOT]
        self.assertEqual((c["clips"], c["ready"], c["local_files"], c["left_bytes"]), (2, 1, 1, 2))

    def test_a_save_while_settings_are_read_ends_the_run(self):
        with tempfile.TemporaryDirectory() as root:
            config = Path(root, "config.json")
            config.write_text(EXAMPLE.read_text())
            names = ("CONFIG", "PC", "ADDRESS", "REMOTE", "SMB", "LEVELS", "MAPPINGS", "KEEP", "PREF", "RESERVE", "READ_AT", "PROJECTS",
                     "CONFIRMED")
            with patch.multiple(sync, **{n: getattr(sync, n) for n in names}):
                sync.CONFIG = config
                os.utime(config, ns=(1, 1))
                real = Path.read_text

                def saved_meanwhile(path, *a, **k):
                    text = real(path, *a, **k)
                    os.utime(config, ns=(2, 2))
                    return text

                with patch.object(Path, "read_text", saved_meanwhile):
                    sync.configure()
                self.assertEqual(sync.READ_AT, 1)

    def test_levels_of_an_existing_setup_group_as_before(self):
        folders = [f"projects/video/clients/Client {i}/Job" for i in range(20)] + \
                  [f"projects/video/personal/Shoot {i}" for i in range(20)]
        with patch.object(sync, "LEVELS", {"clients": 2, "personal": 1}):
            for listed in (frozenset(), sync.registered({"projects": ["projects/video/2026/cars/Coast drive"]})):
                with patch.object(sync, "PROJECTS", listed):
                    self.assertEqual([sync.project(f + "/footage/C1.MP4") for f in folders], folders)

    def test_registered_projects(self):
        self.assertEqual(sync.registered({"projects": [
            "projects/video/2026/cars/Coast Drive", "projects/video", "audio/x", "projects/video/a/Proxy/b",
            "projects/video/../x", 3]}), {"projects/video/2026/cars/coast drive"})
        self.assertEqual(sync.registered({"projects": "junk"}), set())
        deep = "projects/video/2026/cars/Coast drive"
        with patch.multiple(sync, LEVELS={}, PROJECTS=sync.registered({"projects": [deep, "projects/video/2026"]})):
            for rel, found in ((f"{deep}/a/c.mp4", deep), (f"{deep}/Proxy/c.mov", deep),
                               ("projects/video/2026/CARS/coast DRIVE/c.mp4", "projects/video/2026/CARS/coast DRIVE"),
                               ("projects/video/2026/other/c.mp4", "projects/video/2026"),
                               ("projects/video/Other/c.mp4", "projects/video/Other")):
                self.assertEqual(sync.project(rel), found)

    def test_the_sync_never_groups_around_a_registered_project(self):
        deep, other = "projects/video/2026/cars/Coast drive", "projects/video/2026/cars/Other"
        with mac({f"{deep}/C1.MP4": (b"a", 1)}) as m, patch.object(sync, "require_closed", lambda: None), \
                patch.object(sync, "LEVELS", {}), contextlib.redirect_stdout(io.StringIO()), \
                patch.object(sync, "PROJECTS", frozenset({sync.fold(deep)})):
            (m.root / "projects.txt").write_text("")
            m.files[f"{other}/C2.MP4"] = (b"b", 1)
            m.files["projects/video/2026/cars/loose.MP4"] = (b"c", 1)
            m.sync()
            m.sync(121)
            self.assertEqual(sync.read_set(m.pins), {deep, other})
            sync.manage("--finish", deep)
            m.sync(242)
            m.sync(363)
            self.assertNotIn(f"{deep}/C1.MP4", m.sent)
            self.assertFalse(m.cached(f"{deep}/C1.MP4").exists())
            self.assertTrue(m.cached(f"{other}/C2.MP4").exists())

    def test_no_pass_runs_on_settings_older_than_an_import(self):
        with mac({}) as m:
            config, lock = m.root / "config.json", sync.lock
            config.write_text("{}")

            def registered_while_waiting(name, seconds):
                if name == "resolve-proxy-sync.lock":
                    os.utime(config, ns=(1, 1))
                return lock(name, seconds)

            class Feed:
                until, paused = float("inf"), False
                ask = lambda self, seconds: None
                take = close = poll = lambda self: None

            with patch.object(sync, "Feed", Feed), patch.object(sync, "CONFIG", config), \
                    patch.object(sync, "needed", return_value=True), patch.object(sync, "lock", registered_while_waiting), \
                    patch.object(sync, "sync", side_effect=AssertionError("passed with old settings")):
                sync.run()

    def test_a_registered_project_finishes_resumes_and_counts(self):
        deep = "projects/video/2026/cars/Coast drive"
        with mac({f"{deep}/C1.MP4": (b"a" * 10, 1)}) as m, patch.object(sync, "require_closed", lambda: None), \
                patch.object(sync, "LEVELS", {}), contextlib.redirect_stdout(io.StringIO()) as out, \
                patch.object(sync, "PROJECTS", frozenset({sync.fold(deep)})):
            (m.root / "projects.txt").write_text("")
            m.sync()  # a new project, so it is pinned
            m.sync(121)
            row = sync.overview()["projects"][0]
            self.assertEqual((row["path"], row["group"], row["local_files"]), (deep, "2026 / cars", 1))
            self.assertIn("Coast drive: 1 of 1 full-size files", sync.status().replace("0 of 1 clips ready to edit. ", ""))
            sync.manage("--size-json", deep)
            self.assertEqual(json.loads(out.getvalue()), {"files": 1, "bytes": 10})
            sync.manage("--finish", deep, "1", "10")
            self.assertNotIn(deep, sync.read_set(m.pins))
            sync.manage("--resume", deep)
            self.assertIn(deep, sync.read_set(m.pins))

    def test_connection_values_cannot_read_as_options_or_commands(self):
        good = {"host": "studio-pc.local", "login": "Alex Smith", "address": "Studio-PC.local", "root": "D:/My media",
                "share": "Media", "user": "editor"}
        self.assertEqual(sync.connection(good), good)
        self.assertEqual(sync.connection({k: v for k, v in good.items() if k != "login"})["login"], "")
        hostile = ["-oProxyCommand=x", "a b;c", "a$(x)", "a`x`", "a|b", "a&b", "a\nb", "a/b", "a'b", 'a"b', "a@b",
                   "a:b", "", None, 3]
        for key in ("host", "address", "share", "user", "login"):
            for value in hostile:
                if key == "login" and value == "" or key in ("share", "user", "login") and value == "a b;c":
                    continue
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    sync.connection({**good, key: value})
        for value in ("999.1.1.1", "1.2.3", "a..b", "a-.b", ".a"):
            with self.subTest(value), self.assertRaises(ValueError):
                sync.connection({**good, "address": value})
        for value in ("/Users/editor/My media", "/Volumes/SSD/media"):
            self.assertEqual(sync.connection({**good, "root": value})["root"], value)
        for value in ("D:", "D:/a/..", "D:/a\nb", "D:/a;*", "-D:/a", "//server/x", "/", "/x", "/a/..", "/a//b",
                      "/a/b/", "/a/b*", "a/b"):
            with self.subTest(value), self.assertRaises(ValueError):
                sync.connection({**good, "root": value})

    def test_the_storage_system_picks_the_python_command(self):
        script = "print('ran')"
        encoded = base64.b64encode(script.encode()).decode()
        tail = f' -I -c "import base64;exec(base64.b64decode(\'{encoded}\'))"'
        with patch.object(sync, "PC", "editpc:D:/media/"):
            self.assertEqual(sync.python(script), "python" + tail)
            self.assertEqual(sync.python(script, "/Users/a/media/"), "/usr/bin/python3" + tail)
        with patch.object(sync, "PC", "studio:/Users/a/media/"):
            self.assertEqual(sync.python(script, "D:/media/"), "python" + tail)
            done = subprocess.run(["/bin/zsh", "-c", sync.python(script)], capture_output=True, text=True, check=True)
        self.assertEqual(done.stdout, "ran\n")

    def test_a_sign_in_name_goes_to_ssh_and_scp_only(self):
        with tempfile.TemporaryDirectory() as root:
            config = Path(root, "config.json")
            config.write_text(json.dumps({**json.loads(EXAMPLE.read_text()), "login": "me", "root": "D:/a [1]",
                                          "address": "studio-pc.local", "share": "Media", "user": "mediauser"}))
            names = ("CONFIG", "PC", "ADDRESS", "REMOTE", "SMB", "LEVELS", "MAPPINGS", "KEEP", "PREF", "RESERVE",
                     "READ_AT", "PROJECTS",
                     "CONFIRMED")
            with patch.multiple(sync, **{n: getattr(sync, n) for n in names}), \
                    patch.object(sync, "transfer", lambda send: send([])), patch.object(sync.os, "chmod"), \
                    patch.object(sync.subprocess, "run") as run:
                sync.CONFIG = config
                sync.configure()
                self.assertEqual(sync.ssh([], "exit"), ["ssh", "me@editpc", "exit"])
                self.assertIn("HostKeyAlias=editpc", sync.options("10.0.0.2"))
                self.assertEqual(sync.SMB, "smb://mediauser@studio-pc.local/Media")
                sync.fetch("x.mov", "here")
                self.assertEqual(run.call_args[0][0][2:4], ["-o", 'User="me"'])
                self.assertEqual(run.call_args[0][0][-2], "editpc:D:/a \\[1\\]/x.mov")

    def test_a_share_mounted_under_the_same_name_is_left_alone(self):
        asked = []
        with mac({}), patch.multiple(sync, server=lambda: "Studio-PC.local.", ADDRESS="studio-pc.local", lan=lambda: None,
                                     sharing=lambda *a, **k: asked.append(a)):
            self.assertTrue(MOUNT())
        self.assertEqual(asked, [])

    def test_a_share_connected_from_the_finder_sidebar_is_never_unmounted(self):
        with mac({}), patch.multiple(sync, server=lambda: "Studio%20PC._smb._tcp.local", ADDRESS="studio-pc.local",
                                     sharing=lambda *a, **k: False, same_server=lambda *a: True), \
                patch.object(sync.subprocess, "run") as run:
            self.assertTrue(MOUNT())
        run.assert_not_called()

    def test_a_different_media_folder_changes_nothing(self):
        def answer(library):
            feed = sync.Feed()
            listed = base64.b64encode(zlib.compress(b"other\t1\t1\r\n")).decode()
            reply = {"manifest": listed, "paused": False, "library": library}
            feed.answer, feed.overdue = [json.dumps(reply).encode()], time.monotonic()
            feed.reader = types.SimpleNamespace(join=lambda t: None, is_alive=lambda: False)
            feed.proc = types.SimpleNamespace(wait=lambda: 0, stdout=io.BytesIO())
            return feed.take()

        with mac({}) as m:
            self.assertTrue(answer("1:2"))
            (m.root / "manifest.tsv").write_bytes(b"mine\t1\t1\r\n")
            with self.assertRaises(sync.Offline):
                answer("9:9")
            self.assertEqual((m.root / "manifest.tsv").read_bytes(), b"mine\t1\t1\r\n")
            self.assertIn(sync.STRANGER, sync.warnings())
            self.assertTrue(answer("1:2"))  # the right one is back
            self.assertNotIn(sync.STRANGER, sync.warnings())

    def test_finish_asks_which_media_folder_the_pc_has(self):
        with mac({CLIP: (b"a", 1)}, [SHOOT]) as m, patch.object(sync, "require_closed", lambda: None):
            (m.root / "projects.txt").write_text(SHOOT + "\n")
            m.sync()
            m.sync(121)
            (m.root / "library.txt").write_text("1:2")

            def unreachable():
                raise subprocess.CalledProcessError(1, "ssh")

            for answer, why in ((lambda: "9:9", "not the one this Mac"), (lambda: None, "Could not check"),
                                (unreachable, "Could not check")):
                with patch.object(sync, "windows_library", answer), self.assertRaisesRegex(ValueError, why):
                    sync.manage("--finish", SHOOT)
                self.assertTrue(m.cached(CLIP).exists())
            self.assertEqual((m.root / "stranger.txt").read_text(), "9:9")

    def test_another_computer_under_the_shares_name_is_reported_not_unmounted(self):
        for reachable in (True, False):
            with mac({}) as m, patch.multiple(sync, server=lambda: "NAS2", ADDRESS="100.64.0.10",
                                              REMOTE="/Volumes/Media", sharing=lambda *a, **k: reachable,
                                              resolve_open=lambda: True, same_server=lambda *a: False,
                                              pc_names=lambda: ["studio"]), \
                    patch.object(sync.subprocess, "run") as run:
                self.assertTrue(MOUNT())
                run.assert_not_called()
                self.assertIn("connected from NAS2", " ".join(sync.warnings()))
                with patch.object(sync, "server", lambda: "100.64.0.10"):
                    MOUNT()
                self.assertFalse((m.root / "othershare.txt").exists())

    def test_the_server_is_recognised_by_name_address_or_tailscale(self):
        table = {"studio-pc": "10.0.0.5", "studio-pc.local": "10.0.0.5", "other.local": "10.0.0.9"}

        def lookup(name, *a):
            if name not in table and not name[-1].isdigit():
                raise OSError
            return [(None, None, None, None, (table.get(name, name), 445))]

        with patch.object(sync.socket, "getaddrinfo", lookup), patch.object(sync, "peer_address", lambda a: "192.168.1.7"):
            for mounted in ("Studio-PC._smb._tcp.local", "studio-pc", "10.0.0.5", "192.168.1.7", "alias"):
                self.assertEqual(sync.same_server(mounted, "studio-pc.local", "alias"), True, mounted)
            for mounted in ("other.local", "10.0.0.9", "unknown"):
                self.assertFalse(sync.same_server(mounted, "studio-pc.local", "alias"), mounted)

    def test_a_lan_mount_never_warns_when_the_pc_confirms_it_or_cannot_be_asked(self):
        for names in (["studio", "192.168.1.9"], None):
            with mac({}) as m, patch.multiple(sync, server=lambda: "192.168.1.9", ADDRESS="100.64.0.10",
                                              sharing=lambda *a, **k: True, peer_address=lambda a: None,
                                              pc_names=lambda: names):
                self.assertTrue(MOUNT())
                self.assertFalse((m.root / "othershare.txt").exists())

    def test_cards_imported_before_the_folders_are_confirmed_stay_pinned(self):
        first, second = "projects/video/Wedding", "projects/video/Trip"
        with mac({"projects/video/2026/Cars/C1.MP4": (b"a", 1), f"{first}/a6400footage/x.MP4": (b"b", 1)}) as m, \
                patch.object(sync, "LEVELS", {}), patch.dict(sync.PREF, cache_new=False):
            (m.root / "fresh.txt").write_text("")
            put(m.farm / first / "a6400footage/x.MP4", b"b")  # uploaded, so no longer in imports.txt
            put(m.farm / second / "a6400footage/y.MP4", b"c")
            (m.root / "imports.txt").write_text(f"{second}/a6400footage/y.MP4\n")
            with patch.object(sync, "CONFIRMED", frozenset({"projects/video/2026", first.casefold()})):
                m.sync()
            self.assertEqual(sync.read_set(m.pins), {first, second})

    def test_a_missing_identity_never_counts_as_the_same(self):
        with mac({}) as m:
            sync.same_library(None)  # nothing stored yet
            sync.same_library("1:2")
            with self.assertRaises(sync.Offline):
                sync.same_library(None)
            self.assertFalse((m.root / "stranger.txt").exists())
            self.assertEqual((m.root / "library.txt").read_text(), "1:2")

    def test_a_brand_new_mac_groups_nothing_until_the_folders_are_confirmed(self):
        old = "projects/video/2026/Cars/C1.MP4"
        with mac({old: (b"a", 1), "projects/video/Flat/x.MP4": (b"b", 1)}) as m, patch.object(sync, "LEVELS", {}):
            (m.root / "fresh.txt").write_text("")
            m.sync()
            m.sync(121)
            self.assertFalse((m.root / "projects.txt").exists())
            self.assertEqual(sync.read_set(m.pins), set())
            self.assertTrue((m.root / "fresh.txt").exists())
            with patch.object(sync, "CONFIRMED", frozenset({"projects/video/2026"})):
                m.sync()
            self.assertFalse((m.root / "fresh.txt").exists())
            self.assertEqual(sync.read_set(m.root / "projects.txt"), {"projects/video/2026", "projects/video/Flat"})
            self.assertEqual(sync.read_set(m.pins), set())  # the archive stays on the PC

    def test_finish_never_reaches_into_a_project_inside_the_folder(self):
        deep = f"{SHOOT}/day2"
        with mac({CLIP: (b"a", 1), f"{deep}/C2.MP4": (b"b", 1)}, [SHOOT]) as m, \
                patch.object(sync, "require_closed", lambda: None), contextlib.redirect_stdout(io.StringIO()):
            (m.root / "projects.txt").write_text(SHOOT + "\n")
            m.sync()
            m.sync(121)
            with patch.object(sync, "PROJECTS", frozenset({sync.fold(deep)})):
                with self.assertRaisesRegex(ValueError, "Choose a known project"):
                    sync.manage("--finish", SHOOT)  # no longer a project of its own
            with patch.object(sync, "PROJECTS", frozenset(map(sync.fold, (SHOOT, deep)))):
                sync.manage("--finish", SHOOT)
            self.assertFalse(m.cached(CLIP).exists())
            self.assertTrue(m.cached(f"{deep}/C2.MP4").exists())

    def test_audio_library_is_kept_here_and_still_uploads(self):
        with shared({"audio/a.wav": (b"a", 1), "other/b.wav": (b"b", 1)}) as m, patch.object(sync, "KEEP", ("audio/",)):
            (m.farm / "audio").symlink_to("/Volumes/Media/audio")
            m.sync()
            self.assertEqual(m.sent, [])  # new files wait for their second look
            m.sync(121)
            self.assertEqual((m.farm / "audio/a.wav").read_bytes(), b"a")
            self.assertTrue((m.farm / "other").is_symlink())
            put(m.farm / "audio/new.wav", b"new")
            m.sync()
            self.assertEqual(tree(m.pc), {"audio/new.wav": b"new"})


real = sync.ThreadPoolExecutor

if __name__ == "__main__":
    unittest.main()
