import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class InstallTest(unittest.TestCase):
    def test_install_replaces_an_agent_with_another_label(self):
        with tempfile.TemporaryDirectory() as home:
            home = os.path.realpath(home)
            settings = Path(home, "Library/Application Support/multflow/config.json")
            agents = Path(home, "Library/LaunchAgents")
            fake = Path(home, "fake")
            for folder in (settings.parent, agents, fake):
                folder.mkdir(parents=True)
            # the first bootstrap fails, as it does while the old agent is still stopping
            (fake / "launchctl").write_text('#!/bin/sh\necho "$@" >> "$HOME/calls"\n'
                                            '[ $1 = bootout ] || [ $(grep -c bootstrap "$HOME/calls") -gt 1 ]\n')
            (fake / "launchctl").chmod(0o755)
            old = Path(__file__).with_name("local.multflow.sync.plist").read_text()
            (agents / "old.plist").write_text(old.replace("local.multflow.sync", "com.example.old"))
            (agents / "other.plist").write_text("<plist><dict/></plist>")
            run = lambda: subprocess.run([str(Path(__file__).with_name("install-app.sh"))], capture_output=True,
                                         text=True, env={"HOME": home, "PATH": f"{fake}:/usr/bin:/bin:/usr/sbin:/sbin"})
            settings.write_text("{")
            self.assertNotEqual(run().returncode, 0)  # damaged settings stop it
            self.assertTrue((agents / "old.plist").exists())
            settings.write_text(Path(__file__).with_name("config.example.json").read_text())
            (fake / "codesign").write_text("#!/bin/sh\nexit 1\n")
            (fake / "codesign").chmod(0o755)
            self.assertNotEqual(run().returncode, 0)  # a failed build leaves the running sync alone
            self.assertTrue((agents / "old.plist").exists())
            self.assertFalse(Path(home, "calls").exists())
            # something starts while the app is being built
            (fake / "codesign").write_text('#!/bin/sh\ntouch "$HOME/built"\nexec /usr/bin/codesign "$@"\n')
            (fake / "pgrep").write_text('#!/bin/sh\n[ -e "$HOME/built" ]\n')
            (fake / "pgrep").chmod(0o755)
            result = run()
            self.assertIn("busy", result.stderr)
            self.assertTrue((agents / "old.plist").exists())
            self.assertFalse(Path(home, "calls").exists())
            (fake / "codesign").unlink()
            (fake / "pgrep").write_text("#!/bin/sh\nexit 1\n")
            (agents / "local.multflow.app.plist").write_text("the old app agent")
            result = run()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual({p.name for p in agents.iterdir()}, {"other.plist", "local.multflow.sync.plist", "local.multflow.app.plist"})
            calls = Path(home, "calls").read_text().splitlines()
            self.assertIn("com.example.old", calls[0])
            self.assertIn("local.multflow.app", calls[1])
            self.assertEqual([c.split()[0] for c in calls[2:]], ["bootstrap"] * 3)  # one retry
            kept = list(settings.parent.glob("backup-*/local.multflow.app.plist"))
            self.assertEqual([p.read_text() for p in kept], ["the old app agent"])
            app = home + "/Applications/multflow.app"
            self.assertTrue(os.access(app + "/Contents/MacOS/multflow", os.X_OK))
            subprocess.run(["/usr/bin/codesign", "--verify", app], check=True)
            for name in ("sync", "app"):
                script = subprocess.run(["plutil", "-extract", "ProgramArguments.0", "raw",
                                         str(agents / f"local.multflow.{name}.plist")],
                                        capture_output=True, text=True).stdout.strip()
                self.assertTrue(os.access(script, os.X_OK), script)
            self.assertTrue(os.access(home + "/.local/bin/card-import.py", os.X_OK))
            settings.unlink()  # a new Mac installs before it is connected
            result = run()
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(settings.exists())


if __name__ == "__main__":
    unittest.main()
