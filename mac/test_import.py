import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import tempfile
import types
import unittest
from unittest.mock import patch
import plistlib

import test_sync
from test_sync import SHOOT, put, shared, tree

sync = test_sync.sync
spec = importlib.util.spec_from_file_location("card", Path(__file__).with_name("card-import.py"))
card = importlib.util.module_from_spec(spec)
spec.loader.exec_module(card)
card.sync = sync  # the copy that shared() points at temporary folders

WHEN = 1700000000
DEST = SHOOT + "/a6400footage"
XML = b'<?xml version="1.0"?><NonRealTimeMeta><Device manufacturer="Sony" modelName="ILCE-6400"/></NonRealTimeMeta>'


def clip(path, data, when=WHEN):
    put(path, data)
    os.utime(path, (when, when))
    return path


def sony(volume):
    root = volume / "PRIVATE/M4ROOT"
    clip(root / "CLIP/C0001.MP4", b"first clip")
    clip(root / "CLIP/C0001M01.XML", XML)
    clip(root / "CLIP/._C0001.MP4", b"junk")
    clip(root / "THMBNL/C0001T01.JPG", b"thumb")
    clip(root / "SUB/C0001S03.MP4", b"proxy")
    clip(volume / "DCIM/100MSDCF/DSC1.ARW", b"raw photo")


def snapshot(folder):
    return {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in folder.rglob("*") if p.is_file()}


@contextlib.contextmanager
def env(files=(), pins=(), make=sony):
    with shared(files, pins) as m:
        m.card, m.share, m.out = m.root / "CARD", m.root / "share", []
        make(m.card)
        config = m.root / "config.json"
        config.write_text(json.dumps({"host": "editpc", "mappings": {}}))
        with patch.multiple(sync, CONFIG=config, REMOTE=str(m.share), LEVELS={"clients": 2, "personal": 1},
                            PROJECTS=frozenset()), \
                patch.multiple(card, volumes=lambda: [str(m.card)], emit=m.out.append, kickstart=lambda: None):
            yield m


def request(m, **changes):
    return {"path": str(m.card), "id": card.identify(m.card), "name": "a6400", "folder": "a6400footage",
            "project": SHOOT, "remember": False, **changes}


def run(m, **changes):
    card.run_import(request(m, **changes))
    return m.out[-1]


def names(m, folder=DEST):
    return sorted(os.listdir(m.farm / folder))


