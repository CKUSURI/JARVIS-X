"""Audio actions with verified Windows media and Core Audio readback."""
from contextlib import ExitStack
import ctypes
from ctypes import wintypes
import json
import os
from pathlib import Path
import re
import subprocess
import uuid

from folder_tools import ADDRESS


def guid(text):
    return (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def com_call(obj, index, types, *args, result=ctypes.c_long):
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    method = ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *types)(table[index])
    value = method(obj, *args)
    if result == ctypes.c_long and value < 0:
        raise OSError(f"Core Audio HRESULT 0x{value & 0xFFFFFFFF:08X}")
    return value


def activate(stack, clsid, iid):
    pointer = ctypes.c_void_p()
    result = ctypes.windll.ole32.CoCreateInstance(guid(clsid), None, 1, guid(iid), ctypes.byref(pointer))
    if result < 0:
        raise OSError("Core Audio COM unavailable")
    stack.callback(com_call, pointer, 2, (), result=ctypes.c_ulong)
    return pointer


ENUMERATOR = ("BCDE0395-E52F-467C-8E3D-C4579291692E", "A95664D2-9614-4F35-A746-DE8DB63617E6")
MEDIA = {
    "пауза": "pause", "поставь музыку на паузу": "pause",
    "возобнови воспроизведение": "play", "продолжи воспроизведение": "play",
    "следующий трек": "next", "предыдущий трек": "previous", "что играет": "status",
}


def media_action(operation):
    executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    process = subprocess.run(
        [str(executable), "-NoProfile", "-NonInteractive", "-File", str(Path(__file__).with_name("windows-media.ps1"))],
        input=(operation + "\n").encode("ascii"), capture_output=True, timeout=16,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if process.returncode:
        raise OSError("Windows media session check failed")
    return json.loads(process.stdout)


class PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", ctypes.c_ubyte * 16), ("pid", wintypes.DWORD)]


class PropertyValue(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3),
                ("value", ctypes.c_void_p), ("extra", ctypes.c_void_p)]


def endpoint_id(endpoint):
    pointer = ctypes.c_void_p()
    com_call(endpoint, 5, (ctypes.c_void_p,), ctypes.byref(pointer))
    try:
        return ctypes.wstring_at(pointer)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(pointer)


def endpoint_name(endpoint):
    store = ctypes.c_void_p()
    com_call(endpoint, 4, (wintypes.DWORD, ctypes.c_void_p), 0, ctypes.byref(store))
    value = PropertyValue()
    try:
        key = PropertyKey(guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)
        com_call(store, 5, (ctypes.c_void_p, ctypes.c_void_p), ctypes.byref(key), ctypes.byref(value))
        return ctypes.wstring_at(value.value) if value.type == 31 and value.value else None
    finally:
        ctypes.windll.ole32.PropVariantClear(ctypes.byref(value))
        com_call(store, 2, (), result=ctypes.c_ulong)


def default_endpoint_id(enumerator):
    endpoint = ctypes.c_void_p()
    com_call(enumerator, 4, (ctypes.c_int, ctypes.c_int, ctypes.c_void_p), 0, 1, ctypes.byref(endpoint))
    try:
        return endpoint_id(endpoint)
    finally:
        com_call(endpoint, 2, (), result=ctypes.c_ulong)


def available_outputs(enumerator, stack):
    collection = ctypes.c_void_p()
    com_call(enumerator, 3, (ctypes.c_int, wintypes.DWORD, ctypes.c_void_p), 0, 1, ctypes.byref(collection))
    stack.callback(com_call, collection, 2, (), result=ctypes.c_ulong)
    count = wintypes.UINT()
    com_call(collection, 3, (ctypes.c_void_p,), ctypes.byref(count))
    available = []
    for index in range(count.value):
        endpoint = ctypes.c_void_p()
        com_call(collection, 4, (wintypes.UINT, ctypes.c_void_p), index, ctypes.byref(endpoint))
        stack.callback(com_call, endpoint, 2, (), result=ctypes.c_ulong)
        name = endpoint_name(endpoint)
        if name:
            available.append((name, endpoint_id(endpoint)))
    return available


def outputs(target=None):
    ole = ctypes.windll.ole32
    if ole.CoInitializeEx(None, 2) < 0:
        raise OSError("COM initialization failed")
    with ExitStack() as stack:
        stack.callback(ole.CoUninitialize)
        enumerator = activate(stack, *ENUMERATOR)
        current = default_endpoint_id(enumerator)
        available = available_outputs(enumerator, stack)
        if target is None:
            return "ok", ", ".join(name + (" (выход мультимедиа)" if key == current else "")
                                   for name, key in available) or "Активных устройств нет."
        matches = [(name, key) for name, key in available if target.casefold() in name.casefold()]
        exact = [(name, key) for name, key in matches if name.casefold() == target.casefold()]
        matches = exact or matches
        if len(matches) != 1:
            return "clarify", "Укажите точное название одного активного устройства воспроизведения."
        name, key = matches[0]
        if key != current:
            # Windows desktop PolicyConfig. Unsupported versions return an honest failure.
            policy = activate(stack, "870AF99C-171D-4F9E-AF0D-E63DF40C2BC9", "F8679F50-850A-41CF-9C72-430F290290C8")
            com_call(policy, 13, (ctypes.c_wchar_p, ctypes.c_int), key, 1)
        if default_endpoint_id(enumerator) != key:
            return "unconfirmed", "Windows не подтвердила смену выхода мультимедиа."
        return "ok", f"Выход мультимедиа Windows: {name}."


