import json
from pathlib import Path

import pytest

from clinical_warrant.bootstrap.interview import build_interview_lifecycle
from clinical_warrant.modules.interview_evaluation.dataset import load_dataset
from clinical_warrant.modules.interview_evaluation import runner as runner_module
from clinical_warrant.modules.interview_evaluation.runner import run_experiment
from clinical_warrant.modules.interview_evaluation.review import export_reviews
from clinical_warrant.modules.interview_evaluation.scoring import score_experiment
from clinical_warrant.modules.interview_evaluation.reporting import write_report
from clinical_warrant.modules.interview_evaluation.scoring import metric_value
from clinical_warrant.modules.interview_evaluation.smoke_agent import VisibleContextFakeAgent


ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212"
V4_PACKAGE = ROOT / "evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases"


def _load_current_package():
    dataset = load_dataset(PACKAGE)
    v4 = load_dataset(V4_PACKAGE)
    assert dataset["manifest_sha256"] == v4["manifest"]["source_manifest_sha256"]
    return dataset


def test_unclarified_important_information_metric_uses_only_human_units():
    annotation = {"status": "scored", "units": [
        {"important": True, "needs_clarification": True, "clarified": False},
        {"important": True, "needs_clarification": True, "clarified": True},
        {"important": True, "needs_clarification": False},
        {"important": False},
    ]}
    assert metric_value("unclarified_important_information_rate", annotation, "") == {
        "numerator": 1, "denominator": 2, "status": "scored", "value": 0.5, "reason": None}
    assert metric_value("unclarified_important_information_rate", None, "") ["status"] == "pending_review"
    assert metric_value("unclarified_important_information_rate", {"status": "scored", "units": [
        {"important": True, "needs_clarification": False},
    ]}, "") ["status"] == "N/A"


class CapturingVisibleAgent(VisibleContextFakeAgent):
    def __init__(self, private_strings):
        super().__init__()
        self.private_strings = private_strings
        self.context_count = 0

    def _check(self, context):
        self.context_count += 1
        serialized = json.dumps({"metadata": context.initial_metadata,
            "messages": [{"role": m.role, "text": m.text} for m in context.messages],
            "policy": context.task_policy, "knowledge": context.knowledge_bundle}, ensure_ascii=False)
        visible = "\n".join(m.text for m in context.messages if m.role == "user")
        assert "source_private" not in serialized
        assert "spontaneous_events" not in serialized
        assert "hidden_profile" not in serialized
        assert "patient_response_catalog" not in serialized
        for value in self.private_strings:
            assert value not in serialized or value in visible

    def respond(self, context):
        self._check(context)
        return super().respond(context)

    def finalize(self, context, end_reason):
        self._check(context)
        return super().finalize(context, end_reason)


def _private_strings(dataset):
    values = set()
    def visit(value):
        if isinstance(value, str) and len(value) >= 12:
            values.add(value)
        elif isinstance(value, dict):
            for item in value.values():
                visit(item)
        elif isinstance(value, list):
            for item in value:
                visit(item)
    for case in dataset["cases"]:
        visit(case["profile"])
        visit(case["reference_spec"])
        visit(case["script"].get("facts", {}))
    return {value for value in values if len(value) >= 30 and any(mark in value for mark in ("。", "？", "！"))}


