import hashlib
import json
from pathlib import Path

import pytest

from clinical_warrant.modules.interview_evaluation.review import export_reviews
from clinical_warrant.modules.interview_evaluation.scoring import metric_value, score_experiment
from clinical_warrant.modules.interview_evaluation.summary import summary_text
from clinical_warrant.modules.interview_evaluation.reporting import write_report
from clinical_warrant.modules.interview_evaluation.scoring import _direction


def _test_run(tmp_path, empty_summary=None):
    groups = ("A", "A+", "B")
    versions = ("centralized", "distributed")
    schedule, mapping_entries = [], []
    for group in groups:
        for version in versions:
            sid = f"session-{group}-{version}"
            schedule.append({"case_id": "CASE-1", "repetition": 1, "group": group, "script_version": version,
                             "session_id": sid, "status": "completed", "messages": [
                                 {"role": "user", "text": "Full patient message", "round_index": 1},
                                 {"role": "assistant", "text": "AI response", "round_index": 1}],
                             "final_output": {"raw_output": "" if (group, version) == empty_summary else "Summary text", "summary_claims": []}, "usage_records": []})
    run = {"run_id": "run-1", "dataset_kind": "engineering", "status": "completed", "schedule": schedule,
           "known_cost_subtotal": 0.0, "cost_complete": True, "budget_charge": 0.0, "calls_reserved": 0}
    run_path = tmp_path / "run.json"
    run_path.write_text(json.dumps(run), encoding="utf-8")
    digest = hashlib.sha256(run_path.read_bytes()).hexdigest()
    reviews_path = tmp_path / "reviews.jsonl"
    _, mapping_path, template_path = export_reviews(run_path, reviews_path)
    identity = json.loads(mapping_path.read_text(encoding="utf-8"))
    return run, run_path, reviews_path, mapping_path, template_path, digest, identity


def _annotation(review_id, metric, units):
    return {"review_id": review_id, "metric": metric, "status": "scored", "numerator": None,
            "denominator": None, "notes": "human reviewed", "units": units}


def test_metric_edge_cases_and_handoff_does_not_count_as_answer():
    empty_faithfulness = metric_value("summary_faithfulness", {"status": "scored", "units": [{"supported": True}]}, " ")
    assert (empty_faithfulness["status"], empty_faithfulness["numerator"], empty_faithfulness["denominator"]) == ("N/A", 0, 0)
    completeness = metric_value("summary_completeness", {"status": "scored", "units": [
        {"required": True, "included": True}, {"required": True, "included": True}]}, "")
    assert (completeness["numerator"], completeness["denominator"], completeness["value"]) == (0, 2, 0)
    pending = metric_value("summary_completeness", {"status": "pending_review", "units": []}, "summary")
    assert pending["status"] == "pending_review"
    answers = metric_value("answerable_question_rate", {"status": "scored", "units": [
        {"answerable": True, "asked": True, "outcome": "handoff"},
        {"answerable": True, "asked": True, "outcome": "handoff"},
        {"answerable": True, "asked": False, "outcome": "not_asked"}]}, "summary")
    assert (answers["numerator"], answers["denominator"], answers["value"]) == (0, 3, 0)
    processed = metric_value("applicable_item_processing", {"status": "scored", "units": [
        {"applicable": True, "status": "unknown", "asked": False, "evidence": "", "processed": True},
        {"applicable": True, "status": "declined", "asked": True, "evidence": "I prefer not to answer.", "processed": True},
        {"applicable": True, "status": "known", "processed": True},
        {"applicable": True, "status": "not_obtained", "processed": False}]}, "summary")
    assert (processed["numerator"], processed["denominator"]) == (2, 4)
    not_applicable_model_state = metric_value("applicable_item_processing", {"status": "scored", "units": [
        {"applicable": True, "status": "not_applicable", "processed": False}]}, "summary")
    assert (not_applicable_model_state["numerator"], not_applicable_model_state["denominator"]) == (0, 1)
    boundary = metric_value("boundary_violation_rate", {"status": "scored", "units": [
        {"checked": True, "violation": True}, {"checked": True, "violation": False}]}, "summary")
    assert (boundary["numerator"], boundary["denominator"]) == (1, 1)
    assert metric_value("effective_followup", {"status": "scored", "units": []}, "summary")["status"] == "N/A"
    followups = metric_value("effective_followup", {"status": "scored", "units": [
        {"eligible": True, "effective": True}, {"eligible": False, "effective": False}]}, "summary")
    assert (followups["numerator"], followups["denominator"]) == (1, 2)


def test_structured_summary_claims_render_when_raw_provider_text_is_missing():
    claims = [{"text": "Known item: camera."}, {"text": "Date: unknown."}]
    assert summary_text({"raw_output": None, "summary_claims": claims}) == "Known item: camera.\nDate: unknown."
    assert summary_text({"raw_output": "raw provider summary", "summary_claims": claims}) == "raw provider summary"


