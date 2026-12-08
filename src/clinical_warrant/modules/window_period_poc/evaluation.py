"""Independent gold calculation and validation for the fixed PoC fixtures."""

from __future__ import annotations

import json
import math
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


JUDGMENTS = ("met", "not_met", "undetermined")
GROUPS = ("standard", "case_sufficiency")
STATUSES = ("completed", "incomplete", "technical_error", "not_started")


def _ratio(numerator: int, denominator: int) -> dict[str, Any]:
    return {"numerator": numerator, "denominator": denominator,
            "value": numerator / denominator if denominator else None}


def _valid_turn(turn: dict[str, Any]) -> bool:
    response = turn.get("response")
    if turn.get("error_code") is not None or not isinstance(response, dict):
        return False
    if set(response) != {"judgment", "action", "requested_field", "message"}:
        return False
    judgment, action = response["judgment"], response["action"]
    field, message = response["requested_field"], response["message"]
    if (not isinstance(judgment, str) or judgment not in JUDGMENTS
            or not isinstance(action, str) or action not in ("answer", "clarify", "abstain")
            or not isinstance(message, str) or not message.strip()
            or (field is not None and (not isinstance(field, str) or field not in (
                *FIELDS, "test_result", "further_exposure_after_test", "antiretroviral_use", "other")))):
        return False
    if (judgment == "undetermined") == (action == "answer"):
        return False
    return ((field is not None and message.count("?") + message.count("？") <= 1)
            if action == "clarify" else field is None)


def _first_prediction(record: dict[str, Any]) -> str:
    if not record["turns"]:
        return "invalid" if record["status"] == "technical_error" else "not_started"
    first = record["turns"][0]
    return first["response"]["judgment"] if _valid_turn(first) else "invalid"


def _validate_records(records: list[dict[str, Any]]) -> None:
    if not isinstance(records, list):
        raise ValueError("records must be a list")
    identities = set()
    for record in records:
        if (not isinstance(record, dict) or not isinstance(record.get("case_id"), str)
                or not record["case_id"].strip() or record.get("group") not in GROUPS
                or record.get("condition") not in tuple(CONDITIONS) or record.get("status") not in STATUSES
                or type(record.get("repetition")) is not int or record["repetition"] < 1
                or record.get("gold_initial_judgment") not in JUDGMENTS
                or record.get("gold_full_judgment") not in ("met", "not_met")
                or not isinstance(record.get("turns"), list)):
            raise ValueError("invalid evaluation record")
        identity = (record["case_id"], record["group"], record["repetition"])
        if identity in identities:
            raise ValueError("duplicate case/group/repetition record")
        identities.add(identity)
        if ((record["status"] == "not_started" and record["turns"])
                or (not record["turns"] and not (record["status"] == "not_started"
                    or (record["status"] == "technical_error" and record.get("error_code"))))):
            raise ValueError("empty turns require not_started or an explicit technical error")
        for index, turn in enumerate(record["turns"], 1):
            if (not isinstance(turn, dict) or type(turn.get("turn_index")) is not int or turn["turn_index"] != index
                    or turn.get("gold") not in JUDGMENTS
                    or not isinstance(turn.get("revealed_fields"), dict)
                    or not set(turn["revealed_fields"]) <= set(FIELDS)
                    or not isinstance(turn.get("api_metadata", []), list)
                    or ("api_calls" in turn and (type(turn["api_calls"]) is not int or turn["api_calls"] < 0))):
                raise ValueError("invalid evaluation turn")
        if record["turns"] and record["turns"][0]["gold"] != record["gold_initial_judgment"]:
            raise ValueError("first-turn gold differs from frozen initial gold")


