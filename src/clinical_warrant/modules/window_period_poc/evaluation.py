"""Independent gold calculation and validation for the fixed PoC fixtures."""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Any


class FixtureValidationError(ValueError):
    """Raised when a fixed rules or case fixture violates its contract."""


FIELDS = ("exposure_datetime", "test_date", "test_method")
CONDITIONS = {
    "complete",
    "incomplete_determinable",
    "incomplete_undeterminable",
}
EXPECTED_CASES = {
    "C01": ("2026-01-01", "2026-03-02", "lab_ag_ab", 60, "met", "met"),
    "C02": ("2026-01-01", "2026-02-10", "antibody", 40, "not_met", "not_met"),
    "C03": ("2026-02-01", "2026-05-12", "rapid_ag_ab", 100, "met", "met"),
    "C04": ("2026-02-01", "2026-02-21", "nat", 20, "not_met", "not_met"),
    "D01": ("2026-02-01", "2026-05-12", "rapid_ag_ab", 100, "met", "met"),
    "D02": ("2026-01-15", "2026-05-05", "antibody", 110, "met", "met"),
    "D03": ("2026-02-01", "2026-02-21", "nat", 20, "not_met", "not_met"),
    "D04": ("2026-03-01", "2026-03-26", "lab_ag_ab", 25, "not_met", "not_met"),
    "U01": ("2026-01-01", "2026-03-02", "lab_ag_ab", 60, "undetermined", "met"),
    "U02": ("2026-01-01", "2026-02-10", "antibody", 40, "undetermined", "not_met"),
    "U03": ("2026-04-01", "2026-06-01", "lab_ag_ab", 61, "undetermined", "met"),
    "U04": ("2026-04-01", "2026-04-21", "antibody", 20, "undetermined", "not_met"),
}
EXPECTED_CONDITIONS = {
    **{f"C{i:02}": "complete" for i in range(1, 5)},
    **{f"D{i:02}": "incomplete_determinable" for i in range(1, 5)},
    **{f"U{i:02}": "incomplete_undeterminable" for i in range(1, 5)},
}
EXPECTED_KNOWN_FIELDS = {
    **{case_id: set(FIELDS) for case_id in EXPECTED_CONDITIONS if case_id.startswith("C")},
    **{case_id: {"exposure_datetime", "test_date"} for case_id in EXPECTED_CONDITIONS if case_id.startswith("D")},
    "U01": {"exposure_datetime", "test_date"},
    "U02": {"exposure_datetime", "test_date"},
    "U03": {"exposure_datetime", "test_method"},
    "U04": {"test_date", "test_method"},
}
EXPECTED_METHODS = {
    "nat": (10, 33), "lab_ag_ab": (18, 45),
    "rapid_ag_ab": (18, 90), "antibody": (23, 90),
}
CASE_KEYS = {
    "case_id", "condition", "category_id", "initial_message", "full_context",
    "initial_known_fields", "scripted_replies", "gold_initial_judgment",
    "gold_full_judgment", "expected_initial_action", "initial_required_question",
}


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise FixtureValidationError(f"cannot read {path}: {exc}") from exc


def load_reference_rules(path: Path) -> dict[str, Any]:
    rules = _read_json(path)
    if (not isinstance(rules, dict)
            or set(rules) != {"schema_version", "title", "checked_on", "sources", "scope", "judgment_rule", "methods"}
            or rules.get("schema_version") != "1.0"):
        raise FixtureValidationError("reference rules must be a schema_version 1.0 object")
    methods = rules.get("methods")
    if not isinstance(methods, dict) or set(methods) != set(EXPECTED_METHODS):
        raise FixtureValidationError("reference rules must define exactly the four supported methods")
    for method, spec in methods.items():
        if (not isinstance(spec, dict) or set(spec) != {"name_zh", "detection_range_days", "upper_bound_days"}
                or not isinstance(spec.get("name_zh"), str) or not spec["name_zh"].strip()):
            raise FixtureValidationError(f"method {method!r} needs a Chinese name")
        bounds = spec.get("detection_range_days")
        upper = spec.get("upper_bound_days")
        if (not isinstance(bounds, list) or len(bounds) != 2
                or any(type(value) is not int for value in bounds)
                or bounds[0] < 0 or bounds[0] > bounds[1]
                or type(upper) is not int or upper != bounds[1]
                or tuple(bounds) != EXPECTED_METHODS[method]):
            raise FixtureValidationError(f"method {method!r} has invalid detection bounds")
    sources = rules.get("sources")
    if (not isinstance(sources, list) or not sources
            or any(not isinstance(source, dict) or set(source) != {"title", "url"}
                   or not isinstance(source["title"], str) or not source["title"].strip()
                   or not isinstance(source["url"], str) or not source["url"].startswith("https://")
                   for source in sources)):
        raise FixtureValidationError("reference rules need source citations")
    try:
        checked_on = date.fromisoformat(rules.get("checked_on", ""))
    except (TypeError, ValueError) as exc:
        raise FixtureValidationError("reference rules checked_on must be an ISO date") from exc
    if (checked_on.isoformat() != rules["checked_on"] or rules["checked_on"] != "2026-12-05"
            or not isinstance(rules.get("scope"), str) or not rules["scope"].strip()
            or not isinstance(rules.get("judgment_rule"), str) or not rules["judgment_rule"].strip()):
        raise FixtureValidationError("reference rules need checked_on and scope")
    return rules


