"""Reusable OpenAI Responses API adapter for structured JSON output."""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass, replace
from time import perf_counter
from typing import Any, Callable, Mapping


DEFAULT_MODEL = "gpt-6-luna"
_SAFE_PROVIDER_PARAM_ROOTS = {
    "model", "input", "store", "max_output_tokens", "text", "reasoning",
    "service_tier", "instructions", "response_format",
}


def safe_provider_param(value: Any) -> str | None:
    """Keep bounded request parameter paths whose root is a known API field."""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.\[\]-]{0,79}", value):
        return None
    if value.split(".", 1)[0].split("[", 1)[0] not in _SAFE_PROVIDER_PARAM_ROOTS:
        return None
    return value


class OpenAIAdapterError(RuntimeError):
    """An OpenAI request failed or returned no text output."""


class ProviderRefusalError(OpenAIAdapterError):
    """A provider explicitly returned a refusal; its text is deliberately omitted."""

    category = "provider_refusal"


@dataclass(frozen=True)
class OpenAIResponseMetadata:
    """Safe per-call metadata that excludes prompts, outputs, and credentials."""

    model: str
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    latency_ms: float
    error_type: str | None = None
    response_model: str | None = None
    response_id: str | None = None
    provider_error_type: str | None = None
    provider_status: int | None = None
    provider_code: str | None = None
    provider_param: str | None = None
    provider_request_id: str | None = None
    response_status: str | None = None
    incomplete_reason: str | None = None
    provider_schema_error: str | None = None
    output_text_length: int | None = None
    output_text_prefix_category: str | None = None
    output_type_counts: Mapping[str, int] | None = None
    reasoning_tokens: int | None = None


_SAFE_PROVIDER_CODES = {
    "authentication_error", "billing_hard_limit_reached", "context_length_exceeded",
    "insufficient_quota", "internal_error", "invalid_api_key", "invalid_request_error",
    "model_not_found", "permission_denied", "rate_limit_exceeded", "request_timeout",
    "server_error", "service_unavailable", "invalid_json_schema",
}
_SAFE_INCOMPLETE_REASONS = {"content_filter", "max_output_tokens"}
_OUTPUT_TYPE_BUCKETS = (
    "message", "reasoning", "function_call", "function_call_output", "web_search_call",
    "file_search_call", "computer_call", "image_generation_call", "code_interpreter_call",
    "mcp_call", "refusal", "output_text", "input_text", "summary_text", "unknown_bucket",
)