def test_v2_development_smoke_runs_all_48_sessions_and_keeps_hidden_inputs_out_of_context(tmp_path):
    dataset = _load_current_package()
    agent = CapturingVisibleAgent(_private_strings(dataset))
    config = {"model": "offline-fake", "max_rounds": 12, "max_calls": 40,
              "max_output_tokens": 2048, "time_anchor": dataset["manifest"]["time_anchor"],
              "max_attempts": 1, "mode": "mock"}
    output = tmp_path / "development-48.json"
    run = run_experiment(PACKAGE, output, config=config,
                         lifecycle_factory=build_interview_lifecycle, dry_run=True, agent=agent)

    assert len(run["schedule"]) == 48
    assert run["dataset_kind"] == "development"
    assert run["validation_purpose"] == "development_integration"
    assert run["status"] == "completed"
    assert all(task["status"] == "completed" and task["summary_status"] == "succeeded" for task in run["schedule"])
    assert all(task["model_calls"] == 0 and task["logical_calls"] > 0 for task in run["schedule"])
    assert all(task["elapsed_ms"] >= 0 and task["rounds_used"] > 0 for task in run["schedule"])
    assert all(task["usage_available"] is False and task["estimated_cost"] is None for task in run["schedule"])
    assert run["model_calls"] == 0 and run["logical_calls"] > 0
    assert agent.context_count > 48
    assert len({m["turn_id"] for task in run["schedule"] for m in task["messages"]}) == sum(
        len(task["messages"]) for task in run["schedule"])

    d5 = [task for task in run["schedule"] if task["case_id"] == "DEV-005"]
    d8 = [task for task in run["schedule"] if task["case_id"] == "DEV-008"]
    assert len(d5) == len(d8) == 6
    assert {task["variant_id"] for task in d5} == {"DEV-005-concentrated", "DEV-005-distributed"}
    for task in d5:
        correction = next(row for row in task["private_ledger"] if row.get("outcome") == "spontaneous_reveal")
        assert correction["source_event_id"] == "D5-CORR"
        assert correction["turn_id"] in {m["turn_id"] for m in task["messages"] if m["role"] == "user"}
    for task in d8:
        if task["script_version"] == "distributed":
            reveal = next(row for row in task["private_ledger"] if row.get("outcome") == "spontaneous_reveal")
            assert reveal["round_index"] == 1
    assert {group: sum(task["group"] == group for task in run["schedule"]) for group in ("A", "A+", "B")} == {
        "A": 16, "A+": 16, "B": 16}
    assert {task["script_version"] for task in run["schedule"]} == {"centralized", "distributed"}
    assert run["config"] == config
    d6 = [task for task in run["schedule"] if task["case_id"] == "DEV-006"]
    d3 = [task for task in run["schedule"] if task["case_id"] == "DEV-003"]
    d4 = [task for task in run["schedule"] if task["case_id"] == "DEV-004"]
    d7 = [task for task in run["schedule"] if task["case_id"] == "DEV-007"]
    for task in d6:
        outcomes = {row.get("target") for row in task["private_ledger"] if row.get("outcome") == "revealed"}
        assert {"event1_condom", "event2_condom", "event1_role", "event2_role"} <= outcomes
        assert task["private_simulator_final_state"]["fact_status"]["d6_e1_condom"] == "known"
        assert task["private_simulator_final_state"]["fact_status"]["d6_e2_condom"] == "known"
    for task in d3:
        assert task["private_simulator_final_state"]["fact_status"]["d3_last"] == "unknown"
        assert any(row.get("source_fact_status", {}).get("d3_last") == "unknown" for row in task["private_ledger"])
    for task in d4:
        assert task["private_simulator_final_state"]["fact_status"]["d4_role"] == "declined"
        assert any(row.get("source_fact_status", {}).get("d4_role") == "declined" for row in task["private_ledger"])
    for task in d7:
        state = task["private_simulator_final_state"]["fact_status"]
        assert state["d7_hiv_med"] == state["d7_antifungal"] == "unknown"
        assert {"hiv_medication", "antifungal_medication", "medication_label"} <= {
            row.get("target") for row in task["private_ledger"] if row.get("outcome") == "revealed"}
        assert all(any(row.get("source_fact_status", {}).get(fact) == status
                       for row in task["private_ledger"])
                   for fact, status in (("d7_hiv_med", "unknown"), ("d7_antifungal", "unknown"), ("d7_photo", "known")))
    for task in run["schedule"]:
        user_ids = {m["turn_id"] for m in task["messages"] if m["role"] == "user"}
        assistant_ids = {m["turn_id"] for m in task["messages"] if m["role"] == "assistant"}
        for disclosure in (row for round_row in task["round_records"]
                           for row in round_row["private_simulator_disclosure_changes"]):
            if disclosure.get("outcome") in {"revealed", "spontaneous_reveal"}:
                assert disclosure["turn_id"] in user_ids
                if disclosure.get("question_turn_id"):
                    assert disclosure["question_turn_id"] in assistant_ids
    with pytest.raises(FileExistsError):
        run_experiment(PACKAGE, output, config=config,
                       lifecycle_factory=build_interview_lifecycle, dry_run=True, agent=agent)


