"""Decision Journal - a persistent record of the decisions EON acts on. Every enacted action
(migrate, consolidate, cordon, or an Ask-EON command) appends one entry: what it saw, why, what
it did, the outcome, the lesson, and a confidence. Stored in SQLite so it survives a restart."""
from __future__ import annotations
import sqlite3
import time
from pathlib import Path


class Journal:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.conn.execute(
            "CREATE TABLE IF NOT EXISTS journal ("
            "id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, observation TEXT, reasoning TEXT, "
            "action TEXT, outcome TEXT, lesson TEXT, confidence INTEGER)"
        )
        self.conn.commit()

    def record(self, observation, reasoning, action, outcome, lesson="", confidence=80):
        self.conn.execute(
            "INSERT INTO journal(ts,observation,reasoning,action,outcome,lesson,confidence) "
            "VALUES(?,?,?,?,?,?,?)",
            (time.time(), observation, reasoning, action, outcome, lesson, int(confidence)),
        )
        self.conn.commit()

    def recent(self, limit: int = 25) -> list[dict]:
        cur = self.conn.execute(
            "SELECT ts,observation,reasoning,action,outcome,lesson,confidence "
            "FROM journal ORDER BY id DESC LIMIT ?", (limit,))
        cols = ["ts", "observation", "reasoning", "action", "outcome", "lesson", "confidence"]
        return [dict(zip(cols, row)) for row in cur.fetchall()]

    def count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM journal").fetchone()[0]
