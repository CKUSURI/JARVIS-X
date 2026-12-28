"""Short-lived, single-use confirmation for text-initiated window closing."""
from contextlib import closing
from hashlib import sha256
import re
from secrets import token_hex
import sqlite3
import subprocess
import time
from pathlib import Path

from app_tools import APPS, windows_app
from folder_tools import ADDRESS


CONFIRM_SECONDS = 60
DATABASE = Path(__file__).resolve().parent / "state" / "text-close.sqlite3"


def close_command(text):
    phrase = ADDRESS.sub("", " ".join(text.casefold().rstrip(".!?").split()), count=1)
    return re.fullmatch(r"(закрой|подтверждаю закрытие) (?:приложение |окно )?(.+)", phrase)


class CloseSession:
    """The parent keeps the current request across short-lived HUD workers."""
    def __init__(self):
        self.session = token_hex(16)
        self.request = token_hex(16)

    def context(self, text):
        match = close_command(text)
        if match and match[1] == "закрой":
            self.request = token_hex(16)
        return self.session + ":" + self.request


def close_from_text(text, context):
    match = close_command(text)
    if not match:
        return None
    result = {"source": "windows", "action": "close_app"}
    verb, name = match.groups()
    app = APPS.get(name)
    if app != "notepad" and app != "calculator":
        return {**result, "status": "blocked", "answer": "Закрытие доступно для Блокнота и Калькулятора."}
    if not context or not re.fullmatch(r"[0-9a-f]{32}:[0-9a-f]{32}", context):
        return {**result, "status": "blocked",
                "answer": "Для закрытия используйте один сеанс HUD или --chat."}
    session, request = (sha256(part.encode("ascii")).hexdigest() for part in context.split(":"))
    try:
        DATABASE.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(DATABASE)) as db, db:
            # Legacy app-only tickets cannot establish ownership.
            db.execute("""CREATE TABLE IF NOT EXISTS close_requests (
                       session TEXT PRIMARY KEY, request TEXT, app TEXT, expires REAL,
                       pid INTEGER, hwnd INTEGER, started TEXT)""")
            if verb == "закрой":
                # Windows monotonic time is shared by HUD workers. Reject legacy Unix deadlines.
                now = time.monotonic()
                db.execute("DELETE FROM close_requests WHERE session=? OR expires<=? OR expires>?",
                           (session, now, now + CONFIRM_SECONDS))
                prepared = windows_app("prepare_close", app)
                if prepared["status"] != "ready":
                    return {**result, "status": "missing", "answer": "Не найдено однозначное окно для закрытия."}
                db.execute("INSERT INTO close_requests VALUES (?,?,?,?,?,?,?)",
                           (session, request, app, time.monotonic() + CONFIRM_SECONDS,
                            prepared["pid"], prepared["hwnd"], prepared["started"]))
                return {**result, "status": "confirmation_required",
                        "answer": f"В течение минуты введите «Подтверждаю закрытие {name}»."}
            ticket = db.execute("""DELETE FROM close_requests WHERE session=? AND request=? AND app=?
                                   RETURNING expires,pid,hwnd,started""", (session, request, app)).fetchone()
        now = time.monotonic()
        if not ticket or not isinstance(ticket[0], (int, float)) or not now < ticket[0] <= now + CONFIRM_SECONDS:
            return {**result, "status": "blocked", "answer": "Действующее подтверждение отсутствует. Снова запросите закрытие окна."}
        status = windows_app("close_app", app, dict(zip(("pid", "hwnd", "started"), ticket[1:])))["status"]
        return {**result, "status": status, "answer": {
            "ok": "Windows подтвердила закрытие окна.",
            "pending": "Запрос на закрытие отправлен. Проверьте окно приложения и диалог сохранения.",
        }.get(status, "Исходное окно изменилось или Windows отклонила закрытие.")}
    except (OSError, sqlite3.Error, ValueError, subprocess.SubprocessError):
        return {**result, "status": "unavailable", "answer": "Windows не подтвердила закрытие окна."}
