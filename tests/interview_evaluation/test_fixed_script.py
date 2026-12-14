import json
from pathlib import Path

import pytest

from clinical_warrant.bootstrap.interview import build_interview_lifecycle
from clinical_warrant.modules.interview_evaluation.dataset import load_dataset, DatasetError
from clinical_warrant.modules.interview_evaluation.fixed_script import turn_reference, validate_fixed_script
from clinical_warrant.modules.interview_evaluation.review import export_reviews
from clinical_warrant.modules.interview_evaluation.runner import run_experiment
from clinical_warrant.modules.interview_evaluation.smoke_agent import VisibleContextFakeAgent
from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput, UsageRecord

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases"
CONFIG = {"model": "offline", "max_rounds": 12, "max_calls": 40, "max_output_tokens": 4096,
          "max_attempts": 1, "time_anchor": "2026-12-08T00:00:00+08:00"}


class FixedFake(VisibleContextFakeAgent):
    def __init__(self, stop=False, fail=False):
        self.stop, self.fail = stop, fail
        self.contexts = []

    def respond(self, context):
        self.contexts.append(context)
        if self.fail and len(self.contexts) == 1:
            return AgentTurnOutput(end_reason="technical_failure", usage_records=(
                UsageRecord("bad", "extract", 1, "offline", error="ValueError",
                            parse_error="dialogue source quote must be an exact substring of its cited turn",
                            raw_output="{}"),))
        return AgentTurnOutput(patient_message="這是一段與預定腳本無關的自由回覆。", end_request=self.stop,
                               end_reason="completed" if self.stop else None)


def run(tmp_path, agent=None, **config):
    return run_experiment(PACKAGE, tmp_path / "run.json", config={**CONFIG, **config},
                          lifecycle_factory=build_interview_lifecycle, agent=agent or FixedFake())


def test_all_48_inputs_identical_and_no_matching_or_fallback(tmp_path, monkeypatch):
    def forbidden(*a, **kw):
        raise AssertionError("dynamic simulator must not run")
    monkeypatch.setattr("clinical_warrant.modules.interview_evaluation.runner.ScriptedParticipant", forbidden)
    fake = FixedFake()
    result = run(tmp_path, fake)
    assert len(result["schedule"]) == 48 and result["status"] == "completed"
    cases = {c["case_id"]: c for c in load_dataset(PACKAGE)["cases"]}
    assert {(t["case_id"], t["group"], t["script_version"]) for t in result["schedule"]} == {
        (f"DEV-{n:03}", group, version) for n in range(1, 9)
        for group in ("A", "A+", "B") for version in ("centralized", "distributed")
    }
    for task in result["schedule"]:
        planned = cases[task["case_id"]]["script"]["versions"][task["script_version"]]["fixed_messages"]
        actual = [m["text"] for m in task["messages"] if m["role"] == "user"]
        assert actual == [s["text"] for s in planned]
        assert task["disclosure_complete"] and task["interview_completed"]
        assert task["fixed_script_information_completion_rate"] == 1
        assert task["summary_status"] == "succeeded"
    assert all(not hasattr(c, "profile") and not hasattr(c, "script") for c in fake.contexts)
    # Prefix-only contexts: the first distributed DEV-005 model call cannot see the correction.
    context = next(c for c in fake.contexts if c.initial_metadata["anonymous_id"] == "DEV-005"
                   and c.messages[1].text.startswith("我想來篩檢") and len(c.messages) == 2)
    assert "10月10日" not in "".join(m.text for m in context.messages)


def test_correction_and_two_events_reference():
    cases = {c["case_id"]: c for c in load_dataset(PACKAGE)["cases"]}
    script = cases["DEV-005"]["script"]
    before = turn_reference(script, "centralized", 1)
    after = turn_reference(script, "centralized", 2)
    assert before["known_facts"]["d5_wrong"]["status"] == "known"
    assert "d5_correct" in before["not_yet_disclosed"]
    assert after["known_facts"]["d5_wrong"]["status"] == "superseded"
    assert after["known_facts"]["d5_correct"]["value"] == "2026-10-10"
    partial = turn_reference(cases["DEV-007"]["script"], "distributed", 1)
    assert partial["known_facts"]["d7_motive"]["partially_disclosed"]
    assert "抗HIV" not in partial["known_facts"]["d7_motive"]["value"]
    assert "d7_hiv_med" not in partial["known_facts"]
    for version in ("centralized", "distributed"):
        events = turn_reference(cases["DEV-006"]["script"], version, 99)["known_facts"]
        assert events["d6_e1_condom"]["value"] is True
        assert events["d6_e2_condom"]["value"] is False
        assert events["d6_e1_role"]["value"] == "插入方"
        assert events["d6_e2_role"]["value"] == "被插入方"


