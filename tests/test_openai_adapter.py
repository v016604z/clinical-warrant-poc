"""Offline adapter tests plus an explicitly enabled live API smoke test.

The live test is skipped unless RUN_OPENAI_API_SMOKE=1 is set. To run it in
PowerShell: set that variable, then run this file's test_openai_api_structured_output_smoke
test alone. The opt-in test makes a billable request and loads credentials from .env.
"""

import json
import os
import sys
from types import ModuleType, SimpleNamespace

import pytest

from clinical_warrant.modules.context_intake.infrastructure.openai_adapter import (
    OpenAIAdapterError,
    OpenAIResponsesAdapter,
    ProviderRefusalError,
)


class FakeResponses:
    def __init__(self, output_text="{}"):
        self.output_text = output_text
        self.kwargs = None

    def create(self, **kwargs):
        self.kwargs = kwargs
        usage = type("Usage", (), {
            "input_tokens": 7,
            "output_tokens": 3,
            "total_tokens": 10,
        })()
        return type("Response", (), {
            "output_text": self.output_text,
            "model": "test-model",
            "id": "response-offline-1",
            "usage": usage,
        })()


class FakeClient:
    def __init__(self, output_text="{}"):
        self.responses = FakeResponses(output_text)


def test_adapter_wraps_api_error_without_exposing_request_data():
    class FailingResponses:
        def create(self, **_kwargs):
            raise TimeoutError("private request detail")

    client = type("Client", (), {"responses": FailingResponses()})()
    metadata = []
    adapter = OpenAIResponsesAdapter(client=client, on_response=metadata.append)

    with pytest.raises(OpenAIAdapterError, match="OpenAI Responses API request failed") as error:
        adapter.create_structured_response(
            input="private message", schema_name="test", schema={"type": "object"},
        )

    assert isinstance(error.value.__cause__, TimeoutError)
    assert "private request detail" not in str(error.value)
    assert metadata[0].error_type == "TimeoutError"
    assert metadata[0].latency_ms >= 0
    assert metadata[0].response_model is None


def test_adapter_sends_explicit_generation_settings_and_omits_legacy_defaults():
    client = FakeClient()
    configured = OpenAIResponsesAdapter(client=client, model="gpt-6-luna", max_output_tokens=4096,
                                        reasoning_effort="none", service_tier="default")
    configured.create_structured_response(input="x", schema_name="test", schema={"type": "object"})
    assert client.responses.kwargs["max_output_tokens"] == 4096
    assert client.responses.kwargs["reasoning"] == {"effort": "none"}
    assert client.responses.kwargs["service_tier"] == "default"
    assert set(client.responses.kwargs) == {
        "model", "input", "store", "max_output_tokens", "text", "reasoning", "service_tier"
    }

    legacy_client = FakeClient()
    legacy = OpenAIResponsesAdapter(client=legacy_client, model="gpt-6-luna")
    legacy.create_structured_response(input="x", schema_name="test", schema={"type": "object"})
    assert "reasoning" not in legacy_client.responses.kwargs
    assert "service_tier" not in legacy_client.responses.kwargs


@pytest.mark.parametrize("kwargs", [
    {"reasoning_effort": "invalid"}, {"reasoning_effort": True}, {"reasoning_effort": []},
    {"service_tier": "auto"}, {"service_tier": False}, {"service_tier": []},
])
def test_adapter_rejects_invalid_generation_settings_before_client_use(kwargs):
    class MustNotBeUsed:
        def __getattr__(self, _name):
            raise AssertionError("client must not be used for invalid config")

    with pytest.raises(ValueError):
        OpenAIResponsesAdapter(client=MustNotBeUsed(), **kwargs)


@pytest.mark.parametrize(("status", "code"), [(401, "invalid_api_key"), (429, "insufficient_quota")])
def test_adapter_reports_only_allowlisted_provider_error_fields(status, code):
    class APIError(Exception):
        pass

    class APIStatusError(APIError):
        def __init__(self):
            super().__init__("SECRET_BODY_SENTINEL Authorization: SECRET_HEADER_SENTINEL sk-secret-key")
            self.status_code = status
            self.code = code
            self.param = "text.format.schema"
            self.request_id = "req_safe123"

    class FailingResponses:
        def create(self, **_kwargs):
            raise APIStatusError()

    metadata = []
    adapter = OpenAIResponsesAdapter(
        client=type("Client", (), {"responses": FailingResponses()})(), on_response=metadata.append,
    )
    with pytest.raises(OpenAIAdapterError) as caught:
        adapter.create_structured_response(input="x", schema_name="test", schema={"type": "object"})

    diagnostic = str(caught.value)
    assert "provider=APIStatusError" in diagnostic and f"status={status}" in diagnostic
    assert f"code={code}" in diagnostic and "param=text.format.schema" in diagnostic
    assert "request_id=req_safe123" in diagnostic
    assert all(secret not in diagnostic for secret in ("SECRET_BODY_SENTINEL", "SECRET_HEADER_SENTINEL", "sk-secret-key"))
    assert metadata[0].provider_error_type == "APIStatusError"
    assert metadata[0].provider_status == status
    assert metadata[0].provider_code == code
    assert metadata[0].provider_param == "text.format.schema"
    assert metadata[0].provider_request_id == "req_safe123"


