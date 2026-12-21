"""Restricted local routing for Windows known folders."""
import base64
import ctypes
from pathlib import Path
import re
import subprocess
import uuid


FOLDERS = {
    "desktop": ("Рабочий стол", "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", ("рабочий стол",)),
    "documents": ("Документы", "FDD39AD0-238F-46AF-ADB4-6C85480369C7", ("документы",)),
    "downloads": ("Загрузки", "374DE290-123F-4565-9164-39C4925E467B", ("загрузки", "скачанные файлы")),
    "pictures": ("Изображения", "33E28130-4E1E-4676-835A-98395C3BC3BB", ("изображения", "фотографии", "фото")),
    "videos": ("Видео", "18989B1D-99B5-455B-841C-AB7C74E4DDFC", ("видео", "видеозаписи")),
    "music": ("Музыка", "4BD8D571-6D19-48D3-BE97-422220080E43", ("музыку", "музыка")),
}
ALIASES = {alias: key for key, (_, _, aliases) in FOLDERS.items() for alias in aliases}
ALIASES["папку с фотографиями"] = "pictures"
ADDRESS = re.compile(r"^(?:д?ж[ае]р[вбф]?[ие][сз]|дл[яа]\s*рв[ие]\s*с|jarvis)(?: x)?(?:[\s,.!:?—–-]+|$)")
COMMAND = re.compile(r"(?:пожалуйста,? )?(открой|откройте|открывай|открыть|покажи|покажите)(?: (.*))?")
EMBEDDED_COMMAND = re.compile(r"\b" + COMMAND.pattern)
FOLDER_WORD = re.compile(r"папк|документ|загрузк|фото|изображени|видео|музык|рабочий стол")
MISHEARD_OPEN = re.compile(r"\bоткрыто[йи]\s+папку\b")


def clarify_folder():
    return {"source": "windows", "action": "open_folder", "status": "clarify",
            "answer": "Какую папку открыть? Скажите «Открой» и название: Рабочий стол, Документы, Загрузки, Изображения, Видео или Музыка."}


def known_folder(folder_id):
    guid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(FOLDERS[folder_id][1]).bytes_le)
    ole = ctypes.windll.ole32
    result = ole.CoInitializeEx(None, 2)
    if result not in (0, 1):
        raise OSError("COM initialization failed")
    pointer = ctypes.c_void_p()
    try:
        # Resolve the current registration even if the directory is offline or missing.
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(guid), 0x4000, None, ctypes.byref(pointer)) != 0:
            raise OSError("Known folder unavailable")
        return Path(ctypes.wstring_at(pointer))
    finally:
        ole.CoTaskMemFree(pointer)
        ole.CoUninitialize()


def reveal_folder(path):
    buffer = ctypes.create_unicode_buffer(32768)
    length = ctypes.windll.kernel32.GetSystemDirectoryW(buffer, len(buffer))
    if not 0 < length < len(buffer):
        raise OSError("Windows system directory unavailable")
    powershell = Path(buffer.value) / "WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-File",
         str(Path(__file__).with_name("verify-explorer.ps1"))],
        input=base64.b64encode(str(path).encode("utf-8")) + b"\n", capture_output=True,
        timeout=13, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return result.returncode == 0


def open_folder(folder_id):
    if folder_id not in FOLDERS:
        raise ValueError("Unknown folder identifier")
    label = FOLDERS[folder_id][0]
    try:
        path = known_folder(folder_id)
        if not path.is_absolute() or not path.is_dir():
            return "unavailable", f"Папка «{label}» сейчас недоступна."
        if reveal_folder(path):
            return "ok", f"Папка «{label}» открыта в Проводнике."
    except (OSError, subprocess.SubprocessError):
        pass
    return "unconfirmed", f"Не удалось подтвердить, что Проводник открыл папку «{label}»."


def supervise_folder(text, *, preview=False):
    normalized = " ".join(text.casefold().rstrip(".!?").split())
    normalized = ADDRESS.sub("", normalized, count=1)
    match = COMMAND.fullmatch(normalized)
    if match is None:
        # A misheard address can obscure a folder command. Ask locally without guessing.
        embedded = EMBEDDED_COMMAND.search(normalized)
        if (embedded and FOLDER_WORD.search(embedded[2] or "")) or MISHEARD_OPEN.search(normalized):
            return clarify_folder()
        return None
    target = (match[2] or "").removeprefix("мои ").removesuffix(", пожалуйста")
    if target == "папу с фотографиями" and match[1] not in ("покажи", "покажите"):
        target = "папку с фотографиями"
    folder_id = ALIASES.get(target) or ALIASES.get(target.removeprefix("папку "))
    if folder_id is None:
        if target and match[1] in ("покажи", "покажите") and not FOLDER_WORD.search(target):
            return None
        return clarify_folder()
    if preview:
        return {"source": "windows", "action": "open_folder", "status": "ready"}
    status, answer = open_folder(folder_id)
    return {"source": "windows", "action": "open_folder", "status": status, "answer": answer}
