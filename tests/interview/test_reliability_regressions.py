"""Small, parser-level regressions tied to the archived reliability failures."""
from __future__ import annotations

import json

import pytest
from jsonschema import Draft202012Validator, ValidationError

from clinical_warrant.modules.interview.infrastructure.model_agent import ModelInterviewAgent
from clinical_warrant.shared.domain.interview_contracts import Group, Message, RunConfig, VisibleContext


R07_SESSION = "a423bb8d-3119-4e2d-a385-f2fd17f70e7b"  # DEV-006 / B / distributed
R11_SESSION = "08fd50b9-0642-4f85-ac9a-829a64fc5d1a"  # DEV-005 / B / distributed
R20_SESSION = "a5a144b2-4f2b-4aff-8661-9084cdf8726f"  # DEV-007 / B / distributed


def _archived_failed_stage(run_bytes: bytes, session_id: str, purpose: str):
    run = json.loads(run_bytes)
    task = next(item for item in run["schedule"] if item["session_id"] == session_id)
    record = next(item for item in task["usage_records"]
                  if item["purpose"] == purpose and item.get("parse_error"))
    return task, record, json.loads(record["raw_output"])


def _context(task) -> VisibleContext:
    session_id = task["session_id"]
    # The runner archives an empty assistant placeholder for a failed step;
    # it was never visible to the model and must not enter the fixture snapshot.
    messages = tuple(Message(
        turn_id=item["turn_id"], session_id=item["session_id"], sequence=item["sequence"],
        role=item["role"], text=item["text"], round_index=item["round_index"],
        created_at=item["created_at"], status=item.get("status", "completed"),
    ) for item in task["messages"] if item["text"])
    metadata = task.get("initial_metadata", {})
    return VisibleContext(session_id, metadata, messages, {}, {}, "2026-12-08T00:00:00+08:00")


def _agent() -> ModelInterviewAgent:
    class NoCallAdapter:
        def create_structured_response(self, **_kwargs):
            raise AssertionError("these regressions exercise local validation only")

    return ModelInterviewAgent(Group.B, adapter=NoCallAdapter(), config=RunConfig(model="fixture"))


def _source_index_values(value):
    result = []
    if isinstance(value, dict):
        if "source_index" in value:
            result.append(value["source_index"])
        for child in value.values():
            result.extend(_source_index_values(child))
    elif isinstance(value, list):
        for child in value:
            result.extend(_source_index_values(child))
    return result


def test_archived_r07_extract_index_failure_is_located_and_old_transport_is_rejected(fixed_script_24_run_bytes):
    task, record, raw = _archived_failed_stage(fixed_script_24_run_bytes, R07_SESSION, "extract")
    assert task["case_id"] == "DEV-006"
    assert record["parse_error"] == "invalid source catalogue index"
    assert max(_source_index_values(raw)) == 15  # The archived failing row cites index 15.
    context = _context(task)
    assert max(message.sequence for message in context.messages) == 3  # Before failed round-2 extract.

    with pytest.raises(ValueError, match="legacy|typed|source"):
        _agent()._extract_state(raw, context)


def test_archived_r11_finalize_index_failure_is_located_and_old_transport_is_rejected(fixed_script_24_run_bytes):
    task, record, raw = _archived_failed_stage(fixed_script_24_run_bytes, R11_SESSION, "finalize")
    assert task["case_id"] == "DEV-005"
    assert record["parse_error"] == "invalid source catalogue index"
    assert max(_source_index_values(raw)) == 43  # The archived failing row cites index 43.
    context = _context(task)

    with pytest.raises(ValueError, match="legacy|typed|source"):
        _agent()._summary_claims(raw, context)


def test_typed_extract_references_restore_from_one_snapshot_and_reject_cross_catalogue_ids(fixed_script_24_run_bytes):
    task, _, _ = _archived_failed_stage(fixed_script_24_run_bytes, R07_SESSION, "extract")
    context = _context(task)
    agent = _agent()
    snapshot = agent._catalogue_snapshot(context)
    source = next(item for item in snapshot["sources"]
                  if item["kind"] == "dialogue" and "我想來篩檢" in item["quote"])
    event = next(item for item in snapshot["events"] if item["source_id"] == source["source_id"]
                 and "我想來篩檢" in item["quote"])

    repaired = {"fact_updates": [{
        "field_key": "screening_motivation", "event_ref": {"event_id": event["event_id"]},
        "status": "known", "value": "想來篩檢", "source_refs": [{"source_id": source["source_id"]}],
        "correction": False, "time_text": None, "time_precision": None, "reason": None,
    }]}
    updates, state = agent._extract_state(repaired, context, snapshot)
    assert updates[0].source_refs[0].source_id == snapshot["source_by_id"][source["source_id"]]["origin_source_id"]
    assert updates[0].event_id is not None
    assert state.facts[0].current.value == "想來篩檢"

    for wrong_id in (event["event_id"],):
        invalid = {"fact_updates": [{**repaired["fact_updates"][0],
                                     "source_refs": [{"source_id": wrong_id}]}]}
        with pytest.raises(ValueError, match="source|id"):
            agent._extract_state(invalid, context, snapshot)


