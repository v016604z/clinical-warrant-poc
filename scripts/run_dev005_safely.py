"""Run the locked DEV-005 interview experiment with safe diagnostics.

The API key is loaded from one local env file into memory and passed only via
the child process environment. No credential value is printed or persisted.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence

from dotenv import dotenv_values

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.dev005_live_safety import read_checkpoint_snapshot, sanitize_diagnostic_text


ROOT = Path(__file__).resolve().parents[1]
DATASET = Path("evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212")
DEFAULT_CONFIG = Path("evaluation/interview/configs/dev005-live-gpt6-luna-retry-after-io.json")
OFFICIAL_BASE_URL = "https://api.openai.com/v1"
EXPECTED = {
    "model": "gpt-6-luna", "max_rounds": 12, "max_calls": 40,
    "max_output_tokens": 2048, "max_attempts": 1, "repetitions": 1,
    "time_anchor": "2026-12-08T00:00:00+08:00",
    "total_calls_budget": 233, "total_cost_budget": 0.93,
    "max_attempt_cost": 0.01,
    "input_cost_per_1k": 0.0001, "output_cost_per_1k": 0.0005,
}
CONFIG_FIELDS = set(EXPECTED)
INTEGER_FIELDS = {"max_rounds", "max_calls", "max_output_tokens", "max_attempts", "repetitions",
                  "total_calls_budget"}
NUMERIC_FIELDS = {"total_cost_budget", "max_attempt_cost", "input_cost_per_1k", "output_cost_per_1k"}
CRITICAL_CODES = {
    "insufficient_quota", "billing_hard_limit_reached", "model_not_found",
    "permission_denied", "authentication_error", "invalid_api_key",
}
CRITICAL_TYPES = {"AuthenticationError", "PermissionDeniedError", "NotFoundError", "ModelNotFoundError"}
_SECRET_FOR_REDACTION: str | None = None


def capture_child(command: Sequence[str], *, env: dict[str, str] | None = None,
                  secret: str | None = None) -> tuple[int, str, str]:
    """Run a short child and return stdout/stderr after credential redaction."""
    completed = subprocess.run(command, env=env, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", check=False)
    return (completed.returncode,
            sanitize_diagnostic_text(completed.stdout, secret),
            sanitize_diagnostic_text(completed.stderr, secret))


def _provider_details(error: Any) -> dict[str, Any]:
    value = error if isinstance(error, str) else ""
    provider = re.search(r"(?:^|\s)provider=([A-Za-z][A-Za-z0-9]{0,63})", value)
    status = re.search(r"(?:^|\s)status=(\d{3})", value)
    code = re.search(r"(?:^|\s)code=([a-z0-9_]{1,80})", value)
    return {
        "provider_type": provider.group(1) if provider else None,
        "http_status": int(status.group(1)) if status else None,
        "provider_code": code.group(1) if code else None,
    }


def _is_critical(record: dict[str, Any]) -> bool:
    details = _provider_details(record.get("error"))
    return (details["http_status"] in {401, 403, 429}
            or details["provider_code"] in CRITICAL_CODES
            or details["provider_type"] in CRITICAL_TYPES)


def _validate_config(config: dict[str, Any]) -> None:
    if set(config) != CONFIG_FIELDS:
        missing = sorted(CONFIG_FIELDS - set(config))
        extra = sorted(set(config) - CONFIG_FIELDS)
        raise ValueError(f"locked config keys mismatch: missing={missing}, extra={extra}")
    for key, value in EXPECTED.items():
        candidate = config[key]
        if key in INTEGER_FIELDS:
            valid_type = type(candidate) is int
        elif key in NUMERIC_FIELDS:
            valid_type = type(candidate) in (int, float)
        else:
            valid_type = type(candidate) is type(value)
        if not valid_type or candidate != value:
            raise ValueError(f"locked config mismatch: {key}")


def _key_from_file(path: Path) -> str:
    global _SECRET_FOR_REDACTION
    values = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
    key = values.get("OPENAI_API_KEY")
    values.clear()
    if not isinstance(key, str) or not key.strip():
        raise ValueError("OPENAI_API_KEY is absent or empty in the selected credential file")
    _SECRET_FOR_REDACTION = key
    return key


def _summary(run_path: Path) -> dict[str, Any] | None:
    run = read_checkpoint_snapshot(run_path)
    if run is None:
        return None
    sessions = []
    for session in run.get("schedule", []):
        if not isinstance(session, dict):
            continue
        sessions.append({
            "group": session.get("group"), "version": session.get("script_version"),
            "status": session.get("status"), "rounds": session.get("rounds_used"),
            "calls": session.get("calls_used"), "summary_status": session.get("summary_status"),
            "usage": [{
                "error": usage.get("error"), "input_tokens": usage.get("input_tokens"),
                "output_tokens": usage.get("output_tokens"), "latency_ms": usage.get("latency_ms"),
                "model": usage.get("model"),
            } for usage in session.get("usage_records", []) if isinstance(usage, dict)],
        })
    return {"run_id": run.get("run_id"), "status": run.get("status"),
            "calls_reserved": run.get("calls_reserved"), "model_calls": run.get("model_calls"),
            "known_cost_subtotal": run.get("known_cost_subtotal"),
            "cost_complete": run.get("cost_complete"), "sessions": sessions}


def run_experiment(*, mode: str, config_path: Path, output_path: Path,
                   credential_file: Path, progress_interval: float = 45.0) -> int:
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    _validate_config(config)
    if output_path.exists():
        raise FileExistsError("output path already exists")
    output_path.parent.mkdir(parents=True, exist_ok=True)

    secret: str | None = None
    env = os.environ.copy()
    if mode == "live":
        secret = _key_from_file(credential_file)
        env["OPENAI_API_KEY"] = secret
        env["OPENAI_MODEL"] = config["model"]
        env["OPENAI_BASE_URL"] = OFFICIAL_BASE_URL

    command = [sys.executable, "scripts/run_interview_experiment.py",
               "--dataset", str(DATASET), "--config", str(config_path),
               "--case-id", "DEV-005", "--output", str(output_path)]
    command.append("--live" if mode == "live" else "--dry-run")
    print(json.dumps({"started": True, "mode": mode, "output": str(output_path),
                      "model": config["model"], "calls_budget": config["total_calls_budget"],
                      "estimated_cost_threshold": config["total_cost_budget"]}), flush=True)

    child = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    first_record_seen = False
    last_note = time.monotonic()
    last_fingerprint: tuple[int, int] | None = None
    stop_reason: dict[str, Any] | None = None
    stdout = stderr = ""
    while True:
        try:
            stdout, stderr = child.communicate(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            pass

        # The helper closes the file immediately after reading bytes. JSON
        # parsing and this wait loop never hold a checkpoint handle.
        snapshot = read_checkpoint_snapshot(output_path, attempts=2, retry_delay=0.01)
        if snapshot is not None:
            fingerprint = (snapshot.get("calls_reserved", 0),
                           sum(len(s.get("usage_records", [])) for s in snapshot.get("schedule", [])
                               if isinstance(s, dict)))
            if fingerprint != last_fingerprint:
                last_fingerprint = fingerprint
                records = [(session, record) for session in snapshot.get("schedule", [])
                           if isinstance(session, dict)
                           for record in session.get("usage_records", []) if isinstance(record, dict)]
                if records and not first_record_seen:
                    session, record = records[0]
                    details = _provider_details(record.get("error"))
                    print(json.dumps({"first_model_record": True, "group": session.get("group"),
                                      "version": session.get("script_version"),
                                      "success": not bool(record.get("error")), **details,
                                      "input_tokens": record.get("input_tokens"),
                                      "output_tokens": record.get("output_tokens"),
                                      "latency_ms": record.get("latency_ms"),
                                      "provider_model": record.get("model")}), flush=True)
                    first_record_seen = True
                critical = next((record for _, record in records if _is_critical(record)), None)
                if critical is not None:
                    stop_reason = _provider_details(critical.get("error"))
                    child.terminate()
                    stdout, stderr = child.communicate()
                    break
        if time.monotonic() - last_note >= progress_interval:
            print("progress:runner_active", flush=True)
            last_note = time.monotonic()

    safe_stdout = sanitize_diagnostic_text(stdout, secret)
    safe_stderr = sanitize_diagnostic_text(stderr, secret)
    # Preserve complete sanitized stderr, including WinError code/path and any
    # traceback file/line supplied by the CLI; never echo raw headers/body.
    if safe_stderr:
        sys.stderr.write(safe_stderr)
        if not safe_stderr.endswith("\n"):
            sys.stderr.write("\n")
    try:
        child_result = json.loads(safe_stdout) if safe_stdout.strip() else None
    except json.JSONDecodeError:
        child_result = None
    print(json.dumps({"child_exit_code": child.returncode,
                      "child_stdout_json": child_result,
                      "stderr_present": bool(stderr),
                      "halted_for_critical_api_error": stop_reason,
                      "run_summary": _summary(output_path)}), flush=True)
    return child.returncode or (1 if stop_reason else 0)


def main(argv: Sequence[str] | None = None) -> int:
    global _SECRET_FOR_REDACTION
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("dry-run", "live"), required=True)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--credential-file", type=Path, default=Path(r"C:\Users\User\Downloads\env"))
    args = parser.parse_args(argv)
    output = args.output
    if output is None:
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        output = Path("runtime-data") / f"dev005-{args.mode}-{stamp}.json"
    try:
        return run_experiment(mode=args.mode, config_path=args.config,
                              output_path=output, credential_file=args.credential_file)
    except Exception as error:
        message = sanitize_diagnostic_text(f"launcher_error: {type(error).__name__}: {error}",
                                           _SECRET_FOR_REDACTION)
        print(message, file=sys.stderr)
        return 2
    finally:
        _SECRET_FOR_REDACTION = None


if __name__ == "__main__":
    raise SystemExit(main())