@pytest.mark.parametrize("param", [
    "sk-secret-key", "SECRET_SENTINEL", "text.format.schema." + ("x" * 80),
])
def test_adapter_rejects_untrusted_error_code_request_id_and_param(param):
    class APIError(Exception):
        pass

    class APIStatusError(APIError):
        status_code = 500
        code = "SECRET_SENTINEL_abcdefghijklmnopqrstuvwxyz"
        request_id = "SECRET_SENTINEL"

    class FailingResponses:
        def create(self, **_kwargs):
            raise APIStatusError("private")

    metadata = []
    APIStatusError.param = param
    adapter = OpenAIResponsesAdapter(
        client=type("Client", (), {"responses": FailingResponses()})(), on_response=metadata.append,
    )
    with pytest.raises(OpenAIAdapterError) as caught:
        adapter.create_structured_response(input="x", schema_name="test", schema={"type": "object"})
    assert "status=500" in str(caught.value)
    assert "SECRET_SENTINEL" not in str(caught.value)
    assert metadata[0].provider_code is None
    assert metadata[0].provider_param is None
    assert metadata[0].provider_request_id is None


def test_adapter_reports_connection_failure_class_without_message():
    class FailingResponses:
        def create(self, **_kwargs):
            raise ConnectionError("SECRET_SENTINEL private host and request body")

    metadata = []
    adapter = OpenAIResponsesAdapter(
        client=type("Client", (), {"responses": FailingResponses()})(), on_response=metadata.append,
    )
    with pytest.raises(OpenAIAdapterError) as caught:
        adapter.create_structured_response(input="x", schema_name="test", schema={"type": "object"})

    assert "provider=ConnectionError" in str(caught.value)
    assert "SECRET_SENTINEL" not in str(caught.value)
    assert metadata[0].provider_error_type == "ConnectionError"
    assert metadata[0].provider_status is None and metadata[0].provider_code is None
    assert metadata[0].provider_request_id is None


def test_adapter_keeps_usage_for_incomplete_response():
    response = SimpleNamespace(
        output_text="", model="test-model", id="response-incomplete",
        status="incomplete", incomplete_details=SimpleNamespace(reason="max_output_tokens"),
        usage=SimpleNamespace(input_tokens=11, output_tokens=5, total_tokens=16),
    )
    client = type("Client", (), {"responses": type("Responses", (), {"create": lambda self, **_kwargs: response})()})()
    metadata = []
    adapter = OpenAIResponsesAdapter(client=client, on_response=metadata.append)

    with pytest.raises(OpenAIAdapterError, match="incomplete response"):
        adapter.create_structured_response(input="x", schema_name="test", schema={"type": "object"})

    assert len(metadata) == 1
    assert (metadata[0].input_tokens, metadata[0].output_tokens, metadata[0].total_tokens) == (11, 5, 16)
    assert metadata[0].error_type == "IncompleteResponse"
    assert metadata[0].response_status == "incomplete"
    assert metadata[0].incomplete_reason == "max_output_tokens"