def test_early_end_does_not_inject_unseen_messages(tmp_path):
    result = run(tmp_path, FixedFake(stop=True))
    for task in result["schedule"]:
        assert len([m for m in task["messages"] if m["role"] == "user"]) == 1
        assert task["early_termination"] and not task["interview_completed"]
        assert not task["disclosure_complete"]
        assert task["failure_category"] == "early_termination"
    export_reviews(tmp_path / "run.json", tmp_path / "early.jsonl", reference_dataset=PACKAGE)
    references = [json.loads(s) for s in (tmp_path / "early.jsonl.references.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any("d5_correct" in r["fixed_script"]["summary_unrevealed_fact_ids"] for r in references)


def test_failed_model_output_continues_and_no_summary_call(tmp_path):
    result = run(tmp_path, FixedFake(fail=True))
    failed, *rest = result["schedule"]
    assert failed["failure_category"] == "evidence_validation_failure"
    assert failed["summary_status"] == "failed" and "final_output" not in failed
    assert all(t["summary_status"] == "succeeded" for t in rest)


def test_budget_censor_export_all_48_with_missing_status(tmp_path):
    result = run(tmp_path, total_calls_budget=1)
    assert result["schedule"][0]["status"] == "budget_exhausted"
    assert all(t["status"] == "skipped_budget" for t in result["schedule"][1:])
    export_reviews(tmp_path / "run.json", tmp_path / "budget.jsonl", reference_dataset=PACKAGE)
    rows = [json.loads(s) for s in (tmp_path / "budget.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 48 and sum(not row["transcript"] for row in rows) == 47
    assert all("execution_state" in r and "group" not in r for r in rows)


def test_export_packet_pending_core_and_na_effective_followup(tmp_path):
    from scripts.package_interview_review import _validate_sources
    from clinical_warrant.modules.interview_evaluation.scoring import score_experiment
    run(tmp_path)
    reviews, mapping, annotations = export_reviews(tmp_path / "run.json", tmp_path / "reviews.jsonl", reference_dataset=PACKAGE)
    template = json.loads(annotations.read_text(encoding="utf-8"))["annotations"]
    assert sum(a["status"] == "N/A" for a in template) == 48
    assert all(a["status"] == "pending_review" for a in template if a["metric"] != "effective_followup")
    report = score_experiment(tmp_path / "run.json", mapping, annotations)
    assert report["paired_summary"]["effective_followup"]["status"] == "N/A"
    # The packet contract is 24 rows. Exercise both halves of the same v4 run.
    for start in (1, 5):
        packet, packet_mapping, pending = export_reviews(
            tmp_path / "run.json", tmp_path / f"packet-{start}.jsonl",
            case_ids=[f"DEV-{n:03}" for n in range(start, start + 4)], reference_dataset=PACKAGE)
        rows, refs = _validate_sources(packet, pending, Path(str(packet) + ".references.jsonl"),
                                      Path(str(packet) + ".provenance.json"), packet_mapping)
        assert len(rows) == len(refs) == 24
        assert all(r["fixed_script"]["observed_turns"] for r in refs)
        assert all("group" not in r and "script_version" not in r for r in refs)


def test_tampered_fixed_text_and_reordered_correction_rejected():
    from copy import deepcopy
    script = deepcopy(next(c for c in load_dataset(PACKAGE)["cases"] if c["case_id"] == "DEV-005")["script"])
    script["versions"]["centralized"]["fixed_messages"][1]["text"] += "新增背景"
    with pytest.raises(ValueError, match="differ from source"):
        validate_fixed_script(script, "DEV-005")
    script["versions"]["centralized"]["fixed_messages"][1]["text"] = script["versions"]["centralized"]["spontaneous_events"][0]["patient_message"]
    script["versions"]["centralized"]["fixed_messages"].reverse()
    with pytest.raises(ValueError):
        validate_fixed_script(script, "DEV-005")
