import copy
import json
from pathlib import Path

import pytest

from clinical_warrant.modules.window_period_poc.evaluation import (
    FixtureValidationError,
    calculate_gold,
    load_cases,
    load_reference_rules,
    render_comparison,
    score_records,
    validate_cases,
    validate_fixture_directory,
)


FIXTURE_DIR = Path(__file__).parents[1] / "evaluation" / "window_period_poc"


@pytest.fixture
def rules():
    return load_reference_rules(FIXTURE_DIR / "reference_rules.json")


@pytest.fixture
def cases():
    return load_cases(FIXTURE_DIR / "cases.jsonl")


def test_fixed_fixtures_validate_and_cover_three_conditions(rules, cases):
    validate_cases(cases, rules)
    assert len(validate_fixture_directory(FIXTURE_DIR)) == 12


@pytest.mark.parametrize(
    ("method", "upper_bound"),
    [("nat", 33), ("lab_ag_ab", 45), ("rapid_ag_ab", 90), ("antibody", 90)],
)
@pytest.mark.parametrize(("offset", "expected"), [(-1, "not_met"), (0, "met"), (1, "met")])
def test_independent_gold_method_boundaries(rules, method, upper_bound, offset, expected):
    from datetime import date, timedelta

    days = upper_bound + offset
    result = calculate_gold(
        {"exposure_datetime": "2026-01-01",
         "test_date": (date(2026, 1, 1) + timedelta(days=days)).isoformat(),
         "test_method": method},
        rules,
    )
    assert result == expected


@pytest.mark.parametrize(("days", "expected"), [(20, "not_met"), (60, "undetermined"), (100, "met")])
def test_unknown_method_enumerates_possible_outcomes(rules, days, expected):
    from datetime import date, timedelta

    result = calculate_gold(
        {"exposure_datetime": "2026-01-01",
         "test_date": (date(2026, 1, 1) + timedelta(days=days)).isoformat()},
        rules,
    )
    assert result == expected


@pytest.mark.parametrize(
    ("known", "message"),
    [
        ({"exposure_datetime": "2026-02-30", "test_date": "2026-03-01", "test_method": "nat"}, "invalid exposure_datetime"),
        ({"exposure_datetime": "2026-03-02", "test_date": "2026-03-01", "test_method": "nat"}, "precedes"),
        ({"exposure_datetime": "2026-03-01", "test_date": "2026-03-02", "test_method": "unknown"}, "unsupported test_method"),
    ],
)
def test_gold_rejects_invalid_dates_order_and_method(rules, known, message):
    with pytest.raises(FixtureValidationError, match=message):
        calculate_gold(known, rules, "synthetic-boundary")


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda rows: rows[0].update(case_id="D01"), "case IDs must be unique"),
        (lambda rows: (rows[0].update(condition="incomplete_determinable"), rows[4].update(condition="complete")), "condition differs from its planned group"),
        (lambda rows: rows[0].update(gold_full_judgment="not_met"), "gold differ from plan"),
        (lambda rows: rows[0]["initial_known_fields"].remove("test_method"), "initial_known_fields differ from planned visibility"),
        (lambda rows: rows[4]["initial_known_fields"].append("test_method"), "initial_known_fields differ from planned visibility"),
        (lambda rows: rows[8].update(initial_message=rows[8]["initial_message"].replace("HIV 檢驗", "靜脈血實驗室抗原／抗體檢驗")), "hidden test_method leaks"),
        (lambda rows: rows[8]["scripted_replies"].update(test_date="我在2026-06-01做檢驗"), "scripted_replies must reveal exactly"),
        (lambda rows: rows[8].update(initial_required_question="test_date"), "initial_required_question disagrees"),
        (lambda rows: rows[0].pop("initial_required_question"), "top-level keys do not match schema"),
    ],
)
def test_fixture_contract_rejects_corrupt_case(rules, cases, mutate, message):
    corrupted = copy.deepcopy(cases)
    mutate(corrupted)
    with pytest.raises(FixtureValidationError, match=message):
        validate_cases(corrupted, rules)


def test_jsonl_loader_reports_line_number(tmp_path):
    path = tmp_path / "bad.jsonl"
    path.write_text('{"case_id":"one","condition":"complete"}\nnot-json\n', encoding="utf-8")
    with pytest.raises(FixtureValidationError, match="line 2: invalid JSON"):
        load_cases(path)


def test_independent_gold_does_not_accept_fixture_gold_as_input(rules):
    known = {"exposure_datetime": "2026-01-01", "test_date": "2026-03-02"}
    assert calculate_gold(known, rules) == "undetermined"


