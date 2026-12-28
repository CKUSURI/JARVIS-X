from functools import partial
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from assistant import chat, main, respond
from text_close import CloseSession


class TextCloseTests(unittest.TestCase):
    def test_chat_confirmation_cannot_cross_sessions_or_reset(self):
        def session(*commands):
            with patch("builtins.input", side_effect=[*commands, "/exit"]), patch("builtins.print") as output:
                chat()
            return json.loads(output.call_args.args[0])["status"]

        request = "Закрой Блокнот"
        confirm = "Подтверждаю закрытие блокнот"
        prepared = {"status": "ready", "pid": 7, "hwnd": 10, "started": "123"}
        with tempfile.TemporaryDirectory() as temp, patch("text_close.DATABASE", Path(temp) / "close.db"):
            with patch("text_close.windows_app", side_effect=lambda op, *args:
                       prepared if op == "prepare_close" else {"status": "pending"}) as execute:
                self.assertEqual(session(request), "confirmation_required")
                self.assertEqual(session(confirm), "blocked")
                self.assertEqual(session(request, "/reset", confirm), "blocked")
                self.assertEqual(session(request, confirm), "pending")
                self.assertEqual(sum(c.args[0] == "close_app" for c in execute.call_args_list), 1)

    def test_hud_workers_isolate_sessions_and_replaced_requests(self):
        def worker(text, context):
            data = context + "\n" + text
            with patch("sys.argv", ["assistant.py", "--local", "--stdin", "--hud-context"]), \
                    patch("sys.stdin", StringIO(data)), patch("builtins.print") as output:
                main()
            self.assertNotIn(context, output.call_args.args[0])
            return json.loads(output.call_args.args[0])["status"]

        request = "Закрой Блокнот"
        confirm = "Подтверждаю закрытие блокнот"
        a, b = CloseSession(), CloseSession()
        first = {"status": "ready", "pid": 7, "hwnd": 10, "started": "123"}
        other = {**first, "hwnd": 11}
        with tempfile.TemporaryDirectory() as temp, patch("text_close.DATABASE", Path(temp) / "close.db"):
            with patch("text_close.windows_app", side_effect=[
                first, other, first, {"status": "unconfirmed"}, {"status": "ok"},
            ]) as execute:
                old = a.context(request)
                self.assertEqual(worker(request, old), "confirmation_required")
                self.assertEqual(worker(confirm, b.context(confirm)), "blocked")
                self.assertEqual(worker(confirm, b.session + ":" + a.request), "blocked")
                self.assertEqual(worker(request, b.context(request)), "confirmation_required")
                self.assertEqual(worker(request, a.context(request)), "confirmation_required")
                self.assertEqual(worker(confirm, old), "blocked")
                self.assertEqual(worker(confirm, b.context(confirm)), "unconfirmed")
                execute.assert_called_with("close_app", "notepad", {"pid": 7, "hwnd": 11, "started": "123"})
                self.assertEqual(worker(confirm, b.context(confirm)), "blocked")
                self.assertEqual(worker(confirm, a.context(confirm)), "ok")
                execute.assert_called_with("close_app", "notepad", {"pid": 7, "hwnd": 10, "started": "123"})
                self.assertEqual(worker(confirm, a.context(confirm)), "blocked")
                self.assertEqual(execute.call_count, 5)

    def test_one_shot_has_no_shared_confirmation(self):
        with patch("text_close.windows_app") as execute:
            for text in ("Закрой Блокнот", "Подтверждаю закрытие блокнот"):
                self.assertEqual(respond(text, text_control=True)["status"], "blocked")
            execute.assert_not_called()

    def test_hud_keeps_context_out_of_arguments_and_unrelated_turns(self):
        from hud import Dashboard, QProcess

        with tempfile.TemporaryDirectory() as temp, patch.object(Dashboard, "refresh"), \
                patch("hud.confirmation_status", return_value=False):
            hud = Dashboard(Path(temp) / "queue.db", local_text=True)
            hud.voice = Mock()
            hud.voice.state.return_value = QProcess.NotRunning

            def send(text):
                self.assertTrue(hud.submitText(text))
                hud.send_text()
                return hud.voice.start.call_args.args[1], hud.voice.write.call_args.args[0].decode()

            args, data = send("Закрой Блокнот")
            context, question = data.split("\n")
            self.assertEqual(question, "Закрой Блокнот")
            self.assertIn("--hud-context", args)
            self.assertNotIn(context, " ".join(args))
            args, data = send("/help")
            self.assertNotIn("--hud-context", args)
            self.assertEqual(data, "/help")
            self.assertEqual(send("Подтверждаю закрытие блокнот")[1].split("\n")[0], context)
            self.assertNotEqual(send("Закрой Блокнот")[1].split("\n")[0], context)

    def test_text_confirmation_is_bound_and_consumed(self):
        prepared = {"status": "ready", "pid": 7, "hwnd": 10, "started": "123"}
        send = partial(respond, text_control=True, close_context=CloseSession().context("Закрой Блокнот"))
        with tempfile.TemporaryDirectory() as temp, patch("text_close.DATABASE", Path(temp) / "close.db"):
            with patch("text_close.windows_app", side_effect=[prepared, {"status": "pending"}]) as execute:
                self.assertEqual(respond("Закрой Блокнот")["status"], "blocked")
                self.assertEqual(send("Закрой Блокнот")["status"], "confirmation_required")
                self.assertEqual(send("Подтверждаю закрытие калькулятор")["status"], "blocked")
                self.assertEqual(send("Подтверждаю закрытие блокнот")["status"], "pending")
                self.assertEqual(send("Подтверждаю закрытие блокнот")["status"], "blocked")
                execute.assert_called_with("close_app", "notepad", {"pid": 7, "hwnd": 10, "started": "123"})
                self.assertEqual(execute.call_count, 2)

    def test_clock_rollback_cannot_extend_close_confirmation(self):
        send = partial(respond, text_control=True, close_context=CloseSession().context("Закрой Блокнот"))
        prepared = {"status": "ready", "pid": 7, "hwnd": 10, "started": "123"}
        with tempfile.TemporaryDirectory() as temp, patch("text_close.DATABASE", Path(temp) / "close.db"):
            with patch("text_close.time") as clock, patch("text_close.windows_app", return_value=prepared) as execute:
                clock.time.return_value = 1000
                clock.monotonic.return_value = 100
                self.assertEqual(send("Закрой Блокнот")["status"], "confirmation_required")
                clock.time.return_value = 990
                clock.monotonic.return_value = 160
                self.assertEqual(send("Подтверждаю закрытие блокнот")["status"], "blocked")
                # A deadline from an older worker using Unix time is outside this clock domain.
                clock.monotonic.return_value = 1_700_000_000
                self.assertEqual(send("Закрой Блокнот")["status"], "confirmation_required")
                clock.monotonic.return_value = 161
                self.assertEqual(send("Подтверждаю закрытие блокнот")["status"], "blocked")
                self.assertEqual(execute.call_count, 2)

    def test_expired_confirmation_and_system_targets_are_rejected(self):
        send = partial(respond, text_control=True, close_context=CloseSession().context("Закрой Блокнот"))
        with tempfile.TemporaryDirectory() as temp, patch("text_close.DATABASE", Path(temp) / "close.db"):
            with patch("text_close.windows_app", return_value={"status": "ready", "pid": 7, "hwnd": 10,
                                                               "started": "123"}) as execute:
                with patch("text_close.time") as clock:
                    clock.monotonic.side_effect = [100, 100, 161]
                    send("Закрой Блокнот")
                    self.assertEqual(send("Подтверждаю закрытие блокнот")["status"], "blocked")
                self.assertEqual(send("Закрой PowerShell")["status"], "blocked")
                execute.assert_called_once_with("prepare_close", "notepad")