class CardTest(unittest.TestCase):
    def test_sony_dji_and_other_drives(self):
        with env() as m:
            dji, usb, odd = m.root / "Osmo", m.root / "Backup Disk", m.root / "My Card!"
            clip(dji / "DCIM/DJI_001/DJI_0001.MP4", b"dji")
            clip(dji / "DCIM/DJI_001/DJI_0001.LRF", b"low")
            clip(usb / "notes.txt", b"n")
            clip(odd / "DCIM/a.MOV", b"a")
            with patch.object(card, "volumes", lambda: [str(p) for p in (m.card, dji, usb, odd)]):
                answer = card.cards()
            a, b, c = answer["cards"]
            self.assertEqual((a["id"], a["name"], a["folder"], a["count"], a["saved"]),
                             ("sony:ILCE-6400", "a6400", "a6400footage", 2, False))
            self.assertEqual(a["bytes"], len(b"first clip") + len(b"raw photo"))
            self.assertEqual(a["other"], {".xml": 1, ".jpg": 1, ".mp4": 1})
            self.assertEqual((b["id"], b["name"], b["folder"], b["other"]), ("dji:Osmo", "DJI", "djifootage", {".lrf": 1}))
            self.assertEqual((c["id"], c["name"], c["folder"]), ("volume:My Card!", "mycard", "mycardfootage"))
            self.assertEqual(answer["others"], [{"path": str(usb), "name": "Backup Disk", "id": "volume:Backup Disk",
                                                  "icon": "drive"}])
            card.settings({"devices": {"volume:Backup Disk": {"name": "Stick", "folder": "stick"}}})
            with patch.object(card, "volumes", lambda: [str(usb)]):
                saved = card.cards()["cards"][0]
            self.assertEqual((saved["name"], saved["folder"], saved["saved"]), ("Stick", "stick", True))
            self.assertEqual(saved["icon"], "drive")

    def test_icons_and_settings_come_with_the_cards(self):
        with env() as m:
            answer = card.cards()
            self.assertEqual((answer["cards"][0]["icon"], answer["settings"]), ("mirrorless", sync.DEFAULTS))
            for ident, icon in (("sony:ILME-FX3", "cinema"), ("dji:Osmo", "action"), ("volume:x", "card"),
                                ("sony:ZV-E10", "card")):
                self.assertEqual(card.icon(ident, {}, "card"), icon)
            card.settings({"devices": {"sony:ILCE-6400": {"name": "A", "folder": "a", "icon": "drone"}}})
            self.assertEqual(card.cards()["cards"][0]["icon"], "drone")
            run(m, remember=True)
            self.assertEqual(card.config()["devices"]["sony:ILCE-6400"],
                             {"name": "a6400", "folder": "a6400footage", "icon": "drone"})
            with patch.object(card, "volumes", side_effect=AssertionError("looked at the drives")):
                setup = card.setup()
            self.assertEqual(sorted(setup), ["categories", "devices", "folders", "keep_local", "settings"])
            self.assertEqual(setup["devices"]["sony:ILCE-6400"]["icon"], "drone")

    def test_the_new_settings_are_checked(self):
        with env() as m:
            before = card.config()
            for bad in ({"menu_icon": "no"}, {"card_action": True}, {"notify_ready": 1}, {"shoot_gap_hours": True},
                        {"shoot_gap_hours": 25}, {"reserve_gb": 4}, {"reserve_gb": 30.0}, {"cache_new": "yes"},
                        {"keep_local": "audio"}, {"keep_local": ["a/b"]}, {"keep_local": ["(x)"]},
                        {"devices": {"d": {"name": "A", "folder": "a", "icon": "logo"}}},
                        {"devices": {"d": {"name": "A", "folder": "a", "other": 1}}}):
                with self.assertRaises(ValueError, msg=bad):
                    card.settings(bad)
            self.assertEqual(card.config(), before)
            good = {"menu_icon": "needed", "card_action": "none", "notify_ready": False, "shoot_gap_hours": 24,
                    "cache_new": False, "reserve_gb": 500, "slow_with_resolve": False, "keep_local": ["audio"]}
            card.settings(good)
            self.assertEqual(card.config(), {**before, **good})

    def test_a_new_project_can_be_imported_twice_without_caching_new_projects(self):
        # The PC already has sound in this project, so it is not new, yet the sync does not know it.
        with env({f"{SHOOT}/audio/a.wav": (b"a", 1)}) as m, patch.dict(sync.PREF, cache_new=False):
            m.publish()
            self.assertEqual(run(m)["copied"], 2)
            # Once the PC lists it, the sync knows it; it must not count as finished.
            (m.root / "projects.txt").write_text(SHOOT + "\n")
            self.assertEqual(card.projects(), ([SHOOT], []))
            self.assertEqual(run(m)["skipped"], 2)

    def test_a_damaged_device_entry_is_completed(self):
        with env() as m:
            m.root.joinpath("config.json").write_text(json.dumps(
                {"devices": {"sony:ILCE-6400": {"folder": 3}, "dji:x": "junk"}}))
            answer = card.cards()
            self.assertEqual(answer["devices"], card.setup()["devices"])
            self.assertEqual(answer["devices"]["sony:ILCE-6400"], {"name": "a6400", "folder": "a6400footage"})
            self.assertEqual(answer["devices"]["dji:x"], {"name": "DJI", "folder": "djifootage"})
            self.assertEqual(answer["cards"][0]["folder"], "a6400footage")

    def test_any_folder_can_be_chosen_as_the_project(self):
        deep = "projects/video/2026/cars/Coast drive"
        with env() as m, patch.object(sync, "LEVELS", {}):
            run(m, project=deep)
            self.assertEqual(card.config()["projects"], [deep])
            self.assertEqual(sync.project(deep + "/a6400footage/C0001.MP4"), deep)
            self.assertIn(deep, card.cards()["projects"])
            run(m, project=deep, all=True)  # again: registered once
            self.assertEqual(card.config()["projects"], [deep])
            run(m, project="projects/video/Plain", all=True)  # already a project: nothing to register
            self.assertEqual(card.config()["projects"], [deep])
            for bad, why in (("projects/video/2026/cars", "holds one"), (deep + "/inner", "inside another"),
                             ("projects/video/Plain/inner", "inside another"), ("projects/video", "inside projects/video"),
                             ("projects/video/a/Proxy", "cannot be used")):
                with self.assertRaisesRegex(ValueError, why, msg=bad):
                    run(m, project=bad, all=True)
            self.assertEqual(card.config()["projects"], [deep])
            with self.assertRaisesRegex(ValueError, "Unknown setting"):
                card.settings({"projects": []})

    def test_the_project_is_registered_before_anything_is_copied(self):
        deep, seen = "projects/video/2026/Deep", []
        with env() as m, patch.object(sync, "LEVELS", {}):
            copy = card.copy
            with patch.object(card, "copy", lambda *a: (seen.append(card.config().get("projects")), copy(*a))):
                run(m, project=deep)
        self.assertEqual(seen, [[deep]] * 2)

    def test_a_cancelled_import_that_copied_nothing_leaves_no_project(self):
        deep = "projects/video/2026/Deep"
        with env() as m, patch.object(sync, "LEVELS", {}), patch.dict(sync.PREF, cache_new=False):
            with patch.object(card, "copy", side_effect=card.Cancelled), \
                    self.assertRaisesRegex(ValueError, "cancelled"):
                run(m, project=deep)
            self.assertEqual((card.config()["projects"], sync.read_set(sync.PINS)), ([], set()))
            self.assertEqual(sync.PROJECTS, frozenset())
            real, calls = card.copy, []

            def second_fails(*a):
                calls.append(1)
                if len(calls) > 1:
                    raise card.Cancelled
                real(*a)

            with patch.object(card, "copy", second_fails), self.assertRaisesRegex(ValueError, "cancelled"):
                run(m, project=deep)
            self.assertEqual(card.config()["projects"], [deep])  # it holds a clip now

    def test_a_cancel_just_after_a_clip_appeared_keeps_its_project(self):
        deep = "projects/video/2026/Deep"
        with env() as m, patch.object(sync, "LEVELS", {}):
            real = card.publish

            def then_cancelled(*a):
                real(*a)
                raise card.Cancelled

            with patch.object(card, "publish", then_cancelled), self.assertRaisesRegex(ValueError, "cancelled"):
                run(m, project=deep)
            self.assertEqual(card.config()["projects"], [deep])

    def test_an_imported_top_folder_is_not_asked_about(self):
        with env() as m, patch.object(sync, "LEVELS", {}):
            run(m, project="projects/video/Wedding")
            run(m, project="projects/video/Wedding", all=True)
            self.assertEqual(card.config()["confirmed"], ["projects/video/Wedding"])
            self.assertEqual(card.folders()["folders"], [])

    def test_a_damaged_device_entry_can_be_saved_over(self):
        with env() as m:
            for damaged in ({"sony:ILCE-6400": "junk"}, "junk"):
                card.save_config(lambda c: {"devices": damaged})
                run(m, remember=True, all=True)
                self.assertEqual(card.config()["devices"]["sony:ILCE-6400"]["folder"], "a6400footage")
                card.save_config(lambda c: {"devices": damaged})
                card.settings({"devices": {"sony:ILCE-6400": {"name": "A", "folder": "a"}}})
                self.assertEqual(card.config()["devices"], {"sony:ILCE-6400": {"name": "A", "folder": "a"}})

    def test_a_camera_drive_that_cannot_be_read_is_named(self):
        with env() as m, patch.object(card, "scan", side_effect=PermissionError):
            answer = card.cards()
            self.assertEqual((answer["cards"], answer["unreadable"]), ([], ["CARD"]))

    def test_saving_keeps_unknown_fields_and_the_pc_spelling(self):
        with env({"Audio/a.wav": (b"a", 1)}) as m:
            m.publish()
            card.save_config(lambda c: {"devices": {"d": {"name": "a", "folder": "a", "note": "n", "icon": "card"},
                                                    "gone": {"name": "g", "folder": "g"}}})
            card.settings({"devices": {"d": {"name": "b", "folder": "b"}}, "keep_local": ["audio", "AUDIO", "new"]})
            self.assertEqual(card.config()["devices"], {"d": {"name": "b", "folder": "b", "note": "n"}})
            self.assertEqual(card.config()["keep_local"], ["Audio", "new"])
            with self.assertRaisesRegex(ValueError, "projects folder cannot"):
                card.settings({"keep_local": ["Projects"]})

    def test_levels_cannot_move_a_project_that_is_still_uploading(self):
        with env() as m:
            run(m)
            with self.assertRaisesRegex(ValueError, "Nothing was saved"):
                card.settings({"project_levels": {"personal": 2}})

    def test_a_name_the_pc_cannot_store_stops_before_copying(self):
        with env() as m:
            clip(m.card / "DCIM/100MSDCF/a:b.ARW", b"odd")
            with self.assertRaisesRegex(ValueError, 'named "a:b.ARW". Nothing was imported'):
                run(m)
            self.assertFalse((m.farm / DEST).exists())

    def test_network_and_internal_volumes_are_never_touched(self):
        table = ("/dev/disk3s1 on / (apfs, local)\n//u@h/S on /Volumes/Net (smbfs, nodev)\n"
                 "/dev/disk9s1 on /Volumes/Recovery (apfs, local, nobrowse)\n"
                 "/dev/disk4s1 on /Volumes/My (SD) (exfat, local, nodev)\n"
                 "/dev/disk5s1 on /Volumes/Inside (apfs, local, journaled)\n")
        asked = []

        def fake(command, **kw):
            if command == ["/sbin/mount"]:
                return types.SimpleNamespace(stdout=table)
            asked.append(command[-1])
            return types.SimpleNamespace(stdout=plistlib.dumps({"Internal": command[-1] == "/Volumes/Inside"}))

        with patch.object(card.subprocess, "run", fake):
            self.assertEqual(card.volumes(), ["/Volumes/My (SD)"])
        self.assertEqual(asked, ["/Volumes/My (SD)", "/Volumes/Inside"])

    def test_import_copies_and_leaves_the_card_alone(self):
        with env() as m:
            card.settings({"project_folders": ["audio", "exports/final"]})
            before = snapshot(m.card)
            last = run(m, remember=True)
            self.assertEqual((last["copied"], last["skipped"], last["project"]), (2, 0, SHOOT))
            self.assertEqual(tree(m.farm), {DEST + "/C0001.MP4": b"first clip", DEST + "/DSC1.ARW": b"raw photo"})
            self.assertEqual((m.farm / DEST / "C0001.MP4").stat().st_mtime, WHEN)
            self.assertTrue((m.farm / SHOOT / "exports/final").is_dir())
            self.assertEqual(snapshot(m.card), before)
            self.assertEqual(card.config()["devices"], {"sony:ILCE-6400": {"name": "a6400", "folder": "a6400footage"}})
            self.assertEqual(card.upload_total(), {"files": 2, "bytes": 19})
            self.assertTrue(all(set(x) == {"done", "total", "file"} and x["total"] == 19 for x in m.out[:-1]))

            again = run(m)
            self.assertEqual((again["copied"], again["skipped"]), (0, 2))
            self.assertEqual(names(m), ["C0001.MP4", "DSC1.ARW"])

    def test_the_line_is_in_imports_before_the_clip_appears(self):
        with env() as m:
            link, listed, seen = os.link, m.pins.with_name("imports.txt"), []

            def spy(part, final):
                rel = os.path.relpath(final, m.farm)
                seen.append((rel in sync.read_set(listed), os.path.exists(final), os.path.exists(part)))
                link(part, final)

            with patch.object(card.os, "link", spy):
                run(m)
            self.assertEqual(seen, [(True, False, True)] * 2)

            shutil.rmtree(m.farm / DEST)
            with patch.object(card.os, "link", side_effect=PermissionError(1, "no")), self.assertRaises(ValueError):
                run(m)
            self.assertEqual(sync.read_set(listed), set())
            self.assertEqual(names(m), [])

    def test_same_name_from_two_card_folders_keeps_both(self):
        def two(volume):
            clip(volume / "DCIM/100/C0001.MP4", b"one")
            clip(volume / "DCIM/101/C0001.MP4", b"two")

        with env(make=two) as m:
            self.assertEqual(run(m)["copied"], 2)
            self.assertEqual(tree(m.farm / DEST), {"C0001.MP4": b"one", "C0001 (2).MP4": b"two"})
            self.assertEqual(run(m)["skipped"], 2)
            (m.farm / DEST / "C0001 (2).MP4").unlink()  # as after a cancelled run
            self.assertEqual(run(m)["copied"], 1)
            self.assertEqual(tree(m.farm / DEST), {"C0001.MP4": b"one", "C0001 (2).MP4": b"two"})

    def test_a_partial_left_by_a_kill_never_rewrites_its_clip(self):
        with env() as m:
            kept = clip(m.farm / DEST / "C0001.MP4", b"yesterday")
            os.link(kept, kept.with_name(".C0001.MP4.part"))
            run(m)
            self.assertEqual(tree(m.farm / DEST),
                             {"C0001.MP4": b"yesterday", "C0001 (2).MP4": b"first clip", "DSC1.ARW": b"raw photo"})

    def test_names_taken_on_the_pc(self):
        ticks = WHEN * 10**7 + card.EPOCH
        with env({DEST + "/c0001.mp4": (b"someone elses", ticks), DEST + "/DSC1.ARW": (b"raw photo", ticks + 10**7)}) as m:
            m.publish()
            last = run(m)
            self.assertEqual((last["copied"], last["skipped"]), (1, 1))
            self.assertEqual(names(m), ["C0001 (2).MP4"])

    def test_a_linked_ancestor_keeps_its_neighbours_and_the_share_is_untouched(self):
        files = {SHOOT + "/footage/C1.MP4": (b"old", 1), "projects/video/personal/Shoot 2/x.MP4": (b"x", 1),
                 "projects/audio/s.wav": (b"s", 1)}
        with env(files, [SHOOT]) as m:
            for rel, (data, _) in files.items():
                put(m.share / rel, data)
            m.publish()
            os.symlink(m.share / "projects", m.farm / "projects")
            sync.settled_path().write_text("x 0")
            before = sorted(m.share.rglob("*"))
            beyond = str(m.farm / "projects") + "/"

            lstat = os.lstat

            def guard(real):
                def call(path=".", *a, **kw):
                    if str(path).startswith(beyond) and stat.S_ISLNK(lstat(beyond[:-1]).st_mode):
                        raise AssertionError(f"touched the share: {path}")
                    return real(path, *a, **kw)
                return call

            with patch.multiple(os, stat=guard(os.stat), lstat=guard(os.lstat), scandir=guard(os.scandir),
                                listdir=guard(os.listdir)):
                run(m, project="projects/video/Personal/shoot 1")
            self.assertEqual(sorted(m.share.rglob("*")), before)
            self.assertFalse((m.farm / DEST).is_symlink())
            self.assertEqual(names(m), ["C0001.MP4", "DSC1.ARW"])
            for node in ("projects/audio", SHOOT + "/footage", "projects/video/personal/Shoot 2"):
                self.assertEqual(os.readlink(m.farm / node), str(m.share / node))
            self.assertFalse(sync.settled_path().exists())
            self.assertEqual(card.upload_total()["files"], 2)

    def test_finished_project_and_bad_names_are_refused(self):
        with env() as m:
            m.pins.with_name("projects.txt").write_text(SHOOT + "\n")
            with self.assertRaisesRegex(ValueError, "choose Cache"):
                run(m, project="projects/video/personal/SHOOT 1")
            self.assertEqual(card.cards()["finished"], [SHOOT])
            for bad in ({"folder": "a/b"}, {"folder": ".x"}, {"folder": "Proxy"}, {"folder": "cacheCLIP"},
                        {"folder": "con.txt"}, {"folder": "a."}, {"project": "projects/video/personal/.."},
                        {"project": "projects/video"}, {"project": "projects/audio/New"},
                        {"project": "projects/video/personal/a:b"}, {"id": "sony:other"}, {"path": "/tmp"}):
                with self.subTest(bad), self.assertRaises(ValueError):
                    run(m, **bad)
            self.assertEqual(tree(m.farm), {})

    def test_low_disk_is_refused_before_anything_changes(self):
        with env() as m, patch.object(sync, "RESERVE", 1 << 62):
            with self.assertRaisesRegex(ValueError, "space"):
                run(m)
            self.assertEqual(list(m.farm.iterdir()), [])

    def test_a_bad_copy_is_never_published(self):
        with env() as m, patch.object(card, "digest", return_value="wrong"):
            with self.assertRaisesRegex(ValueError, "did not match"):
                run(m)
            self.assertEqual(names(m), [])
            self.assertEqual(card.upload_total()["files"], 0)

    def test_cancel_leaves_no_partial(self):
        with env() as m:
            with patch.object(card, "emit", lambda answer: os.kill(os.getpid(), signal.SIGTERM)), \
                    self.assertRaisesRegex(ValueError, "cancelled. 0 of 2"):
                run(m)
            self.assertEqual(names(m), [])

    def test_a_removed_card_says_how_far_it_got(self):
        with env() as m:
            def pull(answer):
                if m.card.exists():
                    m.card.rename(m.root / "gone")

            with patch.object(card, "emit", pull), self.assertRaisesRegex(ValueError, "removed. 1 of 2"):
                run(m)
            self.assertEqual(len(names(m)), 1)

    def test_settings_keep_other_keys_and_never_remap_projects(self):
        with env() as m:
            m.pins.with_name("projects.txt").write_text(SHOOT + "\n")
            card.settings({"project_levels": {"clients": 2, "personal": 1, "new": 3}})
            self.assertEqual(card.config()["host"], "editpc")
            self.assertEqual(card.config()["project_levels"]["new"], 3)
            before = card.config()
            for bad in ({"project_levels": {"personal": 2}}, {"project_levels": {}}, {"project_levels": {"a": 6}},
                        {"project_folders": ["../x"]}, {"devices": {"x": {"name": "a", "folder": "Proxy"}}},
                        {"host": "other"}):
                with self.subTest(bad), self.assertRaises(ValueError):
                    card.settings(bad)
            self.assertEqual(card.config(), before)
            self.assertEqual(sync.LEVELS, {"clients": 2, "personal": 1})

    def test_an_imported_file_reaches_the_pc(self):
        with env() as m:
            run(m)
            m.sync()
            self.assertEqual(tree(m.pc), {DEST + "/C0001.MP4": b"first clip", DEST + "/DSC1.ARW": b"raw photo"})
            self.assertEqual(card.upload_total(), {"files": 0, "bytes": 0})

    def test_a_second_camera_can_join_a_shoot_at_once(self):
        with env() as m:
            run(m)
            self.assertEqual(card.cards()["projects"], [SHOOT])  # the PC has not listed it yet

    def test_clips_in_any_project_are_skipped_unless_asked(self):
        ticks = WHEN * 10**7 + card.EPOCH
        other = "projects/video/personal/Old/cam/"
        with env({other + "C0001 (2).MP4": (b"first clip", ticks), other + "DSC1.ARW": (b"raw photo", ticks + 10**9)}) as m:
            m.sync()
            found = card.cards()["cards"][0]
            self.assertEqual((found["count"], found["new_count"], found["new_bytes"]), (2, 1, 9))
            done = run(m)  # same name and size but another time is another file
            self.assertEqual((done["copied"], done["skipped"], names(m)), (1, 1, ["DSC1.ARW"]))
            self.assertEqual(card.cards()["cards"][0]["new_count"], 0)  # also while still uploading
            self.assertEqual(run(m, all=True)["copied"], 1)
            self.assertEqual(names(m), ["C0001.MP4", "DSC1.ARW"])

    def test_command_line_runs_isolated(self):
        with tempfile.TemporaryDirectory() as home:
            support = Path(home, "Library/Application Support/multflow")
            support.mkdir(parents=True)
            shutil.copy(test_sync.EXAMPLE, support / "config.json")
            command = ["/usr/bin/python3", "-I", str(Path(card.__file__)), "--upload"]
            out = subprocess.run(command, capture_output=True, text=True, env={"HOME": home}, check=True).stdout
            self.assertEqual(json.loads(out), {"files": 0, "bytes": 0})


