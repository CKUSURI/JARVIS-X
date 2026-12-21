"""Short-lived, single-use confirmation for text-initiated window closing."""
from contextlib import closing
import re
import sqlite3
import subprocess
import time
from pathlib import Path

from app_tools import APPS, windows_app
from folder_tools import ADDRESS


DATABASE = Path(__file__).resolve().parent / "state" / "text-close.sqlite3"


def close_from_text(text):
    phrase = ADDRESS.sub("", " ".join(text.casefold().rstrip(".!?").split()), count=1)
    match = re.fullmatch(r"(закрой|подтверждаю закрытие) (?:приложение |окно )?(.+)", phrase)
    if not match:
        return None
    result = {"source": "windows", "action": "close_app"}
    verb, name = match.groups()
    app = APPS.get(name)
    if app != "notepad" and app != "calculator":
        return {**result, "status": "blocked", "answer": "Закрытие доступно для Блокнота и Калькулятора."}
    try:
        DATABASE.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(DATABASE)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS pending (app TEXT PRIMARY KEY, expires REAL, pid INTEGER, hwnd INTEGER, started TEXT)")
            if verb == "закрой":
                db.execute("DELETE FROM pending")
                prepared = windows_app("prepare_close", app)
                if prepared["status"] != "ready":
                    return {**result, "status": "missing", "answer": "Не найдено однозначное окно для закрытия."}
                db.execute("INSERT INTO pending VALUES (?,?,?,?,?)",
                           (app, time.time() + 60, prepared["pid"], prepared["hwnd"], prepared["started"]))
                return {**result, "status": "confirmation_required",
                        "answer": f"В течение минуты введите «Подтверждаю закрытие {name}»."}
            ticket = db.execute("DELETE FROM pending WHERE app=? RETURNING expires,pid,hwnd,started", (app,)).fetchone()
        if not ticket or ticket[0] < time.time():
            return {**result, "status": "blocked", "answer": "Действующее подтверждение отсутствует. Снова запросите закрытие окна."}
        status = windows_app("close_app", app, dict(zip(("pid", "hwnd", "started"), ticket[1:])))["status"]
        return {**result, "status": status, "answer": {
            "ok": "Windows подтвердила закрытие окна.",
            "pending": "Запрос на закрытие отправлен. Проверьте окно приложения и диалог сохранения.",
        }.get(status, "Исходное окно изменилось или Windows отклонила закрытие.")}
    except (OSError, sqlite3.Error, ValueError, subprocess.SubprocessError):
        return {**result, "status": "unavailable", "answer": "Windows не подтвердила закрытие окна."}