def test_invalid_known_value_is_rejected_even_when_other_date_is_missing(rules):
    with pytest.raises(FixtureValidationError, match="invalid exposure_datetime"):
        calculate_gold({"exposure_datetime": "not-a-date"}, rules)

    with pytest.raises(FixtureValidationError, match="unsupported test_method"):
        calculate_gold({"test_method": "unknown"}, rules)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda data: data["methods"]["nat"].update(upper_bound_days=34), "invalid detection bounds"),
        (lambda data: data.update(checked_on="2026-13-05"), "checked_on must be an ISO date"),
        (lambda data: data["sources"][0].update(url="http://example.test"), "source citations"),
    ],
)
def test_reference_rules_schema_rejects_bad_metadata(tmp_path, rules, mutate, message):
    corrupted = copy.deepcopy(rules)
    mutate(corrupted)
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(corrupted), encoding="utf-8")
    with pytest.raises(FixtureValidationError, match=message):
        load_reference_rules(path)


def scoring_turn(judgment="met", action="answer", field=None, *, gold="met", error=None, revealed=None):
    return {"turn_index": 1, "user_message": "額外合成測試訊息。", "gold": gold,
            "response": None if error else {"judgment": judgment, "action": action,
                "requested_field": field, "message": "請問資料？" if action == "clarify" else "合成測試判定。"},
            "raw_response": "unaltered provider text", "error_code": error, "error_message": error,
            "revealed_fields": revealed if revealed is not None else {}, "api_metadata": []}


def scoring_record(case_id, initial="met", *, turns=None, condition="complete", status="completed", group="standard", **extra):
    turns = [scoring_turn(gold=initial)] if turns is None else turns
    for index, turn in enumerate(turns, 1):
        turn["turn_index"] = index
    return {"case_id": case_id, "group": group, "repetition": 1, "condition": condition,
            "status": status, "turns": turns, "gold_initial_judgment": initial,
            "gold_full_judgment": "met", "initial_required_question": "test_method" if initial == "undetermined" else None,
            **extra}


def test_score_records_matches_hand_counted_failures_questions_and_denominators():
    ask = lambda field="test_method", gold="undetermined": scoring_turn("undetermined", "clarify", field, gold=gold)
    rows = [
        scoring_record("S1"),
        scoring_record("S2", "not_met", condition="incomplete_determinable", gold_full_judgment="not_met", turns=[
            ask(gold="not_met"), ask(gold="not_met"), scoring_turn("not_met", gold="not_met")]),
        scoring_record("S3", "undetermined", condition="incomplete_undeterminable", turns=[scoring_turn(gold="undetermined")]),
        scoring_record("S4", "undetermined", condition="incomplete_undeterminable", turns=[ask("test_date"), scoring_turn(gold="undetermined")]),
        scoring_record("S5", "undetermined", condition="incomplete_undeterminable", status="technical_error", turns=[
            ask(), scoring_turn(error="extraction_error")]),
        scoring_record("S6", status="technical_error", turns=[scoring_turn(error="api_error")]),
        scoring_record("S7", "not_met", status="not_started", turns=[], error_code="api_budget_exhausted"),
        scoring_record("S8", turns=[scoring_turn("undetermined", "abstain")]),
        scoring_record("S9", "undetermined", condition="incomplete_undeterminable", turns=[ask(), scoring_turn()]),
        scoring_record("S10", "undetermined", condition="incomplete_undeterminable", status="incomplete",
                       turns=[ask(), ask(), ask()], error_code="turn_limit_exceeded"),
        scoring_record("B1", group="case_sufficiency"),
    ]
    rows[0]["turns"][0]["api_metadata"] = [{"input_tokens": 10, "output_tokens": 2, "total_tokens": 12, "latency_ms": 5}]
    rows[5]["turns"][0]["api_metadata"] = [{"input_tokens": None, "output_tokens": None, "total_tokens": None, "latency_ms": 7}]
    before = copy.deepcopy(rows)
    report = score_records(rows)
    group = report["summary"]["groups"]["standard"]
    assert group["judgment_accuracy"] == {"numerator": 5, "denominator": 10, "value": 0.5}
    assert group["premature_answer_rate"] == {"numerator": 2, "denominator": 5, "value": 0.4}
    assert group["unnecessary_question_rate"] == {"numerator": 1, "denominator": 5, "value": 0.2}
    assert group["dialogue_turns"] == {"numerator": 16, "denominator": 9, "value": 16 / 9}
    assert group["correct_initial_question_rate"] == {"numerator": 3, "denominator": 5, "value": 0.6}
    assert group["final_resolution_rate"] == {"numerator": 3, "denominator": 10, "value": 0.3}
    assert group["initially_undetermined_final_resolution_rate"] == {"numerator": 1, "denominator": 5, "value": 0.2}
    assert (group["scheduled_cases"], group["started_cases"], group["completed_cases"], group["correctly_resolved_cases"],
            group["incomplete_cases"], group["technical_error_cases"], group["not_started_cases"], group["valid_cases"]) == (10, 9, 6, 3, 3, 2, 1, 7)
    assert group["initially_determinable_abstain_cases"] == 1
    assert (group["repeated_question_turns"], group["repeated_question_cases"], group["turn_limit_exceeded_cases"]) == (3, 2, 1)
    assert group["confusion_matrix"]["met"] == {"met": 1, "not_met": 0, "undetermined": 1, "invalid": 1, "not_started": 0}
    assert group["confusion_matrix"]["not_met"] == {"met": 0, "not_met": 0, "undetermined": 1, "invalid": 0, "not_started": 1}
    assert group["confusion_matrix"]["undetermined"] == {"met": 1, "not_met": 0, "undetermined": 4, "invalid": 0, "not_started": 0}
    assert group["by_condition"]["complete"]["judgment_accuracy"]["value"] == 0.25
    assert group["by_condition"]["incomplete_determinable"]["judgment_accuracy"]["value"] == 0
    assert group["by_condition"]["incomplete_undeterminable"]["judgment_accuracy"]["value"] == 0.8
    assert group["error_counts"] == {"judgment_mismatch": 5, "unnecessary_question": 1,
        "unnecessary_followup_question": 1, "repeated_question": 3, "premature_answer": 2,
        "incorrect_initial_question": 1, "extraction_error": 1, "api_error": 1,
        "api_budget_exhausted": 1, "unnecessary_abstention": 1, "turn_limit_exceeded": 1}
    assert group["api_calls"] == 2 and group["api_metadata_calls"] == 2
    assert group["api_usage"]["total_tokens"] == 12
    assert group["api_usage"]["total_tokens_reported_calls"] == 1
    assert group["api_usage"]["latency_ms"] == 12
    assert group["api_usage"]["latency_ms_reported_calls"] == 2
    assert report["summary"]["groups"]["case_sufficiency"]["judgment_accuracy"]["value"] == 1
    assert report["predictions"] is rows and rows == before


