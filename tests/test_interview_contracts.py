"""Shared examples are executable contracts for all work lines."""
import json
from pathlib import Path

import jsonschema
import pytest

from clinical_warrant.shared.domain.interview_contracts import FactStatus, RunConfig, VisibleContext


ROOT = Path(__file__).resolve().parents[1] / "contracts/interview/v1"


def test_shared_examples_and_six_states():
    schema = json.loads((ROOT / "schema.json").read_text(encoding="utf-8"))
    examples = json.loads((ROOT / "examples.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    catalog = {"$schema": schema["$schema"], "$defs": schema["$defs"]}
    for name, value in examples.items():
        if name == "fact_updates":
            for item in value:
                jsonschema.validate(item, {**catalog, "$ref": "#/$defs/fact_update"})
        else:
            jsonschema.validate(value, {**catalog, "$ref": f"#/$defs/{name}"})
    assert {item["status"] for item in examples["fact_updates"]} == {s.value for s in FactStatus}
    assert not {"hidden_profile", "reference_labels", "reveal_ledger", "state"} & set(VisibleContext.__dataclass_fields__)


def test_route_fixtures_and_private_fields_rejected():
    schema = json.loads((ROOT / "schema.json").read_text(encoding="utf-8"))
    routes = json.loads((ROOT / "http-examples.json").read_text(encoding="utf-8"))
    catalog = {"$schema": schema["$schema"], "$defs": schema["$defs"]}
    for route in routes:
        jsonschema.validate(route["response"], {**catalog, "$ref": f"#/$defs/{route['response_definition']}"})
    session = next(route["response"] for route in routes if route["response_definition"] == "session")
    for key in ("hidden_profile", "reveal_ledger", "group", "raw_output", "pre_control_output", "usage_records"):
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate({**session, key: "private"}, {**catalog, "$ref": "#/$defs/session"})


def test_fact_evidence_and_root_validation_are_not_permissive():
    schema = json.loads((ROOT / "schema.json").read_text(encoding="utf-8"))
    examples = json.loads((ROOT / "examples.json").read_text(encoding="utf-8"))
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({"arbitrary": "payload"}, schema)
    fact_schema = {"$defs": schema["$defs"], "$ref": "#/$defs/fact_update"}
    for fact in examples["fact_updates"]:
        if fact["status"] in {"known", "unknown", "declined", "not_applicable"}:
            with pytest.raises(jsonschema.ValidationError):
                jsonschema.validate({**fact, "source_refs": []}, fact_schema)


def test_runtime_config_does_not_coerce_invalid_external_settings():
    for override in ({"model": 123}, {"max_calls": True}, {"max_attempts": 0},
                     {"time_anchor": "2026-12-08"}, {"time_anchor": "not-a-time"}):
        with pytest.raises(ValueError):
            RunConfig(**{"model": "fake", **override})