HOUR = 3600


def two_shoots(volume):
    clip(volume / "DCIM/100/C0001.MP4", b"monday", WHEN)
    clip(volume / "DCIM/100/C0002.MP4", b"monday too", WHEN + 60)
    clip(volume / "DCIM/101/C0001.MP4", b"friday", WHEN + 96 * HOUR)


class NewProjectTest(unittest.TestCase):
    def extras(self, prepare):
        with env() as m:
            (m.root / "config.json").write_text(json.dumps({"mappings": {}, "project_folders": ["externalmedia", "final"]}))
            prepare(m)
            run(m)
            self.assertTrue((m.farm / DEST / "C0001.MP4").is_file())
            return [n for n in ("externalmedia", "final") if os.path.isdir(m.farm / SHOOT / n)]

    def test_empty_folder_is_still_new(self):
        self.assertEqual(self.extras(lambda m: (m.farm / SHOOT).mkdir(parents=True)), ["externalmedia", "final"])
        self.assertEqual(self.extras(lambda m: put(m.farm / SHOOT / ".DS_Store", b"x")), ["externalmedia", "final"])

    def test_folder_with_content_is_not(self):
        self.assertEqual(self.extras(lambda m: put(m.farm / SHOOT / "notes.txt", b"x")), [])

        def on_pc_only(m):  # not a video, so the list of projects cannot know it
            (m.farm / SHOOT).mkdir(parents=True)
            sync.MANIFEST.write_text(SHOOT + "/audio/song.wav\t3\t0\n")
        self.assertEqual(self.extras(on_pc_only), [])

    def test_link_to_the_share_is_not_looked_into(self):
        def link(m):
            (m.share / SHOOT).mkdir(parents=True)  # empty: following the link would call it new
            (m.farm / SHOOT).parent.mkdir(parents=True)
            (m.farm / SHOOT).symlink_to(m.share / SHOOT)
            sync.MANIFEST.write_text("projects/video/other/a.mp4\t1\t0\n")
        self.assertEqual(self.extras(link), [])


