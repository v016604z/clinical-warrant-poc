"""Checkpoint durability and safe manual handoff, with no external model calls."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from clinical_warrant.interfaces.http.app import create_app
from clinical_warrant.modules.interview.application.lifecycle import Lifecycle
from clinical_warrant.modules.interview.application.recovery import (
    apply_checkpoint_updates, build_failure_handoff, make_checkpoint, state_from_context, verified_checkpoint,
)
from clinical_warrant.modules.interview.domain.state import InterviewState
from clinical_warrant.modules.interview.infrastructure.model_agent import ModelInterviewAgent
from clinical_warrant.modules.interview.infrastructure.sqlite_repository import InterviewRepository
from clinical_warrant.shared.domain.interview_contracts import (
    AgentTurnOutput, FactStatus, FactUpdate, Group, Message, RunConfig, SourceRef, UsageRecord, VisibleContext,
)
from test_validation_retry import Adapter, archive, failed_stage, output


def initial_context():
    return VisibleContext("s", {}, (Message("t1", "s", 1, "user", "日期是11/10。", 1, "now"),), {}, {},
                          "2026-12-08T00:00:00+08:00")


def initial_state(ctx):
    return InterviewState(ctx.session_id).apply([FactUpdate("date", None, FactStatus.KNOWN, "11/10",
        (SourceRef("dialogue", ctx.messages[0].turn_id, ctx.messages[0].text),), time_text="11/10", time_precision="day")])


def extract_time(request):
    payload = json.loads(request["input"])
    visible = payload.get("original_input", payload)
    source = next(item for item in reversed(visible["source_catalogue"]) if item["role"] == "user")
    timing = next(item for item in visible["time_catalogue"] if item["source_id"] == source["source_id"])
    first_user = next(item for item in visible["source_catalogue"] if item["role"] == "user")
    event = next(item for item in visible["event_catalogue"] if item["source_id"] == first_user["source_id"])
    return {"fact_updates": [{"field_key": "date", "event_ref": {"event_id": event["event_id"]},
        "status": "known", "value": None, "source_refs": [{"source_id": source["source_id"]}],
        "correction": "更正" in source["quote"], "time_text": {"time_id": timing["time_id"]},
        "time_precision": "day", "reason": None}]}


def api(tmp_path, adapter, *, repo=None, config=None):
    repo = repo or InterviewRepository(str(tmp_path / "recovery.sqlite3"))
    config = config or RunConfig("offline-fixture", max_attempts=3)
    def factory(group, **kwargs):
        return Lifecycle(ModelInterviewAgent(group, adapter=adapter, config=kwargs["config"],
            metadata_provider=lambda: adapter.metadata[-1] if adapter.metadata else None), kwargs["config"])
    return TestClient(create_app(mode="live", repository=repo, config=config, agent_factory=factory),
                      raise_server_exceptions=False), repo


def create(client, request_id="create"):
    response = client.post("/api/v1/sessions", json={"client_request_id": request_id, "expected_revision": 0,
                                                   "anonymous_id": request_id, "self_gender": "unspecified"})
    assert response.status_code == 201
    return response.json()["session_id"]


def send(client, repo, sid, text, request_id):
    return client.post(f"/api/v1/sessions/{sid}/messages", json={"client_request_id": request_id,
        "expected_revision": repo.get_session(sid)["revision"], "text": text})


@pytest.mark.parametrize("field,value", [("session_id", "other"), ("version", "unknown"),
    ("last_user_turn_id", "wrong"), ("last_user_sequence", 999), ("message_count", 0), ("revision", 9)])
def test_checkpoint_identity_rejects_cross_session_version_and_through_turn_tampering(field, value):
    ctx = initial_context()
    checkpoint = make_checkpoint(ctx, initial_state(ctx))
    assert verified_checkpoint(replace(ctx, verified_checkpoint=checkpoint)) == checkpoint
    checkpoint[field] = value
    with pytest.raises(ValueError, match="checkpoint"):
        verified_checkpoint(replace(ctx, verified_checkpoint=checkpoint))


def test_checkpoint_identity_covers_values_and_append_only_dialogue_reconfirmation():
    ctx = initial_context()
    checkpoint = make_checkpoint(ctx, initial_state(ctx))
    tampered = deepcopy(checkpoint)
    tampered["facts"][0]["value"] = "invented"
    with pytest.raises(ValueError):
        verified_checkpoint(replace(ctx, verified_checkpoint=tampered))
    new = Message("t2", "s", 2, "user", "其實更正為10/10。", 2, "later")
    appended = replace(ctx, messages=(*ctx.messages, new), verified_checkpoint=checkpoint)
    assert verified_checkpoint(appended)["checkpoint_id"] == checkpoint["checkpoint_id"]
    pending = state_from_context(appended).facts[0]
    assert pending.current.status is FactStatus.UNRESOLVED and pending.current.value is None
    assert pending.history[-1].value == "11/10"
    assert build_failure_handoff(appended, "technical_failure", AgentTurnOutput(end_reason="technical_failure"))["confirmed_facts"] == []
    assert make_checkpoint(ctx, InterviewState.from_records(ctx.session_id, checkpoint["facts"]), checkpoint)["revision"] == checkpoint["revision"]


def test_only_explicit_validated_updates_reconfirm_pending_fields_and_conflicts_stay_unresolved():
    ctx = initial_context()
    source = SourceRef("dialogue", "t1", ctx.messages[0].text)
    base = initial_state(ctx).apply([FactUpdate("available", None, FactStatus.KNOWN, False, (source,))])
    checkpoint = make_checkpoint(ctx, base)
    ctx = replace(ctx, messages=(*ctx.messages, Message("t2", "s", 2, "user", "日期更正為10/10。", 2, "later")),
                  verified_checkpoint=checkpoint)
    corrected = FactUpdate("date", None, FactStatus.KNOWN, "10/10", (SourceRef("dialogue", "t2", ctx.messages[-1].text),),
                           correction=True, time_text="10/10", time_precision="day")
    result = apply_checkpoint_updates(ctx, state_from_context(ctx), [corrected])
    assert result.facts[0].current.value == "10/10"
    assert result.facts[1].current.status is FactStatus.UNRESOLVED and result.facts[1].current.value is None
    assert result.facts[1].history[-1].value is False
    conflict = apply_checkpoint_updates(ctx, state_from_context(ctx), [replace(corrected, correction=False)])
    assert conflict.facts[0].current.status is FactStatus.UNRESOLVED


@pytest.mark.parametrize("stage", ["generate", "control"])
def test_extraction_is_durable_before_a_later_stage_exhausts_and_is_not_applied_twice(tmp_path, stage):
    outputs = [extract_time, "bad JSON", "bad JSON", "bad JSON"] if stage == "generate" else [
        extract_time, output(), "bad JSON", "bad JSON", "bad JSON"]
    adapter = Adapter(outputs)
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    response = send(client, repo, sid, "日期是11/10。", "message")
    assert response.status_code == 502
    session = repo.get_session(sid)
    checkpoint = session["verified_checkpoint"]
    assert checkpoint["facts"][0]["value"] == session["facts"][0]["value"] == "11/10"
    assert checkpoint["facts"][0]["revision"] == 1 and not checkpoint["facts"][0]["history"]
    handoff = client.get(f"/api/v1/sessions/{sid}").json()["failure_handoff"]
    assert handoff["confirmed_facts"][0]["value"] == "11/10"
    assert handoff["unprocessed_utterances"] == [] and handoff["original_failure"]["stage"] == stage
    assert session["summary"] is None and session["summary_status"] == "failed"
    assert len(adapter.calls) == (4 if stage == "generate" else 5)  # No paid finalize after failure.
    repo.close()


def test_r07_extract_exhaustion_preserves_previous_checkpoint_and_unverified_correction(tmp_path, archive):
    _, record = failed_stage(archive, "DEV-006", Group.B, "extract")
    adapter = Adapter([extract_time, output(), output(), *[record["raw_output"]] * 3])
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    assert send(client, repo, sid, "日期是11/10。", "first").status_code == 200
    before = deepcopy(repo.get_session(sid)["verified_checkpoint"])
    assert send(client, repo, sid, "其實日期更正為10/10。", "correction").status_code == 502
    session = repo.get_session(sid)
    assert session["verified_checkpoint"] == before
    assert session["facts"][0]["status"] == "unresolved" and session["facts"][0]["value"] is None
    assert session["facts"][0]["history"][-1]["value"] == "11/10"
    handoff = session["failure_handoff"]
    assert not handoff["confirmed_facts"] and handoff["pending_reconfirmation"][0]["value"] == "11/10"
    assert handoff["unprocessed_utterances"][-1]["text"] == "其實日期更正為10/10。"
    assert len(adapter.calls) == repo.usage_count(sid) == 6
    repo.close()


def test_r11_finalize_exhaustion_keeps_verified_date_correction_and_replays_after_restart(tmp_path, archive):
    _, record = failed_stage(archive, "DEV-005", Group.B, "finalize")
    adapter = Adapter([extract_time, output(), output(), extract_time, output(), output(), *[record["raw_output"]] * 3])
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    assert send(client, repo, sid, "日期是11/10。", "first").status_code == 200
    assert send(client, repo, sid, "日期更正為10/10。", "correction").status_code == 200
    payload = {"client_request_id": "finish", "expected_revision": repo.get_session(sid)["revision"], "reason": "participant_stop"}
    result = client.post(f"/api/v1/sessions/{sid}/finish", json=payload)
    assert result.status_code == 200
    data = result.json()
    assert data["summary"] is None and data["summary_status"] == "failed"
    assert data["failure_handoff"]["confirmed_facts"][0]["value"] == "10/10"
    assert data["failure_handoff"]["confirmed_facts"][0]["history"][0]["value"] == "11/10"
    assert data["failure_handoff"]["original_failure"]["stage"] == "finalize"
    repo.close()
    restarted_repo = InterviewRepository(str(tmp_path / "recovery.sqlite3"))
    restarted, _ = api(tmp_path, adapter, repo=restarted_repo)
    replay = restarted.post(f"/api/v1/sessions/{sid}/finish", json=payload)
    assert replay.status_code == 200 and replay.json() == data
    assert len(adapter.calls) == restarted_repo.usage_count(sid) == 9
    schema = json.loads(Path("contracts/interview/v1/schema.json").read_text(encoding="utf-8"))
    Draft202012Validator({"$ref": "#/$defs/session", "$defs": schema["$defs"]}).validate(data)
    restarted_repo.close()


def test_r20_status_conflict_does_not_create_a_checkpoint_or_guess_medications(tmp_path, archive):
    _, record = failed_stage(archive, "DEV-007", Group.B, "extract")
    adapter = Adapter([record["raw_output"]] * 3)
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    assert send(client, repo, sid, "目前沒有藥袋或照片可以提供。", "message").status_code == 502
    session = repo.get_session(sid)
    assert not session.get("verified_checkpoint") and not session["facts"]
    handoff = session["failure_handoff"]
    assert handoff["recovery_method"] == "raw_dialogue_only" and handoff["confirmed_facts"] == []
    assert handoff["unprocessed_utterances"][-1]["text"] == "目前沒有藥袋或照片可以提供。"
    assert len(adapter.calls) == 3 and "medication_name" not in json.dumps(handoff)
    repo.close()


def test_stop_arriving_during_extract_keeps_checkpoint_and_prevents_later_model_calls(tmp_path):
    client = None
    sid = None
    def stopped_extract(request):
        stop = client.post(f"/api/v1/sessions/{sid}/finish", json={"client_request_id": "stop",
                            "expected_revision": 0, "reason": "participant_stop"})
        assert stop.status_code == 202
        return extract_time(request)
    adapter = Adapter([stopped_extract])
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    assert send(client, repo, sid, "日期是11/10。", "message").status_code == 200
    session = repo.get_session(sid)
    assert session["status"] == "finished" and session["end_reason"] == "participant_stop"
    assert session["verified_checkpoint"]["facts"][0]["value"] == "11/10"
    assert repo.get_operation("stop")["status"] == "succeeded" and len(adapter.calls) == 1
    repo.close()


def test_budget_after_extract_uses_checkpoint_without_another_model_request(tmp_path):
    adapter = Adapter([extract_time])
    client, repo = api(tmp_path, adapter, config=RunConfig("offline-fixture", max_attempts=3, max_calls=1))
    sid = create(client)
    assert send(client, repo, sid, "日期是11/10。", "message").status_code == 200
    session = repo.get_session(sid)
    assert session["end_reason"] == "budget_exhausted" and len(adapter.calls) == 1
    assert session["failure_handoff"]["confirmed_facts"][0]["value"] == "11/10"
    repo.close()


def test_new_user_request_after_failed_turn_rebuilds_finalized_lifecycle_and_keeps_budget(tmp_path):
    adapter = Adapter(["invalid JSON"] * 3 + [extract_time, output(), output()])
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    assert send(client, repo, sid, "第一次資料暫時無法抽取。", "first").status_code == 502
    failed = repo.get_session(sid)
    assert failed["status"] == "active" and failed["engine_calls"] == 3 and failed["engine_rounds"] == 1
    resumed = send(client, repo, sid, "日期是11/10。", "second")
    assert resumed.status_code == 200
    session = repo.get_session(sid)
    assert session["engine_calls"] == repo.usage_count(sid) == len(adapter.calls) == 6
    assert session["engine_rounds"] == 2
    assert session["facts"][0]["value"] == "11/10"
    assert session["failure_handoff"] is None
    assert session["end_reason"] is None
    repo.close()


def test_explicit_finish_after_failed_turn_reuses_handoff_without_another_model_call(tmp_path):
    adapter = Adapter([extract_time, "bad JSON", "bad JSON", "bad JSON"])
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    assert send(client, repo, sid, "日期是11/10。", "message").status_code == 502
    before = len(adapter.calls)
    finish_payload = {"client_request_id": "finish", "expected_revision": repo.get_session(sid)["revision"],
                      "reason": "participant_stop"}
    result = client.post(f"/api/v1/sessions/{sid}/finish", json=finish_payload)
    assert result.status_code == 200
    data = result.json()
    assert len(adapter.calls) == before == repo.usage_count(sid)
    assert data["summary"] is None and data["summary_status"] == "failed"
    assert data["failure_handoff"]["end_reason"] == "participant_stop"
    assert data["failure_handoff"]["original_failure"]["reason"] == "technical_failure"
    repo.close()
    restarted_repo = InterviewRepository(str(tmp_path / "recovery.sqlite3"))
    restarted, _ = api(tmp_path, adapter, repo=restarted_repo)
    replay = restarted.post(f"/api/v1/sessions/{sid}/finish", json=finish_payload)
    assert replay.status_code == 200 and replay.json() == data
    assert len(adapter.calls) == restarted_repo.usage_count(sid) == before
    restarted_repo.close()


def test_unmanaged_agent_exception_retains_failed_attempt_diagnostics_in_handoff():
    class BrokenAgent:
        def respond(self, _context):
            raise RuntimeError("fixture failure")

        def finalize(self, *_args):
            raise AssertionError("failed respond must not call finalize")

    lifecycle = Lifecycle(BrokenAgent(), RunConfig("offline-fixture", max_attempts=3))
    failed = lifecycle.step(initial_context())
    handoff = lifecycle.finalize(initial_context(), "technical_failure").failure_handoff
    assert failed.end_reason == "technical_failure"
    assert handoff["original_failure"]["stage"] == "respond"
    assert len(handoff["original_failure"]["call_ids"]) == 3
    assert handoff["original_failure"]["call_ids"] == [record.call_id for record in lifecycle.usage_records]
    assert all(record.error == "RuntimeError" for record in lifecycle.usage_records)


def test_failed_unmanaged_respond_only_returns_usage_from_its_own_invocation():
    class FailsOnSecondCall:
        calls = 0

        def respond(self, _context):
            self.calls += 1
            if self.calls == 1:
                return AgentTurnOutput(usage_records=(UsageRecord("prior-call", "respond", 1, "fixture"),))
            raise RuntimeError("fixture failure")

        def finalize(self, *_args):
            raise AssertionError("failed respond must not call finalize")

    lifecycle = Lifecycle(FailsOnSecondCall(), RunConfig("offline-fixture", max_attempts=1))
    lifecycle.step(initial_context())
    failed = lifecycle.step(initial_context())
    assert failed.end_reason == "technical_failure"
    assert all(record.call_id != "prior-call" for record in failed.usage_records)
    handoff = lifecycle.finalize(initial_context(), "technical_failure").failure_handoff
    assert handoff["original_failure"]["call_ids"] == [record.call_id for record in failed.usage_records]


def test_unmanaged_finalize_exception_retains_stage_attempt_ids():
    class BrokenFinalize:
        def respond(self, _context):
            return AgentTurnOutput()

        def finalize(self, *_args):
            raise RuntimeError("fixture finalize failure")

    lifecycle = Lifecycle(BrokenFinalize(), RunConfig("offline-fixture", max_attempts=2))
    lifecycle.step(initial_context())
    output = lifecycle.finalize(initial_context(), "completed")
    assert output.failure_handoff["original_failure"]["stage"] == "finalize"
    assert len(output.failure_handoff["original_failure"]["call_ids"]) == 2
    assert [record.call_id for record in lifecycle.usage_records] == output.failure_handoff["original_failure"]["call_ids"]


def test_unresolved_state_conflict_keeps_candidates_in_history_and_null_current_value(tmp_path):
    adapter = Adapter([extract_time, output(), output(), extract_time, "bad JSON", "bad JSON", "bad JSON"])
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    assert send(client, repo, sid, "日期是11/10。", "first").status_code == 200
    assert send(client, repo, sid, "日期是12/12。", "conflict").status_code == 502
    session = repo.get_session(sid)
    fact = session["facts"][0]
    checkpoint_fact = session["verified_checkpoint"]["facts"][0]
    handoff_fact = session["failure_handoff"]["uncertain_facts"][0]
    assert fact["status"] == checkpoint_fact["status"] == handoff_fact["status"] == "unresolved"
    assert fact["value"] is checkpoint_fact["value"] is handoff_fact["value"] is None
    assert [entry["value"] for entry in handoff_fact["history"][-2:]] == ["11/10", "12/12"]
    repo.close()


def test_legacy_payload_facts_are_not_automatically_promoted_to_a_verified_checkpoint(tmp_path):
    adapter = Adapter(["invalid JSON"] * 3)
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    session = repo.get_session(sid)
    ctx = initial_context()
    session["facts"] = initial_state(ctx).to_records()
    repo.save_session(session, expected_revision=0)
    assert send(client, repo, sid, "新的原句。", "message").status_code == 502
    session = repo.get_session(sid)
    assert not session.get("verified_checkpoint")
    assert session["failure_handoff"]["recovery_method"] == "raw_dialogue_only"
    assert not session["failure_handoff"]["confirmed_facts"]
    repo.close()


def test_sessions_remain_isolated_across_interleaved_rounds_and_cross_session_context_is_rejected(tmp_path):
    adapter = Adapter([extract_time, output(), output()] * 3)
    client, repo = api(tmp_path, adapter)
    a, b = create(client, "create-a"), create(client, "create-b")
    assert send(client, repo, a, "日期是11/10。", "a-first").status_code == 200
    assert send(client, repo, b, "日期是12/12。", "b-first").status_code == 200
    checkpoint_b = deepcopy(repo.get_session(b)["verified_checkpoint"])
    assert send(client, repo, a, "日期更正為10/10。", "a-correction").status_code == 200
    assert repo.get_session(a)["verified_checkpoint"]["facts"][0]["value"] == "10/10"
    assert repo.get_session(b)["verified_checkpoint"] == checkpoint_b
    context_a = replace(initial_context(), session_id=a, verified_checkpoint=checkpoint_b)
    agent = ModelInterviewAgent(Group.B, adapter=adapter, config=RunConfig("offline-fixture"))
    with pytest.raises(ValueError, match="checkpoint"):
        agent.respond(context_a)
    assert len(adapter.calls) == 9
    handoff = build_failure_handoff(context_a, "technical_failure", AgentTurnOutput(end_reason="technical_failure"))
    assert not handoff["confirmed_facts"] and handoff["recovery_method"] == "raw_dialogue_only"
    repo.close()


def test_a_partially_valid_extract_batch_never_creates_or_pollutes_a_checkpoint(tmp_path):
    def invalid_batch(request):
        payload = extract_time(request)
        valid = payload["fact_updates"][0]
        payload["fact_updates"].append({**valid, "field_key": "packaging_available",
            "status": "not_applicable", "value": "目前沒有藥袋或照片"})
        return payload
    adapter = Adapter([invalid_batch] * 3)
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    assert send(client, repo, sid, "日期是11/10。", "message").status_code == 502
    session = repo.get_session(sid)
    assert not session.get("verified_checkpoint") and session["facts"] == []
    assert all(item["record"]["validation_errors"][0]["code"] == "STATUS_VALUE_CONFLICT" for item in repo.list_usage(sid))
    repo.close()


def test_stop_saved_before_checkpoint_atomic_update_is_preserved_and_completed(tmp_path, monkeypatch):
    adapter = Adapter([extract_time])
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    update = repo.update_session
    fired = False
    def interleave(session_id, revision, transform):
        nonlocal fired
        if not fired:
            fired = True
            response = client.post(f"/api/v1/sessions/{sid}/finish", json={"client_request_id": "stop",
                                  "expected_revision": 0, "reason": "participant_stop"})
            assert response.status_code == 202
        return update(session_id, revision, transform)
    monkeypatch.setattr(repo, "update_session", interleave)
    assert send(client, repo, sid, "日期是11/10。", "message").status_code == 200
    session = repo.get_session(sid)
    assert session["status"] == "finished" and session["stop_requested"]
    assert session["verified_checkpoint"]["facts"][0]["value"] == "11/10"
    assert repo.get_operation("stop")["status"] == "succeeded" and len(adapter.calls) == 1
    repo.close()


def test_stop_reads_old_payload_then_checkpoint_commits_before_stop_atomic_write(tmp_path, monkeypatch):
    stop_entered, checkpoint_saved = Event(), Event()
    future = None
    pool = ThreadPoolExecutor(max_workers=1)
    client = None
    sid = None
    def extract_while_stopping(request):
        nonlocal future
        future = pool.submit(client.post, f"/api/v1/sessions/{sid}/finish", json={"client_request_id": "stop",
                             "expected_revision": 0, "reason": "participant_stop"})
        assert stop_entered.wait(5)
        return extract_time(request)
    adapter = Adapter([extract_while_stopping])
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    mark_stop, update = repo.mark_stop, repo.update_session
    def delayed_stop(session_id, request_id):
        stop_entered.set()  # Finish already read its old session clone.
        assert checkpoint_saved.wait(5)
        return mark_stop(session_id, request_id)
    def observed_update(session_id, revision, transform):
        result = update(session_id, revision, transform)
        if result.get("verified_checkpoint"):
            checkpoint_saved.set()
        return result
    monkeypatch.setattr(repo, "mark_stop", delayed_stop)
    monkeypatch.setattr(repo, "update_session", observed_update)
    try:
        assert send(client, repo, sid, "日期是11/10。", "message").status_code == 200
        assert future.result(timeout=5).status_code in {200, 202}
        session = repo.get_session(sid)
        assert session["status"] == "finished" and session["end_reason"] == "participant_stop"
        assert session["verified_checkpoint"]["facts"][0]["value"] == "11/10"
        assert repo.get_operation("stop")["status"] == "succeeded" and len(adapter.calls) == 1
    finally:
        pool.shutdown(wait=True)
        repo.close()


def test_general_stale_clone_save_cannot_clear_a_monotonic_stop(tmp_path):
    repo = InterviewRepository(str(tmp_path / "stop-store.sqlite3"))
    old = {"session_id": "s", "revision": 0, "messages": [], "status": "processing", "stop_requested": False,
           "operation": {"client_request_id": "message", "status": "processing", "attempts": 0}}
    repo.save_session(old)
    repo.mark_stop("s", "stop")
    repo.save_session(deepcopy(old), expected_revision=0)
    current = repo.get_session("s")
    assert current["stop_requested"] and current["status"] == "stop_requested"
    assert current["stop_operation_id"] == current["operation"]["client_request_id"] == "stop"
    repo.close()


def test_stop_between_service_precheck_and_atomic_reservation_accepts_no_call(tmp_path, monkeypatch):
    adapter = Adapter([])
    client, repo = api(tmp_path, adapter)
    sid = create(client)
    reserve = repo.reserve_attempt
    def interleave(session_id, purpose, attempt, model):
        stop = client.post(f"/api/v1/sessions/{sid}/finish", json={"client_request_id": "stop",
                           "expected_revision": 0, "reason": "participant_stop"})
        assert stop.status_code == 202
        return reserve(session_id, purpose, attempt, model)
    monkeypatch.setattr(repo, "reserve_attempt", interleave)
    assert send(client, repo, sid, "日期是11/10。", "message").status_code == 200
    session = repo.get_session(sid)
    assert session["end_reason"] == "participant_stop" and session["status"] == "finished"
    assert session["engine_calls"] == repo.usage_count(sid) == len(adapter.calls) == 0
    assert repo.get_operation("stop")["status"] == "succeeded"
    repo.close()
