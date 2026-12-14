"""Shared allowlists and sanitizers for provider diagnostics."""
from __future__ import annotations

import re
from typing import Any


SAFE_PROVIDER_PARAM_ROOTS = {
    "model", "input", "store", "max_output_tokens", "text", "reasoning",
    "service_tier", "instructions", "response_format",
}


def safe_provider_param(value: Any) -> str | None:
    """Keep bounded request parameter paths rooted at a known API field."""
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.\[\]-]{0,79}", value):
        return None
    if value.split(".", 1)[0].split("[", 1)[0] not in SAFE_PROVIDER_PARAM_ROOTS:
        return None
    return value
