import atexit
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
# No test may reach this Mac's real settings, state or log.
HOME = os.path.realpath(tempfile.mkdtemp(prefix="multflow-storage-test-"))
atexit.register(shutil.rmtree, HOME, True)
os.environ["HOME"] = HOME


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


job = load("proxyjob", HERE / "proxyjob.py")
sync = load("sync", HERE.parent / "mac/resolve-proxy-sync.py")
job.PASS_SECONDS = 0
TOOLS = {n: shutil.which(n, path="/opt/homebrew/bin:/usr/local/bin") for n in ("ffmpeg", "ffprobe", "zstd")}
OLD = time.time() - 3600


def age(path, seconds=3600):
    os.utime(path, (time.time() - seconds,) * 2)


class Box(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp(dir=HOME))
        self.root, self.backups = base / "media", base / "backups"
        self.video = self.root / "projects/video"
        self.video.mkdir(parents=True)
        self.backups.mkdir()
        job.STATE, job.LOG = base / "state", base / "log"
        job.STATE.mkdir()
        self.job = job.Job({"root": str(self.root), "share": "ResolveMedia", "backups": [str(self.backups)],
                            "tools": TOOLS})

    def put(self, rel, data=b"x", old=True):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if old:
            age(path)
        return path

    def listed(self):
        return sync.parse((self.root / ".manifest.tsv").read_bytes())[0]

    def log(self):
        return job.LOG.read_text() if job.LOG.exists() else ""


