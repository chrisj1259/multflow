"""Card import and setup on a Windows editing computer: python -X utf8 -m unittest discover -s windows-editor

Drives are never read, written or ejected: the card is a folder, and the ejecting calls are faked.
"""
import atexit
import contextlib
import importlib.util
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parent.parent / "mac" / "card-import.py"
CLIP = "Night market é [1].MP4"
PROJECT = "projects/video/Night market"

# Runs card-import.py as the app does, with the card list, the storage computer and the share stood in for.
DRIVER = r'''
import base64, importlib.util, json, os, re, subprocess, sys, time
spec = importlib.util.spec_from_file_location("card", os.environ["MF_SCRIPT"])
card = importlib.util.module_from_spec(spec)
spec.loader.exec_module(card)
sync, media = card.sync, os.environ["MF_MEDIA"]
assert sync.FARM.startswith(os.environ["USERPROFILE"]) and str(sync.CONFIG).startswith(os.environ["LOCALAPPDATA"])
share = os.environ.get("MF_SHARE") or "\\\\localhost\\" + media[0] + "$" + media[2:]
card.volumes = lambda: json.loads(os.environ["MF_CARDS"])
card.unc = lambda q: share
card.kickstart = lambda: open(os.environ["MF_KICKED"], "a").write("asked\n")
if os.environ.get("MF_GATE"):  # hold the copy at its first progress line, so a cancel surely arrives in the middle
    emit, held = card.emit, []
    def gated(answer):
        emit(answer)
        if "done" in answer and not held:
            held.append(True)
            for _ in range(200):
                time.sleep(0.1)
    card.emit = gated

def local(command):
    script = re.search(r"b64decode\('(.*)'\)", command)
    return [sys.executable, "-I", "-X", "utf8", "-c", base64.b64decode(script[1]).decode()] if script else ["cmd", "/c", command]

card.remote = lambda target, command, data="", timeout=15: subprocess.run(
    local(command), input=data, capture_output=True, text=True, encoding="utf-8", timeout=timeout)
configure = sync.configure
def configured():
    configure()
    sync.REMOTE, sync.PC = share, "x:" + media.replace("\\", "/") + "/"
sync.configure = configured

try:
    if sys.argv[1:] == ["SYNC"]:  # one pass of the sync, which sends what was imported
        configured()
        sync.ssh, sync.QUIET, sync.SETTLE, sync.RESERVE = lambda opts, command: local(command), -1, 0, 0
        sync.lan, sync.resolve_open, sync.require_closed = lambda: None, lambda: False, lambda: None
        feed = sync.Feed()
        feed.ask(0)
        feed.take()
        sync.sync(feed)
        feed.close()
    else:
        card.main(sys.argv[1:])
except (OSError, ValueError, subprocess.SubprocessError) as e:
    sys.exit(str(e))
'''

if os.name == "nt":
    if not sys.flags.utf8_mode:
        raise SystemExit("Run with python -X utf8")
    # %TEMP% can be a short 8.3 name, which would not compare equal to what links answer.
    SAFE = Path(tempfile.mkdtemp(prefix="multflow-import-")).resolve()
    atexit.register(shutil.rmtree, SAFE, True)
    # Python ignores HOME on Windows. Nothing below may reach this computer's real folders.
    ENV = {"USERPROFILE": str(SAFE / "home"), "LOCALAPPDATA": str(SAFE / "local"), "APPDATA": str(SAFE / "roaming")}
    os.environ.update(ENV)
    spec = importlib.util.spec_from_file_location("card", SCRIPT)
    card = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(card)
    sync = card.sync
    for found in (sync.FARM, sync.CONFIG, sync.CACHE, sync.LOG, sync.PREFS):
        assert SAFE in Path(found).parents, f"{found} is outside the temporary folder"
    (SAFE / "driver.py").write_text(DRIVER)


