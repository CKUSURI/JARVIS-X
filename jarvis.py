"""Windows queue and bounded worker for JARVIS X."""
import argparse
from contextlib import contextmanager, closing
import json
import msvcrt
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import roadmap


ROOT = Path(__file__).resolve().parent
SCRIPT = Path(__file__).resolve()
ROADMAP_PATH = ROOT / "ROADMAP.md"
ROLES = ("supervisor", "developer", "reviewer")
MAX_ATTEMPTS = 3
STEP_SECONDS = 35
JOB_SECONDS = 240
PAID_API_BUDGET_USD = 0
HEARTBEAT_SECONDS = 2
STALE_SECONDS = 15


def connect(state):
    state.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(state / "queue.sqlite3", timeout=10)
    db.row_factory = sqlite3.Row
    db.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'supervisor', attempts INTEGER NOT NULL DEFAULT 0,
            revisions INTEGER NOT NULL DEFAULT 0, deadline REAL,
            plan TEXT, draft TEXT, feedback TEXT, result TEXT
        );
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY, time TEXT DEFAULT CURRENT_TIMESTAMP,
            job INTEGER, message TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS controls (key TEXT PRIMARY KEY, value INTEGER);
        CREATE TABLE IF NOT EXISTS heartbeat (
            id INTEGER PRIMARY KEY CHECK(id=1), pid INTEGER, updated REAL,
            phase TEXT, job INTEGER, child INTEGER
        );
        CREATE TABLE IF NOT EXISTS roadmap_control (
            id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, state TEXT NOT NULL
        );
        INSERT OR IGNORE INTO roadmap_control VALUES (1,0,'DISABLED');
        CREATE TABLE IF NOT EXISTS roadmap_stages (
            stage TEXT PRIMARY KEY, status TEXT NOT NULL, job INTEGER UNIQUE,
            spec TEXT NOT NULL, reason TEXT NOT NULL, retries INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS supervisor_decisions (
            id INTEGER PRIMARY KEY, time TEXT DEFAULT CURRENT_TIMESTAMP,
            stage TEXT, event TEXT NOT NULL, reason TEXT NOT NULL
        );
        INSERT OR IGNORE INTO controls VALUES ('stop', 0);
    """)
    with db:
        db.execute("BEGIN IMMEDIATE")
        columns = {row["name"] for row in db.execute("PRAGMA table_info(jobs)")}
        if "priority" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN priority INTEGER NOT NULL DEFAULT 0")
        if "depends_on" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN depends_on INTEGER REFERENCES jobs(id)")
        if "followup" not in columns:
            db.execute("ALTER TABLE jobs ADD COLUMN followup TEXT")
        db.execute("UPDATE jobs SET deadline=NULL WHERE status='waiting_device' AND deadline IS NOT NULL")
    return db


def log(db, job, message):
    db.execute("INSERT INTO events(job,message) VALUES (?,?)", (job, message))


@contextmanager
def worker_lock(state, filename="worker.lock"):
    with (state / filename).open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise SystemExit("Another JARVIS worker is already running.")
        try:
            yield
        finally:
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)


def stopped(db):
    return db.execute("SELECT value FROM controls WHERE key='stop'").fetchone()[0]


def beat(db, phase, job=None, child=None):
    with db:
        db.execute(
            "INSERT OR REPLACE INTO heartbeat VALUES (1,?,?,?,?,?)",
            (os.getpid(), time.time(), phase, job, child),
        )


def idle_phase(db):
    states = {row[0] for row in db.execute("SELECT DISTINCT status FROM jobs")}
    if "queued" in states:
        return "waiting-dependency"
    if "approval" in states:
        return "waiting-approval"
    if "failed" in states or "blocked" in states:
        return "idle-with-failures"
    planner = db.execute("SELECT enabled,state FROM roadmap_control").fetchone()
    if planner["enabled"] and planner["state"] in ("BLOCKED", "COMPLETED", "INVALID", "WAITING_FOR_DEVICE"):
        return "roadmap-" + planner["state"].lower()
    return "idle-empty"


def health(db, expected_pid=None):
    row = db.execute("SELECT * FROM heartbeat").fetchone()
    if stopped(db):
        return {"state": "stopped"}
    if row is None or (expected_pid is not None and row["pid"] != expected_pid):
        return {"state": "no-heartbeat"}
    info = dict(row)
    info["state"] = "stale" if time.time() - row["updated"] > STALE_SECONDS else row["phase"]
    return info


def guard(db, state):
    with worker_lock(state, "guard.lock"):
        def record(event, **details):
            with (state / "activity.jsonl").open("a", encoding="utf-8") as journal:
                journal.write(json.dumps({"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                          "event": event, **details}) + "\n")

        for attempt in range(MAX_ATTEMPTS):
            if stopped(db):
                break
            with subprocess.Popen(
                [sys.executable, "-X", "utf8", str(SCRIPT), "--state", str(state), "run", "--watch"],
                cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW,
            ) as worker:
                record("worker-started", pid=worker.pid, attempt=attempt + 1)
                previous = None
                started = time.monotonic()
                while worker.poll() is None:
                    info = health(db, worker.pid)
                    current = info["state"]
                    if current == "no-heartbeat" and time.monotonic() - started > STALE_SECONDS:
                        current = "stale"
                    if current != previous:
                        record(current, pid=worker.pid, job=info.get("job"), child=info.get("child"))
                        previous = current
                    time.sleep(1)
                record("worker-exited", pid=worker.pid, code=worker.returncode)
            if stopped(db):
                break
            time.sleep(1)
        if not stopped(db):
            record("restart-limit-reached")


def invoke(db, job, deadline):
    timeout = min(STEP_SECONDS, max(0, deadline - time.time()))
    end = time.monotonic() + timeout
    with subprocess.Popen(
        [sys.executable, "-X", "utf8", str(SCRIPT), "_stage", job["role"]],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW,
    ) as process:
        data = dict(job)
        data["queue_db"] = db.execute("PRAGMA database_list").fetchone()["file"]
        planned = db.execute("SELECT spec FROM roadmap_stages WHERE job=?", (job["id"],)).fetchone()
        if planned is not None:
            data["roadmap"] = json.loads(planned["spec"])
        payload = json.dumps(data).encode("utf-8")
        next_beat = 0
        try:
            with db:
                log(db, job["id"], f"{job['role']} process PID {process.pid}")
            while time.monotonic() < end:
                if time.monotonic() >= next_beat:
                    beat(db, job["role"], job["id"], process.pid)
                    next_beat = time.monotonic() + HEARTBEAT_SECONDS
                status = db.execute("SELECT status FROM jobs WHERE id=?", (job["id"],)).fetchone()[0]
                if stopped(db) or status != "running":
                    raise InterruptedError()
                try:
                    out, err = process.communicate(payload, timeout=0.25)
                    if process.returncode:
                        detail = err.decode("utf-8", "replace").strip().splitlines()
                        raise RuntimeError(detail[-1] if detail else f"Stage exited {process.returncode}")
                    return json.loads(out)
                except subprocess.TimeoutExpired:
                    payload = None
            raise TimeoutError("Stage or job deadline exceeded.")
        finally:
            if process.poll() is None:
                process.kill()
                process.communicate()


def publish(state, job_id, result, kind):
    directory = state / "results" / str(job_id)
    directory.mkdir(parents=True, exist_ok=True)
    filename = {
        "research": "COMPARISON.md", "research-ollama": "COMPARISON.md",
        "verify-gemini-free": "GEMINI-VERIFICATION.json",
    }.get(kind, "VERIFICATION.md")
    temporary = directory / (filename + ".tmp")
    temporary.write_text(result, encoding="utf-8")
    temporary.replace(directory / filename)


def tick(db, state, allow_plan=True):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if stopped(db):
            return False
        job = db.execute("""
            SELECT job.* FROM jobs AS job
            LEFT JOIN jobs AS parent ON parent.id=job.depends_on
            WHERE job.status='queued' AND (job.depends_on IS NULL OR parent.status='done')
            ORDER BY job.priority DESC, job.id LIMIT 1
        """).fetchone()
        if job is None:
            if allow_plan and db.execute("SELECT enabled FROM roadmap_control").fetchone()[0]:
                return roadmap.advance(db, ROADMAP_PATH, state)
            return False
        job_id = job["id"]
        deadline = job["deadline"] or time.time() + JOB_SECONDS
        if job["attempts"] >= MAX_ATTEMPTS or deadline <= time.time():
            db.execute("UPDATE jobs SET status='failed' WHERE id=?", (job_id,))
            log(db, job_id, "Attempt limit or job deadline reached.")
            roadmap.progress(db, job_id, "failed", "Attempt limit or job deadline reached.")
            return True
        db.execute(
            "UPDATE jobs SET status='running', attempts=attempts+1, deadline=? WHERE id=?",
            (deadline, job_id),
        )
        log(db, job_id, f"{job['role']} started, attempt {job['attempts'] + 1}")
        roadmap.progress(db, job_id, "running", f"{job['role']} started.")

    retry = False
    try:
        output = invoke(db, job, deadline)
    except InterruptedError:
        output = ("queued", "Interrupted by operator.")
    except (OSError, RuntimeError, ValueError) as error:
        output = ("queued", f"{type(error).__name__}: {error}")
        retry = True

    result = None
    with db:
        db.execute("BEGIN IMMEDIATE")
        current = db.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()[0]
        if current != "running":
            return True
        if stopped(db):
            output = ("queued", "Interrupted by operator.")
            retry = False
        status, message = output
        if status == "plan":
            db.execute("UPDATE jobs SET role='developer', attempts=0, plan=? WHERE id=?", (message, job_id))
        elif status == "draft":
            db.execute("UPDATE jobs SET role='reviewer', attempts=0, draft=? WHERE id=?", (message, job_id))
            log(db, job_id, "Draft saved.")
        elif status == "revise":
            retry = True
            status = "failed" if job["revisions"] >= MAX_ATTEMPTS - 1 else "queued"
            db.execute(
                "UPDATE jobs SET role='developer', attempts=0, revisions=revisions+1, feedback=? WHERE id=?",
                (message, job_id),
            )
        elif status == "done":
            result = message
            db.execute("UPDATE jobs SET result=? WHERE id=?", (result, job_id))
            if job["followup"]:
                next_id = db.execute(
                    "INSERT INTO jobs(kind,status,priority,depends_on) VALUES (?,'queued',?,?)",
                    (job["followup"], job["priority"], job_id),
                ).lastrowid
                log(db, next_id, f"Automatically queued after job {job_id}.")
        next_status = "queued" if status in ("plan", "draft") else status
        reason = {
            "plan": "Supervisor saved the execution plan.",
            "draft": "Developer saved evidence for Reviewer.",
            "done": "Reviewer accepted the evidence.",
        }.get(status, message)
        next_status = roadmap.progress(db, job_id, next_status, reason, retry)
        db.execute("UPDATE jobs SET status=? WHERE id=?", (next_status, job_id))
        if next_status == "waiting_device":
            db.execute("UPDATE jobs SET deadline=NULL WHERE id=?", (job_id,))
        log(db, job_id, f"{job['role']}: {message if result is None and status != 'draft' else status}")

    if result is not None:
        publish(state, job_id, result, job["kind"])
    return True


def run(db, state, watch):
    with worker_lock(state):
        beat(db, "starting")
        with db:
            db.execute("BEGIN IMMEDIATE")
            for job in db.execute("SELECT id FROM jobs WHERE status='running'").fetchall():
                log(db, job["id"], "Recovered interrupted stage.")
                status = roadmap.progress(db, job["id"], "queued", "Recovered interrupted stage.", retry=True)
                db.execute("UPDATE jobs SET status=? WHERE id=?", (status, job["id"]))
        for job in db.execute("SELECT id,result,kind FROM jobs WHERE status='done'"):
            publish(state, job["id"], job["result"], job["kind"])
        next_idle_beat = 0
        next_plan = 0
        while not stopped(db):
            now = time.monotonic()
            if not tick(db, state, allow_plan=now >= next_plan):
                if not watch:
                    break
                if now >= next_plan:
                    next_plan = now + HEARTBEAT_SECONDS
                if time.monotonic() >= next_idle_beat:
                    beat(db, idle_phase(db))
                    next_idle_beat = time.monotonic() + HEARTBEAT_SECONDS
                time.sleep(0.5)
        beat(db, "stopped")


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "_stage" and sys.argv[2] in ROLES:
        job = json.load(sys.stdin)
        if job["kind"] == "verify-text":
            import verification as handler
        elif job["kind"] in ("verify-hud", "verify-voice-fixture", "verify-mic", "verify-voice-pipeline",
                             "verify-audio-output"):
            import hardware_checks as handler
        elif job["kind"] == "verify-gemini-free":
            import gemini_check as handler
        elif job["kind"] == "verify-gemini-log":
            import gemini_diagnostics as handler
        elif job["kind"] == "verify-gemini-network":
            import gemini_network as handler
        else:
            import research as handler
        print(json.dumps(getattr(handler, sys.argv[2])(job)))
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, default=ROOT / "state")
    commands = parser.add_subparsers(dest="command", required=True)
    submit = commands.add_parser("submit")
    submit.add_argument("kind", choices=("research", "research-ollama", "verify-text", "verify-workflow"))
    submit.add_argument("--approval", action="store_true", help="Hold until approve is issued.")
    submit.add_argument("--priority", type=int, choices=range(10), default=0, metavar="0–9")
    submit.add_argument("--after", type=int, metavar="JOB_ID", help="Wait for this job to finish successfully.")
    runner = commands.add_parser("run")
    runner.add_argument("--watch", action="store_true")
    for name in ("approve", "cancel", "retry", "recheck-device", "recheck-gemini-review"):
        commands.add_parser(name).add_argument("id", type=int)
    for name in ("status", "health", "guard", "logs", "stop", "resume",
                 "roadmap", "roadmap-log", "plan-on", "plan-off"):
        commands.add_parser(name)
    args = parser.parse_args()
    state = args.state.resolve()
    if not state.is_relative_to(ROOT):
        parser.error("State must be inside the JARVIS-X directory.")
    with closing(connect(state)) as db:
        if args.command in ("roadmap", "roadmap-log"):
            if args.command == "roadmap":
                print(json.dumps(dict(db.execute("SELECT enabled,state FROM roadmap_control").fetchone())))
                query = "SELECT * FROM roadmap_stages ORDER BY rowid"
            else:
                query = "SELECT * FROM supervisor_decisions ORDER BY id DESC LIMIT 100"
            for row in db.execute(query):
                print(json.dumps(dict(row), ensure_ascii=False))
        elif args.command == "guard":
            guard(db, state)
        elif args.command == "health":
            print(json.dumps(health(db)))
        elif args.command == "run":
            try:
                run(db, state, args.watch)
            except KeyboardInterrupt:
                print("Worker interrupted. Restart run to recover the active stage.")
        elif args.command in ("status", "logs"):
            query = (
                """SELECT job.id,job.kind,job.status,job.role,job.attempts,job.revisions,
                          job.priority,job.depends_on,parent.status AS dependency_status
                   FROM jobs AS job LEFT JOIN jobs AS parent ON parent.id=job.depends_on
                   ORDER BY job.id"""
                if args.command == "status"
                else "SELECT * FROM events ORDER BY id DESC LIMIT 50"
            )
            for row in db.execute(query):
                print(json.dumps(dict(row), ensure_ascii=False))
            if args.command == "status":
                print(f"Stopped: {bool(stopped(db))}. Paid API budget: USD {PAID_API_BUDGET_USD}.")
        else:
            with db:
                if args.command == "submit":
                    status = "approval" if args.approval else "queued"
                    if args.after is not None and not db.execute(
                        "SELECT 1 FROM jobs WHERE id=?", (args.after,)
                    ).fetchone():
                        raise SystemExit("Dependency job does not exist.")
                    workflow = args.kind == "verify-workflow"
                    job_id = db.execute(
                        "INSERT INTO jobs(kind,status,priority,depends_on,followup) VALUES (?,?,?,?,?)",
                        ("research" if workflow else args.kind, status, args.priority, args.after,
                         "verify-text" if workflow else None),
                    ).lastrowid
                    log(db, job_id, status)
                    print(f"Job {job_id}: {status}")
                elif args.command in ("stop", "resume"):
                    db.execute("UPDATE controls SET value=? WHERE key='stop'", (int(args.command == "stop"),))
                    log(db, None, args.command)
                elif args.command in ("plan-on", "plan-off"):
                    enabled = args.command == "plan-on"
                    if enabled:
                        try:
                            roadmap.load(ROADMAP_PATH)
                        except (OSError, ValueError) as error:
                            parser.error(str(error))
                    db.execute("UPDATE roadmap_control SET enabled=? WHERE id=1", (int(enabled),))
                    roadmap.overall(db, "ACTIVE" if enabled else "DISABLED")
                else:
                    if args.command == "retry" and db.execute(
                        "SELECT 1 FROM roadmap_stages WHERE job=?", (args.id,)
                    ).fetchone():
                        raise SystemExit("Roadmap jobs have an automatic retry limit.")
                    query = {
                        "approve": "UPDATE jobs SET status='queued' WHERE id=? AND status='approval'",
                        "cancel": "UPDATE jobs SET status='cancelled' WHERE id=? AND status IN ('approval','queued','running','blocked','failed','waiting_device')",
                        "retry": "UPDATE jobs SET status='queued', attempts=0, revisions=0, deadline=NULL WHERE id=? AND status IN ('blocked','failed')",
                        "recheck-device": """UPDATE jobs SET status='queued',role='developer',deadline=NULL,
                            draft=NULL,attempts=0 WHERE id=? AND status='waiting_device' AND kind='verify-mic'""",
                        "recheck-gemini-review": """UPDATE jobs SET status='queued',attempts=0,deadline=NULL
                            WHERE id=? AND status='blocked' AND kind='verify-gemini-free'
                            AND role='reviewer' AND draft IS NOT NULL""",
                    }[args.command]
                    if not db.execute(query, (args.id,)).rowcount:
                        raise SystemExit("Job does not exist or is not in the required state.")
                    if args.command == "cancel":
                        roadmap.progress(db, args.id, "cancelled", "Cancelled by operator.")
                    if args.command == "recheck-device":
                        roadmap.progress(db, args.id, "queued", "Operator requested a G733 recheck.")
                    if args.command == "recheck-gemini-review":
                        roadmap.progress(db, args.id, "queued", "Review saved Gemini evidence only; no network request.")
                    log(db, args.id, args.command)


if __name__ == "__main__":
    main()