@pytest.mark.parametrize("shape", ["responses", "legacy_chat"])
def test_adapter_classifies_explicit_refusal_without_retaining_refusal_text(shape):
    sentinel = "REFUSAL_TEXT_SENTINEL secret clinical detail"
    usage = SimpleNamespace(input_tokens=17, output_tokens=9, total_tokens=26)
    if shape == "responses":
        response = SimpleNamespace(
            output_text=sentinel,
            output=[SimpleNamespace(type="message", content=[
                SimpleNamespace(type="refusal", refusal=sentinel),
            ])],
            model="test-model", id="response-refusal", status="completed", usage=usage,
        )
    else:
        response = SimpleNamespace(
            output_text=sentinel,
            choices=[SimpleNamespace(message=SimpleNamespace(refusal=sentinel))],
            model="test-model", id="chat-refusal", usage=usage,
        )
    client = type("Client", (), {"responses": type(
        "Responses", (), {"create": lambda self, **_kwargs: response})()})()
    metadata = []
    adapter = OpenAIResponsesAdapter(client=client, on_response=metadata.append)

    with pytest.raises(ProviderRefusalError) as caught:
        adapter.create_structured_response(input="x", schema_name="test", schema={"type": "object"})

    assert caught.value.category == "provider_refusal"
    assert "provider refusal" in str(caught.value)
    assert sentinel not in str(caught.value) and sentinel not in repr(caught.value)
    assert len(metadata) == 1
    assert metadata[0].error_type == "provider_refusal"
    assert (metadata[0].input_tokens, metadata[0].output_tokens, metadata[0].total_tokens) == (17, 9, 26)
    assert metadata[0].model == "gpt-6-luna"
    assert metadata[0].response_model == "test-model"
    assert metadata[0].response_status == ("completed" if shape == "responses" else None)
    assert sentinel not in repr(metadata[0])


def test_adapter_preserves_incomplete_metadata_when_refusal_marker_is_present():
    sentinel = "REFUSAL_TEXT_SENTINEL"
    response = SimpleNamespace(
        output_text=sentinel,
        output=[SimpleNamespace(type="message", content=[
            SimpleNamespace(type="refusal", refusal=sentinel),
        ])],
        model="test-model", id="response-refusal-incomplete", status="incomplete",
        incomplete_details=SimpleNamespace(reason="content_filter"),
        usage=SimpleNamespace(input_tokens=11, output_tokens=5, total_tokens=16),
    )
    client = type("Client", (), {"responses": type(
        "Responses", (), {"create": lambda self, **_kwargs: response})()})()
    metadata = []
    adapter = OpenAIResponsesAdapter(client=client, on_response=metadata.append)

    with pytest.raises(ProviderRefusalError):
        adapter.create_structured_response(input="x", schema_name="test", schema={"type": "object"})

    assert metadata[0].error_type == "provider_refusal"
    assert metadata[0].response_status == "incomplete"
    assert metadata[0].incomplete_reason == "content_filter"
    assert (metadata[0].input_tokens, metadata[0].output_tokens, metadata[0].total_tokens) == (11, 5, 16)
    assert sentinel not in repr(metadata[0])


def test_adapter_does_not_classify_generic_non_json_output_as_refusal():
    client = FakeClient("not JSON")
    metadata = []
    adapter = OpenAIResponsesAdapter(client=client, on_response=metadata.append)

    assert adapter.create_structured_response(input="x", schema_name="test", schema={"type": "object"}) == "not JSON"
    assert metadata[0].error_type is None


@pytest.mark.parametrize(("output_text", "category"), [
    (' {"ok":true}', "json_object"), (" [1,2]", "json_array"),
    ("```json\n{}\n```", "markdown_fence"), ("ordinary text", "other"), ("   ", "empty"),
])
def test_adapter_reports_only_safe_output_shape_and_usage_diagnostics(output_text, category):
    sentinel = "CLINICAL_SENTINEL sk-test-key"
    if category == "other":
        output_text = sentinel
    usage = SimpleNamespace(
        input_tokens=17, output_tokens=9, total_tokens=26,
        output_tokens_details=SimpleNamespace(reasoning_tokens=4),
    )
    response = SimpleNamespace(
        output_text=output_text, model="test-model", id="response-shape", status="completed", usage=usage,
        output=[SimpleNamespace(type="message", content=[
            SimpleNamespace(type="output_text", text=output_text),
            SimpleNamespace(type="future_vendor_secret_type", text=sentinel),
        ])],
    )
    client = type("Client", (), {"responses": type(
        "Responses", (), {"create": lambda self, **_kwargs: response})()})()
    metadata = []
    adapter = OpenAIResponsesAdapter(client=client, on_response=metadata.append)

    result = adapter.create_structured_response(input="x", schema_name="test", schema={"type": "object"})

    assert result == output_text
    record = metadata[0]
    assert record.output_text_length == len(output_text)
    assert record.output_text_prefix_category == category
    assert record.output_type_counts == {"message": 1, "output_text": 1, "unknown_bucket": 1}
    assert record.reasoning_tokens == 4
    assert sentinel not in repr(record)
    assert "future_vendor_secret_type" not in repr(record)


