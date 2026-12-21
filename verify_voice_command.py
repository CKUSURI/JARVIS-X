"""Exercise the local voice command path with synthetic speech, without opening audio devices."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory

from voice_runtime import ROOT, synthesize


def verify(phrase, action, target, statuses, *, steps=()):
    with TemporaryDirectory(prefix="jarvis-command-") as temporary:
        fixture = Path(temporary) / "command.wav"
        journal = Path(temporary) / "plans.sqlite3"
        fixture.write_bytes(synthesize(phrase, speed=0.85, deterministic=True))
        run = subprocess.run(
            [sys.executable, "-B", "-X", "utf8", "-c",
             "from pathlib import Path; import sys, text_plan, voice_runtime; "
             "text_plan.DATABASE = Path(sys.argv.pop(1)); sys.exit(voice_runtime.main())",
             str(journal), "--wav", str(fixture),
             "--local", "--jarvis-hint", "--voice-commands"],
            cwd=ROOT, timeout=100, check=True, stdout=subprocess.PIPE, encoding="utf-8",
        )
        if steps and journal.is_file():
            with closing(sqlite3.connect(journal.as_uri() + "?mode=ro", uri=True)) as db:
                stored = tuple(row[0] for row in db.execute("SELECT status FROM steps ORDER BY plan,number"))
        else:
            stored = ()
    events = [json.loads(line) for line in run.stdout.splitlines()]
    evidence = {event["event"]: event for event in events}
    answer = evidence.get("answer", {})
    done = evidence.get("done", {})
    progress = tuple(event["status"] for event in events if event["event"] == "plan_progress")
    if (answer.get("provider") != "windows" or answer.get("action") != action
            or answer.get("status") not in statuses or target not in answer.get("answer", "").casefold()
            or not answer.get("question", "").casefold().startswith("джарвис") or not done.get("frames")
            or progress != steps or stored != tuple(status for status in steps if status != "running")):
        raise SystemExit(f"The local voice command was not verified ({target}).\n" + run.stdout)
    print(json.dumps({
        "recognized": answer["question"], "result": answer["answer"], "stt": evidence.get("stt_backend"),
        "reply_frames": done["frames"], "reply_sample_rate": done["sample_rate"],
        "steps": progress,
        "stored_steps": stored,
        "latency_ms": {event["phase"]: event["ms"] for event in events if event["event"] == "latency"},
    }, ensure_ascii=False))


if __name__ == "__main__":
    verify("Джарвис. Открой документы.", "open_folder", "документы", {"ok"})
    verify("Джарвис. Запусти калькулятор.", "launch_app", "калькулятор", {"ok", "already_running"})
    verify("Джарвис, открой документы, затем покажи громкость.", "text_plan", "громкость windows", {"ok"},
           steps=("running", "ok", "running", "ok"))
    verify("Джарвис, открой документы, затем выключи звук.", "text_plan", "текстовой командой", {"blocked"},
           steps=("skipped", "blocked"))
