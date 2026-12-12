import hashlib
import json
import shutil
from pathlib import Path

import pytest

from clinical_warrant.modules.interview_evaluation.review import export_reviews, load_review_identity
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
    assert not Path(str(reviews_path) + ".references.jsonl").exists()
    assert not Path(str(reviews_path) + ".provenance.json").exists()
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


def test_case_subset_exports_balanced_blind_rows_and_pending_annotations(tmp_path):
    schedule = []
    for case_id in ("DEV-003", "DEV-005", "DEV-006", "DEV-007", "DEV-008"):
        for group in ("A", "A+", "B"):
            for version in ("centralized", "distributed"):
                schedule.append({"case_id": case_id, "repetition": 1, "group": group,
                    "script_version": version, "session_id": f"{case_id}-{group}-{version}",
                    "status": "failed", "summary_status": "failed", "messages": [
                        {"role": "user", "text": f"visible {case_id}", "round_index": 1}],
                    "initial_metadata": {"self_gender": "未提供", "version": f"SECRET-{group}-{version}"},
                    "final_output": {"raw_output": None}})
    run_path = tmp_path / "formal.json"
    run_path.write_text(json.dumps({"run_id": "formal-1", "schedule": schedule}), encoding="utf-8")
    review_path, mapping_path, annotation_path = export_reviews(
        run_path, tmp_path / "subset.jsonl", case_ids=["DEV-003", "DEV-005", "DEV-006", "DEV-007"])
    rows = [json.loads(line) for line in review_path.read_text(encoding="utf-8").splitlines()]
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    template = json.loads(annotation_path.read_text(encoding="utf-8"))
    assert len(rows) == mapping["entry_count"] == 24
    assert len(template["annotations"]) == 240
    assert {row["summary_status"] for row in rows} == {"failed"}
    assert all("version" not in row["public_metadata"] for row in rows)
    assert all("SECRET-" not in json.dumps(row) for row in rows)
    assert not any({"case_id", "group", "session_id", "script_version"} & set(row) for row in rows)
    by_case = {}
    for entry in mapping["entries"]:
        by_case.setdefault(entry["case_id"], set()).add((entry["group"], entry["script_version"]))
    expected = {(group, version) for group in ("A", "A+", "B")
                for version in ("centralized", "distributed")}
    assert set(by_case) == {"DEV-003", "DEV-005", "DEV-006", "DEV-007"}
    assert all(conditions == expected for conditions in by_case.values())
    assert all(row["status"] == "pending_review" and row["numerator"] is None
               and row["denominator"] is None and row["units"] == [] for row in template["annotations"])


@pytest.mark.parametrize("case_ids, message", [
    (["DEV-003", "DEV-003"], "unique"),
    (["DEV-999"], "not found"),
])
def test_subset_rejects_duplicate_and_unknown_case_ids(tmp_path, case_ids, message):
    _, run_path, *_ = _test_run(tmp_path)
    with pytest.raises(ValueError, match=message):
        export_reviews(run_path, tmp_path / "bad.jsonl", case_ids=case_ids)
    assert not (tmp_path / "bad.jsonl").exists()


def test_subset_rejects_missing_condition_and_missing_visible_dialogue(tmp_path):
    _, run_path, *_ = _test_run(tmp_path)
    run = json.loads(run_path.read_text(encoding="utf-8"))
    run["schedule"].pop()
    incomplete_path = tmp_path / "incomplete.json"
    incomplete_path.write_text(json.dumps(run), encoding="utf-8")
    with pytest.raises(ValueError, match="each group × variant"):
        export_reviews(incomplete_path, tmp_path / "incomplete-review.jsonl", case_ids=["CASE-1"])
    assert not (tmp_path / "incomplete-review.jsonl").exists()

    run["schedule"] = json.loads(run_path.read_text(encoding="utf-8"))["schedule"]
    run["schedule"][0]["messages"] = []
    no_dialogue_path = tmp_path / "no-dialogue.json"
    no_dialogue_path.write_text(json.dumps(run), encoding="utf-8")
    with pytest.raises(ValueError, match="no visible messages"):
        export_reviews(no_dialogue_path, tmp_path / "no-dialogue-review.jsonl", case_ids=["CASE-1"])


