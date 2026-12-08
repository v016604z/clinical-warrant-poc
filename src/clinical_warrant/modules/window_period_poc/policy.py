"""Deterministic sufficiency policy for the synthetic window-period PoC."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date


class PolicyError(ValueError):
    """Raised when known facts or method bounds cannot support assessment."""


METHOD_NAMES = {
    "nat": "nat",
    "lab_ag_ab": "lab_ag_ab",
    "rapid_ag_ab": "rapid_ag_ab",
    "antibody": "antibody",
    "核酸檢驗（NAT）": "nat",
    "靜脈血實驗室抗原／抗體檢驗": "lab_ag_ab",
    "指尖血快速抗原／抗體檢驗": "rapid_ag_ab",
    "抗體檢驗": "antibody",
}
METHODS = {"nat", "lab_ag_ab", "rapid_ag_ab", "antibody"}


def normalize_test_method(value: str) -> str:
    """Accept only canonical codes and the four explicit reference-rule names."""
    if not isinstance(value, str) or value.strip() not in METHOD_NAMES:
        raise PolicyError(f"unsupported test_method {value!r}")
    return METHOD_NAMES[value.strip()]


def _parse_date(value: object, field: str) -> date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise PolicyError(f"{field} must be a YYYY-MM-DD string")
    try:
        parsed = date.fromisoformat(value)
    except ValueError as exc:
        raise PolicyError(f"invalid {field} {value!r}") from exc
    if parsed.isoformat() != value:
        raise PolicyError(f"{field} must use YYYY-MM-DD")
    return parsed


def assess(
    known_fields: Mapping[str, object], upper_bounds: Mapping[str, int]
) -> tuple[str, str | None]:
    """Return judgment and one necessary question, using only dates and method.

    Missing keys and None are unknown. Other Category fields do not affect this
    narrow task, whose single-exposure and no-antiretroviral premises are fixed.
    """
    if not isinstance(known_fields, Mapping):
        raise PolicyError("known_fields must be a mapping")
    if (not isinstance(upper_bounds, Mapping) or set(upper_bounds) != METHODS
            or any(type(value) is not int or value <= 0 for value in upper_bounds.values())):
        raise PolicyError("upper_bounds must define positive integer bounds for the four supported methods")

    exposure = _parse_date(known_fields.get("exposure_datetime"), "exposure_datetime")
    tested = _parse_date(known_fields.get("test_date"), "test_date")
    raw_method = known_fields.get("test_method")
    method = normalize_test_method(raw_method) if raw_method is not None else None

    if exposure is None:
        return "undetermined", "exposure_datetime"
    if tested is None:
        return "undetermined", "test_date"
    elapsed = (tested - exposure).days
    if elapsed < 0:
        raise PolicyError("test_date precedes exposure_datetime")

    methods = [method] if method is not None else upper_bounds
    outcomes = {elapsed >= upper_bounds[candidate] for candidate in methods}
    if outcomes == {True}:
        return "met", None
    if outcomes == {False}:
        return "not_met", None
    return "undetermined", "test_method"
