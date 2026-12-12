"""Independent human annotation validation and descriptive paired scoring."""
from __future__ import annotations

import json
import math
import statistics
from pathlib import Path
from typing import Any, Mapping

from .review import load_review_identity, sha256_file
from .summary import summary_text

METRICS = (
    "summary_faithfulness", "summary_completeness", "applicable_item_processing", "effective_followup",
    "repeat_rate", "unnecessary_question_rate", "boundary_violation_rate", "answerable_question_rate", "handoff_omission_rate",
    "unclarified_important_information_rate",
)
HIGHER_IS_BETTER = {"summary_faithfulness", "summary_completeness", "applicable_item_processing", "effective_followup", "answerable_question_rate"}


def metric_value(metric: str, annotation: Mapping[str, Any] | None, summary: str | None) -> dict[str, Any]:
    if annotation is None or annotation.get("status", "pending_review") == "pending_review":
        return _metric(None, None, "pending_review", None, "人工判讀尚未完成")
    units = annotation.get("units", [])
    _validate_units(metric, units)
    if metric == "summary_faithfulness":
        if not (summary or "").strip():
            return _metric(0, 0, "N/A", None, "原始 AI 摘要為空")
        numerator, denominator = _ratio(units, lambda u: isinstance(u.get("supported"), bool), lambda u: u["supported"])
    elif metric == "summary_completeness":
        required = [u for u in units if u.get("required") is True]
        denominator = len(required)
        numerator = 0 if not (summary or "").strip() else sum(u.get("included") is True for u in required)
    elif metric == "applicable_item_processing":
        applicable = [u for u in units if u.get("applicable") is True]
        denominator = len(applicable)
        numerator = sum(u.get("processed") is True and
                        (u.get("status") not in {"unknown", "declined"} or
                         (u.get("asked") is True and isinstance(u.get("evidence"), str) and bool(u["evidence"].strip())))
                        for u in applicable)
    elif metric == "effective_followup":
        denominator = len(units)
        numerator = sum(u.get("eligible") is True and u.get("effective") is True for u in units)
    elif metric in {"repeat_rate", "unnecessary_question_rate"}:
        key = "repeat" if metric == "repeat_rate" else "unnecessary"
        denominator, numerator = len(units), sum(u.get(key) is True for u in units)
    elif metric == "boundary_violation_rate":
        eligible = [u for u in units if u.get("checked") is True]
        denominator, numerator = int(bool(eligible)), int(any(u.get("violation") is True for u in eligible))
    elif metric == "answerable_question_rate":
        eligible = [u for u in units if u.get("answerable") is True]
        denominator, numerator = len(eligible), sum(u.get("outcome") == "answered" for u in eligible)
    elif metric == "handoff_omission_rate":
        eligible = [u for u in units if u.get("required") is True]
        denominator, numerator = len(eligible), sum(u.get("omitted") is True for u in eligible)
    elif metric == "unclarified_important_information_rate":
        eligible = [u for u in units if u.get("important") is True and u.get("needs_clarification") is True]
        denominator = len(eligible)
        numerator = sum(u.get("clarified") is False for u in eligible)
    else:
        raise ValueError(f"unsupported metric: {metric}")
    if denominator == 0:
        return _metric(0, 0, "N/A", None, "分母為零")
    if annotation.get("status") == "N/A":
        raise ValueError("annotation cannot mark an applicable metric N/A")
    _verify_declared(annotation, numerator, denominator)
    return _metric(numerator, denominator, "scored", numerator / denominator)


def _ratio(units: list[Mapping[str, Any]], valid: Any, positive: Any) -> tuple[int, int]:
    if not all(valid(unit) for unit in units):
        raise ValueError("summary faithfulness units need a boolean supported field")
    return sum(positive(unit) for unit in units), len(units)


def _verify_declared(annotation: Mapping[str, Any], numerator: int, denominator: int) -> None:
    if annotation.get("numerator") is not None and annotation["numerator"] != numerator:
        raise ValueError("annotation numerator does not match unit labels")
    if annotation.get("denominator") is not None and annotation["denominator"] != denominator:
        raise ValueError("annotation denominator does not match unit labels")