def put(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@unittest.skipUnless(os.name == "nt", "Windows only")
class WindowsImportTest(unittest.TestCase):
    def setUp(self):
        for folder in ENV.values():
            shutil.rmtree(folder, ignore_errors=True)
            self.assertFalse(os.path.exists(folder))
        root = Path(tempfile.mkdtemp(dir=SAFE))
        self.media, self.card = root / "media", root / "Card ü [1]"
        self.media.mkdir()
        self.farm, self.app = Path(sync.FARM), sync.CONFIG.parent
        self.form = {"host": "localhost", "login": "", "address": "localhost", "root": self.media.as_posix(),
                     "share": "ResolveMedia", "user": "resolvemedia"}
        put(self.media / "projects/video/clients/Harbor detail/a.mp4", b"a" * 10)
        self.publish()

    def publish(self):
        lines = [f"{p.relative_to(self.media).as_posix()}\t{p.stat().st_size}\t{p.stat().st_mtime_ns // 100 + card.EPOCH}"
                 for p in sorted(self.media.rglob("*")) if p.is_file() and not p.name.startswith(".")]
        (self.media / ".manifest.tsv").write_text("".join(x + "\n" for x in lines), encoding="utf-8", newline="\n")

    def card_state(self):
        return {p.relative_to(self.card).as_posix(): (p.read_bytes(), p.stat().st_mtime_ns)
                for p in self.card.rglob("*") if p.is_file()}

    def start(self, *args, **extra):
        env = {**os.environ, **ENV, "MF_SCRIPT": str(SCRIPT), "MF_MEDIA": str(self.media),
               "MF_CARDS": json.dumps([str(self.card)]), "MF_KICKED": str(self.media.parent / "kicked"), **extra}
        return subprocess.Popen([sys.executable, "-I", "-X", "utf8", str(SAFE / "driver.py"), *args], env=env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                encoding="utf-8")

    def run_it(self, *args, send=None):
        with self.start(*args) as p:
            out, err = p.communicate("" if send is None else json.dumps(send, ensure_ascii=False) + "\n", 120)
        return p.returncode, [json.loads(x) for x in out.splitlines() if x.startswith("{")], err.strip()

    def ok(self, *args, send=None):
        code, out, err = self.run_it(*args, send=send)
        self.assertEqual(code, 0, err)
        return out

    def connected(self):
        self.ok("--connect", send=self.form)
        shutil.copy(self.media / ".manifest.tsv", self.app / "manifest.tsv")

    def request(self):
        [found] = self.ok("--cards")[0]["cards"]
        return {"path": found["path"], "id": found["id"], "name": "cam", "folder": "camfootage", "project": PROJECT}

    def test_first_run(self):
        self.assertFalse(self.ok("--connection")[0]["configured"])
        steps = self.ok("--test-connection", send=self.form)
        self.assertEqual([(s["step"], s["ok"]) for s in steps],
                         [(n, True) for n in ("reach", "login", "tools", "folder", "share", "proxies")], steps)
        self.assertFalse(sync.CONFIG.exists())
        self.assertEqual(self.ok("--connect", send=self.form), [{"ok": True}])
        self.assertEqual((self.media.parent / "kicked").read_text(), "asked\n")  # the first file list is asked for
        self.assertTrue((self.app / "fresh.txt").exists())
        self.assertEqual(card.unc(self.form), "\\\\localhost\\ResolveMedia")
        saved = json.loads(sync.CONFIG.read_text(encoding="utf-8"))
        self.assertEqual(saved["mappings"], {"~/ResolveLocal": self.form["root"].replace("/", "\\")})
        self.assertTrue(self.ok("--connection")[0]["configured"])
        self.assertEqual(self.ok("--folders"), [{"ready": False, "folders": []}])
        sync.CONFIG.write_text(sync.CONFIG.read_text(encoding="utf-8"), encoding="utf-8-sig")  # Notepad's BOM
        self.assertEqual(self.ok("--settings", send={"card_action": "import"}), [{"ok": True}])
        self.assertEqual(self.ok("--config")[0]["settings"]["card_action"], "import")
        shutil.copy(self.media / ".manifest.tsv", self.app / "manifest.tsv")
        self.assertEqual([f["path"] for f in self.ok("--folders")[0]["folders"]], ["projects/video/clients"])
        mark = {"projects": ["projects/video/clients/Harbor detail"], "confirmed": ["projects/video/clients"]}
        self.assertEqual(self.ok("--mark-projects", send=mark), [{"ok": True}])
        self.assertEqual(self.ok("--folders")[0]["folders"], [])
        chosen = json.loads(sync.CONFIG.read_text(encoding="utf-8-sig"))
        self.assertEqual((chosen["projects"], chosen["confirmed"]), (mark["projects"], mark["confirmed"]))

    def test_import_then_again_then_upload(self):
        self.connected()
        data = os.urandom(5 << 20)  # holds \n bytes a text-mode open would rewrite
        put(self.card / "DCIM/100MSDCF" / CLIP, data)
        put(self.card / "$RECYCLE.BIN/deleted.MP4", b"gone")
        cards = self.ok("--cards")[0]
        self.assertEqual((cards["cards"][0]["count"], cards["cards"][0]["new_count"], cards["share"]),
                         (1, 1, self.media.name))
        request, untouched = self.request(), self.card_state()
        out = self.ok("--import", send=request)
        self.assertEqual((out[-1]["copied"], out[-1]["skipped"]), (1, 0), out)
        self.assertEqual(out[0]["file"], CLIP)
        rel = f"{PROJECT}/camfootage/{CLIP}"
        self.assertEqual((self.farm / rel).read_bytes(), data)
        self.assertEqual((self.app / "imports.txt").read_text(encoding="utf-8").splitlines(), [rel])
        again = self.ok("--import", send=request)[-1]
        self.assertEqual((again["copied"], again["skipped"]), (0, 1))
        self.assertEqual(self.ok("--cards")[0]["cards"][0]["new_count"], 0)
        self.assertEqual(self.card_state(), untouched)  # bytes and times
        self.assertEqual(self.ok("--upload"), [{"files": 1, "bytes": len(data)}])
        self.ok("SYNC")
        self.assertEqual((self.media / rel).read_bytes(), data)
        self.assertEqual(list(sync.uploads()), [rel])  # with / only
        self.assertEqual(self.ok("--upload"), [{"files": 0, "bytes": 0}])

    def test_import_into_a_linked_shoot(self):
        """A second card for a shoot whose files are still links to the share."""
        shoot = self.media / PROJECT
        old = {"camfootage/old.MP4": b"o" * 20, "camfootage/takes/two.MP4": b"2" * 30, "audio/s.wav": b"s" * 40}
        for rel, data in old.items():
            put(shoot / rel, data)
        self.publish()
        self.connected()
        sync.CONFIG.write_text(json.dumps({**json.loads(sync.CONFIG.read_text(encoding="utf-8")),
                                           "projects": [PROJECT]}), encoding="utf-8")
        put(self.app / "projects.txt", (PROJECT + "\n").encode())
        put(self.app / "pins.txt", (PROJECT + "\n").encode())  # or the import calls it finished
        (self.farm / "projects/video").mkdir(parents=True)
        os.symlink(str(shoot), self.farm / PROJECT, target_is_directory=True)
        put(self.card / "DCIM/100MSDCF/new.MP4", b"n" * 50)
        # With the share away Windows cannot look at what a link leads to, so the import has to say folder or file.
        away = "\\\\localhost\\no-such-share-here"
        request = self.request()
        with self.start("--import", MF_SHARE=away) as p:
            out, err = p.communicate(json.dumps(request) + "\n", 90)
        self.assertEqual(p.returncode, 0, err)
        farm, links = self.farm / PROJECT, (("audio", True), ("camfootage/takes", True), ("camfootage/old.MP4", False))
        self.assertFalse((farm / "camfootage").is_symlink())
        self.assertFalse((farm / "camfootage/new.MP4").is_symlink())
        for rel, folder in links:
            self.assertEqual(bool(os.lstat(farm / rel).st_file_attributes & 0x10), folder, rel)  # the link's kind
            target = os.readlink(farm / rel).replace("\\\\?\\UNC\\", "\\\\")
            self.assertEqual(os.path.normcase(target), os.path.normcase(os.path.join(away, PROJECT, rel)))
        self.assertFalse((shoot / "camfootage/new.MP4").exists())  # only the sync sends it

        def intact():
            for rel, data in old.items():
                self.assertEqual((farm / rel).read_bytes(), data, rel)
                self.assertEqual((shoot / rel).read_bytes(), data, rel)
            for rel, folder in links:
                self.assertTrue((farm / rel).is_symlink(), rel)
                self.assertEqual(bool(os.lstat(farm / rel).st_file_attributes & 0x10), folder, rel)

        (self.app / "pins.txt").unlink()  # or the pass would start caching the shoot
        self.ok("SYNC")  # the share is back
        self.assertEqual((shoot / "camfootage/new.MP4").read_bytes(), b"n" * 50)
        intact()

    def test_cancel_leaves_no_half_file(self):
        self.connected()
        data = os.urandom(10 << 20)  # more than one block, so the first progress line comes mid-copy
        put(self.card / "DCIM/100MSDCF" / CLIP, data)
        request, untouched = self.request(), self.card_state()
        with self.start("--import", MF_GATE="1") as p:
            try:
                p.stdin.write(json.dumps(request) + "\n")
                p.stdin.flush()
                first = json.loads(p.stdout.readline())
                p.stdin.write("cancel\n")
                p.stdin.flush()
                self.assertEqual(p.wait(60), 1)
                err = p.stderr.read()
            finally:
                p.kill()
        self.assertLess(first["done"], first["total"])
        self.assertIn("Import cancelled. 0 of 1 files were copied.", err)
        self.assertEqual([x.name for x in self.farm.rglob("*") if x.is_file()], [])
        self.assertEqual(sync.read_set(self.app / "imports.txt"), set())
        self.assertNotIn(PROJECT, json.loads(sync.CONFIG.read_text(encoding="utf-8-sig")).get("projects", []))
        with self.start("--import") as p:  # the app keeps its end open: the import must still end by itself
            try:
                p.stdin.write(json.dumps(request) + "\n")
                p.stdin.flush()
                self.assertEqual(p.wait(60), 0, p.stderr.read())
            finally:
                p.kill()
        self.assertEqual((self.farm / PROJECT / "camfootage" / CLIP).read_bytes(), data)
        self.assertEqual(self.card_state(), untouched)

    def test_usb_answer(self):
        """STORAGE_DEVICE_DESCRIPTOR as Windows documents it, with the bus type at byte 28: 7 is USB, 11 SATA."""
        def answer(bus):
            return struct.pack("<II4B4III", 40, 40, 0, 0, 1, 0, 0, 0, 0, 0, bus, 0)

        opened, asked = [], []

        def open_volume(letter, access=0):
            opened.append((letter, access))
            return contextlib.nullcontext(1)

        for bus, usb in ((7, True), (11, False), (17, False)):
            def ioctl(handle, code, data=b"", size=0):
                asked.append((code, data))
                return answer(bus)

            with patch.object(card, "open_volume", open_volume), patch.object(card, "ioctl", ioctl):
                self.assertEqual(card.on_usb("E"), usb, bus)
        self.assertEqual(opened[0], ("E", 0))  # no rights asked for: the app is not elevated
        self.assertEqual(asked[0], (0x2D1400, bytes(12)))

    def test_developer_mode_off(self):
        steps = []
        listed = [(self.media / ".manifest.tsv").stat().st_size, (self.media / ".manifest.tsv").stat().st_mtime]
        with patch.object(card, "unc", lambda q: str(self.media)), \
                patch.object(card.os, "symlink", side_effect=OSError(0, "not held", None, 1314)):
            card.windows_share(self.form, listed, lambda *a: steps.append(a))
        self.assertEqual((steps[0][1], steps[0][3]), (False, "start ms-settings:developers"))

    def test_kickstart_and_note(self):
        ran = []
        with patch.object(card.subprocess, "run", lambda command, **kw: ran.append(command)):
            card.kickstart()
        self.assertEqual(ran, [["schtasks", "/Run", "/TN", "multflow sync"]])
        ran.clear()
        with patch.object(sync, "__file__", str(self.media / "resolve-proxy-sync.py")), \
                patch.object(sync.subprocess, "Popen", lambda command, **kw: ran.append(command)):
            sync.notify("Ready")
            self.assertEqual(ran, [])
            put(self.media / "multflow.exe", b"")
            sync.notify("Ready")
        self.assertEqual(ran, [[str(self.media / "multflow.exe"), "--note", "Ready"]])

    def test_only_removable_and_usb_drives_are_cards(self):
        class Kernel:
            def SetErrorMode(self, mode):
                pass

            def GetLogicalDrives(self):
                return sum(1 << (ord(x) - 65) for x in "CDEFGZ")

            def GetDriveTypeW(self, root):
                return {"C": 3, "D": 3, "E": 2, "F": 3, "G": 2, "Z": 4}[root[0]]

        with patch.object(card, "KERNEL", Kernel()), patch.object(card, "on_usb", lambda x: x in "CF"), \
                patch.object(card, "volume_info", lambda root: None if root[0] == "G" else ("", "1A2B-3C4D")):
            self.assertEqual(card.windows_volumes(), ["E:\\", "F:\\"])
            self.assertEqual(card.identify("E:\\"), "volume:1A2B-3C4D")

    def test_eject_calls(self):
        calls, refuse = [], []

        opened, sent = [], []

        def ioctl(handle, code, data=b"", size=0):
            if code in refuse:
                raise OSError("busy")
            calls.append(code)
            sent.append(data)

        def open_volume(letter, access=0):
            opened.append((letter, access))
            return contextlib.nullcontext(1)

        with patch.object(card, "volumes", lambda: ["E:\\", "F:\\"]), patch.object(card, "identify", lambda p: "volume:CARD"), \
                patch.object(card, "open_volume", open_volume), \
                patch.object(card, "ioctl", ioctl), patch.object(card.time, "sleep", lambda s: None):
            card.eject({"path": "F:\\", "id": "volume:CARD"})
            self.assertEqual(opened, [("F", 0xC0000000)])  # the letter asked for, no other
            self.assertEqual(calls, [0x90018, 0x90020, 0x2D4804, 0x2D4808])
            self.assertEqual(sent, [b"", b"", b"\0", b""])
            calls.clear()
            with self.assertRaisesRegex(ValueError, "no longer connected"):
                card.eject({"path": "E:\\", "id": "volume:OTHER"})
            refuse.append(0x90018)
            with self.assertRaisesRegex(ValueError, "in use"):
                card.eject({"path": "E:\\", "id": "volume:CARD"})
            self.assertEqual(calls, [])

    def test_eject_without_administrator_rights(self):
        ran, there, clock = [], ["E:\\"], [0]

        def refused(letter, access=0, error=5):
            raise OSError(0, "refused", None, error)

        def run(command, **kw):
            ran.append(command)
            if gone:
                there.clear()

        def sleep(seconds):
            clock[0] += seconds

        request = {"path": "E:\\", "id": "volume:CARD"}
        with patch.object(card, "volumes", lambda: list(there)), patch.object(card, "identify", lambda p: "volume:CARD"), \
                patch.object(card, "open_volume", refused), patch.object(card.subprocess, "run", run), \
                patch.object(card.time, "sleep", sleep), patch.object(card.time, "monotonic", lambda: clock[0]):
            gone = True
            card.eject(request)
            self.assertEqual(ran[0][:4], ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command"])
            self.assertIn("ParseName('E:\\').InvokeVerb('Eject')", ran[0][4])
            gone, there[:] = False, ["E:\\"]
            with self.assertRaisesRegex(ValueError, "in use"):
                card.eject(request)
            self.assertGreaterEqual(clock[0], 10)
            ran.clear()
            with patch.object(card, "open_volume", lambda letter, access=0: refused(letter, error=21)), \
                    self.assertRaisesRegex(ValueError, "could not eject"):
                card.eject(request)
            self.assertEqual(ran, [])


if __name__ == "__main__":
    unittest.main()
