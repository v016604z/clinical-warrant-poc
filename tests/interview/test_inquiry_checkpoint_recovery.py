"""Offline regression for inquiry history surviving checkpoint recovery."""
from fastapi.testclient import TestClient

from clinical_warrant.interfaces.http.app import create_app
from clinical_warrant.modules.interview.application.lifecycle import Lifecycle
from clinical_warrant.modules.interview.infrastructure.sqlite_repository import InterviewRepository
from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput, QuestionUnit, RunConfig


QUESTION = "請問這個症狀大約何時開始？"


class OfflineAgent:
    def __init__(self):
        self.calls = 0
        self.checkpoint = None

    def bind_checkpoint(self, callback):
        self.checkpoint = callback

    def respond(self, context):
        self.calls += 1
        if self.calls == 1:
            self.checkpoint(context, ())
            return AgentTurnOutput(patient_message=QUESTION,
                question_units=(QuestionUnit(QUESTION, "date", None),))
        raise RuntimeError("offline simulated extraction failure")

    def finalize(self, _context, end_reason):
        return AgentTurnOutput(end_reason=end_reason)


def app_for(repo, agent):
    config = RunConfig("offline-fixture", max_attempts=3)

    def factory(group, **kwargs):
        return Lifecycle(agent, kwargs["config"])

    return TestClient(create_app(mode="live", repository=repo, config=config, agent_factory=factory),
                      raise_server_exceptions=False)


def create(client):
    response = client.post("/api/v1/sessions", json={"client_request_id": "create", "expected_revision": 0,
        "anonymous_id": "inquiry-recovery", "self_gender": "unspecified"})
    assert response.status_code == 201
    return response.json()["session_id"]


def send(client, repo, sid, text, request_id):
    return client.post(f"/api/v1/sessions/{sid}/messages", json={"client_request_id": request_id,
        "expected_revision": repo.get_session(sid)["revision"], "text": text})


def test_inquiry_history_survives_restart_and_appears_in_failure_handoff(tmp_path):
    db_path = str(tmp_path / "inquiry.sqlite3")
    agent = OfflineAgent()
    repo = InterviewRepository(db_path)
    client = app_for(repo, agent)
    sid = create(client)

    first = send(client, repo, sid, "我最近有這個症狀。", "turn-1")
    assert first.status_code == 200
    stored = repo.get_session(sid)
    assert stored["facts"][0]["status"] == "not_obtained"
    assert stored["facts"][0]["inquiries"][0]["text"] == QUESTION
    repo.close()

    # Re-open the persisted session, then fail the next extraction without paid calls.
    repo = InterviewRepository(db_path)
    client = app_for(repo, agent)
    second = send(client, repo, sid, "我還不確定。", "turn-2")
    assert second.status_code == 502
    handoff = repo.get_session(sid)["failure_handoff"]
    recovered = next(fact for fact in handoff["uncertain_facts"] if fact["field_key"] == "date")
    assert recovered["status"] == "not_obtained"
    assert recovered["inquiries"][0]["text"] == QUESTION
    repo.close()
