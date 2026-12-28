from contextlib import closing
import io
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer
import subprocess
import sys
import threading
import time
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import notes
import note_embeddings as emb


def vector(x, y):
    return [x, y] + [0] * 766


class IndexTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(notes, "DATABASE", root / "test.db"))
        self.http = self.enterContext(patch.object(emb, "request", side_effect=self.reply))
        self.digest = "a" * 64
        self.sent = []
        self.first = notes.add("поезд", "private-source")
        self.second = notes.add("машина", "private-source")

    def reply(self, path, payload):
        if path == "/api/tags":
            return {"models": [{"name": emb.MODEL, "digest": self.digest}]}
        self.assertEqual(path, "/api/embed")
        self.sent.append(payload["input"])
        return {"model": emb.MODEL, "embeddings": [
            vector(1, 0) if word == "поезд" else vector(1, 2) for word in payload["input"]]}

    def test_explicit_search_reopens_index_and_delete_cascades(self):
        self.assertEqual(notes.search("авто"), [])
        self.http.assert_not_called()
        self.assertEqual(notes.reindex(), 2)
        self.assertEqual(notes.semantic("авто")["matches"][0]["id"], self.second)
        self.assertEqual(self.sent, [["поезд", "машина"], ["авто"]])
        self.assertTrue(notes.forget(self.second))
        with closing(notes.connect()) as db, db:
            self.assertEqual(db.execute("SELECT note_id FROM note_vectors").fetchall(), [(self.first,)])

    def fallback(self):
        self.assertEqual(notes.semantic("поезд"), {"mode": "words", "matches": notes.search("поезд")})

    def test_version_corruption_and_unindexed_note(self):
        self.fallback()
        self.http.assert_not_called()
        notes.reindex()
        self.digest = "b" * 64
        self.fallback()
        self.assertEqual(len(self.sent), 1)
        notes.reindex()
        with closing(notes.connect()) as db, db:
            db.execute("UPDATE note_vectors SET vector='[0]'")
        self.fallback()
        notes.reindex()
        notes.add("новая", "manual")
        self.fallback()

    def test_offline_and_concurrent_change(self):
        notes.reindex()
        self.http.side_effect = TimeoutError
        self.fallback()
        self.assertRaises(TimeoutError, notes.reindex)
        def conflict(path, payload):
            if payload:
                notes.forget(self.first)
            return self.reply(path, payload)
        self.http.side_effect = conflict
        self.assertRaises(ValueError, notes.reindex)
        self.http.side_effect = self.reply
        self.assertEqual(notes.semantic("авто")["matches"][0]["id"], self.second)

    def test_invalid_vectors(self):
        for bad in ([1], vector(0, 0), vector(float("nan"), 1), vector(float("inf"), 1),
                    vector(True, 1), vector("0", 1)):
            with self.assertRaises(ValueError):
                emb.unit(bad)

    def test_failed_delete_rolls_back_and_model_change_aborts(self):
        import sqlite3

        notes.reindex()
        with closing(notes.connect()) as db, db:
            db.execute("""CREATE TRIGGER block_delete BEFORE DELETE ON note_vectors BEGIN
                       SELECT RAISE(ABORT, 'test'); END""")
        self.assertRaises(sqlite3.IntegrityError, notes.forget, self.first)
        self.assertEqual(notes.semantic("поезд")["mode"], "semantic")

        def change(path, payload):
            if payload:
                self.digest = "c" * 64
            return self.reply(path, payload)

        self.http.side_effect = change
        self.assertRaises(ValueError, notes.reindex)
        self.digest = "a" * 64
        self.http.side_effect = self.reply
        self.assertEqual(notes.semantic("поезд")["mode"], "semantic")

    def test_reject_remote_and_excess_notes(self):
        self.http.side_effect = None
        self.http.return_value = {"models": [{"name": emb.MODEL, "digest": self.digest,
                                               "remote_host": "https://example.invalid"}]}
        self.assertRaises(ValueError, notes.reindex)
        self.http.assert_called_once_with("/api/tags", None)
        self.http.reset_mock()
        for _ in range(emb.LIMIT - 1):
            notes.add("test", "manual")
        self.assertRaises(ValueError, notes.reindex)
        self.http.assert_not_called()

    def test_forget_during_tag_lookup_prevents_stale_post(self):
        def remove(path, payload):
            if path == "/api/tags":
                notes.forget(self.first)
            return self.reply(path, payload)

        self.http.side_effect = remove
        self.assertRaises(ValueError, notes.reindex)
        self.assertEqual(self.sent, [])

    def test_change_during_search_preflight_skips_query(self):
        notes.reindex()
        self.sent.clear()

        def change(path, payload):
            if path == "/api/tags":
                notes.add("новая", "manual")
            return self.reply(path, payload)

        self.http.side_effect = change
        self.fallback()
        self.assertEqual(self.sent, [])

    def test_invalid_cached_version_never_contacts_backend(self):
        notes.reindex()
        self.http.reset_mock()
        with closing(notes.connect()) as db, db:
            db.execute("UPDATE note_vectors SET version=?", (b"broken",))
        self.fallback()
        self.http.assert_not_called()

    def replace_storage(self):
        original = notes.DATABASE
        replacement = original.with_name("replacement.db")
        with patch.object(notes, "DATABASE", replacement):
            self.current = notes.add("поезд новый", "current")
        if os.name == "nt":
            # Windows may deny renaming an open database. Simulate a path switch.
            notes.DATABASE = replacement
        else:
            replacement.replace(original)

    def test_cli_switch_during_embedding_drops_old_hits(self):
        notes.reindex()

        def switch(path, payload):
            if payload:
                self.replace_storage()
            return self.reply(path, payload)

        self.http.side_effect = switch
        with patch.object(sys, "argv", ["notes.py", "find", "--semantic"]), patch.object(
            sys, "stdin", io.StringIO("поезд\n")
        ), patch.object(sys, "stdout", io.StringIO()) as output:
            notes.main()
        result = json.loads(output.getvalue())
        self.assertEqual(result["mode"], "words")
        self.assertEqual([hit["id"] for hit in result["matches"]], [self.current])
        self.assertNotIn("private-source", output.getvalue())

    def test_switch_during_search_preflight_skips_query(self):
        notes.reindex()
        self.sent.clear()

        def switch(path, payload):
            if path == "/api/tags" and not hasattr(self, "current"):
                self.replace_storage()
            return self.reply(path, payload)

        self.http.side_effect = switch
        self.fallback()
        self.assertEqual(self.sent, [])

    def test_switch_during_reindex_prevents_old_note_submission(self):
        def switch(path, payload):
            if path == "/api/tags" and not hasattr(self, "current"):
                self.replace_storage()
            return self.reply(path, payload)

        self.http.side_effect = switch
        with self.assertRaises(ValueError):
            notes.reindex()
        self.assertEqual(self.sent, [])
        self.assertEqual(notes.search("поезд")[0]["id"], self.current)


class LoopbackTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        calls = self.calls

        class Local(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                calls.append(self.path)
                if self.server.mode == "slow":
                    time.sleep(.2)
                    return
                self.send_response(302 if self.server.mode == "redirect" else 200)
                self.send_header("Location", "/forbidden")
                self.end_headers()
                if self.server.mode == "large":
                    self.wfile.write(b"x" * 2048)
                elif self.command == "POST":
                    data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    calls.append(data)
                    self.wfile.write(json.dumps({"model": emb.MODEL,
                                                "embeddings": [vector(1, 0)]}).encode())
                else:
                    self.wfile.write(json.dumps({"models": [{"name": emb.MODEL,
                                                             "digest": "a"*64}]}).encode())

            do_POST = do_GET

        self.server = HTTPServer(("127.0.0.1", 0), Local)
        self.server.mode = "normal"
        self.addCleanup(self.server.server_close)
        thread = threading.Thread(target=self.server.serve_forever, args=(.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)
        self.enterContext(patch.object(emb, "PORT", self.server.server_port))

    def test_no_redirect_size_and_timeout(self):
        self.server.mode = "redirect"
        with patch.dict("os.environ", {"HTTP_PROXY": "http://127.0.0.1:1",
                                       "http_proxy": "http://127.0.0.1:1", "NO_PROXY": "", "no_proxy": ""}):
            self.assertRaises(ValueError, emb.signature)
        self.assertEqual(self.calls, ["/api/tags"])
        self.server.mode = "large"
        with patch.object(emb, "MAX_REPLY", 100):
            self.assertRaises(ValueError, emb.signature)
        self.server.mode = "slow"
        with patch.object(emb, "TIMEOUT", .05):
            self.assertRaises((OSError, emb.http.client.HTTPException), emb.signature)

    def test_cli_separate_processes(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        program = ("import notes,sys,pathlib; notes.DATABASE=pathlib.Path(sys.argv.pop(1)); "
                   "notes.emb.PORT=int(sys.argv.pop(1)); notes.main()")

        def run(*args, text=""):
            raw = subprocess.check_output(
                [sys.executable, "-X", "utf8", "-c", program, str(root / "test.db"), str(emb.PORT), *args],
                cwd=Path(__file__).parent, input=text.encode(), timeout=15)
            return json.loads(raw)

        key = run("add", "--source", "private", text="автомобиль")["id"]
        self.assertEqual(run("find", text="машина"), {"matches": []})
        self.assertEqual(self.calls, [])
        self.assertEqual(run("reindex"), {"indexed": 1})
        result = run("find", "--semantic", text="машина")
        self.assertEqual(result["matches"][0]["id"], key)
        self.assertEqual(result["mode"], "semantic")
        self.assertEqual([x for x in self.calls if isinstance(x, dict)], [
            {"model": emb.MODEL, "input": [t], "truncate": False} for t in ("автомобиль", "машина")])
        self.server.mode = "redirect"
        self.assertEqual(run("find", "--semantic", text="автомобиль")["mode"], "words")
        self.assertTrue(run("forget", key)["deleted"])
