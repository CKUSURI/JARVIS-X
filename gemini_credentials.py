"""Import a local Gemini credential into Windows user-scoped DPAPI."""
import argparse
import base64
from contextlib import closing, contextmanager
import ctypes
from ctypes import wintypes
import json
import msvcrt
import os
from pathlib import Path
import re
import sqlite3
import tempfile
import time
import uuid


ROOT = Path(__file__).resolve().parent
STATE = ROOT / "state"
MODEL = "gemini-3.1-flash-lite"
MAX_CONFIRMATION_AGE = 86400
EXPIRY_WARNING_SECONDS = 3600


class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]


def dpapi(data, decrypt=False):
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    routine = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    routine.argtypes = [ctypes.POINTER(Blob), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(Blob)]
    routine.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    buffer = (ctypes.c_ubyte * len(data)).from_buffer_copy(data)
    source, result = Blob(len(data), buffer), Blob()
    try:
        if not routine(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise OSError("Windows DPAPI could not process the local credential.")
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(buffer, 0, len(data))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            kernel.LocalFree(result.data)


def private(state):
    return state / "private"


@contextmanager
def profile_lock(state):
    folder = private(state)
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "gemini.lock").open("a+b") as lock:
        lock.seek(0)
        msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def write_profile(state, profile):
    folder = private(state)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=folder, delete=False) as handle:
        temporary = Path(handle.name)
    try:
        temporary.write_text(json.dumps(profile), encoding="utf-8")
        os.replace(temporary, folder / "gemini.dpapi.json")
    finally:
        temporary.unlink(missing_ok=True)


def import_key(path, state=STATE, confirm_free=False):
    with path.open(encoding="utf-8-sig") as source:
        key = source.read(2049).strip()
    if not re.fullmatch(r"(?:AQ\.)?[A-Za-z0-9_-]{20,200}", key):
        raise ValueError("Ожидается текстовый файл с одним ключом, без кавычек и имени переменной.")
    profile = {
        "id": uuid.uuid4().hex,
        "model": MODEL,
        "free_confirmed_at": time.time() if confirm_free else None,
        "protected": base64.b64encode(dpapi(key.encode("ascii"))).decode("ascii"),
    }
    with profile_lock(state):
        write_profile(state, profile)


def read_profile(state):
    try:
        profile = json.loads((private(state) / "gemini.dpapi.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None, "Файл ключа Gemini ещё не импортирован."
    except (OSError, ValueError):
        return None, "Защищённый профиль Gemini недоступен."
    if not isinstance(profile, dict) or not re.fullmatch(r"[a-f0-9]{32}", str(profile.get("id"))) or profile.get("model") != MODEL:
        return None, "Защищённый профиль Gemini недействителен."
    return profile, ""


def seconds_left(profile):
    stamp = profile.get("free_confirmed_at")
    now = time.time()
    if not isinstance(stamp, (int, float)) or not now - MAX_CONFIRMATION_AGE < stamp <= now:
        return 0
    return MAX_CONFIRMATION_AGE - (now - stamp)


def profile_status(state):
    profile, reason = read_profile(state)
    if profile is None:
        return None, reason
    if not seconds_left(profile):
        return None, "Нужно актуальное подтверждение Free Tier и отсутствия подключённого биллинга."
    return profile, ""


def unlock(profile):
    try:
        return dpapi(base64.b64decode(profile["protected"], validate=True), decrypt=True).decode("ascii")
    except (KeyError, OSError, ValueError):
        raise ValueError("Ключ Gemini недоступен для текущего пользователя Windows.") from None


def reviewed(state, profile):
    database = state / "queue.sqlite3"
    try:
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            approved = db.execute(
                "SELECT result FROM jobs WHERE kind='verify-gemini-free' AND status='done' ORDER BY id DESC LIMIT 1"
            ).fetchone()
        if approved and isinstance(approved[0], str):
            evidence = json.loads(approved[0])
            if (evidence.get("profile_id") == profile["id"] and evidence.get("accepted") is True
                    and evidence.get("model") == MODEL and evidence.get("probe_requests") == 1):
                return True
    except (sqlite3.Error, ValueError, AttributeError):
        pass
    return False


def approved_profile(state):
    profile, _ = profile_status(state)
    return profile if profile and reviewed(state, profile) else None


def confirmation_status(state):
    profile, reason = read_profile(state)
    if profile is None:
        return "Ollama", reason, False, False
    if not reviewed(state, profile):
        return "Ollama", "Профиль Gemini ждёт успешной проверки Reviewer.", False, False
    remaining = seconds_left(profile)
    if not remaining:
        return "Ollama", "Подтверждение Free Tier истекло. Используется Ollama.", True, True
    minutes = max(1, round(remaining / 60))
    if remaining <= EXPIRY_WARNING_SECONDS:
        return "Gemini", f"Free Tier истекает через {minutes} мин. Подтверди тариф до переключения.", True, True
    return "Gemini", f"Free Tier подтверждён ещё на {minutes // 60} ч {minutes % 60:02d} мин.", True, False


def renew_confirmation(state=STATE, *, attested=False):
    if attested is not True:
        raise ValueError("Подтверди Free Tier и отсутствие подключённого биллинга.")
    with profile_lock(state):
        profile, reason = read_profile(state)
        if profile is None or not reviewed(state, profile):
            raise ValueError(reason or "Профиль Gemini ещё не прошёл проверку Reviewer.")
        profile["free_confirmed_at"] = time.time()
        write_profile(state, profile)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    local_app_data = os.environ.get("LOCALAPPDATA")
    default = Path(local_app_data) / "JARVIS-X" / "gemini-key.txt" if local_app_data else None
    parser.add_argument("--file", type=Path)
    parser.add_argument("--confirm-free-project", action="store_true",
                        help="Подтверждаю Free Tier без подключённого биллинга в Google AI Studio.")
    parser.add_argument("--renew-free-project", action="store_true",
                        help="Продлить подтверждение ранее проверенного профиля без ввода ключа.")
    args = parser.parse_args()
    if args.renew_free_project:
        if args.file is not None:
            parser.error("--renew-free-project не принимает файл ключа.")
        try:
            renew_confirmation(attested=args.confirm_free_project)
        except (OSError, ValueError):
            parser.exit(1, "Продление не выполнено. Нужны подтверждение тарифа и одобренный профиль.\n")
        print("Подтверждение Free Tier продлено на 24 часа. Запрос к Google не отправлялся.")
        return
    source = args.file or default
    if source is None:
        parser.error("Укажи путь к файлу через --file.")
    try:
        import_key(source, confirm_free=args.confirm_free_project)
    except FileNotFoundError:
        parser.exit(1, "Файл ключа не найден. Укажите путь через --file или поместите файл в %LOCALAPPDATA%/JARVIS-X/gemini-key.txt.\n")
    except (OSError, ValueError):
        parser.exit(1, "Импорт не выполнен. Проверьте доступность файла, его формат и профиль Windows.\n")
    print("Ключ зашифрован через Windows DPAPI. Исходный файл сохранён на месте.")


if __name__ == "__main__":
    main()
