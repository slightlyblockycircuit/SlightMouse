"""Camera privacy indicator.

Tells the overlay what to light up:

  1 = only this app          -> blue quarter circles
  2 = another app is using it -> red quarter circles

Red is raised when any of these is true:
  * our own capture keeps failing (another app took the device)
  * a known camera app is running
  * Windows' consent store still reports another user
"""

import ctypes
import ctypes.wintypes as w
import os
import threading
import time

try:
    import winreg
except ImportError:  # non-Windows: the consent store does not exist
    winreg = None

import overlay

WEBCAM = (r"SOFTWARE\Microsoft\Windows\CurrentVersion"
          r"\CapabilityAccessManager\ConsentStore\webcam")

# Apps that only run while they want the camera. Browsers are excluded
# because they are almost always running.
CAM_APPS = {
    "windowscamera", "camera",
    "whatsapp", "whatsappdesktop",
    "teams", "ms-teams", "msteams",
    "zoom",
    "obs", "obs32", "obs64",
    "skype",
    "discord",
    "telegram",
    "signal",
}

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.OpenProcess.restype = w.HANDLE
_k32.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
_k32.CloseHandle.argtypes = [w.HANDLE]
_k32.QueryFullProcessImageNameW.argtypes = [
    w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
_k32.K32EnumProcesses.argtypes = [
    ctypes.POINTER(w.DWORD), w.DWORD, ctypes.POINTER(w.DWORD)]

_grab_until = 0.0
_fail = 0

# Cheap signal every second, expensive walks less often.  The registry consent
# store is not updated live on Windows 11 anyway, so walking it every second was
# pure overhead; the process check (which is cheap and reused) is the main one.
REG_CHECK_S = 5.0
_proc_arr = (w.DWORD * 4096)()
_proc_needed = w.DWORD()
_reg_user = False
_reg_until = 0.0


def report_capture(ok: bool) -> None:
    """Called from the capture loop; a lost device means someone else grabbed it."""
    global _grab_until, _fail
    if ok:
        _fail = 0
        _grab_until = 0.0
        return
    _fail += 1
    if _fail >= 3:
        _grab_until = time.time() + 6.0


def _running_cam_app():
    arr = _proc_arr
    needed = _proc_needed
    needed.value = 0
    if not _k32.K32EnumProcesses(arr, ctypes.sizeof(arr), ctypes.byref(needed)):
        return None
    n = needed.value // ctypes.sizeof(w.DWORD)
    if n > len(arr):
        n = len(arr)          # process table overflow -> never index past buffer
    me = _k32.GetCurrentProcessId()
    buf = ctypes.create_unicode_buffer(1024)
    for i in range(n):
        pid = arr[i]
        if not pid or pid == me:
            continue
        h = _k32.OpenProcess(0x1000, False, pid)      # QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            size = w.DWORD(len(buf))
            if not _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                continue
            name = os.path.basename(buf.value).lower()
            if name.endswith(".exe"):
                name = name[:-4]
            if name in CAM_APPS:
                return name
        finally:
            _k32.CloseHandle(h)
    return None


def _is_ours(path: str) -> bool:
    return os.path.basename(path).lower() in (
        "python.exe", "pythonw.exe", "python", "python3")


def _walk(key):
    users = []
    i = 0
    while True:
        try:
            name = winreg.EnumKey(key, i)
        except OSError:
            break
        i += 1
        try:
            sub = winreg.OpenKey(key, name)
        except OSError:
            continue
        try:
            if name == "NonPackaged":
                users.extend(_walk(sub))
            else:
                try:
                    start, _ = winreg.QueryValueEx(sub, "LastUsedTimeStart")
                    stop, _ = winreg.QueryValueEx(sub, "LastUsedTimeStop")
                except OSError:
                    start = stop = 0
                if (stop == 0 and start != 0) or start > stop:
                    users.append(name.replace("#", "\\"))
        finally:
            try:
                winreg.CloseKey(sub)
            except OSError:
                pass
    return users


def _registry_user() -> bool:
    if winreg is None:
        return False
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            root = winreg.OpenKey(hive, WEBCAM)
        except OSError:
            continue
        try:
            for e in _walk(root):
                if not _is_ours(e):
                    return True
        finally:
            try:
                winreg.CloseKey(root)
            except OSError:
                pass
    return False


def _state() -> int:
    global _reg_user, _reg_until
    now = time.time()
    if _grab_until > now:
        return 2
    if _running_cam_app():
        return 2
    if now >= _reg_until:
        _reg_user = _registry_user()
        _reg_until = now + REG_CHECK_S
    if _reg_user:
        return 2
    return 1


def _loop() -> None:
    last = -1
    while True:
        try:
            s = _state()
        except Exception:
            s = 1
        if s != last:
            overlay.set_camera_state(s)
            last = s
        time.sleep(1.0)


def start() -> None:
    threading.Thread(target=_loop, daemon=True).start()
