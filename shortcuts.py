"""Login startup and desktop shortcut management.

These are ordinary files (a .lnk, a .desktop entry or a launchd plist), so no
admin rights are needed.  Nothing here is part of the saved settings file: the
checkboxes in Settings reflect what actually exists on the machine.
"""

import os
import subprocess
import sys

APP_NAME = "SlightMouse"
APP_DIR = os.path.dirname(os.path.abspath(__file__))
IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"


def _home():
    return os.path.expanduser("~")


def _settings_dir():
    base = os.environ.get("LOCALAPPDATA") or _home()
    path = os.path.join(base, APP_NAME)
    try:
        os.makedirs(path, exist_ok=True)
    except OSError:
        pass
    return path


def _python_and_script():
    """The interpreter and entry point a shortcut should run."""
    if IS_WINDOWS:
        python = os.path.join(APP_DIR, ".venv", "Scripts", "pythonw.exe")
        script = os.path.join(APP_DIR, "start_slightmouse_v4.pyw")
    else:
        python = os.path.join(APP_DIR, ".venv", "bin", "python")
        script = os.path.join(APP_DIR, "main.py")
    if not os.path.exists(python):
        python = sys.executable
    return python, script


def _icon_path():
    """Write a small icon into the settings folder once, for the shortcut."""
    name = APP_NAME + (".ico" if IS_WINDOWS else ".png")
    path = os.path.join(_settings_dir(), name)
    if not os.path.isfile(path):
        try:
            from tray import _image
            _image(64).save(path)
        except Exception:
            return None
    return path


# ── Windows .lnk ──────────────────────────────────────────────────────────────
def _startup_path():
    if IS_WINDOWS:
        base = os.environ.get("APPDATA") or os.path.join(
            _home(), "AppData", "Roaming")
        return os.path.join(base, "Microsoft", "Windows", "Start Menu",
                            "Programs", "Startup", APP_NAME + ".lnk")
    if IS_MAC:
        return os.path.join(_home(), "Library", "LaunchAgents",
                            "com.slightmouse.plist")
    return os.path.join(_home(), ".config", "autostart", APP_NAME + ".desktop")


def _desktop_path():
    if IS_WINDOWS:
        return os.path.join(os.environ.get("USERPROFILE") or _home(),
                            "Desktop", APP_NAME + ".lnk")
    if IS_MAC:
        return os.path.join(_home(), "Desktop", APP_NAME + ".command")
    desktop = os.environ.get("XDG_DESKTOP_DIR") or os.path.join(_home(), "Desktop")
    return os.path.join(desktop, APP_NAME + ".desktop")


def _ps_quote(value):
    return "'" + str(value).replace("'", "''") + "'"


def _make_lnk(path, target, arguments, icon):
    script = [
        "$sh = New-Object -ComObject WScript.Shell",
        "$sc = $sh.CreateShortcut(%s)" % _ps_quote(path),
        "$sc.TargetPath = %s" % _ps_quote(target),
        "$sc.Arguments = %s" % _ps_quote(arguments),
        "$sc.WorkingDirectory = %s" % _ps_quote(APP_DIR),
    ]
    if icon:
        script.append("$sc.IconLocation = %s" % _ps_quote(icon))
    script += ["$sc.Save()", ""]
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command",
         "\n".join(script)], capture_output=True, timeout=30)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode("utf-8", "replace").strip()[:200])
    return os.path.isfile(path)


def _remove(path):
    if os.path.isfile(path):
        os.remove(path)
    return True


# ── Linux .desktop / macOS plist ─────────────────────────────────────────────
def _desktop_entry(path, icon):
    python, script = _python_and_script()
    text = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=SlightMouse\n"
        "Comment=Control the PC with hand gestures\n"
        "Exec=\"%s\" \"%s\"\n"
        "Path=%s\n"
        "Terminal=false\n"
        "Categories=Utility;\n"
    ) % (python, script, APP_DIR)
    if icon:
        text += "Icon=%s\n" % icon
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    try:
        os.chmod(path, 0o755)
    except OSError:
        pass
    return True


def _launchd_plist(path):
    python, script = _python_and_script()
    text = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
        '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n'
        '<plist version="1.0"><dict>\n'
        '<key>Label</key><string>com.slightmouse</string>\n'
        '<key>ProgramArguments</key><array>'
        '<string>%s</string><string>%s</string></array>\n'
        '<key>RunAtLoad</key><true/>\n'
        '<key>KeepAlive</key><true/>\n'
        '</dict></plist>\n'
    ) % (python, script)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(text)
    try:
        subprocess.run(["launchctl", "load", "-w", path],
                       capture_output=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        pass
    return True


def _mac_command(path):
    python, script = _python_and_script()
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#!/bin/sh\nexec \"%s\" \"%s\"\n" % (python, script))
    try:
        os.chmod(path, 0o755)
    except OSError:
        pass
    return True


# ── public API ────────────────────────────────────────────────────────────────
def autostart_enabled():
    return os.path.isfile(_startup_path())


def desktop_shortcut_exists():
    return os.path.isfile(_desktop_path())


def set_autostart(enabled: bool) -> bool:
    path = _startup_path()
    if not enabled:
        if IS_MAC:
            try:
                subprocess.run(["launchctl", "unload", "-w", path],
                               capture_output=True, timeout=20)
            except (OSError, subprocess.SubprocessError):
                pass
        return _remove(path)

    os.makedirs(os.path.dirname(path), exist_ok=True)
    if IS_WINDOWS:
        python, script = _python_and_script()
        return _make_lnk(path, python, '"%s"' % script, _icon_path())
    if IS_MAC:
        return _launchd_plist(path)
    return _desktop_entry(path, _icon_path())


def set_desktop_shortcut(enabled: bool) -> bool:
    path = _desktop_path()
    if not enabled:
        return _remove(path)

    os.makedirs(os.path.dirname(path), exist_ok=True)
    if IS_WINDOWS:
        python, script = _python_and_script()
        return _make_lnk(path, python, '"%s"' % script, _icon_path())
    if IS_MAC:
        return _mac_command(path)
    return _desktop_entry(path, _icon_path())