def volume_action(operation, value=None, *, endpoint_key=None):
    ole = ctypes.windll.ole32
    if ole.CoInitializeEx(None, 2) < 0:
        raise OSError("COM initialization failed")
    with ExitStack() as stack:
        stack.callback(ole.CoUninitialize)
        enumerator = activate(stack, *ENUMERATOR)
        endpoint = ctypes.c_void_p()
        if endpoint_key is None:
            com_call(enumerator, 4, (ctypes.c_int, ctypes.c_int, ctypes.c_void_p), 0, 1, ctypes.byref(endpoint))
        else:
            com_call(enumerator, 5, (ctypes.c_wchar_p, ctypes.c_void_p), endpoint_key, ctypes.byref(endpoint))
        stack.callback(com_call, endpoint, 2, (), result=ctypes.c_ulong)
        volume = ctypes.c_void_p()
        com_call(endpoint, 3, (ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p),
                 guid("5CDF2C82-841E-4546-9722-0CF74078229A"), 23, None, ctypes.byref(volume))
        stack.callback(com_call, volume, 2, (), result=ctypes.c_ulong)
        level, muted = ctypes.c_float(), wintypes.BOOL()
        com_call(volume, 9, (ctypes.c_void_p,), ctypes.byref(level))
        expected = None
        if operation in ("volume", "relative"):
            expected = value if operation == "volume" else max(0, min(100, round(level.value * 100) + value))
            if not isinstance(expected, int) or not 0 <= expected <= 100:
                raise ValueError("Volume must be 0–100")
            com_call(volume, 7, (ctypes.c_float, ctypes.c_void_p), expected / 100, None)
        if operation == "mute":
            com_call(volume, 14, (wintypes.BOOL, ctypes.c_void_p), value, None)
        com_call(volume, 9, (ctypes.c_void_p,), ctypes.byref(level))
        com_call(volume, 15, (ctypes.c_void_p,), ctypes.byref(muted))
        percent = round(level.value * 100)
        confirmed = (expected is None or abs(percent - expected) <= 1) and (
            operation != "mute" or bool(muted.value) == value
        )
        return percent, bool(muted.value), confirmed


def audio_from_text(text, *, preview=False, allow_settings=True):
    phrase = ADDRESS.sub("", " ".join(text.casefold().rstrip(".!?").split()), count=1)
    absolute = re.fullmatch(r"(?:(?:установи|поставь|сделай) )?(?:громкость|звук)(?: на)? (-?\d{1,4})(?:\s*%| процент(?:а|ов)?)?", phrase)
    relative = re.fullmatch(r"(?:сделай )?(?:звук )?(потише|погромче)(?: на (\d{1,3})(?:\s*%| процент(?:а|ов)?)?)?", phrase)
    outcome = {"source": "windows", "action": "audio_endpoint"}
    if phrase in MEDIA:
        outcome["action"] = "media_session"
        if preview:
            return {**outcome, "status": "ready"}
        try:
            result = media_action(MEDIA[phrase])
        except (OSError, ValueError, subprocess.SubprocessError):
            result = {"status": "unavailable"}
        status = result["status"]
        if status == "ok":
            state = {"Playing": "воспроизведение", "Paused": "пауза", "Stopped": "остановлено"}
            answer = f"Windows подтвердила состояние «{state.get(result['playback'], result['playback'])}»."
            if result.get("title"):
                answer += f" Трек: {result['title']}."
        else:
            answer = {
                "missing": "Активная медиасессия Windows не найдена.",
                "unconfirmed": "Медиасессия не подтвердила изменение.",
            }.get(status, "Не удалось получить состояние медиасессии Windows.")
        return {**outcome, "status": status, "answer": answer}
    device = re.fullmatch(r"(?:выбери|переключи) (?:выход|устройство воспроизведения)(?: на)? (.{1,120})", phrase)
    if device or phrase in ("покажи устройства воспроизведения", "список устройств воспроизведения"):
        if device and not allow_settings:
            return {**outcome, "status": "blocked", "answer": "Выберите выход Windows текстовой командой в HUD."}
        if preview:
            return {**outcome, "status": "ready"}
        try:
            status, answer = outputs(device[1] if device else None)
        except OSError:
            status, answer = "unavailable", "Windows не предоставила доступ к устройствам воспроизведения."
        return {**outcome, "status": status, "answer": answer}
    if absolute:
        operation, value = "volume", int(absolute[1])
        if not 0 <= value <= 100:
            return {**outcome, "status": "clarify", "answer": "Укажите громкость от 0 до 100 процентов."}
    elif relative:
        operation, value = "relative", (int(relative[2] or 10) if relative[1] == "погромче" else -int(relative[2] or 10))
    elif phrase in ("отключи звук", "выключи звук", "включи звук"):
        operation, value = "mute", phrase != "включи звук"
    elif phrase in ("какая громкость", "покажи громкость", "уровень громкости"):
        operation, value = "read", None
    else:
        return None
    if operation != "read" and not allow_settings:
        return {**outcome, "status": "blocked", "answer": "Измените системную громкость текстовой командой в HUD."}
    if preview:
        return {**outcome, "status": "ready"}
    try:
        percent, muted, confirmed = volume_action(operation, value)
    except OSError:
        return {**outcome, "status": "unavailable", "answer": "Устройство воспроизведения Windows недоступно."}
    state = "звук отключён" if muted else "звук включён"
    prefix = "" if confirmed else "Изменение не подтверждено. "
    return {**outcome, "status": "ok" if confirmed else "unconfirmed",
            "answer": f"{prefix}Громкость Windows {percent}%, {state}."}