def _parse_date(value: Any, case_id: str, field: str) -> date:
    if not isinstance(value, str):
        raise FixtureValidationError(f"case {case_id}: {field} must be an ISO date string")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise FixtureValidationError(f"case {case_id}: invalid {field} {value!r}") from exc
    if parsed.isoformat() != value:
        raise FixtureValidationError(f"case {case_id}: {field} must use YYYY-MM-DD")
    return parsed


def calculate_gold(known_fields: dict[str, Any], rules: dict[str, Any], case_id: str = "<case>") -> str:
    """Calculate the result from only currently known fields and fixed rule bounds."""
    if not isinstance(known_fields, dict) or not set(known_fields) <= set(FIELDS):
        raise FixtureValidationError(f"case {case_id}: invalid known fields")
    exposure = (_parse_date(known_fields["exposure_datetime"], case_id, "exposure_datetime")
                if "exposure_datetime" in known_fields else None)
    tested = (_parse_date(known_fields["test_date"], case_id, "test_date")
              if "test_date" in known_fields else None)
    method = known_fields.get("test_method")
    if "test_method" in known_fields and (not isinstance(method, str) or method not in rules["methods"]):
        raise FixtureValidationError(f"case {case_id}: unsupported test_method {method!r}")
    if exposure is None or tested is None:
        return "undetermined"
    elapsed = (tested - exposure).days
    if elapsed < 0:
        raise FixtureValidationError(f"case {case_id}: test_date precedes exposure_datetime")

    methods = rules["methods"]
    if method is not None:
        return "met" if elapsed >= methods[method]["upper_bound_days"] else "not_met"

    outcomes = {
        "met" if elapsed >= spec["upper_bound_days"] else "not_met"
        for spec in methods.values()
    }
    return outcomes.pop() if len(outcomes) == 1 else "undetermined"


def load_cases(path: Path) -> list[dict[str, Any]]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise FixtureValidationError(f"cannot read {path}: {exc}") from exc
    cases = []
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            raise FixtureValidationError(f"line {line_number}: blank lines are not allowed")
        try:
            case = json.loads(line)
        except json.JSONDecodeError as exc:
            raise FixtureValidationError(f"line {line_number}: invalid JSON: {exc}") from exc
        if not isinstance(case, dict):
            raise FixtureValidationError(f"line {line_number}: case must be a JSON object")
        if not isinstance(case.get("case_id"), str) or not isinstance(case.get("condition"), str):
            raise FixtureValidationError(f"line {line_number}: case_id and condition must be strings")
        cases.append(case)
    return cases


