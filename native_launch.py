"""One bounded helper for built-in Windows apps. Never accept a command line."""
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess
import sys
import time


APPS = {
    "notepad": ("notepad.exe", "Microsoft.WindowsNotepad_8wekyb3d8bbwe"),
    "calculator": ("calc.exe", "Microsoft.WindowsCalculator_8wekyb3d8bbwe"),
}
RESULTS = ("ok", "already_running", "started", "denied", "missing", "unavailable")


def system_directory():
    buf = c.create_unicode_buffer(32768)
    size = c.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
    if not 0 < size < len(buf) or not Path(buf.value).is_absolute():
        raise OSError
    return Path(buf.value)


def visible(executable, family):
    kernel, user = c.windll.kernel32, c.windll.user32
    kernel.OpenProcess.restype = w.HANDLE
    found = False

    @c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    def visit(hwnd, _):
        nonlocal found
        window = w.HWND(hwnd)
        if not user.IsWindowVisible(window):
            return True
        pid = w.DWORD()
        if not user.GetWindowThreadProcessId(window, c.byref(pid)):
            return True
        process = w.HANDLE(kernel.OpenProcess(0x1000, False, pid))  # QUERY_LIMITED_INFORMATION
        if not process:
            return True
        try:
            buf = c.create_unicode_buffer(32768)
            size = w.DWORD(len(buf))
            if not kernel.QueryFullProcessImageNameW(process, 0, buf, c.byref(size)):
                return True
            matches = Path(buf.value) == executable
            if not matches:
                size.value = len(buf)
                matches = (kernel.GetPackageFamilyName(process, c.byref(size), buf) == 0
                           and buf.value == family)
            if matches:
                cloaked = w.DWORD()
                if (c.windll.dwmapi.DwmGetWindowAttribute(window, 14, c.byref(cloaked), 4) == 0
                        and not cloaked.value and user.IsWindowVisible(window)):
                    found = True
        finally:
            kernel.CloseHandle(process)
        return not found

    if not user.EnumWindows(visit, 0) and not found:
        raise OSError
    return found


def launch(key):
    filename, family = APPS[key]
    executable = system_directory() / filename
    if visible(executable, family):
        return "already_running"
    try:
        child = subprocess.Popen([str(executable)], executable=str(executable), shell=False,
                                 cwd=executable.parent, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except FileNotFoundError:
        return "missing"
    except PermissionError:
        return "denied"
    deadline = time.monotonic() + 7
    while time.monotonic() < deadline:
        if visible(executable, family):
            return "ok"
        time.sleep(.25)
    # Packaged apps may hand off to a different process. Never kill or retry.
    child.poll()
    return "started"


def request(key):
    if key not in APPS:
        return "blocked"
    try:
        result = subprocess.run([sys.executable, "-I", "-S", str(Path(__file__).absolute()), key],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                timeout=10, creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired:
        return "timeout"
    index = result.returncode - 20
    return RESULTS[index] if 0 <= index < len(RESULTS) else "unavailable"


if __name__ == "__main__":
    if os.name != "nt" or len(sys.argv) != 2 or sys.argv[1] not in APPS:
        sys.exit(1)
    try:
        sys.exit(20 + RESULTS.index(launch(sys.argv[1])))
    except OSError:
        sys.exit(1)
