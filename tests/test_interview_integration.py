"""Cross-line acceptance: HTTP wire contract, recovery and stop during a call."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from threading import Event
import time
from urllib.error import URLError
from urllib.request import Request, urlopen

from fastapi.testclient import TestClient
import jsonschema
import pytest

from clinical_warrant.shared.domain.interview_contracts import (
    AgentTurnOutput, FactStatus, FactUpdate, Group, QuestionUnit, RunConfig, SourceRef,
)

ROOT = Path(__file__).resolve().parents[1]


def check_wire(definition, payload):
    schema = json.loads((ROOT / "contracts/interview/v1/schema.json").read_text(encoding="utf-8"))
    jsonschema.validate(payload, {"$schema": schema["$schema"], "$defs": schema["$defs"],
                                "$ref": f"#/$defs/{definition}"})


def setup_app(tmp_path, agent=None):
    from clinical_warrant.interfaces.http.app import create_app
    from clinical_warrant.modules.interview import Lifecycle
    from clinical_warrant.modules.interview.infrastructure.sqlite_repository import InterviewRepository
    repository = InterviewRepository(str(tmp_path / "interview.sqlite3"))
    factory = None
    if agent is not None:
        factory = lambda group, **kwargs: Lifecycle(agent, kwargs["config"])
    return repository, create_app(repository=repository, agent_factory=factory,
                                  config=RunConfig("fake", max_rounds=4, max_calls=20))


def create(client, request_id="create-1"):
    payload = {"client_request_id": request_id, "expected_revision": 0,
               "anonymous_id": "SAME-LABEL", "self_gender": "未提供"}
    response = client.post("/api/v1/sessions", json=payload)
    assert response.status_code == 201, response.text
    check_wire("session", response.json())
    return response.json(), payload


def test_http_contract_deduplication_isolation_and_original_summary(tmp_path):
    repository, app = setup_app(tmp_path)
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            check_wire("health", client.get("/api/v1/health").json())
            session, create_payload = create(client)
            assert client.post("/api/v1/sessions", json=create_payload).json() == session
            other, _ = create(client, "create-2")
            sid, original_revision = session["session_id"], session["revision"]
            request = {"client_request_id": "message-1", "expected_revision": original_revision,
                       "text": "我想借相機，但不記得借用日期。"}
            sent = client.post(f"/api/v1/sessions/{sid}/messages", json=request)
            assert sent.status_code == 200, sent.text
            check_wire("session", sent.json())
            assert client.post(f"/api/v1/sessions/{sid}/messages", json=request).json() == sent.json()
            conflict = client.post(f"/api/v1/sessions/{sid}/messages", json={**request, "text": "changed"})
            assert conflict.status_code == 409
            check_wire("error", conflict.json())
            assert conflict.json()["error"]["code"] == "request_conflict"
            stale = client.post(f"/api/v1/sessions/{sid}/messages", json={**request, "client_request_id": "stale"})
            assert stale.status_code == 409
            assert stale.json()["error"]["code"] == "revision_conflict"
            assert all(m["role"] != "user" for m in client.get(f"/api/v1/sessions/{other['session_id']}").json()["messages"])
            check_wire("session_list", client.get("/api/v1/sessions").json())
            ended = client.post(f"/api/v1/sessions/{sid}/finish", json={"client_request_id": "finish-1",
                                "expected_revision": sent.json()["revision"], "reason": "participant_stop"})
            assert ended.status_code == 200, ended.text
            session = ended.json()
            check_wire("session", session)
            assert session["summary_status"] == "succeeded"
            after_end = client.post(f"/api/v1/sessions/{sid}/messages", json={"client_request_id": "after-end",
                                    "expected_revision": session["revision"], "text": "another message"})
            assert after_end.status_code == 409
            assert after_end.json()["error"]["code"] == "session_finished"
            original = session["summary"]
            revision = session["revision"]
            repeated_finish = client.post(f"/api/v1/sessions/{sid}/finish", json={"client_request_id": "finish-again",
                                          "expected_revision": revision, "reason": "participant_stop"})
            assert repeated_finish.status_code in {200, 409}
            assert client.get(f"/api/v1/sessions/{sid}").json()["summary"] == original
            review = client.post(f"/api/v1/sessions/{sid}/reviews", json={"client_request_id": "review-1",
                                "expected_revision": revision, "session_revision": revision,
                                "based_on_summary": original["summary_id"], "text": "人工另記：需確認日期。"})
            assert review.status_code == 201, review.text
            check_wire("review", review.json())
            handoff = client.get(f"/api/v1/sessions/{sid}/handoff").json()
            check_wire("handoff", handoff)
            assert handoff["summary"] == original
            assert handoff["reviews"][0]["text"].startswith("人工另記")
            assert client.get(f"/api/v1/sessions/{sid}/export").json() == handoff
            messages = handoff["session"]["messages"]
            assert len({m["turn_id"] for m in messages}) == len(messages)
            turns = {m["turn_id"]: m["text"] for m in messages}
            for claim in original["claims"]:
                for source in claim["source_refs"]:
                    if source["kind"] == "dialogue":
                        assert source["quote"] in turns[source["source_id"]]
            missing = client.get("/api/v1/sessions/not-a-session")
            assert missing.status_code == 404
            check_wire("error", missing.json())
    finally:
        repository.close()


class FailsOnce:
    def __init__(self):
        self.calls = 0

    def respond(self, context):
        self.calls += 1
        message = context.messages[-1]
        fact = FactUpdate("item", "event-1", FactStatus.KNOWN, "相機",
                          (SourceRef("dialogue", message.turn_id, message.text),))
        if self.calls == 1:
            return AgentTurnOutput(end_reason="technical_failure", fact_updates=(fact,), raw_output="private-draft")
        return AgentTurnOutput(patient_message="已記錄借用需求。", fact_updates=(fact,))

    def finalize(self, context, end_reason):
        return AgentTurnOutput(end_reason="technical_failure")


def test_failed_turn_preserves_original_without_partial_facts_and_retry_is_one_message(tmp_path):
    repository, app = setup_app(tmp_path, FailsOnce())
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            session, _ = create(client)
            sid = session["session_id"]
            payload = {"client_request_id": "failure-1", "expected_revision": session["revision"], "text": "我想借相機。"}
            failed = client.post(f"/api/v1/sessions/{sid}/messages", json=payload)
            assert failed.status_code in {502, 504}, failed.text
            check_wire("error", failed.json())
            saved = client.get(f"/api/v1/sessions/{sid}").json()
            assert [m["text"] for m in saved["messages"] if m["role"] == "user"] == [payload["text"]]
            assert not any(f["field_key"] == "item" for f in saved["facts"])
            assert saved["operation"]["status"] == "failed"
            retried = client.post(f"/api/v1/sessions/{sid}/messages", json={**payload, "retry": True})
            assert retried.status_code == 200, retried.text
            check_wire("session", retried.json())
            assert len([m for m in retried.json()["messages"] if m["role"] == "user"]) == 1
            assert "private-draft" not in retried.text
    finally:
        repository.close()


@pytest.mark.parametrize("generation_failure", [False, True])
def test_stop_during_generation_is_persisted_and_suppresses_new_questions(tmp_path, generation_failure):
    started, release = Event(), Event()

    class BlockingAgent:
        def __init__(self):
            self.respond_calls = self.finalize_calls = 0

        def respond(self, context):
            self.respond_calls += 1
            started.set()
            assert release.wait(8), "test did not release blocked generation"
            if generation_failure:
                return AgentTurnOutput(end_reason="technical_failure")
            return AgentTurnOutput(patient_message="請問借用日期？", question_units=(QuestionUnit("請問借用日期？", "date"),))

        def finalize(self, context, end_reason):
            self.finalize_calls += 1
            from clinical_warrant.modules.interview.application.agents import MockInterviewAgent
            return MockInterviewAgent(Group.B).finalize(context, end_reason)

    agent = BlockingAgent()
    repository, app = setup_app(tmp_path, agent)
    try:
        with TestClient(app, raise_server_exceptions=False) as client, ThreadPoolExecutor(max_workers=1) as workers:
            session, _ = create(client)
            sid = session["session_id"]
            payload = {"client_request_id": "blocking", "expected_revision": session["revision"], "text": "我想借器材。"}
            future = workers.submit(client.post, f"/api/v1/sessions/{sid}/messages", json=payload)
            try:
                assert started.wait(8)
                processing = client.get(f"/api/v1/sessions/{sid}").json()
                assert processing["status"] == "processing"
                replay = client.post(f"/api/v1/sessions/{sid}/messages", json=payload)
                assert replay.status_code == 202
                assert len([m for m in replay.json()["messages"] if m["role"] == "user"]) == 1
                busy = client.post(f"/api/v1/sessions/{sid}/messages", json={**payload, "client_request_id": "different-while-busy"})
                assert busy.status_code == 409
                assert busy.json()["error"]["code"] == "operation_in_progress"
                review_while_busy = client.post(f"/api/v1/sessions/{sid}/reviews", json={
                    "client_request_id": "review-while-busy", "expected_revision": processing["revision"],
                    "session_revision": processing["revision"], "based_on_summary": None, "text": "note"})
                assert review_while_busy.status_code == 409
                stop = client.post(f"/api/v1/sessions/{sid}/finish", json={"client_request_id": "stop-1",
                                   "expected_revision": processing["revision"], "reason": "participant_stop"})
                assert stop.status_code == 202, stop.text
                check_wire("session", stop.json())
                assert client.get(f"/api/v1/sessions/{sid}").json()["stop_requested"] is True
            finally:
                release.set()
            assert future.result(timeout=8).status_code in ({200, 502} if generation_failure else {200})
            finished = client.get(f"/api/v1/sessions/{sid}").json()
            check_wire("session", finished)
            assert finished["status"] == "finished"
            assert finished["summary_status"] == "failed" and finished["summary"] is None
            handoff = finished["failure_handoff"]
            assert handoff["kind"] == "partial_handoff" and handoff["needs_human"]
            assert handoff["end_reason"] == "participant_stop"
            assert agent.respond_calls == 1 and agent.finalize_calls == 0
            assert not any(m["text"] == "請問借用日期？" for m in finished["messages"])
    finally:
        release.set()
        repository.close()


def test_actual_http_process_restart_keeps_transcript_and_summary(tmp_path):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    url = f"http://127.0.0.1:{port}/api/v1"
    command = [sys.executable, "-m", "clinical_warrant.interfaces.http", "--mode", "mock",
               "--db", str(tmp_path / "process.sqlite3"), "--port", str(port)]
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"}

    def request(path, payload=None):
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        req = Request(url + path, data=data, headers={"Content-Type": "application/json"})
        with urlopen(req, timeout=4) as response:
            return json.load(response)

    def launch(log):
        proc = subprocess.Popen(command, cwd=ROOT, env=env, stdout=log, stderr=log,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + 12
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise AssertionError(f"HTTP process exited with {proc.returncode}")
            try:
                request("/health")
                return proc
            except (URLError, TimeoutError):
                time.sleep(0.05)
        proc.terminate()
        proc.wait(timeout=5)
        raise AssertionError("HTTP process did not become ready")

    with (tmp_path / "server.log").open("w", encoding="utf-8") as log:
        proc = launch(log)
        try:
            session = request("/sessions", {"client_request_id": "process-create", "expected_revision": 0,
                                           "anonymous_id": "PROCESS", "self_gender": "未提供"})
            sid = session["session_id"]
            sent = request(f"/sessions/{sid}/messages", {"client_request_id": "process-message",
                           "expected_revision": session["revision"], "text": "我想借投影機。"})
            proc.terminate()
            proc.wait(timeout=5)
            proc = launch(log)
            restored = request(f"/sessions/{sid}")
            assert restored["messages"] == sent["messages"]
            ended = request(f"/sessions/{sid}/finish", {"client_request_id": "process-finish",
                            "expected_revision": restored["revision"], "reason": "participant_stop"})
            proc.terminate()
            proc.wait(timeout=5)
            proc = launch(log)
            assert request(f"/sessions/{sid}/handoff")["summary"] == ended["summary"]
        finally:
            if proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=5)


def test_live_cli_rejects_implicit_settings_before_credentials_or_requests(tmp_path):
    config = tmp_path / "incomplete.json"
    config.write_text(json.dumps({"run_config": {"model": "not-called"}}), encoding="utf-8")
    result = subprocess.run([sys.executable, "-m", "clinical_warrant.interfaces.http", "--mode", "live",
                             "--config", str(config), "--db", str(tmp_path / "not-created.sqlite3")],
                            cwd=ROOT, capture_output=True, timeout=8,
                            env={**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": str(ROOT / "src")})
    assert result.returncode == 2
    assert b"explicit run_config" in result.stderr
    assert not (tmp_path / "not-created.sqlite3").exists()
