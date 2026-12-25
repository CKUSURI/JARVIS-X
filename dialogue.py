"""Local opt-in storage for the text dialogue."""
from contextlib import closing
import sqlite3


class Dialogue:
    def __init__(self, path):
        # Each operation reconnects, so anchor relative paths before the first open.
        path = path.absolute()
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS turns (
                    id INTEGER PRIMARY KEY, question TEXT NOT NULL, answer TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memory (
                    id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS actions (
                    id INTEGER PRIMARY KEY, time TEXT DEFAULT CURRENT_TIMESTAMP,
                    name TEXT NOT NULL, outcome TEXT NOT NULL
                );
                INSERT OR IGNORE INTO memory VALUES (1, 0);
            """)

    def snapshot(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("BEGIN")
            revision = db.execute("SELECT revision FROM memory").fetchone()[0]
            turns = db.execute(
                "SELECT question,answer FROM turns ORDER BY id DESC LIMIT 6"
            ).fetchall()
        history = []
        for question, answer in reversed(turns):
            history.extend((
                {"role": "user", "content": question},
                {"role": "assistant", "content": answer},
            ))
        return revision, history

    def search(self, query):
        with closing(sqlite3.connect(self.path)) as db:
            db.create_function("fold", 1, str.casefold, deterministic=True)
            rows = db.execute(
                """SELECT question,answer FROM turns
                   WHERE instr(fold(question), ?) OR instr(fold(answer), ?)
                   ORDER BY id DESC LIMIT 20""",
                (query.casefold(), query.casefold()),
            ).fetchall()
        return [{"question": question, "answer": answer} for question, answer in rows]

    def record_action(self, name, outcome):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO actions(name,outcome) VALUES (?,?)", (name, outcome))

    def actions(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute(
                "SELECT time,name,outcome FROM actions ORDER BY id DESC LIMIT 20"
            )]

    def save(self, revision, question, answer):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute(
                "UPDATE memory SET revision=revision+1 WHERE revision=?", (revision,)
            ).rowcount
            if changed:
                db.execute("INSERT INTO turns(question,answer) VALUES (?,?)", (question, answer))
            return bool(changed)

    def clear(self):
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            db.execute("UPDATE memory SET revision=revision+1")
            db.execute("DELETE FROM turns")
