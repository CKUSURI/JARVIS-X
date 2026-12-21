import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import assistant
import folder_tools


class FolderToolTests(unittest.TestCase):
    def test_routes_allowlisted_commands_without_a_model_or_history(self):
        examples = {"Открой фотографии!": "pictures", "Открой папку с фотографиями.": "pictures",
                    "Джарвис, открой папку с фотографиями.": "pictures",
                    "Жарвис открой папу с фотографиями.": "pictures",
                    "Джервис, открой папку с фотографиями.": "pictures",
                    "Джерес, открой папку с фотографиями.": "pictures",
                    "Для рви с открой папку с фотографиями.": "pictures",
                    "Джарбис, открой папку с фотографиями.": "pictures",
                    "Jarvis — открой папку с фотографиями": "pictures",
                    "Покажи загрузки": "downloads", "Открой мои документы": "documents",
                    "Открой рабочий стол": "desktop", "Открой видео": "videos", "Открой музыку": "music"}
        history = []
        model = Mock(side_effect=AssertionError("Model should not be used"))
        with patch.object(folder_tools, "open_folder", return_value=("ok", "Подтверждено")) as open_folder:
            for phrase, target in examples.items():
                with self.subTest(phrase=phrase):
                    self.assertEqual(assistant.respond(phrase, history, model)["status"], "ok")
                    open_folder.assert_called_with(target)
        self.assertEqual(history, [])
        model.assert_not_called()

    def test_ambiguity_and_injected_targets_never_open_anything(self):
        with patch.object(folder_tools, "open_folder") as open_folder:
            for phrase in ("Открой папку", "Открой фото и видео", "Открой C:\\Windows",
                           "Джарвис, открой фотографии; calc.exe", "Открой ..\\Документы",
                           "Покажи папу с фотографиями", "Жарвис открой папу с фотографиями и видео",
                           "Неразборчиво, открой папку с фотографиями",
                           "Пока не открой папку с фотографиями",
                           "Джарю с открытой папку с фотографиями."):
                self.assertEqual(assistant.respond(phrase)["status"], "clarify")
            open_folder.assert_not_called()
        self.assertIsNone(folder_tools.supervise_folder("Покажи прогноз погоды"))
        with self.assertRaises(ValueError):
            folder_tools.open_folder("C:\\Windows")

    def test_resolved_path_and_verification_outcome(self):
        path = Mock(spec=Path)
        path.is_absolute.return_value = True
        path.is_dir.return_value = True
        with patch.object(folder_tools, "known_folder", return_value=path), patch.object(
            folder_tools, "reveal_folder", side_effect=[False, True],
        ) as reveal:
            self.assertEqual(folder_tools.open_folder("pictures")[0], "unconfirmed")
            self.assertEqual(folder_tools.open_folder("pictures")[0], "ok")
            reveal.assert_called_with(path)
            path.is_dir.return_value = False
            self.assertEqual(folder_tools.open_folder("pictures")[0], "unavailable")
            self.assertEqual(reveal.call_count, 2)