FORM = {"host": "editpc", "login": "", "address": "studio-pc.local", "root": "D:\\media\\", "share": "Media",
        "user": "editor"}


class ConnectionTest(unittest.TestCase):
    def test_a_new_mac_connects(self):
        with env() as m:
            sync.CONFIG.unlink()
            state = card.connection_state()
            self.assertEqual(state, {"configured": False, "locked": False, "problem": None, "host": "", "login": "",
                                     "stranger": None, "address": "", "root": "", "share": "", "user": ""})
            kicked = []
            with patch.object(card, "kickstart", lambda: kicked.append(1)):
                card.connect(FORM)
                card.connect(FORM)
            self.assertEqual(kicked, [1])
            self.assertTrue(m.pins.with_name("fresh.txt").exists())
            saved = card.config()
            self.assertNotIn("login", saved)
            self.assertEqual(saved["root"], "D:/media")
            self.assertEqual(saved["mappings"], {"~/ResolveLocal": "D:\\media",
                                                 "~/ResolveLocal/projects": "/Volumes/Media/projects"})
            self.assertEqual(sync.preferences(saved), sync.DEFAULTS)
            sync.checked(saved)
            self.assertTrue(card.connection_state()["configured"])
            for bad in ({"host": "-x"}, {"root": "media"}, {"password": "x"}):
                with self.assertRaises(ValueError):
                    card.connect({**FORM, **bad})
            self.assertEqual(card.config(), saved)

    def test_a_mac_storage_computer_connects(self):
        with env():
            sync.CONFIG.unlink()
            with patch.object(card, "kickstart", lambda: None):
                card.connect({**FORM, "root": "/Users/editor/My Media/"})
            saved = card.config()
            self.assertEqual(saved["root"], "/Users/editor/My Media")
            self.assertEqual(saved["mappings"], {"~/ResolveLocal": "/Users/editor/My Media",
                                                 "~/ResolveLocal/projects": "/Volumes/Media/projects"})
            sync.checked(saved)
            with self.assertRaises(ValueError):
                card.connect({**FORM, "root": "/Users/editor/a\\b"})
            self.assertEqual(card.config(), saved)

    def test_a_damaged_file_is_kept_beside_the_new_one(self):
        with env() as m:
            for damaged in ("{", json.dumps({"host": "editpc", "project_levels": {"a": "x"}, "devices": {"d": 1}})):
                sync.CONFIG.write_text(damaged)
                if damaged == "{":
                    self.assertIn("damaged", card.connection_state()["problem"])
                card.connect(FORM)
                sync.checked(card.config())
                kept = sorted(m.root.glob("config.json.damaged-*"))
                self.assertEqual(kept[-1].read_text(), damaged)
            self.assertEqual(card.config()["devices"], {"d": 1})

    def test_the_computer_cannot_change_once_this_mac_holds_projects(self):
        with env() as m:
            card.connect(FORM)
            for name, data in (("projects.txt", SHOOT), ("uploads.json", '{"a": {}}'), ("imports.txt", "a")):
                m.pins.with_name(name).write_text(data)
                self.assertTrue(card.connection_state()["locked"], name)
                for key, value in (("host", "other"), ("root", "E:/media"), ("share", "Other")):
                    with self.assertRaisesRegex(ValueError, "cannot be changed"):
                        card.connect({**FORM, key: value})
                m.pins.with_name(name).unlink()
            put(m.farm / "a.mp4", b"x")
            self.assertTrue(card.connection_state()["locked"])
            card.connect({**FORM, "host": "EDITPC", "login": "me", "address": "10.0.0.2", "user": "x"})
            self.assertEqual((card.config()["login"], card.config()["address"]), ("me", "10.0.0.2"))

    def test_only_accepting_takes_on_another_media_folder(self):
        with env() as m:
            card.connect(FORM)
            library, stranger = m.pins.with_name("library.txt"), m.pins.with_name("stranger.txt")
            library.write_text("1:2")
            m.pins.with_name("projects.txt").write_text(SHOOT)
            card.connect({**FORM, "login": "me", "host": "EditPC"})
            self.assertEqual((library.read_text(), card.config()["host"]), ("1:2", "editpc"))
            sync.CONFIG.write_text("{")
            self.assertFalse(card.connection_state()["locked"])
            stranger.write_text("9:9")
            card.connect(FORM)
            self.assertEqual((library.read_text(), stranger.read_text()), ("1:2", "9:9"))
            self.assertEqual(card.connection_state()["stranger"], {"id": "9:9", "message": sync.STRANGER})
            for asked, answers, why in (("1:2", "9:9", "not the folder"), ("9:9", "7:7", "different folder"),
                                        ("9:9", None, "different folder")):
                with patch.object(sync, "windows_library", lambda: answers), self.assertRaisesRegex(ValueError, why):
                    card.accept_library({"library": asked})
                self.assertEqual(library.read_text(), "1:2")
            with patch.object(sync, "windows_library", lambda: "9:9"):
                card.accept_library({"library": "9:9"})
            self.assertEqual((library.read_text(), stranger.exists()), ("9:9", False))

    def test_each_step_says_what_to_do(self):
        ok = lambda out="": subprocess.CompletedProcess([], 0, out, "")
        no = lambda error: subprocess.CompletedProcess([], 255, "", error)
        pc = {"version": [3, 12], "folder": True, "writable": True, "list": [7, 1000], "ages": {".manifest.tsv": 5}}
        with env() as m:
            def go(*replies, answers=True, shared=True, mounted="studio-pc.local", listed=(7, 1001), form=FORM):
                m.out.clear()
                with patch.object(card, "remote", side_effect=list(replies)), \
                        patch.object(card, "shared_list", side_effect=[listed]), \
                        patch.multiple(sync, answers=lambda *a: answers, sharing=lambda *a: shared,
                                       server=lambda *a: mounted, peer_address=lambda a: None):
                    card.test_connection(form)
                return {s["step"]: s for s in m.out}

            before = sync.CONFIG.read_text()
            all_good = go(ok(), ok(json.dumps(pc)))
            self.assertEqual(list(all_good), ["reach", "login", "tools", "folder", "share", "proxies"])
            self.assertTrue(all(s["ok"] and s["command"] is None for s in all_good.values()))
            self.assertEqual(list(go(answers=False)), ["reach"])
            self.assertEqual(list(go(form={**FORM, "host": "-x"})), ["reach"])
            new = go(no("No ED25519 host key is known for editpc and you have requested strict checking.\n"
                        "Host key verification failed."), form={**FORM, "login": "Alex Smith"})["login"]
            self.assertEqual(new["command"], "ssh 'Alex Smith@editpc'")
            changed = go(no("@ WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED! @\nHost key verification failed."))
            self.assertIsNone(changed["login"]["command"])
            self.assertIn("WARNING", changed["login"]["message"])
            self.assertIn("ed25519", go(no("Permission denied (publickey)."))["login"]["command"])
            self.assertEqual(list(go(ok(), no("python was not found"))), ["reach", "login", "tools"])
            self.assertEqual(list(go(ok(), ok(json.dumps({"version": [3, 12], "folder": False})))),
                             ["reach", "login", "tools", "folder"])
            left = go(ok(), ok(json.dumps({**pc, "left": ".multflow-check-1.part"})))
            self.assertIn("delete the test file .multflow-check-1.part", left["folder"]["message"])
            named = go(ok(), ok(json.dumps({**pc, "names": ["STUDIO", "10.1.2.3"]})), mounted="10.1.2.3")
            self.assertTrue(named["share"]["ok"])
            readonly = go(ok(), ok(json.dumps({**pc, "writable": False})))
            self.assertEqual(list(readonly), ["reach", "login", "tools", "folder"])
            self.assertIn("test file", readonly["folder"]["message"])
            private = go(ok(), ok(json.dumps(pc)), listed=PermissionError())["share"]
            self.assertIn("Privacy", private["message"])
            for case in ({"shared": False}, {"mounted": None}, {"mounted": "10.1.2.3"}, {"listed": (8, 1000)},
                         {"listed": (7, 2000)}, {"listed": FileNotFoundError()}):
                answer = go(ok(), ok(json.dumps(pc)), **case)
                self.assertEqual((answer["share"]["ok"], answer["share"]["command"], answer["proxies"]["ok"]),
                                 (False, None, True), case)
            for extra, running in (({"ages": {}}, False), ({"ages": {".manifest.tsv": 9000}, "task": ""}, False),
                                   ({"ages": {".manifest.tsv": 9000}, "task": "Ready 9000"}, False),
                                   ({"ages": {".manifest.tsv": 9000}, "task": "Ready 30"}, True),
                                   ({"ages": {".manifest.tsv": 9000}, "task": "Running 9000"}, True)):
                self.assertEqual(go(ok(), ok(json.dumps({**pc, **extra})))["proxies"]["ok"], running, extra)
            self.assertEqual(go(ok(), ok(json.dumps({**pc, "version": [3, 9]})))["tools"]["ok"], False)

            mac, said = {**FORM, "root": "/Users/editor/Media"}, []
            def on_mac(*replies, **case):
                answer = go(*replies, form=mac, **case)
                said.extend(f"{s['message']} {s['command']}" for s in answer.values())
                return answer
            old = {**pc, "version": [3, 9]}
            self.assertTrue(all(s["ok"] for s in on_mac(ok(), ok(json.dumps(old))).values()))
            tools = on_mac(ok(), ok(json.dumps({**pc, "version": [3, 8]})))["tools"]
            self.assertEqual((tools["ok"], tools["command"]), (False, "xcode-select --install"))
            self.assertIn("Remote Login", on_mac(answers=False)["reach"]["message"])
            for error in ("IDENTIFICATION HAS CHANGED", "Permission denied (publickey).", "closed"):
                self.assertFalse(on_mac(no(error))["login"]["ok"])
            for case in ({"folder": False}, {"writable": False}, {"left": "x.part"}):
                self.assertIn("full disk access", on_mac(ok(), ok(json.dumps({**old, **case})))["folder"]["message"])
            self.assertIn("File Sharing", on_mac(ok(), ok(json.dumps(old)), shared=False)["share"]["message"])
            for ages in ({}, {".manifest.tsv": 9000}):
                answer = on_mac(ok(), ok(json.dumps({**old, "ages": ages})))["proxies"]
                self.assertIn("multflow-proxyjob.log", answer["message"])
            for word in ("Windows", "OpenSSH", "ProgramData", "Modify", "Task", "python.exe", "firewall"):
                self.assertNotIn(word, " ".join(said))
            self.assertEqual(sync.CONFIG.read_text(), before)

    def test_the_check_on_the_pc_leaves_nothing_behind(self):
        with env() as m:
            put(m.root / "pc/media/projects/x", b"")
            put(m.root / "pc/media/.manifest.tsv", b"")
            before = sorted(m.root.rglob("*"))
            out = subprocess.run(["/usr/bin/python3", "-I", "-c", card.CHECK], capture_output=True, text=True,
                                 input=json.dumps({"root": f"{m.root}/pc/media/"}) + "\n", check=True).stdout
            answer = json.loads(out)
            self.assertEqual((answer["folder"], answer["writable"], answer["list"][0]), (True, True, 0))
            self.assertLess(answer["ages"][".manifest.tsv"], 60)
            self.assertEqual(sorted(m.root.rglob("*")), before)
            # A quiet Mac is never asked through PowerShell.
            os.utime(m.root / "pc/media/.manifest.tsv", (WHEN, WHEN))
            out = subprocess.run(["/usr/bin/python3", "-I", "-c", card.CHECK], capture_output=True, text=True,
                                 input=json.dumps({"root": f"{m.root}/pc/media/"}) + "\n", check=True).stdout
            self.assertNotIn("task", json.loads(out))

    def test_it_never_weakens_host_key_checking(self):
        with patch.object(card.subprocess, "run") as run:
            card.remote("editpc", "exit")
        command = run.call_args[0][0]
        self.assertIn("StrictHostKeyChecking=yes", command)
        self.assertIn("BatchMode=yes", command)
        self.assertNotIn("StrictHostKeyChecking=no", command)