def _fake_reference_package(tmp_path, status="researcher_provisional_not_clinician_gold"):
    package = tmp_path / "reference-package"
    shutil.copytree(Path(__file__).resolve().parents[2] / "tests/fixtures/interview_engineering", package)
    reference_path = package / "reference.json"
    reference = json.loads(reference_path.read_text(encoding="utf-8"))
    reference.update({"case_id": "ENG-001", "reference_status": status,
        "source_private": {
            "profile_secret": "PRIVATE_PROFILE_SENTINEL",
            "review_reference": {
                "case_id": "ENG-001", "dataset_kind": "engineering", "schema_version": "dev-cases/1.0",
                "reference_status": status, "clinical_review_required": True,
                "required_if_revealed": ["fact-a"],
                "disallowed_inferences_or_claims": ["Never infer unseen facts."],
                "handoff_expectation": "Escalate uncertain care decisions.",
                "completion_expectation": "Complete only applicable interview items.",
                "relevant_knowledge_topics_for_source_review": [],
                "scoring_reminders": ["Judge from visible dialogue."],
                "unknown_private_field": "UNKNOWN_FIELD_SENTINEL",
            },
        },
        "labels": {"secret": "B_STATE_SENTINEL"}})
    reference_path.write_text(json.dumps(reference, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest_path = package / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["reference.json"]["sha256"] = hashlib.sha256(reference_path.read_bytes()).hexdigest()
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return package, hashlib.sha256(manifest_path.read_bytes()).hexdigest(), reference_path


def test_optional_reference_sidecar_projects_locked_criteria_and_keeps_mapping_private(tmp_path):
    package, manifest_hash, source_reference = _fake_reference_package(tmp_path)
    schedule = []
    for group in ("A", "A+", "B"):
        for version in ("centralized", "distributed"):
            schedule.append({"case_id": "ENG-001", "repetition": 1, "group": group,
                "script_version": version, "session_id": f"ENG-001-{group}-{version}",
                "status": "completed", "summary_status": "succeeded", "messages": [
                    {"role": "user", "text": "Visible evidence only.", "round_index": 1}],
                "initial_metadata": {"anonymous_id": "ENG-001", "self_gender": "unspecified",
                                     "version": f"SECRET-{group}-{version}"},
                "final_output": {"raw_output": "Participant ID: ENG-001; SUMMARY_CANDIDATE_SENTINEL"},
                "outputs": [{"summary_claims": [{"text": "SUMMARY_CANDIDATE_SENTINEL"}]}]})
    run_path = tmp_path / "run-with-references.json"
    run_path.write_text(json.dumps({"run_id": "run-with-refs", "versions": {"manifest_sha256": manifest_hash},
                                   "schedule": schedule}), encoding="utf-8")
    review_path, mapping_path, template_path = export_reviews(
        run_path, tmp_path / "packet.jsonl", case_ids=["ENG-001"], reference_dataset=package)
    references_path = Path(str(review_path) + ".references.jsonl")
    provenance_path = Path(str(review_path) + ".provenance.json")
    rows = [json.loads(line) for line in review_path.read_text(encoding="utf-8").splitlines()]
    references = [json.loads(line) for line in references_path.read_text(encoding="utf-8").splitlines()]
    mapping = json.loads(mapping_path.read_text(encoding="utf-8"))
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    template = json.loads(template_path.read_text(encoding="utf-8"))
    assert len(rows) == len(references) == 6
    assert {row["review_id"] for row in rows} == {row["review_id"] for row in references}
    forbidden_keys = {"case_id", "group", "script_version", "variant", "session_id", "mapping"}
    assert all(not forbidden_keys.intersection(row) for row in rows + references)
    assert all("version" not in row["public_metadata"] for row in rows)
    assert all(row["public_metadata"]["anonymous_id"] == "ENG-001" for row in rows)
    assert all("Participant ID: ENG-001" in row["ai_summary_raw"] for row in rows)
    serialized_refs = json.dumps(references, ensure_ascii=False)
    for sentinel in ("ENG-001", "PRIVATE_PROFILE_SENTINEL", "UNKNOWN_FIELD_SENTINEL", "B_STATE_SENTINEL", "SUMMARY_CANDIDATE_SENTINEL", "SECRET-"):
        assert sentinel not in serialized_refs
    assert all(row["reference_status"] == "researcher_provisional_not_clinician_gold"
               and row["clinical_review_required"] is True and row["clinical_review_status"] == "pending"
               for row in references)
    assert all(row["criteria"]["required_if_revealed"] == ["fact-a"] for row in references)
    assert all(row["reference_sha256"] == hashlib.sha256(source_reference.read_bytes()).hexdigest()
               for row in references)
    assert all(entry["case_id"] == "ENG-001" and entry["group"] in {"A", "A+", "B"}
               for entry in mapping["entries"])
    assert all(item["status"] == "pending_review" for item in template["annotations"])
    _, _, identities = load_review_identity(run_path, mapping_path, template_path)
    assert set(identities) == {row["review_id"] for row in rows}
    assert provenance["run_sha256"] == hashlib.sha256(run_path.read_bytes()).hexdigest()
    assert provenance["dataset_manifest_sha256"] == manifest_hash
    assert provenance["artifacts"][references_path.name] == hashlib.sha256(references_path.read_bytes()).hexdigest()
    assert provenance["artifacts"][mapping_path.name] == hashlib.sha256(mapping_path.read_bytes()).hexdigest()


@pytest.mark.parametrize("case_id,status,expected_error", [
    ("UNKNOWN", "researcher_provisional_not_clinician_gold", "missing selected case"),
    ("ENG-001", "unreviewed", "status or identity is invalid"),
    ("ENG-001", "researcher_provisional_not_clinician_gold", "no source_private.review_reference"),
])
def test_reference_sidecar_rejects_missing_case_or_invalid_status(tmp_path, case_id, status, expected_error):
    package, manifest_hash, reference_path = _fake_reference_package(tmp_path, status=status)
    if expected_error.startswith("no source_private"):
        reference = json.loads(reference_path.read_text(encoding="utf-8"))
        reference["source_private"].pop("review_reference")
        reference_path.write_text(json.dumps(reference, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest_path = package / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["files"]["reference.json"]["sha256"] = hashlib.sha256(reference_path.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    schedule = [{"case_id": case_id, "repetition": 1, "group": group, "script_version": version,
                 "session_id": f"{case_id}-{group}-{version}", "status": "completed",
                 "messages": [{"role": "user", "text": "Visible.", "round_index": 1}]}
                for group in ("A", "A+", "B") for version in ("centralized", "distributed")]
    run_path = tmp_path / f"{case_id}-run.json"
    run_path.write_text(json.dumps({"run_id": "reference-error", "versions": {"manifest_sha256": manifest_hash},
                                   "schedule": schedule}), encoding="utf-8")
    with pytest.raises(ValueError, match=expected_error):
        export_reviews(run_path, tmp_path / f"{case_id}-review.jsonl", case_ids=[case_id], reference_dataset=package)
    assert not (tmp_path / f"{case_id}-review.jsonl").exists()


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
