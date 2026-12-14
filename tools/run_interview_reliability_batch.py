"""Run the fixed 24-condition interview reliability batch one condition at a time."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Callable, Mapping


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from clinical_warrant.modules.interview_evaluation import load_dataset  # noqa: E402
from scripts.run_interview_experiment import runtime_versions  # noqa: E402


PROTOCOL_VERSION = "interview-reliability-batch.v1"
EXPECTED_DATASET_NAME = "dev_hiv_interview_v4_fixed_script_8cases"
EXPECTED_RUNTIME_SOURCE_SHA256 = "ae1c1550a81e7d4437207426360dcfbe9e418bfc3c418a8c4381ae80a2560ef9"
EXPECTED_V4_MANIFEST_SHA256 = "6e0162c89869baca85d9b39d5ee6f83d72f87ccf8ddc750d00b7e095a6c5d9ce"
CASE_IDS = ("DEV-001", "DEV-002", "DEV-004", "DEV-008")
GROUPS = ("A", "A+", "B")
SCRIPT_VERSIONS = ("centralized", "distributed")
MAX_CALLS_PER_CONDITION = 70
DEFAULT_DATASET = Path("evaluation/interview/development") / EXPECTED_DATASET_NAME
DEFAULT_CONFIG = Path("runtime-data/interview-reliability-24-20261214-010147/config.json")
DEFAULT_HISTORY = Path("runtime-data/interview-reliability-24-20261214-010147")
V3_DATASET = Path("evaluation/interview/development/dev_hiv_interview_v3_fixed_script_20261213")
EXPECTED_NORMAL_CALLS = 184
EXPECTED_MAX_CALLS = 552


class BatchError(RuntimeError):
    """Raised when preflight or safe batch continuation cannot be established."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    """Hash the exact bytes saved on disk (without newline normalization)."""
    return _sha256_bytes(path.read_bytes())


def _canonical_sha256(value: Mapping[str, Any]) -> str:
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return _sha256_bytes(data)


def build_schedule(dataset: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return the fixed 24 conditions and their source-derived call bounds."""
    cases = {case["case_id"]: case for case in dataset["cases"]}
    schedule: list[dict[str, Any]] = []
    for case_id in CASE_IDS:
        for group in GROUPS:
            for script_version in SCRIPT_VERSIONS:
                messages = cases[case_id]["script"]["versions"][script_version]["fixed_messages"]
                count = len(messages)
                normal_calls = (3 if group == "B" else 1) * count + 1
                max_calls = normal_calls * 3
                if not 0 < max_calls <= MAX_CALLS_PER_CONDITION:
                    raise BatchError(f"condition call bound exceeds {MAX_CALLS_PER_CONDITION}: {case_id}-{group}-{script_version}")
                schedule.append({
                    "condition_id": f"{case_id}-{group}-{script_version}",
                    "case_id": case_id, "group": group, "script_version": script_version,
                    "fixed_message_count": count, "normal_calls_upper": normal_calls,
                    "max_calls_upper": max_calls,
                })
    if sum(item["normal_calls_upper"] for item in schedule) != EXPECTED_NORMAL_CALLS:
        raise BatchError("fixed-message schedule does not match the locked 184-call normal bound")
    if sum(item["max_calls_upper"] for item in schedule) != EXPECTED_MAX_CALLS:
        raise BatchError("fixed-message schedule does not match the locked 552-call maximum bound")
    return schedule


def validate_config(config: Mapping[str, Any]) -> None:
    """Validate, but never modify, the shared experiment config."""
    for key in ("max_calls", "max_attempts", "total_calls_budget", "total_cost_budget", "max_attempt_cost"):
        if key not in config:
            raise BatchError(f"config missing required budget field: {key}")
    if isinstance(config["max_calls"], bool) or not isinstance(config["max_calls"], int) or config["max_calls"] != MAX_CALLS_PER_CONDITION:
        raise BatchError(f"config max_calls must be {MAX_CALLS_PER_CONDITION}")
    if isinstance(config["max_attempts"], bool) or not isinstance(config["max_attempts"], int) or config["max_attempts"] != 3:
        raise BatchError("config max_attempts must be 3")
    if isinstance(config["total_calls_budget"], bool) or not isinstance(config["total_calls_budget"], int) or config["total_calls_budget"] != 600:
        raise BatchError("config total_calls_budget must be 600")
    try:
        total_cost = float(config["total_cost_budget"])
        max_attempt_cost = float(config["max_attempt_cost"])
    except (TypeError, ValueError):
        raise BatchError("config cost fields must be numeric") from None
    if isinstance(config["total_cost_budget"], bool) or total_cost != 6.0:
        raise BatchError("config total_cost_budget must be 6")
    if isinstance(config["max_attempt_cost"], bool) or not math.isfinite(max_attempt_cost) or max_attempt_cost <= 0:
        raise BatchError("config max_attempt_cost must be positive")
    if config.get("repetitions", 1) != 1:
        raise BatchError("config repetitions must be 1 for the fixed 24-condition batch")
    forbidden = {"api_key", "openai_api_key", "credential", "credentials", "token"}
    if forbidden.intersection(key.casefold() for key in config):
        raise BatchError("config must not contain credentials")