TOP = "projects/video/2026"


class FolderTest(unittest.TestCase):
    """2026 is one project today: two shoot folders in it, both with full copies here."""
    FILES = {f"{TOP}/Cars/C1.MP4": (b"one", 1), f"{TOP}/Boats/C2.MP4": (b"two", 1)}
    BOTH = [f"{TOP}/Cars", f"{TOP}/Boats"]

    @contextlib.contextmanager
    def one_project(self, files=None, pinned=True):
        with env(files or self.FILES, [TOP] if pinned else []) as m, patch.object(sync, "LEVELS", {}), \
                patch.object(sync, "require_closed", lambda: None):
            (m.root / "projects.txt").write_text(TOP + "\n")
            m.files = dict(files or self.FILES)
            m.sync()
            m.sync(121)
            yield m

    def cached(self, m):
        return {p.relative_to(m.cache).as_posix() for p in m.cache.rglob("*") if p.is_file()}

    def state(self, m):
        return (sync.read_set(m.pins), sync.read_set(m.root / "projects.txt"), card.config().get("projects", []),
                card.config().get("confirmed", []))

    def test_folders_offers_only_what_is_not_decided(self):
        files = {f"{TOP}/Cars/C1.MP4": (b"1", 1), f"{TOP}/Cars/Proxy/C1.mov": (b"p", 1), f"{TOP}/loose.MP4": (b"1", 1),
                 f"{TOP}/music/song.wav": (b"s", 1), f"{TOP}/Client A/Shoot 1/c.MP4": (b"1", 1),
                 "projects/video/Flat/a.MP4": (b"1", 1), "projects/video/clients/Acme/Job/c.MP4": (b"1", 1)}
        with env(files) as m:
            self.assertEqual(card.folders(), {"ready": False, "folders": []})
            m.publish()
            self.assertEqual(card.folders(), {"ready": True, "folders": [
                {"path": TOP, "videos": 3, "loose": 1, "children": [
                    {"path": f"{TOP}/Cars", "videos": 1, "deep": False, "children": []},
                    {"path": f"{TOP}/Client A", "videos": 1, "deep": True,
                     "children": [{"path": f"{TOP}/Client A/Shoot 1", "videos": 1}]}]}]})
            card.mark_projects({"confirmed": [TOP]})
            self.assertEqual(card.folders()["folders"], [])

    def test_a_whole_top_folder_is_one_project(self):
        with self.one_project({**self.FILES, f"{TOP}/loose.MP4": (b"l", 1)}) as m:
            before = self.cached(m)
            card.mark_projects({"projects": [TOP], "confirmed": [TOP]})
            m.sync(242)
            self.assertEqual((sync.read_set(m.pins), self.cached(m)), ({TOP}, before))
            self.assertEqual(sync.project(f"{TOP}/Cars/C1.MP4"), TOP)

    def test_splitting_takes_every_video_folder_and_deletes_nothing(self):
        with self.one_project() as m:
            before = self.cached(m)
            with self.assertRaisesRegex(ValueError, "every folder"):
                card.mark_projects({"projects": [f"{TOP}/Cars"]})
            card.mark_projects({"projects": self.BOTH, "confirmed": [TOP]})
            self.assertEqual(sync.read_set(m.pins), set(self.BOTH))
            self.assertEqual(sync.read_set(m.root / "projects.txt"), set(self.BOTH))
            self.assertFalse((m.root / "regroup.json").exists())
            m.sync(242)
            self.assertEqual((self.cached(m), m.sent), (before, []))
            with self.assertRaisesRegex(ValueError, "Choose a known project"):
                sync.manage("--finish", TOP)
            with contextlib.redirect_stdout(io.StringIO()):
                sync.manage("--finish", f"{TOP}/Cars")
            self.assertEqual(self.cached(m), {p for p in before if "/Cars/" not in p})
            card.mark_projects({"projects": self.BOTH})  # again changes nothing
            self.assertEqual(sync.read_set(m.pins), {f"{TOP}/Boats"})

    def test_folders_without_video_do_not_become_projects(self):
        files = {**self.FILES, f"{TOP}/music/song.wav": (b"s", 1)}
        with self.one_project(files) as m:  # the song has a copy here, which would be left with no Finish
            before = self.state(m), self.cached(m)
            with self.assertRaisesRegex(ValueError, "Finish for 2026 first"):
                card.mark_projects({"projects": self.BOTH})
            self.assertEqual((self.state(m), self.cached(m)), before)
        with self.one_project(files, pinned=False) as m:
            card.mark_projects({"projects": self.BOTH})
            m.sync(242)
            self.assertEqual(sync.read_set(m.root / "projects.txt"), set(self.BOTH))
            self.assertEqual((sync.read_set(m.pins), self.cached(m)), (set(), set()))

    def test_videos_directly_in_the_folder_keep_it_whole(self):
        for on_pc in (True, False):
            with self.one_project({**self.FILES, **({f"{TOP}/loose.MP4": (b"l", 1)} if on_pc else {})}) as m:
                if not on_pc:
                    put(m.farm / TOP / "made here.mp4", b"mine")
                before = self.state(m), self.cached(m), sync.PROJECTS
                with self.assertRaisesRegex(ValueError, "directly in it"):
                    card.mark_projects({"projects": self.BOTH})
                self.assertEqual((self.state(m), self.cached(m), sync.PROJECTS), before)

    def test_one_level_deeper(self):
        deep = f"{TOP}/Client A"
        files = {f"{TOP}/Cars/C1.MP4": (b"1", 1), f"{deep}/S1/c.MP4": (b"2", 1), f"{deep}/S2/c.MP4": (b"3", 1)}
        with self.one_project(files) as m:
            for bad, why in (([f"{TOP}/Cars", f"{deep}/S1"], "every folder"),
                             ([f"{TOP}/Cars", f"{deep}/S1/x/y"], "Choose folders")):
                with self.assertRaisesRegex(ValueError, why):
                    card.mark_projects({"projects": bad})
            chosen = [f"{TOP}/Cars", f"{deep}/S1", f"{deep}/S2"]
            card.mark_projects({"projects": chosen})
            self.assertEqual(sync.read_set(m.pins), set(chosen))

    def test_an_interrupted_regroup_is_all_or_nothing(self):
        old = ({TOP}, {TOP}, [], [])
        new = (set(self.BOTH), set(self.BOTH), self.BOTH, [TOP])
        request = {"projects": self.BOTH, "confirmed": [TOP]}
        saves = [("write", "regroup.json", old), ("save_config", None, old), ("save_set", "projects.txt", new),
                 ("save_set", "pins.txt", new), ("unlink", "regroup.json", new)]
        for operation, name, expected in saves:
            with self.subTest(operation=operation, name=name), self.one_project() as m:
                owner, attribute = {"write": (sync, "write"), "save_config": (card, "save_config"),
                                    "save_set": (sync, "save_set"), "unlink": (Path, "unlink")}[operation]
                real = getattr(owner, attribute)

                def fails(*a, **k):
                    if name is None or a[0].name == name:
                        raise OSError("stopped here")
                    return real(*a, **k)

                with patch.object(owner, attribute, fails), self.assertRaises(OSError):
                    card.mark_projects(request)
                sync.PROJECTS = sync.registered(card.config())  # the next run reads the settings again
                sync.finish_regroup()
                self.assertEqual(self.state(m), expected)
                if expected == old:  # still asked about, and it can be done again
                    self.assertEqual(card.folders()["folders"][0]["path"], TOP)
                    card.mark_projects(request)
                self.assertEqual(self.state(m), new)

    def test_bad_choices_are_refused(self):
        with self.one_project({**self.FILES, f"{TOP}/Cars/day/C3.MP4": (b"3", 1)}) as m:
            card.mark_projects({"projects": self.BOTH})
            before = sync.CONFIG.read_text()
            for bad, why in ((f"{TOP}/Cars/day", "inside another"), (f"{TOP}/Nope", "holds no videos"),
                             (TOP, "holds other projects"), ("projects/video/../x", "Choose folders"),
                             ("audio/a/b", "Choose folders")):
                with self.assertRaisesRegex(ValueError, why, msg=bad):
                    card.mark_projects({"projects": [bad]})
            with sync.lock("card-import.lock", 0), self.assertRaisesRegex(ValueError, "Nothing was changed"):
                card.mark_projects({"projects": self.BOTH})
            self.assertEqual(sync.CONFIG.read_text(), before)

    def test_levels_leave_nothing_to_ask_about(self):
        with env({"projects/video/clients/Acme/Job/footage/c.MP4": (b"1", 1),
                  "projects/video/Personal/Trip/footage/c.MP4": (b"1", 1)}) as m:
            m.publish()
            self.assertEqual(card.folders(), {"ready": True, "folders": []})
            with self.assertRaisesRegex(ValueError, "already grouped"):
                card.mark_projects({"projects": ["projects/video/clients/Acme"]})


