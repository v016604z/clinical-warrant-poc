"""Independent SQLite persistence for interview sessions and immutable artifacts."""
from __future__ import annotations

import json
import sqlite3
from typing import Any


class InterviewRepository:
    def __init__(self, path: str = "runtime-data/interview-demo.sqlite3"):
        self.connection = sqlite3.connect(path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        self.connection.executescript("""
        CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, revision INTEGER NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS operations(request_id TEXT PRIMARY KEY, session_id TEXT NOT NULL, digest TEXT NOT NULL, status TEXT NOT NULL, payload TEXT, FOREIGN KEY(session_id) REFERENCES sessions(id));
        CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY, session_id TEXT NOT NULL, payload TEXT NOT NULL, FOREIGN KEY(session_id) REFERENCES sessions(id));
        CREATE TABLE IF NOT EXISTS snapshots(id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, revision INTEGER NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS summaries(id TEXT PRIMARY KEY, session_id TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS reviews(id TEXT PRIMARY KEY, session_id TEXT NOT NULL, payload TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS usage(id INTEGER PRIMARY KEY, session_id TEXT NOT NULL, payload TEXT NOT NULL);
        """)
        self.connection.commit()
        self.connection.execute("UPDATE operations SET status='interrupted' WHERE status='processing'")
        self.connection.commit()

    def save_session(self, session: dict[str, Any], expected_revision: int | None = None) -> None:
        sid, revision = session["session_id"], session["revision"]
        payload = json.dumps(session, ensure_ascii=False)
        with self.connection:
            existing = self.connection.execute("SELECT revision FROM sessions WHERE id=?", (sid,)).fetchone()
            if existing is None:
                self.connection.execute("INSERT INTO sessions VALUES(?,?,?)", (sid, revision, payload))
            else:
                if expected_revision is not None and existing["revision"] != expected_revision:
                    raise RevisionConflict(existing["revision"])
                self.connection.execute("UPDATE sessions SET revision=?,payload=? WHERE id=?", (revision, payload, sid))
            for message in session.get("messages", []):
                self.connection.execute("INSERT OR IGNORE INTO messages VALUES(?,?,?)", (message["turn_id"], sid, json.dumps(message, ensure_ascii=False)))
            self.connection.execute("INSERT INTO snapshots(session_id,revision,payload) VALUES(?,?,?)", (sid, revision, payload))

    def get_session(self, session_id: str) -> dict[str, Any] | None:
        row = self.connection.execute("SELECT payload FROM sessions WHERE id=?", (session_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def list_sessions(self) -> list[dict[str, Any]]:
        return [json.loads(row[0]) for row in self.connection.execute("SELECT payload FROM sessions ORDER BY rowid DESC")]

    def add_artifact(self, table: str, artifact_id: str, session_id: str, payload: dict[str, Any]) -> None:
        if table not in {"summaries", "reviews"}:
            raise ValueError("unsupported artifact table")
        with self.connection:
            self.connection.execute(f"INSERT INTO {table}(id,session_id,payload) VALUES(?,?,?)", (artifact_id, session_id, json.dumps(payload, ensure_ascii=False)))

    def close(self) -> None:
        self.connection.close()


class RevisionConflict(Exception):
    def __init__(self, revision: int):
        self.revision = revision
        super().__init__(f"revision conflict; current revision is {revision}")
