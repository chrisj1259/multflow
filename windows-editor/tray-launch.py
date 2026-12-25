"""Start the tray without a console, including when the install path has spaces."""
import os
from pathlib import Path
import subprocess
import sys
import traceback


def main():
    here = Path(__file__).resolve().parent
    try:
        if len(sys.argv) != 2 or not Path(sys.argv[1]).is_file():
            raise ValueError("Expected the full path to python.exe")
        powershell = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        with (here / "tray-launch.log").open("ab") as log:
            subprocess.run(
                [str(powershell), "-NoProfile", "-ExecutionPolicy", "Bypass", "-STA",
                 "-File", str(here / "tray.ps1"), "-PythonPath", sys.argv[1]],
                creationflags=subprocess.CREATE_NO_WINDOW, check=True,
                stdout=log, stderr=log,
            )
    except Exception:
        with (here / "tray-launch.log").open("a", encoding="utf-8") as log:
            traceback.print_exc(file=log)


if __name__ == "__main__":
    main()
