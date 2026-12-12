"""Small, offline-safe helpers for DEV-005 live-run diagnostics.

These helpers never read credentials. The caller supplies the exact in-memory
secret only to redact it from diagnostics captured from a child process.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any


_AUTHORIZATION_LINE = re.compile(r"(?im)(\bauthorization\s*[:=]\s*)(?:bearer\s+)?[^\r\n]+")
_BEARER = re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._~+/-]+=*")
_TOKENISH = re.compile(r"(?i)\b(?:sk|sess|key|token|ghp|github_pat)[-_][A-Za-z0-9_-]{8,}\b")
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)(\b(?:openai[_-]?api[_-]?key|api[_-]?key|access[_-]?token|refresh[_-]?token)\b\s*[:=]\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|[^\s,;]+)"
)


def sanitize_diagnostic_text(text: str, secret: str | None = None) -> str:
    """Redact credential-shaped strings while retaining useful error/path text."""
    if secret:
        text = text.replace(secret, "[REDACTED_SECRET]")
    text = _AUTHORIZATION_LINE.sub(r"\1[REDACTED]", text)
    text = _BEARER.sub("Bearer [REDACTED]", text)
    text = _TOKENISH.sub("[REDACTED_TOKEN]", text)
    text = _SECRET_ASSIGNMENT.sub(r"\1[REDACTED]", text)
    return text


def read_checkpoint_snapshot(
    path: str | Path,
    *,
    attempts: int = 4,
    retry_delay: float = 0.05,
) -> dict[str, Any] | None:
    """Read a checkpoint into memory, closing the file before parsing/waiting.

    Windows sharing violations and transient partial/replace states are retried.
    No file handle is held during JSON parsing or the retry delay.
    """
    checkpoint = Path(path)
    for attempt in range(max(1, attempts)):
        try:
            with checkpoint.open("rb") as handle:
                payload = handle.read()
            decoded = payload.decode("utf-8")
            result = json.loads(decoded)
            return result if isinstance(result, dict) else None
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            if attempt + 1 >= max(1, attempts):
                return None
            time.sleep(max(0.0, retry_delay))
    return None
