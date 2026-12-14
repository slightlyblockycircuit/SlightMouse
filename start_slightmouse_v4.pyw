"""Start SlightMouse from this folder with its own venv.

The venv pins protobuf 4.25.9 because MediaPipe 0.10.21 needs `protobuf<5`
while the system Python 3.11 now has protobuf 7 (required by google-api-core).
Running the app through the system interpreter crashes with
"'MessageFactory' object has no attribute 'GetPrototype'".

Used by the Startup-folder shortcut: no console window, and any startup
failure is appended to %LOCALAPPDATA%\\SlightMouse\\launcher_v4.log instead of
disappearing silently.
"""

import os
import runpy
import sys
import time
import traceback

APP_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or APP_DIR, "SlightMouse")
LOG = os.path.join(LOG_DIR, "launcher_v4.log")


def _log(message: str) -> None:
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write("%s %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), message))
    except Exception:
        pass


def main() -> None:
    os.chdir(APP_DIR)
    if APP_DIR not in sys.path:
        sys.path.insert(0, APP_DIR)
    _log("launcher start (pid %d, python %s)" % (os.getpid(), sys.executable))
    try:
        runpy.run_path(os.path.join(APP_DIR, "main.py"), run_name="__main__")
    except SystemExit:
        raise
    except BaseException:
        _log("crash:\n" + traceback.format_exc())
        raise


if __name__ == "__main__":
    main()
