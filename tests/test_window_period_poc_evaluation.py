import copy
import json
from pathlib import Path

import pytest

from clinical_warrant.modules.window_period_poc.evaluation import (
    FixtureValidationError,
    calculate_gold,
    load_cases,
    load_reference_rules,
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

