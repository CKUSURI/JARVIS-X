import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

import gemini_check
import gemini_credentials as credentials


class GeminiApprovalTests(unittest.TestCase):
    def test_out_of_range_confirmation_timestamp_does_not_grant_access(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            folder = credentials.private(state)
            folder.mkdir()
            profile = {"id": "b" * 32, "model": credentials.MODEL, "free_confirmed_at": 10 ** 400}
            (folder / "gemini.dpapi.json").write_text(json.dumps(profile), encoding="utf-8")
            self.assertIsNone(credentials.profile_status(state)[0])
        with patch.object(credentials.time, "time", return_value=100000.0):
            for age, expected in ((-1, 0), (0, 86400), (86399, 1), (86400, 0)):
                remaining = credentials.seconds_left({"free_confirmed_at": 100000 - age})
                self.assertEqual(remaining, expected)

    def test_hud_starts_locally_with_missing_latest_review_and_recovers(self):
        from hud import Dashboard

        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            folder = credentials.private(state)
            folder.mkdir()
            profile = {"id": "b" * 32, "model": credentials.MODEL, "protected": "unchanged",
                       "free_confirmed_at": credentials.time.time()}
            (folder / "gemini.dpapi.json").write_text(json.dumps(profile), encoding="utf-8")
            database = state / "queue.sqlite3"
            proof = json.dumps({"profile_id": profile["id"], "accepted": True,
                                "model": credentials.MODEL, "probe_requests": 1})
            insert = "INSERT INTO jobs(kind,status,result) VALUES ('verify-gemini-free','done',?)"
            with closing(sqlite3.connect(database)) as db:
                db.execute("CREATE TABLE jobs(id INTEGER PRIMARY KEY,kind TEXT,status TEXT,result TEXT)")
                db.executemany(insert, [(proof,), (None,)])
                db.commit()
                dashboard = Dashboard(database, local_text=True)
                self.assertEqual(dashboard.primaryProvider, "Ollama")
                self.assertIsNone(credentials.approved_profile(state))
                db.execute(insert, (proof,))
                db.commit()
                dashboard.refresh()
                self.assertEqual(dashboard.primaryProvider, "Gemini")

    def test_expired_reviewed_profile_can_be_renewed_without_key_or_network(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            folder = credentials.private(state)
            folder.mkdir()
            profile = {"id": "b" * 32, "model": credentials.MODEL, "protected": "unchanged",
                       "free_confirmed_at": credentials.time.time() - 86401}
            target = folder / "gemini.dpapi.json"
            target.write_text(json.dumps(profile), encoding="utf-8")
            with self.assertRaises(ValueError):
                credentials.renew_confirmation(state, attested=True)
            with closing(sqlite3.connect(state / "queue.sqlite3")) as db, db:
                db.execute("CREATE TABLE jobs(id INTEGER,kind TEXT,status TEXT,result TEXT)")
                proof = {"profile_id": profile["id"], "accepted": True, "model": credentials.MODEL, "probe_requests": 1}
                db.execute("INSERT INTO jobs VALUES (1,'verify-gemini-free','done',?)", (json.dumps(proof),))
            self.assertEqual(credentials.confirmation_status(state)[0], "Ollama")
            with self.assertRaises(ValueError):
                credentials.renew_confirmation(state)
            with patch.object(credentials, "dpapi") as decrypt:
                credentials.renew_confirmation(state, attested=True)
            decrypt.assert_not_called()
            renewed, _ = credentials.read_profile(state)
            self.assertEqual(renewed["id"], profile["id"])
            self.assertEqual(renewed["protected"], profile["protected"])
            self.assertIsNotNone(credentials.approved_profile(state))
            with patch.object(credentials.time, "time", return_value=renewed["free_confirmed_at"] + 85000):
                self.assertEqual(credentials.confirmation_status(state)[0], "Gemini")
                self.assertTrue(credentials.confirmation_status(state)[3])

    def test_confirmation_does_not_accept_extra_text(self):
        for value in ("OK", "OK.", "ok", "OK!", " \nOk!\t", "OK?"):
            with self.subTest(value=value):
                self.assertTrue(gemini_check.is_confirmation(value))
        for value in ("", " ", None, "O K", "OK, thanks", "HTTP 503", "OK. Error"):
            with self.subTest(value=value):
                self.assertFalse(gemini_check.is_confirmation(value))

    def test_reviewer_rechecks_stored_answer_and_rejects_errors(self):
        profile = {"id": "a" * 32, "model": credentials.MODEL}
        evidence = {"profile_id": profile["id"], "model": profile["model"],
                    "probe_requests": 1, "accepted": False, "answer": "OK."}
        with patch.object(gemini_check, "profile_status", return_value=(profile, "")):
            with patch.object(gemini_check, "gemini_provider") as provider:
                status, result = gemini_check.reviewer({"queue_db": "queue.sqlite3", "draft": json.dumps(evidence)})
                self.assertEqual(status, "done")
                self.assertTrue(json.loads(result)["accepted"])
                for bad in ({"answer": ""}, {"answer": "OK. Error"}, {"error": 503}, {"probe_requests": 2}):
                    job = {"queue_db": "queue.sqlite3", "draft": json.dumps({**evidence, **bad})}
                    self.assertEqual(gemini_check.reviewer(job)[0], "blocked")
                provider.assert_not_called()

    def test_import_never_persists_plaintext_and_requires_free_confirmation(self):
        dummy = "AQ.local_test_secret_value_12345"
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            source = state / "key.txt"
            source.write_text(dummy, encoding="utf-8")
            with patch.object(credentials, "dpapi", side_effect=lambda data, decrypt=False:
                              dummy.encode("ascii") if decrypt else b"encrypted-fixture"):
                credentials.import_key(source, state)
                stored = (state / "private" / "gemini.dpapi.json").read_text(encoding="utf-8")
                self.assertNotIn(dummy, stored)
                self.assertIsNone(credentials.profile_status(state)[0])
                credentials.import_key(source, state, confirm_free=True)
                profile, _ = credentials.profile_status(state)
                self.assertEqual(credentials.unlock(profile), dummy)
            self.assertIsNone(credentials.approved_profile(state))

    def test_single_probe_review_and_activation_without_network(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            folder = credentials.private(state)
            folder.mkdir()
            profile = {"id": "a" * 32, "model": credentials.MODEL,
                       "free_confirmed_at": credentials.time.time()}
            (folder / "gemini.dpapi.json").write_text(json.dumps(profile), encoding="utf-8")
            database = state / "queue.sqlite3"
            job = {"queue_db": str(database), "roadmap": {"id": "live-gemini-" + profile["id"]}}
            with patch.object(gemini_check, "unlock", return_value="test-credential"):
                with patch.object(gemini_check, "gemini_provider") as provider:
                    provider.return_value.return_value = "OK"
                    status, draft = gemini_check.developer(job)
                    self.assertEqual(status, "draft")
                    self.assertEqual(gemini_check.developer(job)[0], "blocked")
                    provider.return_value.assert_called_once_with("Reply with exactly OK.", ())
            self.assertIsNone(credentials.approved_profile(state))
            status, approval = gemini_check.reviewer({**job, "draft": draft})
            self.assertEqual(status, "done")
            with closing(sqlite3.connect(database)) as db, db:
                db.execute("CREATE TABLE jobs(id INTEGER,kind TEXT,status TEXT,result TEXT)")
                db.execute("INSERT INTO jobs VALUES (1,'verify-gemini-free','done',?)", (approval,))
            self.assertEqual(credentials.approved_profile(state)["id"], profile["id"])
            with patch.object(credentials.time, "time", return_value=profile["free_confirmed_at"] + 86401):
                self.assertIsNone(credentials.approved_profile(state))
