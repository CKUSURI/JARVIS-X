import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

import jarvis


class QueueTests(unittest.TestCase):
    def test_planner_resumes_after_explicit_budget_increase_without_duplicate_jobs(self):
        source = self.state / "ROADMAP.md"
        stage = {"id": "first", "title": "First", "handler": "verify-text",
                 "depends": [], "criteria": ["Evidence"], "constraints": ["Read only"], "block": ""}
        next_stage = {**stage, "id": "second", "depends": ["first"]}
        source.write_text("```json\n" + json.dumps([stage, next_stage]) + "\n```\n", encoding="utf-8")
        with self.db, patch.object(jarvis.roadmap, "MAX_ROADMAP_JOBS", 1):
            self.assertTrue(jarvis.roadmap.advance(self.db, source, self.state))
            self.db.execute("UPDATE jobs SET status='done' WHERE id=1")
            jarvis.roadmap.progress(self.db, 1, "done", "Evidence accepted")
            self.assertFalse(jarvis.roadmap.advance(self.db, source, self.state))
            self.assertEqual(self.db.execute("SELECT status FROM roadmap_stages WHERE stage='second'").fetchone()[0],
                             "BLOCKED")
        with self.db, patch.object(jarvis.roadmap, "MAX_ROADMAP_JOBS", 2):
            self.assertTrue(jarvis.roadmap.advance(self.db, source, self.state))
            self.assertFalse(jarvis.roadmap.advance(self.db, source, self.state))
            self.assertEqual([tuple(row) for row in self.db.execute(
                "SELECT stage,job,status FROM roadmap_stages ORDER BY job"
            )], [("first", 1, "COMPLETED"), ("second", 2, "QUEUED")])

    def test_device_wait_never_records_again_until_explicit_recheck(self):
        self.cli("plan-on")
        with self.db:
            self.db.execute("INSERT INTO jobs(kind,status,role) VALUES ('verify-mic','queued','reviewer')")
            self.db.execute(
                "INSERT INTO roadmap_stages(stage,status,job,spec,reason) VALUES ('mic','QUEUED',1,'{}','test')"
            )
        with patch.object(jarvis, "invoke", return_value=("waiting_device", "No signal")):
            jarvis.tick(self.db, self.state)
        self.assertEqual(self.job()["status"], "waiting_device")
        self.assertEqual(self.db.execute("SELECT status,retries FROM roadmap_stages").fetchone()[:],
                         ("WAITING_FOR_DEVICE", 0))
        with self.db:
            self.db.execute("UPDATE jobs SET deadline=0 WHERE id=1")
        with patch.object(jarvis.roadmap, "advance", return_value=False):
            with patch.object(jarvis, "invoke") as invoke:
                self.assertFalse(jarvis.tick(self.db, self.state))
                invoke.assert_not_called()
        self.cli("recheck-device", "1")
        with patch.object(jarvis, "invoke", return_value=("draft", "{}")):
            jarvis.tick(self.db, self.state)
        self.assertEqual(self.job()["role"], "reviewer")
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)

    def test_planner_completes_and_does_not_duplicate_a_stage(self):
        source = self.state / "ROADMAP.md"
        stage = {"id": "test-stage", "title": "Test", "handler": "research",
                 "depends": [], "criteria": ["Evidence"], "constraints": ["Read only"], "block": ""}
        source.write_text("```json\n" + json.dumps([stage]) + "\n```\n", encoding="utf-8")
        self.cli("plan-on")
        with patch.object(jarvis, "ROADMAP_PATH", source):
            self.assertTrue(jarvis.tick(self.db, self.state))
            self.assertEqual(self.job()["status"], "queued")
            with patch.object(jarvis, "invoke", return_value=("done", "test evidence")):
                self.assertTrue(jarvis.tick(self.db, self.state))
            self.assertFalse(jarvis.tick(self.db, self.state))
            self.assertFalse(jarvis.tick(self.db, self.state))
        self.assertEqual(self.db.execute("SELECT state FROM roadmap_control").fetchone()[0], "COMPLETED")
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)

    def test_roadmap_counts_reviewer_revisions_and_errors_together(self):
        self.cli("plan-on")
        self.assertTrue(jarvis.tick(self.db, self.state))
        with patch.object(jarvis, "invoke", return_value=("revise", "test rejection")):
            jarvis.tick(self.db, self.state)
        with patch.object(jarvis, "invoke", side_effect=TimeoutError("fixture")) as invoke:
            jarvis.tick(self.db, self.state)
            jarvis.tick(self.db, self.state)
            self.assertFalse(jarvis.tick(self.db, self.state))
        self.assertEqual(invoke.call_count, 2)
        self.assertEqual(self.job()["status"], "failed")
        stage = self.db.execute("SELECT status,retries FROM roadmap_stages WHERE job=1").fetchone()
        self.assertEqual(tuple(stage), ("FAILED", 2))
        self.assertEqual(self.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)

    def test_guard_detects_unresponsive_process(self):
        dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(2.5)"])
        with patch.object(jarvis.subprocess, "Popen", return_value=dummy):
            with patch.object(jarvis, "MAX_ATTEMPTS", 1), patch.object(jarvis, "STALE_SECONDS", 0.1):
                jarvis.guard(self.db, self.state)
        activity = (self.state / "activity.jsonl").read_text(encoding="utf-8")
        self.assertIn('"event": "stale"', activity)
        self.assertIn('"event": "restart-limit-reached"', activity)

    def test_followup_is_queued_only_on_success(self):
        self.cli("submit", "verify-workflow", "--priority", "7")
        with patch.object(jarvis, "invoke", return_value=("done", "test report")):
            jarvis.tick(self.db, self.state)
        followup = self.db.execute("SELECT * FROM jobs WHERE depends_on=1").fetchone()
        self.assertEqual((followup["kind"], followup["priority"]), ("verify-text", 7))
        self.assertEqual(self.job()["status"], "done")

    def test_health_distinguishes_idle_and_stale(self):
        self.cli("submit", "research", "--approval")
        jarvis.beat(self.db, jarvis.idle_phase(self.db))
        self.assertEqual(jarvis.health(self.db)["state"], "waiting-approval")
        with self.db:
            self.db.execute("UPDATE heartbeat SET updated=updated-?", (jarvis.STALE_SECONDS + 1,))
        self.assertEqual(jarvis.health(self.db)["state"], "stale")

    def test_priority_and_dependency(self):
        self.cli("submit", "research", "--approval")
        self.cli("submit", "research", "--priority", "9", "--after", "1")
        self.cli("submit", "research", "--priority", "2")
        self.cli("submit", "research", "--priority", "5")
        self.cli("run")
        self.assertEqual(self.db.execute("SELECT status FROM jobs WHERE id=2").fetchone()[0], "queued")
        self.cli("approve", "1")
        self.cli("run")
        starts = [row[0] for row in self.db.execute(
            "SELECT job FROM events WHERE message LIKE 'supervisor started%' ORDER BY id"
        )]
        self.assertEqual(starts, [4, 3, 1, 2])
        self.assertEqual(self.db.execute("SELECT status FROM jobs WHERE id=2").fetchone()[0], "done")

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=jarvis.ROOT, prefix="test-state-")
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        self.baseline = self.state / "COMPARISON.md"
        self.baseline.write_text(
            "# Sanitized research fixture\n\n"
            "Stella and Vesper are identified in the master plan. Astra SDK is a plugin; "
            "public Astra core source is not confirmed. Licenses: MPL-2.0 and MIT.\n",
            encoding="utf-8",
        )
        self.db = jarvis.connect(self.state)
        self.addCleanup(self.db.close)

    def job(self):
        return self.db.execute("SELECT * FROM jobs WHERE id=1").fetchone()

    def cli(self, *args):
        env = dict(os.environ)
        env["JARVIS_RESEARCH_BASELINE"] = str(self.baseline)
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(jarvis.SCRIPT), "--state", str(self.state), *args],
            check=True, capture_output=True, timeout=45, env=env,
        )

    def test_approval_and_publication(self):
        self.cli("submit", "research", "--approval")
        self.cli("run")
        self.assertEqual(self.job()["status"], "approval")
        self.assertEqual(self.job()["attempts"], 0)
        self.cli("approve", "1")
        self.cli("run")
        self.assertEqual(self.job()["status"], "done")
        report = self.state / "results" / "1" / "COMPARISON.md"
        self.assertIn("Повторная проверка оркестратором", report.read_text(encoding="utf-8"))
        report.unlink()
        self.cli("run")
        self.assertTrue(report.is_file())

    def test_reviewer_returns_errors_to_developer_after_restart(self):
        self.cli("submit", "research")
        with self.db:
            self.db.execute("UPDATE jobs SET status='running',role='reviewer',draft='incomplete',attempts=1")
        self.cli("run")
        job = self.job()
        events = [row[0] for row in self.db.execute("SELECT message FROM events ORDER BY id")]
        self.assertIn("Recovered interrupted stage.", events)
        self.assertIn("reviewer: Missing evidence appendix.", events)
        self.assertEqual(job["revisions"], 1)
        self.assertEqual(job["status"], "blocked")  # no plan in the interrupted fixture

    def test_attempt_and_deadline_limits(self):
        self.cli("submit", "research")
        with patch.object(jarvis, "invoke", side_effect=TimeoutError("fixture")) as invoke:
            jarvis.run(self.db, self.state, False)
        self.assertEqual(invoke.call_count, jarvis.MAX_ATTEMPTS)
        self.assertEqual(self.job()["status"], "failed")
        self.cli("retry", "1")
        with self.db:
            self.db.execute("UPDATE jobs SET deadline=?", (time.time() - 1,))
        self.cli("run")
        self.assertEqual(self.job()["status"], "failed")
        self.assertEqual(self.job()["attempts"], 0)

    def test_stop_and_cancel(self):
        self.cli("submit", "research")
        self.cli("stop")
        self.cli("run")
        self.assertEqual(self.job()["attempts"], 0)
        self.cli("resume")
        self.cli("cancel", "1")
        self.cli("run")
        self.assertEqual(self.job()["status"], "cancelled")

    def test_worker_lock(self):
        with jarvis.worker_lock(self.state):
            with self.assertRaises(subprocess.CalledProcessError) as error:
                self.cli("run")
        self.assertIn(b"already running", error.exception.stderr)


if __name__ == "__main__":
    unittest.main()
