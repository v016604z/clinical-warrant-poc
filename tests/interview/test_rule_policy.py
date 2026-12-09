from clinical_warrant.modules.interview.domain.policy import Truth, evaluate_rule
from clinical_warrant.modules.interview.domain.state import InterviewState
from clinical_warrant.shared.domain.interview_contracts import FactStatus, FactUpdate, SourceRef


def evidence(turn_id, quote):
    return (SourceRef("dialogue", turn_id, quote),)


def known(field, event, value, turn_id="turn-1", quote="提供的資料"):
    return FactUpdate(field, event, FactStatus.KNOWN, value, evidence(turn_id, quote))


def unknown(field, event, status=FactStatus.UNKNOWN, turn_id="turn-1", quote="我不記得"):
    return FactUpdate(field, event, status, None, evidence(turn_id, quote))


def rule(**overrides):
    value = {"id": "rule-1", "version": "v1", "required_fields": ["item", "date"],
             "premises": [{"field_key": "active", "operator": "equals", "value": True}],
             "exceptions": [{"field_key": "blocked", "operator": "equals", "value": True}],
             "allowed_uses": ["education"], "template": "Approved statement", "limitations": ["demo"]}
    value.update(overrides)
    return value


def test_rule_requires_all_required_fields_from_same_event():
    state = InterviewState("session").apply([
        known("item", "event-1", "camera"), known("date", "event-2", "2026-03"),
        known("active", "event-1", True), known("blocked", "event-1", False),
    ])
    result = evaluate_rule(rule(), state, event_id="event-1")
    assert result.rule_id == "rule-1" and result.rule_version == "v1"
    assert not result.sufficient
    assert result.missing_fields == ("date",)
    assert result.applicability is Truth.TRUE
    assert not result.allowed


def test_unknown_status_is_unknown_but_explicit_false_is_a_real_equals_value():
    unknown_state = InterviewState("session").apply([
        known("item", "event-1", "camera"), unknown("date", "event-1"),
        unknown("active", "event-1"), known("blocked", "event-1", False),
    ])
    result = evaluate_rule(rule(), unknown_state, event_id="event-1")
    assert result.missing_fields == ("date",)
    assert result.applicability is Truth.UNKNOWN
    assert not result.allowed

    false_state = InterviewState("session").apply([
        known("item", "event-1", "camera"), known("date", "event-1", "2026-03"),
        known("active", "event-1", False), known("blocked", "event-1", False),
    ])
    result = evaluate_rule(rule(), false_state, event_id="event-1")
    assert result.applicability is Truth.FALSE
    assert result.premises[0].result is Truth.FALSE


def test_true_or_unknown_exception_blocks_conclusion_and_metadata_is_explicit():
    state = InterviewState("session").apply([
        known("item", "event-1", "camera"), known("date", "event-1", "2026-03"),
        known("active", "event-1", True), unknown("blocked", "event-1"),
    ])
    result = evaluate_rule(rule(), state, event_id="event-1")
    assert result.exceptions[0].result is Truth.UNKNOWN
    assert result.applicability is Truth.UNKNOWN and not result.allowed

    global_rule = rule(required_fields=["age"], premises=[{"field_key": "age", "operator": "equals", "value": 18}],
                       exceptions=[], global_fields=["age"])
    global_result = evaluate_rule(global_rule, InterviewState("session"), event_id=None, global_values={"age": 18})
    assert global_result.sufficient and global_result.applicability is Truth.TRUE and global_result.allowed
    missing_global = evaluate_rule(global_rule, InterviewState("session"), event_id=None, global_values={"age": None})
    assert missing_global.missing_fields == ("age",)
    assert missing_global.applicability is Truth.UNKNOWN and not missing_global.allowed


def test_invalid_rule_fails_closed_with_a_diagnostic():
    result = evaluate_rule(rule(premises=[{"field_key": "active", "operator": "greater_than", "value": 0}]),
                           InterviewState("session"), event_id="event-1")
    assert not result.allowed
    assert result.applicability is Truth.UNKNOWN
    assert "equals" in result.error
