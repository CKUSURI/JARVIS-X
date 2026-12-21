from io import BytesIO
from datetime import datetime
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

import assistant


class AssistantTests(unittest.TestCase):
    def test_repeat_reply_uses_only_previous_voice_text(self):
        with patch.object(assistant, "ollama_reply") as local, patch.object(assistant, "supervise_app") as app:
            replay = assistant.respond("Джарвис, повтори ответ", voice_control=True, previous_reply="Папка открыта.")
            missing = assistant.respond("Повтори последний ответ", voice_control=True)
        self.assertEqual((replay["action"], replay["answer"]), ("repeat_reply", "Папка открыта."))
        self.assertEqual(missing["status"], "missing")
        local.assert_not_called()
        app.assert_not_called()

    def test_local_arithmetic_accepts_russian_commands_and_rejects_division_by_zero(self):
        cases = {"Джарвис, сколько будет 12 умножить на 7?": "Результат 84.",
                 "Посчитай минус 2,5 плюс 1": "Результат -1,5.",
                 "Посчитай 12/0": "На ноль делить нельзя."}
        with patch.object(assistant, "ollama_reply") as local:
            for phrase, answer in cases.items():
                self.assertEqual(assistant.respond(phrase, voice_control=True)["answer"], answer)
        local.assert_not_called()
        self.assertIsNone(assistant.calculate_from_phrase("посчитай 2 + 3 + 4"))

    def test_timer_duration_and_cancellation_are_local(self):
        with patch.object(assistant, "ollama_reply") as local:
            self.assertEqual(assistant.respond("Джарвис, поставь таймер на пять минут", voice_control=True)["timer_seconds"], 300)
            self.assertEqual(assistant.respond("Отмени таймер", text_control=True)["timer_seconds"], 0)
            self.assertEqual(assistant.respond("Поставь таймер на 25 часов", text_control=True)["status"], "clarify")
        local.assert_not_called()

    def test_clock_and_calendar_use_local_time_without_a_model(self):
        with patch.object(assistant, "datetime") as clock, patch.object(assistant, "ollama_reply") as local:
            clock.now.return_value = datetime(2026, 12, 7, 9, 5)
            time = assistant.respond("Джарвис, который час?", voice_control=True)
            date = assistant.respond("Какое сегодня число?", text_control=True)
        self.assertEqual(time["answer"], "Сейчас 09:05.")
        self.assertEqual(date["answer"], "Сегодня понедельник, 7 декабря 2026 года.")
        local.assert_not_called()

    def test_command_help_is_local_and_matches_input_mode(self):
        with patch.object(assistant, "ollama_reply") as local:
            voice = assistant.respond("Джарвис, что ты умеешь?", voice_control=True)
            text = assistant.respond("/help", text_control=True)
        self.assertEqual(voice["action"], "command_help")
        self.assertIn("Выключи микрофон", voice["answer"])
        self.assertNotIn("Установи громкость", voice["answer"])
        self.assertIn("Установи громкость", text["answer"])
        local.assert_not_called()

    def test_system_status_stays_local_when_sensors_are_unavailable(self):
        with patch.object(assistant, "status_summary", return_value=""), patch.object(assistant, "ollama_reply") as local:
            result = assistant.respond("Джарвис, покажи состояние системы", voice_control=True)
        self.assertEqual((result["source"], result["action"], result["status"]),
                         ("windows", "system_status", "unavailable"))
        local.assert_not_called()

    def test_ollama_transport_failure_is_reported_without_retry(self):
        with patch.object(assistant, "post_json", side_effect=TimeoutError()) as send:
            with self.assertRaises(assistant.LocalModelUnavailable):
                assistant.ollama_reply("Вопрос")
        send.assert_called_once()

    def test_voice_provider_recovery_keeps_local_history_out_of_cloud(self):
        cloud = [{"role": "user", "content": "Облачный вопрос"}, {"role": "assistant", "content": "Облачный ответ"}]
        history = cloud.copy()
        with patch.object(assistant, "ollama_reply", return_value="Локальный ответ") as local:
            respond = assistant.respond
            respond("Локальная реплика", history, voice_control=True)
            with patch.object(assistant, "gemini_provider") as provider:
                primary = provider.return_value
                primary.side_effect = [TimeoutError(), "Готово"]
                respond("Проверка", history, primary, voice_control=True, cloud_history=cloud)
                self.assertEqual(respond("Дальше", history, primary, voice_control=True,
                                         cloud_history=cloud)["source"], "gemini")
        self.assertIn("Локальная реплика", [row["content"] for row in local.call_args.args[1]])
        self.assertEqual([call.args[1] for call in primary.call_args_list], [cloud, cloud])

    def test_voice_context_reset_is_local_and_changes_session_only(self):
        history = [{"role": "user", "content": "Контекст"}]
        with patch.object(assistant, "ollama_reply") as local:
            result = assistant.respond("Джарвис, начни новый диалог!", history, voice_control=True)
        self.assertEqual((result["source"], result["action"], result["status"]),
                         ("windows", "reset_voice_context", "ok"))
        self.assertEqual(history, [])
        local.assert_not_called()

    def test_post_json_closes_http_error_response(self):
        response = BytesIO(b"error body")
        failure = HTTPError("https://example.invalid", 503, "Unavailable", {}, response)
        with patch.object(assistant, "build_opener") as opener:
            opener.return_value.open.side_effect = failure
            with self.assertRaises(HTTPError):
                assistant.post_json("https://example.invalid", {}, 1)
        self.assertTrue(response.closed)

    def test_primary_failure_falls_back_with_same_history(self):
        history = [{"role": "user", "content": "Привет"}, {"role": "assistant", "content": "Здравствуй"}]
        with patch.dict(assistant.os.environ, {"GEMINI_API_KEY": "test-key"}):
            primary = assistant.gemini_provider("gemini-test")
        previous = history.copy()
        failure = HTTPError("https://example.invalid", 503, "Unavailable", {}, None)
        with patch.object(assistant, "post_json", side_effect=failure):
            with patch.object(assistant, "ollama_reply", return_value="Локальный ответ") as local:
                result = assistant.respond("Продолжим?", history, primary)
        self.assertEqual(result["fallback_from"], "gemini")
        self.assertEqual(result["fallback_reason"], "http_503")
        self.assertEqual(local.call_args.args[1][:2], previous)
        self.assertEqual(history[-1]["content"], "Локальный ответ")

    def test_primary_success_skips_ollama(self):
        with patch.dict(assistant.os.environ, {"GEMINI_API_KEY": "test-key"}):
            primary = assistant.gemini_provider("gemini-test")
        body = {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "Готово"}]}}]}
        with patch.object(assistant, "post_json", return_value=body) as transport:
            with patch.object(assistant, "ollama_reply") as local:
                result = assistant.respond("Проверка", primary=primary)
        self.assertEqual(result, {"source": "gemini", "answer": "Готово"})
        self.assertEqual(transport.call_args.args[1]["contents"][0]["role"], "user")
        local.assert_not_called()

    def test_chat_retains_only_recent_successful_turns(self):
        history = []
        with patch.object(assistant, "ollama_reply", return_value="ответ"):
            for index in range(7):
                assistant.respond(f"вопрос {index}", history)
        self.assertEqual(len(history), 12)
        self.assertEqual(history[0]["content"], "вопрос 1")
        previous = history.copy()
        with patch.object(assistant, "ollama_reply", side_effect=OSError):
            with self.assertRaises(OSError):
                assistant.respond("повтор", history)
        assistant.respond("/system", history)
        self.assertEqual(history, previous)

    def test_windows_command_works_without_model(self):
        with patch.object(assistant, "ollama_reply") as model:
            result = assistant.respond("/СИСТЕМА")
        self.assertEqual(result["source"], "windows")
        self.assertGreater(result["data"]["build"], 0)
        model.assert_not_called()

    def test_model_output_is_only_text(self):
        with patch.object(assistant, "system_info") as system:
            with patch.object(assistant, "ollama_reply", return_value="/system"):
                result = assistant.respond("Что ты умеешь?")
        self.assertEqual(result, {"source": "ollama", "answer": "/system"})
        system.assert_not_called()

    def test_unknown_commands_and_invalid_input_are_rejected(self):
        with patch.object(assistant, "ollama_reply") as model:
            for value in ("/shutdown", "/system something", " ", "а" * 1501):
                with self.subTest(value=value[:32]), self.assertRaises(ValueError):
                    assistant.respond(value)
        model.assert_not_called()
