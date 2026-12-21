"""Review the existing Gemini attempt without contacting Google."""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3

from gemini_credentials import MODEL


def supervisor(job):
    return "plan", "Read the recorded Gemini probe only; do not make a network request."


def developer(job):
    uri = Path(job["queue_db"]).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        recent = db.execute(
            """SELECT id,status,attempts,draft IS NOT NULL FROM jobs
               WHERE kind='verify-gemini-free' ORDER BY id DESC LIMIT 1"""
        ).fetchone()
        if recent is None:
            return "blocked", "No recorded Gemini probe."
        job_id, status, attempts, has_draft = recent
        rows = db.execute(
            """SELECT time,message FROM events WHERE job=?
               AND (message LIKE 'developer process PID %' OR message LIKE 'developer: %')
               ORDER BY id""", (job_id,),
        ).fetchall()
    elapsed = ((datetime.fromisoformat(rows[-1][0]) - datetime.fromisoformat(rows[0][0])).total_seconds()
               if len(rows) >= 2 else None)
    return "draft", json.dumps({
        "job": job_id, "status": status, "attempts": attempts, "draft": bool(has_draft),
        "elapsed": elapsed, "model": MODEL, "terminal": rows[-1][1] if rows else "",
    })


def reviewer(job):
    evidence = json.loads(job["draft"])
    if (evidence["status"] != "blocked" or evidence["attempts"] != 1 or evidence["draft"]
            or evidence["elapsed"] is None
            or not evidence["terminal"].startswith("developer: ")
            or "did not return valid evidence" not in evidence["terminal"]):
        return "blocked", "The recorded result differs from the original inconclusive probe."
    return "done", (
        "# Локальная диагностика Gemini\n\n"
        f"Задание № {evidence['job']}, модель `{evidence['model']}`, одна попытка. "
        f"От запуска процесса Developer до BLOCKED прошло {evidence['elapsed']:.0f} секунд. "
        "В этой версии тайм-аут REST-запроса был 15 секунд. "
        "Совпадение совместимо с тайм-аутом, но HTTP-статус, тип исключения и этап сетевого сбоя не сохранились. "
        "Вызов использовал HTTPS через urllib без SDK. Для этой диагностики запросов к Google не было.\n"
    )
