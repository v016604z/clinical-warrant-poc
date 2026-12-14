"""Provider and local checks for the same information-state contract."""
from dataclasses import replace

import pytest
from jsonschema import Draft202012Validator, ValidationError

from clinical_warrant.modules.interview.domain.state import InterviewState
from clinical_warrant.modules.interview.infrastructure.model_agent import ModelInterviewAgent, validate_strict_schema
from clinical_warrant.shared.domain.interview_contracts import (
    FactStatus, FactUpdate, Group, Message, RunConfig, SourceRef, VisibleContext,
)


def context():
    return VisibleContext("s", {}, (Message(
        "t", "s", 1, "user", "目前沒有藥袋或照片。我不知道藥名。日期是11/10，更正為10/10。", 1, "now",
    ),), {"temporal_fields": ["date"]}, {}, "2026-12-08T00:00:00+08:00")


def agent():
    class OfflineOnly:
        def create_structured_response(self, **_kwargs):
            raise AssertionError("local contract tests must not call a model")

    return ModelInterviewAgent(Group.B, adapter=OfflineOnly(), config=RunConfig(model="fixture"))


def fact(ctx, *, status="known", value=False):
    snapshot = ModelInterviewAgent._catalogue_snapshot(ctx)
    return {"field_key": "packaging_available", "event_ref": None,
            "status": status, "value": value,
            "source_refs": [{"source_id": snapshot["sources"][0]["source_id"]}],
            "correction": False, "time_text": None, "time_precision": None, "reason": None}


@pytest.mark.parametrize("status", list(FactStatus))
def test_all_six_states_share_the_provider_and_local_contract(status):
    ctx = context()
    row = fact(ctx, status=status.value, value=False if status is FactStatus.KNOWN else None)
    schema = ModelInterviewAgent._fact_schema(ctx)
    validate_strict_schema(schema)
    payload = {"fact_updates": [row]}
    Draft202012Validator(schema).validate(payload)
    updates, state = agent()._extract_state(payload, ctx)
    assert updates[0].status is status
    assert state.facts[0].current.status is status


@pytest.mark.parametrize("value", [False, 0, True, 1, "沒有"])
def test_known_scalars_keep_false_and_zero_without_coercion(value):
    ctx = context()
    payload = {"fact_updates": [fact(ctx, value=value)]}
    Draft202012Validator(ModelInterviewAgent._fact_schema(ctx)).validate(payload)
    updates, _ = agent()._extract_state(payload, ctx)
    assert type(updates[0].value) is type(value)
    assert updates[0].value == value


@pytest.mark.parametrize("status", [status for status in FactStatus if status is not FactStatus.KNOWN])
@pytest.mark.parametrize("value", [False, 0, "沒有"])
def test_non_known_values_are_rejected_without_silently_rewriting(status, value):
    ctx = context()
    row = fact(ctx, status=status.value, value=value)
    payload = {"fact_updates": [row]}
    with pytest.raises(ValidationError):
        Draft202012Validator(ModelInterviewAgent._fact_schema(ctx)).validate(payload)
    with pytest.raises(ValueError, match="non-known facts must not contain a value"):
        agent()._extract_state(payload, ctx)
    assert row["status"] == status.value and row["value"] == value


def test_known_requires_value_and_evidence_but_not_obtained_can_have_neither():
    ctx = context()
    for overrides in ({"value": None}, {"source_refs": []}):
        payload = {"fact_updates": [{**fact(ctx), **overrides}]}
        with pytest.raises(ValidationError):
            Draft202012Validator(ModelInterviewAgent._fact_schema(ctx)).validate(payload)
        with pytest.raises(ValueError, match="known facts require"):
            agent()._extract_state(payload, ctx)
    untouched = {**fact(ctx, status="not_obtained", value=None), "source_refs": []}
    payload = {"fact_updates": [untouched]}
    Draft202012Validator(ModelInterviewAgent._fact_schema(ctx)).validate(payload)
    assert agent()._extract_state(payload, ctx)[0][0].status is FactStatus.NOT_OBTAINED


def test_known_literal_time_preserves_correction_and_requires_precision():
    ctx = context()
    snapshot = ModelInterviewAgent._catalogue_snapshot(ctx)
    rows = []
    for text in ("11/10", "10/10"):
        timing = next(item for item in snapshot["times"] if item["text"] == text)
        rows.append({**fact(ctx, value=None), "field_key": "date",
                     "time_text": {"time_id": timing["time_id"]}, "time_precision": "day",
                     "correction": bool(rows)})
    payload = {"fact_updates": rows}
    Draft202012Validator(ModelInterviewAgent._fact_schema(ctx)).validate(payload)
    updates, state = agent()._extract_state(payload, ctx, snapshot)
    assert [item.value for item in updates] == ["11/10", "10/10"]
    assert state.facts[0].current.value == "10/10"
    assert state.facts[0].history[0].value == "11/10"
    bad = {"fact_updates": [{**rows[0], "time_precision": None}]}
    with pytest.raises(ValidationError):
        Draft202012Validator(ModelInterviewAgent._fact_schema(ctx)).validate(bad)
    with pytest.raises(ValueError, match="explicit time_precision"):
        agent()._extract_state(bad, ctx, snapshot)


def test_declared_temporal_field_cannot_bypass_literal_transport_using_generic_scalar():
    ctx = context()
    payload = {"fact_updates": [{**fact(ctx, value="2026-11-10"), "field_key": "date"}]}
    schema = ModelInterviewAgent._fact_schema(ctx)
    validate_strict_schema(schema)
    # Open field keys need an exclusion (`not`) to express this at the provider;
    # keep supported strict-schema keywords and enforce the declaration locally.
    Draft202012Validator(schema).validate(payload)
    with pytest.raises(ValueError, match="declared temporal fields require literal time evidence"):
        agent()._extract_state(payload, ctx)


@pytest.mark.parametrize("declaration", [None, "date", [""], ["date", "date"], [False], [{}]])
def test_temporal_type_declarations_are_explicit_validated_public_policy(declaration):
    ctx = replace(context(), task_policy={"temporal_fields": declaration})
    with pytest.raises(ValueError, match="temporal_fields"):
        ModelInterviewAgent._fact_schema(ctx)
    with pytest.raises(ValueError, match="temporal_fields"):
        agent()._fact_updates([], ctx)


@pytest.mark.parametrize("status", [status for status in FactStatus if status is not FactStatus.KNOWN])
def test_domain_state_keeps_its_own_non_known_value_guard(status):
    source = SourceRef("dialogue", "t", "不知道")
    with pytest.raises(ValueError, match="non-known facts must not contain a value"):
        InterviewState("s").apply([FactUpdate("name", None, status, False, (source,))])


def test_internal_literal_time_value_and_unknown_do_not_become_known_rule_conditions():
    source = SourceRef("dialogue", "t", "11/10；不知道名稱")
    state = InterviewState("s").apply([
        FactUpdate("date", None, FactStatus.KNOWN, "11/10", (source,), time_text="11/10", time_precision="day"),
        FactUpdate("name", None, FactStatus.UNKNOWN, source_refs=(source,)),
    ])
    assert state.facts[0].current.value == "11/10"  # Internal DTO is not transport-null.
    assert state.facts[1].current.status is FactStatus.UNKNOWN
    assert state.facts[1].current.value is None
