"""Independent SQLite persistence for interview sessions and immutable artifacts."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from threading import RLock
from functools import wraps
from typing import Any


def _serialized(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapped


class InterviewRepository:
    def __init__(self, path: str = "runtime-data/interview-demo.sqlite3"):
        if Path(path).name.lower() == "context-intake.sqlite3":
            raise RuntimeError("legacy context-intake database is never an interview database")
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = RLock()
        self.connection = sqlite3.connect(path, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys=ON")
        version = self.connection.execute("PRAGMA user_version").fetchone()[0]
        application_id = self.connection.execute("PRAGMA application_id").fetchone()[0]
        tables = {row[0] for row in self.connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        marker = 0x49575631
        required_tables = {"sessions", "operations", "messages", "snapshots", "summaries", "reviews", "usage"}
        if tables and (version != 1 or application_id != marker or not required_tables.issubset(tables)):
            self.connection.close()
            raise RuntimeError("database is not a marked interview store; refusing to modify it")
        if not tables and (version != 0 or application_id != 0):
            self.connection.close()
            raise RuntimeError("unsupported or legacy database; interview store will not migrate it")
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
        self.connection.execute("PRAGMA user_version=1")
        self.connection.execute(f"PRAGMA application_id={marker}")
        self.connection.execute("UPDATE operations SET status='interrupted' WHERE status='processing'")
        for row in self.connection.execute("SELECT session_id, request_id FROM operations WHERE status='interrupted'"):
            session = self.connection.execute("SELECT payload FROM sessions WHERE id=?", (row[0],)).fetchone()
            if session:
                payload = json.loads(session[0])
                operation = payload.get("operation") or {}
                if payload.get("stop_operation_id") == row[1] or operation.get("client_request_id") == row[1]:
                    payload["operation"] = {"client_request_id": row[1], "status": "interrupted", "attempts": operation.get("attempts", 0),
                                             "error": "process_interrupted"}
                if payload.get("stop_operation_id"):
                    payload["stop_requested"] = True
                    payload["status"] = "stop_requested"
                elif payload.get("status") == "processing":
                    payload["status"] = "active"
                self.connection.execute("UPDATE sessions SET payload=? WHERE id=?", (json.dumps(payload, ensure_ascii=False), row[0]))
        for row in self.connection.execute("SELECT id,payload FROM usage"):
            payload = json.loads(row[1])
            if payload.get("status") == "pending":
                payload["status"] = "interrupted"
                self.connection.execute("UPDATE usage SET payload=? WHERE id=?", (json.dumps(payload, ensure_ascii=False), row[0]))
        self.connection.commit()

    @_serialized
    def save_session(self, session: dict[str, Any], expected_revision: int | None = None) -> None:
        sid, revision = session["session_id"], session["revision"]
        with self.connection:
            if not self.connection.in_transaction:
                self.connection.execute("BEGIN IMMEDIATE")
            existing = self.connection.execute("SELECT revision,payload FROM sessions WHERE id=?", (sid,)).fetchone()
            if existing is not None:
                current = json.loads(existing["payload"])
                self._preserve_stop(session, current)
                stored_checkpoint = current.get("verified_checkpoint")
                incoming_checkpoint = session.get("verified_checkpoint")
                if stored_checkpoint and (incoming_checkpoint is None or
                        incoming_checkpoint.get("revision", 0) < stored_checkpoint.get("revision", 0)):
                    session["verified_checkpoint"] = stored_checkpoint
                    session["facts"] = current.get("facts", [])
            payload = json.dumps(session, ensure_ascii=False)
            if existing is None:
                self.connection.execute("INSERT INTO sessions VALUES(?,?,?)", (sid, revision, payload))
            else:
                if expected_revision is not None and existing["revision"] != expected_revision:
                    raise RevisionConflict(existing["revision"])
                self.connection.execute("UPDATE sessions SET revision=?,payload=? WHERE id=?", (revision, payload, sid))
            for message in session.get("messages", []):
                self.connection.execute("INSERT OR IGNORE INTO messages VALUES(?,?,?)", (message["turn_id"], sid, json.dumps(message, ensure_ascii=False)))
            self.connection.execute("INSERT INTO snapshots(session_id,revision,payload) VALUES(?,?,?)", (sid, revision, payload))

    @staticmethod
    def _preserve_stop(candidate, current):
        if current.get("stop_requested"):
            candidate["stop_requested"] = True
            candidate["stop_operation_id"] = current.get("stop_operation_id") or candidate.get("stop_operation_id")
            if candidate.get("status") != "finished":
                candidate["status"] = "stop_requested"
                if current.get("operation", {}).get("client_request_id") == current.get("stop_operation_id"):
                    candidate["operation"] = current["operation"]

    @_serialized
    def update_session(self, session_id: str, expected_revision: int | None, transform) -> dict[str, Any]:
        """Atomically transform the latest payload, without changing its public revision."""
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            row = self.connection.execute("SELECT revision,payload FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row is None:
                raise KeyError(session_id)
            if expected_revision is not None and row["revision"] != expected_revision:
                raise RevisionConflict(row["revision"])
            current = json.loads(row["payload"])
            candidate = transform(json.loads(row["payload"]))
            if candidate["session_id"] != session_id or candidate["revision"] != row["revision"]:
                raise ValueError("atomic session update must preserve identity and public revision")
            self._preserve_stop(candidate, current)
            if candidate != current:
                payload = json.dumps(candidate, ensure_ascii=False)
                self.connection.execute("UPDATE sessions SET payload=? WHERE id=?", (payload, session_id))
                self.connection.execute("INSERT INTO snapshots(session_id,revision,payload) VALUES(?,?,?)",
                                        (session_id, row["revision"], payload))
            self.connection.commit()
            return candidate
        except Exception:
            self.connection.rollback()
            raise

    def mark_stop(self, session_id: str, request_id: str):
        was_processing = False
        def transform(current):
            nonlocal was_processing
            was_processing = current.get("status") in {"processing", "stop_requested"}
            if current.get("status") != "finished":
                current.update(stop_requested=True, status="stop_requested", stop_operation_id=request_id,
                    operation={"client_request_id": request_id, "status": "processing", "attempts": 0})
            return current
        return self.update_session(session_id, None, transform), was_processing

    @_serialized
    def create_session(self, session: dict[str, Any], request_id: str, digest: str) -> None:
        sid = session["session_id"]
        payload = json.dumps(session, ensure_ascii=False)
        with self.connection:
            self.connection.execute("INSERT INTO sessions(id,revision,payload) VALUES(?,?,?)", (sid, 0, payload))
            for message in session.get("messages", []):
                self.connection.execute("INSERT INTO messages(id,session_id,payload) VALUES(?,?,?)",
                                        (message["turn_id"], sid, json.dumps(message, ensure_ascii=False)))
            self.connection.execute("INSERT INTO snapshots(session_id,revision,payload) VALUES(?,?,?)", (sid, 0, payload))
            self.connection.execute("INSERT INTO operations(request_id,session_id,digest,status,payload) VALUES(?,?,?,?,?)",
                                    (request_id, sid, digest, "succeeded", payload))

    @_serialized
    def begin_operation_with_session(self, session: dict[str, Any], request_id: str, digest: str,
                                     expected_revision: int, *, retry: bool = False) -> None:
        sid, revision = session["session_id"], session["revision"]
        payload = json.dumps(session, ensure_ascii=False)
        with self.connection:
            row = self.connection.execute("SELECT revision FROM sessions WHERE id=?", (sid,)).fetchone()
            if row is None or row["revision"] != expected_revision:
                raise RevisionConflict(row["revision"] if row else -1)
            old = self.connection.execute("SELECT digest,status FROM operations WHERE request_id=?", (request_id,)).fetchone()
            if old:
                if old["digest"] != digest:
                    raise RequestConflict("client_request_id was reused with different content")
                if not retry or old["status"] not in {"failed", "interrupted"}:
                    raise OperationInProgress(old["status"])
                self.connection.execute("UPDATE operations SET status='processing',payload=NULL WHERE request_id=?", (request_id,))
            else:
                self.connection.execute("INSERT INTO operations(request_id,session_id,digest,status,payload) VALUES(?,?,?,?,NULL)",
                                        (request_id, sid, digest, "processing"))
            self.connection.execute("UPDATE sessions SET payload=? WHERE id=?", (payload, sid))
            for message in session.get("messages", []):
                self.connection.execute("INSERT OR IGNORE INTO messages(id,session_id,payload) VALUES(?,?,?)",
                                        (message["turn_id"], sid, json.dumps(message, ensure_ascii=False)))
            self.connection.execute("INSERT INTO snapshots(session_id,revision,payload) VALUES(?,?,?)", (sid, revision, payload))

    @_serialized
    def get_session(self, session_id: str) -> dict[str, Any] | None:
        row = self.connection.execute("SELECT payload FROM sessions WHERE id=?", (session_id,)).fetchone()
        return json.loads(row[0]) if row else None

    @_serialized
    def list_sessions(self) -> list[dict[str, Any]]:
        return [json.loads(row[0]) for row in self.connection.execute("SELECT payload FROM sessions ORDER BY rowid DESC")]

    @_serialized
    def get_operation(self, request_id: str):
        row = self.connection.execute("SELECT digest,status,payload FROM operations WHERE request_id=?", (request_id,)).fetchone()
        return dict(row) if row else None

    @_serialized
    def save_operation(self, request_id: str, session_id: str, digest: str, status: str, payload: dict[str, Any] | None = None):
        with self.connection:
            self.connection.execute("INSERT INTO operations(request_id,session_id,digest,status,payload) VALUES(?,?,?,?,?) "
                                     "ON CONFLICT(request_id) DO UPDATE SET status=excluded.status,payload=excluded.payload",
                                     (request_id, session_id, digest, status, json.dumps(payload, ensure_ascii=False) if payload else None))

    @_serialized
    def save_review_revision(self, session: dict[str, Any], expected_revision: int, review: dict[str, Any],
                             request_id: str, digest: str) -> None:
        with self.connection:
            operation = self.connection.execute("SELECT session_id,digest,status FROM operations WHERE request_id=?",
                                                (request_id,)).fetchone()
            if operation and (operation["session_id"] != session["session_id"] or operation["digest"] != digest):
                raise RequestConflict("review request id was reused")
            if operation and operation["status"] not in {"processing", "failed", "interrupted"}:
                raise OperationInProgress(operation["status"])
            row = self.connection.execute("SELECT revision FROM sessions WHERE id=?", (session["session_id"],)).fetchone()
            if row is None or row["revision"] != expected_revision:
                raise RevisionConflict(row["revision"] if row else -1)
            self.connection.execute("INSERT INTO reviews(id,session_id,payload) VALUES(?,?,?)",
                                    (review["review_id"], session["session_id"], json.dumps(review, ensure_ascii=False)))
            self.connection.execute("UPDATE sessions SET revision=?,payload=? WHERE id=?",
                                    (session["revision"], json.dumps(session, ensure_ascii=False), session["session_id"]))
            self.connection.execute("INSERT INTO snapshots(session_id,revision,payload) VALUES(?,?,?)",
                                    (session["session_id"], session["revision"], json.dumps(session, ensure_ascii=False)))
            changed = self.connection.execute("UPDATE operations SET status='succeeded',payload=? WHERE request_id=? AND session_id=? AND digest=?",
                (json.dumps(review, ensure_ascii=False), request_id, session["session_id"], digest)).rowcount
            if changed == 0:
                self.connection.execute("INSERT INTO operations(request_id,session_id,digest,status,payload) VALUES(?,?,?,?,?)",
                    (request_id, session["session_id"], digest, "succeeded", json.dumps(review, ensure_ascii=False)))

    @_serialized
    def save_usage(self, session_id: str, records: list[dict[str, Any]]) -> None:
        with self.connection:
            self.connection.executemany("INSERT INTO usage(session_id,payload) VALUES(?,?)",
                                        [(session_id, json.dumps(record, ensure_ascii=False)) for record in records])

    @_serialized
    def usage_count(self, session_id: str) -> int:
        return self.connection.execute("SELECT COUNT(*) FROM usage WHERE session_id=?", (session_id,)).fetchone()[0]

    @_serialized
    def update_engine_calls(self, session_id: str, calls: int) -> None:
        with self.connection:
            row = self.connection.execute("SELECT payload FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row:
                payload = json.loads(row[0]); payload["engine_calls"] = calls
                self.connection.execute("UPDATE sessions SET payload=? WHERE id=?",
                                        (json.dumps(payload, ensure_ascii=False), session_id))

    @_serialized
    def reserve_attempt(self, session_id: str, purpose: str, attempt: int, model: str) -> int | None:
        with self.connection:
            if not self.connection.in_transaction:
                self.connection.execute("BEGIN IMMEDIATE")
            row = self.connection.execute("SELECT payload FROM sessions WHERE id=?", (session_id,)).fetchone()
            if row is None:
                raise KeyError(session_id)
            session = json.loads(row[0])
            if session.get("stop_requested"):
                return None  # Stop and reservation share this atomic acceptance point.
            session["engine_calls"] = session.get("engine_calls", 0) + 1
            self.connection.execute("UPDATE sessions SET payload=? WHERE id=?",
                                    (json.dumps(session, ensure_ascii=False), session_id))
            cursor = self.connection.execute("INSERT INTO usage(session_id,payload) VALUES(?,?)",
                (session_id, json.dumps({"status": "pending", "purpose": purpose,
                                         "attempt": attempt, "model": model}, ensure_ascii=False)))
            return int(cursor.lastrowid)

    @_serialized
    def complete_attempt(self, usage_id: int, record: dict[str, Any]) -> None:
        with self.connection:
            row = self.connection.execute("SELECT payload FROM usage WHERE id=?", (usage_id,)).fetchone()
            if row is None:
                raise KeyError(usage_id)
            previous = json.loads(row[0])
            previous.update({"status": "completed", "record": record})
            self.connection.execute("UPDATE usage SET payload=? WHERE id=?",
                                    (json.dumps(previous, ensure_ascii=False), usage_id))

    @_serialized
    def list_usage(self, session_id: str) -> list[dict[str, Any]]:
        return [json.loads(row[0]) for row in self.connection.execute(
            "SELECT payload FROM usage WHERE session_id=? ORDER BY id", (session_id,))]

    @_serialized
    def add_artifact(self, table: str, artifact_id: str, session_id: str, payload: dict[str, Any]) -> None:
        if table not in {"summaries", "reviews"}:
            raise ValueError("unsupported artifact table")
        with self.connection:
            self.connection.execute(f"INSERT INTO {table}(id,session_id,payload) VALUES(?,?,?)", (artifact_id, session_id, json.dumps(payload, ensure_ascii=False)))

    @_serialized
    def close(self) -> None:
        self.connection.close()


class RevisionConflict(Exception):
    def __init__(self, revision: int):
        self.revision = revision
        super().__init__(f"revision conflict; current revision is {revision}")


class RequestConflict(Exception):
    pass


class OperationInProgress(Exception):
    pass
