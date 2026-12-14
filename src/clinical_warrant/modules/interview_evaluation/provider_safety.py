"""Provider error classification used by the live interview runner."""
from __future__ import annotations

import re
from typing import Any, Mapping


_CRITICAL_PROVIDER_CODES = {
    "insufficient_quota",
    "billing_hard_limit_reached",
    "model_not_found",
    "permission_denied",
    "authentication_error",
    "invalid_api_key",
    "invalid_request_error",
    "invalid_json_schema",
}
_CRITICAL_PROVIDER_TYPES = {
    "AuthenticationError",
    "PermissionDeniedError",
    "NotFoundError",
    "ModelNotFoundError",
    "BadRequestError",
    "APIConnectionError",
    "APITimeoutError",
    "ConnectionError",
    "TimeoutError",
    "InternalServerError",
}


def provider_error_details(error: Any) -> dict[str, Any]:
    """Extract only allowlisted provider diagnostics from a usage error string."""
    value = error if isinstance(error, str) else ""
    provider = re.search(r"(?:^|[\s(])provider=([A-Za-z][A-Za-z0-9]{0,63})", value)
    status = re.search(r"(?:^|[\s(])status=(\d{3})", value)
    code = re.search(r"(?:^|[\s(])code=([a-z0-9_]{1,80})", value)
    return {
        "provider_type": provider.group(1) if provider else None,
        "http_status": int(status.group(1)) if status else None,
        "provider_code": code.group(1) if code else None,
    }


def critical_provider_error(run: Mapping[str, Any]) -> dict[str, Any] | None:
    """Return the first classified critical provider failure in a run record."""
    schedule = run.get("schedule", [])
    if not isinstance(schedule, list):
        return None
    for session in schedule:
        if not isinstance(session, Mapping):
            continue
        records = session.get("usage_records", [])
        if not isinstance(records, list):
            continue
        for record in records:
            if not isinstance(record, Mapping):
                continue
            details = provider_error_details(record.get("error"))
            if ((details["http_status"] is not None and details["http_status"] >= 400)
                    or details["provider_code"] in _CRITICAL_PROVIDER_CODES
                    or details["provider_type"] in _CRITICAL_PROVIDER_TYPES):
                return details
    return None