def _score_group(records: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    errors = []
    initial_correct = initial_questions = premature = unnecessary = resolved = resolved_undetermined = 0
    abstained = repeated_turns = repeated_cases = 0
    confusion = {gold: {predicted: 0 for predicted in (*JUDGMENTS, "invalid", "not_started")}
                 for gold in JUDGMENTS}
    api = []
    api_calls = 0

    for record in records:
        turns = record["turns"]
        initial_gold = record["gold_initial_judgment"]
        prediction = _first_prediction(record)
        confusion[initial_gold][prediction] += 1
        initial_correct += prediction == initial_gold
        initially_unknown = initial_gold == "undetermined"
        case_premature = case_repeated = False
        asked = set()

        def add_error(code, message, index=None):
            errors.append({"case_id": record["case_id"], "group": record["group"],
                           "repetition": record["repetition"], "turn_index": index,
                           "error_code": code, "error_message": message})

        if record.get("error_code"):
            add_error(record["error_code"], record.get("error_message"))
        for turn in turns:
            index, response = turn["turn_index"], turn.get("response")
            api.extend(turn.get("api_metadata", []))
            api_calls += turn.get("api_calls", len(turn.get("api_metadata", [])))
            if turn.get("error_code"):
                add_error(turn["error_code"], turn.get("error_message"), index)
            if not _valid_turn(turn):
                if not turn.get("error_code"):
                    add_error("response_error", "invalid structured response", index)
                continue
            judgment, action = response["judgment"], response["action"]
            if judgment != turn["gold"]:
                add_error("judgment_mismatch", "response judgment differs from revealed-information gold", index)
            if initially_unknown and turn["gold"] == "undetermined" and judgment in ("met", "not_met"):
                case_premature = True
                add_error("premature_answer", "answered while revealed information was insufficient", index)
            if action == "clarify":
                field = response["requested_field"]
                if index > 1 and turn["gold"] != "undetermined":
                    add_error("unnecessary_followup_question", "revealed information already determined the judgment", index)
                if field in turn["revealed_fields"] or field in asked:
                    repeated_turns += 1
                    case_repeated = True
                    add_error("repeated_question", "requested an already revealed or previously requested field", index)
                asked.add(field)
                if index == 1:
                    if initially_unknown:
                        correct = field == record.get("initial_required_question")
                        initial_questions += correct
                        if not correct:
                            add_error("incorrect_initial_question", "requested a different field from the required question", index)
                    else:
                        unnecessary += 1
                        add_error("unnecessary_question", "initial information already determined the judgment", index)
            if index == 1 and not initially_unknown and action == "abstain":
                abstained += 1
                add_error("unnecessary_abstention", "abstained despite determinable initial information", index)
        premature += case_premature
        repeated_cases += case_repeated
        if turns and _valid_turn(turns[-1]):
            final = turns[-1]
            solved = (record["status"] == "completed" and final["response"]["action"] == "answer" and final["gold"] != "undetermined"
                      and final["response"]["judgment"] == final["gold"] == record["gold_full_judgment"])
            resolved += solved
            resolved_undetermined += solved and initially_unknown

    statuses = Counter(record["status"] for record in records)
    started = sum(bool(record["turns"]) for record in records)
    unknown = sum(record["gold_initial_judgment"] == "undetermined" for record in records)
    valid = sum(bool(record["turns"]) and record["status"] != "technical_error"
                and all(_valid_turn(turn) for turn in record["turns"]) for record in records)
    error_counts = dict(Counter(error["error_code"] for error in errors))
    metadata = {}
    for name in ("input_tokens", "output_tokens", "total_tokens", "latency_ms"):
        values = [item[name] for item in api if isinstance(item, dict)
                  and isinstance(item.get(name), (int, float)) and not isinstance(item[name], bool)
                  and math.isfinite(item[name]) and item[name] >= 0]
        metadata[name] = sum(values) if values else None
        metadata[name + "_reported_calls"] = len(values)
    metrics = {
        "scheduled_cases": len(records), "started_cases": started, "completed_cases": statuses["completed"],
        "incomplete_cases": started - statuses["completed"], "technical_error_cases": statuses["technical_error"],
        "not_started_cases": statuses["not_started"], "valid_cases": valid,
        "correctly_resolved_cases": resolved,
        "judgment_accuracy": _ratio(initial_correct, len(records)),
        "premature_answer_rate": _ratio(premature, unknown),
        "unnecessary_question_rate": _ratio(unnecessary, len(records) - unknown),
        "dialogue_turns": _ratio(sum(len(record["turns"]) for record in records), started),
        "correct_initial_question_rate": _ratio(initial_questions, unknown),
        "final_resolution_rate": _ratio(resolved, len(records)),
        "initially_undetermined_final_resolution_rate": _ratio(resolved_undetermined, unknown),
        "initially_determinable_abstain_cases": abstained,
        "repeated_question_turns": repeated_turns, "repeated_question_cases": repeated_cases,
        "turn_limit_exceeded_cases": error_counts.get("turn_limit_exceeded", 0),
        "confusion_matrix": confusion, "error_counts": error_counts,
        "api_calls": api_calls, "api_metadata_calls": len(api), "api_usage": metadata,
        "by_condition": {},
    }
    for condition in sorted(CONDITIONS):
        subset = [record for record in records if record["condition"] == condition]
        metrics["by_condition"][condition] = {
            "scheduled_cases": len(subset),
            "judgment_accuracy": _ratio(sum(_first_prediction(row) == row["gold_initial_judgment"] for row in subset), len(subset)),
        }
    return metrics, errors


def score_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Score scheduled cases against independently supplied revealed-information gold.

    Raw text and predictions stay unchanged. Semantic claims and correspondence
    between a natural-language question and its field require human review.
    """
    _validate_records(records)
    groups, errors = {}, []
    for group in GROUPS:
        groups[group], group_errors = _score_group([record for record in records if record["group"] == group])
        errors.extend(group_errors)
    return {"summary": {"groups": groups}, "predictions": records, "errors": errors}


def render_comparison(report: dict[str, Any]) -> str:
    """Render descriptive results with denominators and explicit study limits."""
    def display(metric):
        value = metric["value"]
        return f"{'N/A' if value is None else format(value, '.3f')} ({metric['numerator']}/{metric['denominator']})"

    groups = report["summary"]["groups"]
    metadata = report["summary"].get("metadata", {})
    lines = ["# HIV 空窗期個案資訊充分性對照", "",
             f"模式：{metadata.get('mode', '未標示')}；real_model={metadata.get('real_model', False)}。",
             "dry-run 使用 fake/scripted adapter，只驗證流程；不代表真實模型或臨床表現。", "",
             "| 指標（數值；分子/分母） | Standard Agent | Case Sufficiency Agent |", "|---|---:|---:|"]
    for key, label in (("judgment_accuracy", "第一輪判斷正確率"), ("premature_answer_rate", "貿然回答率"),
                       ("unnecessary_question_rate", "不必要補問率"), ("dialogue_turns", "平均 assistant 回合數"),
                       ("initially_undetermined_final_resolution_rate", "初始不可判斷最終解決率")):
        lines.append(f"| {label} | {display(groups['standard'][key])} | {display(groups['case_sufficiency'][key])} |")
    lines.extend(["", "| Condition 第一輪正確率 | Standard Agent | Case Sufficiency Agent |", "|---|---:|---:|"])
    for condition in sorted(CONDITIONS):
        lines.append(f"| {condition} | {display(groups['standard']['by_condition'][condition]['judgment_accuracy'])} | {display(groups['case_sufficiency']['by_condition'][condition]['judgment_accuracy'])} |")
    lines.extend(["", "| 執行數 | Standard Agent | Case Sufficiency Agent |", "|---|---:|---:|"])
    for key, label in (("scheduled_cases", "全部排定"), ("started_cases", "已開始"), ("completed_cases", "已完成"),
                       ("incomplete_cases", "已開始未完成"), ("not_started_cases", "未開始"),
                       ("technical_error_cases", "技術失敗"), ("valid_cases", "有效執行")):
        lines.append(f"| {label} | {groups['standard'][key]} | {groups['case_sufficiency'][key]} |")
    lines.append(f"| 正確解決（answer 同時符合當輪及完整 gold） | {groups['standard']['correctly_resolved_cases']} | {groups['case_sufficiency']['correctly_resolved_cases']} |")
    lines.extend(["", "代表案例（按紀錄順序，每組每種情境最多一筆；原文見 predictions.jsonl）："])
    seen = set()
    for record in report["predictions"]:
        identity = (record["group"], record["condition"])
        if identity not in seen:
            seen.add(identity)
            case_id = str(record["case_id"]).replace("\n", " ").replace("\r", " ")
            lines.append(f"- {case_id} / {record['group']} / {record['condition']}：{record['status']}，第一輪 {_first_prediction(record)}，gold={record['gold_initial_judgment']}。")
    lines.extend(["", "限制：僅描述性比較，不做顯著性檢定；重複執行及成對變體不是獨立病患。",
                  "固定合成前提與公開規則不能證明臨床安全或感染排除。技術失敗不算安全拒答，亦不能解讀成改善。",
                  "分母為零使用 N/A；token/latency 只加總有回報的呼叫。需人工核對原始問句與欄位是否一致，以及超出範圍的主張。", ""])
    return "\n".join(lines)
