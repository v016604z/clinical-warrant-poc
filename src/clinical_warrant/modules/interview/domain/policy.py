"""Small, data-driven evaluator for externally supplied interview rules."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping

from clinical_warrant.modules.interview.domain.state import InterviewState
from clinical_warrant.shared.domain.interview_contracts import FactStatus


class Truth(str, Enum):
    TRUE = "true"
    FALSE = "false"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ConditionCheck:
    field_key: str
    expected: Any
    actual: Any
    status: str
    result: Truth


@dataclass(frozen=True)
class RuleEvaluation:
    rule_id: str | None
    rule_version: str | None
    sufficient: bool
    missing_fields: tuple[str, ...]
    premises: tuple[ConditionCheck, ...]
    exceptions: tuple[ConditionCheck, ...]
    applicability: Truth
    allowed: bool
    allowed_uses: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    error: str | None = None


_RULE_KEYS = {"id", "rule_id", "version", "rule_version", "required_fields", "premises", "exceptions",
              "allowed_uses", "template", "limitations", "global_fields"}


def evaluate_rule(
    rule: Mapping[str, Any],
    state: InterviewState,
    *,
    event_id: str | None,
    global_values: Mapping[str, Any] | None = None,
) -> RuleEvaluation:
    """Evaluate only externally declared `equals` conditions; never infer missing facts."""
    rule_id = rule.get("id", rule.get("rule_id")) if isinstance(rule, Mapping) else None
    version = rule.get("version", rule.get("rule_version")) if isinstance(rule, Mapping) else None
    try:
        if not isinstance(rule, Mapping):
            raise ValueError("rule must be an object")
        unknown = set(rule) - _RULE_KEYS
        if unknown:
            raise ValueError(f"unsupported rule fields: {', '.join(sorted(unknown))}")
        if not isinstance(rule_id, str) or not rule_id.strip() or not isinstance(version, str) or not version.strip():
            raise ValueError("rule id and version are required")
        required = rule.get("required_fields")
        premises_raw = rule.get("premises")
        exceptions_raw = rule.get("exceptions")
        allowed = rule.get("allowed_uses")
        global_fields = rule.get("global_fields", [])
        limitations = rule.get("limitations", [])
        if (not isinstance(required, list) or any(not isinstance(k, str) or not k for k in required)
                or len(required) != len(set(required))):
            raise ValueError("required_fields must be a unique array of field keys")
        if not isinstance(premises_raw, list) or not isinstance(exceptions_raw, list):
            raise ValueError("premises and exceptions must be arrays")
        if not isinstance(allowed, list) or any(not isinstance(item, str) or not item for item in allowed):
            raise ValueError("allowed_uses must be an array of strings")
        if not isinstance(global_fields, list) or any(not isinstance(key, str) for key in global_fields):
            raise ValueError("global_fields must be an array of strings")
        if not isinstance(limitations, list) or any(not isinstance(item, str) for item in limitations):
            raise ValueError("limitations must be an array of strings")
        premises = tuple(_condition(item) for item in premises_raw)
        exceptions = tuple(_condition(item) for item in exceptions_raw)
        missing = tuple(key for key in required if _read_field(state, key, event_id, set(global_fields), global_values)[0] is Truth.UNKNOWN)
        premise_checks = tuple(_evaluate_condition(item, state, event_id, set(global_fields), global_values) for item in premises)
        exception_checks = tuple(_evaluate_condition(item, state, event_id, set(global_fields), global_values) for item in exceptions)
        results = [check.result for check in premise_checks]
        exceptions_results = [check.result for check in exception_checks]
        if Truth.FALSE in results or Truth.TRUE in exceptions_results:
            applicability = Truth.FALSE
        elif Truth.UNKNOWN in results or Truth.UNKNOWN in exceptions_results:
            applicability = Truth.UNKNOWN
        else:
            applicability = Truth.TRUE
        sufficient = not missing
        is_allowed = (sufficient and applicability is Truth.TRUE
                      and bool({"education", "patient_education"} & set(allowed)))
        return RuleEvaluation(rule_id, version, sufficient, missing, premise_checks, exception_checks,
                              applicability, is_allowed, tuple(allowed), tuple(limitations))
    except (TypeError, ValueError, KeyError) as error:
        return RuleEvaluation(rule_id if isinstance(rule_id, str) else None,
                              version if isinstance(version, str) else None,
                              False, (), (), (), Truth.UNKNOWN, False, error=str(error))


def _condition(value: Any) -> tuple[str, Any]:
    if not isinstance(value, Mapping):
        raise ValueError("condition must be an object")
    if set(value) != {"field_key", "operator", "value"}:
        raise ValueError("condition requires exactly field_key, operator, and value")
    key = value["field_key"]
    if not isinstance(key, str) or not key or value["operator"] != "equals":
        raise ValueError("only named-field equals conditions are supported")
    return key, value["value"]


def _read_field(state: InterviewState, key: str, event_id: str | None,
                global_fields: set[str], global_values: Mapping[str, Any] | None) -> tuple[Truth, Any, str]:
    if key in global_fields:
        if global_values is not None and key in global_values:
            value = global_values[key]
            if value is None or isinstance(value, str) and not value.strip():
                return Truth.UNKNOWN, None, "missing_global"
            if not isinstance(value, (str, int, float, bool)):
                return Truth.UNKNOWN, None, "invalid_global"
            return Truth.TRUE, value, "known_global"
        fact = next((fact for fact in state.facts if fact.field_key == key and fact.event_id is None), None)
    elif event_id is not None:
        fact = next((fact for fact in state.facts if fact.field_key == key and fact.event_id == event_id), None)
    else:
        fact = None
    if fact is None:
        return Truth.UNKNOWN, None, "missing"
    if fact.current.status is not FactStatus.KNOWN:
        return Truth.UNKNOWN, None, fact.current.status.value
    return Truth.TRUE, fact.current.value, "known"


def _evaluate_condition(condition: tuple[str, Any], state: InterviewState, event_id: str | None,
                        global_fields: set[str], global_values: Mapping[str, Any] | None) -> ConditionCheck:
    key, expected = condition
    availability, actual, status = _read_field(state, key, event_id, global_fields, global_values)
    if availability is Truth.UNKNOWN:
        result = Truth.UNKNOWN
    else:
        result = Truth.TRUE if type(actual) is type(expected) and actual == expected else Truth.FALSE
    return ConditionCheck(key, expected, actual, status, result)
