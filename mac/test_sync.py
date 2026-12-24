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
                            windows_stable=m.stable, resolve_open=lambda: False), \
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
                   {**good, "project_levels": {"clients": "2"}},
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


real = sync.ThreadPoolExecutor

if __name__ == "__main__":
    unittest.main()
