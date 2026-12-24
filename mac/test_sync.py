import base64
import contextlib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import types
import unittest
from unittest.mock import patch
import zlib

spec = importlib.util.spec_from_file_location("sync", Path(__file__).with_name("resolve-proxy-sync.py"))
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)
sync.PC, sync.ADDRESS, sync.REMOTE = "editpc:D:/media/", "100.64.0.10", "/Volumes/Media"
sync.LEVELS = {"clients": 2, "personal": 1}
EXAMPLE = Path(__file__).with_name("config.example.json")


FAIL = subprocess.CalledProcessError(1, "ssh")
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
                            windows_stable=m.stable, resolve_open=lambda: False,
                            notify=lambda text: None, MAPPINGS={}, mount=lambda: True,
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
                    patch.object(sync, "windows_hashes") as hashes:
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
            settings = Path(home, "Library/Application Support/FileFlow/config.json")
            settings.parent.mkdir(parents=True)
            settings.write_text(EXAMPLE.read_text())
            for args in ([], ["--finish", "x"]):
                result = subprocess.run(["/usr/bin/python3", "-I", sync.__file__, *args], env={"HOME": home},
                                        capture_output=True, text=True)
                self.assertIn("is a link", result.stderr)


    def test_settings_must_be_complete_and_plain(self):
        good = json.loads(EXAMPLE.read_text())
        with tempfile.TemporaryDirectory() as home:
            settings = Path(home, "Library/Application Support/FileFlow/config.json")
            settings.parent.mkdir(parents=True)
            command = ["/usr/bin/python3", "-I", sync.__file__]
            bad = [None, "{", "[]", {**good, "address": "nope"}, {**good, "root": "D:/a/../b"}, {**good, "root": "/x"},
                   {**good, "host": "-oProxyCommand=x"}, {**good, "share": "a/b"}, {**good, "user": 'a"b'},
                   {**good, "project_levels": {"clients": "2"}}, {**good, "keep_local": ["../x"]},
                   {**good, "mappings": ["x"]},
                   *({k: v for k, v in good.items() if k != gone} for gone in ("host", "address", "root", "share", "user"))]
            for value in bad:
                if value is not None:
                    settings.write_text(value if isinstance(value, str) else json.dumps(value))
                for args in ([], ["--finish", "x"], ["--active"]):
                    with self.subTest(value=value, args=args):
                        result = subprocess.run(command + args, env={"HOME": home}, capture_output=True, text=True)
                        self.assertEqual(result.returncode, 1)
                        self.assertEqual(result.stderr.count("\n"), 1, result.stderr)
                        self.assertFalse(Path(home, "ResolveLocal").exists())
            settings.write_text(json.dumps(good))
            self.assertEqual(subprocess.run(command + ["--active"], env={"HOME": home}).returncode, 0)

    def test_project_folders_follow_the_settings(self):
        for folder in ("projects/video/clients/A/Red Car", "projects/video/personal/Trip", "projects/video/Plain"):
            self.assertEqual(sync.project(folder + "/card/C1.MP4"), folder)
        with patch.object(sync, "LEVELS", {}):
            self.assertEqual(sync.project("projects/video/clients/A/C1.MP4"), "projects/video/clients")

    def test_install_replaces_an_agent_with_another_label(self):
        with tempfile.TemporaryDirectory() as home:
            home = os.path.realpath(home)
            settings = Path(home, "Library/Application Support/FileFlow/config.json")
            agents = Path(home, "Library/LaunchAgents")
            fake = Path(home, "fake")
            for folder in (settings.parent, agents, fake):
                folder.mkdir(parents=True)
            # the first bootstrap fails, as it does while the old agent is still stopping
            (fake / "launchctl").write_text('#!/bin/sh\necho "$@" >> "$HOME/calls"\n'
                                            '[ $1 = bootout ] || [ $(grep -c bootstrap "$HOME/calls") -gt 1 ]\n')
            (fake / "launchctl").chmod(0o755)
            old = Path(sync.__file__).with_name("local.fileflow.sync.plist").read_text()
            (agents / "old.plist").write_text(old.replace("local.fileflow.sync", "com.example.old"))
            (agents / "other.plist").write_text("<plist><dict/></plist>")
            run = lambda: subprocess.run([str(Path(sync.__file__).with_name("install-app.sh"))], capture_output=True,
                                         text=True, env={"HOME": home, "PATH": f"{fake}:/usr/bin:/bin:/usr/sbin:/sbin"})
            self.assertNotEqual(run().returncode, 0)  # no settings yet
            self.assertTrue((agents / "old.plist").exists())
            settings.write_text(EXAMPLE.read_text())
            (fake / "codesign").write_text("#!/bin/sh\nexit 1\n")
            (fake / "codesign").chmod(0o755)
            self.assertNotEqual(run().returncode, 0)  # a failed build leaves the running sync alone
            self.assertTrue((agents / "old.plist").exists())
            self.assertFalse(Path(home, "calls").exists())
            (fake / "codesign").unlink()
            result = run()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual({p.name for p in agents.iterdir()}, {"other.plist", "local.fileflow.sync.plist"})
            calls = Path(home, "calls").read_text().splitlines()
            self.assertIn("com.example.old", calls[0])
            self.assertTrue(calls[1].startswith("bootstrap") and len(calls) == 3)
            script = subprocess.run(["plutil", "-extract", "ProgramArguments.0", "raw",
                                     str(agents / "local.fileflow.sync.plist")], capture_output=True, text=True).stdout.strip()
            self.assertTrue(os.access(script, os.X_OK), script)


@contextlib.contextmanager
def shared(files=(), pins=()):
    """Like mac(), with the real upload code talking to a folder that plays the PC."""
    with mac({"readme.txt": (b"x", 1), **dict(files)}, pins) as m:
        m.pc, m.notes = m.root / "pc", []
        m.pc.mkdir()
        local = lambda opts, command: ["/bin/sh", "-c", command.replace("python -I", "/usr/bin/python3 -I", 1)]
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
            self.assertEqual(m.notes, [f"{len(names)} things need attention. Open FileFlow and choose Status."])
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
            self.assertEqual(m.notes, [])  # what was there before FileFlow is not news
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
            with patch.object(sync.subprocess, "run", side_effect=error):
                sync.notify("x")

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