class Files(Box):
    def test_list_leaves_out_names_that_would_break_it(self):
        self.put("projects/video/a/C1.MP4", b"abc")
        for rel in ("projects/Icon\r", "projects/two\nlines.mp4", "projects/x\u2028y", "projects/t\tab",
                    ".Trashes/gone.mp4", "projects/.hidden", "CacheClip/c", "projects/half.part"):
            self.put(rel)
        os.symlink(self.root / "projects/video/a/C1.MP4", self.root / "link.mp4")
        self.job.run()
        self.assertEqual(self.listed(), {"projects/video/a/C1.MP4": 3})
        s = os.stat(self.video / "a/C1.MP4")
        row = f"projects/video/a/C1.MP4\t3\t{s.st_mtime_ns // 100 + 621355968000000000}\r\n"
        self.assertEqual((self.root / ".manifest.tsv").read_bytes(), row.encode())
        self.job.run()
        self.assertEqual(self.log().count("lines.mp4"), 1)
        self.assertNotIn("Icon", self.log())
        self.assertTrue(job.bad_name("not\udcffutf8"))

    def test_empty_library_and_later_changes(self):
        self.job.run()
        manifest = self.root / ".manifest.tsv"
        self.assertEqual(manifest.read_bytes(), b"\r\n")
        self.assertEqual(self.listed(), {})
        self.assertEqual((self.root / ".activity").read_text(), "idle 0")
        age(manifest)
        age(self.root / ".activity")
        stamp = manifest.stat().st_mtime_ns
        self.job.published = float("-inf")
        self.job.run()
        self.assertEqual(manifest.stat().st_mtime_ns, stamp)   # nothing new
        self.assertLess(time.time() - (self.root / ".activity").stat().st_mtime, 60)
        added = self.put("assets/a.wav")
        later = time.time() + job.REFRESH
        with patch.object(job, "clock", lambda: later):
            self.job.run()
        self.assertEqual(list(self.listed()), ["assets/a.wav"])
        added.unlink()
        self.job.published = float("-inf")
        self.job.run()
        self.assertEqual(self.listed(), {})

    def baseline(self):
        self.put("projects/video/a/old.mp4")
        self.put("other/sub/kept.txt")
        self.job.run()
        self.put("projects/video/a/new.mp4")
        self.put("projects/video/b/new2.mp4")

    def state(self):
        return (self.root / ".manifest.tsv").read_bytes(), (job.STATE / "uploads.tsv").read_bytes()

    def test_unreadable_folder_keeps_the_old_files(self):
        self.baseline()
        before = self.state()
        for locked in (self.video / "b", self.root / "other/sub"):
            locked.chmod(0)
            self.addCleanup(locked.chmod, 0o755)
            self.job.published = float("-inf")
            job.serve(self.job, passes=2)
            if locked.name == "b":
                self.assertEqual(self.state(), before)
                self.assertEqual(self.log().count("pass failed"), 1)
                self.assertEqual((self.root / ".activity").read_text(), "idle 0")
            else:   # outside the video folder only the list is held back
                self.assertEqual((self.root / ".manifest.tsv").read_bytes(), before[0])
                self.assertEqual(self.log().count("not published"), 1)
            locked.chmod(0o755)

    def test_missing_root_is_not_created(self):
        self.baseline()
        before = self.state()
        away = self.root.with_name("away")
        self.root.rename(away)
        job.serve(self.job, passes=2)
        self.assertFalse(self.root.exists())
        self.assertEqual(self.log().count("pass failed"), 1)
        away.rename(self.root)
        self.assertEqual(self.state(), before)
        self.job.root = "/Volumes/multflow-not-here/media"
        with self.assertRaisesRegex(OSError, "not connected"):
            self.job.run()

    def test_root_vanishing_during_a_walk_writes_nothing(self):
        self.baseline()
        self.put("projects/video/a/more.mp4")
        (self.backups / "p/t").mkdir(parents=True)
        before = self.state()
        away, walk = self.root.with_name("away"), os.walk

        def unplugged(top, **kw):
            for found in walk(top, **kw):
                yield found
                self.root.rename(away)
                return

        for target in (self.job.scan_video, self.job.publish):
            with patch.object(job.os, "walk", unplugged):
                self.job.ident = self.job.root_id()
                with contextlib.suppress(OSError):
                    target()
            away.rename(self.root)
            self.assertEqual(self.state(), before)
        self.assertFalse((job.STATE / "seen-backups.txt").exists())

    def test_settings(self):
        config = job.HERE / "config.json"
        job.HERE.mkdir(parents=True, exist_ok=True)
        with patch.object(job, "STATE", job.HERE / "state"):
            for text, why in ((None, "is missing"), ("{ not json", "config.json"),
                              ('{"mediaRoot": "/Volumes"}', "full path"),
                              (json.dumps({"mediaRoot": str(self.root), "toolsFolder": "/nowhere"}), "not found")):
                config.unlink(missing_ok=True)
                if text:
                    config.write_text(text)
                with self.assertRaises(SystemExit) as stop:
                    job.main([])
                self.assertIn(why, str(stop.exception))
                self.assertFalse((job.HERE / "state").exists())
        config.unlink()

    @unittest.skipUnless(all(TOOLS.values()), "ffmpeg, ffprobe and zstd are needed: install.sh checks for them")
    def test_install(self):
        config = job.HERE / "config.json"
        fake = self.root.parent / "fake"
        fake.mkdir()
        # the first bootstrap fails, as it does while the old agent is still stopping
        (fake / "launchctl").write_text('#!/bin/sh\necho "$@" >> "$HOME/calls"\n'
                                        '[ $1 = bootout ] || [ $(grep -c bootstrap "$HOME/calls") -gt 1 ]\n')
        (fake / "launchctl").chmod(0o755)
        run = lambda: subprocess.run([str(HERE / "install.sh")], capture_output=True, text=True,
                                     env={"HOME": HOME, "PATH": f"{fake}:/usr/bin:/bin:/usr/sbin:/sbin"})
        result = run()
        self.assertIn("config.example.json", result.stderr)
        job.HERE.mkdir(parents=True, exist_ok=True)
        self.addCleanup(shutil.rmtree, job.HERE, True)
        config.write_text("{")
        self.assertNotEqual(run().returncode, 0)
        self.assertFalse(Path(HOME, "calls").exists())
        config.write_text(json.dumps({"mediaRoot": str(self.root)}))
        result = run()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([c.split()[0] for c in Path(HOME, "calls").read_text().splitlines()],
                         ["bootout", "bootstrap", "bootstrap"])
        plist = Path(HOME, "Library/LaunchAgents/local.multflow.proxyjob.plist")
        value = lambda key: subprocess.run(["plutil", "-extract", key, "raw", str(plist)],
                                           capture_output=True, text=True).stdout.strip()
        self.assertEqual(value("ProgramArguments.2"), str(job.HERE / "proxyjob.py"))
        self.assertTrue(os.access(job.HERE / "proxyjob.py", os.X_OK))
        self.assertEqual(value("KeepAlive"), "true")