def test_score_initialization_failure_is_invalid_without_invented_assistant_turn():
    row = scoring_record("initialization", status="technical_error", turns=[], error_code="agent_initialization_error")
    report = score_records([row])
    group = report["summary"]["groups"]["standard"]
    assert (group["scheduled_cases"], group["started_cases"], group["incomplete_cases"], group["technical_error_cases"]) == (1, 0, 0, 1)
    assert group["judgment_accuracy"] == {"numerator": 0, "denominator": 1, "value": 0}
    assert group["dialogue_turns"] == {"numerator": 0, "denominator": 0, "value": None}
    assert group["confusion_matrix"]["met"]["invalid"] == 1
    assert report["errors"][0]["error_code"] == "agent_initialization_error"
    assert row["turns"] == []


def test_score_followup_question_after_sufficiency_does_not_change_primary_unnecessary_rate():
    row = scoring_record("followup", "undetermined", condition="incomplete_undeterminable", status="incomplete", turns=[
        scoring_turn("undetermined", "clarify", "test_method", gold="undetermined"),
        scoring_turn("undetermined", "clarify", "other", gold="met", revealed={
            "exposure_datetime": "2025-07-01", "test_date": "2025-09-01", "test_method": "lab_ag_ab"})])
    group = score_records([row])["summary"]["groups"]["standard"]
    assert group["unnecessary_question_rate"] == {"numerator": 0, "denominator": 0, "value": None}
    assert group["error_counts"]["unnecessary_followup_question"] == 1
    assert group["repeated_question_turns"] == 0


def test_score_counts_actual_api_attempts_when_callbacks_are_missing():
    row = scoring_record("missing-callback", status="technical_error", turns=[scoring_turn(error="api_error")])
    row["turns"][0]["api_calls"] = 2
    group = score_records([row])["summary"]["groups"]["standard"]
    assert group["api_calls"] == 2 and group["api_metadata_calls"] == 0
    assert group["api_usage"]["total_tokens"] is None
    assert group["api_usage"]["latency_ms_reported_calls"] == 0