def validate_dataset(dataset_path: Path, dataset: Mapping[str, Any]) -> None:
    """Fail closed unless the requested immutable v4 eight-case package is present."""
    if dataset_path.name != EXPECTED_DATASET_NAME:
        raise BatchError(f"expected dataset directory {EXPECTED_DATASET_NAME}")
    manifest = dataset.get("manifest", {})
    if manifest.get("dataset_kind") != "development" or manifest.get("split") != "development":
        raise BatchError("dataset must be the development split")
    cases = dataset.get("cases")
    if not isinstance(cases, list) or len(cases) != 8:
        raise BatchError("v4 fixed-script package must contain exactly eight cases")
    case_ids = [case.get("case_id") for case in cases if isinstance(case, Mapping)]
    if len(case_ids) != 8 or len(set(case_ids)) != 8 or not set(CASE_IDS).issubset(case_ids):
        raise BatchError("v4 fixed-script package is missing required unique case IDs")
    for case in cases:
        if case.get("case_id") not in CASE_IDS:
            continue
        versions = case.get("script", {}).get("versions", {})
        if not all(version in versions for version in SCRIPT_VERSIONS):
            raise BatchError(f"case {case['case_id']} must contain centralized and distributed scripts")


def history_reference(history_dir: Path) -> dict[str, Any]:
    """Summarize prior artifacts as reference-only; they never affect this batch budget."""
    records: list[dict[str, Any]] = []
    for filename in ("run.json", "diagnostic-DEV-005-B-centralized.json", "dry-run.json"):
        path = history_dir / filename
        if not path.is_file():
            records.append({"path": path.as_posix(), "present": False})
            continue
        raw = path.read_bytes()
        try:
            run = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise BatchError(f"historical reference is unreadable: {path.name} ({type(exc).__name__})") from None
        records.append({
            "path": path.as_posix(), "present": True, "sha256": _sha256_bytes(raw),
            "run_id": run.get("run_id"), "status": run.get("status"),
            "dry_run": run.get("dry_run"), "calls_reserved": run.get("calls_reserved"),
            "model_calls": run.get("model_calls"), "budget_charge": run.get("budget_charge"),
            "cost_complete": run.get("cost_complete"),
        })
    continuation = history_dir / "continuation"
    continuation_names = sorted(x.name for x in continuation.iterdir() if x.is_file()) if continuation.is_dir() else []
    target_continuation = continuation / "DEV-005-B-centralized.json"
    return {
        "accounting_scope": "reference_only_not_included_in_current_totals",
        "records": records,
        "continuation_dir": continuation.as_posix(),
        "continuation_files": continuation_names,
        "target_continuation_present": target_continuation.is_file(),
    }


def _stable_runtime_versions(versions: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "source_sha256": versions.get("program", {}).get("source_sha256"),
        "contract_version": versions.get("contract_version"),
        "evidence_transport_version": versions.get("evidence_transport_version"),
        "repair_policy_version": versions.get("repair_policy_version"),
        "checkpoint_version": versions.get("checkpoint_version"),
        "prompts": versions.get("prompts"),
    }


def _load_lineage(dataset: Mapping[str, Any], config: Mapping[str, Any], config_sha: str,
                  versions: Mapping[str, Any], history_dir: Path,
                  v3_dataset_path: Path = ROOT / V3_DATASET) -> dict[str, Any]:
    """Verify historical config/runtime and all shared v3 source bytes against v4."""
    run_paths = (history_dir / "run.json", history_dir / "diagnostic-DEV-005-B-centralized.json")
    if any(not path.is_file() for path in run_paths) or not v3_dataset_path.is_dir():
        raise BatchError("required historical run, diagnostic, or v3 source package is missing")
    try:
        runs = [json.loads(path.read_text(encoding="utf-8-sig")) for path in run_paths]
        v3 = load_dataset(v3_dataset_path)
    except Exception as exc:
        raise BatchError(f"historical source validation failed: {type(exc).__name__}") from None
    expected_config = {**dict(config), "mode": "live"}
    if any(run.get("config") != expected_config for run in runs):
        raise BatchError("historical live run config does not match the immutable config file")
    stable = [_stable_runtime_versions(run.get("versions", {})) for run in runs]
    current_stable = _stable_runtime_versions(versions)
    if stable[0] != stable[1] or stable[0] != current_stable:
        raise BatchError("runtime versions or prompt hashes do not match historical runs")
    if stable[0]["source_sha256"] != EXPECTED_RUNTIME_SOURCE_SHA256:
        raise BatchError("historical runtime source SHA does not match the approved fingerprint")
    old_files = v3.get("file_hashes", {})
    new_files = dataset.get("file_hashes", {})
    if not old_files or any(new_files.get(name) != digest for name, digest in old_files.items()):
        raise BatchError("v4 is missing one or more v3 files or their original hashes differ")
    if runs[0].get("versions", {}).get("files") != old_files:
        raise BatchError("historical run file hashes do not match actual v3 source files")
    return {
        "runtime_versions": stable[0],
        "v3_manifest_sha256": v3.get("manifest_sha256"),
        "v3_shared_file_sha256": dict(old_files),
        "historical_runs": [
            {"path": path.as_posix(), "sha256": sha256_file(path),
             "run_id": run.get("run_id"), "status": run.get("status"),
             "dry_run": run.get("dry_run"), "calls_reserved": run.get("calls_reserved"),
             "budget_charge": run.get("budget_charge"), "accounting_scope": "reference_only"}
            for path, run in zip(run_paths, runs)
        ],
        "config_sha256": config_sha,
    }


