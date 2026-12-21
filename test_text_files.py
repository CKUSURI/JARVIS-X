from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from assistant import respond


class TextFileTests(unittest.TestCase):
    def setUp(self):
        context = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(context.cleanup)
        self.root = Path(context.name)
        known = patch("text_files.known_folder", return_value=self.root)
        known.start()
        self.addCleanup(known.stop)
        aliases = patch("text_files.FOLDER_ALIASES", self.root / "aliases.sqlite3")
        aliases.start()
        self.addCleanup(aliases.stop)

    def command(self, text):
        return respond(text, text_control=True)

    def test_voice_file_changes_are_blocked_locally(self):
        existing = self.root / "отчёт.txt"
        existing.write_bytes(b"fixture contents")
        with patch("assistant.ollama_reply") as local, patch("assistant.gemini_provider") as cloud:
            for phrase in ("Джарвис, удали файл отчёт", "Перезапиши файл отчёт", "Создай папку Работа",
                           "Скопируй файл отчёт", "Перемести файл отчёт", "Запомни папку Работа"):
                result = respond(phrase, primary=cloud, voice_control=True)
                self.assertEqual((result["source"], result["action"], result["status"]),
                                 ("windows", "file_change", "blocked"))
        local.assert_not_called()
        cloud.assert_not_called()
        self.assertEqual(list(self.root.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"fixture contents")

    def test_voice_open_requires_one_match_and_a_supported_text_extension(self):
        project = self.root / "Проект"
        project.mkdir()
        (project / "Отчёт.txt").touch()
        (project / "Программа.exe").touch()
        command = "Джарвис, открой файл отчёт в папке Проект"
        self.assertEqual(self.command('Запомни папку "Документы/Проект" как "Проект"')["status"], "ok")
        with patch("text_files.open_in_notepad", return_value=True) as open_file:
            self.assertEqual(respond(command, voice_control=True)["status"], "ok")
            (project / "Другой отчёт.txt").touch()
            self.assertEqual(respond(command, voice_control=True)["status"], "clarify")
            self.assertEqual(respond("Открой файл Программа в папке Проект", voice_control=True)["status"], "clarify")
        open_file.assert_called_once_with(project / "Отчёт.txt")

    def test_voice_search_is_read_only_and_scoped_to_saved_folder(self):
        directory = self.root / "Проект"
        directory.mkdir()
        (directory / "Отчёт проекта.txt").touch()
        (self.root / "Отчёт вне проекта.txt").touch()
        self.assertEqual(self.command('Запомни папку "Документы/Проект" как "Работа"')["status"], "ok")
        with patch("assistant.ollama_reply") as model:
            found = respond("Джарвис, найди файл отчёт в папке Работа.", voice_control=True)
            invalid = respond("Найди файл отчёт в папке Работа/..", voice_control=True)
        self.assertEqual((found["action"], found["answer"]), ("find_file", "Найдено: Отчёт проекта.txt"))
        self.assertEqual(invalid["status"], "clarify")
        model.assert_not_called()

    def test_registered_folder_is_reused_and_cannot_be_overwritten(self):
        directory = self.root / "Проект"
        directory.mkdir()
        (directory / "Отчёт.txt").write_text("fixture", encoding="utf-8")
        self.assertEqual(self.command('Запомни папку "Документы/Проект" как "Работа"')["status"], "ok")
        self.assertEqual(self.command('Добавь папку "Документы" как "работа"')["status"], "conflict")
        self.assertIn("Работа → Документы/Проект", self.command("Покажи сохранённые папки")["answer"])
        self.assertIn("Отчёт.txt", self.command('Найди файл "отчёт" в "Работа"')["answer"])
        with patch("text_files.reveal_folder", return_value=True) as reveal:
            self.assertEqual(self.command('Открой папку "Работа"')["status"], "ok")
            reveal.assert_called_once_with(directory)
            reveal.reset_mock()
            self.assertEqual(respond("Джарвис, открой папку Работа", voice_control=True)["status"], "ok")
            reveal.assert_called_once_with(directory)
        self.assertEqual(self.command('Создай файл "Работа/новый.txt"')["status"], "ok")
        self.assertTrue((directory / "новый.txt").is_file())

    def test_alias_does_not_grant_new_paths_or_follow_replacement(self):
        directory = self.root / "Проект"
        directory.mkdir()
        self.assertEqual(self.command('Запомни папку "C:/Windows" как "Система"')["status"], "clarify")
        self.assertEqual(self.command('Запомни папку "Документы/Проект" как "Загрузки"')["status"], "clarify")
        self.assertEqual(self.command('Запомни папку "Документы/Проект" как "Работа"')["status"], "ok")
        directory.rename(self.root / "Другой")
        directory.mkdir()
        with patch("text_files.reveal_folder") as reveal:
            self.assertEqual(self.command('Открой папку "Работа"')["status"], "clarify")
            self.assertEqual(respond("Джарвис, открой папку Работа", voice_control=True)["status"], "clarify")
            reveal.assert_not_called()

    def test_create_search_copy_and_move_nonempty_file(self):
        self.assertEqual(self.command('Создай папку "Документы/Папка"')["status"], "ok")
        self.assertEqual(self.command('Создай файл "Документы/Папка/Отчёт.txt"')["status"], "ok")
        original = self.root / "Папка/Отчёт.txt"
        original.write_bytes(b"fixture contents")
        self.assertIn("Отчёт.txt", self.command('Найди файл "отчёт" в "Документы/Папка"')["answer"])
        copy = 'Скопируй файл "Документы/Папка/Отчёт.txt" в "Документы/Копия.txt"'
        self.assertEqual(self.command(copy)["status"], "ok")
        self.assertEqual(self.command(copy)["status"], "conflict")
        self.assertEqual(self.command('Перемести файл "Документы/Копия.txt" в "Документы/Итог.txt"')["status"], "ok")
        self.assertFalse((self.root / "Копия.txt").exists())
        self.assertEqual((self.root / "Итог.txt").read_bytes(), original.read_bytes())

    def test_open_result_comes_from_windows_check(self):
        target = self.root / "Example.LOG"
        target.touch()
        phrase = 'Джарвис, открой файл "Документы/Example.LOG"'
        with patch("text_files.open_in_notepad", side_effect=[False, True]) as open_file:
            self.assertEqual(self.command(phrase)["status"], "unconfirmed")
            self.assertEqual(self.command(phrase)["status"], "ok")
            open_file.assert_called_with(target)

    def test_untrusted_paths_links_and_destructive_actions_are_refused(self):
        target = self.root / "Файл.txt"
        target.write_bytes(b"original")
        with patch("text_files.open_in_notepad") as execute:
            for path in ("C:/Windows/win.ini", "Документы/../outside.txt", "Документы/Файл.txt:stream",
                         "Документы/CON.txt", "Документы/Файл.txt."):
                with self.subTest(path=path):
                    self.assertEqual(self.command(f'Открой файл "{path}"')["status"], "clarify")
            with patch("text_files.linked", return_value=True):
                self.assertEqual(self.command('Открой файл "Документы/Файл.txt"')["status"], "clarify")
            self.assertEqual(self.command('Удали файл "Документы/Файл.txt"')["status"], "blocked")
            self.assertEqual(self.command('Перезапиши файл "Документы/Файл.txt"')["status"], "blocked")
            execute.assert_not_called()
        self.assertEqual(target.read_bytes(), b"original")
