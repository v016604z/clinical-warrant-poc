from __future__ import annotations

import hashlib
import json
import subprocess
from pathlib import Path

import pytest


@pytest.fixture(scope="session")
def fixed_script_24_run_bytes() -> bytes:
    """Read the immutable historical run from Git and verify its archive lock."""
    root = Path(__file__).resolve().parents[2]
    archive = root / "evaluation-results/fixed-script-48/researcher-only/raw/runtime24"
    prior_manifest = json.loads((archive / "prior-archive-manifest.json").read_text(encoding="utf-8"))
    row = next((item for item in prior_manifest["artifacts"] if item.get("path") == "run.json"), None)
    if row is None or row.get("source_path") != "runtime-data/interview-fixed-script-24/live/run.json":
        pytest.fail("48 archive prior manifest is missing the locked historical run.json source")
    try:
        raw = subprocess.check_output(
            ["git", "show", "881d1a9c07d0571ca8dee08259e6ab379b857cca:evaluation-results/fixed-script-24/run.json"],
            cwd=root,
            stderr=subprocess.PIPE,
        )
    except (OSError, subprocess.CalledProcessError) as exc:
        pytest.fail(f"cannot read the locked historical run from Git: {exc}")
    run = json.loads(raw)
    if len(raw) != row.get("bytes") or hashlib.sha256(raw).hexdigest() != row.get("sha256"):
        pytest.fail("historical run bytes/hash do not match the 48 archive prior manifest")
    if run.get("run_id") != prior_manifest.get("run_id"):
        pytest.fail("historical run_id does not match the 48 archive prior manifest")
    return raw
