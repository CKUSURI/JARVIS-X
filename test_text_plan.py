from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from assistant import respond
from text_plan import cancel_plan, inspect_plan, list_plans, recover_plan, resume_plan, route, run_plan, split_plan


class PlanTests(unittest.TestCase):
    def test_final_state_write_failure_rolls_back_last_step(self):
        def fail_final_update(event):
            if event["step"] == 2 and event["status"] == "running":
                with closing(sqlite3.connect(self.db)) as db:
                    db.execute("""CREATE TRIGGER fail_finish BEFORE UPDATE OF status ON plans
                                  WHEN NEW.status = 'ok'
                                  BEGIN SELECT RAISE(ABORT, 'simulated failure'); END""")

        with patch("app_tools.windows_app", return_value={"status": "ok"}) as launch:
            result = run_plan("Открой калькулятор, затем открой блокнот", fail_final_update)
            self.assertEqual(result["status"], "error")
            history = inspect_plan("Покажи последний план")
            self.assertEqual(history["plan_state"], "running")
            self.assertEqual(history["step_statuses"], ["ok", "running"])
            self.assertEqual(recover_plan("Восстанови последний план")["status"], "needs_review")
            self.assertEqual(resume_plan("Продолжи план 1")["status"], "blocked")
            self.assertEqual(launch.call_count, 2)

    def test_final_progress_interruption_preserves_result_without_replay(self):
        def interrupt(event):
            if event["step"] == event["total"] and event["status"] != "running":
                raise InterruptedError()

        for last, expected in (("ok", "ok"), ("already_running", "ok"),
                               ("missing", "partial"), ("blocked", "blocked")):
            with self.subTest(last=last):
                calls = []

                def action(command, *, preview=False):
                    if preview:
                        status = "blocked" if last == "blocked" and command == "открой блокнот" else "ready"
                    else:
                        calls.append(command)
                        status = last if command == "открой блокнот" else "ok"
                    return {"action": "launch_app", "status": status, "answer": status}

                with patch("text_plan.route", side_effect=action), patch("assistant.ollama_reply"), \
                        self.assertRaises(InterruptedError):
                    respond("открой калькулятор, затем открой блокнот", text_control=True, progress=interrupt)
                history = inspect_plan("Покажи последний план")
                self.assertEqual(history["step_statuses"], ["skipped" if last == "blocked" else "ok", last])
                self.assertEqual(history["plan_state"], expected)
                with patch("text_plan.route") as replay:
                    restored = recover_plan("Восстанови последний план")
                    self.assertEqual(restored["status"], "clarify")
                    self.assertEqual(resume_plan(f"Продолжи план {restored['plan']}")["status"], "blocked")
                    replay.assert_not_called()
                self.assertEqual(calls, [] if last == "blocked" else ["открой калькулятор", "открой блокнот"])

    def test_private_voice_plan_persists_status_without_command_or_detail(self):
        with patch("app_tools.windows_app", return_value={"status": "ok", "name": "Тестовый заголовок"}), patch(
            "text_audio.volume_action", return_value=(32, False, True),
        ):
            result = respond("Открой Калькулятор, затем какая громкость?", voice_control=True, log_transcript=False)
        self.assertIn("Тестовый заголовок", result["answer"])
        with closing(sqlite3.connect(self.db)) as db:
            rows = db.execute("SELECT command,action,status,detail FROM steps ORDER BY number").fetchall()
        self.assertEqual(rows, [("[текст скрыт]", "launch_app", "ok", ""),
                                ("[текст скрыт]", "audio_endpoint", "ok", "")])

    def test_voice_plan_preflights_every_step_and_reports_progress(self):
        progress = []
        with patch("app_tools.windows_app", return_value={"status": "ok"}) as launch, patch(
            "text_audio.volume_action", return_value=(32, False, True),
        ) as volume, patch("assistant.ollama_reply") as model:
            good = respond("Джарвис, открой калькулятор, затем какая громкость?", voice_control=True,
                           progress=progress.append)
            bad = respond('Открой калькулятор и создай файл "Документы/voice.txt"', voice_control=True)
            settings = respond("Открой калькулятор и установи громкость 20%", voice_control=True)
        self.assertEqual(good["status"], "ok")
        self.assertEqual([event["status"] for event in progress], ["running", "ok", "running", "ok"])
        self.assertEqual(bad["status"], "blocked")
        self.assertEqual(settings["status"], "blocked")
        self.assertEqual(inspect_plan("Покажи последний план")["step_statuses"], ["skipped", "blocked"])
        launch.assert_called_once_with("launch_app", "calculator")
        volume.assert_called_once_with("read", None)
        model.assert_not_called()

    def test_list_filters_pending_and_preserves_journal(self):
        self.interrupt_after_copy()
        self.assertEqual(recover_plan("Восстанови последний план")["status"], "awaiting_next")
        run_plan('Создай файл "Документы/a.txt" и создай файл "Документы/b.txt"')
        before = self.db.read_bytes()
        all_plans = list_plans("Покажи планы")["plans"]
        pending = list_plans("Покажи незавершённые планы")["plans"]
        self.assertEqual([plan["plan"] for plan in all_plans], [2, 1])
        self.assertEqual(pending, [{"plan": 1, "state": "awaiting_next", "total": 2, "done": 1, "queued": 1}])
        self.assertEqual(self.db.read_bytes(), before)

    def test_cancel_restored_plan_preserves_copy_and_blocks_resume(self):
        self.interrupt_after_copy()
        self.assertEqual(recover_plan("Восстанови последний план")["status"], "awaiting_next")
        before = (self.root / "copy.txt").stat().st_ino
        outcome = cancel_plan("Отмени план 1")
        self.assertEqual(outcome["cancelled_steps"], 1)
        self.assertEqual(inspect_plan("Покажи последний план")["step_statuses"], ["ok", "cancelled"])
        self.assertEqual(cancel_plan("Отмени план 1")["status"], "already_cancelled")
        self.assertEqual(resume_plan("Продолжи план 1")["status"], "blocked")
        self.assertEqual((self.root / "copy.txt").stat().st_ino, before)
        self.assertFalse((self.root / "next.txt").exists())

    def test_cancel_interrupted_plan_preserves_uncertainty(self):
        self.interrupt_after_copy()
        outcome = cancel_plan("Отмени план 1")
        self.assertEqual(outcome["unconfirmed_steps"], 1)
        self.assertEqual(inspect_plan("Покажи последний план")["step_statuses"], ["unconfirmed", "cancelled"])
        self.assertEqual(recover_plan("Восстанови план 1")["status"], "clarify")
        self.assertTrue((self.root / "copy.txt").is_file())

    def interrupt_after_copy(self, move=False):
        (self.root / "source.txt").write_bytes(b"transfer checkpoint test")
        action, verb = ("move_file", "Перемести") if move else ("copy_file", "Скопируй")

        def stop_after_publish(command, **kwargs):
            outcome = route(command, **kwargs)
            if not kwargs.get("preview") and outcome["action"] == action:
                self.assertEqual(outcome["status"], "ok")
                raise InterruptedError()
            return outcome

        with patch("text_plan.route", side_effect=stop_after_publish), self.assertRaises(InterruptedError):
            run_plan(f'{verb} файл "Документы/source.txt" в "Документы/copy.txt" и создай файл "Документы/next.txt"')

    def test_move_recovery_requires_destination_identity_and_absent_source(self):
        self.interrupt_after_copy(move=True)
        destination = self.root / "copy.txt"
        identity = destination.stat().st_ino
        self.assertFalse((self.root / "source.txt").exists())
        recovered = recover_plan("Восстанови последний план")
        self.assertEqual(recovered["status"], "awaiting_next")
        self.assertFalse((self.root / "next.txt").exists())
        self.assertEqual(resume_plan("Продолжи план 1")["status"], "ok")
        self.assertTrue((self.root / "next.txt").is_file())
        self.assertEqual(destination.stat().st_ino, identity)

    def test_move_with_recreated_source_needs_manual_review(self):
        self.interrupt_after_copy(move=True)
        (self.root / "source.txt").write_bytes(b"transfer checkpoint test")
        self.assertEqual(recover_plan("Восстанови последний план")["status"], "needs_review")
        self.assertEqual(resume_plan("Продолжи план 1")["status"], "blocked")
        self.assertFalse((self.root / "next.txt").exists())

    def test_published_copy_is_reconciled_without_running_next_step(self):
        self.interrupt_after_copy()
        original_inode = (self.root / "copy.txt").stat().st_ino
        outcome = recover_plan("Восстанови последний план")
        self.assertEqual(outcome["status"], "awaiting_next")
        self.assertIn("next.txt", outcome["next_step"])
        self.assertEqual(inspect_plan("Покажи последний план")["step_statuses"], ["ok", "queued"])
        self.assertEqual(recover_plan("Восстанови последний план")["status"], "awaiting_next")
        self.assertEqual((self.root / "copy.txt").stat().st_ino, original_inode)
        self.assertFalse((self.root / "next.txt").exists())

    def test_replaced_copy_even_with_identical_bytes_needs_review(self):
        self.interrupt_after_copy()
        target = self.root / "copy.txt"
        target.rename(self.root / "original-copy.txt")
        target.write_bytes((self.root / "source.txt").read_bytes())
        self.assertEqual(recover_plan("Восстанови последний план")["status"], "needs_review")
        self.assertEqual(inspect_plan("Покажи последний план")["step_statuses"], ["running", "queued"])
        self.assertFalse((self.root / "next.txt").exists())

    def test_explicit_resume_only_runs_queued_step_once(self):
        self.interrupt_after_copy()
        self.assertEqual(resume_plan("Продолжи план 1")["status"], "blocked")
        restored = recover_plan("Восстанови последний план")
        target = self.root / "copy.txt"
        identity = target.stat().st_ino
        self.assertEqual(resume_plan(f"Продолжи план {restored['plan']}")["status"], "ok")
        self.assertTrue((self.root / "next.txt").is_file())
        self.assertEqual(inspect_plan("Покажи последний план")["step_statuses"], ["ok", "ok"])
        self.assertEqual(resume_plan("Продолжи план 1")["status"], "blocked")
        self.assertEqual(target.stat().st_ino, identity)

    def test_resume_rechecks_previous_copy_before_remaining_actions(self):
        self.interrupt_after_copy()
        restored = recover_plan("Восстанови последний план")
        (self.root / "copy.txt").write_bytes(b"changed")
        self.assertEqual(resume_plan(f"Продолжи план {restored['plan']}")["status"], "needs_review")
        self.assertFalse((self.root / "next.txt").exists())

    def setUp(self):
        area = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(area.cleanup)
        self.root = Path(area.name)
        self.db = self.root / "plans.sqlite3"
        mocks = (patch("text_plan.DATABASE", self.db), patch("text_files.known_folder", return_value=self.root))
        for mock in mocks:
            mock.start()
            self.addCleanup(mock.stop)

    def test_parser_keeps_quoted_filename_and_strips_address(self):
        self.assertEqual(split_plan('Джарвис, открой Калькулятор, а затем найди файл "x, и открой.txt" в "Документы"'),
                         ["открой Калькулятор", 'найди файл "x, и открой.txt" в "Документы"'])
        self.assertEqual(split_plan("Как открыть папку и создать файл?"), [])
        self.assertEqual(split_plan("Открой Калькулятор, и установи громкость 35%"),
                         ["Открой Калькулятор", "установи громкость 35%"])

    def test_dependency_can_create_path_then_use_it(self):
        messages = []
        result = run_plan('Создай папку "Документы/План", затем создай файл "Документы/План/Отчёт.txt"', messages.append)
        self.assertEqual(result["status"], "ok")
        self.assertTrue((self.root / "План/Отчёт.txt").is_file())
        self.assertEqual([message["status"] for message in messages], ["running", "ok", "running", "ok"])

    def test_failure_skips_rest_and_preserves_audit(self):
        result = run_plan('Открой файл "Документы/Отсутствует.txt" и создай файл "Документы/Итог.txt"')
        self.assertEqual([step["status"] for step in result["steps"]], ["missing", "skipped"])
        self.assertFalse((self.root / "Итог.txt").exists())
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT status FROM plans").fetchone()[0], "partial")

    def test_preflight_refuses_destructive_and_repeated_file_steps(self):
        for plan in ('Создай файл "Документы/x.txt" и удали файл "Документы/x.txt"',
                     'Создай файл "Документы/x.txt", затем создай файл "Документы/X.txt"'):
            self.assertEqual(run_plan(plan)["status"], "blocked")
            self.assertFalse((self.root / "x.txt").exists())

    def test_interrupted_plan_is_read_only_and_never_resumes(self):
        def interrupt(message):
            if message["step"] == 2 and message["status"] == "running":
                raise InterruptedError()

        with self.assertRaises(InterruptedError):
            run_plan('Создай файл "Документы/first.txt" и создай файл "Документы/second.txt"', interrupt)
        history = inspect_plan("Покажи последний план")
        self.assertEqual(history["plan_state"], "running")
        self.assertEqual(history["step_statuses"], ["ok", "running"])
        self.assertIn("Итог не подтверждён", history["answer"])
        self.assertTrue((self.root / "first.txt").is_file())
        self.assertFalse((self.root / "second.txt").exists())

    def interrupt_between_transfers(self):
        (self.root / "source.txt").write_bytes(b"checkpoint")

        def interrupt(event):
            if event["step"] == 1 and event["status"] == "ok":
                raise InterruptedError

        with patch("assistant.ollama_reply", side_effect=AssertionError), self.assertRaises(InterruptedError):
            respond('Скопируй файл "Документы/source.txt" в "Документы/copy.txt" и '
                    'скопируй файл "Документы/copy.txt" в "Документы/next.txt"',
                    text_control=True, progress=interrupt)
        self.assertEqual(inspect_plan("Покажи последний план")["step_statuses"], ["ok", "queued"])

    def test_recover_between_committed_transfer_and_dependent_step(self):
        self.interrupt_between_transfers()
        self.assertEqual(resume_plan("Продолжи план 1")["status"], "blocked")
        with patch("assistant.ollama_reply", side_effect=AssertionError), patch("text_plan.route", wraps=route) as calls:
            restored = respond("Восстанови план 1", text_control=True)
            self.assertEqual(restored["status"], "awaiting_next")
            calls.assert_not_called()
            self.assertFalse((self.root / "next.txt").exists())
            self.assertEqual(respond("Продолжи план 1", text_control=True)["status"], "ok")
            self.assertEqual(resume_plan("Продолжи план 1")["status"], "blocked")
            executed = [c.args[0] for c in calls.call_args_list if not c.kwargs.get("preview")]
            self.assertEqual(executed, [restored["next_step"]])
        self.assertEqual((self.root / "next.txt").read_bytes(), b"checkpoint")

    def test_changed_transfer_between_steps_still_requires_review(self):
        self.interrupt_between_transfers()
        (self.root / "copy.txt").write_bytes(b"changed")
        self.assertEqual(recover_plan("Восстанови план 1")["status"], "needs_review")
        self.assertEqual(resume_plan("Продолжи план 1")["status"], "blocked")
        self.assertFalse((self.root / "next.txt").exists())

    def test_checkpoint_on_queued_step_prevents_replay(self):
        self.interrupt_between_transfers()
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("""INSERT INTO copy_checkpoints
                          SELECT plan,2,source,destination,sha256,device,inode
                          FROM copy_checkpoints WHERE plan=1 AND number=1""")
        self.assertEqual(recover_plan("Восстанови план 1")["status"], "needs_review")
        self.assertEqual(resume_plan("Продолжи план 1")["status"], "blocked")
        self.assertFalse((self.root / "next.txt").exists())
