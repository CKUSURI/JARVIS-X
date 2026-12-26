"""Explicit local notes. No access to dialogue turns, tools or model providers."""
import argparse
from collections import Counter
from contextlib import closing
import json
import math
import os
import stat
from pathlib import Path
import re
import sqlite3
import sys
from uuid import uuid4


DATABASE = Path(__file__).resolve().parent / "state" / "dialogue.sqlite3"
ALIASES = {
    "гарнитура": "наушники", "headset": "наушники", "headphones": "наушники",
    "mic": "микрофон", "microphone": "микрофон",
    "экран": "монитор", "screen": "монитор", "display": "монитор",
    "встреча": "совещание", "meeting": "совещание",
}


def terms(text):
    words = re.findall(r"\w+", text.casefold().replace("ё", "е"))
    return Counter(ALIASES.get(word, word) for word in words)


def cosine(left, right):
    norm = math.sqrt(sum(x*x for x in left.values()) * sum(x*x for x in right.values()))
    return sum(count * right[word] for word, count in left.items()) / norm if norm else 0.0


def checked(value, limit):
    if not value.strip() or len(value) > limit or "\x00" in value:
        raise ValueError
    return value.strip()


def storage_identity():
    folder = DATABASE.parent.lstat()
    if not stat.S_ISDIR(folder.st_mode) or DATABASE.parent.is_junction():
        raise ValueError
    try:
        info = DATABASE.lstat()
    except FileNotFoundError:
        return folder, None
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValueError
    return folder, info


def connect():
    folder, before = storage_identity()
    db = sqlite3.connect(DATABASE)
    try:
        current, after = storage_identity()
        if (after is None or not os.path.samestat(folder, current)
                or (before is not None and not os.path.samestat(before, after))):
            raise ValueError
        return db
    except (OSError, ValueError):
        db.close()
        raise


def add(text, source):
    text, source = checked(text, 1000), checked(source, 80)
    if not terms(text):
        raise ValueError
    note_id = uuid4().hex
    DATABASE.parent.mkdir(exist_ok=True)
    with closing(connect()) as db, db:
        db.execute("""CREATE TABLE IF NOT EXISTS explicit_notes (
                   id TEXT PRIMARY KEY, source TEXT NOT NULL, body TEXT NOT NULL,
                   created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
        db.execute("INSERT INTO explicit_notes(id,source,body) VALUES (?,?,?)", (note_id, source, text))
    return note_id


def has_notes(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='explicit_notes'").fetchone()


def search(query):
    vector = terms(checked(query, 200))
    if not vector:
        raise ValueError
    if not DATABASE.exists():
        return []
    with closing(connect()) as db:
        if not has_notes(db):
            return []
        db.row_factory = sqlite3.Row
        db.create_function("similarity", 1, lambda body: cosine(vector, terms(body)))
        rows = db.execute("""SELECT id,source,body AS untrusted_text,created,similarity(body) AS score
                             FROM explicit_notes WHERE score > 0
                             ORDER BY score DESC, created DESC, id LIMIT 10""")
        return [dict(row) for row in rows]


def forget(note_id):
    if not re.fullmatch("[0-9a-f]{32}", note_id):
        raise ValueError
    if not DATABASE.exists():
        return False
    with closing(connect()) as db, db:
        if not has_notes(db):
            return False
        db.execute("PRAGMA secure_delete=ON")
        return db.execute("DELETE FROM explicit_notes WHERE id=?", (note_id,)).rowcount == 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("add", help="Read one note from stdin").add_argument("--source", required=True)
    commands.add_parser("find", help="Read one query from stdin")
    commands.add_parser("forget").add_argument("id")
    args = parser.parse_args()
    try:
        if args.command == "add":
            result = {"id": add(sys.stdin.readline(1002).rstrip("\r\n"), args.source)}
        elif args.command == "find":
            result = {"matches": search(sys.stdin.readline(202).rstrip("\r\n"))}
        else:
            result = {"deleted": forget(args.id)}
    except ValueError:
        parser.exit(2, "Invalid input or unsafe storage path.\n")
    except (OSError, sqlite3.Error):
        parser.exit(1, "Local notes unavailable.\n")
    print(json.dumps(result, ensure_ascii=True))


if __name__ == "__main__":
    main()