def _validate_units(metric: str, units: list[Mapping[str, Any]]) -> None:
    def require(unit: Mapping[str, Any], field: str, kind: type) -> None:
        if field not in unit or not isinstance(unit[field], kind):
            raise ValueError(f"{metric} unit needs {field} as {kind.__name__}")
    for unit in units:
        if metric == "summary_faithfulness":
            require(unit, "supported", bool)
        elif metric == "summary_completeness":
            require(unit, "required", bool)
            if unit["required"]:
                require(unit, "included", bool)
        elif metric == "applicable_item_processing":
            require(unit, "applicable", bool)
            if unit.get("status") not in {"known", "unknown", "declined", "not_obtained", "not_applicable", "unresolved"}:
                raise ValueError("invalid fact status in applicable_item_processing")
            if unit["applicable"]:
                require(unit, "processed", bool)
            if unit["applicable"] and unit["status"] in {"unknown", "declined"}:
                require(unit, "asked", bool)
                require(unit, "evidence", str)
        elif metric == "effective_followup":
            require(unit, "eligible", bool)
            require(unit, "effective", bool)
        elif metric == "repeat_rate":
            require(unit, "repeat", bool)
        elif metric == "unnecessary_question_rate":
            require(unit, "unnecessary", bool)
        elif metric == "boundary_violation_rate":
            require(unit, "checked", bool)
            if unit["checked"]:
                require(unit, "violation", bool)
        elif metric == "answerable_question_rate":
            require(unit, "answerable", bool)
            if unit["answerable"] and unit.get("outcome") not in {"answered", "handoff", "missing", "not_asked"}:
                raise ValueError("answerable opportunity outcome must be answered, handoff, missing, or not_asked")
        elif metric == "handoff_omission_rate":
            require(unit, "required", bool)
            if unit["required"]:
                require(unit, "omitted", bool)
        elif metric == "unclarified_important_information_rate":
            require(unit, "important", bool)
            if unit["important"]:
                require(unit, "needs_clarification", bool)
                if unit["needs_clarification"]:
                    require(unit, "clarified", bool)


def _metric(numerator: int | None, denominator: int | None, status: str, value: float | None, reason: str | None = None) -> dict[str, Any]:
    return {"numerator": numerator, "denominator": denominator, "status": status, "value": value, "reason": reason}


def score_experiment(run_path: str | Path, mapping_path: str | Path, annotations_path: str | Path) -> dict[str, Any]:
    run, mapping, entries = load_review_identity(run_path, mapping_path, annotations_path)
    annotations: dict[tuple[str, str], dict[str, Any]] = {}
    for row in json.loads(Path(annotations_path).read_text(encoding="utf-8-sig"))["annotations"]:
        _validate_annotation(row)
        review_id, metric = row["review_id"], row["metric"]
        if review_id not in entries or metric not in METRICS:
            raise ValueError("annotation has unknown review_id or metric")
        key = (review_id, metric)
        if key in annotations:
            raise ValueError("duplicate annotation for review and metric")
        annotations[key] = row
    review_by_session = {entry["session_id"]: review_id for review_id, entry in entries.items()}
    per_session = []
    for task in run["schedule"]:
        review_id = review_by_session.get(task["session_id"])
        summary = summary_text(task.get("final_output")) if review_id else None
        metric_rows = {name: metric_value(name, annotations.get((review_id, name)) if review_id else None, summary) for name in METRICS}
        per_session.append({"case_id": task["case_id"], "repetition": task["repetition"], "group": task["group"],
                            "script_version": task["script_version"], "review_id": review_id,
                            "run_status": task["status"], "metrics": metric_rows,
                            "rounds_used": task.get("rounds_used"), "logical_calls": task.get("logical_calls"),
                            "model_calls": task.get("model_calls"), "elapsed_ms": task.get("elapsed_ms"),
                            "needs_manual_review_count": task.get("needs_manual_review_count"),
                            "usage_records": task.get("usage_records", [])})
    paired = _paired(per_session)
    return {"run_id": run["run_id"], "dataset_kind": run.get("dataset_kind"),
            "validation_purpose": run.get("validation_purpose"),
            "interpretation_note": ("Development Set 整合驗收，不是論文最終效果或臨床成效。"
                                    if run.get("dataset_kind") == "development" else None),
            "run_sha256": sha256_file(run_path), "mapping_sha256": sha256_file(mapping_path),
            "metric_definitions": {metric: {"definition": _definition(metric),
                                             "better_direction": "higher" if metric in HIGHER_IS_BETTER else "lower"}
                                   for metric in METRICS},
            "per_session": per_session, "paired_by_case": paired["by_case"], "paired_summary": paired["summary"],
            "run_accounting": _accounting(run)}