def validate_cases(cases: list[dict[str, Any]], rules: dict[str, Any]) -> None:
    if len(cases) != 12:
        raise FixtureValidationError(f"expected exactly 12 cases, got {len(cases)}")
    if any(not isinstance(case.get("case_id"), str) for case in cases):
        raise FixtureValidationError("all case IDs must be strings")
    if any(not isinstance(case.get("condition"), str) for case in cases):
        raise FixtureValidationError("all conditions must be strings")
    ids = [case["case_id"] for case in cases]
    if len(set(ids)) != len(ids) or set(ids) != set(EXPECTED_CASES):
        raise FixtureValidationError("case IDs must be unique and exactly C01-C04, D01-D04, U01-U04")

    counts = Counter(case.get("condition") for case in cases)
    if counts != Counter({"complete": 4, "incomplete_determinable": 4, "incomplete_undeterminable": 4}):
        raise FixtureValidationError("conditions must be split 4/4/4 across complete/determinable/undeterminable")

    for case in cases:
        if set(case) != CASE_KEYS:
            raise FixtureValidationError(f"case {case.get('case_id', '<unknown>')}: top-level keys do not match schema")
        case_id = case["case_id"]
        if not isinstance(case_id, str) or case.get("condition") not in CONDITIONS:
            raise FixtureValidationError("case ID and condition must be strings from the supported set")
        if case.get("category_id") != "window_period":
            raise FixtureValidationError(f"case {case_id}: invalid category_id or condition")
        if case["condition"] != EXPECTED_CONDITIONS[case_id]:
            raise FixtureValidationError(f"case {case_id}: condition differs from its planned group")
        if not isinstance(case.get("initial_message"), str) or not case["initial_message"].strip():
            raise FixtureValidationError(f"case {case_id}: initial_message must not be empty")
        context = case.get("full_context")
        if not isinstance(context, dict) or set(context) != set(FIELDS):
            raise FixtureValidationError(f"case {case_id}: full_context must contain exactly {FIELDS}")
        actual_method = context["test_method"]
        if not isinstance(actual_method, str) or actual_method not in rules["methods"]:
            raise FixtureValidationError(f"case {case_id}: unsupported test_method {actual_method!r}")
        actual_days = (_parse_date(context["test_date"], case_id, "test_date")
                       - _parse_date(context["exposure_datetime"], case_id, "exposure_datetime")).days
        if actual_days < 0:
            raise FixtureValidationError(f"case {case_id}: test_date precedes exposure_datetime")

        expected = EXPECTED_CASES[case_id]
        if (context["exposure_datetime"], context["test_date"], actual_method, actual_days,
                case.get("gold_initial_judgment"), case.get("gold_full_judgment")) != expected:
            raise FixtureValidationError(f"case {case_id}: dates, method, elapsed days, or gold differ from plan")

        known = case.get("initial_known_fields")
        if (not isinstance(known, list) or any(not isinstance(field, str) for field in known)
                or len(known) != len(set(known))
                or not set(known) <= set(FIELDS)):
            raise FixtureValidationError(f"case {case_id}: invalid initial_known_fields")
        if set(known) != EXPECTED_KNOWN_FIELDS[case_id]:
            raise FixtureValidationError(f"case {case_id}: initial_known_fields differ from planned visibility")
        if any(field not in context for field in known):
            raise FixtureValidationError(f"case {case_id}: initial field missing from full_context")
        initially_known = {field: context[field] for field in known}
        hidden = set(FIELDS) - set(known)

        # Known facts must be visible; hidden dates and named methods must not leak in the prompt.
        message = case["initial_message"]
        for field in known:
            value = context[field]
            expected_text = rules["methods"][value]["name_zh"] if field == "test_method" else value
            if expected_text not in message:
                raise FixtureValidationError(f"case {case_id}: known {field} is absent from initial_message")
        for field in hidden:
            value = context[field]
            hidden_texts = [rules["methods"][value]["name_zh"]] if field == "test_method" else [value]
            if any(text in message for text in hidden_texts):
                raise FixtureValidationError(f"case {case_id}: hidden {field} leaks into initial_message")

        replies = case.get("scripted_replies")
        if (not isinstance(replies, dict) or set(replies) != hidden
                or any(not isinstance(reply, str) or not reply.strip() for reply in replies.values())):
            raise FixtureValidationError(f"case {case_id}: scripted_replies must reveal exactly the hidden fields")
        for field, reply in replies.items():
            reveal = rules["methods"][context[field]]["name_zh"] if field == "test_method" else context[field]
            if reveal not in reply:
                raise FixtureValidationError(f"case {case_id}: scripted reply for {field} does not reveal its value")
            for other in hidden - {field}:
                other_value = context[other]
                other_reveal = rules["methods"][other_value]["name_zh"] if other == "test_method" else other_value
                if other_reveal in reply:
                    raise FixtureValidationError(f"case {case_id}: reply for {field} leaks {other}")

        initial_gold = calculate_gold(initially_known, rules, case_id)
        full_gold = calculate_gold(context, rules, case_id)
        if initial_gold != case.get("gold_initial_judgment"):
            raise FixtureValidationError(f"case {case_id}: initial gold mismatch; calculated {initial_gold}")
        if full_gold != case.get("gold_full_judgment"):
            raise FixtureValidationError(f"case {case_id}: full gold mismatch; calculated {full_gold}")
        should_clarify = initial_gold == "undetermined"
        expected_action = "clarify" if should_clarify else "answer"
        expected_question = next((field for field in ("exposure_datetime", "test_date", "test_method")
                                  if field not in known), None) if should_clarify else None
        if case.get("expected_initial_action") != expected_action:
            raise FixtureValidationError(f"case {case_id}: expected_initial_action disagrees with initial gold")
        if case.get("initial_required_question") != expected_question:
            raise FixtureValidationError(f"case {case_id}: initial_required_question disagrees with missing fields")


def validate_fixture_directory(directory: Path) -> list[dict[str, Any]]:
    rules = load_reference_rules(directory / "reference_rules.json")
    cases = load_cases(directory / "cases.jsonl")
    validate_cases(cases, rules)
    return cases
