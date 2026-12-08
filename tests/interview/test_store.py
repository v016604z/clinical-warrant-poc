import pytest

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
