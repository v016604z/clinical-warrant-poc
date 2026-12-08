"""Derive the displayed summary without discarding the provider's raw draft."""
from __future__ import annotations

from typing import Any, Mapping


def summary_text(final_output: Mapping[str, Any] | None) -> str:
    if not final_output:
        return ""
    raw = final_output.get("raw_output")
    if isinstance(raw, str) and raw.strip():
        return raw
    claims = final_output.get("summary_claims") or []
    texts = [claim.get("text", "") for claim in claims if isinstance(claim, Mapping) and isinstance(claim.get("text"), str)]
    rendered = "\n".join(text for text in texts if text.strip())
    return rendered if rendered else (raw if isinstance(raw, str) else "")
