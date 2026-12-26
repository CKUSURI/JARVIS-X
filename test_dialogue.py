from contextlib import chdir
from pathlib import Path
import tempfile
import unittest

from dialogue import Dialogue


class DialogueTests(unittest.TestCase):
    def test_relative_path_stays_with_original_database_after_chdir(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = Path(directory) / "first", Path(directory) / "second"
            first.mkdir()
            second.mkdir()
            name = Path("dialogue.sqlite3")
            with chdir(first):
                original = Dialogue(name)
                self.assertTrue(original.save(0, "Первая запись", "А"))
                revision, _ = original.snapshot()
            other = Dialogue(second / name)
            self.assertTrue(other.save(0, "Чужая запись", "Б"))
            with chdir(second):
                self.assertTrue(original.save(revision, "Вторая запись", "В"))
                original.record_action("local_clock", "ok")
                self.assertEqual(original.search("Чужая"), [])
                reopened = Dialogue(first / name)
                self.assertEqual(reopened.snapshot()[0], 2)
                self.assertEqual(reopened.search("Вторая"), [{"question": "Вторая запись", "answer": "В"}])
                original.clear()
                self.assertFalse(original.save(revision, "Устаревшая", "Г"))
            reopened = Dialogue(first / name)
            self.assertEqual(reopened.snapshot(), (3, []))
            self.assertEqual(reopened.actions()[0]["name"], "local_clock")
            untouched = Dialogue(second / name)
            self.assertEqual(untouched.snapshot()[0], 1)
            self.assertEqual(untouched.search("запись"), [{"question": "Чужая запись", "answer": "Б"}])
            self.assertEqual(untouched.actions(), [])

    def test_search_and_action_log_are_independent(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Dialogue(Path(directory) / "dialogue.sqlite3")
            revision, _ = db.snapshot()
            db.save(revision, "Ёлка и 100%", "Ответ")
            db.record_action("system_info", "ok")
            self.assertEqual(len(db.search("ЁЛКА")), 1)
            self.assertEqual(len(db.search("%")), 1)
            self.assertEqual(db.search("_"), [])
            db.clear()
            self.assertEqual(db.search("ёлка"), [])
            self.assertEqual(db.actions()[0]["name"], "system_info")

    def test_reopen_and_clear(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "dialogue.sqlite3"
            first = Dialogue(path)
            for index in range(7):
                revision, _ = first.snapshot()
                self.assertTrue(first.save(revision, str(index), "ответ"))
            second = Dialogue(path)
            revision, history = second.snapshot()
            self.assertEqual(len(history), 12)
            self.assertEqual(history[0]["content"], "1")
            second.clear()
            self.assertFalse(first.save(revision, "устаревший вопрос", "ответ"))
            self.assertEqual(first.snapshot()[1], [])
