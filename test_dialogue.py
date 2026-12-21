from pathlib import Path
import tempfile
import unittest

from dialogue import Dialogue


class DialogueTests(unittest.TestCase):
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