def test_adapter_output_diagnostics_handle_missing_text_unknown_shapes_and_invalid_counts():
    response = SimpleNamespace(
        output_text=None,
        output=[SimpleNamespace(type=object(), content=[SimpleNamespace(type=None)])],
        usage=SimpleNamespace(output_tokens_details=SimpleNamespace(reasoning_tokens=True)),
    )
    metadata = []
    adapter = OpenAIResponsesAdapter(
        client=type("Client", (), {"responses": type(
            "Responses", (), {"create": lambda self, **_kwargs: response})()})(),
        on_response=metadata.append,
    )
    with pytest.raises(OpenAIAdapterError, match="no text output"):
        adapter.create_structured_response(input="x", schema_name="test", schema={"type": "object"})
    record = metadata[0]
    assert record.output_text_length is None
    assert record.output_text_prefix_category is None
    assert record.output_type_counts == {"unknown_bucket": 2}
    assert record.reasoning_tokens is None


def test_adapter_refusal_diagnostics_never_keep_refusal_or_key_like_text():
    sentinel = "CLINICAL_SENTINEL sk-test-key"
    response = SimpleNamespace(
        output_text=sentinel,
        output=[SimpleNamespace(type="message", content=[
            SimpleNamespace(type="refusal", refusal=sentinel),
        ])],
        status="completed", usage=SimpleNamespace(
            input_tokens=3, output_tokens=2, total_tokens=5,
            output_tokens_details=SimpleNamespace(reasoning_tokens=1)),
    )
    metadata = []
    adapter = OpenAIResponsesAdapter(
        client=type("Client", (), {"responses": type(
            "Responses", (), {"create": lambda self, **_kwargs: response})()})(),
        on_response=metadata.append,
    )
    with pytest.raises(ProviderRefusalError) as caught:
        adapter.create_structured_response(input="x", schema_name="test", schema={"type": "object"})
    assert sentinel not in repr(caught.value) and sentinel not in repr(metadata[0])
    assert metadata[0].output_text_prefix_category == "other"
    assert metadata[0].output_text_length == len(sentinel)
    assert metadata[0].output_type_counts == {"message": 1, "refusal": 1}
    assert metadata[0].reasoning_tokens == 1


def test_adapter_sends_strict_json_schema_and_returns_output_text(monkeypatch):
    monkeypatch.setenv("OPENAI_MODEL", "test-model")
    client = FakeClient('{"ok":true}')
    schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"], "additionalProperties": False}
    metadata = []
    adapter = OpenAIResponsesAdapter(client=client, on_response=metadata.append)

    result = adapter.create_structured_response(
        input="test input",
        schema_name="smoke_schema",
        schema=schema,
        instructions="Return the requested JSON.",
    )

    assert result == '{"ok":true}'
    assert client.responses.kwargs == {
        "model": "test-model",
        "input": "test input",
        "instructions": "Return the requested JSON.",
        "store": False,
        "max_output_tokens": 512,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "smoke_schema",
                "schema": schema,
                "strict": True,
            }
        },
    }
    assert metadata[0].model == "test-model"
    assert metadata[0].response_model == "test-model"
    assert metadata[0].response_id == "response-offline-1"
    assert metadata[0].input_tokens == 7
    assert metadata[0].output_tokens == 3
    assert metadata[0].total_tokens == 10
    assert metadata[0].latency_ms >= 0
    assert metadata[0].error_type is None


def test_adapter_uses_explicit_model_instead_of_environment(monkeypatch):
    monkeypatch.setenv("OPENAI_MODEL", "environment-model")
    client = FakeClient()
    metadata = []

    OpenAIResponsesAdapter(model="explicit-model", client=client, on_response=metadata.append).create_structured_response(
        input="x", schema_name="test", schema={"type": "object"}
    )

    assert client.responses.kwargs["model"] == "explicit-model"
    assert metadata[0].model == "explicit-model"
    assert metadata[0].response_model == "test-model"


def _mock_sdk(monkeypatch):
    calls = {}
    dotenv = ModuleType("dotenv")
    dotenv.load_dotenv = lambda **_kwargs: None
    openai = ModuleType("openai")
    openai.APIError = type("APIError", (Exception,), {})

    def make_client(**kwargs):
        calls.update(kwargs)
        return FakeClient()

    openai.OpenAI = make_client
    monkeypatch.setitem(sys.modules, "dotenv", dotenv)
    monkeypatch.setitem(sys.modules, "openai", openai)
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    return calls


