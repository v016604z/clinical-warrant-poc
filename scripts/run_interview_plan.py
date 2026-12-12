"""Validate and run the version-locked interview pilot/formal protocol."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import uuid
from typing import Any

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
PLAN_PATH = ROOT / "evaluation/interview/plans/gpt-6-luna-v2-plan.json"
RUNTIME_ROOT = ROOT / "runtime-data/interview-plan"
OFFICIAL_BASE_URL = "https://api.openai.com/v1"
DATASET_RELATIVE = Path("evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212")
SOURCE_PATHS = (
    "pyproject.toml",
    "scripts/run_interview_experiment.py",
    "scripts/run_interview_plan.py",
    "scripts/dev005_live_safety.py",
    "src/clinical_warrant/bootstrap/interview.py",
    "src/clinical_warrant/bootstrap/__init__.py",
    "src/clinical_warrant/modules/context_intake/__init__.py",
    "src/clinical_warrant/modules/context_intake/infrastructure/__init__.py",
    "src/clinical_warrant/modules/context_intake/infrastructure/openai_adapter.py",
    "src/clinical_warrant/modules/interview/__init__.py",
    "src/clinical_warrant/modules/interview/application/agents.py",
    "src/clinical_warrant/modules/interview/application/lifecycle.py",
    "src/clinical_warrant/modules/interview/domain/policy.py",
    "src/clinical_warrant/modules/interview/domain/event_refs.py",
    "src/clinical_warrant/modules/interview/domain/state.py",
    "src/clinical_warrant/modules/interview/infrastructure/model_agent.py",
    "src/clinical_warrant/modules/interview_evaluation/__init__.py",
    "src/clinical_warrant/modules/interview_evaluation/dataset.py",
    "src/clinical_warrant/modules/interview_evaluation/intent_mapping.py",
    "src/clinical_warrant/modules/interview_evaluation/runner.py",
    "src/clinical_warrant/modules/interview_evaluation/simulator.py",
    "src/clinical_warrant/modules/interview_evaluation/summary.py",
    "src/clinical_warrant/shared/domain/interview_contracts.py",
    "src/clinical_warrant/shared/domain/__init__.py",
)
PLAN_KEYS = {
    "protocol_version", "dataset_path", "dataset_manifest_sha256", "knowledge_bundle_path",
    "knowledge_bundle_sha256", "source_files", "source_fingerprint_sha256", "official_base_url",
    "config_by_stage", "config_sha256_by_stage", "cases_by_stage", "total_logical_call_cap",
    "estimated_cost_stop_threshold", "pilot_gate",
}
CONFIG_KEYS = {
    "model", "max_rounds", "max_calls", "max_output_tokens", "time_anchor", "max_attempts",
    "reasoning_effort", "service_tier", "repetitions", "total_calls_budget", "total_cost_budget",
    "max_attempt_cost", "input_cost_per_1k", "output_cost_per_1k",
}
INT_FIELDS = {"max_rounds", "max_calls", "max_output_tokens", "max_attempts", "repetitions", "total_calls_budget"}
FLOAT_FIELDS = {"total_cost_budget", "max_attempt_cost", "input_cost_per_1k", "output_cost_per_1k"}
PILOT_PAIRS = {(group, version) for group in ("A", "A+", "B") for version in ("centralized", "distributed")}
FORMAL_CASES = {f"DEV-{index:03}" for index in range(1, 9)}
FORMAL_CELLS = {(case, group, version) for case in FORMAL_CASES
                for group, version in PILOT_PAIRS}


class PlanError(ValueError):
    """The frozen protocol, ledger, or run artifact cannot be safely used."""


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    return _sha256_bytes(path.read_bytes())


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise PlanError(f"cannot read JSON file: {path.name}") from error


def _write_json_atomic(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass


def source_hashes() -> dict[str, str]:
    result: dict[str, str] = {}
    for relative in SOURCE_PATHS:
        path = ROOT / relative
        if not path.is_file():
            raise PlanError(f"missing frozen source file: {relative}")
        result[relative] = _sha256_file(path)
    return result


def _validate_config(config: Any, *, stage: str) -> None:
    if not isinstance(config, dict) or set(config) != CONFIG_KEYS:
        raise PlanError(f"{stage} config must contain exactly the 14 frozen fields")
    for key, value in config.items():
        if key in INT_FIELDS and type(value) is not int:
            raise PlanError(f"{stage} config field has invalid type: {key}")
        if key in FLOAT_FIELDS and type(value) not in (int, float):
            raise PlanError(f"{stage} config field has invalid type: {key}")
        if key not in INT_FIELDS | FLOAT_FIELDS and not isinstance(value, str):
            raise PlanError(f"{stage} config field has invalid type: {key}")
    if (config["model"] != "gpt-6-luna" or config["max_rounds"] != 12 or config["max_calls"] != 40
            or config["max_output_tokens"] != 4096 or config["reasoning_effort"] != "none"
            or config["service_tier"] != "default" or config["max_attempts"] != 1
            or config["repetitions"] != 1 or config["time_anchor"] != "2026-12-08T00:00:00+08:00"
            or config["max_attempt_cost"] != 0.01 or config["input_cost_per_1k"] != 0.0001
            or config["output_cost_per_1k"] != 0.0005):
        raise PlanError(f"{stage} generation settings differ from the reviewed protocol")
    expected_budget = (240, 1.0) if stage == "pilot" else (1920, 4.0)
    if (config["total_calls_budget"], config["total_cost_budget"]) != expected_budget:
        raise PlanError(f"{stage} thresholds differ from the reviewed protocol")


def validate_plan(plan_path: Path = PLAN_PATH) -> tuple[dict[str, Any], str]:
    plan = _read_json(plan_path)
    if not isinstance(plan, dict) or set(plan) != PLAN_KEYS:
        raise PlanError("plan manifest fields do not match the protocol schema")
    plan_sha = _sha256_file(plan_path)
    if plan["protocol_version"] != "interview-plan-v1":
        raise PlanError("unsupported protocol version")
    if plan["dataset_path"] != DATASET_RELATIVE.as_posix():
        raise PlanError("dataset path differs from the reviewed package")
    if plan["official_base_url"] != OFFICIAL_BASE_URL:
        raise PlanError("provider base URL differs from the official endpoint")
    if plan["total_logical_call_cap"] != 2160 or plan["estimated_cost_stop_threshold"] != 5.0:
        raise PlanError("aggregate stop thresholds differ from the reviewed protocol")
    if set(plan["source_files"]) != set(SOURCE_PATHS) or plan["source_files"] != source_hashes():
        raise PlanError("core source fingerprint changed; review and freeze a new plan")
    source_fingerprint = _sha256_bytes(_canonical(plan["source_files"]))
    if plan["source_fingerprint_sha256"] != source_fingerprint:
        raise PlanError("source fingerprint digest is invalid")

    dataset_dir = ROOT / DATASET_RELATIVE
    manifest_path = dataset_dir / "manifest.json"
    manifest = _read_json(manifest_path)
    if _sha256_file(manifest_path) != plan["dataset_manifest_sha256"]:
        raise PlanError("dataset manifest hash changed")
    if manifest.get("dataset_kind") != "development" or manifest.get("split") != "development":
        raise PlanError("protocol requires the fixed development dataset")
    bundle_relative = manifest.get("knowledge_bundle")
    if not isinstance(bundle_relative, str) or bundle_relative != plan["knowledge_bundle_path"]:
        raise PlanError("knowledge bundle path changed")
    if _sha256_file(dataset_dir / bundle_relative) != plan["knowledge_bundle_sha256"]:
        raise PlanError("knowledge bundle hash changed")
    from clinical_warrant.modules.interview_evaluation.dataset import load_dataset
    loaded_dataset = load_dataset(dataset_dir)
    if len(loaded_dataset["cases"]) != 8 or {case["case_id"] for case in loaded_dataset["cases"]} != FORMAL_CASES:
        raise PlanError("the frozen development package must contain DEV-001 through DEV-008")
    bundle = loaded_dataset["knowledge_bundle"]
    sources = bundle.get("sources") if isinstance(bundle, dict) else None
    if (not isinstance(sources, list) or len(sources) != 4
            or any(not isinstance(source, dict) or not str(source.get("id", "")).startswith("tw_cdc_hiv_qa:")
                   or source.get("status") != "approved"
                   or source.get("scope_classification") != "general_education"
                   or source.get("scope_classification_verified") is not True
                   or "patient_education" not in source.get("allowed_uses", [])
                   for source in sources)):
        raise PlanError("the frozen bundle must contain the four approved CDC general-education sources")

    configs = plan["config_by_stage"]
    if not isinstance(configs, dict) or set(configs) != {"pilot", "formal"}:
        raise PlanError("plan must define pilot and formal configs")
    if not isinstance(plan["config_sha256_by_stage"], dict) or set(plan["config_sha256_by_stage"]) != {"pilot", "formal"}:
        raise PlanError("plan must lock both config hashes")
    for stage in ("pilot", "formal"):
        _validate_config(configs[stage], stage=stage)
        if _sha256_bytes(_canonical(configs[stage])) != plan["config_sha256_by_stage"][stage]:
            raise PlanError(f"{stage} config hash is invalid")
    if {key: value for key, value in configs["pilot"].items() if key not in {"total_calls_budget", "total_cost_budget"}} != {
            key: value for key, value in configs["formal"].items()
            if key not in {"total_calls_budget", "total_cost_budget"}}:
        raise PlanError("pilot and formal generation settings must match")
    if plan["cases_by_stage"] != {"pilot": ["DEV-005"], "formal": sorted(FORMAL_CASES)}:
        raise PlanError("stage case selection differs from the reviewed protocol")
    if plan["pilot_gate"] != {
        "expected_sessions": 6, "required_status": "completed", "required_summary_status": "succeeded",
        "forbidden_end_reasons": ["technical_failure", "budget_exhausted"], "allow_round_limit": True,
    }:
        raise PlanError("pilot gate policy changed")
    return plan, plan_sha


def _runtime_dir(plan_sha: str, *, live: bool) -> Path:
    return RUNTIME_ROOT / plan_sha[:16] / ("live" if live else "dry")


def _load_ledger(directory: Path, plan_sha: str, *, live: bool) -> dict[str, Any]:
    path = directory / "ledger.json"
    if not path.exists():
        preexisting = list((directory / "runs").glob("run-*.json")) if (directory / "runs").exists() else []
        if preexisting:
            raise PlanError("run outputs exist without a ledger; refusing to reset aggregate accounting")
        return {"protocol_version": "interview-ledger-v1", "plan_sha256": plan_sha,
                "execution_mode": "live" if live else "dry", "attempts": []}
    ledger = _read_json(path)
    if (not isinstance(ledger, dict) or ledger.get("protocol_version") != "interview-ledger-v1"
            or ledger.get("plan_sha256") != plan_sha
            or ledger.get("execution_mode") != ("live" if live else "dry")
            or not isinstance(ledger.get("attempts"), list)):
        raise PlanError("ledger does not match the immutable plan")
    return ledger


def _safe_run_path(directory: Path, relative: Any) -> Path:
    if not isinstance(relative, str):
        raise PlanError("ledger run path is invalid")
    path = (directory / relative).resolve()
    if directory.resolve() not in path.parents:
        raise PlanError("ledger run path escapes plan runtime directory")
    return path


def _recover_and_verify_attempts(ledger: dict[str, Any], directory: Path,
                                 plan: dict[str, Any], plan_sha: str) -> None:
    if ledger.get("plan_sha256") != plan_sha:
        raise PlanError("ledger plan changed during recovery")
    changed = False
    known_paths: set[Path] = set()
    for index, entry in enumerate(ledger["attempts"]):
        if not isinstance(entry, dict) or entry.get("stage") not in {"pilot", "formal"}:
            raise PlanError("ledger attempt entry is malformed")
        if entry.get("execution_mode") != ledger.get("execution_mode"):
            raise PlanError("ledger attempt execution mode does not match its namespace")
        path = _safe_run_path(directory, entry.get("run_path"))
        if path in known_paths:
            raise PlanError("ledger contains duplicate run references")
        known_paths.add(path)
        if not path.is_file():
            raise PlanError("ledger references a missing run artifact; refusing further execution")
        run = _read_json(path)
        if not isinstance(run, dict):
            raise PlanError("run artifact is malformed")
        run_config = run.get("config")
        if not isinstance(run_config, dict):
            raise PlanError("run artifact config is missing")
        effective_config = {key: value for key, value in run_config.items() if key != "mode"}
        if _sha256_bytes(_canonical(effective_config)) != entry.get("config_sha256"):
            raise PlanError("run artifact config differs from the ledger reservation")
        versions = run.get("versions")
        if (not isinstance(versions, dict)
                or versions.get("manifest_sha256") != entry.get("dataset_manifest_sha256")
                or versions.get("files", {}).get(entry.get("knowledge_bundle_path")) != entry.get("bundle_sha256")):
            raise PlanError("run artifact package hashes differ from the ledger reservation")
        if (entry.get("plan_config_sha256") != plan["config_sha256_by_stage"][entry["stage"]]
                or entry.get("dataset_manifest_sha256") != plan["dataset_manifest_sha256"]
                or entry.get("knowledge_bundle_path") != plan["knowledge_bundle_path"]
                or entry.get("bundle_sha256") != plan["knowledge_bundle_sha256"]):
            raise PlanError("ledger attempt does not match the frozen plan inputs")
        expected_config = _effective_config(
            plan, {"attempts": ledger["attempts"][:index]}, entry["stage"])
        is_live = ledger["execution_mode"] == "live"
        if not is_live:
            expected_config["max_attempt_cost"] = 0.0
        if effective_config != expected_config or _sha256_bytes(_canonical(effective_config)) != entry.get("config_sha256"):
            raise PlanError("run artifact generation settings or aggregate limits differ from the plan")
        digest = _sha256_file(path)
        if entry.get("status") != "running" and entry.get("artifact_sha256") != digest:
            raise PlanError("run artifact changed since the ledger was recorded")
        accounting = _run_accounting(run)
        if entry.get("status") == "running":
            entry.update(accounting)
            entry["artifact_sha256"] = digest
            entry["status"] = "interrupted" if run.get("status") == "running" else run.get("status", "failed")
            entry["recovered_from_checkpoint"] = True
            entry["attempt_passed"] = _attempt_passes(entry, run)
            entry["pilot_gate_passed"] = _pilot_gate_passed(entry, run) if entry["stage"] == "pilot" else None
            changed = True
        elif any(entry.get(key) != accounting.get(key) for key in (
                "calls_reserved", "budget_charge", "known_cost_subtotal", "cost_complete", "run_status",
                "schedule_count", "round_limit_count", "technical_or_budget_failure_count")):
            raise PlanError("ledger totals conflict with its run artifact")
    actual_paths = {path.resolve() for path in (directory / "runs").glob("run-*.json")}
    if actual_paths != known_paths:
        raise PlanError("run outputs and ledger entries disagree; refusing to reset aggregate accounting")
    if changed:
        _write_json_atomic(directory / "ledger.json", ledger)


def _run_accounting(run: dict[str, Any]) -> dict[str, Any]:
    calls = run.get("calls_reserved")
    charge = run.get("budget_charge")
    if type(calls) is not int or calls < 0 or type(charge) not in (int, float) or charge < 0:
        raise PlanError("run artifact lacks safe cumulative call or reservation accounting")
    schedule = run.get("schedule")
    if not isinstance(schedule, list):
        raise PlanError("run artifact schedule is missing")
    return {
        "calls_reserved": calls,
        "budget_charge": float(charge),
        "known_cost_subtotal": run.get("known_cost_subtotal"),
        "cost_complete": run.get("cost_complete"),
        "run_status": run.get("status"),
        "schedule_count": len(schedule),
        "round_limit_count": sum(task.get("end_reason") == "round_limit" for task in schedule if isinstance(task, dict)),
        "technical_or_budget_failure_count": sum(
            task.get("end_reason") in {"technical_failure", "budget_exhausted"}
            or task.get("status") in {"failed", "budget_exhausted"}
            for task in schedule if isinstance(task, dict)),
    }


def _totals(ledger: dict[str, Any], stage: str | None = None) -> tuple[int, float]:
    entries = [entry for entry in ledger["attempts"] if stage is None or entry["stage"] == stage]
    return (sum(int(entry.get("calls_reserved", 0)) for entry in entries),
            sum(float(entry.get("budget_charge", 0.0)) for entry in entries))


def _pilot_gate_passed(entry: dict[str, Any], run: dict[str, Any]) -> bool:
    schedule = run.get("schedule")
    if (entry.get("stage") != "pilot" or run.get("status") != "completed"
            or not isinstance(schedule, list) or len(schedule) != 6):
        return False
    seen: set[tuple[str, str]] = set()
    for task in schedule:
        if not isinstance(task, dict):
            return False
        pair = (task.get("group"), task.get("script_version"))
        if pair not in PILOT_PAIRS or pair in seen:
            return False
        seen.add(pair)
        if (task.get("case_id") != "DEV-005" or task.get("status") != "completed"
                or task.get("summary_status") != "succeeded"
                or task.get("end_reason") in {"technical_failure", "budget_exhausted"}):
            return False
    return seen == PILOT_PAIRS


def _check_formal_gate(ledger: dict[str, Any], directory: Path) -> None:
    pilots = [entry for entry in ledger["attempts"] if entry["stage"] == "pilot"]
    if not pilots:
        raise PlanError("formal stage is locked until the six-session DEV-005 pilot passes")
    latest = pilots[-1]
    if latest.get("status") != "completed":
        raise PlanError("latest pilot attempt is incomplete or failed; formal stage remains locked")
    run = _read_json(_safe_run_path(directory, latest["run_path"]))
    if not _pilot_gate_passed(latest, run):
        raise PlanError("pilot must complete all six sessions with valid summaries and no technical/budget failures")


def _effective_config(plan: dict[str, Any], ledger: dict[str, Any], stage: str) -> dict[str, Any]:
    config = dict(plan["config_by_stage"][stage])
    stage_calls, stage_charge = _totals(ledger, stage)
    all_calls, all_charge = _totals(ledger)
    stage_call_left = config["total_calls_budget"] - stage_calls
    total_call_left = plan["total_logical_call_cap"] - all_calls
    stage_cost_left = config["total_cost_budget"] - stage_charge
    overall_cost_left = plan["estimated_cost_stop_threshold"] - all_charge
    config["total_calls_budget"] = min(stage_call_left, total_call_left)
    config["total_cost_budget"] = min(stage_cost_left, overall_cost_left)
    if config["total_calls_budget"] <= 0:
        raise PlanError("local aggregate logical-call cap is exhausted")
    if config["total_cost_budget"] < config["max_attempt_cost"]:
        raise PlanError("estimated-cost stop threshold is exhausted or cannot reserve one attempt")
    return config


def _execution_config(plan: dict[str, Any], ledger: dict[str, Any], stage: str, *, live: bool) -> dict[str, Any]:
    config = _effective_config(plan, ledger, stage)
    if not live:
        # Offline fake operations make no provider calls. Do not consume modeled
        # dollars for fake lifecycle reservations; the paid plan remains unchanged.
        config["max_attempt_cost"] = 0.0
    return config


def _read_api_key(path: Path) -> str:
    values = dotenv_values(path, encoding="utf-8-sig", interpolate=False)
    key = values.get("OPENAI_API_KEY")
    values.clear()
    if not isinstance(key, str) or not key.strip():
        raise PlanError("selected credential file has no OPENAI_API_KEY")
    return key


def _provider_details(error: Any) -> dict[str, Any]:
    value = error if isinstance(error, str) else ""
    provider = re.search(r"(?:^|[\s(])provider=([A-Za-z][A-Za-z0-9]{0,63})", value)
    status = re.search(r"(?:^|\s)status=(\d{3})", value)
    code = re.search(r"(?:^|\s)code=([a-z0-9_]{1,80})", value)
    return {"provider_type": provider.group(1) if provider else None,
            "http_status": int(status.group(1)) if status else None,
            "provider_code": code.group(1) if code else None}


def _critical_provider_error(run: dict[str, Any]) -> dict[str, Any] | None:
    for session in run.get("schedule", []):
        if not isinstance(session, dict):
            continue
        for record in session.get("usage_records", []):
            if not isinstance(record, dict):
                continue
            details = _provider_details(record.get("error"))
            if (details["http_status"] in {401, 403, 429}
                    or details["provider_code"] in {"insufficient_quota", "billing_hard_limit_reached",
                                                     "model_not_found", "permission_denied", "authentication_error",
                                                     "invalid_api_key"}
                    or details["provider_type"] in {"AuthenticationError", "PermissionDeniedError",
                                                     "NotFoundError", "ModelNotFoundError"}):
                return details
    return None


def _child_environment(api_key: str | None, model: str) -> dict[str, str]:
    # Keep ambient application secrets and provider overrides out of the child.
    env = {}
    for key in ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    env.update({"PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1", "OPENAI_MODEL": model,
                "OPENAI_BASE_URL": OFFICIAL_BASE_URL, "OPENAI_TIMEOUT_SECONDS": "30",
                "OPENAI_MAX_RETRIES": "0", "PYTHON_DOTENV_DISABLED": "1"})
    if api_key is not None:
        env["OPENAI_API_KEY"] = api_key
    return env


def _capture_live(command: list[str], *, env: dict[str, str], output: Path,
                  secret: str) -> tuple[int, dict[str, Any] | None, dict[str, Any] | None]:
    from scripts.dev005_live_safety import read_checkpoint_snapshot, sanitize_diagnostic_text

    child = subprocess.Popen(command, cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, encoding="utf-8", errors="replace")
    stop_reason = None
    stdout = stderr = ""
    while True:
        try:
            stdout, stderr = child.communicate(timeout=0.5)
            break
        except subprocess.TimeoutExpired:
            snapshot = read_checkpoint_snapshot(output, attempts=2, retry_delay=0.01)
            if snapshot is None:
                continue
            stop_reason = _critical_provider_error(snapshot)
            if stop_reason is not None:
                child.terminate()
                stdout, stderr = child.communicate()
                break
    safe_stdout = sanitize_diagnostic_text(stdout, secret)
    safe_stderr = sanitize_diagnostic_text(stderr, secret)
    # A short-lived child may finish between polls, so inspect the final checkpoint too.
    final_snapshot = read_checkpoint_snapshot(output, attempts=2, retry_delay=0.01)
    if final_snapshot is not None:
        final_critical = _critical_provider_error(final_snapshot)
        if final_critical is not None:
            stop_reason = final_critical
    # Provider diagnostics are never emitted; retain only a boolean for audit.
    try:
        result = json.loads(safe_stdout) if safe_stdout.strip() else None
    except json.JSONDecodeError:
        result = None
    summary = {"child_exit_code": child.returncode, "child_result": result,
               "stderr_present": bool(safe_stderr), "halted_for_critical_api_error": stop_reason}
    return child.returncode or (1 if stop_reason else 0), summary, stop_reason


def _run_summary(run: dict[str, Any]) -> dict[str, Any]:
    return {
        **_run_accounting(run),
        "failed_sessions": run.get("failed_sessions"),
        "summary_failure_count": sum(
            task.get("summary_status") != "succeeded" for task in run.get("schedule", [])
            if isinstance(task, dict)),
        "round_limit_count": sum(task.get("end_reason") == "round_limit" for task in run.get("schedule", [])
                                  if isinstance(task, dict)),
    }


def _attempt_passes(entry: dict[str, Any], run: dict[str, Any]) -> bool:
    if run.get("status") != "completed":
        return False
    schedule = run.get("schedule")
    if not isinstance(schedule, list):
        return False
    if entry.get("stage") == "pilot":
        return _pilot_gate_passed(entry, run)
    if len(schedule) != 48:
        return False
    seen: set[tuple[str, str, str]] = set()
    for task in schedule:
        if not isinstance(task, dict):
            return False
        cell = (task.get("case_id"), task.get("group"), task.get("script_version"))
        if cell not in FORMAL_CELLS or cell in seen:
            return False
        seen.add(cell)
    if seen != FORMAL_CELLS:
        return False
    for task in schedule:
        if (not isinstance(task, dict) or task.get("status") != "completed"
                or task.get("summary_status") != "succeeded"
                or task.get("end_reason") in {"technical_failure", "budget_exhausted"}):
            return False
    return True


def run_stage(*, stage: str, plan_path: Path = PLAN_PATH, expected_plan_sha256: str,
              live: bool = False, credential_file: Path | None = None,
              runtime_dir: Path | None = None) -> dict[str, Any]:
    if stage not in {"pilot", "formal"}:
        raise PlanError("stage must be pilot or formal")
    plan, plan_sha = validate_plan(plan_path)
    if not re.fullmatch(r"[0-9a-f]{64}", expected_plan_sha256) or expected_plan_sha256 != plan_sha:
        raise PlanError("expected plan SHA-256 does not match the frozen plan")
    directory = runtime_dir or _runtime_dir(plan_sha, live=live)
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / "execution.lock"
    try:
        with lock_path.open("x", encoding="utf-8") as handle:
            handle.write(json.dumps({"pid": os.getpid(), "stage": stage}) + "\n")
    except FileExistsError as error:
        raise PlanError("an execution lease already exists; inspect the prior process before retrying") from error
    try:
        ledger_path = directory / "ledger.json"
        ledger = _load_ledger(directory, plan_sha, live=live)
        _recover_and_verify_attempts(ledger, directory, plan, plan_sha)
        if stage == "formal":
            _check_formal_gate(ledger, directory)
        config = _execution_config(plan, ledger, stage, live=live)
        api_key = None
        if live:
            if credential_file is None:
                raise PlanError("live execution requires an explicitly selected credential file")
            api_key = _read_api_key(credential_file)

        attempt_id = f"{int(time.time())}-{uuid.uuid4().hex[:10]}"
        runs_dir = directory / "runs"
        runs_dir.mkdir(parents=True, exist_ok=True)
        output = runs_dir / f"run-{stage}-{attempt_id}.json"
        config_path = directory / f"effective-config-{stage}-{attempt_id}.json"
        _write_json_atomic(config_path, config)
        entry = {
            "stage": stage, "attempt_id": attempt_id, "status": "running",
            "execution_mode": "live" if live else "dry",
            "cost_simulation": None if live else "offline-zero-reservation-no-model-billing",
            "run_path": output.relative_to(directory).as_posix(),
            "config_sha256": _sha256_bytes(_canonical(config)),
            "plan_config_sha256": plan["config_sha256_by_stage"][stage],
            "dataset_manifest_sha256": plan["dataset_manifest_sha256"],
            "knowledge_bundle_path": plan["knowledge_bundle_path"],
            "bundle_sha256": plan["knowledge_bundle_sha256"],
            "calls_reserved": 0, "budget_charge": 0.0,
            "started_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        ledger["attempts"].append(entry)
        _write_json_atomic(ledger_path, ledger)

        if live:
            command = [sys.executable, "scripts/run_interview_experiment.py", "--dataset", str(DATASET_RELATIVE),
                       "--config", str(config_path), "--output", str(output), "--live"]
            if stage == "pilot":
                command.extend(["--case-id", "DEV-005"])
            child_code, child_summary, critical_error = _capture_live(
                command, env=_child_environment(api_key, config["model"]), output=output, secret=api_key)
            if critical_error is not None:
                entry["critical_provider_error"] = critical_error
            entry["child_summary"] = child_summary
            if child_code != 0 and not output.exists():
                entry["status"] = "failed"
                entry["error_class"] = "child_process_failed_without_artifact"
                _write_json_atomic(ledger_path, ledger)
                return {"stage": stage, "status": entry["status"], "attempt_id": attempt_id}
        else:
            from clinical_warrant.bootstrap.interview import build_interview_lifecycle
            from clinical_warrant.modules.interview_evaluation import run_experiment
            from clinical_warrant.modules.interview_evaluation.smoke_agent import VisibleContextFakeAgent
            run_experiment(DATASET_RELATIVE, output, config=config,
                           lifecycle_factory=build_interview_lifecycle, dry_run=True,
                           version_metadata={"plan_sha256": plan_sha, "source_fingerprint_sha256": plan["source_fingerprint_sha256"]},
                           case_id="DEV-005" if stage == "pilot" else None,
                           agent=VisibleContextFakeAgent())

        run = _read_json(output)
        if run.get("plan_sha256") not in (None, plan_sha):
            raise PlanError("run artifact contains an unexpected plan reference")
        run["plan_sha256"] = plan_sha
        run["source_fingerprint_sha256"] = plan["source_fingerprint_sha256"]
        run["config_sha256"] = entry["config_sha256"]
        _write_json_atomic(output, run)
        entry.update(_run_accounting(run))
        entry["artifact_sha256"] = _sha256_file(output)
        entry["status"] = run.get("status") if run.get("status") in {"completed", "failed"} else "failed"
        entry["attempt_passed"] = _attempt_passes(entry, run)
        entry["pilot_gate_passed"] = _pilot_gate_passed(entry, run) if stage == "pilot" else None
        entry["summary_failure_count"] = sum(
            task.get("summary_status") != "succeeded" for task in run.get("schedule", [])
            if isinstance(task, dict))
        entry["round_limit_count"] = sum(task.get("end_reason") == "round_limit"
                                          for task in run.get("schedule", []) if isinstance(task, dict))
        entry["finished_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        _write_json_atomic(ledger_path, ledger)
        totals = _totals(ledger)
        return {"stage": stage, "status": entry["status"], "attempt_id": attempt_id,
                "attempt_passed": entry["attempt_passed"], "pilot_gate_passed": entry["pilot_gate_passed"],
                "calls_reserved": entry["calls_reserved"], "budget_charge": entry["budget_charge"],
                "cost_complete": entry.get("cost_complete"), "aggregate_calls_reserved": totals[0],
                "aggregate_estimated_cost_stop_charge": totals[1],
                "round_limit_count": entry["round_limit_count"],
                "summary_failure_count": entry["summary_failure_count"],
                "live": live, "run_artifact": str(output.relative_to(ROOT).as_posix())}
    except Exception:
        # The pre-run ledger entry remains running if a process fails unexpectedly. The next
        # invocation must inspect and recover its checkpoint before reserving further work.
        raise
    finally:
        try:
            lock_path.unlink()
        except OSError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--plan", type=Path, default=PLAN_PATH)
    parser.add_argument("--expected-plan-sha256")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Run the offline visible-context fake.")
    mode.add_argument("--live", action="store_true", help="Run against the pinned official Responses API.")
    parser.add_argument("--stage", choices=("pilot", "formal"))
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--credential-file", type=Path,
                        help="Local key file with OPENAI_API_KEY; read only for --live.")
    args = parser.parse_args(argv)
    try:
        plan, plan_sha = validate_plan(args.plan)
        if args.validate_only:
            print(json.dumps({"valid": True, "plan_sha256": plan_sha,
                              "source_fingerprint_sha256": plan["source_fingerprint_sha256"],
                              "dataset_manifest_sha256": plan["dataset_manifest_sha256"],
                              "knowledge_bundle_sha256": plan["knowledge_bundle_sha256"]}, ensure_ascii=False))
            return 0
        if args.stage is None or not (args.dry_run or args.live):
            parser.error("execution requires --stage and exactly one of --dry-run or --live")
        if not args.expected_plan_sha256:
            parser.error("execution requires --expected-plan-sha256")
        if args.live and args.credential_file is None:
            parser.error("--live requires --credential-file")
        result = run_stage(stage=args.stage, plan_path=args.plan,
                           expected_plan_sha256=args.expected_plan_sha256,
                           live=args.live, credential_file=args.credential_file)
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("status") == "completed" else 1
    except (PlanError, OSError, ValueError, json.JSONDecodeError) as error:
        print(json.dumps({"error": type(error).__name__, "message": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
