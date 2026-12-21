import unittest
from unittest.mock import patch

from assistant import respond
from app_tools import supervise_app


class AppToolTests(unittest.TestCase):
    def test_window_controls_use_only_named_catalog_or_verified_active_target(self):
        examples = {"Сверни Блокнот": ("minimize_app", "notepad"),
                    "Разверни окно Блокнот": ("maximize_app", "notepad"),
                    "Восстанови активное окно": ("restore_app", "active"),
                    "Переключись на Хром": ("switch_app", "chrome")}
        with patch("app_tools.windows_app", return_value={"status": "ok"}) as execute:
            for phrase, target in examples.items():
                self.assertEqual(respond(phrase)["status"], "ok")
                execute.assert_called_with(*target)
            self.assertEqual(respond("Сверни браузер")["status"], "clarify")
            self.assertEqual(respond("Сверни окно PowerShell")["status"], "blocked")
            self.assertEqual(execute.call_count, len(examples))
    def test_aliases_route_locally_before_folder_and_language_model(self):
        examples = {"Джарвис, запусти Стим!": "steam", "Открой Дискорд": "discord",
                    "Запустить Google Chrome": "chrome", "Открой браузер": "browser",
                    "Джарвис открой телеграмм.": "telegram", "Открывай Steam": "steam",
                    "Запусти кокулятор": "calculator", "Джарвис, открой коккулятор": "calculator",
                    "Джарвис, открой колкулятор": "calculator"}
        with patch("app_tools.windows_app", return_value={"status": "ok", "name": "Проверка"}) as execute:
            for phrase, target in examples.items():
                self.assertEqual(respond(phrase)["action"], "launch_app")
                execute.assert_called_with("launch_app", target)

    def test_search_does_not_execute_and_uncertain_launch_does_not_claim_success(self):
        with patch("app_tools.windows_app", return_value={"status": "ok", "names": ["Steam"]}) as execute:
            self.assertIn("Steam", respond("Найди приложение Steam")["answer"])
            execute.assert_called_once_with("find_app", "steam")
        with patch("app_tools.windows_app", return_value={"status": "unconfirmed"}) as execute:
            self.assertIn("не подтвердила", respond("Запусти Steam")["answer"])

    def test_no_arbitrary_programs_paths_or_close(self):
        with patch("app_tools.windows_app") as execute:
            self.assertEqual(respond("Запусти powershell")["status"], "blocked")
            self.assertEqual(respond("Запусти Steam; calc")["status"], "clarify")
            self.assertEqual(respond("Закрой Steam")["status"], "blocked")
            self.assertIsNone(supervise_app("Открой папку с фотографиями"))
            execute.assert_not_called()
