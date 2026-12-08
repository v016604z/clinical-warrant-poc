import pytest
import hashlib
import sqlite3

from clinical_warrant.modules.interview.infrastructure.sqlite_repository import InterviewRepository, RevisionConflict


def test_independent_store_revision_recovery_and_artifact_separation(tmp_path):
    path = tmp_path / "interview.sqlite3"
    repo = InterviewRepository(str(path))
    session = {"session_id": "s", "revision": 0, "messages": [], "status": "active"}
    repo.save_session(session)
    repo.save_session({**session, "revision": 1, "status": "finished"}, expected_revision=0)
    with pytest.raises(RevisionConflict):
        repo.save_session({**session, "revision": 2}, expected_revision=0)
    repo.add_artifact("reviews", "r1", "s", {"based_on_summary": None, "text": "review"})
    assert repo.get_session("s")["status"] == "finished"
    repo.close()
    recovered = InterviewRepository(str(path))
    assert recovered.get_session("s")["revision"] == 1
    recovered.close()


def test_rejects_unmarked_existing_database_without_modifying_bytes(tmp_path):
    path = tmp_path / "context-intake.sqlite3"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE legacy(value TEXT)")
    conn.commit(); conn.close()
    original = hashlib.sha256(path.read_bytes()).digest()
    with pytest.raises(RuntimeError, match="never an interview"):
        InterviewRepository(str(path))
    assert hashlib.sha256(path.read_bytes()).digest() == original

    other = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(other); conn.execute("CREATE TABLE legacy(value TEXT)"); conn.commit(); conn.close()
    original = hashlib.sha256(other.read_bytes()).digest()
    with pytest.raises(RuntimeError, match="not a marked interview store"):
        InterviewRepository(str(other))
    assert hashlib.sha256(other.read_bytes()).digest() == original


def test_restart_marks_processing_operation_interrupted_in_session(tmp_path):
    path = tmp_path / "interview.sqlite3"
    repo = InterviewRepository(str(path))
    session = {"session_id": "s", "revision": 0, "messages": [], "status": "active",
               "operation": {"client_request_id": "req", "status": "processing", "attempts": 1}}
    repo.save_session(session)
    repo.save_operation("req", "s", "digest", "processing")
    repo.close()
    recovered = InterviewRepository(str(path))
    assert recovered.get_operation("req")["status"] == "interrupted"
    assert recovered.get_session("s")["operation"]["status"] == "interrupted"
    recovered.close()


def test_store_creates_parent_directory(tmp_path):
    repo = InterviewRepository(str(tmp_path / "nested" / "new" / "demo.sqlite3"))
    assert (tmp_path / "nested" / "new" / "demo.sqlite3").exists()
    repo.close()