class ShootTest(unittest.TestCase):
    OLD, NEW = [WHEN, WHEN + 60], [WHEN + 96 * HOUR] * 2

    def test_a_gap_over_four_hours_starts_a_shoot(self):
        midnight = 1700006400  # 00:00 UTC
        times = [midnight - 60, midnight + 60, midnight + 60 + 4 * HOUR - 1, midnight + 60 + 8 * HOUR - 1,
                 midnight + 61 + 12 * HOUR - 1]

        def make(volume):
            for i, when in reversed(list(enumerate(times))):
                clip(volume / f"DCIM/C{i}.MP4", b"x" * (i + 1), when)

        with env(make=make) as m:
            found = card.cards()["cards"][0]["shoots"]
            self.assertEqual([(s["start"], s["end"], s["count"], s["bytes"]) for s in found],
                             [(times[4], times[4], 1, 5), (times[0], times[3], 4, 10)])

    def test_cards_lists_shoots_newest_first_with_their_projects(self):
        ticks = WHEN * 10**7 + card.EPOCH
        with env({SHOOT + "/cam/C0001.MP4": (b"monday", ticks)}, make=two_shoots) as m:
            m.publish()
            found = card.cards()["cards"][0]
            name = SHOOT.rsplit("/", 1)[-1]
            self.assertEqual(found["shoots"], [
                {"start": self.NEW[0], "end": self.NEW[1], "count": 1, "bytes": 6,
                 "new_count": 1, "new_bytes": 6, "projects": []},
                {"start": self.OLD[0], "end": self.OLD[1], "count": 2, "bytes": 16,
                 "new_count": 1, "new_bytes": 10, "projects": [name]}])
            self.assertEqual((found["new_count"], found["new_bytes"]), (2, 16))

    def test_the_shoot_gap_follows_the_settings(self):
        files = [("", n, types.SimpleNamespace(st_mtime=t)) for n, t in (("a", 0), ("b", 2 * 3600))]
        self.assertEqual(len(card.shoots(files)), 1)
        with patch.dict(sync.PREF, shoot_gap_hours=1):
            self.assertEqual(len(card.shoots(files)), 2)

    def test_only_the_chosen_shoots_are_imported(self):
        with env(make=two_shoots) as m:
            last = run(m, shoots=[self.OLD])
            self.assertEqual((last["copied"], last["skipped"]), (2, 0))
            self.assertEqual(tree(m.farm / DEST), {"C0001.MP4": b"monday", "C0002.MP4": b"monday too"})
            again = run(m, shoots=[self.OLD], all=True)
            self.assertEqual((again["copied"], again["skipped"]), (0, 2))

    def test_the_same_name_in_two_shoots_keeps_both(self):
        with env(make=two_shoots) as m:
            self.assertEqual(run(m, shoots=[self.NEW])["copied"], 1)
            self.assertEqual(run(m, shoots=[self.OLD])["copied"], 2)
            self.assertEqual(tree(m.farm / DEST),
                             {"C0001.MP4": b"friday", "C0001 (2).MP4": b"monday", "C0002.MP4": b"monday too"})
            for shoot in (self.OLD, self.NEW):
                self.assertEqual(run(m, shoots=[shoot], all=True)["copied"], 0)

    def test_bad_and_stale_shoots_are_refused_and_no_key_means_everything(self):
        with env(make=two_shoots) as m:
            a, b = self.OLD
            for bad in ([], None, "all", [[True, b]], [[float(a), b]], [[b, a]], [[a]], [a, b],
                        [[a, b + 1]], [self.NEW, [a, a]]):
                with self.assertRaises(ValueError, msg=repr(bad)):
                    run(m, shoots=bad)
                self.assertEqual(tree(m.farm), {}, repr(bad))
            self.assertEqual(run(m)["copied"], 3)


if __name__ == "__main__":
    unittest.main()
