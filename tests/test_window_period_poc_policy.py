import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from clinical_warrant.modules.window_period_poc.policy import (
    PolicyError,
    assess,
    normalize_test_method,
)


UPPER_BOUNDS = {"nat": 33, "lab_ag_ab": 45, "rapid_ag_ab": 90, "antibody": 90}
REFERENCE_RULES = Path(__file__).parents[1] / "evaluation" / "window_period_poc" / "reference_rules.json"


def known_after(days, method=None):
    exposure = date(2025, 7, 1)
    return {
        "exposure_datetime": exposure.isoformat(),
        "test_date": (exposure + timedelta(days=days)).isoformat(),
        "test_method": method,
    }


def test_policy_bounds_and_explicit_names_match_frozen_reference_rules():
    rules = json.loads(REFERENCE_RULES.read_text(encoding="utf-8"))
    assert UPPER_BOUNDS == {
        method: spec["upper_bound_days"] for method, spec in rules["methods"].items()
    }
    for method, spec in rules["methods"].items():
        assert normalize_test_method(method) == method
        assert normalize_test_method(spec["name_zh"]) == method
        assert assess(known_after(UPPER_BOUNDS[method], spec["name_zh"]), UPPER_BOUNDS) == ("met", None)


@pytest.mark.parametrize(("method", "upper"), UPPER_BOUNDS.items())
@pytest.mark.parametrize(("offset", "judgment"), [(-1, "not_met"), (0, "met"), (1, "met")])
def test_all_method_boundaries(method, upper, offset, judgment):
    assert assess(known_after(upper + offset, method), UPPER_BOUNDS) == (judgment, None)


@pytest.mark.parametrize(
    ("days", "expected"),
    [(20, ("not_met", None)), (32, ("not_met", None)),
     (33, ("undetermined", "test_method")), (60, ("undetermined", "test_method")),
     (89, ("undetermined", "test_method")), (90, ("met", None)), (100, ("met", None))],
)
def test_unknown_method_only_requests_it_when_it_can_change_judgment(days, expected):
    known = known_after(days)
    assert assess(known, UPPER_BOUNDS) == expected
    del known["test_method"]
    assert assess(known, UPPER_BOUNDS) == expected


@pytest.mark.parametrize(
    ("known", "field"),
    [({}, "exposure_datetime"),
     ({"exposure_datetime": None, "test_date": None}, "exposure_datetime"),
     ({"test_date": "2025-09-01", "test_method": "nat"}, "exposure_datetime"),
     ({"exposure_datetime": "2025-07-01", "test_method": "nat"}, "test_date")],
)
def test_missing_dates_request_exposure_before_test_date(known, field):
    assert assess(known, UPPER_BOUNDS) == ("undetermined", field)


@pytest.mark.parametrize("field", ["exposure_datetime", "test_date"])
@pytest.mark.parametrize("value", ["2025-02-29", "20250701", "2025-W27-2", "", 20250701])
def test_invalid_known_date_is_rejected_even_when_other_date_is_missing(field, value):
    with pytest.raises(PolicyError, match=field):
        assess({field: value}, UPPER_BOUNDS)


def test_reversed_dates_are_rejected():
    with pytest.raises(PolicyError, match="precedes"):
        assess(known_after(-1, "nat"), UPPER_BOUNDS)


@pytest.mark.parametrize("method", ["快篩", "unknown", "pcr", "", 33, [], True])
def test_unsupported_or_ambiguous_method_is_rejected_even_with_dates_missing(method):
    with pytest.raises(PolicyError, match="unsupported test_method"):
        assess({"test_method": method}, UPPER_BOUNDS)


def test_only_surrounding_whitespace_is_ignored_in_explicit_method_names():
    assert normalize_test_method("  核酸檢驗（NAT）  ") == "nat"


@pytest.mark.parametrize("result", [None, "陰性", "初步陽性"])
def test_other_category_fields_are_not_sufficiency_requirements(result):
    known = known_after(100)
    before = known.copy()
    assert assess(known, UPPER_BOUNDS) == ("met", None)
    assert known == before
    known.update(test_result=result, further_exposure_after_test=False, antiretroviral_use=False)
    assert assess(known, UPPER_BOUNDS) == ("met", None)


@pytest.mark.parametrize(
    "bounds",
    [None, {}, {**UPPER_BOUNDS, "nat": 0}, {**UPPER_BOUNDS, "nat": -1},
     {**UPPER_BOUNDS, "nat": True}, {**UPPER_BOUNDS, "nat": 33.0},
     {**UPPER_BOUNDS, "nat": "33"}, {**UPPER_BOUNDS, "other": 40}],
)
def test_invalid_bounds_are_rejected(bounds):
    with pytest.raises(PolicyError, match="upper_bounds"):
        assess({}, bounds)


def test_known_fields_must_be_a_mapping():
    with pytest.raises(PolicyError, match="known_fields"):
        assess([], UPPER_BOUNDS)


def test_policy_uses_supplied_bounds_without_mutating_inputs():
    bounds = {**UPPER_BOUNDS, "nat": 34}
    before = bounds.copy()
    assert assess(known_after(33, "nat"), bounds) == ("not_met", None)
    assert bounds == before