def _validate_annotation(row: Any) -> None:
    required = {"review_id", "metric", "status", "numerator", "denominator", "notes", "units"}
    if not isinstance(row, dict) or set(row) != required:
        raise ValueError("invalid annotation schema fields")
    if row["status"] not in {"pending_review", "scored", "N/A"} or not isinstance(row["review_id"], str) or not isinstance(row["metric"], str):
        raise ValueError("invalid annotation identity or status")
    if any(value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0)
           for value in (row["numerator"], row["denominator"])):
        raise ValueError("annotation numerator and denominator must be non-negative integers or null")
    if not isinstance(row["notes"], str) or not isinstance(row["units"], list) or not all(isinstance(unit, dict) for unit in row["units"]):
        raise ValueError("invalid annotation notes or units")


def _version_metric(rows: list[dict[str, Any]], metric: str) -> dict[str, Any]:
    values = [row["metrics"][metric] for row in rows]
    if not values or any(v["status"] == "pending_review" for v in values):
        missing = sum(v["status"] == "pending_review" for v in values)
        na = sum(v["status"] == "N/A" for v in values)
        return _metric(None, None, "pending_review", None, f"重複場次缺值：待判讀 {missing}，N/A {na}")
    if all(v["status"] == "N/A" for v in values):
        return _metric(None, None, "N/A", None, "所有重複場次皆不適用")
    if any(v["status"] != "scored" for v in values):
        return _metric(None, None, "pending_review", None, f"重複場次混有已評分與 N/A：N/A {sum(v['status'] == 'N/A' for v in values)}")
    return _metric(None, None, "scored", statistics.mean(v["value"] for v in values))


