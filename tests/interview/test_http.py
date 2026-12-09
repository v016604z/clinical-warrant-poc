from fastapi.testclient import TestClient

from clinical_warrant.interfaces.http.app import create_app
from clinical_warrant.modules.interview.infrastructure.sqlite_repository import InterviewRepository
from clinical_warrant.modules.interview.application.lifecycle import Lifecycle
from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput, FactStatus, FactUpdate, Group, RunConfig, SourceRef
import json
from jsonschema import Draft202012Validator
from pathlib import Path


def test_http_create_message_finish_review_and_export(tmp_path):
    repo = InterviewRepository(str(tmp_path / "demo.sqlite3"))
    app = create_app(repository=repo)
    client = TestClient(app)
    created = client.post("/api/v1/sessions", json={"client_request_id": "create-1", "expected_revision": 0, "anonymous_id": "demo", "self_gender": "unspecified"})
    assert created.status_code == 201
    session = created.json(); sid = session["session_id"]
    sent = client.post(f"/api/v1/sessions/{sid}/messages", json={"client_request_id": "msg-1", "expected_revision": 0, "text": "engineering test"})
    assert sent.status_code == 200
    session = sent.json()
    ended = client.post(f"/api/v1/sessions/{sid}/finish", json={"client_request_id": "end-1", "expected_revision": session["revision"], "reason": "participant_stop"})
    assert ended.status_code == 200
    data = ended.json()
    review = client.post(f"/api/v1/sessions/{sid}/reviews", json={"client_request_id": "review-1", "expected_revision": data["revision"], "session_revision": data["revision"], "based_on_summary": None, "text": "human note"})
    assert review.status_code == 201
    assert client.get(f"/api/v1/sessions/{sid}/export").json()["reviews"][0]["text"] == "human note"
    recovered = client.get(f"/api/v1/sessions/{sid}").json()
    assert recovered["operation"]["client_request_id"] == "review-1"
    schema = json.loads(Path("contracts/interview/v1/schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator({"$ref": "#/$defs/session", "$defs": schema["$defs"]})
    assert not list(validator.iter_errors(recovered))
    replay = client.post(f"/api/v1/sessions/{sid}/messages", json={"client_request_id": "msg-1", "expected_revision": 0, "text": "engineering test"})
    assert replay.status_code == 200 and replay.json()["revision"] == session["revision"]
    created2 = client.post("/api/v1/sessions", json={"client_request_id": "create-2", "expected_revision": 0, "anonymous_id": "demo-2", "self_gender": "unspecified"})
    sid2 = created2.json()["session_id"]
    conflict_client = TestClient(app, raise_server_exceptions=False)
    stale = conflict_client.post(f"/api/v1/sessions/{sid2}/messages", json={"client_request_id": "stale-1", "expected_revision": 8, "text": "should not persist"})
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "revision_conflict"
    assert repo.get_operation("stale-1") is None
    assert client.get("/api/v1/health").status_code == 200
    repo.close()


def test_review_is_rejected_while_session_is_processing(tmp_path):
    repo = InterviewRepository(str(tmp_path / "processing-review.sqlite3"))
    client = TestClient(create_app(repository=repo), raise_server_exceptions=False)
    created = client.post("/api/v1/sessions", json={"client_request_id": "create", "expected_revision": 0,
        "anonymous_id": "anon", "self_gender": "unspecified"}).json()
    session = repo.get_session(created["session_id"])
    session["status"] = "processing"
    repo.save_session(session, expected_revision=0)
    response = client.post(f"/api/v1/sessions/{created['session_id']}/reviews", json={
        "client_request_id": "review", "expected_revision": 0, "session_revision": 0,
        "based_on_summary": None, "text": "review"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "operation_in_progress"
    assert repo.get_operation("review") is None
    repo.close()


def test_api_budget_exhaustion_finalizes_once_without_committing_candidate_facts(tmp_path):
    class Agent:
        def respond(self, _context):
            return AgentTurnOutput(end_reason="budget_exhausted", fact_updates=(
                FactUpdate("candidate", None, FactStatus.KNOWN, "not committed",
                           source_refs=(SourceRef("dialogue", "turn-user", "original"),)),))
        def finalize(self, _context, reason): return AgentTurnOutput(end_reason="budget_exhausted")

    repo = InterviewRepository(str(tmp_path / "budget.sqlite3"))
    def factory(_group, *, mode, config, knowledge_bundle):
        return Lifecycle(Agent(), RunConfig("fake", max_calls=1))
    client = TestClient(create_app(repository=repo, agent_factory=factory))
    created = client.post("/api/v1/sessions", json={"client_request_id": "create", "expected_revision": 0,
        "anonymous_id": "anon", "self_gender": "unspecified"})
    sid = created.json()["session_id"]
    response = client.post(f"/api/v1/sessions/{sid}/messages", json={"client_request_id": "msg",
        "expected_revision": 0, "text": "original"})
    assert response.status_code == 200
    session = response.json()
    assert session["status"] == "finished"
    assert session["end_reason"] == "budget_exhausted"
    assert session["summary_status"] == "failed" and session["summary"] is None
    assert session["facts"] == []
    assert [m["text"] for m in session["messages"] if m["role"] == "user"] == ["original"]
    repo.close()
