"""Hide the shell around the existing run-hud.ps1 entry point."""
import ctypes
import msvcrt
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent


def focus_existing():
    user32 = ctypes.WinDLL("user32")
    user32.FindWindowW.restype = ctypes.c_void_p
    hwnd = user32.FindWindowW(None, "JARVIS X")
    if not hwnd:
        return False
    user32.ShowWindow(ctypes.c_void_p(hwnd), 9)  # SW_RESTORE
    user32.SetForegroundWindow(ctypes.c_void_p(hwnd))
    return True


def main():
    state = ROOT / "state"
    state.mkdir(exist_ok=True)
    with (state / "launcher.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            focus_existing()
            return
        if focus_existing():
            return
        with (state / "launcher.log").open("wb") as log:
            shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            result = subprocess.run(
                [str(shell), "-NoProfile", "-NonInteractive", "-File", str(ROOT / "run-hud.ps1")],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        if result.returncode:
            raise RuntimeError(f"Launcher exited {result.returncode}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, KeyError) as error:
        ctypes.windll.user32.MessageBoxW(
            None, f"Не удалось открыть JARVIS X. Подробности в state/launcher.log.\n{error}",
            "Ошибка запуска JARVIS X", 0x10,
        )
        sys.exit(1)
