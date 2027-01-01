"""Local Start menu lookup and bounded application launch."""
import base64
import json
import re
import subprocess
from pathlib import Path
import os

import native_launch
from folder_tools import ADDRESS


APPS = {
    "steam": "steam", "стим": "steam",
    "discord": "discord", "дискорд": "discord",
    "telegram": "telegram", "telegram desktop": "telegram", "телеграм": "telegram", "телеграмм": "telegram",
    "chrome": "chrome", "хром": "chrome", "гугл хром": "chrome",
    "google chrome": "chrome", "браузер": "browser",
    "edge": "edge", "эдж": "edge", "microsoft edge": "edge",
    "firefox": "firefox", "файрфокс": "firefox",
    "калькулятор": "calculator", "кокулятор": "calculator", "коккулятор": "calculator",
    "колкулятор": "calculator", "блокнот": "notepad",
}


def windows_app(operation, target, ticket=None):
    if operation == "launch_app" and target in native_launch.APPS:
        return {"status": native_launch.request(target)}
    payload = base64.b64encode(json.dumps({"operation": operation, "target": target, "ticket": ticket},
                                         ensure_ascii=False).encode()).decode("ascii")
    powershell = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-File", str(Path(__file__).with_name("windows-apps.ps1"))],
        input=(payload + "\n").encode("ascii"), capture_output=True, timeout=16,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode:
        raise OSError("Windows application catalog failed")
    return json.loads(result.stdout)


def supervise_app(text, *, preview=False):
    phrase = ADDRESS.sub("", " ".join(text.casefold().rstrip(".!?").split()), count=1)
    window_commands = {"сверни": "minimize_app", "разверни": "maximize_app", "восстанови": "restore_app",
                       "переключись на": "switch_app"}
    match = re.fullmatch(
        r"(?:пожалуйста,? )?(запусти|запустить|открой|откройте|открыть|открывай|найди|поищи|закрой|сверни|разверни|восстанови|переключись на) (.+)",
        phrase,
    )
    if not match:
        return None
    verb, target = match.groups()
    explicit = re.match(r"^(?:программу|приложение|окно)\s+(.+)$", target)
    target = (explicit[1] if explicit else target).strip('«»"')
    if not explicit and target not in APPS and verb not in ("запусти", "запустить", "закрой", *window_commands):
        return None
    operation = "find_app" if verb in ("найди", "поищи") else "launch_app"
    operation = window_commands.get(verb, operation)
    if verb == "закрой":
        return {"source": "windows", "action": "close_app", "status": "blocked",
                "answer": "Безопасное закрытие приложений ещё не доступно. Проверьте несохранённые документы в окне приложения."}
    action = {"source": "windows", "action": operation}
    if not re.fullmatch(r"[a-zа-яё0-9][a-zа-яё0-9 .+-]{0,59}", target):
        return {**action, "status": "clarify", "answer": "Назовите одно приложение из меню «Пуск»."}
    app_id = APPS.get(target)
    if operation == "find_app":
        key = {"steam": "steam", "discord": "discord", "chrome": "chrome",
               "edge": "edge", "firefox": "firefox", "telegram": "telegram"}.get(app_id, target)
    else:
        key = "active" if verb in window_commands and target == "активное окно" else app_id
    if key == "browser" and verb in window_commands:
        return {**action, "status": "clarify", "answer": "Укажите название браузера."}
    if not key:
        return {**action, "status": "blocked", "answer": "Назовите приложение из проверенного каталога."}
    if preview:
        return {**action, "status": "ready"}
    try:
        result = windows_app(operation, key)
    except (OSError, ValueError, subprocess.SubprocessError):
        return {**action, "status": "unavailable", "answer": "Не удалось получить ответ от Windows."}
    status = result["status"]
    if operation == "find_app":
        names = result.get("names", [])
        answer = "Найдено в меню «Пуск»: " + ", ".join(names) if names else "В меню «Пуск» ничего не найдено."
    elif operation == "launch_app":
        name = result.get("name", target)
        if key in native_launch.APPS:
            return {**action, "status": status, "answer": {
                "ok": f"Видимое окно приложения «{name}» найдено.",
                "already_running": f"Окно приложения «{name}» уже открыто.",
                "started": "Процесс запущен, но появление окна не подтверждено.",
                "denied": "Windows отказала в запуске приложения.",
                "missing": "Системное приложение не найдено.",
                "timeout": "Время ожидания истекло. Проверьте окно перед повтором.",
            }.get(status, "Windows не подтвердила запуск приложения.")}
        answer = {
            "ok": f"Windows подтвердила запуск {name}.",
            "already_running": f"Приложение {name} уже запущено.",
            "missing": f"Проверенная запись {name} в меню «Пуск» не найдена.",
        }.get(status, f"Windows не подтвердила запуск {name}.")
    else:
        answer = {
            "ok": f"Windows подтвердила действие с окном {result.get('name', target)}.",
            "missing": "Подходящее открытое окно не найдено.",
            "blocked": "Активное окно не входит в каталог разрешённых приложений.",
            "unsupported": "Это окно не поддерживает разворачивание на весь экран.",
        }.get(status, "Windows не подтвердила изменение окна.")
    return {**action, "status": status, "answer": answer}
