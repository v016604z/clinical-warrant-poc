import pytest
import hashlib
import sqlite3
from concurrent.futures import ThreadPoolExecutor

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


def test_reserved_model_attempt_survives_restart_and_counts_toward_budget(tmp_path):
    path = tmp_path / "interview.sqlite3"
    repo = InterviewRepository(str(path))
    repo.save_session({"session_id": "s", "revision": 0, "messages": [], "status": "active",
                       "engine_calls": 0})
    repo.reserve_attempt("s", "respond", 1, "test-model")
    repo.close()

    recovered = InterviewRepository(str(path))
    assert recovered.usage_count("s") == 1
    assert recovered.list_usage("s")[0]["status"] == "interrupted"
    session = recovered.get_session("s")
    assert session["engine_calls"] == 1
    recovered.close()


def test_concurrent_review_commit_has_one_winner_and_no_orphan_processing_operation(tmp_path):
    repo = InterviewRepository(str(tmp_path / "review-race.sqlite3"))
    session = {"session_id": "s", "revision": 0, "messages": [], "status": "active", "reviews": []}
    repo.save_session(session)

    def commit(request_id):
        review = {"review_id": request_id, "session_id": "s", "text": request_id}
        updated = {**session, "revision": 1, "reviews": [review],
                   "operation": {"client_request_id": request_id, "status": "succeeded"}}
        repo.save_review_revision(updated, 0, review, request_id, request_id)
        return request_id

    def attempt(request_id):
        try:
            return commit(request_id)
        except RevisionConflict:
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, ("r1", "r2")))
    winner = next(value for value in results if value is not None)
    loser = "r2" if winner == "r1" else "r1"
    assert repo.get_operation(winner)["status"] == "succeeded"
    assert repo.get_operation(loser) is None
    assert repo.get_session("s")["reviews"][0]["review_id"] == winner
    repo.close()
