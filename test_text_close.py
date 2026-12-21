from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from assistant import respond


class TextCloseTests(unittest.TestCase):
    def test_text_confirmation_is_bound_and_consumed(self):
        prepared = {"status": "ready", "pid": 7, "hwnd": 10, "started": "123"}
        with tempfile.TemporaryDirectory() as temp, patch("text_close.DATABASE", Path(temp) / "close.db"):
            with patch("text_close.windows_app", side_effect=[prepared, {"status": "pending"}]) as execute:
                self.assertEqual(respond("Закрой Блокнот")["status"], "blocked")
                self.assertEqual(respond("Закрой Блокнот", text_control=True)["status"], "confirmation_required")
                self.assertEqual(respond("Подтверждаю закрытие калькулятор", text_control=True)["status"], "blocked")
                self.assertEqual(respond("Подтверждаю закрытие блокнот", text_control=True)["status"], "pending")
                self.assertEqual(respond("Подтверждаю закрытие блокнот", text_control=True)["status"], "blocked")
                execute.assert_called_with("close_app", "notepad", {"pid": 7, "hwnd": 10, "started": "123"})
                self.assertEqual(execute.call_count, 2)

    def test_expired_confirmation_and_system_targets_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp, patch("text_close.DATABASE", Path(temp) / "close.db"):
            with patch("text_close.windows_app", return_value={"status": "ready", "pid": 7, "hwnd": 10,
                                                               "started": "123"}) as execute:
                with patch("text_close.time.time", side_effect=[100, 161]):
                    respond("Закрой Блокнот", text_control=True)
                    self.assertEqual(respond("Подтверждаю закрытие блокнот", text_control=True)["status"], "blocked")
                self.assertEqual(respond("Закрой PowerShell", text_control=True)["status"], "blocked")
                execute.assert_called_once_with("prepare_close", "notepad")