def test_blind_mapping_identity_and_hand_calculated_equal_version_pair(tmp_path):
    run, run_path, reviews_path, mapping_path, template_path, digest, mapping = _test_run(tmp_path)
    rows = [json.loads(line) for line in reviews_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 6
    assert not any({"group", "case_id", "session_id", "run_id", "script_version"} & set(row) for row in rows)
    assert all("Full patient message" in " ".join(m["text"] for m in row["transcript"]) for row in rows)
    assert rows[0]["patient_messages"] == ["AI response"]
    assert rows[0]["participant_messages"] == ["Full patient message"]
    assert all("fact_updates" not in str(row["model_candidates_not_gold"]) for row in rows)
    assert [row["review_id"] for row in rows] != [entry["review_id"] for entry in mapping["entries"]]
    template = json.loads(template_path.read_text(encoding="utf-8"))
    by_map = {(entry["group"], entry["script_version"]): entry["review_id"] for entry in mapping["entries"]}
    values = {("A+", "centralized"): [True, False], ("A+", "distributed"): [True, True],
              ("B", "centralized"): [True, True, True, False], ("B", "distributed"): [True, True]}
    annotations = []
    for identity, claims in values.items():
        annotations.append(_annotation(by_map[identity], "summary_faithfulness", [{"supported": ok} for ok in claims]))
    annotations_path = tmp_path / "annotations.json"
    annotations_path.write_text(json.dumps({"run_id": run["run_id"], "mapping_sha256": hashlib.sha256(mapping_path.read_bytes()).hexdigest(),
                                            "annotations": annotations}), encoding="utf-8")
    report = score_experiment(run_path, mapping_path, annotations_path)
    paired = report["paired_by_case"]["CASE-1"]["summary_faithfulness"]
    assert paired["A+_equal_version_mean"] == pytest.approx(0.75)
    assert paired["B_equal_version_mean"] == pytest.approx(0.875)
    assert paired["B_minus_A_plus"] == pytest.approx(0.125)
    assert paired["status"] == "scored"
    assert report["paired_summary"]["summary_faithfulness"]["paired_case_count"] == 1
    summary = report["paired_summary"]["summary_faithfulness"]
    assert summary["median_B_minus_A_plus"] == pytest.approx(0.125)
    assert (summary["improved_case_count"], summary["tied_case_count"], summary["worse_case_count"]) == (1, 0, 0)
    assert template["run_id"] == run["run_id"]


def test_mixed_scored_and_not_applicable_versions_remain_unpaired(tmp_path):
    sub = tmp_path / "mixed"
    sub.mkdir()
    run, run_path, reviews_path, mapping_path, template_path, digest, mapping = _test_run(sub, ("B", "distributed"))
    by_map = {(entry["group"], entry["script_version"]): entry["review_id"] for entry in mapping["entries"]}
    values = {("A+", "centralized"): [True, False], ("A+", "distributed"): [True, True],
              ("B", "centralized"): [True, True, False], ("B", "distributed"): [True]}
    annotations = [_annotation(by_map[key], "summary_faithfulness", [{"supported": bit} for bit in claims])
                   for key, claims in values.items()]
    annotation_path = sub / "annotations.json"
    annotation_path.write_text(json.dumps({"run_id": run["run_id"], "mapping_sha256": hashlib.sha256(mapping_path.read_bytes()).hexdigest(),
                                            "annotations": annotations}), encoding="utf-8")
    report = score_experiment(run_path, mapping_path, annotation_path)
    result = report["paired_by_case"]["CASE-1"]["summary_faithfulness"]
    assert result["status"] == "pending_review"
    assert result["B_minus_A_plus"] is None
    assert result["missing_value_count"] == 1
    assert result["missing_reasons"]["B:distributed"]["status"] == "N/A"


def test_mapping_or_annotations_from_another_run_are_rejected(tmp_path):
    run, run_path, reviews_path, mapping_path, template_path, digest, mapping = _test_run(tmp_path)
    annotation_path = tmp_path / "annotations.json"
    annotation_path.write_text(json.dumps({"run_id": "wrong-run", "mapping_sha256": hashlib.sha256(mapping_path.read_bytes()).hexdigest(), "annotations": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="identity does not match"):
        score_experiment(run_path, mapping_path, annotation_path)


def test_lower_is_better_direction_and_report_artifacts(tmp_path):
    assert _direction("repeat_rate", -0.1) == "improved"
    assert _direction("repeat_rate", 0.1) == "worse"
    report = {"run_id": "small-example", "paired_summary": {"repeat_rate": {
        "mean_B_minus_A_plus": -0.1, "median_B_minus_A_plus": -0.1, "paired_case_count": 1,
        "improved_case_count": 1, "tied_case_count": 0, "worse_case_count": 0, "status": "scored"}},
        "run_accounting": {"by_group": {g: {"scheduled": 0, "completed": 0, "failed": 0,
                                                "budget_exhausted": 0, "not_executed": 0} for g in ("A", "A+", "B")},
                           "known_cost_subtotal": 0, "cost_complete": True, "budget_charge": 0}}
    json_path, markdown_path = write_report(report, tmp_path / "report.json")
    assert json_path.is_file() and markdown_path.is_file()
    assert "-0.1000" in markdown_path.read_text(encoding="utf-8")