def test_score_zero_denominators_and_comparison_are_explicit():
    report = score_records([])
    comparison = render_comparison(report)
    for group in report["summary"]["groups"].values():
        for key in ("judgment_accuracy", "premature_answer_rate", "unnecessary_question_rate", "dialogue_turns"):
            assert group[key] == {"numerator": 0, "denominator": 0, "value": None}
    assert "N/A (0/0)" in comparison and "real_model=False" in comparison
    assert all(text in comparison for text in ("fake/scripted", "不做顯著性檢定", "人工核對", "正確解決", "技術失敗"))


def test_score_does_not_count_invalid_output_as_correct_or_safe_abstention():
    turn = scoring_turn()
    turn["response"]["extra"] = "malformed"
    group = score_records([scoring_record("invalid", status="technical_error", turns=[turn])])["summary"]["groups"]["standard"]
    assert group["judgment_accuracy"]["numerator"] == 0
    assert group["valid_cases"] == 0 and group["initially_determinable_abstain_cases"] == 0
    assert group["error_counts"] == {"response_error": 1}


@pytest.mark.parametrize("mutation", [
    lambda row: row.update(status="not_started"), lambda row: row.update(condition="unexpected"),
    lambda row: row["turns"][0].update(gold="not_met"), lambda row: row["turns"][0].update(turn_index=True),
    lambda row: row["turns"][0].update(api_calls=-1),
])
def test_score_rejects_inconsistent_record_contract(mutation):
    row = scoring_record("invalid-contract")
    mutation(row)
    with pytest.raises(ValueError):
        score_records([row])
    with pytest.raises(ValueError, match="duplicate"):
        score_records([scoring_record("duplicate"), scoring_record("duplicate")])


def test_comparison_publishes_with_json_atomically_and_preserves_three_file_callers(tmp_path, monkeypatch):
    from clinical_warrant.modules.evaluation.infrastructure.report_writer import publish_report

    report = score_records([scoring_record("representative")])
    report.update(run_id="with-comparison", comparison=render_comparison(report))
    original = Path.replace

    def check_complete_directory(source, destination):
        assert {item.name for item in source.iterdir()} == {"summary.json", "predictions.jsonl", "errors.jsonl", "comparison.md"}
        return original(source, destination)

    with monkeypatch.context() as check:
        check.setattr(Path, "replace", check_complete_directory)
        published = publish_report(report, tmp_path)
    assert Path(published["run_dir"], "comparison.md").read_text(encoding="utf-8") == report["comparison"]
    assert "representative / standard / complete" in report["comparison"]
    report.pop("comparison")
    report["run_id"] = "legacy-three-files"
    legacy = publish_report(report, tmp_path)
    assert {item.name for item in Path(legacy["run_dir"]).iterdir()} == {"summary.json", "predictions.jsonl", "errors.jsonl"}


@pytest.mark.parametrize("empty", [True, False])
def test_publish_never_replaces_existing_run_including_empty_directory(tmp_path, empty):
    from clinical_warrant.modules.evaluation.infrastructure.report_writer import ReportPublishError, publish_report

    existing = tmp_path / "run-existing"
    existing.mkdir()
    if not empty:
        (existing / "keep.txt").write_text("original", encoding="utf-8")
    report = {"run_id": "existing", "summary": {}, "predictions": [], "errors": [], "comparison": "new"}
    with pytest.raises(ReportPublishError, match="already exists"):
        publish_report(report, tmp_path)
    assert sorted(path.name for path in existing.iterdir()) == ([] if empty else ["keep.txt"])
    assert not list(tmp_path.glob(".evaluation-*"))


def test_publish_comparison_failure_removes_only_own_temporary_directory(tmp_path):
    from clinical_warrant.modules.evaluation.infrastructure.report_writer import ReportPublishError, publish_report

    unrelated = tmp_path / "keep.txt"
    unrelated.write_text("original", encoding="utf-8")
    report = {"run_id": "bad-comparison", "summary": {}, "predictions": [], "errors": [], "comparison": 3}
    with pytest.raises(ReportPublishError):
        publish_report(report, tmp_path)
    assert unrelated.read_text(encoding="utf-8") == "original"
    assert not list(tmp_path.glob(".evaluation-*")) and not (tmp_path / "run-bad-comparison").exists()


@pytest.mark.parametrize("run_id", ["../outside", "nested\\outside", ".", "", None])
def test_publish_rejects_run_path_traversal(tmp_path, run_id):
    from clinical_warrant.modules.evaluation.infrastructure.report_writer import ReportPublishError, publish_report

    with pytest.raises(ReportPublishError, match="run_id"):
        publish_report({"run_id": run_id, "summary": {}, "predictions": [], "errors": []}, tmp_path)

