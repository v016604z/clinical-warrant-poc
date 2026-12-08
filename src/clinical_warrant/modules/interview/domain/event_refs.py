"""Stable event anchors derived only from publicly visible dialogue references."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any


def event_id_for_ref(event_ref: Any) -> str | None:
    if not isinstance(event_ref, Mapping):
        return None
    canonical = json.dumps(dict(event_ref), sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "event-" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
