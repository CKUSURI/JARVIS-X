"""Verify a bounded sequence of local text commands before executing it."""
from contextlib import ExitStack, closing, contextmanager
from functools import partial
import msvcrt
from pathlib import Path
import re
import sqlite3
import time

from app_tools import supervise_app
from folder_tools import ADDRESS, supervise_folder
from text_audio import audio_from_text
from text_files import files_from_text, fingerprint, open_saved_folder_from_text, voice_file_from_text


DATABASE = Path(__file__).resolve().parent / "state" / "text-plans.sqlite3"
VERBS = (
    r"откройте?|открой|открыть|открывай|запусти(?:ть)?|установи|поставь|сделай|"
    r"громкость|звук|выключи|включи|отключи|выбери|найди|поищи|создай|"
    r"скопируй|перемести|удали|перезапиши|закрой|подтверждаю|сверни|разверни|"
    r"восстанови|переключись|переключи|покажи|пауза|возобнови|продолжи|следующий|предыдущий|какая громкость"
)
START = re.compile(rf"^(?:{VERBS})\b", re.IGNORECASE)
SEPARATOR = re.compile(
    rf"(?:,\s*(?:(?:и\s+)?(?:затем|потом)\s+|а\s+затем\s+|и\s+)?|;\s*|"
    rf"\s+(?:(?:и\s+)?(?:затем|потом)\s+|и\s+))(?=(?:{VERBS})\b)", re.IGNORECASE,
)
SUCCESS = {"ok", "already_running"}
TRANSFER_ACTIONS = {"copy_file", "move_file"}


def split_plan(text):
    phrase = text.strip().rstrip(".!?")
    address = ADDRESS.match(phrase.casefold())
    if address:
        phrase = phrase[address.end():]
    if not START.match(phrase):
        return []
    masked = re.sub(r'"[^"]*(?:"|$)', lambda match: "~" * len(match[0]), phrase)
    starts = list(SEPARATOR.finditer(masked))
    if not starts:
        return []
    positions = [0, *(match.end() for match in starts)]
    ends = [*(match.start() for match in starts), len(phrase)]
    return [phrase[start:end].strip() for start, end in zip(positions, ends)]


@contextmanager
def plan_lock():
    with ExitStack() as stack:
        try:
            DATABASE.parent.mkdir(exist_ok=True)
            lock = stack.enter_context(DATABASE.with_suffix(".lock").open("a+b"))
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as error:
            raise PlanBusy from error
        yield


class PlanBusy(RuntimeError):
    """The execution lock could not be acquired."""


def route(text, *, preview=False, before_publish=None, voice=False):
    handlers = (audio_from_text, files_from_text, supervise_app, open_saved_folder_from_text, supervise_folder)
    if voice:
        handlers = (partial(audio_from_text, allow_settings=False), voice_file_from_text, supervise_app,
                    open_saved_folder_from_text, supervise_folder)
    for handler in handlers:
        if handler is files_from_text and before_publish is not None:
            result = handler(text, before_publish=before_publish)
        else:
            result = handler(text, preview=True) if preview else handler(text)
        if result is not None:
            return result
    return {"status": "blocked", "action": "unknown", "answer": "Действие отсутствует в локальном каталоге."}