def _load_inputs(dataset_path: Path, config_path: Path,
                 expected_runtime_sha256: str = EXPECTED_RUNTIME_SOURCE_SHA256,
                 versions_provider: Callable[[], dict[str, Any]] = runtime_versions,
                 history_dir: Path | None = None,
                 v3_dataset_path: Path = ROOT / V3_DATASET
                 ) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], str, str, dict[str, Any]]:
    if not dataset_path.is_dir():
        raise BatchError(f"required source dataset is missing: {dataset_path.as_posix()}")
    if not config_path.is_file():
        raise BatchError(f"required config is missing: {config_path.as_posix()}")
    try:
        dataset = load_dataset(dataset_path)
    except Exception as exc:
        raise BatchError(f"source dataset failed validation: {type(exc).__name__}") from None
    validate_dataset(dataset_path, dataset)
    if dataset.get("manifest_sha256") != EXPECTED_V4_MANIFEST_SHA256:
        raise BatchError("v4 manifest SHA does not match the reviewed source package")
    try:
        config_bytes = config_path.read_bytes()
        config = json.loads(config_bytes.decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BatchError(f"config is unreadable: {type(exc).__name__}") from None
    if not isinstance(config, dict):
        raise BatchError("config must be a JSON object")
    validate_config(config)
    versions = versions_provider()
    actual_runtime_sha = versions.get("program", {}).get("source_sha256")
    if actual_runtime_sha != expected_runtime_sha256:
        raise BatchError(f"runtime source SHA mismatch: expected {expected_runtime_sha256}, got {actual_runtime_sha}")
    config_sha = _sha256_bytes(config_bytes)
    lineage = _load_lineage(dataset, config, config_sha, versions,
                            history_dir or (ROOT / DEFAULT_HISTORY), v3_dataset_path)
    return dataset, config, versions, config_sha, actual_runtime_sha, lineage


def _assert_inputs_unchanged(dataset_path: Path, config_path: Path, expected_manifest_sha: str,
                             expected_config_sha: str, expected_runtime: Mapping[str, Any],
                             expected_v3_hashes: Mapping[str, str],
                             versions_provider: Callable[[], dict[str, Any]]) -> None:
    if sha256_file(config_path) != expected_config_sha:
        raise BatchError("immutable config bytes changed after preflight")
    try:
        current_dataset = load_dataset(dataset_path)
        current_v3 = load_dataset(ROOT / V3_DATASET)
    except Exception as exc:
        raise BatchError(f"input package changed or failed validation: {type(exc).__name__}") from None
    if current_dataset.get("manifest_sha256") != expected_manifest_sha:
        raise BatchError("v4 manifest changed after preflight")
    if current_v3.get("file_hashes") != expected_v3_hashes:
        raise BatchError("v3 shared files changed after preflight")
    if _stable_runtime_versions(versions_provider()) != expected_runtime:
        raise BatchError("runtime version or prompt hashes changed after preflight")


def _plan_metadata(dataset_path: Path, config_path: Path, dataset: Mapping[str, Any],
                   config_sha256: str, runtime_sha256: str, mode: str,
                   conditions: list[dict[str, Any]], lineage: Mapping[str, Any],
                   max_attempt_cost: float) -> dict[str, Any]:
    return {
        "protocol_version": PROTOCOL_VERSION,
        "dataset_path": dataset_path.as_posix(),
        "dataset_manifest_sha256": dataset.get("manifest_sha256"),
        "config_path": config_path.as_posix(),
        "config_sha256": config_sha256,
        "runtime_source_sha256": runtime_sha256,
        "runtime_versions": lineage["runtime_versions"],
        "v3_manifest_sha256": lineage["v3_manifest_sha256"],
        "v3_shared_file_sha256": lineage["v3_shared_file_sha256"],
        "mode": mode,
        "case_ids": list(CASE_IDS),
        "groups": list(GROUPS),
        "script_versions": list(SCRIPT_VERSIONS),
        "max_calls_per_condition": MAX_CALLS_PER_CONDITION,
        "normal_calls_upper": sum(item["normal_calls_upper"] for item in conditions),
        "max_calls_upper": sum(item["max_calls_upper"] for item in conditions),
        "max_budget_charge_upper": sum(item["max_calls_upper"] for item in conditions) * max_attempt_cost,
        "conditions": conditions,
    }


def _new_condition(condition: Mapping[str, Any], output_dir: Path) -> dict[str, Any]:
    path = output_dir / f"{condition['condition_id']}.json"
    return {
        **dict(condition), "status": "pending", "output_path": path.as_posix(),
        "run_id": None, "run_status": None, "exit_code": None, "attempted": False,
        "calls_reserved": 0, "model_calls": None, "budget_charge": 0.0,
        "input_tokens": None, "output_tokens": None, "usage_complete": False,
        "run_sha256": None, "program_git_sha": None, "program_git_dirty": None,
        "error_type": None,
    }


def _atomic_write_json(path: Path, value: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n",
                                        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            json.dump(value, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def _read_run(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes()
    try:
        run = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BatchError(f"condition run is unreadable: {path.name} ({type(exc).__name__})") from None
    if not isinstance(run, dict):
        raise BatchError(f"condition run root must be an object: {path.name}")
    return run, _sha256_bytes(raw)


def _token_totals(run: Mapping[str, Any]) -> tuple[int | None, int | None, bool]:
    model_calls = run.get("model_calls")
    if not isinstance(model_calls, int) or model_calls <= 0:
        return None, None, False
    records = [record for task in run.get("schedule", []) if isinstance(task, Mapping)
               for record in task.get("usage_records", []) if isinstance(record, Mapping)]
    if len(records) != model_calls:
        return None, None, False
    input_values = [record.get("input_tokens") for record in records]
    output_values = [record.get("output_tokens") for record in records]
    if any(isinstance(value, bool) or not isinstance(value, int) or value < 0
           for value in (*input_values, *output_values)):
        return None, None, False
    return sum(input_values), sum(output_values), True


def _common_provider_error(run: Mapping[str, Any]) -> bool:
    if run.get("critical_provider_error"):
        return True
    if run.get("halt_reason") in {"common_api_failure", "common_provider_error", "common_api_error"}:
        return True
    return any(task.get("failure_category") == "common_api_failure"
               for task in run.get("schedule", []) if isinstance(task, Mapping))


def _continue_after_output_failure(run: Mapping[str, Any]) -> bool:
    output_failures = {
        "evidence_validation_failure", "model_output_failure", "model_output_or_evidence_failure",
        "unattributed_output_format_failure", "model_generation_failure",
    }
    return any(task.get("failure_category") in output_failures
               for task in run.get("schedule", []) if isinstance(task, Mapping))


def _fill_condition_result(condition: dict[str, Any], run: Mapping[str, Any], raw_sha256: str,
                           exit_code: int | None, *, attempted: bool) -> None:
    condition.update(
        run_id=run.get("run_id"), run_status=run.get("status"), exit_code=exit_code,
        attempted=attempted, calls_reserved=run.get("calls_reserved") or 0,
        model_calls=run.get("model_calls"), budget_charge=run.get("budget_charge") or 0.0,
        run_sha256=raw_sha256,
    )
    program = run.get("versions", {}).get("program", {})
    condition["program_git_sha"] = program.get("git_sha")
    condition["program_git_dirty"] = program.get("git_dirty")
    input_tokens, output_tokens, usage_complete = _token_totals(run)
    condition["input_tokens"] = input_tokens
    condition["output_tokens"] = output_tokens
    condition["usage_complete"] = usage_complete
    provider_error = run.get("critical_provider_error")
    if provider_error:
        condition["error_type"] = provider_error.get("provider_type") if isinstance(provider_error, Mapping) else "common_provider_error"
    elif run.get("schedule"):
        task = run["schedule"][0]
        condition["error_type"] = task.get("engineering_error_type") or task.get("failure_category")


def _compute_totals(ledger: Mapping[str, Any]) -> dict[str, Any]:
    conditions = ledger.get("conditions", [])
    attempted = [item for item in conditions if item.get("run_id") or item.get("attempted")]
    calls = sum(int(item.get("calls_reserved") or 0) for item in attempted)
    charge = sum(float(item.get("budget_charge") or 0.0) for item in attempted)
    input_rows = [item.get("input_tokens") for item in attempted]
    output_rows = [item.get("output_tokens") for item in attempted]
    usage_complete = bool(attempted) and all(item.get("usage_complete") for item in attempted)
    tokens_known = usage_complete and all(isinstance(v, int) and not isinstance(v, bool)
                                          for v in (*input_rows, *output_rows))
    budget_calls = int(ledger["budget"]["total_calls"])
    budget_cost = float(ledger["budget"]["total_cost"])
    return {
        "planned_conditions": len(conditions),
        "attempted_conditions": len(attempted),
        "completed_conditions": sum(item.get("status") == "completed" for item in conditions),
        "failed_conditions": sum(item.get("status") in {"failed", "halted_api_error", "interrupted"}
                                 for item in conditions),
        "calls_reserved": calls,
        "budget_charge": round(charge, 8),
        "remaining_calls": max(0, budget_calls - calls),
        "remaining_cost": round(max(0.0, budget_cost - charge), 8),
        "planned_normal_calls_upper": ledger["plan"]["normal_calls_upper"],
        "planned_max_calls_upper": ledger["plan"]["max_calls_upper"],
        "planned_max_budget_charge_upper": ledger["plan"]["max_budget_charge_upper"],
        "input_tokens": sum(input_rows) if tokens_known else None,
        "output_tokens": sum(output_rows) if tokens_known else None,
        "usage_complete": usage_complete,
    }


def _save_ledger(path: Path, ledger: dict[str, Any]) -> None:
    ledger["updated_at"] = _utc_now()
    ledger["totals"] = _compute_totals(ledger)
    _atomic_write_json(path, ledger)


def _acquire_lock(runtime_root: Path, output_dir: Path) -> Path:
    lock = runtime_root / ".interview-reliability-v4.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"pid": os.getpid(), "output_dir": output_dir.as_posix(), "created_at": _utc_now()})
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        raise BatchError(f"batch lock exists; inspect before continuing: {lock.as_posix()}") from None
    with os.fdopen(fd, "w", encoding="utf-8") as stream:
        stream.write(payload)
        stream.write("\n")
    return lock


def _assert_under_runtime(path: Path, runtime_root: Path) -> None:
    resolved = path.resolve()
    runtime_resolved = runtime_root.resolve()
    try:
        common = os.path.commonpath((str(resolved), str(runtime_resolved)))
    except ValueError:
        common = ""
    if common != str(runtime_resolved):
        raise BatchError("output directory must be inside runtime-data")


def _load_or_create_ledger(output_dir: Path, plan: Mapping[str, Any], config: Mapping[str, Any],
                           history_dir: Path, *, resume: bool) -> tuple[Path, dict[str, Any]]:
    ledger_path = output_dir / "ledger.json"
    plan_sha = _canonical_sha256(plan)
    if output_dir.exists():
        if not resume:
            raise BatchError("output directory already exists; use --resume or choose a new path")
        if not ledger_path.is_file():
            raise BatchError("existing output directory has no ledger; refusing to infer or repeat runs")
        try:
            ledger = json.loads(ledger_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BatchError(f"existing ledger is unreadable: {type(exc).__name__}") from None
        if ledger.get("plan_sha256") != plan_sha:
            raise BatchError("resume plan does not match the existing ledger")
        if ledger.get("protocol_version") != PROTOCOL_VERSION:
            raise BatchError("resume protocol version does not match")
        if len(ledger.get("conditions", [])) != len(plan["conditions"]):
            raise BatchError("existing ledger has an incomplete or altered schedule")
        expected = [_new_condition(item, output_dir) for item in plan["conditions"]]
        for old, new in zip(ledger["conditions"], expected):
            if any(old.get(key) != new.get(key) for key in (
                    "condition_id", "case_id", "group", "script_version", "fixed_message_count",
                    "normal_calls_upper", "max_calls_upper", "output_path")):
                raise BatchError("existing ledger condition or output path was changed")
        return ledger_path, ledger
    output_dir.mkdir(parents=True, exist_ok=False)
    ledger = {
        "protocol_version": PROTOCOL_VERSION,
        "created_at": _utc_now(),
        "updated_at": _utc_now(),
        "plan_sha256": plan_sha,
        "plan": dict(plan),
        "status": "planned",
        "dry_run": plan["mode"] == "dry-run",
        "runtime": {},
        "budget": {"total_calls": int(config["total_calls_budget"]),
                   "total_cost": float(config["total_cost_budget"]),
                   "max_attempt_cost": float(config["max_attempt_cost"]),
                   "cost_semantics": "local_reservation_estimate_not_provider_invoice"},
        "config": dict(config),
        "history_reference": history_reference(history_dir),
        "conditions": [_new_condition(c, output_dir) for c in plan["conditions"]],
    }
    _save_ledger(ledger_path, ledger)
    return ledger_path, ledger


def _verify_existing_condition_file(condition: dict[str, Any], run_path: Path) -> dict[str, Any]:
    run, raw_sha = _read_run(run_path)
    if run.get("status") == "running" or not run.get("execution_completed", False):
        _fill_condition_result(condition, run, raw_sha, None, attempted=True)
        condition["status"] = "interrupted"
        raise BatchError(f"condition has an incomplete existing run; do not repeat it: {run_path.name}")
    _fill_condition_result(condition, run, raw_sha, None, attempted=True)
    if len(run.get("schedule", [])) != 1:
        raise BatchError(f"existing condition run does not contain exactly one session: {run_path.name}")
    actual = run["schedule"][0]
    expected = (condition["case_id"], condition["group"], condition["script_version"])
    observed = (actual.get("case_id"), actual.get("group"), actual.get("script_version"))
    if observed != expected:
        raise BatchError(f"existing condition run identity mismatch: {run_path.name}")
    condition["status"] = "completed" if run.get("status") == "completed" and actual.get("status") == "completed" else "failed"
    return run


def _run_contract_error(run: Mapping[str, Any], condition: Mapping[str, Any], plan: Mapping[str, Any],
                        config: Mapping[str, Any], mode: str) -> str | None:
    if _stable_runtime_versions(run.get("versions", {})) != plan["runtime_versions"]:
        return "condition_runtime_version_mismatch"
    if run.get("versions", {}).get("manifest_sha256") != plan["dataset_manifest_sha256"]:
        return "condition_manifest_sha_mismatch"
    expected = {**dict(config), "mode": "mock" if mode == "dry-run" else "live"}
    if run.get("config") != expected:
        return "condition_config_mismatch"
    if run.get("dry_run") is not (mode == "dry-run"):
        return "condition_mode_mismatch"
    if len(run.get("schedule", [])) != 1:
        return "unexpected_schedule_size"
    session = run["schedule"][0]
    if (session.get("case_id"), session.get("group"), session.get("script_version")) != (
            condition["case_id"], condition["group"], condition["script_version"]):
        return "condition_identity_mismatch"
    return None


def _check_cross_batch_duplicates(runtime_root: Path, plan: Mapping[str, Any], current_output: Path) -> None:
    if plan["mode"] != "live":
        return
    for ledger_path in runtime_root.glob("interview-reliability-v4-*/ledger.json"):
        if ledger_path.resolve() == (current_output / "ledger.json").resolve():
            continue
        try:
            existing = json.loads(ledger_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            raise BatchError(f"cannot verify prior batch ledger: {ledger_path.as_posix()}") from None
        old_plan = existing.get("plan", {})
        if (old_plan.get("dataset_manifest_sha256") != plan.get("dataset_manifest_sha256")
                or old_plan.get("config_sha256") != plan.get("config_sha256")
                or old_plan.get("runtime_source_sha256") != plan.get("runtime_source_sha256")
                or old_plan.get("mode") != "live"):
            continue
        used = [item.get("condition_id") for item in existing.get("conditions", [])
                if item.get("attempted") or item.get("run_id")]
        if used:
            raise BatchError("a prior live batch already attempted matching conditions: " + ", ".join(used))


def _invoke_runner(command: list[str], *, cwd: Path, env: Mapping[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, cwd=cwd, env=dict(env), capture_output=True, text=True, check=False)


def run_batch(*, dataset_path: Path, config_path: Path, output_dir: Path, mode: str,
              resume: bool = False, runtime_root: Path | None = None,
              expected_runtime_sha256: str = EXPECTED_RUNTIME_SOURCE_SHA256,
              command_runner: Callable[..., subprocess.CompletedProcess[str]] = _invoke_runner,
              versions_provider: Callable[[], dict[str, Any]] = runtime_versions) -> dict[str, Any]:
    """Preflight then run one selected condition per child process with a shared batch cap."""
    if mode not in {"dry-run", "live"}:
        raise BatchError("mode must be dry-run or live")
    runtime_root = (runtime_root or (ROOT / "runtime-data")).resolve()
    dataset_path = (ROOT / dataset_path).resolve() if not dataset_path.is_absolute() else dataset_path.resolve()
    config_path = (ROOT / config_path).resolve() if not config_path.is_absolute() else config_path.resolve()
    output_dir = (ROOT / output_dir).resolve() if not output_dir.is_absolute() else output_dir.resolve()
    _assert_under_runtime(output_dir, runtime_root)
    if not output_dir.name.startswith("interview-reliability-v4-"):
        raise BatchError("output directory name must start with interview-reliability-v4-")
    dataset, config, versions, config_sha, runtime_sha, lineage = _load_inputs(
        dataset_path, config_path, expected_runtime_sha256, versions_provider)
    conditions = build_schedule(dataset)
    plan = _plan_metadata(dataset_path, config_path, dataset, config_sha, runtime_sha, mode,
                          conditions, lineage, float(config["max_attempt_cost"]))
    if plan["max_calls_upper"] > int(config["total_calls_budget"]):
        raise BatchError("worst-case call schedule exceeds the batch call budget")
    if plan["max_budget_charge_upper"] > float(config["total_cost_budget"]) + 1e-9:
        raise BatchError("worst-case budget reservation exceeds the batch cost budget")
    _check_cross_batch_duplicates(runtime_root, plan, output_dir)
    ledger_path, ledger = _load_or_create_ledger(output_dir, plan, config,
                                                 ROOT / DEFAULT_HISTORY, resume=resume)
    lock = _acquire_lock(runtime_root, output_dir)
    try:
        ledger["status"] = "running"
        ledger["runtime"] = {"program_git_sha": versions.get("program", {}).get("git_sha"),
                             "program_git_dirty": versions.get("program", {}).get("git_dirty"),
                             "source_sha256": runtime_sha}
        _save_ledger(ledger_path, ledger)
        for condition in ledger["conditions"]:
            condition_id = condition["condition_id"]
            run_path = Path(condition["output_path"])
            status = condition.get("status")
            if status in {"completed", "failed", "halted_api_error"}:
                if not run_path.is_file() or sha256_file(run_path) != condition.get("run_sha256"):
                    raise BatchError(f"recorded condition artifact changed or missing: {condition_id}")
                run, _ = _read_run(run_path)
                if run.get("status") == "running" or run.get("execution_completed") is not True:
                    raise BatchError(f"recorded condition run is incomplete; do not repeat it: {condition_id}")
                contract_error = _run_contract_error(run, condition, plan, config, mode)
                if contract_error:
                    raise BatchError(f"recorded condition contract changed: {condition_id} ({contract_error})")
                if status in {"failed", "halted_api_error"} and not (
                        _continue_after_output_failure(run) or _common_provider_error(run)):
                    ledger["status"] = "blocked_after_engineering_or_budget_failure"
                    _save_ledger(ledger_path, ledger)
                    return ledger
                continue
            if status in {"interrupted", "blocked_interrupted"}:
                if not run_path.is_file():
                    raise BatchError(f"interrupted condition has no original run artifact: {condition_id}")
                try:
                    _verify_existing_condition_file(condition, run_path)
                except BatchError:
                    ledger["status"] = "blocked_interrupted"
                    _save_ledger(ledger_path, ledger)
                    raise
            if status == "skipped_budget":
                ledger["status"] = "blocked_after_incomplete_or_budget_failure"
                _save_ledger(ledger_path, ledger)
                return ledger
            if status == "running" and not run_path.exists():
                ledger["status"] = "blocked_running_without_run_file"
                _save_ledger(ledger_path, ledger)
                raise BatchError(f"condition was marked running but has no original run file: {condition_id}")
            if run_path.exists():
                try:
                    existing_run = _verify_existing_condition_file(condition, run_path)
                except BatchError:
                    ledger["status"] = "blocked_interrupted"
                    _save_ledger(ledger_path, ledger)
                    raise
                contract_error = _run_contract_error(existing_run, condition, plan, config, mode)
                if contract_error:
                    condition.update(status="failed", error_type=contract_error)
                    ledger["status"] = "failed"
                    _save_ledger(ledger_path, ledger)
                    return ledger
                if _common_provider_error(existing_run):
                    condition["status"] = "halted_api_error"
                    ledger["status"] = "halted_api_error"
                    _save_ledger(ledger_path, ledger)
                    return ledger
                if condition["status"] == "failed" and not _continue_after_output_failure(existing_run):
                    ledger["status"] = "failed"
                    _save_ledger(ledger_path, ledger)
                    return ledger
                _save_ledger(ledger_path, ledger)
                continue
            totals = _compute_totals(ledger)
            worst_calls = int(condition["max_calls_upper"])
            worst_charge = worst_calls * float(config["max_attempt_cost"])
            if totals["remaining_calls"] < worst_calls or totals["remaining_cost"] + 1e-9 < worst_charge:
                condition["status"] = "skipped_budget"
                ledger["status"] = "budget_limited"
                _save_ledger(ledger_path, ledger)
                return ledger
            try:
                _assert_inputs_unchanged(
                    dataset_path, config_path, plan["dataset_manifest_sha256"], plan["config_sha256"],
                    plan["runtime_versions"], plan["v3_shared_file_sha256"], versions_provider,
                )
            except BatchError:
                ledger["status"] = "blocked_input_drift"
                _save_ledger(ledger_path, ledger)
                raise
            command = [
                sys.executable, "scripts/run_interview_experiment.py",
                "--dataset", str(dataset_path), "--config", str(config_path),
                "--case-id", condition["case_id"], "--group", condition["group"],
                "--script-version", condition["script_version"],
                "--dry-run" if mode == "dry-run" else "--live",
                "--output", str(run_path),
            ]
            environment = os.environ.copy()
            existing_pythonpath = environment.get("PYTHONPATH", "")
            env_parts = [str(ROOT / "src"), str(ROOT)]
            if existing_pythonpath:
                env_parts.append(existing_pythonpath)
            environment["PYTHONPATH"] = os.pathsep.join(env_parts)
            condition.update(status="running", attempted=True)
            _save_ledger(ledger_path, ledger)
            result = command_runner(command, cwd=ROOT, env=environment)
            exit_code = getattr(result, "returncode", 1)
            if not run_path.is_file():
                condition.update(status="failed", exit_code=exit_code, error_type="runner_output_missing")
                ledger["status"] = "failed"
                _save_ledger(ledger_path, ledger)
                return ledger
            try:
                run, raw_sha = _read_run(run_path)
            except BatchError:
                condition.update(status="failed", exit_code=exit_code, error_type="runner_output_invalid")
                ledger["status"] = "failed"
                _save_ledger(ledger_path, ledger)
                return ledger
            _fill_condition_result(condition, run, raw_sha, exit_code, attempted=True)
            contract_error = _run_contract_error(run, condition, plan, config, mode)
            if contract_error:
                condition.update(status="failed", error_type=contract_error)
                ledger["status"] = "failed"
                _save_ledger(ledger_path, ledger)
                return ledger
            schedule = run["schedule"]
            session = schedule[0]
            calls = condition.get("calls_reserved")
            charge = float(condition.get("budget_charge") or 0.0)
            if not isinstance(calls, int) or calls > int(condition["max_calls_upper"]) or calls < 0:
                condition.update(status="failed", error_type="per_condition_call_cap_violation")
                ledger["status"] = "failed"
                _save_ledger(ledger_path, ledger)
                return ledger
            if calls > worst_calls:
                condition.update(status="failed", error_type="condition_call_bound_violation")
                ledger["status"] = "failed"
                _save_ledger(ledger_path, ledger)
                return ledger
            if charge > worst_charge + 1e-8:
                condition.update(status="failed", error_type="per_condition_budget_cap_violation")
                ledger["status"] = "failed"
                _save_ledger(ledger_path, ledger)
                return ledger
            if mode == "dry-run" and (run.get("dry_run") is not True or run.get("model_calls") != 0):
                condition.update(status="failed", error_type="dry_run_model_call_detected")
                ledger["status"] = "failed"
                _save_ledger(ledger_path, ledger)
                return ledger
            common_error = _common_provider_error(run)
            complete = run.get("execution_completed") is True and run.get("status") in {"completed", "failed"}
            if common_error:
                condition["status"] = "halted_api_error"
                ledger["status"] = "halted_api_error"
            elif complete and run.get("status") == "completed" and session.get("status") == "completed" and exit_code == 0:
                condition["status"] = "completed"
            elif complete and _continue_after_output_failure(run):
                condition["status"] = "failed"
                condition["error_type"] = session.get("failure_category")
                ledger["status"] = "running"
            elif complete:
                condition["status"] = "failed"
                condition["error_type"] = condition.get("error_type") or "condition_failed"
                ledger["status"] = "failed"
            else:
                condition["status"] = "interrupted"
                condition["error_type"] = condition.get("error_type") or "condition_incomplete"
                ledger["status"] = "blocked_interrupted"
            _save_ledger(ledger_path, ledger)
            if ledger["status"] not in {"running"}:
                return ledger
        finished = all(c.get("status") in {"completed", "failed", "halted_api_error"}
                       for c in ledger["conditions"])
        had_failures = any(c.get("status") in {"failed", "halted_api_error"} for c in ledger["conditions"])
        ledger["status"] = ("completed_with_condition_failures" if had_failures else "completed") if finished else "budget_limited"
        _save_ledger(ledger_path, ledger)
        return ledger
    except KeyboardInterrupt:
        ledger["status"] = "interrupted"
        _save_ledger(ledger_path, ledger)
        return ledger
    finally:
        try:
            lock.unlink()
        except FileNotFoundError:
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--mode", choices=("dry-run", "live"), required=True)
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args(argv)
    try:
        ledger = run_batch(dataset_path=args.dataset, config_path=args.config,
                           output_dir=args.output_dir, mode=args.mode, resume=args.resume)
    except BatchError as exc:
        print(f"blocked: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"status": ledger.get("status"), "plan_sha256": ledger.get("plan_sha256"),
                      "ledger_path": str((args.output_dir / "ledger.json").resolve()),
                      "totals": ledger.get("totals")}, ensure_ascii=False))
    return 0 if ledger.get("status") == "completed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
