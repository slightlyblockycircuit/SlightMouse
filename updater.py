"""SlightMouse self-updater (opt-in, no personal data in source).

Checks GitHub for a newer VERSION, downloads a zipball of the repo into a temp
folder, then hands off to a small batch script that waits for this process to
exit, mirrors the program files (so files removed upstream are removed too),
keeps config.json and .venv untouched, and relaunches the app. This is designed
for a normal install under C:\\Program Files\\SlightMouse.

The repo is public; `gh` is used only if available, otherwise the public raw
URL is used. Nothing is ever uploaded or pushed by the app.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile

REPO = "slightlyblockycircuit/SlightMouse"
BRANCH = "main"
VERSION = "0.4.3"          # this build (V0.4.3)
VERSION_FILE = "VERSION"  # file in the repo root: "1.1" etc
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


def _ver_tuple(s):
    try:
        return tuple(int(x) for x in re.findall(r"\d+", str(s)))
    except Exception:
        return (0,)


def _http(url):
    """Fetch text via gh (auth) or urllib (public)."""
    try:
        exe = shutil.which("gh")
        if exe:
            r = subprocess.run(
                [exe, "api", "-H", "Accept: application/vnd.github.raw",
                 "repos/%s/contents/%s?ref=%s" % (REPO, VERSION_FILE, BRANCH)],
                capture_output=True, timeout=20, creationflags=CREATE_NO_WINDOW)
            if r.returncode == 0 and r.stdout.strip():
                return r.stdout.decode("utf-8", "replace").strip()
    except Exception:
        pass
    try:
        with urllib.request.urlopen(
                "https://raw.githubusercontent.com/%s/%s/%s/%s"
                % (REPO, BRANCH, VERSION_FILE), timeout=15) as r:
            return r.read().decode("utf-8", "replace").strip()
    except Exception:
        return None


def check():
    """Return (available: bool, remote_version: str|None). Never raises."""
    remote = _http("")
    if not remote:
        return False, None
    return _ver_tuple(remote) > _ver_tuple(VERSION), remote


def _download_zip(dest):
    """Download the repo zipball via gh or urllib into `dest` (a .zip path)."""
    try:
        exe = shutil.which("gh")
        if exe:
            r = subprocess.run(
                [exe, "api", "repos/%s/zipball?ref=%s" % (REPO, BRANCH)],
                capture_output=True, timeout=120, creationflags=CREATE_NO_WINDOW)
            if r.returncode == 0 and len(r.stdout) > 1000:
                with open(dest, "wb") as fh:
                    fh.write(r.stdout)
                return True
    except Exception:
        pass
    try:
        with urllib.request.urlopen(
                "https://codeload.github.com/%s/zip/refs/heads/%s"
                % (REPO, BRANCH), timeout=120) as r:
            data = r.read()
        if len(data) > 1000:
            with open(dest, "wb") as fh:
                fh.write(data)
            return True
    except Exception:
        pass
    return False


def _app_dir():
    try:
        if getattr(sys, "frozen", False):
            return os.path.dirname(sys.executable)
    except Exception:
        pass
    return os.path.dirname(os.path.abspath(__file__))


def _write_apply_bat(src, app, pid, bat):
    """Write the batch file that swaps program files after this process exits.

    Only code files are mirrored. config.json (user settings), .venv (the
    installed environment) and the local icon/shortcut helpers are preserved.
    Kept separate from apply() so it can be tested without downloading.
    """
    lines = [
        "@echo off",
        ":wait",
        'tasklist /FI "PID eq %d" 2>nul | find "%d" >nul && (ping -n 2 127.0.0.1 >nul & goto wait)' % (pid, pid),
        'robocopy "%s" "%s" /MIR /XD .venv __pycache__ /XF config.json SLIGHTMOUSE_LAUNCH.bat apply.bat SlightMouse.ico /NFL /NDL /NJH /NJS /NP >nul' % (src, app),
        'start "" /D "%s" "%s\\.venv\\Scripts\\pythonw.exe" "%s\\start_slightmouse_v4.pyw"' % (app, app, app),
        'del "%~f0"',
        "",
    ]
    with open(bat, "w", encoding="utf-8", newline="") as fh:
        fh.write("\r\n".join(lines))


def apply():
    """Download + stage an update, then schedule the swap on process exit.

    Returns (ok: bool, message: str).
    """
    if os.name != "nt":
        return False, "Auto-update is Windows-only"
    staging = os.path.join(tempfile.gettempdir(), "SlightMouse_update")
    try:
        if os.path.isdir(staging):
            shutil.rmtree(staging, ignore_errors=True)
        os.makedirs(staging, exist_ok=True)
    except Exception as e:
        return False, "Cannot create update folder: %s" % e

    zpath = os.path.join(staging, "src.zip")
    if not _download_zip(zpath):
        return False, "Download failed - check internet / gh login"
    try:
        with zipfile.ZipFile(zpath) as zf:
            zf.extractall(staging)
    except Exception as e:
        return False, "Bad update package: %s" % e

    # The zipball has one top-level folder.
    roots = [n for n in os.listdir(staging)
             if os.path.isdir(os.path.join(staging, n)) and n.lower().startswith("slightmouse")]
    if not roots:
        return False, "Update package is missing SlightMouse files"
    src = os.path.join(staging, roots[0])

    app = _app_dir()
    bat = os.path.join(staging, "apply.bat")
    pid = os.getpid()
    try:
        _write_apply_bat(src, app, pid, bat)
    except Exception as e:
        return False, "Cannot write updater: %s" % e

    try:
        subprocess.Popen(["cmd", "/c", "start", "", bat],
                         creationflags=CREATE_NO_WINDOW)
    except Exception as e:
        return False, "Cannot start updater: %s" % e

    threading.Thread(target=lambda: (time.sleep(0.6), os._exit(0)),
                     daemon=True).start()
    return True, "Update installed on restart - settings kept"


def check_async(callback):
    """Non-blocking check. callback(available: bool, remote: str|None)."""
    def worker():
        try:
            ok, ver = check()
        except Exception:
            ok, ver = False, None
        try:
            callback(ok, ver)
        except Exception:
            pass
    threading.Thread(target=worker, daemon=True).start()