def test_typed_time_roundtrip_is_tied_to_dialogue_and_cannot_be_used_as_source_id(fixed_script_24_run_bytes):
    task, _, _ = _archived_failed_stage(fixed_script_24_run_bytes, R11_SESSION, "finalize")
    context = _context(task)
    agent = _agent()
    snapshot = agent._catalogue_snapshot(context)
    timing = next(item for item in snapshot["times"] if item["text"] == "8月")
    source = snapshot["source_by_id"][timing["source_id"]]
    event = next(item for item in snapshot["events"] if item["source_id"] == timing["source_id"])

    valid = {"fact_updates": [{
        "field_key": "screening_date", "event_ref": {"event_id": event["event_id"]},
        "status": "known", "value": None, "source_refs": [{"source_id": timing["source_id"]}],
        "correction": False, "time_text": {"time_id": timing["time_id"]},
        "time_precision": "month", "reason": None,
    }]}
    updates, _ = agent._extract_state(valid, context, snapshot)
    assert updates[0].value == "8月"
    assert updates[0].source_refs[0].source_id == source["origin_source_id"]

    for wrong_id in (event["event_id"], timing["time_id"]):
        invalid = {"fact_updates": [{**valid["fact_updates"][0],
                                     "source_refs": [{"source_id": wrong_id}]}]}
        with pytest.raises(ValueError, match="source|id"):
            agent._extract_state(invalid, context, snapshot)


def test_typed_r11_summary_repair_restores_exact_dialogue_source(fixed_script_24_run_bytes):
    task, _, _ = _archived_failed_stage(fixed_script_24_run_bytes, R11_SESSION, "finalize")
    context = _context(task)
    agent = _agent()
    snapshot = agent._catalogue_snapshot(context)
    source = next(item for item in snapshot["sources"]
                  if item["kind"] == "dialogue" and "10月10日" in item["quote"])
    sections = {key: [] for key in (
        "basic_data", "main_needs", "known_facts", "education", "information_status", "handoff", "end_reason",
    )}
    sections["known_facts"] = [{
        "claim_id": "date-correction", "text": "日期更正為10月10日。",
        "source_refs": [{"source_id": source["source_id"]}],
    }]
    restored = agent._summary_claims({"summary_claims": sections}, context, snapshot)
    claim = next(item for item in restored if item.claim_id == "date-correction")
    assert claim.source_refs[0].source_id == snapshot["source_by_id"][source["source_id"]]["origin_source_id"]
    assert claim.source_refs[0].quote == source["quote"]


def test_archived_r20_status_value_conflict_remains_invalid_after_transport_translation(fixed_script_24_run_bytes):
    task, record, raw = _archived_failed_stage(fixed_script_24_run_bytes, R20_SESSION, "extract")
    assert task["case_id"] == "DEV-007"
    assert record["parse_error"] == "non-known facts must not contain a value"
    row = next(item for item in raw["fact_updates"]
               if item["field_key"] == "medication_packaging_available")
    assert row["status"] == "not_applicable"
    assert row["value"] == "目前沒有藥袋或照片可以提供"
    assert row["source_refs"] == [{"source_index": 9}]
    assert row["event_ref"] == {"event_index": 39}
    ctx = _context(task)
    assert ctx.messages[-1].sequence == 9
    assert ctx.messages[-1].text == "目前沒有藥袋或照片可以提供。"
    agent = _agent()
    snapshot = agent._catalogue_snapshot(ctx)
    # Explicitly translate the archival wire indices in the test only. Preserve
    # the original status/value so the original failure is independently visible.
    source = snapshot["sources"][9]
    event = snapshot["events"][39]
    assert source["quote"] == ctx.messages[-1].text
    assert event["source_id"] == source["source_id"]
    translated = {**row, "source_refs": [{"source_id": source["source_id"]}],
                  "event_ref": {"event_id": event["event_id"]}}
    payload = {"fact_updates": [translated]}
    with pytest.raises(ValidationError):
        Draft202012Validator(agent._fact_schema(ctx, snapshot=snapshot)).validate(payload)
    with pytest.raises(ValueError, match="non-known facts must not contain a value"):
        agent._extract_state(payload, ctx, snapshot)
    repaired = {"fact_updates": [{**translated, "status": "known", "value": False}]}
    Draft202012Validator(agent._fact_schema(ctx, snapshot=snapshot)).validate(repaired)
    updates, state = agent._extract_state(repaired, ctx, snapshot)
    assert updates[0].value is False
    assert state.facts[0].current.status.value == "known"
    assert state.facts[0].current.sources[0].quote == ctx.messages[-1].text
    assert all(item.field_key not in {"medication_name", "drug_interaction_safe"} for item in state.facts)