def inspect_plan(text):
    match = re.fullmatch(r"покажи (?:последний план|план (\d{1,9}))[.!?]?", text.strip(), re.IGNORECASE)
    if not match:
        return None
    result = {"source": "windows", "action": "plan_history"}
    try:
        with closing(sqlite3.connect(DATABASE.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            if match[1]:
                row = db.execute("SELECT id,status FROM plans WHERE id=?", (int(match[1]),)).fetchone()
            else:
                row = db.execute("SELECT id,status FROM plans ORDER BY id DESC LIMIT 1").fetchone()
            if row:
                steps = db.execute("SELECT number,command,status,detail FROM steps WHERE plan=? ORDER BY number",
                                   (row[0],)).fetchall()
    except sqlite3.Error:
        row = None
    if not row:
        return {**result, "status": "missing", "answer": "План в журнале не найден."}
    labels = {"ok": "Выполнено", "already_running": "Уже запущено", "skipped": "Пропущено",
              "blocked": "Нет разрешения", "running": "Итог не подтверждён", "queued": "Ожидает",
              "cancelled": "Отменено", "unconfirmed": "Итог не подтверждён"}
    summary = [f"План № {row[0]}.", *(f"{number}. {labels.get(status, status)} · {command}"
                                    for number, command, status, _ in steps)]
    if row[1] == "running":
        summary.append("Окончательный результат отсутствует. Проверьте состояние Windows перед повторной командой.")
    return {**result, "status": "ok", "answer": "\n".join(summary),
            "plan_state": row[1], "step_statuses": [status for _, _, status, _ in steps]}


def list_plans(text):
    match = re.fullmatch(r"покажи (последние |незаверш[её]нные )?планы[.!?]?", text.strip(), re.IGNORECASE)
    if not match:
        return None
    result = {"source": "windows", "action": "plan_list"}
    unresolved = bool(match[1] and match[1].casefold().startswith("незаверш"))
    if not DATABASE.is_file():
        return {**result, "status": "ok", "answer": "Журнал планов пока пуст.", "plans": []}
    try:
        with closing(sqlite3.connect(DATABASE.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
            rows = db.execute("""
                SELECT p.id, p.status, COUNT(s.number),
                       COUNT(CASE WHEN s.status IN ('ok','already_running') THEN 1 END),
                       COUNT(CASE WHEN s.status='queued' THEN 1 END)
                FROM plans p LEFT JOIN steps s ON s.plan=p.id
                WHERE ?=0 OR p.status IN ('running','awaiting_next','needs_review')
                GROUP BY p.id,p.status ORDER BY p.id DESC LIMIT 8
            """, (int(unresolved),)).fetchall()
    except sqlite3.Error:
        return {**result, "status": "unavailable", "answer": "Журнал планов недоступен."}
    names = {"running": "Итог пока не записан", "awaiting_next": "Ждёт продолжения",
             "needs_review": "Нужна ручная проверка", "ok": "Завершён",
             "partial": "Остановлен на ошибке", "blocked": "Отклонён", "cancelled": "Отменён"}
    plans = [{"plan": plan, "state": state, "total": total, "done": done, "queued": queued}
             for plan, state, total, done, queued in rows]
    answer = "\n".join(f"№ {plan} · {names.get(state, state)} · выполнено {done}/{total}, ожидает {queued}"
                       for plan, state, total, done, queued in rows)
    return {**result, "status": "ok", "plans": plans,
            "answer": answer or ("Незавершённых планов нет." if unresolved else "Журнал планов пока пуст.")}


def cancel_plan(text, progress=None):
    match = re.fullmatch(r"отмени план (?:№\s*)?([1-9]\d{0,8})[.!?]?", text.strip(), re.IGNORECASE)
    if not match:
        return None
    plan = int(match[1])
    base = {"source": "windows", "action": "cancel_plan", "plan": plan}
    if not DATABASE.is_file():
        return {**base, "status": "missing", "answer": "План не найден."}
    try:
        with plan_lock(), closing(sqlite3.connect(DATABASE)) as db:
            row = db.execute("SELECT status FROM plans WHERE id=?", (plan,)).fetchone()
            if not row:
                return {**base, "status": "missing", "answer": "План не найден."}
            if row[0] == "cancelled":
                return {**base, "status": "already_cancelled", "answer": f"План № {plan} уже отменён."}
            if row[0] not in ("running", "needs_review", "awaiting_next"):
                return {**base, "status": "blocked", "answer": "У этого плана уже есть окончательный результат."}
            steps = db.execute(
                "SELECT number,command,status FROM steps WHERE plan=? ORDER BY number", (plan,)
            ).fetchall()
            changes = [(number, command, "cancelled", "Оставшийся шаг отменён.") if status == "queued"
                       else (number, command, "unconfirmed", "Результат прерванного шага не подтверждён.")
                       for number, command, status in steps if status in ("queued", "running")]
            with db:
                db.executemany("UPDATE steps SET status=?,detail=? WHERE plan=? AND number=?",
                               ((status, detail, plan, number) for number, _, status, detail in changes))
                db.execute("UPDATE plans SET status='cancelled' WHERE id=?", (plan,))
    except PlanBusy:
        return {**base, "status": "blocked", "answer": "Сейчас выполняется план. Отмена доступна после остановки исполнителя."}
    except sqlite3.Error:
        return {**base, "status": "unavailable", "answer": "Журнал недоступен. Отмена не подтверждена."}
    if progress:
        for number, command, status, detail in changes:
            progress({"event": "plan_progress", "plan": plan, "step": number, "total": len(steps),
                      "command": command, "status": status, "detail": detail})
    cancelled = sum(status == "cancelled" for _, _, status, _ in changes)
    uncertain = sum(status == "unconfirmed" for _, _, status, _ in changes)
    return {**base, "status": "ok", "answer": f"План № {plan} отменён. Отменено ожидающих шагов: {cancelled}. "
            f"Шагов без подтверждённого результата: {uncertain}.", "cancelled_steps": cancelled,
            "unconfirmed_steps": uncertain}


def verified_transfer_prefix(db, plan):
    """Only committed transfers followed by untouched queued steps can resume."""
    rows = db.execute(
        "SELECT number,command,action,status FROM steps WHERE plan=? ORDER BY number", (plan,),
    ).fetchall()
    if not 2 <= len(rows) <= 5 or rows[-1][3] != "queued":
        return False
    queued = False
    for expected, (number, command, action, status) in enumerate(rows, 1):
        if number != expected or not command or command == "[текст скрыт]":
            return False
        evidence = db.execute(
            "SELECT source,destination,sha256,device,inode FROM copy_checkpoints WHERE plan=? AND number=?",
            (plan, number),
        ).fetchone()
        if status == "queued":
            if number == 1 or evidence:
                return False
            queued = True
        elif (queued or status != "ok" or action not in TRANSFER_ACTIONS or not evidence
              or not transfer_matches_checkpoint(command, action, evidence)):
            return False
    return True


def recover_plan(text):
    match = re.fullmatch(r"восстанови (?:последний план|план (\d{1,9}))[.!?]?", text.strip(), re.IGNORECASE)
    if not match:
        return None
    result = {"source": "windows", "action": "plan_recovery"}
    if not DATABASE.is_file():
        return {**result, "status": "missing", "answer": "Журнал планов пока пуст."}
    try:
        with plan_lock(), closing(sqlite3.connect(DATABASE)) as db:
            row = (db.execute("SELECT id,status FROM plans WHERE id=?", (int(match[1]),)).fetchone()
                   if match[1] else db.execute("SELECT id,status FROM plans ORDER BY id DESC LIMIT 1").fetchone())
            if not row:
                return {**result, "status": "missing", "answer": "План не найден."}
            plan, state = row
            result["plan"] = plan
            if state not in ("running", "needs_review", "awaiting_next"):
                return {**result, "status": "clarify", "answer": f"У плана № {plan} уже есть итог."}
            if state != "awaiting_next":
                running = db.execute(
                    "SELECT number,command,action FROM steps WHERE plan=? AND status='running'", (plan,),
                ).fetchall()
                has_checkpoints = db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='copy_checkpoints'"
                ).fetchone()
                verified = (state == "running" and not running and has_checkpoints
                            and verified_transfer_prefix(db, plan))
                if len(running) == 1 and running[0][2] in TRANSFER_ACTIONS:
                    number, command, action = running[0]
                    evidence = db.execute(
                        "SELECT source,destination,sha256,device,inode FROM copy_checkpoints WHERE plan=? AND number=?",
                        (plan, number),
                    ).fetchone() if has_checkpoints else None
                    if evidence:
                        verified = transfer_matches_checkpoint(command, action, evidence)
                if not verified:
                    with db:
                        db.execute("UPDATE plans SET status='needs_review' WHERE id=?", (plan,))
                    return {**result, "status": "needs_review",
                            "answer": f"Итог плана № {plan} неоднозначен. Проверьте файлы и решите, какой шаг выполнить дальше."}
                with db:
                    if running:
                        db.execute("UPDATE steps SET status='ok',detail=? WHERE plan=? AND number=?",
                                   ("Файловая операция подтверждена по идентификатору и SHA-256.", plan, number))
                    db.execute("UPDATE plans SET status='awaiting_next' WHERE id=?", (plan,))
            remaining = db.execute("SELECT number,command FROM steps WHERE plan=? AND status='queued' ORDER BY number",
                                   (plan,)).fetchall()
            if remaining:
                return {**result, "status": "awaiting_next", "next_step": remaining[0][1],
                        "answer": f"Файловая операция в плане № {plan} подтверждена. Следующий шаг ждёт вашего решения:\n"
                                  f"{remaining[0][0]}. {remaining[0][1]}\n"
                                  f"Для запуска оставшихся шагов введите «Продолжи план {plan}»."}
            with db:
                db.execute("UPDATE plans SET status='ok' WHERE id=?", (plan,))
            return {**result, "status": "ok", "answer": f"Файловая операция подтверждена. План № {plan} завершён."}
    except (PlanBusy, OSError, sqlite3.Error):
        return {**result, "status": "unavailable", "answer": "Журнал занят или недоступен. Повторите проверку позже."}


def transfer_matches_checkpoint(command, action, evidence):
    source, destination, sha256, device, inode = evidence
    preview = files_from_text(command, preview=True)
    if (not preview or preview["status"] != "ready" or action not in TRANSFER_ACTIONS or preview["action"] != action
            or preview["paths"] != [source, destination] or inode == "0"):
        return False
    try:
        target = Path(destination)
        identity = target.stat()
        if (str(identity.st_dev), str(identity.st_ino)) != (device, inode) or fingerprint(target).hex() != sha256:
            return False
        if action == "move_file":
            return not Path(source).exists()
        return fingerprint(Path(source)).hex() == sha256
    except (OSError, ValueError):
        return False


def resume_plan(text, progress=None):
    match = re.fullmatch(r"продолжи план (?:№\s*)?([1-9]\d{0,8})[.!?]?", text.strip(), re.IGNORECASE)
    if not match:
        return None
    plan = int(match[1])
    base = {"source": "windows", "action": "text_plan", "plan": plan}
    if not DATABASE.is_file():
        return {**base, "status": "missing", "answer": "План не найден."}
    try:
        with plan_lock(), closing(sqlite3.connect(DATABASE)) as db:
            row = db.execute("SELECT status FROM plans WHERE id=?", (plan,)).fetchone()
            if not row or row[0] != "awaiting_next":
                return {**base, "status": "blocked", "answer": "Этот план сейчас не ожидает продолжения."}
            steps = db.execute("SELECT number,command,action,status FROM steps WHERE plan=? ORDER BY number",
                               (plan,)).fetchall()
            pending = [(number, command) for number, command, _, status in steps if status == "queued"]
            if not pending or pending[0][0] <= 1 or len(pending) != len(steps) - pending[0][0] + 1:
                return {**base, "status": "blocked", "answer": "Последовательность оставшихся шагов неоднозначна."}
            completed = steps[:pending[0][0] - 1]
            if any(status not in SUCCESS for _, _, _, status in completed):
                return {**base, "status": "blocked", "answer": "Предыдущие шаги не подтверждены."}
            for number, command, action, _ in completed:
                if action not in TRANSFER_ACTIONS:
                    continue
                evidence = db.execute(
                    "SELECT source,destination,sha256,device,inode FROM copy_checkpoints WHERE plan=? AND number=?",
                    (plan, number),
                ).fetchone()
                if not evidence or not transfer_matches_checkpoint(command, action, evidence):
                    with db:
                        db.execute("UPDATE plans SET status='needs_review' WHERE id=?", (plan,))
                    return {**base, "status": "needs_review", "answer": "Состояние файлов изменилось. План ждёт ручной проверки."}
            checks = [route(command, preview=True) for _, command in pending]
            for index, (_, _, action, _) in enumerate(steps[len(completed):]):
                if checks[index]["status"] == "ready" and checks[index]["action"] != action:
                    checks[index] = {"status": "blocked", "answer": "Разрешённое действие изменилось."}
            with db:
                db.execute("UPDATE plans SET status='running' WHERE id=?", (plan,))
            return execute_steps(db, plan, pending, checks, len(steps), progress)
    except (PlanBusy, sqlite3.Error):
        return {**base, "status": "unavailable", "answer": "Журнал занят или недоступен. Проверьте состояние плана."}


def run_plan(text, progress=None, *, voice=False, log_transcript=True):
    steps = split_plan(text)
    if not steps:
        return None
    try:
        with plan_lock():
            return execute_plan(steps, progress, step_route=partial(route, voice=True) if voice else route,
                                redact=voice and not log_transcript)
    except PlanBusy:
        return {"source": "windows", "action": "text_plan", "status": "blocked",
                "answer": "Другой план выполняется или журнал занят. Новый план не запущен."}


def execute_plan(steps, progress, *, step_route, redact=False):
    base = {"source": "windows", "action": "text_plan"}
    if len(steps) > 5:
        return {**base, "status": "blocked", "answer": "В одном плане допускается до пяти действий."}
    checks = [step_route(step, preview=True) for step in steps]
    file_actions = {"create_file", "create_folder", "copy_file", "move_file"}
    seen = set()
    for index, check in enumerate(checks):
        if check["status"] == "ready" and check["action"] in file_actions:
            key = (check["action"], tuple(path.casefold() for path in check["paths"]))
            if key in seen:
                checks[index] = {**check, "status": "blocked", "answer": "Файловая операция повторяется в одном плане."}
            seen.add(key)
    try:
        DATABASE.parent.mkdir(exist_ok=True)
        with closing(sqlite3.connect(DATABASE)) as db:
            with db:
                db.execute("CREATE TABLE IF NOT EXISTS plans (id INTEGER PRIMARY KEY, created REAL NOT NULL, status TEXT NOT NULL)")
                db.execute("""CREATE TABLE IF NOT EXISTS steps (plan INTEGER, number INTEGER, command TEXT,
                           action TEXT, status TEXT, detail TEXT, PRIMARY KEY(plan, number))""")
                db.execute("""CREATE TABLE IF NOT EXISTS copy_checkpoints
                           (plan INTEGER, number INTEGER, source TEXT, destination TEXT, sha256 TEXT,
                            device TEXT, inode TEXT, PRIMARY KEY(plan, number))""")
                plan = db.execute("INSERT INTO plans(created,status) VALUES (?,'running')", (time.time(),)).lastrowid
                db.executemany("INSERT INTO steps VALUES (?,?,?,?,'queued','')",
                               ((plan, index, "[текст скрыт]" if redact else step, check["action"])
                                for index, (step, check) in enumerate(zip(steps, checks), 1)))

            return execute_steps(db, plan, list(enumerate(steps, 1)), checks, len(steps), progress,
                                 step_route=step_route, redact=redact)
    except sqlite3.Error:
        return {**base, "status": "error", "answer": "Журнал плана недоступен. Проверьте уже выполненные шаги перед новой командой."}


def execute_steps(db, plan, pending, checks, total, progress, *, step_route=None, redact=False):
    step_route = route if step_route is None else step_route
    commands = dict(pending)

    def save(index, status, detail, *, final_state=None):
        with db:
            db.execute("UPDATE steps SET status=?,detail=? WHERE plan=? AND number=?",
                       (status, "" if redact else detail, plan, index))
            if final_state is not None:
                db.execute("UPDATE plans SET status=? WHERE id=?", (final_state, plan))
        if progress:
            progress({"event": "plan_progress", "plan": plan, "step": index, "total": total,
                      "command": commands[index], "status": status, "detail": detail})

    def checkpoint(index, source, destination, sha256, device, inode):
        with db:
            db.execute("INSERT INTO copy_checkpoints VALUES (?,?,?,?,?,?,?)",
                       (plan, index, str(source), str(destination), sha256, str(device), str(inode)))

    rejected = any(check["status"] != "ready" for check in checks)
    stopped = rejected
    outcomes = []
    for (index, step), check in zip(pending, checks):
        if check["status"] != "ready":
            status, detail = "blocked", check["answer"]
        elif stopped:
            status = "skipped"
            detail = "План отклонён до исполнения." if rejected else "Предыдущий шаг не подтверждён."
        else:
            save(index, "running", "Выполняется.")
            if check["action"] in TRANSFER_ACTIONS:
                result = step_route(step, before_publish=lambda *data: checkpoint(index, *data))
            else:
                result = step_route(step)
            status, detail = result["status"], result["answer"]
            stopped = status not in SUCCESS
        state = "blocked" if rejected else "partial" if stopped else "ok"
        save(index, status, detail, final_state=state if index == total else None)
        outcomes.append({"step": index, "status": status, "detail": detail})
    answer = "\n".join(f"{row['step']}. {row['detail']}" for row in outcomes)
    return {"source": "windows", "action": "text_plan", "status": state, "plan": plan, "steps": outcomes, "answer": answer}