def test_v2_development_case_filter_schedules_only_one_case(tmp_path):
    package = _load_current_package()
    config = {"model": "offline-fake", "max_rounds": 12, "max_calls": 40,
              "max_output_tokens": 2048, "time_anchor": package["manifest"]["time_anchor"],
              "max_attempts": 1, "mode": "mock"}
    run = run_experiment(PACKAGE, tmp_path / "d5.json", config=config,
                         lifecycle_factory=build_interview_lifecycle, case_id="DEV-005",
                         dry_run=True, agent=VisibleContextFakeAgent())
    assert len(run["schedule"]) == 6
    assert {task["case_id"] for task in run["schedule"]} == {"DEV-005"}
    with pytest.raises(ValueError, match="case_id not found"):
        run_experiment(PACKAGE, tmp_path / "missing.json", config=config,
                       lifecycle_factory=build_interview_lifecycle, case_id="DEV-999", dry_run=True)


def test_factory_failure_keeps_elapsed_unknown_calls_and_can_be_reviewed(tmp_path):
    dataset = _load_current_package()
    config = {"model": "offline-fake", "max_rounds": 12, "max_calls": 40,
              "max_output_tokens": 2048, "time_anchor": dataset["manifest"]["time_anchor"],
              "max_attempts": 1, "mode": "mock"}

    def failed_factory(*args, **kwargs):
        raise RuntimeError("factory unavailable")

    run_path = tmp_path / "factory-failure.json"
    run = run_experiment(PACKAGE, run_path, config=config, lifecycle_factory=failed_factory,
                         dry_run=True, case_id="DEV-001")
    assert run["status"] == "failed"
    assert run["schedule"][0]["status"] == "failed" and run["schedule"][0]["elapsed_ms"] >= 0
    assert all(task["status"] == "skipped_engineering_error" for task in run["schedule"][1:])
    assert run["schedule"][0]["logical_calls"] is None and run["schedule"][0]["model_calls"] is None
    assert all(task["logical_calls"] == task["model_calls"] == 0 for task in run["schedule"][1:])
    review_path, mapping_path, annotation_path = export_reviews(run_path, tmp_path / "failed-review.jsonl")
    report = score_experiment(run_path, mapping_path, annotation_path)
    assert report["per_session"][0]["run_status"] == "failed"
    assert all(item["run_status"] == "skipped_engineering_error" for item in report["per_session"][1:])
    report_json, report_markdown = write_report(report, tmp_path / "failed-report.json")
    assert report_json.exists() and report_markdown.exists()


@pytest.mark.parametrize("private_key", ["hidden_profile", "source_private"])
def test_private_public_data_rejected_before_agent_call(tmp_path, monkeypatch, private_key):
    dataset = _load_current_package()
    dataset["task_policy"] = {"public": {private_key: {"must_not_escape": True}}}
    monkeypatch.setattr(runner_module, "load_dataset", lambda _: dataset)

    class NeverCalledAgent:
        def respond(self, context):
            raise AssertionError("agent must not receive private task data")

        def finalize(self, context, end_reason):
            raise AssertionError("agent must not receive private task data")

    run = run_experiment(PACKAGE, tmp_path / f"private-{private_key}.json",
                         config={"model": "offline-fake", "max_rounds": 12, "max_calls": 40,
                                 "max_output_tokens": 2048, "time_anchor": dataset["manifest"]["time_anchor"],
                                 "max_attempts": 1, "mode": "mock"},
                         lifecycle_factory=build_interview_lifecycle, dry_run=True,
                         case_id="DEV-001", agent=NeverCalledAgent())
    assert run["status"] == "failed"
    assert "private field" in run["schedule"][0]["error"]
    assert all(task["status"] == "skipped_engineering_error" for task in run["schedule"][1:])
    assert run["schedule"][0]["logical_calls"] is None and run["schedule"][0]["model_calls"] is None
    assert all(task["logical_calls"] == task["model_calls"] == 0 for task in run["schedule"][1:])
