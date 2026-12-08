"""Shared examples are executable contracts for all work lines."""
import json
from pathlib import Path

import jsonschema

from clinical_warrant.shared.domain.interview_contracts import FactStatus, VisibleContext


ROOT = Path(__file__).resolve().parents[1] / "contracts/interview/v1"


def test_shared_examples_and_six_states():
    schema = json.loads((ROOT / "schema.json").read_text(encoding="utf-8"))
    examples = json.loads((ROOT / "examples.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    for name, value in examples.items():
        if name == "fact_updates":
            for item in value:
                jsonschema.validate(item, {**schema, "$ref": "#/$defs/fact_update"})
        else:
            jsonschema.validate(value, {**schema, "$ref": f"#/$defs/{name}"})
    assert {item["status"] for item in examples["fact_updates"]} == {s.value for s in FactStatus}
    assert not {"hidden_profile", "reference_labels", "reveal_ledger", "state"} & set(VisibleContext.__dataclass_fields__)