class OpenAIResponsesAdapter:
    """Call the Responses API with strict JSON Schema output."""

    def __init__(
        self,
        model: str | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        max_output_tokens: int = 512,
        reasoning_effort: str | None = None,
        service_tier: str | None = None,
        client: Any | None = None,
        on_response: Callable[[OpenAIResponseMetadata], None] | None = None,
    ) -> None:
        if client is None:
            from dotenv import load_dotenv

            load_dotenv(override=False)

        configured_timeout = self._configured_timeout(timeout)
        configured_retries = self._configured_retries(max_retries)
        if (
            isinstance(configured_timeout, bool)
            or not isinstance(configured_timeout, (int, float))
            or not math.isfinite(configured_timeout)
            or configured_timeout <= 0
        ):
            raise ValueError("timeout must be a finite positive number")
        if (
            isinstance(configured_retries, bool)
            or not isinstance(configured_retries, int)
            or configured_retries < 0
        ):
            raise ValueError("max_retries must be a non-negative integer")
        if (
            isinstance(max_output_tokens, bool)
            or not isinstance(max_output_tokens, int)
            or max_output_tokens < 1
        ):
            raise ValueError("max_output_tokens must be a positive integer")
        if reasoning_effort is not None and (
            not isinstance(reasoning_effort, str)
            or reasoning_effort not in {"none", "low", "medium", "high", "xhigh", "max"}
        ):
            raise ValueError("reasoning_effort must be one of none, low, medium, high, xhigh, max")
        if service_tier is not None and (not isinstance(service_tier, str) or service_tier != "default"):
            raise ValueError("service_tier must be default when explicitly configured")

        configured_model = model or os.getenv("OPENAI_MODEL", "").strip() or DEFAULT_MODEL
        self.model = configured_model
        self.timeout = float(configured_timeout)
        self.max_retries = configured_retries
        self.max_output_tokens = max_output_tokens
        self.reasoning_effort = reasoning_effort
        self.service_tier = service_tier
        self._on_response = on_response
        self._api_error_type: type[BaseException] | tuple[type[BaseException], ...] = ()

        if client is None:
            from openai import APIError, OpenAI

            self._api_error_type = APIError
            if not os.getenv("OPENAI_API_KEY", "").strip():
                raise OpenAIAdapterError(
                    "OPENAI_API_KEY is not set. Set it in .env or the process environment."
                )
            client = OpenAI(timeout=self.timeout, max_retries=self.max_retries)
        self._client = client

    def create_structured_response(
        self,
        *,
        input: str,
        schema_name: str,
        schema: Mapping[str, object],
        instructions: str | None = None,
    ) -> str:
        """Return the model's JSON text for the supplied strict JSON Schema."""
        request: dict[str, object] = {
            "model": self.model,
            "input": input,
            "store": False,
            "max_output_tokens": self.max_output_tokens,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": schema_name,
                    "schema": dict(schema),
                    "strict": True,
                }
            },
        }
        if self.reasoning_effort is not None:
            request["reasoning"] = {"effort": self.reasoning_effort}
        if self.service_tier is not None:
            request["service_tier"] = self.service_tier
        if instructions is not None:
            request["instructions"] = instructions

        started = perf_counter()
        try:
            response = self._client.responses.create(**request)
        except Exception as error:
            if not self._is_api_error(error):
                raise
            provider_type = self._safe_type_name(type(error).__name__)
            provider_status = self._safe_status(getattr(error, "status_code", None))
            provider_code = self._safe_provider_code(getattr(error, "code", None))
            provider_param = self._safe_provider_param(getattr(error, "param", None))
            provider_request_id = self._safe_request_id(getattr(error, "request_id", None))
            self._report(OpenAIResponseMetadata(
                    model=self.model,
                    input_tokens=None,
                    output_tokens=None,
                    total_tokens=None,
                    latency_ms=(perf_counter() - started) * 1000,
                    error_type=provider_type,
                    provider_error_type=provider_type,
                    provider_status=provider_status,
                    provider_code=provider_code,
                    provider_param=provider_param,
                    provider_request_id=provider_request_id,
                    provider_schema_error=self._safe_schema_error(error),
                ))
            diagnostic = self._format_provider_diagnostic(
                provider_type, provider_status, provider_code, provider_param, provider_request_id
            )
            raise OpenAIAdapterError(
                f"OpenAI Responses API request failed ({diagnostic})."
            ) from error

        usage = self._field(response, "usage")
        output_text = self._field(response, "output_text")
        metadata = OpenAIResponseMetadata(
            model=self.model,
            input_tokens=self._usage_value(usage, "input_tokens"),
            output_tokens=self._usage_value(usage, "output_tokens"),
            total_tokens=self._usage_value(usage, "total_tokens"),
            latency_ms=(perf_counter() - started) * 1000,
            response_model=getattr(response, "model", None) if isinstance(getattr(response, "model", None), str) else None,
            response_id=getattr(response, "id", None) if isinstance(getattr(response, "id", None), str) else None,
            response_status=self._safe_response_status(getattr(response, "status", None)),
            incomplete_reason=self._safe_incomplete_reason(response),
            output_text_length=len(output_text) if isinstance(output_text, str) else None,
            output_text_prefix_category=self._output_text_prefix_category(output_text),
            output_type_counts=self._output_type_counts(response),
            reasoning_tokens=self._reasoning_tokens(usage),
        )
        if self._has_provider_refusal(response):
            self._report(replace(metadata, error_type=ProviderRefusalError.category))
            raise ProviderRefusalError("OpenAI Responses API returned a provider refusal.")
        if metadata.response_status == "incomplete":
            metadata = replace(metadata, error_type="IncompleteResponse")
            self._report(metadata)
            reason = f" reason={metadata.incomplete_reason}" if metadata.incomplete_reason else ""
            raise OpenAIAdapterError(f"OpenAI Responses API returned an incomplete response.{reason}")
        self._report(metadata)
        if not isinstance(output_text, str) or not output_text:
            raise OpenAIAdapterError("OpenAI Responses API returned no text output.")
        return output_text

    def _is_api_error(self, error: Exception) -> bool:
        if isinstance(error, (TimeoutError, ConnectionError)):
            return True
        if self._api_error_type and isinstance(error, self._api_error_type):
            return True
        return any(base.__name__ == "APIError" for base in type(error).__mro__)

    @staticmethod
    def _usage_value(usage: Any, name: str) -> int | None:
        value = getattr(usage, name, None)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    @classmethod
    def _reasoning_tokens(cls, usage: Any) -> int | None:
        details = cls._field(usage, "output_tokens_details")
        value = cls._field(details, "reasoning_tokens")
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

    @staticmethod
    def _output_text_prefix_category(output_text: Any) -> str | None:
        if not isinstance(output_text, str):
            return None
        prefix = output_text.lstrip()
        if not prefix:
            return "empty"
        if prefix.startswith("```"):
            return "markdown_fence"
        if prefix.startswith("{"):
            return "json_object"
        if prefix.startswith("["):
            return "json_array"
        return "other"

    @classmethod
    def _output_type_counts(cls, response: Any) -> dict[str, int]:
        """Count only fixed, known output/content type buckets; never retain vendor labels."""
        counts: dict[str, int] = {}

        def add(value: Any) -> None:
            bucket = value if isinstance(value, str) and value in _OUTPUT_TYPE_BUCKETS else "unknown_bucket"
            counts[bucket] = counts.get(bucket, 0) + 1

        output = cls._field(response, "output")
        if isinstance(output, (list, tuple)):
            for item in output:
                add(cls._field(item, "type"))
                content = cls._field(item, "content")
                if isinstance(content, (list, tuple)):
                    for part in content:
                        add(cls._field(part, "type"))
        else:
            choices = cls._field(response, "choices")
            if isinstance(choices, (list, tuple)):
                for choice in choices:
                    message = cls._field(choice, "message")
                    if message is not None:
                        add("message")
                        if cls._field(message, "content") is not None:
                            add("output_text")
        return counts

    @staticmethod
    def _safe_type_name(value: Any) -> str | None:
        return value if isinstance(value, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,63}", value) else None

    @staticmethod
    def _safe_status(value: Any) -> int | None:
        return value if isinstance(value, int) and not isinstance(value, bool) and 100 <= value <= 599 else None

    @staticmethod
    def _safe_schema_error(error: Any) -> str | None:
        if getattr(error, "code", None) != "invalid_json_schema":
            return None
        body = getattr(error, "body", None)
        if isinstance(body, Mapping) and isinstance(body.get("error"), Mapping):
            body = body["error"]
        message = body.get("message") if isinstance(body, Mapping) else None
        if not isinstance(message, str):
            return "schema_validation_error"
        reason = ("newline_in_string_constant" if ("\n" in message or "\\n" in message)
                  and "string" in message.lower() else "schema_validation_error")
        allowed = {"properties", "items", "anyOf", "required", "additionalProperties", "enum", "type",
                   "fact_updates", "field_key", "event_ref", "status", "value", "source_refs", "correction",
                   "time_precision", "reason", "time_text", "kind", "source_id", "quote", "version",
                   "summary_claims", "basic_data", "main_needs", "known_facts", "education",
                   "information_status", "handoff", "end_reason"}
        context = re.search(r"context=\(([^)]{0,1000})\)", message)
        path = []
        if context:
            for token in re.findall(r"'([^']*)'", context.group(1)):
                path.append(token if token in allowed or (token.isdigit() and len(token) <= 4) else "unknown")
        return (reason + (";path=" + ".".join(path) if path else ""))[:768]

    @staticmethod
    def _safe_provider_code(value: Any) -> str | None:
        return value if isinstance(value, str) and value in _SAFE_PROVIDER_CODES else None

    @staticmethod
    def _safe_provider_param(value: Any) -> str | None:
        return safe_provider_param(value)

    @staticmethod
    def _safe_request_id(value: Any) -> str | None:
        return value if isinstance(value, str) and re.fullmatch(r"req_[A-Za-z0-9_-]{1,64}", value) else None

    @staticmethod
    def _safe_response_status(value: Any) -> str | None:
        allowed = {"completed", "incomplete", "failed", "in_progress", "cancelled", "queued"}
        return value if isinstance(value, str) and value in allowed else None

    @staticmethod
    def _safe_incomplete_reason(response: Any) -> str | None:
        details = getattr(response, "incomplete_details", None)
        reason = getattr(details, "reason", None)
        return reason if isinstance(reason, str) and reason in _SAFE_INCOMPLETE_REASONS else None

    @classmethod
    def _has_provider_refusal(cls, response: Any) -> bool:
        """Recognize explicit refusal markers without reading or retaining their text."""
        output = cls._field(response, "output")
        if isinstance(output, (list, tuple)):
            for item in output:
                content = cls._field(item, "content")
                if not isinstance(content, (list, tuple)):
                    continue
                if any(cls._field(part, "type") == "refusal" for part in content):
                    return True

        # Compatibility with legacy Chat Completions response objects.
        choices = cls._field(response, "choices")
        if isinstance(choices, (list, tuple)):
            for choice in choices:
                message = cls._field(choice, "message")
                refusal = cls._field(message, "refusal")
                if isinstance(refusal, str) and refusal.strip():
                    return True
        return False

    @staticmethod
    def _field(value: Any, name: str) -> Any:
        if isinstance(value, Mapping):
            return value.get(name)
        return getattr(value, name, None)

    @staticmethod
    def _format_provider_diagnostic(provider_type: str | None, status: int | None,
                                    code: str | None, param: str | None,
                                    request_id: str | None) -> str:
        fields = [f"provider={provider_type or 'unknown'}"]
        if status is not None:
            fields.append(f"status={status}")
        if code is not None:
            fields.append(f"code={code}")
        if param is not None:
            fields.append(f"param={param}")
        if request_id is not None:
            fields.append(f"request_id={request_id}")
        return ", ".join(fields)

    def _report(self, metadata: OpenAIResponseMetadata) -> None:
        if self._on_response is not None:
            self._on_response(metadata)

    @staticmethod
    def _configured_timeout(value: float | None) -> float | str:
        raw = value if value is not None else os.getenv("OPENAI_TIMEOUT_SECONDS", "30")
        if isinstance(raw, str):
            try:
                return float(raw)
            except ValueError as error:
                raise ValueError("OPENAI_TIMEOUT_SECONDS must be a finite positive number") from error
        return raw

    @staticmethod
    def _configured_retries(value: int | None) -> int | str:
        raw = value if value is not None else os.getenv("OPENAI_MAX_RETRIES", "2")
        if isinstance(raw, str):
            try:
                return int(raw)
            except ValueError as error:
                raise ValueError("OPENAI_MAX_RETRIES must be a non-negative integer") from error
        return raw
