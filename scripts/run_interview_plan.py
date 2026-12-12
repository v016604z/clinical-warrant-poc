"""Validate and run the version-locked interview pilot/formal protocol."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import uuid
from typing import Any

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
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
    "estimated_cost_stop_threshold", "pilot_gate", "approved_carryforward",
}
LEGACY_PLAN_KEYS = PLAN_KEYS - {"approved_carryforward"}
OPTIONAL_PLAN_KEYS = {"formal_admission"}
EXPLORATORY_ADMISSION = {
    "authorization_id": "research-team-exploratory-2026-12-13",
    "scope": "8_cases_x_2_disclosure_versions_x_3_groups",
    "allowed_formal_attempts": 1,
    "preserve_evidence_validation": True,
    "failed_pilots_remain_failed": True,
    "prior_pilot_plan_sha256": "5ad34b3209f9f88048d4314e43e6458e9f9e19c0e7a6d156e157d0d65fb0bad8",
    "prior_pilot_artifact_sha256": "18e1fe7d73745c071122b3ca29de55207e68493581cf8fd752bf2907f23ae766",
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
PRIOR_PLAN_SHA256 = "58d1bcf4aba4d71edd7bd3f8e4794a118ca662c12555c60421e99b883fa209f0"
PRIOR_SOURCE_FINGERPRINT_SHA256 = "ffc7fc7958943665582b83dbe6e573d8a8649fa4c620ca12802a0cd15835be98"
PRIOR_LEDGER_SHA256 = "3b6d52f829ff13fd89f16c824e04ef6aeb63850b6b5be3626f183abecc28d6a6"
CHAIN_PLAN_SHA256 = "6b1950c9a3f4b951b6531dce70096e2167c306e574474ac23126e5b81b95c049"
CHAIN_SOURCE_FINGERPRINT_SHA256 = "c144f4b9c5d29693e1b8cc5818dfddf97ece220a009adf9a562a74bbadafd432"
CHAIN_LEDGER_SHA256 = "5dcf2eb09393e603bc4d4177298763f51a05c4b99d5a281ec90b50e2373fcab1"
CHAIN_LEDGER_CARRYFORWARD_SHA256 = "349bbda87b35a7161363064fcb212d66fc3262c1d840176691c5711aab6d2128"
CURRENT_PLAN_SHA256 = "28b44cdea69883fa1ab62648b5ad1748453dbb30903eb748b12a8bcc07183090"
CURRENT_SOURCE_FINGERPRINT_SHA256 = "0948c21c617d66702dd9a7644e338ccf08a0346090cb5b854062bd76b4b43441"
CURRENT_LEDGER_SHA256 = "c9089fe77793a2b480344831318aec786f6689e5204b3bcbb2cc7e9b2104d948"
CURRENT_LEDGER_CARRYFORWARD_SHA256 = "b8668969eb93459354c7ec41ef9470983d0e93896980058c601b9a133ab2cbfd"
FD4_PLAN_SHA256 = "fd4dabce019c42ed7d6eb2f1f95fc9931ab850bdc029da5fc2fdea9f1e0ff704"
FD4_SOURCE_FINGERPRINT_SHA256 = "7604574c0019ac44c8a6029c4bced78bf4a0ffa7c5b93bd37fcb0de3534b1fb6"
FD4_LEDGER_SHA256 = "4a122039cb4b04050351c21cecd2bf9b5f0b94d2c32342570a697361271eb13d"
FD4_LEDGER_CARRYFORWARD_SHA256 = "f71ed1176d4fa0b3b2ff677436fb9e99ce3c3f4f57aa7aa5f976ff1ab39a8084"
PILOT_PREVIOUS_BUDGET = 240
FORMAL_PREVIOUS_BUDGET = 1920
PILOT_CURRENT_BUDGET = 300
FORMAL_CURRENT_BUDGET = 1860
CARRYFORWARD_ATTEMPTS = (
    {
        "attempt_id": "1797068301-1f7f664705", "stage": "pilot", "status": "failed",
        "artifact_path": "runs/run-pilot-1797068301-1f7f664705.json",
        "artifact_sha256": "39c8cac3b20eada635cd43eaa08390a957883123b042703b391301d22eb27231",
        "calls_reserved": 0, "budget_charge": 0.0, "known_cost_subtotal": 0.0,
        "cost_complete": True,
        "config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
        "plan_config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
        "dataset_manifest_sha256": "f92399a8aa8917ebf1fd9dba1d2a42c1b40cb8af2f4712f206c73680596b1bfa",
        "bundle_sha256": "97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba",
    },
    {
        "attempt_id": "1797068627-831a60d5f5", "stage": "pilot", "status": "failed",
        "artifact_path": "runs/run-pilot-1797068627-831a60d5f5.json",
        "artifact_sha256": "03e2120f0ee20f7d6d4570d8aca03b82367a86f53afe086bf062e0810ab793b0",
        "calls_reserved": 34, "budget_charge": 0.03957200000000001,
        "known_cost_subtotal": 0.039571999999999996, "cost_complete": True,
        "config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
        "plan_config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
        "dataset_manifest_sha256": "f92399a8aa8917ebf1fd9dba1d2a42c1b40cb8af2f4712f206c73680596b1bfa",
        "bundle_sha256": "97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba",
    },
)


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


def _generation_settings(config: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in config.items()
            if key not in {"total_calls_budget", "total_cost_budget"}}


def _validate_config(config: Any, *, stage: str, pilot_call_allocation: int) -> None:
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
    expected_budget = (pilot_call_allocation, 1.0) if stage == "pilot" else (2160 - pilot_call_allocation, 4.0)
    if (config["total_calls_budget"], config["total_cost_budget"]) != expected_budget:
        raise PlanError(f"{stage} thresholds differ from the reviewed protocol")


def validate_plan(plan_path: Path = PLAN_PATH) -> tuple[dict[str, Any], str]:
    plan = _read_json(plan_path)
    if not isinstance(plan, dict) or set(plan) - OPTIONAL_PLAN_KEYS not in (LEGACY_PLAN_KEYS, PLAN_KEYS):
        raise PlanError("plan manifest fields do not match the protocol schema")
    if "formal_admission" in plan and plan["formal_admission"] != EXPLORATORY_ADMISSION:
        raise PlanError("formal exploratory authorization differs from the reviewed exception")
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
    if sum(configs[stage].get("total_calls_budget", 0) for stage in ("pilot", "formal")
           if isinstance(configs[stage], dict)) != 2160:
        raise PlanError("stage call allocations must preserve the aggregate logical-call cap")
    if not isinstance(plan["config_sha256_by_stage"], dict) or set(plan["config_sha256_by_stage"]) != {"pilot", "formal"}:
        raise PlanError("plan must lock both config hashes")
    carryforward = plan.get("approved_carryforward")
    if carryforward == _approved_carryforward():
        pilot_call_allocation = 300
    elif carryforward is None or carryforward in (_approved_carryforward_58d(), _approved_carryforward_73()):
        pilot_call_allocation = PILOT_PREVIOUS_BUDGET
    else:
        raise PlanError("carry-forward manifest is not a reviewed historical or current plan")
    for stage in ("pilot", "formal"):
        _validate_config(configs[stage], stage=stage, pilot_call_allocation=pilot_call_allocation)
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
    if "approved_carryforward" in plan:
        carryforward = plan["approved_carryforward"]
        if carryforward == _approved_carryforward():
            _verify_prior_plan_snapshot(carryforward, plan)
    return plan, plan_sha


def _runtime_dir(plan_sha: str, *, live: bool) -> Path:
    return RUNTIME_ROOT / plan_sha[:16] / ("live" if live else "dry")


def _approved_carryforward_58d() -> dict[str, Any]:
    return {
        "prior_plan_path": "evaluation/interview/plans/history/gpt-6-luna-v2-plan-58d1bcf4.json",
        "prior_plan_sha256": PRIOR_PLAN_SHA256,
        "prior_source_fingerprint_sha256": PRIOR_SOURCE_FINGERPRINT_SHA256,
        "prior_runtime_directory": "runtime-data/interview-plan/58d1bcf4aba4d71e/live",
        "prior_ledger_path": "runtime-data/interview-plan/58d1bcf4aba4d71e/live/ledger.json",
        "prior_ledger_sha256": PRIOR_LEDGER_SHA256,
        "execution_mode": "live",
        "attempts": [dict(item) for item in CARRYFORWARD_ATTEMPTS],
        "totals": {"calls_reserved": 34, "budget_charge": 0.03957200000000001},
    }


def _approved_carryforward_73() -> dict[str, Any]:
    attempts = (
        {
            "attempt_id": "1797068301-1f7f664705", "stage": "pilot", "status": "failed",
            "execution_mode": "live", "prior_entry_carryforward_imported": True,
            "artifact_path": "runs/run-pilot-carryforward-1797068301-1f7f664705.json",
            "artifact_sha256": "39c8cac3b20eada635cd43eaa08390a957883123b042703b391301d22eb27231",
            "origin_plan_sha256": PRIOR_PLAN_SHA256,
            "origin_source_fingerprint_sha256": PRIOR_SOURCE_FINGERPRINT_SHA256,
            "calls_reserved": 0, "budget_charge": 0.0, "known_cost_subtotal": 0.0,
            "cost_complete": True, "run_status": "failed",
            "config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
            "plan_config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
            "dataset_manifest_sha256": "f92399a8aa8917ebf1fd9dba1d2a42c1b40cb8af2f4712f206c73680596b1bfa",
            "knowledge_bundle_path": "knowledge_bundle.json",
            "bundle_sha256": "97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba",
        },
        {
            "attempt_id": "1797068627-831a60d5f5", "stage": "pilot", "status": "failed",
            "execution_mode": "live", "prior_entry_carryforward_imported": True,
            "artifact_path": "runs/run-pilot-carryforward-1797068627-831a60d5f5.json",
            "artifact_sha256": "03e2120f0ee20f7d6d4570d8aca03b82367a86f53afe086bf062e0810ab793b0",
            "origin_plan_sha256": PRIOR_PLAN_SHA256,
            "origin_source_fingerprint_sha256": PRIOR_SOURCE_FINGERPRINT_SHA256,
            "calls_reserved": 34, "budget_charge": 0.03957200000000001,
            "known_cost_subtotal": 0.039571999999999996, "cost_complete": True, "run_status": "failed",
            "config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
            "plan_config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
            "dataset_manifest_sha256": "f92399a8aa8917ebf1fd9dba1d2a42c1b40cb8af2f4712f206c73680596b1bfa",
            "knowledge_bundle_path": "knowledge_bundle.json",
            "bundle_sha256": "97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba",
        },
        {
            "attempt_id": "1797070114-c2d2c21d6c", "stage": "pilot", "status": "failed",
            "execution_mode": "live", "prior_entry_carryforward_imported": None,
            "artifact_path": "runs/run-pilot-1797070114-c2d2c21d6c.json",
            "artifact_sha256": "3d63d897377bb412419905f55addacdbd840c5cc7da57770b89fe94bfc3145ed",
            "origin_plan_sha256": CHAIN_PLAN_SHA256,
            "origin_source_fingerprint_sha256": CHAIN_SOURCE_FINGERPRINT_SHA256,
            "calls_reserved": 39, "budget_charge": 0.04011830000000001,
            "known_cost_subtotal": 0.040118299999999996, "cost_complete": True, "run_status": "failed",
            "config_sha256": "91ba78ececfce5f26e062fc3141243b98ac38db6f337eecdfb43b110e9f0a371",
            "plan_config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
            "dataset_manifest_sha256": "f92399a8aa8917ebf1fd9dba1d2a42c1b40cb8af2f4712f206c73680596b1bfa",
            "knowledge_bundle_path": "knowledge_bundle.json",
            "bundle_sha256": "97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba",
        },
    )
    return {
        "prior_plan_path": "evaluation/interview/plans/history/gpt-6-luna-v2-plan-6b1950c9.json",
        "prior_plan_sha256": CHAIN_PLAN_SHA256,
        "prior_source_fingerprint_sha256": CHAIN_SOURCE_FINGERPRINT_SHA256,
        "prior_runtime_directory": "runtime-data/interview-plan/6b1950c9a3f4b951/live",
        "prior_ledger_path": "runtime-data/interview-plan/6b1950c9a3f4b951/live/ledger.json",
        "prior_ledger_sha256": CHAIN_LEDGER_SHA256,
        "prior_ledger_carryforward_manifest_sha256": CHAIN_LEDGER_CARRYFORWARD_SHA256,
        "execution_mode": "live",
        "attempts": [dict(item) for item in attempts],
        "totals": {"calls_reserved": 73, "budget_charge": 0.07969030000000002},
    }


def _approved_carryforward_131() -> dict[str, Any]:
    common = {
        "stage": "pilot", "status": "failed", "execution_mode": "live",
        "plan_config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
        "dataset_manifest_sha256": "f92399a8aa8917ebf1fd9dba1d2a42c1b40cb8af2f4712f206c73680596b1bfa",
        "knowledge_bundle_path": "knowledge_bundle.json",
        "bundle_sha256": "97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba",
        "cost_complete": True, "run_status": "failed",
    }
    attempts = (
        {
            **common, "attempt_id": "1797068301-1f7f664705",
            "prior_entry_carryforward_imported": True, "prior_entry_carryforward_seeded": True,
            "artifact_path": "runs/run-pilot-carryforward-1797068301-1f7f664705.json",
            "origin_artifact_path": "runs/run-pilot-1797068301-1f7f664705.json",
            "origin_runtime_directory": "runtime-data/interview-plan/58d1bcf4aba4d71e/live",
            "artifact_sha256": "39c8cac3b20eada635cd43eaa08390a957883123b042703b391301d22eb27231",
            "origin_plan_sha256": PRIOR_PLAN_SHA256,
            "origin_source_fingerprint_sha256": PRIOR_SOURCE_FINGERPRINT_SHA256,
            "origin_plan_config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
            "calls_reserved": 0, "budget_charge": 0.0, "known_cost_subtotal": 0.0,
            "config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
        },
        {
            **common, "attempt_id": "1797068627-831a60d5f5",
            "prior_entry_carryforward_imported": True, "prior_entry_carryforward_seeded": True,
            "artifact_path": "runs/run-pilot-carryforward-1797068627-831a60d5f5.json",
            "origin_artifact_path": "runs/run-pilot-1797068627-831a60d5f5.json",
            "origin_runtime_directory": "runtime-data/interview-plan/58d1bcf4aba4d71e/live",
            "artifact_sha256": "03e2120f0ee20f7d6d4570d8aca03b82367a86f53afe086bf062e0810ab793b0",
            "origin_plan_sha256": PRIOR_PLAN_SHA256,
            "origin_source_fingerprint_sha256": PRIOR_SOURCE_FINGERPRINT_SHA256,
            "origin_plan_config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
            "calls_reserved": 34, "budget_charge": 0.03957200000000001,
            "known_cost_subtotal": 0.039571999999999996,
            "config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
        },
        {
            **common, "attempt_id": "1797070114-c2d2c21d6c",
            "prior_entry_carryforward_imported": None, "prior_entry_carryforward_seeded": True,
            "artifact_path": "runs/run-pilot-carryforward-1797070114-c2d2c21d6c.json",
            "origin_artifact_path": "runs/run-pilot-1797070114-c2d2c21d6c.json",
            "origin_runtime_directory": "runtime-data/interview-plan/6b1950c9a3f4b951/live",
            "artifact_sha256": "3d63d897377bb412419905f55addacdbd840c5cc7da57770b89fe94bfc3145ed",
            "origin_plan_sha256": CHAIN_PLAN_SHA256,
            "origin_source_fingerprint_sha256": CHAIN_SOURCE_FINGERPRINT_SHA256,
            "origin_plan_config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
            "calls_reserved": 39, "budget_charge": 0.04011830000000001,
            "known_cost_subtotal": 0.040118299999999996,
            "config_sha256": "91ba78ececfce5f26e062fc3141243b98ac38db6f337eecdfb43b110e9f0a371",
        },
        {
            **common, "attempt_id": "1797071418-fe4ded4ff9",
            "prior_entry_carryforward_imported": None, "prior_entry_carryforward_seeded": None,
            "artifact_path": "runs/run-pilot-1797071418-fe4ded4ff9.json",
            "origin_artifact_path": "runs/run-pilot-1797071418-fe4ded4ff9.json",
            "origin_runtime_directory": "runtime-data/interview-plan/28b44cdea69883fa/live",
            "artifact_sha256": "3f108fab3646a926a80eb4b1b2a274f86295526122a84d9467716a068beaf21c",
            "origin_plan_sha256": CURRENT_PLAN_SHA256,
            "origin_source_fingerprint_sha256": CURRENT_SOURCE_FINGERPRINT_SHA256,
            "origin_plan_config_sha256": "5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80",
            "calls_reserved": 58, "budget_charge": 0.07084410000000001,
            "known_cost_subtotal": 0.07084410000000001,
            "config_sha256": "e3572707e03ec8b5d596eefe2ac1c24e806d88ea621a43508d1c5685c8915434",
        },
    )
    return {
        "prior_plan_path": "evaluation/interview/plans/history/gpt-6-luna-v2-plan-28b44cde.json",
        "prior_plan_sha256": CURRENT_PLAN_SHA256,
        "prior_source_fingerprint_sha256": CURRENT_SOURCE_FINGERPRINT_SHA256,
        "prior_runtime_directory": "runtime-data/interview-plan/28b44cdea69883fa/live",
        "prior_ledger_path": "runtime-data/interview-plan/28b44cdea69883fa/live/ledger.json",
        "prior_ledger_sha256": CURRENT_LEDGER_SHA256,
        "prior_ledger_carryforward_manifest_sha256": CURRENT_LEDGER_CARRYFORWARD_SHA256,
        "execution_mode": "live", "attempts": [dict(item) for item in attempts],
        "totals": {"calls_reserved": 131, "budget_charge": 0.1505344},
    }


def _approved_carryforward_173() -> dict[str, Any]:
    previous = _approved_carryforward_131()
    attempts = []
    for item in previous["attempts"]:
        copied = dict(item)
        copied["artifact_path"] = f"runs/run-pilot-carryforward-{item['attempt_id']}.json"
        copied["prior_entry_carryforward_seeded"] = True
        attempts.append(copied)
    attempts.append({
        "attempt_id": "1797073387-3ba28bacca", "stage": "pilot", "status": "failed",
        "execution_mode": "live", "prior_entry_carryforward_imported": None,
        "prior_entry_carryforward_seeded": None,
        "artifact_path": "runs/run-pilot-1797073387-3ba28bacca.json",
        "origin_artifact_path": "runs/run-pilot-1797073387-3ba28bacca.json",
        "origin_runtime_directory": "runtime-data/interview-plan/fd4dabce019c42ed/live",
        "artifact_sha256": "9d2d43b2d2b4087677c69def447ae2799a41e3f036ddf588efef22717450824c",
        "origin_plan_sha256": FD4_PLAN_SHA256,
        "origin_source_fingerprint_sha256": FD4_SOURCE_FINGERPRINT_SHA256,
        "origin_plan_config_sha256": "eadcd1ff07fe8b6beef91120e89af01fcf02a70c68a8604e0fa2f38d2de68f7e",
        "plan_config_sha256": "eadcd1ff07fe8b6beef91120e89af01fcf02a70c68a8604e0fa2f38d2de68f7e",
        "dataset_manifest_sha256": "f92399a8aa8917ebf1fd9dba1d2a42c1b40cb8af2f4712f206c73680596b1bfa",
        "knowledge_bundle_path": "knowledge_bundle.json",
        "bundle_sha256": "97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba",
        "calls_reserved": 42, "budget_charge": 0.05440410000000004,
        "known_cost_subtotal": 0.044404100000000016, "cost_complete": False,
        "run_status": "failed",
        "config_sha256": "1a239f5a8260228d54e17a8e7045248c318fa00e03c806291d821ddfbaf66330",
    })
    return {
        "prior_plan_path": "evaluation/interview/plans/history/gpt-6-luna-v2-plan-fd4dabce.json",
        "prior_plan_sha256": FD4_PLAN_SHA256,
        "prior_source_fingerprint_sha256": FD4_SOURCE_FINGERPRINT_SHA256,
        "prior_runtime_directory": "runtime-data/interview-plan/fd4dabce019c42ed/live",
        "prior_ledger_path": "runtime-data/interview-plan/fd4dabce019c42ed/live/ledger.json",
        "prior_ledger_sha256": FD4_LEDGER_SHA256,
        "prior_ledger_carryforward_manifest_sha256": FD4_LEDGER_CARRYFORWARD_SHA256,
        "execution_mode": "live", "attempts": attempts,
        "totals": {"calls_reserved": 173, "budget_charge": 0.20493850000000005},
    }


def _approved_carryforward_197() -> dict[str, Any]:
    path = ROOT / "evaluation/interview/plans/history/gpt-6-luna-v2-carryforward-197.json"
    if _sha256_file(path) != "45174492b8890053148b5e4956348fec57b24dda2a133a6d55af1d2630d44fac":
        raise PlanError("approved carry-forward manifest changed")
    return _read_json(path)


def _approved_carryforward_199() -> dict[str, Any]:
    path = ROOT / "evaluation/interview/plans/history/gpt-6-luna-v2-carryforward-199.json"
    if _sha256_file(path) != "bd4337d802988f336e159749b0d46e49a65d56932c1bf0dd4751e6d2132bd4b9":
        raise PlanError("approved carry-forward manifest changed")
    return _read_json(path)


def _approved_carryforward_242() -> dict[str, Any]:
    path = ROOT / "evaluation/interview/plans/history/gpt-6-luna-v2-carryforward-242.json"
    if _sha256_file(path) != "f89246cb510f298ec086d6e754d93fb1e49a23b8dbd4ab938bcbd62e51a50f39":
        raise PlanError("approved carry-forward manifest changed")
    return _read_json(path)


def _approved_carryforward() -> dict[str, Any]:
    path = ROOT / "evaluation/interview/plans/history/gpt-6-luna-v2-carryforward-300.json"
    if _sha256_file(path) != "79fe159992376e4713c224bcf6e6e198754939465d9eec496b7afff444c0caec":
        raise PlanError("approved carry-forward manifest changed")
    return _read_json(path)


def _legacy_approved_carryforward() -> dict[str, Any]:
    previous = _approved_carryforward_173()
    return {
        "prior_plan_path": previous["prior_plan_path"],
        "prior_plan_sha256": previous["prior_plan_sha256"],
        "prior_source_fingerprint_sha256": previous["prior_source_fingerprint_sha256"],
        "prior_runtime_directory": previous["prior_runtime_directory"],
        "prior_ledger_path": previous["prior_ledger_path"],
        "prior_ledger_sha256": previous["prior_ledger_sha256"],
        "prior_ledger_carryforward_manifest_sha256": previous[
            "prior_ledger_carryforward_manifest_sha256"],
        "execution_mode": previous["execution_mode"],
        "attempts": [dict(item) for item in previous["attempts"]],
        "totals": dict(previous["totals"]),
    }


def _verify_prior_plan_snapshot(carryforward: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    snapshot = ROOT / carryforward["prior_plan_path"]
    if _sha256_file(snapshot) != carryforward["prior_plan_sha256"]:
        raise PlanError("approved carry-forward prior plan snapshot changed")
    prior_plan = _read_json(snapshot)
    prior_configs = prior_plan.get("config_by_stage")
    current_configs = plan.get("config_by_stage")
    if (prior_plan.get("protocol_version") != "interview-plan-v1"
            or prior_plan.get("source_fingerprint_sha256") != carryforward["prior_source_fingerprint_sha256"]
            or prior_plan.get("dataset_manifest_sha256") != plan["dataset_manifest_sha256"]
            or prior_plan.get("knowledge_bundle_path") != plan["knowledge_bundle_path"]
            or prior_plan.get("knowledge_bundle_sha256") != plan["knowledge_bundle_sha256"]
            or not isinstance(prior_configs, dict) or not isinstance(current_configs, dict)
            or any(_generation_settings(prior_configs[stage]) != _generation_settings(current_configs[stage])
                   for stage in ("pilot", "formal"))
            or (prior_configs["pilot"].get("total_calls_budget"),
                prior_configs["formal"].get("total_calls_budget")) not in {
                    (PILOT_PREVIOUS_BUDGET, FORMAL_PREVIOUS_BUDGET),
                    (PILOT_CURRENT_BUDGET, FORMAL_CURRENT_BUDGET)}
            or (prior_configs["pilot"].get("total_cost_budget"),
                prior_configs["formal"].get("total_cost_budget")) != (1.0, 4.0)
            or prior_plan.get("total_logical_call_cap") != plan.get("total_logical_call_cap")
            or prior_plan.get("estimated_cost_stop_threshold") != plan.get("estimated_cost_stop_threshold")
            or prior_plan.get("approved_carryforward") != (
                _approved_carryforward_242() if carryforward["prior_plan_sha256"] ==
                "5ad34b3209f9f88048d4314e43e6458e9f9e19c0e7a6d156e157d0d65fb0bad8" else
                _approved_carryforward_199() if carryforward["prior_plan_sha256"] ==
                "43415141726273a809cae12d3da2af9c599a827ccba08b31abbe2bf45b173e29" else
                _approved_carryforward_197() if carryforward["prior_plan_sha256"] ==
                "bfa71dbd81964db39cf0c23153b276c5c3817b373b5e4c1213250de3b94b4883" else
                _approved_carryforward_173() if carryforward["prior_plan_sha256"] ==
                "e875dcda9df13c8ee36c3c777ddc011e33604b35fa32867edc5b1c131fbe80db"
                else _approved_carryforward_131())):
        raise PlanError("approved carry-forward changes dataset, bundle, or generation settings")
    if (not isinstance(prior_plan.get("config_sha256_by_stage"), dict)
            or any(_sha256_bytes(_canonical(prior_configs[stage]))
                   != prior_plan["config_sha256_by_stage"].get(stage)
                   for stage in ("pilot", "formal"))):
        raise PlanError("approved prior plan config hashes are invalid")
    return prior_plan


def _same_marker(actual: Any, expected: Any) -> bool:
    if expected is None:
        return actual is None
    return type(actual) is bool and actual is expected


def _seed_carryforward_ledger(directory: Path, plan: dict[str, Any], plan_sha: str) -> dict[str, Any]:
    carryforward = plan.get("approved_carryforward")
    if not isinstance(carryforward, dict):
        return {"protocol_version": "interview-ledger-v1", "plan_sha256": plan_sha,
                "execution_mode": "live", "attempts": []}
    if carryforward != _approved_carryforward():
        raise PlanError("approved carry-forward manifest differs from reviewed evidence")
    prior_plan = _verify_prior_plan_snapshot(carryforward, plan)
    prior_ledger_path = ROOT / carryforward["prior_ledger_path"]
    if _sha256_file(prior_ledger_path) != carryforward["prior_ledger_sha256"]:
        raise PlanError("approved carry-forward ledger changed; refusing budget reset")
    prior_ledger = _read_json(prior_ledger_path)
    if (prior_ledger.get("protocol_version") != "interview-ledger-v1"
            or prior_ledger.get("plan_sha256") != carryforward["prior_plan_sha256"]
            or prior_ledger.get("execution_mode") != "live"
            or prior_ledger.get("carryforward_manifest_sha256")
            != carryforward["prior_ledger_carryforward_manifest_sha256"]
            or not isinstance(prior_ledger.get("attempts"), list)
            or len(prior_ledger["attempts"]) != len(carryforward["attempts"])):
        raise PlanError("approved carry-forward ledger identity is invalid")
    expected_ids = [item["attempt_id"] for item in carryforward["attempts"]]
    if len(set(expected_ids)) != len(expected_ids):
        raise PlanError("approved carry-forward contains duplicate attempt IDs")
    if carryforward["prior_plan_sha256"] in {
            "e875dcda9df13c8ee36c3c777ddc011e33604b35fa32867edc5b1c131fbe80db",
            "bfa71dbd81964db39cf0c23153b276c5c3817b373b5e4c1213250de3b94b4883",
            "43415141726273a809cae12d3da2af9c599a827ccba08b31abbe2bf45b173e29",
            "5ad34b3209f9f88048d4314e43e6458e9f9e19c0e7a6d156e157d0d65fb0bad8"}:
        return _seed_verified_extension(directory, plan, plan_sha, prior_plan, prior_ledger)
    previous_allowlist = {item["attempt_id"]: item for item in _approved_carryforward_131()["attempts"]}
    old_leaf_allowlist = {item["attempt_id"]: item for item in _approved_carryforward_58d()["attempts"]}
    latest_plan_evidence = _approved_carryforward_173()
    source_plan_files = {
        PRIOR_PLAN_SHA256: _approved_carryforward_58d(),
        CHAIN_PLAN_SHA256: _approved_carryforward_73(),
        CURRENT_PLAN_SHA256: _approved_carryforward_131(),
        FD4_PLAN_SHA256: latest_plan_evidence,
    }
    source_plans: dict[str, dict[str, Any]] = {carryforward["prior_plan_sha256"]: prior_plan}
    source_ledgers: dict[str, dict[str, Any]] = {}
    for source_sha, evidence in source_plan_files.items():
        source_path = ROOT / evidence["prior_plan_path"]
        if _sha256_file(source_path) != source_sha:
            raise PlanError("carry-forward origin plan snapshot changed")
        source_plan = _read_json(source_path)
        if source_plan.get("source_fingerprint_sha256") != evidence["prior_source_fingerprint_sha256"]:
            raise PlanError("carry-forward origin source fingerprint changed")
        source_plans[source_sha] = source_plan
        history_ledger_path = ROOT / evidence["prior_ledger_path"]
        if _sha256_file(history_ledger_path) != evidence["prior_ledger_sha256"]:
            raise PlanError("carry-forward origin ledger changed")
        history_ledger = _read_json(history_ledger_path)
        if (history_ledger.get("protocol_version") != "interview-ledger-v1"
                or history_ledger.get("plan_sha256") != source_sha
                or history_ledger.get("execution_mode") != "live"
                or not isinstance(history_ledger.get("attempts"), list)
                or ("prior_ledger_carryforward_manifest_sha256" in evidence
                    and history_ledger.get("carryforward_manifest_sha256")
                    != evidence["prior_ledger_carryforward_manifest_sha256"])):
            raise PlanError("carry-forward origin ledger identity changed")
        source_ledgers[source_sha] = history_ledger
    if (source_plans[CHAIN_PLAN_SHA256].get("approved_carryforward") != _approved_carryforward_58d()
            or source_plans[CURRENT_PLAN_SHA256].get("approved_carryforward") != _approved_carryforward_73()
            or source_plans[FD4_PLAN_SHA256].get("approved_carryforward") != _approved_carryforward_131()):
        raise PlanError("carry-forward origin chain does not match the pinned predecessor allowlists")
    origin_runtime = {
        PRIOR_PLAN_SHA256: _approved_carryforward_58d()["prior_runtime_directory"],
        CHAIN_PLAN_SHA256: _approved_carryforward_73()["prior_runtime_directory"],
        CURRENT_PLAN_SHA256: _approved_carryforward_131()["prior_runtime_directory"],
        FD4_PLAN_SHA256: latest_plan_evidence["prior_runtime_directory"],
    }
    for source_plan_sha, source_plan in source_plans.items():
        if source_plan_sha not in origin_runtime:
            continue
        if source_plan.get("dataset_manifest_sha256") != plan["dataset_manifest_sha256"]:
            raise PlanError("carry-forward origin dataset differs from the current plan")
    prior_runtime = ROOT / carryforward["prior_runtime_directory"]
    runs_dir = directory / "runs"
    imported: list[dict[str, Any]] = []
    copy_jobs: list[tuple[Path, Path, str]] = []
    for prior_entry, expected in zip(prior_ledger["attempts"], carryforward["attempts"], strict=True):
        entry_fields = {
            "attempt_id": expected["attempt_id"], "stage": expected["stage"],
            "status": expected["status"], "execution_mode": expected["execution_mode"],
            "carryforward_imported": expected["prior_entry_carryforward_imported"],
            "carryforward_seeded": expected["prior_entry_carryforward_seeded"],
            "origin_plan_sha256": expected["origin_plan_sha256"],
            "origin_source_fingerprint_sha256": expected["origin_source_fingerprint_sha256"],
            "run_path": expected["artifact_path"], "calls_reserved": expected["calls_reserved"],
            "budget_charge": expected["budget_charge"],
            "known_cost_subtotal": expected["known_cost_subtotal"],
            "cost_complete": expected["cost_complete"], "run_status": expected["run_status"],
            "config_sha256": expected["config_sha256"],
            "plan_config_sha256": expected["plan_config_sha256"],
            "dataset_manifest_sha256": expected["dataset_manifest_sha256"],
            "knowledge_bundle_path": expected["knowledge_bundle_path"],
            "bundle_sha256": expected["bundle_sha256"], "artifact_sha256": expected["artifact_sha256"],
        }
        if any(prior_entry.get(key) != value for key, value in entry_fields.items()
               if key not in {"carryforward_imported", "carryforward_seeded"}):
            raise PlanError("approved carry-forward attempt differs from its pinned descriptor")
        if (not _same_marker(prior_entry.get("carryforward_imported"),
                             expected["prior_entry_carryforward_imported"])
                or not _same_marker(prior_entry.get("carryforward_seeded"),
                                    expected["prior_entry_carryforward_seeded"])):
            raise PlanError("approved carry-forward origin markers changed")
        previous = previous_allowlist.get(expected["attempt_id"])
        is_inherited = previous is not None
        if (is_inherited
                and (not _same_marker(expected["prior_entry_carryforward_imported"],
                                      previous["prior_entry_carryforward_imported"])
                     or type(expected["prior_entry_carryforward_seeded"]) is not bool
                     or expected["prior_entry_carryforward_seeded"] is not True)):
            raise PlanError("inherited carry-forward markers differ from the prior ledger")
        source_plan = source_plans.get(expected["origin_plan_sha256"])
        if (source_plan is None
                or expected["origin_source_fingerprint_sha256"] != source_plan.get("source_fingerprint_sha256")
                or expected["origin_runtime_directory"] != origin_runtime.get(expected["origin_plan_sha256"])
                or expected["origin_plan_config_sha256"]
                != source_plan.get("config_sha256_by_stage", {}).get(expected["stage"])
                or expected["plan_config_sha256"] != expected["origin_plan_config_sha256"]):
            raise PlanError("carry-forward attempt origin does not match its frozen source plan")
        origin_ledger = source_ledgers[expected["origin_plan_sha256"]]
        origin_matches = [(origin_index, origin_entry)
                          for origin_index, origin_entry in enumerate(origin_ledger["attempts"])
                          if origin_entry.get("attempt_id") == expected["attempt_id"]]
        if len(origin_matches) != 1:
            raise PlanError("carry-forward origin attempt is missing or duplicated")
        origin_index, origin_entry = origin_matches[0]
        origin_fields = {
            "stage": expected["stage"], "status": expected["status"],
            "execution_mode": "live", "run_path": expected["origin_artifact_path"],
            "calls_reserved": expected["calls_reserved"], "budget_charge": expected["budget_charge"],
            "known_cost_subtotal": expected["known_cost_subtotal"],
            "cost_complete": expected["cost_complete"], "run_status": expected["run_status"],
            "config_sha256": expected["config_sha256"],
            "plan_config_sha256": expected["origin_plan_config_sha256"],
            "dataset_manifest_sha256": expected["dataset_manifest_sha256"],
            "knowledge_bundle_path": expected["knowledge_bundle_path"],
            "bundle_sha256": expected["bundle_sha256"], "artifact_sha256": expected["artifact_sha256"],
        }
        if any(origin_entry.get(key) != value for key, value in origin_fields.items()):
            raise PlanError("carry-forward source ledger entry differs from its pinned descriptor")
        if is_inherited:
            if any(expected.get(key) != previous.get(key) for key in (
                        "attempt_id", "stage", "status", "artifact_sha256", "origin_plan_sha256",
                        "origin_source_fingerprint_sha256", "calls_reserved", "budget_charge",
                        "known_cost_subtotal", "cost_complete", "config_sha256", "plan_config_sha256",
                        "dataset_manifest_sha256", "bundle_sha256")):
                raise PlanError("seeded attempt is not present in the immediate prior allowlist")
        elif (previous is not None or expected["prior_entry_carryforward_imported"] is not None
              or expected["prior_entry_carryforward_seeded"] is not None
              or expected["origin_plan_sha256"] != carryforward["prior_plan_sha256"]
              or expected["origin_source_fingerprint_sha256"] != carryforward["prior_source_fingerprint_sha256"]
              or expected["origin_artifact_path"] != expected["artifact_path"]):
            raise PlanError("current-source attempt has an invalid origin marker")
        if (expected["status"] != "failed" or expected["execution_mode"] != "live"
                or expected["knowledge_bundle_path"] != plan["knowledge_bundle_path"]
                or expected["dataset_manifest_sha256"] != plan["dataset_manifest_sha256"]
                or expected["bundle_sha256"] != plan["knowledge_bundle_sha256"]):
            raise PlanError("approved carry-forward attempt accounting or package identity is invalid")
        source_path = _safe_run_path(prior_runtime, prior_entry.get("run_path"))
        if (prior_entry.get("run_path") != expected["artifact_path"] or not source_path.is_file()
                or _sha256_file(source_path) != expected["artifact_sha256"]):
            raise PlanError("approved carry-forward artifact is missing or changed")
        run = _read_json(source_path)
        if (run.get("plan_sha256") != expected["origin_plan_sha256"]
                or run.get("source_fingerprint_sha256") != expected["origin_source_fingerprint_sha256"]
                or _run_accounting(run).get("calls_reserved") != expected["calls_reserved"]
                or _run_accounting(run).get("budget_charge") != expected["budget_charge"]
                or _run_accounting(run).get("known_cost_subtotal") != expected["known_cost_subtotal"]
                or _run_accounting(run).get("cost_complete") != expected["cost_complete"]
                or run.get("status") != expected["run_status"]
                or run.get("versions", {}).get("manifest_sha256") != expected["dataset_manifest_sha256"]
                or run.get("versions", {}).get("files", {}).get(plan["knowledge_bundle_path"])
                != expected["bundle_sha256"]):
            raise PlanError("approved carry-forward artifact identity or accounting is invalid")
        if is_inherited:
            expected_previous_artifact = previous.get("artifact_path")
            if expected["origin_plan_sha256"] == PRIOR_PLAN_SHA256:
                old_leaf = old_leaf_allowlist.get(expected["attempt_id"])
                if old_leaf is None or old_leaf["artifact_path"] != expected["origin_artifact_path"]:
                    raise PlanError("inherited attempt is not present in the approved oldest-source allowlist")
            elif expected["origin_plan_sha256"] in {CHAIN_PLAN_SHA256, CURRENT_PLAN_SHA256, FD4_PLAN_SHA256}:
                if expected_previous_artifact is None:
                    raise PlanError("inherited attempt is missing from the immediate prior allowlist")
            else:
                raise PlanError("carry-forward origin chain is not approved")
        elif expected["origin_plan_sha256"] == carryforward["prior_plan_sha256"]:
            expected_previous_artifact = expected["artifact_path"]
        else:
            raise PlanError("current-source attempt origin is not in the approved plan chain")
        origin_path = _safe_run_path(ROOT / expected["origin_runtime_directory"],
                                     expected["origin_artifact_path"])
        if (not origin_path.is_file()
                or _sha256_file(origin_path) != expected["artifact_sha256"]
                or (is_inherited and expected_previous_artifact is None)):
            raise PlanError("carry-forward origin artifact is missing or changed")
        if expected["calls_reserved"] == 0:
            if (run.get("artifact_kind") != "launcher_failure_checkpoint_v1"
                    or run.get("failure_phase") != "before_child_spawn"
                    or run.get("api_calls_possible") is not False):
                raise PlanError("zero-call attempt lacks its pre-child audit evidence")
        effective_config = {key: value for key, value in run.get("config", {}).items() if key != "mode"}
        origin_effective_config = _effective_config(
            source_plan, {"attempts": origin_ledger["attempts"][:origin_index]}, expected["stage"])
        if (effective_config != origin_effective_config
                or _sha256_bytes(_canonical(effective_config)) != expected["config_sha256"]
                or _generation_settings(effective_config) != _generation_settings(plan["config_by_stage"][expected["stage"]])):
            raise PlanError("carry-forward artifact config is invalid under its prior plan budget")
        target_name = f"run-pilot-carryforward-{expected['attempt_id']}.json"
        target_path = runs_dir / target_name
        if target_path.exists():
            raise PlanError("carry-forward output exists without its ledger; refusing to reset accounting")
        entry = dict(prior_entry)
        entry["run_path"] = f"runs/{target_name}"
        entry["carryforward_seeded"] = True
        imported.append(entry)
        copy_jobs.append((source_path, target_path, expected["artifact_sha256"]))
    totals = _totals({"attempts": imported})
    expected_totals = carryforward["totals"]
    if totals[0] != expected_totals["calls_reserved"] or totals[1] != expected_totals["budget_charge"]:
        raise PlanError("approved carry-forward totals do not reconcile")
    if (_totals(prior_ledger) != (expected_totals["calls_reserved"], expected_totals["budget_charge"])
            or _totals(prior_ledger, "pilot") != (expected_totals["calls_reserved"], expected_totals["budget_charge"])):
        raise PlanError("prior ledger aggregate totals do not match the carry-forward manifest")
    ledger = {"protocol_version": "interview-ledger-v1", "plan_sha256": plan_sha,
              "execution_mode": "live", "attempts": imported,
              "carryforward_manifest_sha256": _sha256_bytes(_canonical(carryforward))}
    runs_dir.mkdir(parents=True, exist_ok=True)
    created_paths: list[Path] = []
    ledger_path = directory / "ledger.json"
    try:
        for source_path, target_path, expected_digest in copy_jobs:
            with target_path.open("xb") as target_handle:
                created_paths.append(target_path)
                with source_path.open("rb") as source_handle:
                    shutil.copyfileobj(source_handle, target_handle)
                target_handle.flush()
                os.fsync(target_handle.fileno())
            if _sha256_file(target_path) != expected_digest:
                raise PlanError("carry-forward artifact copy did not preserve its bytes")
        _write_json_atomic(ledger_path, ledger)
    except Exception:
        # Only remove files created through exclusive creation in this attempt.
        if not ledger_path.exists():
            resolved_runs = runs_dir.resolve()
            for created in created_paths:
                try:
                    if created.resolve().parent == resolved_runs and created.is_file():
                        created.unlink()
                except OSError:
                    pass
        raise
    return ledger


def _seed_verified_extension(directory: Path, plan: dict[str, Any], plan_sha: str,
                             prior_plan: dict[str, Any], prior_ledger: dict[str, Any]) -> dict[str, Any]:
    """Carry reviewed failed attempts and diagnostic usage without resetting caps."""
    manifest = plan["approved_carryforward"]
    prior_root = ROOT / manifest["prior_runtime_directory"]
    _recover_and_verify_attempts(prior_ledger, prior_root, prior_plan, manifest["prior_plan_sha256"])
    if _totals(prior_ledger) != (manifest["totals"]["calls_reserved"], manifest["totals"]["budget_charge"]):
        raise PlanError("carry-forward totals conflict with the verified prior ledger")
    jobs = []
    imported = []
    for entry, expected in zip(prior_ledger["attempts"], manifest["attempts"], strict=True):
        fields = {key: expected[key] for key in (
            "attempt_id", "stage", "status", "execution_mode", "artifact_sha256", "origin_plan_sha256",
            "origin_source_fingerprint_sha256", "plan_config_sha256", "dataset_manifest_sha256",
            "knowledge_bundle_path", "bundle_sha256", "calls_reserved", "budget_charge", "known_cost_subtotal",
            "cost_complete", "run_status", "config_sha256")}
        if (any(entry.get(key) != value for key, value in fields.items())
                or entry.get("run_path") != expected["artifact_path"]
                or not _same_marker(entry.get("carryforward_imported"), expected["prior_entry_carryforward_imported"])
                or not _same_marker(entry.get("carryforward_seeded"), expected["prior_entry_carryforward_seeded"])):
            raise PlanError("carry-forward attempt differs from its pinned descriptor or origin markers")
        source = _safe_run_path(prior_root, entry["run_path"])
        if not source.is_file() or _sha256_file(source) != expected["artifact_sha256"]:
            raise PlanError("carry-forward artifact missing or changed")
        target = directory / "runs" / f"run-pilot-carryforward-{entry['attempt_id']}.json"
        if target.exists():
            raise PlanError("carry-forward output exists without its ledger")
        copied = dict(entry, carryforward_seeded=True, run_path=target.relative_to(directory).as_posix())
        imported.append(copied)
        jobs.append((source, target, expected["artifact_sha256"]))
    ledger = {"protocol_version": "interview-ledger-v1", "plan_sha256": plan_sha,
              "execution_mode": "live", "attempts": imported,
              "carryforward_manifest_sha256": _sha256_bytes(_canonical(manifest))}
    created = []
    ledger_path = directory / "ledger.json"
    try:
        for source, target, digest in jobs:
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as handle:
                created.append(target)
                with source.open("rb") as source_handle:
                    shutil.copyfileobj(source_handle, handle)
                handle.flush()
                os.fsync(handle.fileno())
            if _sha256_file(target) != digest:
                raise PlanError("carry-forward artifact checksum changed")
        _recover_and_verify_attempts(ledger, directory, plan, plan_sha)
        _write_json_atomic(ledger_path, ledger)
    except Exception:
        if not ledger_path.exists():
            runs = (directory / "runs").resolve()
            for target in created:
                if target.resolve().parent == runs and target.is_file():
                    target.unlink()
        raise
    return ledger


def _load_ledger(directory: Path, plan_sha: str, *, live: bool,
                 plan: dict[str, Any] | None = None) -> dict[str, Any]:
    path = directory / "ledger.json"
    if not path.exists():
        preexisting = list((directory / "runs").glob("run-*.json")) if (directory / "runs").exists() else []
        if preexisting:
            raise PlanError("run outputs exist without a ledger; refusing to reset aggregate accounting")
        if live and plan is not None and plan.get("approved_carryforward") is not None:
            return _seed_carryforward_ledger(directory, plan, plan_sha)
        return {"protocol_version": "interview-ledger-v1", "plan_sha256": plan_sha,
                "execution_mode": "live" if live else "dry", "attempts": []}
    ledger = _read_json(path)
    if (not isinstance(ledger, dict) or ledger.get("protocol_version") != "interview-ledger-v1"
            or ledger.get("plan_sha256") != plan_sha
            or ledger.get("execution_mode") != ("live" if live else "dry")
            or not isinstance(ledger.get("attempts"), list)):
        raise PlanError("ledger does not match the immutable plan")
    if live and plan is not None and plan.get("approved_carryforward") is not None:
        if plan["approved_carryforward"] != _approved_carryforward():
            raise PlanError("approved carry-forward manifest differs from reviewed evidence")
        expected_manifest_sha = _sha256_bytes(_canonical(plan["approved_carryforward"]))
        if ledger.get("carryforward_manifest_sha256") != expected_manifest_sha:
            raise PlanError("ledger carry-forward manifest does not match the immutable plan")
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
    if (plan.get("approved_carryforward") is not None
            and ledger.get("execution_mode") == "live"):
        expected_ids = [item["attempt_id"] for item in plan["approved_carryforward"]["attempts"]]
        imported_ids = [entry.get("attempt_id") for entry in ledger["attempts"]
                        if isinstance(entry, dict) and entry.get("carryforward_seeded") is True]
        if (ledger.get("carryforward_manifest_sha256")
                != _sha256_bytes(_canonical(plan["approved_carryforward"]))
                or imported_ids != expected_ids):
            raise PlanError("ledger does not retain the complete approved carry-forward history")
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
        imported = entry.get("carryforward_seeded") is True
        origin_plan = entry.get("origin_plan_sha256", plan_sha)
        origin_source = entry.get("origin_source_fingerprint_sha256", plan["source_fingerprint_sha256"])
        if imported:
            approved = plan.get("approved_carryforward")
            allowed = {item["attempt_id"]: item for item in approved.get("attempts", [])} if approved else {}
            item = allowed.get(entry.get("attempt_id"))
            marker_matches = (item is not None
                              and _same_marker(entry.get("carryforward_imported"),
                                               item["prior_entry_carryforward_imported"])
                              and _same_marker(entry.get("carryforward_seeded"), True))
            if (approved is None or item is None or origin_plan != item["origin_plan_sha256"]
                    or origin_source != item["origin_source_fingerprint_sha256"]
                    or entry.get("status") != "failed" or entry.get("execution_mode") != "live"
                    or entry.get("artifact_sha256") != item["artifact_sha256"]
                    or not marker_matches):
                raise PlanError("ledger carry-forward origin is not approved")
        elif origin_plan != plan_sha or origin_source != plan["source_fingerprint_sha256"]:
            raise PlanError("ledger attempt source identity differs from the current plan")
        if (run.get("plan_sha256") not in (origin_plan, None)
                or run.get("source_fingerprint_sha256") not in (origin_source, None)
                or (imported
                    and (run.get("plan_sha256") != origin_plan
                         or run.get("source_fingerprint_sha256") != origin_source))):
            raise PlanError("run artifact source identity differs from its ledger origin")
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
        expected_plan_config = (item["origin_plan_config_sha256"] if imported
                                else plan["config_sha256_by_stage"][entry["stage"]])
        if (entry.get("plan_config_sha256") != expected_plan_config
                or entry.get("dataset_manifest_sha256") != plan["dataset_manifest_sha256"]
                or entry.get("knowledge_bundle_path") != plan["knowledge_bundle_path"]
                or entry.get("bundle_sha256") != plan["knowledge_bundle_sha256"]):
            raise PlanError("ledger attempt does not match the frozen plan inputs")
        if imported:
            if _generation_settings(effective_config) != _generation_settings(plan["config_by_stage"][entry["stage"]]):
                raise PlanError("carry-forward generation settings differ from the current plan")
        else:
            expected_config = _effective_config(
                plan, {"attempts": ledger["attempts"][:index]}, entry["stage"])
            if ledger["execution_mode"] != "live":
                expected_config["max_attempt_cost"] = 0.0
            if effective_config != expected_config:
                raise PlanError("run artifact generation settings or aggregate limits differ from the plan")
        if _sha256_bytes(_canonical(effective_config)) != entry.get("config_sha256"):
            raise PlanError("run artifact config differs from its pinned effective settings")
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


def _check_formal_gate(ledger: dict[str, Any], directory: Path, plan: dict[str, Any], plan_sha: str) -> None:
    if plan.get("formal_admission") == EXPLORATORY_ADMISSION:
        if ledger.get("execution_mode") != "live":
            raise PlanError("exploratory exception requires verified live pilot evidence")
        if any(entry.get("stage") == "formal" for entry in ledger["attempts"]):
            raise PlanError("the authorized formal attempt is already registered; retain its checkpoint without repeating calls")
        pilots = [entry for entry in ledger["attempts"] if entry.get("stage") == "pilot"]
        if not pilots:
            raise PlanError("exploratory exception requires the unchanged seventh pilot record")
        latest = pilots[-1]
        run_path = _safe_run_path(directory, latest.get("run_path"))
        if (latest.get("origin_plan_sha256") != EXPLORATORY_ADMISSION["prior_pilot_plan_sha256"]
                or latest.get("artifact_sha256") != EXPLORATORY_ADMISSION["prior_pilot_artifact_sha256"]
                or _sha256_file(run_path) != latest["artifact_sha256"]
                or latest.get("pilot_gate_passed") is not False
                or latest.get("status") != "failed"):
            raise PlanError("exploratory exception pilot evidence changed or was reclassified")
        return
    pilots = [entry for entry in ledger["attempts"] if entry["stage"] == "pilot"]
    if not pilots:
        raise PlanError("formal stage is locked until the six-session DEV-005 pilot passes")
    latest = pilots[-1]
    if (latest.get("carryforward_seeded") is True
            or latest.get("origin_plan_sha256", plan_sha) != plan_sha
            or latest.get("origin_source_fingerprint_sha256", plan["source_fingerprint_sha256"])
            != plan["source_fingerprint_sha256"]):
        raise PlanError("formal stage requires a passing pilot from the current source plan")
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
    status = re.search(r"(?:^|[\s(])status=(\d{3})", value)
    code = re.search(r"(?:^|[\s(])code=([a-z0-9_]{1,80})", value)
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
            if ((details["http_status"] is not None and details["http_status"] >= 400)
                    or details["provider_code"] in {"insufficient_quota", "billing_hard_limit_reached",
                                                     "model_not_found", "permission_denied", "authentication_error",
                                                     "invalid_api_key", "invalid_request_error", "invalid_json_schema"}
                    or details["provider_type"] in {"AuthenticationError", "PermissionDeniedError",
                                                     "NotFoundError", "ModelNotFoundError", "BadRequestError",
                                                     "APIConnectionError", "APITimeoutError", "ConnectionError",
                                                     "TimeoutError", "InternalServerError"}):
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
            # The guarded child stops synchronously before its next paid call
            # and finishes accounting/skipped-session records itself.
            if snapshot.get("provider_stop_enabled") is True:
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
        ledger = _load_ledger(directory, plan_sha, live=live, plan=plan)
        _recover_and_verify_attempts(ledger, directory, plan, plan_sha)
        if stage == "formal":
            _check_formal_gate(ledger, directory, plan, plan_sha)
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
            "origin_plan_sha256": plan_sha,
            "origin_source_fingerprint_sha256": plan["source_fingerprint_sha256"],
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
        if stage == "formal" and plan.get("formal_admission") is not None:
            entry["formal_admission"] = dict(plan["formal_admission"])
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
        if entry.get("formal_admission") is not None:
            run["formal_admission"] = entry["formal_admission"]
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