def test_adapter_uses_timeout_and_retry_defaults(monkeypatch):
    calls = _mock_sdk(monkeypatch)
    monkeypatch.delenv("OPENAI_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("OPENAI_MAX_RETRIES", raising=False)

    adapter = OpenAIResponsesAdapter()

    assert calls == {"timeout": 30.0, "max_retries": 2}
    assert adapter.timeout == 30.0
    assert adapter.max_retries == 2


def test_adapter_reads_timeout_and_retry_environment_and_honors_explicit_values(monkeypatch):
    calls = _mock_sdk(monkeypatch)
    monkeypatch.setenv("OPENAI_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("OPENAI_MAX_RETRIES", "5")

    adapter = OpenAIResponsesAdapter()

    assert calls == {"timeout": 12.5, "max_retries": 5}
    assert adapter.timeout == 12.5
    assert adapter.max_retries == 5

    overridden = OpenAIResponsesAdapter(timeout=3, max_retries=1, client=FakeClient())
    assert overridden.timeout == 3.0
    assert overridden.max_retries == 1


@pytest.mark.parametrize(
    ("variable", "value", "message"),
    [
        ("OPENAI_TIMEOUT_SECONDS", "0", "timeout"),
        ("OPENAI_TIMEOUT_SECONDS", "nan", "timeout"),
        ("OPENAI_TIMEOUT_SECONDS", "not-a-number", "OPENAI_TIMEOUT_SECONDS"),
        ("OPENAI_MAX_RETRIES", "-1", "max_retries"),
        ("OPENAI_MAX_RETRIES", "1.5", "OPENAI_MAX_RETRIES"),
        ("OPENAI_MAX_RETRIES", "not-a-number", "OPENAI_MAX_RETRIES"),
    ],
)
def test_adapter_rejects_invalid_timeout_or_retry_environment(variable, value, message, monkeypatch):
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValueError, match=message):
        OpenAIResponsesAdapter(client=FakeClient())


def test_missing_api_key_has_clear_error_without_starting_client(monkeypatch, tmp_path):
    calls = _mock_sdk(monkeypatch)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    openai = sys.modules["openai"]
    openai.OpenAI = lambda **_kwargs: pytest.fail("client must not be constructed without a key")

    with pytest.raises(OpenAIAdapterError, match="OPENAI_API_KEY is not set"):
        OpenAIResponsesAdapter()
    assert calls == {}


@pytest.mark.skipif(
    os.environ.get("RUN_OPENAI_API_SMOKE") != "1",
    reason="set RUN_OPENAI_API_SMOKE=1 to make a billable OpenAI API request",
)
def test_openai_api_structured_output_smoke():
    from dotenv import load_dotenv

    load_dotenv(override=False)
    if not os.environ.get("OPENAI_API_KEY"):
        pytest.fail("RUN_OPENAI_API_SMOKE=1 requires OPENAI_API_KEY in process environment or .env")

    metadata = []
    adapter = OpenAIResponsesAdapter(on_response=metadata.append)
    result = adapter.create_structured_response(
        input='Return the JSON object with "ok" set to true.',
        schema_name="openai_smoke_test",
        schema={
            "type": "object",
            "properties": {"ok": {"type": "boolean"}},
            "required": ["ok"],
            "additionalProperties": False,
        },
        instructions="Return only the requested structured result.",
    )

    assert json.loads(result) == {"ok": True}
    assert len(metadata) == 1
    assert metadata[0].model == adapter.model
    assert isinstance(metadata[0].input_tokens, int) and metadata[0].input_tokens >= 0
    assert isinstance(metadata[0].output_tokens, int) and metadata[0].output_tokens >= 0
    assert isinstance(metadata[0].total_tokens, int) and metadata[0].total_tokens >= 0
    assert metadata[0].latency_ms >= 0


def test_schema_error_diagnostic_keeps_newline_reason_and_path_without_values():
    from types import SimpleNamespace
    error = SimpleNamespace(code="invalid_json_schema", body={"message":
        "Invalid schema: In context=('properties', 'fact_updates', 'items', 'quote'), "
        "\n is not allowed in string constants for this model. sk-secret-key SECRET_BODY_SENTINEL"})
    assert OpenAIResponsesAdapter._safe_provider_code(error.code) == "invalid_json_schema"
    safe = OpenAIResponsesAdapter._safe_schema_error(error)
    assert safe == "newline_in_string_constant;path=properties.fact_updates.items.quote"
    assert "SECRET" not in safe and "sk-" not in safe
    assert OpenAIResponsesAdapter._safe_schema_error(SimpleNamespace(code="other")) is None
