import json
from pathlib import Path

import pytest

from clinical_warrant.modules.interview_evaluation.runner import run_experiment
from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput, Group, QuestionUnit, UsageRecord


FIXTURE = Path(__file__).parents[1] / "fixtures" / "interview_engineering"
CONFIG = {"model": "fake", "max_rounds": 1, "max_calls": 4, "max_output_tokens": 256,
          "time_anchor": "2026-12-08T00:00:00+08:00", "max_attempts": 2, "total_calls_budget": 4,
          "max_attempt_cost": 0.01, "total_cost_budget": 1.0}


class FakeLifecycle:
    def __init__(self, group, config, cost_guard, cost_recorder, context_seen):
        self.group, self.max_calls, self.max_rounds = group, config.max_calls, config.max_rounds
        self.calls_used = self.rounds_used = 0
        self.guard, self.recorder, self.context_seen = cost_guard, cost_recorder, context_seen

    def _attempt(self, purpose):
        if not self.guard(purpose, 1):
            return False
        self.calls_used += 1
        usage = UsageRecord(f"{self.group.value}-{self.calls_used}", purpose, 1, "fake", 5, 3, 8, 2.0, cost=0.001)
        self.recorder(usage)
        return True

    def step(self, context):
        self.context_seen.append(context)
        self._attempt("respond")
        self.rounds_used += 1
        prompt = "Which item would you like to borrow?"
        return AgentTurnOutput(patient_message=prompt, question_units=(QuestionUnit(prompt, "item", {"public_label": "First item"}),))

    def should_finalize(self, output):
        return "round_limit"

    def finalize(self, context, end_reason):
        self._attempt("finalize")
        return AgentTurnOutput(raw_output="fake summary")


def test_runner_schedules_every_group_and_version_blinds_context_and_keeps_budget_skips(tmp_path):
    contexts = []

    def factory(group, *, config, cost_guard, cost_recorder, **kwargs):
        return FakeLifecycle(group, config, cost_guard, cost_recorder, contexts)

    out = tmp_path / "new-run.json"
    run = run_experiment(FIXTURE, out, config=CONFIG, lifecycle_factory=factory, dry_run=False)
    assert len(run["schedule"]) == 6
    assert {(x["group"], x["script_version"]) for x in run["schedule"]} == {
        (g, v) for g in ("A", "A+", "B") for v in ("centralized", "distributed")
    }
    assert run["calls_reserved"] == 4
    assert sum(x["status"] == "skipped_budget" for x in run["schedule"]) == 3
    assert sum(x["status"] == "budget_exhausted" for x in run["schedule"]) == 1
    assert run["cost_complete"] is True
    assert run["known_cost_subtotal"] == pytest.approx(0.004)
    assert all(x["summary_status"] == "succeeded" for x in run["schedule"] if x["status"] == "completed")
    assert next(x for x in run["schedule"] if x["status"] == "budget_exhausted")["summary_status"] == "failed_budget"
    for context in contexts:
        serialized = json.dumps({"metadata": context.initial_metadata, "messages": [m.text for m in context.messages],
                                 "policy": context.task_policy, "knowledge": context.knowledge_bundle}, ensure_ascii=False)
        assert "PROFILE_ONLY_SENTINEL" not in serialized
        assert "HIDDEN_PROFILE_OPENING_SENTINEL" not in serialized
        assert not any("reference" in str(key).casefold() for key in context.knowledge_bundle)
        assert context.initial_metadata == {"anonymous_id": "ENG-001", "self_gender": "unspecified",
                                            "version": "engineering-metadata-v1"}
    visible = run["schedule"][0]["visible_transcript"]
    assert any("Friday" in message["text"] and "Thursday" in message["text"] for message in visible)
    assert run["schedule"][0]["private_ledger"][0]["version"] == "centralized"
    latest_answer = next(row for row in reversed(run["schedule"][0]["private_ledger"])
                         if row.get("outcome") == "revealed")
    assert latest_answer["turn_id"].endswith("user-1-1")
    assert latest_answer["question_turn_id"].endswith("assistant-1")
    assert run["schedule"][0]["usage_records"][0]["purpose"] == "respond"
    with pytest.raises(FileExistsError):
        run_experiment(FIXTURE, out, config=CONFIG, lifecycle_factory=factory, dry_run=False)


def test_runner_rejects_secrets_in_config_before_creating_run(tmp_path):
    config = {**CONFIG, "api_key": "never-save-this"}
    with pytest.raises(ValueError, match="unsupported run config"):
        run_experiment(FIXTURE, tmp_path / "run.json", config=config)
    assert not (tmp_path / "run.json").exists()


@pytest.mark.parametrize("field,value", [("total_cost_budget", float("nan")), ("max_attempt_cost", float("inf")),
                                         ("input_cost_per_1k", -0.1), ("output_cost_per_1k", True)])
def test_runner_rejects_nonfinite_or_invalid_costs_before_run_creation(tmp_path, field, value):
    config = {**CONFIG, field: value}
    called = False

    def factory(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("factory must not be called for invalid config")

    with pytest.raises(ValueError, match=field):
        run_experiment(FIXTURE, tmp_path / "run.json", config=config, lifecycle_factory=factory)
    assert not called
    assert not (tmp_path / "run.json").exists()


def test_technical_failure_is_not_marked_as_success_even_when_finalize_recovers_summary(tmp_path):
    class FailingLifecycle:
        calls_used, rounds_used, max_calls, max_rounds = 0, 0, 4, 1

        def step(self, context):
            raise RuntimeError("model call failed")

        def finalize(self, context, end_reason):
            self.calls_used += 1
            return AgentTurnOutput(raw_output="A recoverable summary")

    run = run_experiment(FIXTURE, tmp_path / "failure.json", config={**CONFIG, "total_calls_budget": 2},
                         lifecycle_factory=lambda *args, **kwargs: FailingLifecycle(), dry_run=False)
    task = run["schedule"][0]
    assert task["end_reason"] == "technical_failure"
    assert task["status"] == "failed"
    assert task["summary_status"] == "succeeded"


@pytest.mark.parametrize("recovered", [True, False])
def test_summary_status_uses_final_attempt_without_discarding_failed_history(tmp_path, recovered):
    class RetriedSummary:
        calls_used, rounds_used, max_calls, max_rounds = 0, 0, 4, 1

        def step(self, context):
            self.calls_used += 1
            self.rounds_used += 1
            return AgentTurnOutput(patient_message="Done.", end_request=True, end_reason="completed")

        def finalize(self, context, end_reason):
            self.calls_used += 2
            return AgentTurnOutput(raw_output="Recovered summary" if recovered else "invalid JSON",
                end_reason=end_reason if recovered else "technical_failure", usage_records=(
                    UsageRecord("failed-1", "finalize", 1, "fake", error="TimeoutError"),
                    UsageRecord("last-2", "finalize", 2, "fake", parse_error=None if recovered else "invalid JSON")))

    run = run_experiment(FIXTURE, tmp_path / "retried.json", config=CONFIG,
                         lifecycle_factory=lambda *args, **kwargs: RetriedSummary(), dry_run=False)
    assert run["schedule"][0]["summary_status"] == ("succeeded" if recovered else "failed")
    assert run["schedule"][0]["usage_records"][0]["error"] == "TimeoutError"

