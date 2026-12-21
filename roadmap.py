"""Bounded Supervisor planning from a versioned Markdown roadmap."""
import json
import re
from gemini_credentials import profile_status


SAFE_HANDLERS = {"research", "verify-text", "verify-hud", "verify-voice-fixture", "verify-mic",
                 "verify-gemini-free", "verify-voice-pipeline", "verify-audio-output", "verify-gemini-log",
                 "verify-gemini-network"}
MAX_STAGES = 64
# Explicit cumulative allowance for the next milestone; existing job history counts.
MAX_ROADMAP_JOBS = 57
MAX_RETRIES = 2
FIELDS = {"id", "title", "handler", "depends", "criteria", "constraints", "block"}


def load(path):
    with path.open(encoding="utf-8-sig") as source:
        contents = source.read(65537)
    if len(contents) > 65536:
        raise ValueError("Roadmap exceeds its size limit.")
    blocks = re.findall(r"^\x60{3}json\s*\n(.*?)^\x60{3}\s*$", contents, re.M | re.S)
    if len(blocks) != 1:
        raise ValueError("Roadmap must contain one JSON block.")
    stages = json.loads(blocks[0])
    if not isinstance(stages, list) or not 1 <= len(stages) <= MAX_STAGES:
        raise ValueError("Invalid roadmap size.")
    seen = set()
    for stage in stages:
        if not isinstance(stage, dict) or set(stage) != FIELDS:
            raise ValueError("Invalid roadmap fields.")
        key = stage["id"]
        if not isinstance(key, str) or not re.fullmatch(r"[a-z0-9-]{1,60}", key) or key in seen:
            raise ValueError("Invalid or duplicate roadmap ID.")
        for field in ("title", "block"):
            if not isinstance(stage[field], str) or len(stage[field]) > 500:
                raise ValueError(f"Invalid roadmap field: {field}.")
        if not stage["title"].strip():
            raise ValueError("Roadmap title is empty.")
        for field in ("depends", "criteria", "constraints"):
            values = stage[field]
            if not isinstance(values, list) or len(values) > MAX_STAGES or any(
                not isinstance(value, str) or not value.strip() or len(value) > 500 for value in values
            ):
                raise ValueError(f"Invalid roadmap field: {field}.")
        if not stage["criteria"] or not stage["constraints"] or not set(stage["depends"]) <= seen:
            raise ValueError("Roadmap requires criteria, constraints and earlier dependencies.")
        if stage["handler"] is None:
            if not stage["block"].strip():
                raise ValueError("An unimplemented stage needs a blocking reason.")
        elif not isinstance(stage["handler"], str) or stage["handler"] not in SAFE_HANDLERS:
            raise ValueError("Roadmap handler is outside the allowlist.")
        seen.add(key)
    return stages


def decision(db, stage, event, reason):
    db.execute(
        "INSERT INTO supervisor_decisions(stage,event,reason) VALUES (?,?,?)",
        (stage, event, reason),
    )


def overall(db, state):
    updated = db.execute("UPDATE roadmap_control SET state=? WHERE id=1 AND state<>?", (state, state))
    if updated.rowcount:
        decision(db, None, state, "Supervisor evaluated the enabled roadmap.")


def advance(db, path, state_directory):
    """Run within the queue transaction; create at most one job."""
    try:
        definitions = load(path)
    except (OSError, ValueError) as error:
        reason = str(error)
        if db.execute("SELECT state FROM roadmap_control").fetchone()[0] != "INVALID":
            decision(db, None, "INVALID_INPUT", reason)
        overall(db, "INVALID")
        return False

    states = {}
    created = False
    job_count = db.execute("SELECT count(job) FROM roadmap_stages").fetchone()[0]
    for stage in definitions:
        logical_id = key = stage["id"]
        if stage["handler"] == "verify-gemini-free" and not stage["block"]:
            profile, reason = profile_status(state_directory)
            if profile:
                key += "-" + profile["id"]
                stage = {**stage, "id": key}
                db.execute("DELETE FROM roadmap_stages WHERE stage=? AND job IS NULL", (logical_id,))
            else:
                stage = {**stage, "block": reason}
        row = db.execute("SELECT status,job FROM roadmap_stages WHERE stage=?", (key,)).fetchone()
        if row is not None and row["job"] is not None:
            states[logical_id] = row["status"]
            continue
        spec = json.dumps(stage, ensure_ascii=False)
        previous = row["status"] if row is not None else None
        if stage["block"]:
            status, reason = "BLOCKED", stage["block"]
        elif any(states[dependency] != "COMPLETED" for dependency in stage["depends"]):
            status, reason = "WAITING", "Requires completed stages: " + ", ".join(stage["depends"])
        else:
            status, reason = "READY", "All dependencies are complete; handler is on the safe allowlist."
        if status == "READY" and job_count >= MAX_ROADMAP_JOBS:
            status, reason = "BLOCKED", "Lifetime roadmap job limit reached."
        job_id = None
        if status == "READY" and not created:
            job_id = db.execute(
                "INSERT INTO jobs(kind,status,priority) VALUES (?,'queued',5)", (stage["handler"],)
            ).lastrowid
            status, created = "QUEUED", True
            decision(db, key, status, f"{reason} Job {job_id}. {spec}")
        elif status != previous:
            decision(db, key, status, reason)
        db.execute("""
            INSERT INTO roadmap_stages(stage,status,job,spec,reason) VALUES (?,?,?,?,?)
            ON CONFLICT(stage) DO UPDATE SET status=excluded.status,job=excluded.job,
                spec=excluded.spec,reason=excluded.reason
            WHERE status<>excluded.status OR spec<>excluded.spec OR reason<>excluded.reason
        """, (key, status, job_id, spec, reason))
        states[logical_id] = status

    if all(status == "COMPLETED" for status in states.values()):
        state = "COMPLETED"
    elif created or any(status in ("QUEUED", "RUNNING", "READY") for status in states.values()):
        state = "ACTIVE"
    elif "WAITING_FOR_DEVICE" in states.values():
        state = "WAITING_FOR_DEVICE"
    else:
        state = "BLOCKED"
    overall(db, state)
    return created


def progress(db, job_id, status, reason, retry=False):
    row = db.execute("SELECT stage,retries FROM roadmap_stages WHERE job=?", (job_id,)).fetchone()
    if row is None:
        return status
    retries = row["retries"]
    if retry:
        if retries >= MAX_RETRIES:
            status = "failed"
            reason = "Retry limit reached. Last error: " + reason
        else:
            retries += 1
    state = {"done": "COMPLETED", "waiting_device": "WAITING_FOR_DEVICE"}.get(status, status.upper())
    db.execute(
        "UPDATE roadmap_stages SET status=?,reason=?,retries=? WHERE job=?",
        (state, reason, retries, job_id),
    )
    decision(db, row["stage"], state, reason)
    return status
