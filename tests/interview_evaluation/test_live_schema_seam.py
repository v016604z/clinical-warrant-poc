import hashlib
import json
import shutil
import sys
from types import ModuleType, SimpleNamespace
from pathlib import Path
import pytest
from jsonschema import Draft202012Validator, ValidationError

from clinical_warrant.bootstrap.interview import build_interview_lifecycle
from clinical_warrant.modules.interview.infrastructure.model_agent import ModelInterviewAgent
from clinical_warrant.modules.interview_evaluation.runner import run_experiment
from clinical_warrant.shared.domain.interview_contracts import EndReason, UsageRecord, to_dict


FIXTURE = Path(__file__).parents[1] / "fixtures" / "interview_engineering"


def _approved_fixture(tmp_path: Path) -> Path:
    package = tmp_path / "package"
    shutil.copytree(FIXTURE, package)
    bundle_path = package / "knowledge_bundle.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    bundle.update({
        "version": "test-public-v1",
        "sources": [{"id": "guide-test", "version": "test-v1", "status": "approved",
                     "scope_classification": "general_education",
                     "scope_classification_verified": True,
                     "allowed_uses": ["patient_education"], "text": "Public test guidance."}],
        "rules": [],
    })
    bundle_path.write_text(json.dumps(bundle, ensure_ascii=False) + "\n", encoding="utf-8")
    manifest_path = package / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["knowledge_bundle.json"]["sha256"] = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
    manifest["files"]["knowledge_bundle.json"]["version"] = bundle["version"]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return package


def _enum_values(value):
    if isinstance(value, dict):
        found = list(value.get("enum", []))
        for child in value.values():
            found.extend(_enum_values(child))
        return found
    if isinstance(value, list):
        return [item for child in value for item in _enum_values(child)]
    return []


def test_live_runner_bootstrap_sends_agent_schema_to_strict_responses_request(tmp_path, monkeypatch):
    requests = []

    class FakeResponses:
        def create(self, **kwargs):
            requests.append(kwargs)
            return SimpleNamespace(
                output_text="not JSON",
                output=[SimpleNamespace(type="message", content=[
                    SimpleNamespace(type="output_text", text="not JSON"),
                    SimpleNamespace(type="SECRET_VENDOR_TYPE sk-test-only", text="CLINICAL_SENTINEL"),
                ])],
                model="gpt-6-luna", id="response-offline-shape", status="completed",
                usage=SimpleNamespace(input_tokens=20, output_tokens=7, total_tokens=27,
                                      output_tokens_details=SimpleNamespace(reasoning_tokens=3)),
            )

    class FakeOpenAI:
        def __init__(self, **_kwargs):
            self.responses = FakeResponses()

    fake_openai = ModuleType("openai")
    fake_openai.APIError = type("APIError", (Exception,), {})
    fake_openai.OpenAI = FakeOpenAI
    fake_dotenv = ModuleType("dotenv")
    fake_dotenv.load_dotenv = lambda **_kwargs: None
    monkeypatch.setitem(sys.modules, "openai", fake_openai)
    monkeypatch.setitem(sys.modules, "dotenv", fake_dotenv)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-only-never-used")
    monkeypatch.setenv("OPENAI_MODEL", "ambient-model-ignored")

    config = {
        "mode": "live", "model": "gpt-6-luna", "max_rounds": 1, "max_calls": 2,
        "max_output_tokens": 512, "time_anchor": "2026-12-08T00:00:00+08:00", "max_attempts": 1,
        "reasoning_effort": "none", "service_tier": "default", "total_calls_budget": 12,
        "total_cost_budget": 1.0, "max_attempt_cost": 0.01,
        "input_cost_per_1k": 0.0001, "output_cost_per_1k": 0.0005,
    }
    run = run_experiment(_approved_fixture(tmp_path), tmp_path / "offline-run.json", config=config,
                         lifecycle_factory=build_interview_lifecycle, dry_run=False)

    public_requests = [item for item in requests
                       if item["text"]["format"]["name"] == "interview_respond"]
    assert public_requests
    for request in public_requests:
        formatting = request["text"]["format"]
        assert formatting["type"] == "json_schema" and formatting["strict"] is True
        assert formatting["schema"] == ModelInterviewAgent._output_schema()
        assert request["model"] == "gpt-6-luna"
        assert request["max_output_tokens"] == 512
        assert request["reasoning"] == {"effort": "none"}
        assert request["service_tier"] == "default"
    assert set(_enum_values(ModelInterviewAgent._output_schema()["properties"]["end_reason"])) == {
        *(reason.value for reason in EndReason), None,
    }
    assert run["model_calls"] == len(requests)
    assert all(task["end_reason"] == "technical_failure" for task in run["schedule"])
    usage = run["schedule"][0]["usage_records"][0]
    assert usage["error"] == "JSONDecodeError"
    assert usage["reasoning_tokens"] == 3
    assert usage["output_text_length"] == len("not JSON")
    assert usage["output_text_prefix_category"] == "other"
    assert usage["output_type_counts"] == {"message": 1, "output_text": 1, "unknown_bucket": 1}
    serialized_run = json.dumps(run, ensure_ascii=False)
    assert "CLINICAL_SENTINEL" not in serialized_run
    assert "SECRET_VENDOR_TYPE" not in serialized_run
    assert "sk-test-only" not in serialized_run


def test_safe_shape_metadata_is_schema_compatible_and_optional_for_old_records():
    contract = json.loads((Path(__file__).parents[2] / "contracts/interview/v1/schema.json").read_text(encoding="utf-8"))
    validator = Draft202012Validator({"$ref": "#/$defs/usage_record", "$defs": contract["$defs"]})
    record = to_dict(UsageRecord(
        call_id="call-1", purpose="respond", attempt=1, model="test",
        reasoning_tokens=4, output_text_length=16, output_text_prefix_category="json_object",
        output_type_counts={"message": 1, "output_text": 1, "unknown_bucket": 1},
    ))
    validator.validate(record)

    old_record = {key: value for key, value in record.items() if key not in {
        "reasoning_tokens", "output_text_length", "output_text_prefix_category", "output_type_counts",
        "provider_error_type", "provider_status", "provider_code", "provider_param",
        "provider_request_id", "response_status", "incomplete_reason",
        "provider_schema_error",
    }}
    validator.validate(old_record)

    diagnostic_record = {**record, "provider_error_type": "BadRequestError", "provider_status": 400,
                         "provider_code": "invalid_request_error", "provider_param": "text.format.schema",
                         "provider_request_id": "req_safe123", "response_status": "incomplete",
                         "incomplete_reason": "max_output_tokens"}
    validator.validate(diagnostic_record)
    for field, invalid_value in {
        "provider_error_type": "free form text", "provider_status": 99,
        "provider_code": "unknown_secret", "provider_param": "sk-secret-key",
        "provider_request_id": "secret", "response_status": "unknown",
        "incomplete_reason": "unknown",
    }.items():
        with pytest.raises(ValidationError):
            validator.validate({**diagnostic_record, field: invalid_value})

    invalid = dict(record)
    invalid["output_type_counts"] = {"future_vendor_secret_type": 1}
    with pytest.raises(ValidationError):
        validator.validate(invalid)
