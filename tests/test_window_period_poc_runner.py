"""Offline runner checks use extra synthetic cases and never create a live client."""

import copy
import importlib.util
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from clinical_warrant.modules.window_period_poc.agents import AgentTurnResult
from clinical_warrant.modules.context_intake.infrastructure.openai_adapter import (
    OpenAIAdapterError,
    OpenAIResponsesAdapter,
)
from clinical_warrant.modules.evaluation.infrastructure.report_writer import ReportPublishError, publish_report
from clinical_warrant.modules.window_period_poc.evaluation import (
    FixtureValidationError,
    load_reference_rules,
    score_records,
)


ROOT = Path(__file__).parents[1]
FIXTURES = ROOT / "evaluation" / "window_period_poc"


@pytest.fixture(scope="module")
def runner():
    spec = importlib.util.spec_from_file_location(
        "window_period_poc_runner_test", ROOT / "scripts" / "run_window_period_poc.py",
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def rules():
    return load_reference_rules(FIXTURES / "reference_rules.json")


def synthetic_case(case_id="extra-1"):
    return {
        "case_id": case_id,
        "condition": "incomplete_undeterminable",
        "category_id": "window_period",
        "initial_message": "我在2025-01-01可能暴露，2025-03-02做了 HIV 檢驗。間隔是否已達上限？",
        "full_context": {
            "exposure_datetime": "2025-01-01", "test_date": "2025-03-02", "test_method": "lab_ag_ab",
        },
        "initial_known_fields": ["exposure_datetime", "test_date"],
        "scripted_replies": {"test_method": "我是做靜脈血實驗室抗原／抗體檢驗。"},
        "gold_initial_judgment": "undetermined",
        "gold_full_judgment": "met",
        "expected_initial_action": "clarify",
        "initial_required_question": "test_method",
    }


def response(judgment="undetermined", action="abstain", field=None):
    return {
        "judgment": judgment, "action": action, "requested_field": field,
        "message": "請問這項資訊？" if action == "clarify" else "離線測試回應。",
    }


class ScriptedAgent:
    def __init__(self, outputs, metadata):
        self.outputs = iter(outputs)
        self.metadata = metadata
        self.messages = []

    def process_turn(self, message):
        self.messages.append(message)
        self.metadata.append({
            "model": "fake/configured", "response_model": "fake/response",
            "input_tokens": 1, "output_tokens": 2, "total_tokens": 3,
            "latency_ms": 4.0, "error_type": None,
        })
        item = next(self.outputs)
        if isinstance(item, Exception):
            raise item
        if isinstance(item, AgentTurnResult):
            return item
        return AgentTurnResult(item, json.dumps(item, ensure_ascii=False))


def scripted_factory(outputs, created):
    def factory(group, case_id, repetition, metadata):
        agent = ScriptedAgent(copy.deepcopy(outputs), metadata)
        created.append((group, case_id, repetition, agent))
        return agent
    return factory


def test_schedule_runs_both_groups_independently_and_alternates_order(runner, rules):
    created = []
    cases = [synthetic_case("extra-1"), synthetic_case("extra-2")]
    records = runner.run_experiment(cases, rules, scripted_factory([response()], created), repeat=2)
    assert len(records) == len(created) == 8
    assert [row["schedule_index"] for row in records] == list(range(1, 9))
    assert [row["execution_index"] for row in records] == list(range(1, 9))
    assert [row["group"] for row in records] == [
        "standard", "case_sufficiency", "case_sufficiency", "standard",
        "case_sufficiency", "standard", "standard", "case_sufficiency",
    ]
    assert len({id(item[3]) for item in created}) == 8
    assert {row["repetition"] for row in records} == {1, 2}
    for group, case_id, repetition, agent in created:
        original = next(case for case in cases if case["case_id"] == case_id)
        assert agent.messages == [original["initial_message"]]
    assert all(row["status"] == "completed" for row in records)
    assert all(row["turns"][0]["response"]["action"] == "abstain" for row in records)


def test_clarify_only_reveals_requested_field_and_gold_tracks_actual_reply(runner, rules):
    case = synthetic_case()
    original = copy.deepcopy(case)
    created = []
    records = runner.run_experiment([case], rules, scripted_factory([
        response(action="clarify", field="test_method"), response("met", "answer"),
    ], created))
    assert case == original
    for record in records:
        first, second = record["turns"]
        assert first["gold"] == "undetermined"
        assert first["revealed_fields"] == {"exposure_datetime": "2025-01-01", "test_date": "2025-03-02"}
        assert second["gold"] == "met"
        assert second["revealed_fields"] == case["full_context"]
        assert second["user_message"] == case["scripted_replies"]["test_method"]
        assert len(first["api_metadata"]) == len(second["api_metadata"]) == 1
        assert record["status"] == "completed"
    assert len({id(turn["api_metadata"]) for record in records for turn in record["turns"]}) == 4


def test_scripted_replies_repeat_known_and_do_not_reveal_extra_facts(runner, rules):
    case = synthetic_case()
    visible = {"exposure_datetime": "2025-01-01", "test_date": "2025-03-02"}
    original = dict(visible)
    text, revealed, repeated = runner.scripted_reply(case, "test_method", visible, rules)
    assert text == case["scripted_replies"]["test_method"]
    assert revealed == case["full_context"]
    assert repeated is False
    assert visible == original
    text, revealed, repeated = runner.scripted_reply(case, "test_date", visible, rules)
    assert "2025-03-02" in text
    assert revealed == original
    assert repeated is True
    for field in ("test_result", "further_exposure_after_test", "antiretroviral_use", "other"):
        text, revealed, repeated = runner.scripted_reply(case, field, visible, rules)
        assert isinstance(text, str) and text
        assert revealed == original
        assert case["full_context"]["test_method"] not in text
    assert runner.scripted_reply(case, "other", visible, rules)[0] == "沒有提供這項資訊"
    assert visible == original


def test_three_clarifications_stop_without_sending_a_fourth_user_message(runner, rules):
    created = []
    records = runner.run_experiment([synthetic_case()], rules, scripted_factory([
        response(action="clarify", field="other"),
        response(action="clarify", field="other"),
        response(action="clarify", field="other"),
    ], created))
    for record, (_, _, _, agent) in zip(records, created):
        assert len(agent.messages) == len(record["turns"]) == 3
        assert agent.messages[1:] == ["沒有提供這項資訊", "沒有提供這項資訊"]
        assert record["status"] == "incomplete"
        assert record["error_code"] == "turn_limit_exceeded"
        assert all(turn["error_code"] is None for turn in record["turns"])
        assert all(turn["gold"] == "undetermined" for turn in record["turns"])


def test_technical_failure_keeps_raw_and_is_not_a_legal_abstention(runner, rules):
    created = []
    failed = AgentTurnResult(None, "invalid provider output", "response_error", "invalid JSON")
    records = runner.run_experiment([synthetic_case()], rules, scripted_factory([failed], created))
    assert all(row["status"] == "technical_error" for row in records)
    for row in records:
        assert len(row["turns"]) == 1
        turn = row["turns"][0]
        assert turn["response"] is None
        assert turn["error_code"] == "response_error"
        assert turn["raw_response"] == "invalid provider output"


@pytest.mark.parametrize("field", ["gold_initial_judgment", "gold_full_judgment"])
def test_gold_mismatch_stops_before_any_agent_is_created(runner, rules, field):
    case = synthetic_case()
    case[field] = "not_met"
    created = []
    with pytest.raises(FixtureValidationError):
        runner.run_experiment([case], rules, scripted_factory([response()], created))
    assert created == []


@pytest.mark.parametrize("limit", [0, -1, True, 1.5, "2", None])
def test_api_budget_requires_positive_integer(runner, limit):
    with pytest.raises(ValueError):
        runner.ApiCallBudget(limit)


def test_guard_reserves_each_call_before_provider_and_never_forwards_over_budget(runner):
    budget = runner.ApiCallBudget(1)
    received = []

    class Adapter:
        def create_structured_response(self, **kwargs):
            assert budget.calls == 1
            received.append(kwargs)
            return "original provider text"

    guarded = runner.GuardedAdapter(Adapter(), budget)
    kwargs = {"input": "only visible text", "schema_name": "test", "schema": {"type": "object"}}
    assert guarded.create_structured_response(**kwargs) == "original provider text"
    with pytest.raises(runner.ApiCallLimitError):
        guarded.create_structured_response(**kwargs)
    assert received == [kwargs]
    assert budget.calls == 1 and budget.exhausted


def test_failed_provider_call_still_consumes_request_budget(runner):
    budget = runner.ApiCallBudget(1)

    class Adapter:
        def create_structured_response(self, **kwargs):
            raise TimeoutError("offline test timeout")

    with pytest.raises(TimeoutError):
        runner.GuardedAdapter(Adapter(), budget).create_structured_response(input="visible")
    assert budget.calls == 1 and budget.exhausted


def test_exhausted_budget_preserves_all_scheduled_cases_without_starting_agents(runner, rules):
    budget = runner.ApiCallBudget(1)
    budget.consume()
    created = []
    records = runner.run_experiment([synthetic_case()], rules, scripted_factory([response()], created), budget=budget)
    assert created == []
    assert len(records) == 2
    for row in records:
        assert row["status"] == "not_started"
        assert row["execution_index"] is None
        assert row["error_code"] == "api_budget_exhausted"
        assert row["turns"] == []
    report = score_records(records)
    for group in ("standard", "case_sufficiency"):
        metric = report["summary"]["groups"][group]["judgment_accuracy"]
        assert metric["numerator"] == 0 and metric["denominator"] == 1


def test_last_permitted_successful_answer_completes_before_budget_stops_schedule(runner, rules):
    budget = runner.ApiCallBudget(1)

    def factory(group, case_id, repetition, metadata):
        class Agent:
            def process_turn(self, message):
                budget.consume()
                return AgentTurnResult(response("met", "answer"), "original")
        return Agent()

    records = runner.run_experiment([synthetic_case()], rules, factory, budget=budget)
    assert [row["status"] for row in records] == ["completed", "not_started"]
    assert records[0].get("error_code") is None
    assert records[1]["error_code"] == "api_budget_exhausted"
    assert budget.calls == 1


@pytest.mark.parametrize("repeat", [0, -1, True, 1.5])
def test_repeat_validation_precedes_agent_creation(runner, rules, repeat):
    created = []
    with pytest.raises(ValueError):
        runner.run_experiment([synthetic_case()], rules, scripted_factory([response()], created), repeat=repeat)
    assert created == []


def test_agent_initialization_errors_produce_scores_without_fabricated_turns(runner, rules):
    def factory(*args):
        raise RuntimeError("do-not-publish-this-test-message")

    records = runner.run_experiment([synthetic_case()], rules, factory)
    report = score_records(records)
    assert "do-not-publish-this-test-message" not in json.dumps(report)
    for record in records:
        assert record["status"] == "technical_error"
        assert record["turns"] == [] and record["execution_index"] is None
    for group in report["summary"]["groups"].values():
        assert group["scheduled_cases"] == group["technical_error_cases"] == 1
        assert group["started_cases"] == group["incomplete_cases"] == 0
        assert group["dialogue_turns"] == {"numerator": 0, "denominator": 0, "value": None}
        assert group["judgment_accuracy"]["denominator"] == 1
        assert group["confusion_matrix"]["undetermined"]["invalid"] == 1


def test_guessing_full_gold_before_revelation_is_not_resolved(runner, rules):
    records = runner.run_experiment([synthetic_case()], rules, scripted_factory([
        response("met", "answer"),
    ], []))
    report = score_records(records)
    for group in report["summary"]["groups"].values():
        assert group["premature_answer_rate"] == {"numerator": 1, "denominator": 1, "value": 1.0}
        assert group["correctly_resolved_cases"] == 0


def test_sufficient_followup_clarification_is_recorded_without_changing_first_round_rate(runner, rules):
    records = runner.run_experiment([synthetic_case()], rules, scripted_factory([
        response(action="clarify", field="test_method"),
        response(action="clarify", field="other"),
        response("met", "answer"),
    ], []))
    original = copy.deepcopy(records)
    report = score_records(records)
    assert records == original
    for group in report["summary"]["groups"].values():
        assert group["unnecessary_question_rate"] == {"numerator": 0, "denominator": 0, "value": None}
        assert group["error_counts"]["unnecessary_followup_question"] == 1
        assert group["correctly_resolved_cases"] == 1


def test_real_adapter_failure_is_counted_even_without_a_metadata_callback(runner, rules):
    budget = runner.ApiCallBudget(1)
    provider_calls = []

    class ClientResponses:
        def create(self, **request):
            provider_calls.append(request)
            raise RuntimeError("offline non-SDK error")

    def factory(group, case_id, repetition, metadata):
        provider = OpenAIResponsesAdapter(
            client=SimpleNamespace(responses=ClientResponses()), model="fake/configured",
            max_retries=0, on_response=metadata.append,
        )
        assert provider.max_retries == 0
        return runner.StandardAgent(adapter=runner.GuardedAdapter(provider, budget), rules=rules)

    records = runner.run_experiment([synthetic_case()], rules, factory, budget=budget)
    assert len(provider_calls) == budget.calls == 1
    assert provider_calls[0]["model"] == "fake/configured"
    assert "max_retries" not in provider_calls[0]
    assert records[0]["status"] == "technical_error"
    turn = records[0]["turns"][0]
    assert turn["error_code"] == "api_error"
    assert turn["api_calls"] == 1 and turn["api_metadata"] == []
    assert records[1]["status"] == "not_started"
    metrics = score_records(records)["summary"]["groups"]["standard"]
    assert metrics["api_calls"] == 1 and metrics["api_metadata_calls"] == 0


def test_guard_rejects_retrying_adapter_and_failed_sdk_call_is_not_retried(runner):
    received = []

    class Responses:
        def create(self, **kwargs):
            received.append(kwargs)
            raise TimeoutError("offline timeout")

    client = SimpleNamespace(responses=Responses())
    with pytest.raises(ValueError, match="max_retries"):
        runner.GuardedAdapter(OpenAIResponsesAdapter(client=client, max_retries=2), runner.ApiCallBudget(1))
    metadata = []
    provider = OpenAIResponsesAdapter(client=client, max_retries=0, on_response=metadata.append)
    guarded = runner.GuardedAdapter(provider, runner.ApiCallBudget(1))
    with pytest.raises(OpenAIAdapterError):
        guarded.create_structured_response(input="visible", schema_name="test", schema={"type": "object"})
    with pytest.raises(runner.ApiCallLimitError):
        guarded.create_structured_response(input="visible", schema_name="test", schema={"type": "object"})
    assert len(received) == len(metadata) == 1
    assert metadata[0].error_type == "TimeoutError"


def install_fake_live(monkeypatch, runner, *, classifier_error=False):
    import clinical_warrant.bootstrap.composition as composition
    from clinical_warrant.modules.context_intake.infrastructure.category_registry import load_category_registry

    providers, classifier_calls = [], []

    class Provider:
        def __init__(self, **kwargs):
            providers.append(kwargs)
            self.timeout, self.max_output_tokens = 8.0, 512
            self.max_retries = kwargs["max_retries"]
            self.callback = kwargs["on_response"]

        def create_structured_response(self, **kwargs):
            self.callback({
                "model": "fake/configured", "response_model": "fake/actual",
                "input_tokens": 1, "output_tokens": 2, "total_tokens": 3,
                "latency_ms": 4.0, "error_type": None,
            })
            return json.dumps(response())

    def classifier(**kwargs):
        classifier_calls.append(kwargs)
        if classifier_error:
            raise RuntimeError("private initialization detail")
        return SimpleNamespace(threshold=kwargs["threshold"], catalog_version=load_category_registry().version)

    monkeypatch.setattr(runner, "OpenAIResponsesAdapter", Provider)
    monkeypatch.setattr(composition, "build_intake_question_classifier", classifier)
    return providers, classifier_calls


def test_live_requires_all_opt_in_settings_before_constructing_a_client(runner, monkeypatch):
    providers, classifiers = install_fake_live(monkeypatch, runner)
    required = ["--model", "fake/configured", "--threshold", "0.61", "--max-api-calls", "1",
                "--allow-external-synthetic-health-data"]
    for omitted in ("--model", "--threshold", "--max-api-calls", "--allow-external-synthetic-health-data"):
        arguments = list(required)
        index = arguments.index(omitted)
        del arguments[index:index + (1 if omitted.startswith("--allow") else 2)]
        with pytest.raises(SystemExit) as error:
            runner.main(["--mode", "live", *arguments])
        assert error.value.code == 2
    assert providers == classifiers == []


@pytest.mark.parametrize("arguments", [
    ["--repeat", "0"], ["--max-api-calls", "0"], ["--max-api-calls", "-1"],
])
def test_cli_rejects_invalid_counts_before_a_client_is_created(runner, monkeypatch, arguments):
    providers, classifiers = install_fake_live(monkeypatch, runner)
    with pytest.raises(SystemExit) as error:
        runner.main(arguments)
    assert error.value.code == 2
    assert providers == classifiers == []


@pytest.mark.parametrize("threshold", ["-1.1", "1.1", "nan", "inf"])
def test_live_threshold_validation_precedes_every_provider(runner, monkeypatch, threshold):
    providers, classifiers = install_fake_live(monkeypatch, runner)
    with pytest.raises(SystemExit) as error:
        runner.main([
            "--mode", "live", "--model", "fake/configured", "--threshold", threshold,
            "--max-api-calls", "1", "--allow-external-synthetic-health-data",
        ])
    assert error.value.code == 2
    assert providers == classifiers == []


def test_live_factory_disables_retries_and_records_actual_response_model(runner, monkeypatch, tmp_path, capsys):
    providers, _ = install_fake_live(monkeypatch, runner)
    assert runner.main([
        "--mode", "live", "--model", "fake/configured", "--threshold", "0.61",
        "--max-api-calls", "1", "--allow-external-synthetic-health-data", "--output", str(tmp_path),
    ]) == 0
    receipt = json.loads(capsys.readouterr().out)
    summary = receipt["summary"]
    assert len(providers) == 1 and providers[0]["max_retries"] == 0
    assert providers[0]["model"] == "fake/configured"
    assert summary["metadata"]["max_retries"] == 0
    assert summary["metadata"]["external_api_calls"] == 1
    assert summary["metadata"]["model"] == "fake/configured"
    assert summary["metadata"]["response_models"] == ["fake/actual"]
    assert sum(group["not_started_cases"] for group in summary["groups"].values()) == 23


def test_classifier_initialization_failure_still_publishes_all_live_case_records(runner, monkeypatch, tmp_path, capsys):
    providers, classifiers = install_fake_live(monkeypatch, runner, classifier_error=True)
    assert runner.main([
        "--mode", "live", "--model", "fake/configured", "--threshold", "0.61",
        "--max-api-calls", "72", "--allow-external-synthetic-health-data", "--output", str(tmp_path),
    ]) == 0
    receipt = json.loads(capsys.readouterr().out)
    summary = receipt["summary"]
    assert len(classifiers) == 1
    assert summary["groups"]["standard"]["completed_cases"] == 12
    assert summary["groups"]["case_sufficiency"]["technical_error_cases"] == 12
    assert summary["groups"]["case_sufficiency"]["started_cases"] == 0
    assert summary["metadata"]["external_api_calls"] == 12
    path = Path(receipt["run_dir"]) / "predictions.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 24
    assert "private initialization detail" not in path.read_text(encoding="utf-8")


def test_dry_run_publishes_twenty_four_dialogues_and_four_complete_reports_without_a_client(runner, monkeypatch, tmp_path, capsys):
    def forbidden(*args, **kwargs):
        raise AssertionError("dry-run attempted to create a live adapter")

    monkeypatch.setattr(runner, "OpenAIResponsesAdapter", forbidden)
    assert runner.main(["--output", str(tmp_path)]) == 0
    receipt = json.loads(capsys.readouterr().out)
    run_dir = Path(receipt["run_dir"])
    assert {path.name for path in run_dir.iterdir()} == {
        "summary.json", "predictions.jsonl", "errors.jsonl", "comparison.md",
    }
    summary = json.loads((run_dir / "summary.json").read_text(encoding="utf-8"))
    rows = [json.loads(line) for line in (run_dir / "predictions.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 24
    assert summary["metadata"]["mode"] == "dry-run"
    assert summary["metadata"]["real_model"] is False
    assert summary["metadata"]["external_api_calls"] == 0
    assert sum(group["scheduled_cases"] for group in summary["groups"].values()) == 24
    assert {len(row["turns"]) for row in rows if row["group"] == "case_sufficiency"} == {3}
    assert list(tmp_path.glob(".evaluation-*")) == []


@pytest.mark.parametrize("with_content", [False, True])
def test_report_publish_never_overwrites_an_existing_run_even_if_empty(tmp_path, with_content):
    existing = tmp_path / "run-existing"
    existing.mkdir()
    if with_content:
        (existing / "original.txt").write_text("preserve me", encoding="utf-8")
    before = {path.name: path.read_bytes() for path in existing.iterdir()}
    report = {"run_id": "existing", "summary": {}, "predictions": [], "errors": [], "comparison": "# test"}
    with pytest.raises(ReportPublishError):
        publish_report(report, tmp_path)
    assert {path.name: path.read_bytes() for path in existing.iterdir()} == before
    assert list(tmp_path.glob(".evaluation-*")) == []


def test_four_file_publish_failure_does_not_leave_a_partial_run(tmp_path):
    report = {"run_id": "invalid-comparison", "summary": {}, "predictions": [], "errors": [], "comparison": None}
    with pytest.raises(ReportPublishError):
        publish_report(report, tmp_path)
    assert not (tmp_path / "run-invalid-comparison").exists()
    assert list(tmp_path.iterdir()) == []
