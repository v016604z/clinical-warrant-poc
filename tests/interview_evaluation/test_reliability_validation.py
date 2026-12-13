"""Existing schedule subsets and failure handoffs use the shared runner."""
import json
from pathlib import Path

import pytest

from clinical_warrant.bootstrap.interview import build_interview_lifecycle
from clinical_warrant.modules.interview_evaluation.runner import run_experiment
from clinical_warrant.modules.interview_evaluation.summary import summary_text
from clinical_warrant.modules.interview.infrastructure.model_agent import ModelInterviewAgent
from clinical_warrant.modules.interview.application.lifecycle import Lifecycle
from clinical_warrant.shared.domain.interview_contracts import Group


ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "evaluation/interview/development/dev_hiv_interview_v3_fixed_script_20261213"
CONFIG = {"model": "offline", "max_rounds": 7, "max_calls": 66, "max_output_tokens": 4096,
          "max_attempts": 3, "time_anchor": "2026-12-08T00:00:00+08:00"}


def test_single_condition_filters_preserve_original_script_and_record_selection(tmp_path):
    result = run_experiment(PACKAGE, tmp_path / "selected.json", config=CONFIG,
        lifecycle_factory=build_interview_lifecycle, case_id="DEV-005", group=Group.B, script_version="distributed")
    assert len(result["schedule"]) == 1
    task = result["schedule"][0]
    assert (task["case_id"], task["group"], task["script_version"]) == ("DEV-005", "B", "distributed")
    assert result["selection_filter"] == {"case_id": "DEV-005", "group": "B", "script_version": "distributed"}
    assert task["model_calls"] == 0 and task["disclosure_complete"]
    full_case = run_experiment(PACKAGE, tmp_path / "case.json", config=CONFIG,
        lifecycle_factory=build_interview_lifecycle, case_id="DEV-005")
    assert len(full_case["schedule"]) == 6
    assert {(item["group"], item["script_version"]) for item in full_case["schedule"]} == {
        (group, version) for group in ("A", "A+", "B") for version in ("centralized", "distributed")}


@pytest.mark.parametrize("filters", [{"group": "unknown"}, {"script_version": "unknown"}])
def test_invalid_or_empty_filter_selection_fails_before_creating_output(tmp_path, filters):
    output = tmp_path / "invalid.json"
    with pytest.raises(ValueError):
        run_experiment(PACKAGE, output, config=CONFIG, lifecycle_factory=build_interview_lifecycle, **filters)
    assert not output.exists()


def test_runner_stage_exhaustion_stops_later_script_disclosures_and_never_calls_finalize(tmp_path):
    calls = []
    class BadAdapter:
        def create_structured_response(self, **request):
            calls.append(request["schema_name"])
            return "prefix followed by invalid JSON"
    def factory(group, **kwargs):
        return Lifecycle(ModelInterviewAgent(group, adapter=BadAdapter(), config=kwargs["config"]),
            kwargs["config"], cost_guard=kwargs["cost_guard"], cost_recorder=kwargs["cost_recorder"])
    result = run_experiment(PACKAGE, tmp_path / "failed.json", config=CONFIG,
        lifecycle_factory=factory, case_id="DEV-006", group="B", script_version="distributed")
    task = result["schedule"][0]
    assert calls == ["interview_extract"] * 3
    assert sum(message["role"] == "user" for message in task["messages"]) == 1
    assert not task["disclosure_complete"] and task["summary_status"] == "failed"
    assert task.get("final_output") is None and summary_text(task.get("final_output") or {}) == ""
    assert task["failure_handoff"]["kind"] == "partial_handoff"
    assert task["failure_handoff"]["original_failure"]["stage"] == task["failure_stage"] == "extract"
    assert task["status"] == "failed" and len(task["usage_records"]) == 3


def test_five_sidecar_conditions_have_exact_dry_run_schedules_and_zero_model_calls(tmp_path):
    plan = json.loads((ROOT / "evaluation/interview/plans/reliability-validation-five.json").read_text(encoding="utf-8"))
    assert [(item["case_id"], item["group"]) for item in plan["entries"]] == [
        ("DEV-006", "B"), ("DEV-005", "B"), ("DEV-007", "B"), ("DEV-005", "A"), ("DEV-006", "A")]
    assert sum(item["max_calls"] for item in plan["entries"]) == 225
    for index, entry in enumerate(plan["entries"]):
        config = json.loads((ROOT / entry["config_path"]).read_text(encoding="utf-8"))
        assert config["max_attempts"] == 3 and config["max_calls"] == entry["max_calls"]
        run = run_experiment(ROOT / plan["dataset_path"], tmp_path / f"dry-{index}.json", config=config,
            lifecycle_factory=build_interview_lifecycle, case_id=entry["case_id"], group=entry["group"],
            script_version=entry["script_version"])
        assert len(run["schedule"]) == 1 and run["schedule"][0]["model_calls"] == 0
        assert run["schedule"][0]["disclosure_complete"]