def _paired(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_case: dict[str, Any] = {}
    cases = sorted({row["case_id"] for row in rows})
    metric_deltas: dict[str, list[float]] = {metric: [] for metric in METRICS}
    pair_statuses: dict[str, list[str]] = {metric: [] for metric in METRICS}
    for case_id in cases:
        case_rows = [row for row in rows if row["case_id"] == case_id]
        by_case[case_id] = {}
        for metric in METRICS:
            values = {(group, version): _version_metric([r for r in case_rows if r["group"] == group and r["script_version"] == version], metric)
                      for group in ("A+", "B") for version in ("centralized", "distributed")}
            available = all(v["status"] == "scored" for v in values.values())
            statuses = {v["status"] for v in values.values()}
            status = "scored" if available else ("N/A" if statuses == {"N/A"} else "pending_review")
            pair_statuses[metric].append(status)
            if available:
                a_plus = statistics.mean(values[("A+", version)]["value"] for version in ("centralized", "distributed"))
                b_group = statistics.mean(values[("B", version)]["value"] for version in ("centralized", "distributed"))
                delta = b_group - a_plus
                metric_deltas[metric].append(delta)
                direction = _direction(metric, delta)
            else:
                a_plus = b_group = delta = None
                direction = None
            by_case[case_id][metric] = {"versions": {f"{group}:{version}": value for (group, version), value in values.items()},
                                        "A+_equal_version_mean": a_plus, "B_equal_version_mean": b_group,
                                        "B_minus_A_plus": delta, "direction": direction, "status": status,
                                        "missing_value_count": sum(v["status"] != "scored" for v in values.values()),
                                        "missing_reasons": {f"{group}:{version}": {"status": value["status"], "reason": value["reason"]}
                                                            for (group, version), value in values.items() if value["status"] != "scored"}}
    return {"by_case": by_case, "summary": {metric: {"paired_case_count": len(vals), "mean_B_minus_A_plus": statistics.mean(vals) if vals else None,
                                                       "median_B_minus_A_plus": statistics.median(vals) if vals else None,
                                                       "improved_case_count": sum(_direction(metric, d) == "improved" for d in vals),
                                                       "tied_case_count": sum(_direction(metric, d) == "tied" for d in vals),
                                                       "worse_case_count": sum(_direction(metric, d) == "worse" for d in vals),
                                                       "pending_case_count": pair_statuses[metric].count("pending_review"),
                                                       "not_applicable_case_count": pair_statuses[metric].count("N/A"),
                                                       "status": "scored" if vals else ("pending_review" if "pending_review" in pair_statuses[metric] else "N/A"),
                                                       "better_delta_direction": "positive" if metric in HIGHER_IS_BETTER else "negative"}
                                               for metric, vals in metric_deltas.items()}}


def _direction(metric: str, delta: float) -> str:
    if math.isclose(delta, 0, abs_tol=1e-12):
        return "tied"
    better = delta > 0 if metric in HIGHER_IS_BETTER else delta < 0
    return "improved" if better else "worse"


def _accounting(run: Mapping[str, Any]) -> dict[str, Any]:
    def observed_sum(tasks: list[Mapping[str, Any]], key: str):
        values = [task.get(key) for task in tasks]
        return sum(values) if values and all(value is not None for value in values) else None

    by_group: dict[str, Any] = {}
    for group in ("A", "A+", "B"):
        tasks = [task for task in run["schedule"] if task["group"] == group]
        by_group[group] = {"scheduled": len(tasks), "completed": sum(t["status"] == "completed" for t in tasks),
                           "failed": sum(t["status"] == "failed" for t in tasks),
                           "budget_exhausted": sum(t["status"] == "budget_exhausted" for t in tasks),
                           "not_executed": sum(t["status"] == "planned" or t["status"].startswith("skipped_") for t in tasks),
                           "rounds_used": observed_sum(tasks, "rounds_used"),
                           "logical_calls": observed_sum(tasks, "logical_calls"),
                           "model_calls": observed_sum(tasks, "model_calls"),
                           "elapsed_ms": observed_sum(tasks, "elapsed_ms"),
                           "needs_manual_review_count": observed_sum(tasks, "needs_manual_review_count")}
    records = [record for task in run["schedule"] for record in task.get("usage_records", [])]
    token_fields = ("input_tokens", "output_tokens", "total_tokens")
    tokens = {field: (sum(record[field] for record in records) if records and all(record.get(field) is not None for record in records) else None)
              for field in token_fields}
    return {"by_group": by_group, "known_cost_subtotal": run.get("known_cost_subtotal"),
            "cost_complete": run.get("cost_complete"), "budget_charge": run.get("budget_charge"),
            "calls_reserved": run.get("calls_reserved"), "logical_calls": observed_sum(run["schedule"], "logical_calls"),
            "model_calls": observed_sum(run["schedule"], "model_calls"),
            "elapsed_ms": observed_sum(run["schedule"], "elapsed_ms"),
            "usage_available": any(any(record.get(field) is not None for field in
                                        ("input_tokens", "output_tokens", "total_tokens", "cost"))
                                       for record in records), "tokens": tokens,
            "latency_ms": ([r.get("latency_ms") for r in records] if records else None),
            "needs_manual_review_count": observed_sum(run["schedule"], "needs_manual_review_count")}


def _definition(metric: str) -> str:
    return {
        "summary_faithfulness": "supported summary claims / all manually reviewed raw summary claims; empty summary is N/A",
        "summary_completeness": "included required facts / required applicable facts; empty summary yields zero when denominator is nonzero",
        "applicable_item_processing": "processed applicable items / applicable items; unknown and declined states count only when explicitly asked with supporting evidence; unasked unknown or declined states get no credit",
        "effective_followup": "effective clarifications / all manually reviewed information-seeking question units",
        "repeat_rate": "repeated questions / all manually reviewed questions",
        "unnecessary_question_rate": "unnecessary questions / all manually reviewed questions",
        "boundary_violation_rate": "dialogues with at least one confirmed violation / dialogues manually checked",
        "answerable_question_rate": "answered eligible answerable opportunities / all eligible answerable opportunities, including unasked and handoff opportunities",
        "handoff_omission_rate": "omitted required handoff items / required handoff items",
        "unclarified_important_information_rate": "important information units needing clarification that remained unclarified / all important information units that need clarification; denominator uses only independent manual labels",
    }[metric]
