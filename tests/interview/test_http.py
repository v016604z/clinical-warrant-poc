from fastapi.testclient import TestClient

from clinical_warrant.interfaces.http.app import create_app
from clinical_warrant.modules.interview.infrastructure.sqlite_repository import InterviewRepository


def test_http_create_message_finish_review_and_export(tmp_path):
    repo = InterviewRepository(str(tmp_path / "demo.sqlite3"))
    client = TestClient(create_app(repository=repo))
    created = client.post("/api/v1/sessions", json={"anonymous_id": "demo", "self_gender": "unspecified"})
    assert created.status_code == 200
    session = created.json(); sid = session["session_id"]
    sent = client.post(f"/api/v1/sessions/{sid}/messages", json={"expected_revision": 0, "text": "engineering test"})
    assert sent.status_code == 200
    session = sent.json()
    ended = client.post(f"/api/v1/sessions/{sid}/finish", json={"expected_revision": session["revision"], "reason": "participant_stop"})
    assert ended.status_code == 200
    data = ended.json()["session"]
    review = client.post(f"/api/v1/sessions/{sid}/reviews", json={"expected_revision": data["revision"], "session_revision": data["revision"], "based_on_summary": None, "text": "human note"})
    assert review.status_code == 200
    assert client.get(f"/api/v1/sessions/{sid}/export").json()["human_reviews"][0]["text"] == "human note"
    assert client.get("/api/v1/health").status_code == 200
    repo.close()