@unittest.skipUnless(all(TOOLS.values()), "ffmpeg, ffprobe and zstd are needed for the encode tests")
class Encode(Box):
    def clip(self, rel, seconds=1, pixels="yuv420p", full=False):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([TOOLS["ffmpeg"], "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=d={seconds}:s=320x180:r=24",
                        "-f", "lavfi", "-i", f"sine=d={seconds}", "-pix_fmt", pixels, "-c:v", "libx264",
                        *(["-color_range", "pc"] if full else []), "-c:a", "aac", "-timecode", "01:02:03:04",
                        "-f", "mov", str(path)], check=True)
        age(path)
        return path

    def passes(self, n=2):
        for _ in range(n):
            self.job.run()

    def proxy(self, rel):
        return Path(job.proxy_of(str(self.root / rel)))

    def info(self, path, entry):
        return self.job.probe(str(path), "-select_streams", "v:0", "-show_entries", entry)[0]

    def test_new_clips_get_proxies(self):
        self.clip("projects/video/a/old.MP4")
        self.passes()
        self.assertFalse((self.video / "a/Proxy").exists())
        self.clip("projects/video/a/new.MP4", seconds=2)
        self.clip("projects/video/a/sony.MP4", pixels="yuv422p10le", full=True)
        self.passes(1)
        self.assertFalse((self.video / "a/Proxy").exists())
        self.passes(1)
        out = self.proxy("projects/video/a/new.MP4")
        self.assertEqual(self.info(out, "stream=width"), "1920")
        self.assertAlmostEqual(self.job.duration(str(out)), 2, delta=0.2)
        self.assertEqual(self.job.probe(str(out), "-show_entries", "stream_tags=timecode")[0], "01:02:03:04")
        self.assertEqual(self.info(self.proxy("projects/video/a/sony.MP4"), "stream=color_range"), "pc")
        self.assertIn("projects/video/a/Proxy/new.mov", self.listed())
        self.assertFalse(list(self.video.rglob("*.part")))
        # a changed source is redone
        self.clip("projects/video/a/new.MP4", seconds=3)
        self.passes()
        self.assertAlmostEqual(self.job.duration(str(out)), 3, delta=0.2)

    def test_files_being_written_wait(self):
        self.passes(1)
        path = self.clip("projects/video/a/open.MP4")
        out = self.proxy("projects/video/a/open.MP4")
        with open(path, "ab"):
            self.passes(3)
            self.assertFalse(out.exists())
        age(path, 5)
        self.passes()
        self.assertFalse(out.exists())
        age(path)
        self.passes()
        self.assertTrue(out.exists())

    def test_unwritable_folder_does_not_hold_up_the_others(self):
        self.passes(1)
        good = self.clip("projects/video/a/good.mov")
        bad = self.clip("projects/video/b/bad.mov")
        age(bad, 100)   # newest, so it is tried first
        bad.parent.chmod(0o555)
        self.addCleanup(bad.parent.chmod, 0o755)
        self.passes()
        self.assertTrue(Path(job.proxy_of(str(good))).exists())
        self.assertIn("projects/video/a/Proxy/good.mov", self.listed())
        self.assertEqual(self.job.clips[str(bad)][1], 1)

    def test_source_changed_while_encoding(self):
        self.passes(1)
        path = self.clip("projects/video/a/x.mov")
        out = self.proxy("projects/video/a/x.mov")

        def grows(src, part, activity):
            Path(part).write_bytes(b"half")
            with open(src, "ab") as f:
                f.write(b"\0" * 8)
            age(src, 120)

        with patch.object(self.job, "ffmpeg", grows):
            self.passes()
        self.assertFalse(out.exists())
        self.assertFalse(list(self.video.rglob("*.part")))
        self.assertIn("source changed", self.log())
        self.passes()
        self.assertTrue(out.exists())
        self.assertTrue(path.exists())

    def test_same_name_gets_no_proxy(self):
        self.passes(1)
        self.clip("projects/video/a/C1.MP4")
        self.clip("projects/video/a/c1.mxf")
        self.passes(3)
        self.assertFalse((self.video / "a/Proxy").exists())
        self.assertEqual(self.log().count("has the same name"), 2)

    def test_broken_clip_gets_three_spaced_tries(self):
        self.passes(1)
        self.put("projects/video/a/bad.mp4")
        now = [time.time()]
        tries = lambda: self.job.clips[str(self.video / "a/bad.mp4")][1]
        with patch.object(job, "clock", lambda: now[0]):
            self.passes(3)
            self.assertEqual(tries(), 1)
            now[0] += 61
            self.passes(2)
            self.assertEqual(tries(), 2)
            now[0] += 899
            self.passes(1)
            self.assertEqual(tries(), 2)
            now[0] += 2
            self.passes(2)
            self.assertEqual(tries(), 3)
        self.assertEqual(self.log().count("FAILED"), 1)
        self.assertEqual(self.log().count("gave up"), 1)
        self.assertFalse(list(self.video.rglob("*.part")))

    def test_timeline_backup(self):
        clips = [self.clip(f"clients/{n}.mov") for n in "abc"]
        self.clip("clients/Proxy/skip.mov")
        text = "\x01".join((f"{self.root}/clients/a.mov", "/Volumes/ResolveMedia/clients/b.mov",
                            "/Users/someone/ResolveLocal/clients/c.mov", f"{self.root}/clients/Proxy/skip.mov",
                            f"{self.root}/../outside.mov"))
        data = b"\0" * 8 + subprocess.run([TOOLS["zstd"], "-c"], input=text.encode(), capture_output=True,
                                          check=True).stdout
        folder = self.backups / "project/timeline"
        folder.mkdir(parents=True)
        (folder / "Timeline.1").write_bytes(data)
        age(folder / "Timeline.1", 60)
        (folder / ".DS_Store").write_bytes(b"newer")
        dry = job.Job({"root": str(self.root), "share": "ResolveMedia", "backups": [str(self.backups)],
                       "tools": TOOLS}, dry=True)
        with contextlib.redirect_stdout(io.StringIO()) as said:
            dry.run()
        self.assertEqual(said.getvalue().count("would make:"), 3)
        self.assertEqual(list(job.STATE.iterdir()), [])
        self.assertFalse((self.root / ".activity").exists())
        self.passes(1)   # read, and waiting for a second look: not seen yet
        self.assertFalse((job.STATE / "seen-backups.txt").exists())
        self.passes(1)
        for path in clips:
            self.assertTrue(Path(job.proxy_of(str(path))).exists(), path.name)
        self.assertIn("Timeline.1", (job.STATE / "seen-backups.txt").read_text())
        self.assertFalse(self.proxy("clients/Proxy/skip.mov").exists())

    def test_paths_from_a_windows_editor(self):
        def found(*paths):
            return [os.path.relpath(p, self.root) for p in self.job.paths_in("\x01".join(paths))]

        self.assertEqual(found("C:\\Users\\you\\ResolveLocal\\clients\\a.mov",
                               "d:/users/Some One/resolvelocal/clients/b.mov",
                               "C:\\Users\\you\\ResolveLocal/clients\\c.mov",
                               "\\\\editpc\\ResolveMedia\\clients\\d.mov",
                               "\\\\100.64.0.10\\resolvemedia\\clients\\e.mov"),
                         [f"clients/{n}.mov" for n in "abcde"])
        self.assertEqual(found("\\\\editpc\\Other\\a.mov", "C:\\Users\\you\\Videos\\a.mov", "D:\\Media\\a.mov",
                               "C:\\Users\\you\\ResolveLocal\\..\\outside.mov",
                               "\\\\editpc\\ResolveMedia\\clients\\Proxy\\a.mov"), [])
        # Mac forms keep a backslash, which can be part of a file name; a folder with these names deeper down stays
        self.assertEqual(found("/Volumes/ResolveMedia/clients/a\\b.mov",
                               f"{self.root}/sub/Users/x/ResolveLocal/c.mov"),
                         ["clients/a\\b.mov", "sub/Users/x/ResolveLocal/c.mov"])

    def test_folder(self):
        self.clip("projects/video/a/x.mov")
        self.job.run(str(self.video))
        self.assertTrue(self.proxy("projects/video/a/x.mov").exists())


if __name__ == "__main__":
    unittest.main()
