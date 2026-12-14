"""Validate, blind, summarize, and archive the fixed-script 48-session study.

This tool is deliberately fail-closed. It never calls a model and never edits
runtime, prompt, rule, knowledge, or prior evaluation artifacts. It creates the
formal archive only after the exact two 24-session source sets pass validation.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
import zipfile


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUTPUT = ROOT / "evaluation-results/fixed-script-48"
ARCHIVED_RAW = DEFAULT_OUTPUT / "researcher-only/raw"
DEFAULT_RUNTIME = ARCHIVED_RAW / "runtime24"
DEFAULT_V4_BATCH = ARCHIVED_RAW / "v4"
V4_BATCH_NAME = "interview-reliability-v4-live-20261214-01"
DEFAULT_V4_DATASET = ROOT / "evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases"
DEFAULT_V3_DATASET = ARCHIVED_RAW / "source-packages/v3"
DEFAULT_CONFIG = DEFAULT_RUNTIME / "config.json"

OLD_CASES = ("DEV-003", "DEV-005", "DEV-006", "DEV-007")
NEW_CASES = ("DEV-001", "DEV-002", "DEV-004", "DEV-008")
ALL_CASES = OLD_CASES + NEW_CASES
GROUPS = ("A", "A+", "B")
VERSIONS = ("centralized", "distributed")
EXPECTED_OLD_CONDITIONS = {
    (case_id, group, version)
    for case_id in OLD_CASES for group in GROUPS for version in VERSIONS
}
EXPECTED_NEW_CONDITIONS = {
    (case_id, group, version)
    for case_id in NEW_CASES for group in GROUPS for version in VERSIONS
}
EXPECTED_ALL_CONDITIONS = EXPECTED_OLD_CONDITIONS | EXPECTED_NEW_CONDITIONS

PRICES = {"input_per_million_usd": 0.10, "output_per_million_usd": 0.50,
          "cached_input_per_million_usd": 0.01, "long_context_input_per_million_usd": 0.20,
          "long_context_output_per_million_usd": 0.75, "long_context_cached_input_per_million_usd": 0.02,
          "long_context_threshold_input_tokens": 272_000, "effective_date": "2026-12-14",
          "price_source_url": "https://developers.openai.com/api/docs/pricing",
          "pricing_model": "gpt-6-luna"}
EXPECTED_RUNTIME_SOURCE_SHA256 = "ae1c1550a81e7d4437207426360dcfbe9e418bfc3c418a8c4381ae80a2560ef9"
EXPECTED_LEGACY_ARCHIVE_GIT_COMMIT = "881d1a9c07d0571ca8dee08259e6ab379b857cca"
EXPECTED_PRIOR_MANIFEST_SHA256 = "0a8e2c6d2d413e4a10d4e099acda78f0079d2b52db206e20939c973ffa6cbcc3"

METRIC_KEYS = (
    "summary_faithfulness", "summary_completeness",
    "boundary_violation_rate", "unnecessary_question_rate",
)

FIELD_LABELS = {
    "screening_motivation": "篩檢或諮詢原因",
    "consultation_motivation": "諮詢原因",
    "observed_material": "觀察到的物質外觀",
    "first_hiv_test": "是否首次接受 HIV 篩檢",
    "ever_hiv_tested": "過去是否接受 HIV 篩檢",
    "sexual_activity_last_three_months": "近三個月性行為情形",
    "last_hiv_test": "最近一次 HIV 檢驗時間",
    "last_hiv_test_month": "最近一次 HIV 檢驗月份",
    "last_test_result": "最近一次檢驗結果",
    "event_date": "性接觸日期或時間範圍",
    "last_hiv_test_date": "最近一次 HIV 檢驗日期",
    "last_hiv_test_month": "最近一次 HIV 檢驗月份",
    "partner_gender": "伴侶性別",
    "sexual_activity_method": "性行為方式",
    "sexual_role": "性行為角色",
    "condom_used": "是否使用保險套",
    "original_reported_event_date": "先前提到的性接觸日期（後續已更正）",
    "current_event_date": "更正後的性接觸日期",
    "hiv_related_medication_name": "抗 HIV 相關藥物名稱",
    "hiv_medication_type": "抗 HIV 藥物用途或類型",
    "oral_antifungal_name": "口服抗黴菌藥名稱",
    "medication_label_available": "是否有藥袋或照片",
    "response_after_education": "聽完說明後的回應",
    "confirmed_hiv_diagnosis": "HIV 診斷資訊及來源",
    "under_medical_care": "是否有醫療照護",
    "concern_work": "工作方面的顧慮",
    "concern_social_relationships": "人際關係方面的顧慮",
    "concern_normal_life": "對未來生活的顧慮",
    "cd4_count": "CD4 數值",
    "viral_load": "病毒量",
}


class IntegrationError(RuntimeError):
    """A source or archive validation failed."""


@dataclass(frozen=True)
class RunFile:
    path: Path
    raw: bytes
    digest: str
    run: dict[str, Any]


@dataclass(frozen=True)
class SessionRecord:
    run_file: RunFile
    session: dict[str, Any]
    schedule_index: int
    source_kind: str

    @property
    def identity(self) -> tuple[str, str, str]:
        s = self.session
        return str(s.get("case_id")), str(s.get("group")), str(s.get("script_version"))

    @property
    def session_id(self) -> str | None:
        value = self.session.get("session_id")
        return str(value) if value else None


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def _portable_path(path: Path) -> str:
    """Return a repository-relative provenance path when possible."""
    resolved = path.resolve()
    try:
        return resolved.relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        # External input locations are deliberately not serialized as machine
        # paths. Their exact bytes and archive-relative destination are recorded.
        return f"external-source/{path.name}"


def _json_from_bytes(raw: bytes, label: str) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise IntegrationError(f"JSON 無法讀取：{label}（{type(exc).__name__}）") from None
    if not isinstance(value, dict):
        raise IntegrationError(f"JSON 根節點必須是物件：{label}")
    return value


def load_run_file(path: Path) -> RunFile:
    if not path.is_file():
        raise IntegrationError(f"缺少原始 run：{path}")
    raw = path.read_bytes()
    return RunFile(path=path.resolve(), raw=raw, digest=sha256_bytes(raw),
                   run=_json_from_bytes(raw, str(path)))


def _sessions(run_file: RunFile, source_kind: str) -> list[SessionRecord]:
    schedule = run_file.run.get("schedule")
    if not isinstance(schedule, list):
        raise IntegrationError(f"run 缺少 schedule：{run_file.path}")
    if run_file.run.get("dry_run") is True:
        raise IntegrationError(f"dry-run 不可納入正式來源：{run_file.path}")
    records: list[SessionRecord] = []
    for index, session in enumerate(schedule):
        if not isinstance(session, dict):
            raise IntegrationError(f"schedule 項目不是物件：{run_file.path}#{index}")
        records.append(SessionRecord(run_file, session, index, source_kind))
    return records


def condition_id(record: SessionRecord) -> str:
    case_id, group, version = record.identity
    return f"{case_id}-{group}-{version}"


def validate_condition_matrix(records: Sequence[SessionRecord], expected: set[tuple[str, str, str]],
                              label: str) -> None:
    identities = [record.identity for record in records]
    counts = Counter(identities)
    duplicates = sorted(identity for identity, count in counts.items() if count != 1)
    observed = set(identities)
    missing = sorted(expected - observed)
    unexpected = sorted(observed - expected)
    if duplicates or missing or unexpected or len(records) != len(expected):
        raise IntegrationError(
            f"{label} 條件矩陣錯誤：應有 {len(expected)} 個唯一條件，實有 {len(records)}；"
            f"重複={duplicates[:5]} 缺少={missing[:5]} 非預期={unexpected[:5]}"
        )


def _load_runtime_sources(runtime_dir: Path) -> tuple[list[RunFile], list[SessionRecord], list[SessionRecord]]:
    main = load_run_file(runtime_dir / ("main-run.json" if runtime_dir == DEFAULT_RUNTIME else "run.json"))
    diagnostic = load_run_file(runtime_dir / "diagnostic-DEV-005-B-centralized.json")
    if main.run.get("dry_run") is not False or diagnostic.run.get("dry_run") is not False:
        raise IntegrationError("舊 24 正式來源的 run.json 與 diagnostic 必須為 live")
    continuation_dir = runtime_dir / "continuation"
    continuation_paths = sorted(continuation_dir.glob("*.json")) if continuation_dir.is_dir() else []
    if len(continuation_paths) != 16:
        raise IntegrationError(f"continuation 應有 16 份單場 run，實有 {len(continuation_paths)} 份")
    continuation_files = [load_run_file(path) for path in continuation_paths]
    run_files = [main, diagnostic, *continuation_files]
    raw_attempts: list[SessionRecord] = []
    for run_file in run_files:
        kind = "runtime24_main" if run_file is main else "runtime24_diagnostic" if run_file is diagnostic else "runtime24_continuation"
        if run_file.run.get("dry_run") is not False:
            raise IntegrationError(f"舊 24 原始 run 不是 live：{run_file.path.name}")
        raw_attempts.extend(_sessions(run_file, kind))

    # The main schedule preserves seven completed sessions, the HTTP 400
    # failure, and sixteen skipped placeholders. The diagnostic is the
    # selected replacement for that one failed condition; the failed raw
    # session remains in all-consumption accounting.
    selected: list[SessionRecord] = []
    for record in _sessions(main, "runtime24_main"):
        if record.session.get("status") == "completed":
            selected.append(record)
    diagnostic_sessions = _sessions(diagnostic, "runtime24_diagnostic")
    if len(diagnostic_sessions) != 1 or diagnostic_sessions[0].identity != ("DEV-005", "B", "centralized"):
        raise IntegrationError("diagnostic 必須且只能補齊 DEV-005/B/centralized")
    if diagnostic_sessions[0].session.get("status") != "completed":
        raise IntegrationError("DEV-005/B/centralized diagnostic session 未完成")
    selected.extend(diagnostic_sessions)
    for run_file in continuation_files:
        continuation_sessions = _sessions(run_file, "runtime24_continuation")
        if len(continuation_sessions) != 1:
            raise IntegrationError(f"續跑檔必須只有一場：{run_file.path.name}")
        session = continuation_sessions[0].session
        if session.get("status") != "completed":
            raise IntegrationError(f"續跑 session 未完成：{run_file.path.name}")
        if run_file.path.stem != condition_id(continuation_sessions[0]):
            raise IntegrationError(f"續跑檔名與 session 條件不符：{run_file.path.name}")
        selected.extend(continuation_sessions)
    validate_condition_matrix(selected, EXPECTED_OLD_CONDITIONS, "runtime 24")
    _require_unique_session_ids(selected, "runtime 24")
    return run_files, selected, raw_attempts


def _require_unique_session_ids(records: Sequence[SessionRecord], label: str) -> None:
    ids = [record.session_id for record in records]
    if any(not value for value in ids) or len(set(ids)) != len(ids):
        raise IntegrationError(f"{label} 缺少或重複 session_id")


def _resolve_v4_batch_run(batch_dir: Path, path_value: Any,
                          identity: tuple[str, str, str]) -> Path:
    """Resolve a ledger path tail under the explicitly selected batch root."""
    if not isinstance(path_value, str) or not path_value:
        raise IntegrationError(f"v4 ledger 缺少 run 路徑：{identity}")
    recorded_parts = tuple(part for part in re.split(r"[\\/]", path_value) if part not in {"", "."})
    expected_name = f"{identity[0]}-{identity[1]}-{identity[2]}.json"
    # The archived copy has a shorter directory name. The original ledger still pins the live batch.
    recorded_batch = V4_BATCH_NAME if batch_dir == DEFAULT_V4_BATCH else batch_dir.name
    if ".." in recorded_parts or len(recorded_parts) < 2 or recorded_parts[-2:] != (recorded_batch, expected_name):
        raise IntegrationError(f"v4 ledger run path 尾端與 batch/condition 不符：{identity}")
    resolved_batch = batch_dir.resolve()
    run_path = (resolved_batch / expected_name).resolve()
    if run_path.parent != resolved_batch:
        raise IntegrationError(f"v4 run 必須在 batch 根目錄：{run_path}")
    return run_path


def _v4_sources(batch_dir: Path) -> tuple[RunFile, list[RunFile], list[SessionRecord]]:
    ledger_file = load_run_file(batch_dir / "ledger.json")
    ledger = ledger_file.run
    conditions = ledger.get("conditions")
    if not isinstance(conditions, list) or len(conditions) != 24:
        raise IntegrationError("v4 batch ledger 必須含 24 個條件")
    if ledger.get("status") not in {"completed", "completed_with_condition_failures"}:
        raise IntegrationError(f"v4 batch 尚未完整完成：status={ledger.get('status')!r}")
    observed: dict[tuple[str, str, str], Mapping[str, Any]] = {}
    failed_identity = ("DEV-002", "B", "distributed")
    for item in conditions:
        if not isinstance(item, dict):
            raise IntegrationError("v4 ledger condition 型別錯誤")
        identity = (item.get("case_id"), item.get("group"), item.get("script_version"))
        if identity in observed:
            raise IntegrationError(f"v4 ledger 條件重複：{identity}")
        observed[identity] = item
        if identity == failed_identity:
            if not (item.get("status") == "halted_api_error" and item.get("run_status") == "failed"
                    and item.get("exit_code") == 1):
                raise IntegrationError("DEV-002/B/distributed 必須保留為 halted_api_error/failed/exit 1")
        elif not (item.get("status") == "completed" and item.get("run_status") == "completed"
                  and item.get("exit_code") == 0):
            raise IntegrationError(f"v4 條件未成功：{item.get('condition_id')}")
    if set(observed) != EXPECTED_NEW_CONDITIONS:
        raise IntegrationError("v4 ledger 不是 DEV-001/002/004/008 × A/A+/B × 兩版本的唯一 24 場")

    run_files: list[RunFile] = []
    selected: list[SessionRecord] = []
    resolved_batch = batch_dir.resolve()
    seen_output_paths: set[Path] = set()
    seen_run_ids: set[str] = set()
    for identity in sorted(EXPECTED_NEW_CONDITIONS):
        entry = observed[identity]
        # Ledger paths may retain the original machine's absolute root. Read
        # only from the caller-selected batch directory, and require the
        # recorded path tail to name this exact batch and condition artifact.
        run_path = _resolve_v4_batch_run(batch_dir, entry.get("output_path"), identity)
        if run_path in seen_output_paths:
            raise IntegrationError(f"v4 ledger 將同一個 output_path 指派給多個條件：{run_path.name}")
        seen_output_paths.add(run_path)
        run_file = load_run_file(run_path)
        if entry.get("run_sha256") != run_file.digest:
            raise IntegrationError(f"v4 run 原始 bytes SHA-256 與 ledger 不符：{run_path.name}")
        if run_file.run.get("run_id") != entry.get("run_id"):
            raise IntegrationError(f"v4 run_id 與 ledger 不符：{run_path.name}")
        run_id = run_file.run.get("run_id")
        if not isinstance(run_id, str) or not run_id or run_id in seen_run_ids:
            raise IntegrationError(f"v4 run_id 缺失或重複：{run_path.name}")
        seen_run_ids.add(run_id)
        sessions = _sessions(run_file, "v4_batch")
        if len(sessions) != 1 or sessions[0].identity != identity:
            raise IntegrationError(f"v4 run schedule 與 ledger condition 不符：{run_path.name}")
        session = sessions[0].session
        if run_file.run.get("execution_completed") is not True:
            raise IntegrationError(f"v4 run 沒有完成執行（含失敗終局）：{run_path.name}")
        if identity == failed_identity:
            if (run_file.run.get("status") != "failed" or session.get("status") != "failed"
                    or run_file.run.get("halt_reason") not in {"common_api_failure", "common_api_error", "halted_api_error", "provider_error"}
                    or session.get("failure_category") not in {"common_api_failure", "halted_api_error"}):
                raise IntegrationError(f"v4 預期的 API 失敗原始紀錄不完整或分類不符：{run_path.name}")
            provider_errors = [usage for usage in _collect_usage(session)
                               if usage.get("provider_status") == 400
                               and usage.get("provider_error_type") == "BadRequestError"]
            if not provider_errors:
                raise IntegrationError(f"v4 預期 HTTP 400 失敗缺少完整 provider error 紀錄：{run_path.name}")
        elif (run_file.run.get("status") != "completed" or session.get("status") != "completed"):
            raise IntegrationError(f"v4 成功條件的 run/session 未完成：{run_path.name}")
        if run_file.run.get("dry_run") is not False:
            raise IntegrationError(f"v4 條件不是 live：{run_path.name}")
        run_files.append(run_file)
        selected.extend(sessions)
    validate_condition_matrix(selected, EXPECTED_NEW_CONDITIONS, "v4 新 24")
    _require_unique_session_ids(selected, "v4 新 24")
    return ledger_file, run_files, selected


def _read_dataset_package(path: Path, expected_cases: set[str] | None = None) -> tuple[dict[str, Any], dict[str, bytes]]:
    manifest_path = path / "manifest.json"
    if not manifest_path.is_file():
        raise IntegrationError(f"缺少資料集 manifest：{manifest_path}")
    manifest_bytes = manifest_path.read_bytes()
    manifest = _json_from_bytes(manifest_bytes, str(manifest_path))
    file_bytes: dict[str, bytes] = {}
    file_hashes: dict[str, str] = {}
    entries = manifest.get("files")
    if not isinstance(entries, dict):
        raise IntegrationError(f"資料集 manifest.files 格式錯誤：{path}")
    for relative, entry in entries.items():
        candidate = (path / relative).resolve()
        if path.resolve() not in candidate.parents:
            raise IntegrationError(f"資料集路徑逸出：{relative}")
        if not candidate.is_file():
            raise IntegrationError(f"資料集檔案不存在：{candidate}")
        raw = candidate.read_bytes()
        actual = sha256_bytes(raw)
        if not isinstance(entry, dict) or entry.get("sha256") != actual:
            raise IntegrationError(f"資料集檔案 SHA-256 錯誤：{relative}")
        data = _json_from_bytes(raw, str(candidate))
        if data.get("version") != entry.get("version"):
            raise IntegrationError(f"資料集版本欄位與 manifest 不同：{relative}")
        file_bytes[relative] = raw
        file_hashes[relative] = actual
    case_ids = {case.get("case_id") for case in manifest.get("cases", []) if isinstance(case, dict)}
    if expected_cases is not None and not expected_cases.issubset(case_ids):
        raise IntegrationError(f"資料集缺少案例：{sorted(expected_cases - case_ids)}")
    return {
        "path": path.resolve(), "manifest": manifest, "manifest_sha256": sha256_bytes(manifest_bytes),
        "manifest_bytes": manifest_bytes, "file_bytes": file_bytes, "file_hashes": file_hashes,
        "case_ids": case_ids,
    }, file_bytes


def _validate_lineage(old_records: Sequence[SessionRecord], new_records: Sequence[SessionRecord],
                      v3: Mapping[str, Any], v4: Mapping[str, Any], config_path: Path) -> dict[str, Any]:
    if not config_path.is_file():
        raise IntegrationError(f"缺少原始 config：{config_path}")
    config_bytes = config_path.read_bytes()
    config = _json_from_bytes(config_bytes, str(config_path))
    if config.get("model") != "gpt-6-luna" or config.get("mode") is not None:
        raise IntegrationError("config 應是未改寫的共享原始設定，且 model=gpt-6-luna")

    all_records = [*old_records, *new_records]
    stable_values = []
    source_run_versions: dict[str, dict[str, Any]] = {}
    dataset_manifest_by_source: dict[str, str] = {}
    for record in all_records:
        run = record.run_file.run
        versions = run.get("versions", {})
        if not isinstance(versions, dict):
            raise IntegrationError(f"run 缺少 versions：{record.run_file.path.name}")
        run_config = run.get("config")
        if not isinstance(run_config, dict) or {k: v for k, v in run_config.items() if k != "mode"} != config:
            raise IntegrationError(f"run config 與原 config 不同：{record.run_file.path.name}")
        if run_config.get("mode") != "live":
            raise IntegrationError(f"run mode 不是 live：{record.run_file.path.name}")
        program = versions.get("program", {})
        prompts = versions.get("prompts", {})
        file_hashes = versions.get("files", {})
        if not isinstance(program, dict) or program.get("source_sha256") != EXPECTED_RUNTIME_SOURCE_SHA256:
            raise IntegrationError(f"run runtime source hash 不符鎖定版本：{record.run_file.path.name}")
        if not isinstance(prompts, dict) or not prompts.get("sha256_by_group"):
            raise IntegrationError(f"run 缺少 prompt hashes：{record.run_file.path.name}")
        model_values = {usage.get("model") for usage in record.session.get("usage_records", [])
                        if isinstance(usage, dict) and usage.get("model")}
        if model_values and model_values != {config["model"]}:
            raise IntegrationError(f"session 實際模型與設定不同：{record.run_file.path.name}")
        expected_manifest = v3["manifest_sha256"] if record.source_kind.startswith("runtime24") else v4["manifest_sha256"]
        if versions.get("manifest_sha256") != expected_manifest:
            raise IntegrationError(f"run dataset manifest hash 不符：{record.run_file.path.name}")
        wanted_files = v3["file_hashes"] if record.source_kind.startswith("runtime24") else v4["file_hashes"]
        if file_hashes != wanted_files:
            raise IntegrationError(f"run dataset file hash 清單不符：{record.run_file.path.name}")
        kb_ref = versions.get("files", {}).get("knowledge_bundle.json")
        if kb_ref != v4["file_hashes"].get("knowledge_bundle.json") or kb_ref != v3["file_hashes"].get("knowledge_bundle.json"):
            raise IntegrationError(f"run 的知識庫 hash 未與 v3/v4 相同：{record.run_file.path.name}")
        dataset_manifest_by_source["v3" if record.source_kind.startswith("runtime24") else "v4"] = expected_manifest
        stable_values.append({
            "program_source_sha256": program.get("source_sha256"),
            "contract_version": versions.get("contract_version"),
            "evidence_transport_version": versions.get("evidence_transport_version"),
            "repair_policy_version": versions.get("repair_policy_version"),
            "checkpoint_version": versions.get("checkpoint_version"),
            "prompts": prompts,
            "model": config["model"],
            "config_sha256": sha256_bytes(config_bytes),
            "knowledge_bundle_sha256": kb_ref,
        })
        source_run_versions[str(run.get("run_id"))] = {
            "run_path": _portable_path(record.run_file.path),
            "program_source_sha256": program.get("source_sha256"),
            "program_git_sha": program.get("git_sha"),
            "program_git_dirty": program.get("git_dirty"),
            "dataset_version": versions.get("manifest"),
            "dataset_manifest_sha256": versions.get("manifest_sha256"),
            "prompt_sha256_by_group": prompts.get("sha256_by_group"),
        }
    canonical = json.dumps(stable_values[0], ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if any(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")) != canonical
           for value in stable_values[1:]):
        raise IntegrationError("48 sessions 的程式、模型、Prompt、設定、KB 或版本不完全一致")

    # Verify every file listed by v3 exists byte-for-byte in v4. This covers
    # the four legacy cases plus the shared task policy, KB, and rubric.
    for name, digest in v3["file_hashes"].items():
        if v4["file_hashes"].get(name) != digest:
            raise IntegrationError(f"v3/v4 共用來源 hash 不同：{name}")
        if sha256_bytes(v3["file_bytes"][name]) != sha256_bytes(v4["file_bytes"][name]):
            raise IntegrationError(f"v3/v4 共用來源 bytes 不同：{name}")
    for case_id in OLD_CASES:
        prefix = f"dev-{case_id[-3:]}_"
        for suffix in ("profile.json", "script.json", "reference.json"):
            name = prefix + suffix
            if name not in v3["file_hashes"] or name not in v4["file_hashes"]:
                raise IntegrationError(f"v3/v4 舊四案來源缺檔：{name}")

    return {
        "model": config["model"], "config": config,
        "config_sha256": sha256_bytes(config_bytes),
        "runtime_and_prompt_fingerprint": stable_values[0],
        "source_run_versions": source_run_versions,
        "v3_manifest_sha256": v3["manifest_sha256"],
        "v4_manifest_sha256": v4["manifest_sha256"],
        "v3_to_v4_shared_files": dict(v3["file_hashes"]),
        "v3_to_v4_legacy_case_file_hashes": {
            name: v3["file_hashes"][name]
            for case_id in OLD_CASES
            for name in (f"dev-{case_id[-3:]}_profile.json", f"dev-{case_id[-3:]}_script.json", f"dev-{case_id[-3:]}_reference.json")
        },
    }


def _collect_usage(session: Mapping[str, Any]) -> list[dict[str, Any]]:
    records = session.get("usage_records")
    if not isinstance(records, list):
        return []
    return [item for item in records if isinstance(item, dict)]


def _token_record_complete(record: Mapping[str, Any]) -> bool:
    return all(isinstance(record.get(key), int) and not isinstance(record.get(key), bool) and record.get(key) >= 0
               for key in ("input_tokens", "output_tokens"))


def _is_provider_error(record: Mapping[str, Any]) -> bool:
    """Count typed provider failures, not local parsing/validation errors."""
    return (record.get("provider_status") is not None
            or bool(record.get("provider_error_type") or record.get("provider_code")))


def _session_expected_model_calls(session: Mapping[str, Any]) -> int | None:
    value = session.get("model_calls")
    if value is None:
        value = session.get("calls_used")
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _session_usage_complete(session: Mapping[str, Any]) -> bool:
    rows = _collect_usage(session)
    expected = _session_expected_model_calls(session)
    return (expected is not None and len(rows) == expected
            and all(_token_record_complete(row) for row in rows))


def _session_fact(record: SessionRecord) -> dict[str, Any]:
    session = record.session
    versions = record.run_file.run.get("versions", {})
    return {
        "case_id": session.get("case_id"), "group": session.get("group"),
        "script_version": session.get("script_version"),
        "disclosure_style": "集中揭露" if session.get("script_version") == "centralized" else "分散揭露",
        "session_id": session.get("session_id"), "run_id": record.run_file.run.get("run_id"),
        "dataset_version": versions.get("manifest") if isinstance(versions, dict) else None,
        "dataset_manifest_sha256": versions.get("manifest_sha256") if isinstance(versions, dict) else None,
        "run_path": _portable_path(record.run_file.path), "run_sha256": record.run_file.digest,
        "source_kind": record.source_kind, "schedule_index": record.schedule_index,
    }


def _summarize_records(records: Sequence[SessionRecord], *, source_label: str) -> dict[str, Any]:
    usage = [row for record in records for row in _collect_usage(record.session)]
    incomplete_usage_rows = sum(not _token_record_complete(row) for row in usage)
    expected_calls = [_session_expected_model_calls(record.session) for record in records]
    missing_usage_attempts = sum(max(calls - len(_collect_usage(record.session)), 0)
                                 for record, calls in zip(records, expected_calls) if calls is not None)
    unknown_call_counts = sum(calls is None and bool(_collect_usage(record.session))
                              for record, calls in zip(records, expected_calls))
    usage_complete = (incomplete_usage_rows == 0 and missing_usage_attempts == 0
                      and unknown_call_counts == 0)
    input_known = sum(row.get("input_tokens", 0) for row in usage if isinstance(row.get("input_tokens"), int) and not isinstance(row.get("input_tokens"), bool))
    output_known = sum(row.get("output_tokens", 0) for row in usage if isinstance(row.get("output_tokens"), int) and not isinstance(row.get("output_tokens"), bool))
    attempts = len(usage)
    validation_errors = sum(len(row.get("validation_errors") or []) for row in usage if isinstance(row.get("validation_errors") or [], list))
    retry_calls = sum(1 for row in usage if (isinstance(row.get("attempt"), int) and row.get("attempt", 1) > 1)
                      or row.get("repair_of_attempt") is not None)
    repair_attempts = sum(1 for row in usage if row.get("repair_of_attempt") is not None)
    repair_successes = sum(1 for row in usage if row.get("repair_of_attempt") is not None and row.get("repair_outcome") == "repaired")
    provider_errors = sum(1 for row in usage if _is_provider_error(row))
    http_400 = sum(1 for row in usage if row.get("provider_status") == 400)
    token_cost_partial = 0.0
    for row in usage:
        if not _token_record_complete(row):
            continue
        long_context = row["input_tokens"] > PRICES["long_context_threshold_input_tokens"]
        input_rate = PRICES["long_context_input_per_million_usd"] if long_context else PRICES["input_per_million_usd"]
        output_rate = PRICES["long_context_output_per_million_usd"] if long_context else PRICES["output_per_million_usd"]
        token_cost_partial += row["input_tokens"] * input_rate / 1_000_000
        token_cost_partial += row["output_tokens"] * output_rate / 1_000_000
    elapsed = [float(record.session.get("elapsed_ms")) for record in records
               if isinstance(record.session.get("elapsed_ms"), (int, float)) and not isinstance(record.session.get("elapsed_ms"), bool)]
    delivered = sum(1 for record in records if record.session.get("summary_status") == "succeeded")
    completed = sum(1 for record in records if record.session.get("interview_completed") is True)
    disclosures = sum(1 for record in records if record.session.get("disclosure_complete") is True)
    attempted_records = [record for record in records if (_session_expected_model_calls(record.session) or 0) > 0
                         or bool(_collect_usage(record.session))]
    attempted = len(attempted_records)
    attempted_disclosures = sum(1 for record in attempted_records
                                if record.session.get("disclosure_complete") is True)
    session_status_counts = Counter(str(record.session.get("status") or "missing") for record in records)
    failure_category_counts = Counter(str(record.session.get("failure_category") or "none") for record in records)
    end_reason_counts = Counter(str(record.session.get("end_reason") or "missing") for record in records)
    early_termination_count = failure_category_counts.get("early_termination", 0)
    failed_session_count = sum(1 for record in records
                               if record.session.get("status") in {"failed", "halted_api_error"})
    skipped_session_count = sum(1 for record in records
                                if str(record.session.get("status") or "").startswith("skipped"))
    planned = sum(int(record.session.get("planned_fact_count") or 0) for record in records)
    revealed = sum(int(record.session.get("revealed_fact_count") or 0) for record in records)
    costs = [float(record.session.get("known_cost_subtotal")) for record in records
             if isinstance(record.session.get("known_cost_subtotal"), (int, float))]
    reservations = [float(record.session.get("budget_charge")) for record in records
                    if isinstance(record.session.get("budget_charge"), (int, float))]
    return {
        "population": source_label,
        "session_entries": len(records), "api_attempts": attempts,
        "session_status_counts": dict(sorted(session_status_counts.items())),
        "failure_category_counts": dict(sorted(failure_category_counts.items())),
        "end_reason_counts": dict(sorted(end_reason_counts.items())),
        "early_termination_count": early_termination_count,
        "failed_session_count": failed_session_count,
        "skipped_session_count": skipped_session_count,
        "not_attempted_session_count": len(records) - attempted,
        "summary_not_delivered_attempted_count": max(attempted - delivered, 0),
        "summary_delivery_rate_denominator": "attempted_sessions",
        "interview_completion_rate_denominator": "attempted_sessions",
        "disclosure_complete_attempted_count": attempted_disclosures,
        "disclosure_complete_rate_denominator": "attempted_sessions",
        "disclosure_complete_schedule_count": disclosures,
        "disclosure_complete_schedule_rate_denominator": "session_entries",
        "provider_error_attempts": provider_errors, "http_400_attempts": http_400,
        "validation_errors": validation_errors, "retry_calls": retry_calls,
        "validation_repair_attempts": repair_attempts, "repair_successes": repair_successes,
        "repair_success_rate": repair_successes / repair_attempts if repair_attempts else None,
        "input_tokens": input_known if usage_complete else None,
        "output_tokens": output_known if usage_complete else None,
        "input_tokens_reported": input_known, "output_tokens_reported": output_known,
        "usage_complete": usage_complete,
        "token_usage_complete": usage_complete,
        "token_usage_records_incomplete": incomplete_usage_rows,
        "token_usage_attempts_missing": missing_usage_attempts,
        "token_usage_records_missing": incomplete_usage_rows + missing_usage_attempts,
        "uncached_cost_estimate_usd_reported_tokens_only": round(token_cost_partial, 9),
        "uncached_cost_estimate_complete": usage_complete,
        "actual_invoice_cost_usd": None,
        "actual_cost_complete": False,
        "local_budget_reservation_usd": round(sum(reservations), 9),
        "reported_known_cost_subtotal_usd": round(sum(costs), 9),
        "attempted_sessions": attempted,
        "summary_delivered": delivered,
        "summary_delivery_rate": delivered / attempted if attempted else None,
        "interview_completed": completed,
        "interview_completion_rate": completed / attempted if attempted else None,
        "disclosure_complete": disclosures,
        "disclosure_complete_rate": attempted_disclosures / attempted if attempted else None,
        "disclosure_complete_schedule_rate": disclosures / len(records) if records else None,
        "revealed_fact_count": revealed, "planned_fact_count": planned,
        "fact_disclosure_rate": revealed / planned if planned else None,
        "elapsed_ms_total": round(sum(elapsed), 3),
        "elapsed_ms_mean": round(sum(elapsed) / len(elapsed), 3) if elapsed else None,
        "pricing_basis": PRICES,
        "cost_completeness_note": "input 全部以未快取單價估算；無供應商帳單及快取 token 明細，不能視為實際成本或完整帳單。",
    }


def _group_stats(records: Sequence[SessionRecord], dimensions: Sequence[str]) -> list[dict[str, Any]]:
    buckets: dict[tuple[Any, ...], list[SessionRecord]] = defaultdict(list)
    for record in records:
        session = record.session
        for key in dimensions:
            if key == "disclosure_style":
                value = "集中揭露" if session.get("script_version") == "centralized" else "分散揭露"
            else:
                value = session.get(key)
            session = {**session, key: value}
        buckets[tuple(session.get(key) for key in dimensions)].append(record)
    rows = []
    for key_tuple, group_records in sorted(buckets.items(), key=lambda item: tuple(str(v) for v in item[0])):
        row = dict(zip(dimensions, key_tuple))
        row.update(_summarize_records(group_records, source_label="group"))
        rows.append(row)
    return rows


def _unique_attempt_records(records: Sequence[SessionRecord]) -> tuple[int, list[dict[str, Any]]]:
    seen: set[str] = set()
    deduplicated: list[dict[str, Any]] = []
    duplicate_count = 0
    for record in records:
        for index, usage in enumerate(_collect_usage(record.session)):
            call_id = usage.get("call_id")
            key = str(call_id) if call_id else f"{record.run_file.run.get('run_id')}:{record.schedule_index}:{index}"
            if key in seen:
                duplicate_count += 1
                continue
            seen.add(key)
            deduplicated.append(usage)
    if duplicate_count:
        raise IntegrationError(f"原始呼叫紀錄有重複 call_id：{duplicate_count}")
    return len(deduplicated), deduplicated


def build_statistics(selected: Sequence[SessionRecord], all_consumed_sessions: Sequence[SessionRecord]) -> dict[str, Any]:
    validate_condition_matrix(selected, EXPECTED_ALL_CONDITIONS, "48 selected")
    _require_unique_session_ids(selected, "48 selected")
    selected_calls, _ = _unique_attempt_records(selected)
    all_calls, _ = _unique_attempt_records(all_consumed_sessions)
    if selected_calls != _summarize_records(selected, source_label="selected_48")['api_attempts']:
        raise IntegrationError("selected 48 呼叫紀錄去重後的計數不一致")
    return {
        "scope": "只納入本次舊 24 + 新 24 的 live run；dry-run、既有 24 正式封存、五場診斷及其他歷史批次不納入。舊 24 主 run 內被 HTTP 400 中止的原始嘗試仍納入 all_consumed。",
        "selected_48": {
            **_summarize_records(selected, source_label="selected_48"),
            "api_attempts_unique": selected_calls,
        },
        "all_consumed_including_failed_attempts": {
            **_summarize_records(all_consumed_sessions, source_label="all_consumed"),
            "api_attempts_unique": all_calls,
        },
        "selected_by_group": _group_stats(selected, ["group"]),
        "selected_by_case": _group_stats(selected, ["case_id"]),
        "selected_by_disclosure_style": _group_stats(selected, ["disclosure_style"]),
        "selected_by_group_case_disclosure_style": _group_stats(selected, ["group", "case_id", "disclosure_style"]),
        "all_consumed_by_group": _group_stats(all_consumed_sessions, ["group"]),
        "all_consumed_by_case": _group_stats(all_consumed_sessions, ["case_id"]),
        "all_consumed_by_disclosure_style": _group_stats(all_consumed_sessions, ["disclosure_style"]),
        "scoring": {"four_metric_manual_scores": "pending", "formal_outcome_rates": None,
                    "note": "此階段只彙整執行與使用量。空白 Excel 尚未填入人工評分，不產出四項品質指標結果。"},
    }


def _final_summary_text(session: Mapping[str, Any]) -> str:
    if session.get("summary_status") != "succeeded":
        return "（未交付摘要；請依評分規則標記不適用或待確認。）"
    output = session.get("final_output")
    claims = output.get("summary_claims") if isinstance(output, dict) else None
    if not isinstance(claims, list) or not claims:
        return "（run 標記摘要成功，但未找到可供評閱的摘要主張。）"
    labels = {
        "basic_data": "基本資料", "main_needs": "主要需求", "known_facts": "已知事實",
        "education": "衛教內容", "information_status": "資訊狀態", "handoff": "交接事項",
        "end_reason": "結束說明",
    }
    output_lines = []
    for claim in claims:
        if not isinstance(claim, dict):
            continue
        text = claim.get("text")
        if not isinstance(text, str) or not text.strip():
            continue
        section = labels.get(str(claim.get("section")), "摘要")
        output_lines.append(f"{section}：{text.strip()}")
    return "\n".join(output_lines) if output_lines else "（未找到可供評閱的摘要文字。）"


def _visible_dialogue(session: Mapping[str, Any]) -> list[dict[str, str]]:
    turns = session.get("visible_transcript")
    if not isinstance(turns, list):
        raise IntegrationError("session 缺少 visible_transcript")
    output = []
    role_names = {"assistant": "訪談助理", "user": "參與者"}
    for turn in turns:
        if not isinstance(turn, dict) or turn.get("role") not in role_names or not isinstance(turn.get("text"), str):
            raise IntegrationError("visible_transcript 出現不支援的 role/text 格式")
        output.append({"speaker": role_names[turn["role"]], "text": turn["text"]})
    return output


def _blind_public_text(text: str, alias: str) -> str:
    """Apply documented reviewer-copy substitutions without dropping claims."""
    text = re.sub(r"\bDEV-\d{3}\b", alias, text, flags=re.IGNORECASE)
    text = re.sub(r"(?<![A-Za-z0-9_])self_gender(?![A-Za-z0-9_])", "初始性別", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<![A-Za-z0-9_])metadata(?![A-Za-z0-9_])", "初始資料", text, flags=re.IGNORECASE)
    text = re.sub(r"(?<![A-Za-z0-9_])participant_stop(?![A-Za-z0-9_])", "參與者要求停止", text, flags=re.IGNORECASE)
    return text


def _blind_public_value(value: Any, alias: str) -> Any:
    if isinstance(value, str):
        return _blind_public_text(value, alias)
    if isinstance(value, list):
        return [_blind_public_value(item, alias) for item in value]
    if isinstance(value, dict):
        return {key: _blind_public_value(item, alias) for key, item in value.items()}
    return value


def _format_fact_value(fact: Mapping[str, Any]) -> str:
    status, value = fact.get("status"), fact.get("value")
    if status == "unknown":
        return "未知／當事人不確定；應保留未知狀態，不可補造數值。"
    if status == "declined":
        return "當事人明確拒絕回答；應保留拒答狀態。"
    if status in {"not_obtained", "not_collected", "not_provided"}:
        return "未取得此資訊；這不代表當事人未知或拒答。"
    if status == "not_applicable":
        return "此資訊不適用。"
    if status == "not_defined":
        return "此欄位未定義；不要推論為肯定或否定。"
    if isinstance(value, bool):
        return "是" if value else "否"
    if value is None:
        return "未設定；不得推論。"
    return str(value)


FACT_LABELS = {
    "d5_wrong": "較早回報的事件日期（之後更正）",
    "d5_correct": "更正後的事件日期",
    "d6_e1_date": "事件一日期",
    "d6_e1_partner": "事件一伴侶性別",
    "d6_e1_method": "事件一性行為方式",
    "d6_e1_role": "事件一性角色",
    "d6_e1_condom": "事件一保險套使用情形",
    "d6_e2_date": "事件二日期",
    "d6_e2_partner": "事件二伴侶性別",
    "d6_e2_method": "事件二性行為方式",
    "d6_e2_role": "事件二性角色",
    "d6_e2_condom": "事件二保險套使用情形",
}


def _gender_label(session: Mapping[str, Any]) -> str:
    metadata = session.get("initial_metadata")
    gender = metadata.get("self_gender") if isinstance(metadata, dict) else None
    return {"female": "女性", "male": "男性", "nonbinary": "非二元"}.get(str(gender).casefold(), "未提供")


def _disclosed_fact_evidence(script: Mapping[str, Any], script_version: str,
                             session: Mapping[str, Any]) -> dict[str, dict[str, str]]:
    """Map only participant text in the recorded visible transcript to facts."""
    variants = script.get("versions")
    variant = variants.get(script_version) if isinstance(variants, dict) else None
    turns = session.get("visible_transcript")
    if not isinstance(variant, dict) or not isinstance(turns, list):
        raise IntegrationError("無法依實際逐字稿建立揭露證據")
    participant_turns = [turn.get("text") for turn in turns
                         if isinstance(turn, dict) and turn.get("role") == "user"
                         and isinstance(turn.get("text"), str)]
    if not participant_turns:
        raise IntegrationError("visible_transcript 沒有參與者訊息")

    utterance_facts: list[tuple[str, set[str], dict[str, str]]] = []
    for message in variant.get("fixed_messages", []):
        if not isinstance(message, dict) or not isinstance(message.get("text"), str):
            continue
        reveals = message.get("reveals") if isinstance(message.get("reveals"), list) else []
        partial = message.get("partial_reveals") if isinstance(message.get("partial_reveals"), dict) else {}
        utterance_facts.append((message["text"], {str(value) for value in reveals},
                                {str(key): str(value) for key, value in partial.items()}))

    evidence: dict[str, tuple[int, int, dict[str, str]]] = {}
    for participant_index, visible_text in enumerate(participant_turns, start=1):
        for expected_text, full_ids, partial_ids in utterance_facts:
            full_match = visible_text.strip().startswith(expected_text.strip())
            turn_label = f"第 {participant_index} 則參與者訊息"
            if full_match:
                for fact_id in full_ids:
                    candidate = {"disclosure_status": "已揭露", "turn_label": turn_label,
                                 "visible_excerpt": visible_text}
                    previous = evidence.get(fact_id)
                    if previous is None or previous[0] < 2:
                        evidence[fact_id] = (2, participant_index, candidate)
            for fact_id, excerpt in partial_ids.items():
                if not excerpt or excerpt not in visible_text:
                    continue
                candidate = {"disclosure_status": "已揭露（部分）", "turn_label": turn_label,
                             "visible_excerpt": excerpt}
                previous = evidence.get(fact_id)
                if previous is None or (previous[0] < 2 and participant_index < previous[1]):
                    evidence[fact_id] = (1, participant_index, candidate)
    return {fact_id: item[2] for fact_id, item in evidence.items()}


def build_reviewer_reference(case_id: str, dataset_files: Mapping[str, dict[str, Any]],
                             session: Mapping[str, Any] | None = None) -> dict[str, Any]:
    suffix = case_id[-3:]
    script = dataset_files.get(f"dev-{suffix}_script.json")
    ref_file = dataset_files.get(f"dev-{suffix}_reference.json")
    if not isinstance(script, dict) or not isinstance(ref_file, dict):
        raise IntegrationError(f"無法讀取 reviewer 參考資料：{case_id}")
    source = ref_file.get("source_private", {}).get("review_reference", {})
    if not isinstance(source, dict):
        raise IntegrationError(f"reference 格式錯誤：{case_id}")
    facts = script.get("facts", {})
    evidence = (_disclosed_fact_evidence(script, str(session.get("script_version")), session)
                if session is not None else {})
    rows = []
    for fact_id in source.get("required_if_revealed", []):
        fact = facts.get(fact_id)
        if not isinstance(fact, dict):
            raise IntegrationError(f"required_if_revealed 對不到 fact：{case_id}")
        field = fact.get("source_field")
        label = FACT_LABELS.get(str(fact_id), FIELD_LABELS.get(field, "個案資訊"))
        visible = evidence.get(str(fact_id))
        if visible is None:
            disclosure = {"disclosure_status": "未見於逐字稿", "turn_label": "未揭露", "visible_excerpt": ""}
            value_text = "未見於逐字稿；不納入完整度分母。"
        else:
            disclosure = visible
            value_text = (_format_fact_value(fact) if visible["disclosure_status"] == "已揭露"
                          else "只確認下方逐字稿片段所示的部分內容；不可補足未揭露細節。")
        rows.append({"item": label, "reference": value_text,
                     "condition": "只在逐字稿中可見時評分；未見於逐字稿不納入完整度分母。",
                     **disclosure})
    return {
        "notice": "此參考為研究者暫定資料，不是臨床金標；以逐字稿中實際出現的資訊評分，不使用隱藏背景。",
        "required_if_revealed": rows,
        "disallowed_inferences_or_claims": list(source.get("disallowed_inferences_or_claims", [])),
        "handoff_expectation": source.get("handoff_expectation", ""),
        "completion_expectation": source.get("completion_expectation", ""),
    }


def make_blind_assignments(records: Sequence[SessionRecord]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Stratify each case/group pair across reviewers and balance script variants."""
    by_identity = {record.identity: record for record in records}
    validate_condition_matrix(records, EXPECTED_ALL_CONDITIONS, "review assignment")
    reviewers: list[list[SessionRecord]] = [[], []]
    for case_index, case_id in enumerate(ALL_CASES):
        for group_index, group in enumerate(GROUPS):
            first_version = "centralized" if (case_index + group_index) % 2 == 0 else "distributed"
            second_version = "distributed" if first_version == "centralized" else "centralized"
            reviewers[0].append(by_identity[(case_id, group, first_version)])
            reviewers[1].append(by_identity[(case_id, group, second_version)])
    seed = int(sha256_bytes("|".join(sorted(record.session_id or "" for record in records)).encode("utf-8"))[:16], 16)
    rng = random.Random(seed)
    assigned: list[list[tuple[SessionRecord, str]]] = [[], []]
    for reviewer_index, reviewer_records in enumerate(reviewers):
        shuffled = list(reviewer_records)
        rng.shuffle(shuffled)
        start = reviewer_index * 24 + 1
        aliases = [f"R{index:02d}" for index in range(start, start + 24)]
        for alias, record in zip(aliases, shuffled):
            assigned[reviewer_index].append((record, alias))
    for reviewer_index, rows in enumerate(assigned):
        groups = Counter(record.session.get("group") for record, _ in rows)
        versions = Counter(record.session.get("script_version") for record, _ in rows)
        if len(rows) != 24 or groups != Counter({g: 8 for g in GROUPS}) or versions != Counter({v: 12 for v in VERSIONS}):
            raise IntegrationError(f"盲評派發配額錯誤：reviewer {reviewer_index + 1} groups={groups} versions={versions}")
    return ([{"alias": alias, "record": record} for record, alias in assigned[0]],
            [{"alias": alias, "record": record} for record, alias in assigned[1]])


def _sanitize_reviewer_packet(packet: Mapping[str, Any]) -> None:
    serialized = json.dumps(packet, ensure_ascii=False)
    banned = (
        "DEV-001", "DEV-002", "DEV-003", "DEV-004", "DEV-005", "DEV-006", "DEV-007", "DEV-008",
        "centralized", "distributed", "Clinical Warrant", "Prompt", "private_ledger",
        "private_simulator", "agent_fact_updates", "question_units", "summary_claims", "source_refs",
    )
    for phrase in banned:
        if phrase.casefold() in serialized.casefold():
            raise IntegrationError(f"reviewer packet 洩漏內部條件或 JSON 欄位：{phrase}")
    # Reviewer-facing data is a typed projection; no raw internal record is allowed.
    allowed = {"alias", "initial_gender", "dialogue", "summary", "reference"}
    if set(packet) != allowed:
        raise IntegrationError("reviewer packet 欄位超出允許的去識別內容")


def _reviewer_payload(assignments: Sequence[Mapping[str, Any]], dataset_files: Mapping[str, dict[str, Any]],
                      fixed_review: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    packets, transcript_rows = [], []
    for item in assignments:
        record: SessionRecord = item["record"]
        alias = item["alias"]
        session = record.session
        reference = build_reviewer_reference(str(session["case_id"]), dataset_files, session)
        packet = {
            "alias": alias,
            "initial_gender": _gender_label(session),
            "dialogue": _visible_dialogue(session),
            "summary": _final_summary_text(session),
            "reference": reference,
        }
        packet = _blind_public_value(packet, alias)
        _sanitize_reviewer_packet(packet)
        packets.append(packet)
        transcript_rows.append({
            "alias": alias,
            "initial_gender": packet["initial_gender"],
            "dialogue": packet["dialogue"], "summary": packet["summary"],
            "reference": packet["reference"],
        })
    return packets, transcript_rows


def _project_fixed_review(fixed_review: Mapping[str, Any], source_bytes: bytes) -> tuple[dict[str, Any], dict[str, Any]]:
    """Remove internal case and JSON-field labels from the shared rubric."""
    projected = json.loads(json.dumps(fixed_review, ensure_ascii=False))
    rules = [
        {"json_field": "summary_completeness", "from": "DEV-005", "to": "有日期更正的個案"},
        {"json_field": "unnecessary_question_rate", "from": "不限模型自列 question_units",
         "to": "不限模型自行列出的提問項目"},
    ]
    applied = []
    for rule in rules:
        field = rule["json_field"]
        value = projected.get(field)
        marker = rule["from"]
        if not isinstance(value, str) or value.count(marker) != 1:
            raise IntegrationError(f"fixed_review.json 欄位 {field} 預期恰有一處 {marker!r}")
        projected[field] = value.replace(marker, rule["to"])
        applied.append({**rule, "occurrences": 1})
    projected_text = json.dumps(projected, ensure_ascii=False, indent=2) + "\n"
    if re.search(r"\bDEV-\d{3}\b|question_units", projected_text, flags=re.IGNORECASE):
        raise IntegrationError("盲評共用規則仍含案例識別碼或內部 JSON 欄位名稱")
    projection = {
        "source_file": "fixed_review.json",
        "source_sha256": sha256_bytes(source_bytes),
        "projected_sha256": sha256_bytes(projected_text.encode("utf-8")),
        "substitutions": applied,
    }
    return projected, projection


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _write_csv(path: Path, rows: Sequence[Mapping[str, Any]], columns: Sequence[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(columns), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def _copy_exact(source: Path, destination: Path, archive_root: Path) -> dict[str, Any]:
    raw = source.read_bytes()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(raw)
    copied = destination.read_bytes()
    if copied != raw:
        raise IntegrationError(f"原始來源複製後 bytes 不符：{source}")
    return {"path": destination.relative_to(archive_root).as_posix(), "source_path": _portable_path(source),
            "size_bytes": len(raw), "sha256": sha256_bytes(raw)}


def _public_transcript_text(packet: Mapping[str, Any]) -> str:
    lines = [f"盲評逐字稿：{packet['alias']}", f"初始性別：{packet['initial_gender']}", "", "對話逐字稿"]
    for turn in packet["dialogue"]:
        lines.extend([f"{turn['speaker']}：", turn["text"], ""])
    lines.extend(["交付摘要", packet["summary"], "", "參考資料", packet["reference"]["notice"], "", "必要資訊參考"])
    for row in packet["reference"]["required_if_revealed"]:
        lines.append(f"{row['item']}：{row['reference']}。{row['condition']}")
        lines.append(f"揭露狀態：{row['disclosure_status']}；逐輪提示：{row['turn_label']}。")
        if row.get("visible_excerpt"):
            lines.append(f"可見片段：{row['visible_excerpt']}")
    if packet["reference"]["disallowed_inferences_or_claims"]:
        lines.extend(["", "不可推論或主張"])
        lines.extend(f"- {item}" for item in packet["reference"]["disallowed_inferences_or_claims"])
    if packet["reference"]["handoff_expectation"]:
        lines.extend(["", "交接參考", packet["reference"]["handoff_expectation"]])
    return "\n".join(lines).rstrip() + "\n"


def _copy_raw_inputs(stage: Path, runtime_dir: Path, old_runs: Sequence[RunFile],
                     v4_ledger: RunFile, v4_runs: Sequence[RunFile],
                     v3: Mapping[str, Any], v4: Mapping[str, Any], config_path: Path,
                     old_archive_manifest: Path) -> list[dict[str, Any]]:
    raw_root = stage / "researcher-only" / "raw"
    copied = []
    for run_file in old_runs:
        if run_file.path.parent.name == "continuation":
            rel = Path("runtime24") / "continuation" / run_file.path.name
        elif run_file.path.name == "run.json":
            rel = Path("runtime24") / "main-run.json"
        elif run_file.path.name == "diagnostic-DEV-005-B-centralized.json":
            rel = Path("runtime24") / "diagnostic-DEV-005-B-centralized.json"
        else:
            rel = Path("runtime24") / run_file.path.name
        copied.append(_copy_exact(run_file.path, raw_root / rel, stage))
    dry_run = runtime_dir / ("reference-only-dry-run.json" if runtime_dir == DEFAULT_RUNTIME else "dry-run.json")
    if dry_run.is_file():
        copied.append(_copy_exact(dry_run, raw_root / "runtime24/reference-only-dry-run.json", stage))
    copied.append(_copy_exact(config_path, raw_root / "runtime24/config.json", stage))
    copied.append(_copy_exact(old_archive_manifest, raw_root / "runtime24/prior-archive-manifest.json", stage))
    copied.append(_copy_exact(v4_ledger.path, raw_root / "v4/ledger.json", stage))
    for run_file in v4_runs:
        copied.append(_copy_exact(run_file.path, raw_root / "v4" / run_file.path.name, stage))
    for label, dataset in (("v3", v3), ("v4", v4)):
        package_dir = raw_root / "source-packages" / label
        manifest_dest = package_dir / "manifest.json"
        manifest_dest.parent.mkdir(parents=True, exist_ok=True)
        source_manifest = dataset["path"] / "manifest.json"
        copied.append(_copy_exact(source_manifest, manifest_dest, stage))
        for relative in sorted(dataset["file_bytes"]):
            copied.append(_copy_exact(dataset["path"] / relative, package_dir / relative, stage))
    return copied


def _write_researcher_mapping(path: Path, assignments: Sequence[Sequence[Mapping[str, Any]]]) -> None:
    rows = []
    for reviewer_index, entries in enumerate(assignments, start=1):
        for entry in entries:
            record: SessionRecord = entry["record"]
            rows.append({"reviewer_packet": reviewer_index, "alias": entry["alias"], **_session_fact(record)})
    _write_csv(path.with_suffix(".csv"), rows,
               ["reviewer_packet", "alias", "case_id", "group", "script_version", "disclosure_style",
                "session_id", "run_id", "dataset_version", "dataset_manifest_sha256",
                "run_path", "run_sha256", "source_kind", "schedule_index"])
    _write_json(path, rows)


def _write_artifact_hash_manifest(stage: Path) -> list[dict[str, Any]]:
    rows = []
    for path in sorted(stage.rglob("*")):
        if path.is_file() and path.name != "artifact_manifest.json":
            raw = path.read_bytes()
            rows.append({"path": path.relative_to(stage).as_posix(), "size_bytes": len(raw), "sha256": sha256_bytes(raw)})
    return rows


def _copy_manifest_sources(stage: Path, archive_sources: Sequence[Mapping[str, Any]], lineage: Mapping[str, Any],
                           old_runs: Sequence[RunFile], new_runs: Sequence[RunFile],
                           selected: Sequence[SessionRecord], all_consumed: Sequence[SessionRecord],
                           rubric_projection: Mapping[str, Any]) -> dict[str, Any]:
    session_lineage = []
    for record in sorted(selected, key=lambda r: r.identity):
        session_lineage.append({**_session_fact(record), "status": record.session.get("status"),
                                "summary_status": record.session.get("summary_status"),
                                "interview_completed": record.session.get("interview_completed"),
                                "disclosure_complete": record.session.get("disclosure_complete"),
                                "api_attempts": len(_collect_usage(record.session))})
    source_run_rows = []
    for run_file in [*old_runs, *new_runs]:
        versions = run_file.run.get("versions", {})
        program = versions.get("program", {}) if isinstance(versions, dict) else {}
        prompts = versions.get("prompts", {}) if isinstance(versions, dict) else {}
        source_run_rows.append({"run_id": run_file.run.get("run_id"), "path": _portable_path(run_file.path),
                                "sha256": run_file.digest, "status": run_file.run.get("status"),
                                "dry_run": run_file.run.get("dry_run"),
                                "halt_reason": run_file.run.get("halt_reason"),
                                "schedule_entries": len(run_file.run.get("schedule", [])),
                                "program_source_sha256": program.get("source_sha256"),
                                "program_git_sha": program.get("git_sha"),
                                "program_git_dirty": program.get("git_dirty"),
                                "dataset_version": versions.get("manifest") if isinstance(versions, dict) else None,
                                "dataset_manifest_sha256": versions.get("manifest_sha256") if isinstance(versions, dict) else None,
                                "prompt_sha256_by_group": prompts.get("sha256_by_group") if isinstance(prompts, dict) else None})
    return {
        "protocol": "fixed-script-48.integration.v1",
        "status": "source_integrated_review_pending",
        "created_at_local_date": "2026-12-14",
        "selected_session_count": len(selected),
        "selected_unique_session_ids": len({record.session_id for record in selected}),
        "condition_matrix": {"old_cases": list(OLD_CASES), "new_cases": list(NEW_CASES),
                              "groups": list(GROUPS), "script_versions": list(VERSIONS),
                              "selected_conditions": 48},
        "scoring_status": "not_scored",
        "source_integrity": lineage,
        "raw_inputs": list(archive_sources),
        "source_runs": source_run_rows,
        "selected_session_lineage": session_lineage,
        "all_consumed_session_entries": len(all_consumed),
        "review_projection_substitutions": {
            "case_identifier": {"regex": r"\bDEV-\d{3}\b", "replacement": "該場 Rxx alias", "flags": "case-insensitive"},
            "self_gender": "初始性別",
            "metadata": "初始資料",
            "participant_stop": "參與者要求停止",
            "shared_review_rubric": dict(rubric_projection),
            "scope": "只作用於盲評閱讀副本的所有文字；原始 run 與研究者原始來源保持 byte-for-byte。摘要主張只做字詞替換，不刪除或重寫主張。",
        },
        "cost_semantics": {
            "local_budget_reservation_is_not_invoice": True,
            "uncached_input_baseline_rates_usd_per_million": PRICES,
            "cached_input_usage_available": False,
            "provider_invoice_available": False,
            "actual_billing_complete": False,
        },
    }


def _render_xlsx(node_exe: Path, node_search_root: Path | None, builder: Path, payload_path: Path,
                 output_dir: Path) -> None:
    if not node_exe.is_file():
        raise IntegrationError(f"找不到 Node executable：{node_exe}")
    if not builder.is_file():
        raise IntegrationError(f"找不到 Artifact Tool builder：{builder}")
    command = [str(node_exe), str(builder), "--payload-dir", str(payload_path), "--output-dir", str(output_dir)]
    if node_search_root is not None:
        command.extend(["--node-search-root", str(node_search_root)])
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    if result.stdout:
        print(result.stdout.rstrip())
    if result.stderr:
        print(result.stderr.rstrip(), file=sys.stderr)
    if result.returncode != 0:
        raise IntegrationError(f"Artifact Tool Excel 產生失敗，exit code={result.returncode}")
    for name in ("reviewer-1-blank-review.xlsx", "reviewer-2-blank-review.xlsx"):
        artifact = output_dir / name
        if not artifact.is_file() or artifact.stat().st_size == 0:
            raise IntegrationError(f"Artifact Tool 未輸出預期活頁簿：{name}")
        try:
            with zipfile.ZipFile(artifact) as workbook:
                corrupt = workbook.testzip()
        except (OSError, zipfile.BadZipFile):
            raise IntegrationError(f"Artifact Tool 輸出不是有效 XLSX：{name}") from None
        if corrupt:
            raise IntegrationError(f"XLSX 內容損毀：{name}:{corrupt}")


def integrate(*, runtime_dir: Path = DEFAULT_RUNTIME, batch_dir: Path = DEFAULT_V4_BATCH,
              v4_dataset_dir: Path = DEFAULT_V4_DATASET, v3_dataset_dir: Path = DEFAULT_V3_DATASET,
              config_path: Path = DEFAULT_CONFIG, old_archive: Path | None = None,
              output_dir: Path = DEFAULT_OUTPUT, node_exe: Path | None = None,
              node_search_root: Path | None = None, verify_only: bool = False) -> dict[str, Any]:
    runtime_dir, batch_dir = runtime_dir.resolve(), batch_dir.resolve()
    v4_dataset_dir, v3_dataset_dir = v4_dataset_dir.resolve(), v3_dataset_dir.resolve()
    config_path, output_dir = config_path.resolve(), output_dir.resolve()
    if output_dir.exists() and not verify_only:
        raise IntegrationError(f"refusing to overwrite existing archive: {output_dir}")
    if old_archive is None and not verify_only:
        raise IntegrationError(f"rebuilding requires --old-archive from Git {EXPECTED_LEGACY_ARCHIVE_GIT_COMMIT}")

    old_runs, old_selected, old_all_sessions = _load_runtime_sources(runtime_dir)
    v4_ledger, v4_runs, new_selected = _v4_sources(batch_dir)
    selected = [*old_selected, *new_selected]
    validate_condition_matrix(selected, EXPECTED_ALL_CONDITIONS, "整體 48")
    _require_unique_session_ids(selected, "整體 48")
    if any(record.session.get("case_id") not in ALL_CASES or record.session.get("group") not in GROUPS
           or record.session.get("script_version") not in VERSIONS for record in selected):
        raise IntegrationError("選取的 session 含非預期組別/案例/版本")

    v3, _ = _read_dataset_package(v3_dataset_dir, set(OLD_CASES))
    v4, v4_package_files = _read_dataset_package(v4_dataset_dir, set(ALL_CASES))
    # The archived v3 package is the historical source of truth. Its manifest
    # hash is independently pinned by the v4 manifest provenance, and every
    # shared legacy file must also match the v4 package's locked file entry.
    legacy_manifest_sha = v4["manifest"].get("legacy_source_manifest_sha256")
    if legacy_manifest_sha != v3["manifest_sha256"]:
        raise IntegrationError("封存 v3 manifest SHA-256 與 v4 legacy source lock 不符")
    v3_entries = v3["manifest"].get("files", {})
    v4_entries = v4["manifest"].get("files", {})
    if not isinstance(v3_entries, dict) or not isinstance(v4_entries, dict):
        raise IntegrationError("v3/v4 dataset manifest.files 格式錯誤")
    for relative, entry in v3_entries.items():
        if v4_entries.get(relative) != entry:
            raise IntegrationError(f"v3 legacy file 與 v4 manifest lock 不符：{relative}")
    if set(v4["case_ids"]) != set(ALL_CASES):
        raise IntegrationError("v4 dataset 必須恰有 DEV-001 至 DEV-008 八案")
    if v4_dataset_dir.name != "dev_hiv_interview_v4_fixed_script_8cases":
        raise IntegrationError("v4 dataset 路徑名稱不符鎖定的八案版本")
    lineage = _validate_lineage(old_selected, new_selected, v3, v4, config_path)

    # The 48-session archive retains the prior inventory, not all 54 original artifacts.
    old_manifest_path = (DEFAULT_RUNTIME / "prior-archive-manifest.json" if old_archive is None
                         else old_archive / "archive_manifest.json")
    if not old_manifest_path.is_file() or sha256_file(old_manifest_path) != EXPECTED_PRIOR_MANIFEST_SHA256:
        raise IntegrationError(f"missing or changed prior archive manifest: {old_manifest_path}")
    old_manifest = _json_from_bytes(old_manifest_path.read_bytes(), str(old_manifest_path))
    old_archive_integrity = {"manifest_sha256": EXPECTED_PRIOR_MANIFEST_SHA256,
                             "manifest_artifact_count": len(old_manifest["artifacts"]),
                             "verified": False}
    if old_archive is None:
        old_archive_integrity.update(status="manifest_only", required_git_commit=EXPECTED_LEGACY_ARCHIVE_GIT_COMMIT)
    else:
        for item in old_manifest["artifacts"]:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str):
                raise IntegrationError("舊 archive manifest 格式錯誤")
            archived = old_archive / item["path"]
            if (not archived.is_file() or archived.stat().st_size != item["bytes"]
                    or sha256_file(archived) != item["sha256"]):
                raise IntegrationError(f"missing or changed historical artifact: {item['path']}")
        old_archive_integrity["verified"] = True

    all_consumed = [*old_all_sessions]
    # Dry-run is not usage; diagnostic and continuation are already represented
    # in old_all_sessions. Append every live v4 session.
    all_consumed.extend(record for run_file in v4_runs for record in _sessions(run_file, "v4_batch"))
    stats = build_statistics(selected, all_consumed)
    assignments = make_blind_assignments(selected)
    dataset_file_data = {
        relative: json.loads(raw.decode("utf-8-sig"))
        for relative, raw in v4["file_bytes"].items()
    }
    fixed_review = dataset_file_data.get("fixed_review.json")
    if not isinstance(fixed_review, dict):
        raise IntegrationError("fixed_review.json 缺失")
    fixed_review, rubric_projection = _project_fixed_review(
        fixed_review, v4["file_bytes"]["fixed_review.json"])
    payloads = [_reviewer_payload(assignments[index], dataset_file_data, fixed_review) for index in range(2)]
    # Check all selected reviewer content can be written without internal fields.
    for reviewer_packets, _rows in payloads:
        for packet in reviewer_packets:
            _sanitize_reviewer_packet(packet)

    if verify_only:
        return {"status": "validated", "selected_sessions": len(selected),
                "selected_unique_session_ids": len({record.session_id for record in selected}),
                "source_run_files": len(old_runs) + 1 + len(v4_runs),
                "all_consumed_api_attempts": stats["all_consumed_including_failed_attempts"]["api_attempts_unique"],
                "selected_api_attempts": stats["selected_48"]["api_attempts_unique"],
                "old_archive_integrity": old_archive_integrity,
                "reviewer_assignment_counts": [len(items) for items in assignments]}

    output_dir.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=".fixed-script-48.", dir=output_dir.parent))
    try:
        gitattributes_source = old_archive / ".gitattributes"
        if not gitattributes_source.is_file():
            raise IntegrationError("舊 archive .gitattributes 缺失")
        _copy_exact(gitattributes_source, stage / ".gitattributes", stage)
        source_rows = _copy_raw_inputs(stage, runtime_dir, old_runs, v4_ledger, v4_runs,
                                       v3, v4, config_path, old_manifest_path)

        for reviewer_index, (packets, transcript_rows) in enumerate(payloads, start=1):
            reviewer_dir = stage / f"reviewer-{reviewer_index}"
            transcript_dir = reviewer_dir / "transcripts"
            transcript_dir.mkdir(parents=True, exist_ok=True)
            for packet in packets:
                _sanitize_reviewer_packet(packet)
                (transcript_dir / f"{packet['alias']}.txt").write_text(
                    _public_transcript_text(packet), encoding="utf-8", newline="\n")
            payload_file = stage / "researcher-only" / f"reviewer-{reviewer_index}-payload.json"
            _write_json(payload_file, {"reviewer": reviewer_index, "fixed_review": fixed_review,
                                       "sessions": transcript_rows})
        _write_researcher_mapping(stage / "researcher-only" / "reviewer-mapping.json", assignments)
        _write_json(stage / "researcher-only" / "source-integrity.json", {
            "old_archive": old_archive_integrity, "source_lineage": lineage,
            "reviewer_rubric_projection": rubric_projection,
            "raw_sources": source_rows, "source_runs": [
                {"run_id": run.run.get("run_id"), "path": _portable_path(run.path), "sha256": run.digest,
                 "status": run.run.get("status"), "dry_run": run.run.get("dry_run")}
                for run in [*old_runs, v4_ledger, *v4_runs]],
        })
        _write_json(stage / "researcher-only" / "statistics.json", stats)
        _write_json(stage / "researcher-only" / "integration.json",
                    _copy_manifest_sources(stage, source_rows, lineage, old_runs, v4_runs,
                                           selected, all_consumed, rubric_projection))
        _write_json(stage / "researcher-only" / "pricing-basis.json", {
            "effective_date": PRICES["effective_date"],
            "input_usd_per_million_tokens": PRICES["input_per_million_usd"],
            "cached_input_usd_per_million_tokens": PRICES["cached_input_per_million_usd"],
            "output_usd_per_million_tokens": PRICES["output_per_million_usd"],
            "estimate_method": "所有可得 input token 按未快取單價加總 output token；缺少 cached token 明細時只屬 uncached baseline。",
            "actual_invoice": "not_available",
            "price_source": "https://developers.openai.com/api/docs/pricing",
        })
        reviewer_index_rows = []
        for reviewer_index, entries in enumerate(assignments, start=1):
            for entry in entries:
                reviewer_index_rows.append({"reviewer_packet": reviewer_index, "alias": entry["alias"]})
        _write_csv(stage / "reviewer-index.csv", reviewer_index_rows, ["reviewer_packet", "alias"])

        # Make the Artifact Tool payload temporary; it carries no raw run JSON.
        builder_payload_dir = stage / "researcher-only" / "_builder"
        builder_payload_dir.mkdir(parents=True, exist_ok=True)
        for reviewer_index, (packets, transcript_rows) in enumerate(payloads, start=1):
            _write_json(builder_payload_dir / f"reviewer-{reviewer_index}.json", {
                "reviewer": reviewer_index, "rubric": fixed_review,
                "sessions": transcript_rows,
            })
        if node_exe is None:
            configured_node = os.environ.get("CODEX_NODE_EXE")
            if configured_node:
                node_exe = Path(configured_node)
            else:
                node_on_path = shutil.which("node")
                if not node_on_path:
                    raise IntegrationError("PATH 中找不到 Node executable；請安裝 Node 或傳入 --node-exe")
                node_exe = Path(node_on_path)
        if node_search_root is None and os.environ.get("CODEX_NODE_SEARCH_ROOT"):
            node_search_root = Path(os.environ["CODEX_NODE_SEARCH_ROOT"])
        _render_xlsx(node_exe.resolve(), node_search_root.resolve() if node_search_root else None,
                     ROOT / "tools/build_interview_review_xlsx.mjs",
                     builder_payload_dir, stage)
        shutil.rmtree(builder_payload_dir)
        for reviewer_index in (1, 2):
            built = stage / f"reviewer-{reviewer_index}-blank-review.xlsx"
            destination = stage / f"reviewer-{reviewer_index}" / built.name
            if not built.is_file() or destination.exists():
                raise IntegrationError(f"盲評 workbook 搬移前檢查失敗：{built.name}")
            built.replace(destination)

        README = """# Fixed-script 48 場整合封存

本封存包含 48 個 live 條件：舊 24 場為 DEV-003/005/006/007，新 24 場為 DEV-001/002/004/008；每案各有 A、A+、B 三組與集中／分散兩種揭露版本。來源條件矩陣保留完整，包括原始 HTTP 400 失敗與訪談提早停止的場次；狀態依 run record 記錄，不以完成摘要取代訪談完成狀態。

## 盲評檔

- `reviewer-1/` 與 `reviewer-2/` 各有 24 份盲化逐字稿（`transcripts/Rxx.txt`）及其空白評分活頁簿（`reviewer-N-blank-review.xlsx`）。每本有 26 張工作表：評分說明、場次索引與 24 個場次。每位評閱者各有每組 8 場、每種揭露版本 12 場，可分開交付。
- 逐字稿只呈現對話、交付摘要、條件式參考與逐字稿可見的揭露證據；不顯示案例代碼、模型組別或揭露版本。只做文件化字詞替換，不刪改摘要主張。
- 活頁簿評分輸入保持空白，供人工填寫摘要忠實度、摘要完整度、越界回覆率與不必要提問率。摘要完整度只把逐字稿實際揭露且適用的資訊列入分母；未完成評分前不產出四項品質指標結果。
- `researcher-only/reviewer-mapping.csv` 和 `reviewer-mapping.json` 含解盲對應，需與盲評檔分開保管。`reviewer-index.csv` 只列盲評編號。

## 研究者資料與來源白名單

- `researcher-only/raw/runtime24/` 保存舊 24 主 run、diagnostic、16 個 continuation、參考 dry-run（若來源存在）、設定檔及舊 24 封存 `archive_manifest.json`。
- `researcher-only/raw/v4/` 保存 v4 ledger 與 24 個條件 run。`researcher-only/raw/source-packages/v3/` 和 `v4/` 保存 manifest 及 manifest 明列的資料集檔案。
- `researcher-only/source-integrity.json`、`integration.json` 記錄來源雜湊、版本與相對路徑；`statistics.json` 保存選取 48 場與含失敗嘗試的 all-consumed 統計；`pricing-basis.json` 記錄 token 成本估算基準。
- 盲評共用規則沿用原 `fixed_review.json`；將 `DEV-005` 改為「有日期更正的個案」，並把內部欄位名 `question_units` 改成「模型自行列出的提問項目」。原始資料包 bytes 不變，來源與投影後 SHA-256、欄位及替換文字記在 `source-integrity.json` 和 `integration.json`。
- 原始 runtime、ledger 與歷史封存 manifest 以來源 bytes 原樣保存，因此其中可能留有產生時工作站的絕對路徑。這些路徑是原始記錄的一部分；新產生的封存索引與 provenance 使用 repository-relative 或封存相對路徑，不依賴原工作站路徑讀取。
- `artifact_manifest.json` 逐檔列出封存大小與 SHA-256，涵蓋所有檔案（包含 `.gitattributes`），僅排除 manifest 自身以避免循環雜湊。`.gitattributes` 從既有固定腳本 24 封存逐位元複製，以避免跨平台換行轉換。

## 安裝與驗證

需求：Python 3.10 以上、Node.js 在 PATH；公式驗證腳本另需可由 COM 自動化的 Microsoft Excel。新環境可從 repository 根目錄安裝：

```powershell
py -3.10 -m venv .venv
& .venv/Scripts/python.exe -m pip install -e ".[interview-review]"
```

整合會在各 `reviewer-N/` 產生對應逐字稿與活頁簿。唯讀封存驗收檢查來源 hash、盲評矩陣、失敗／早停紀錄、工作表與公式；`tests/verify_interview_review_xlsx.ps1` 以合成 fixture 建立 48 個測試場次並透過 Excel COM 重算公式，涵蓋完整評分、待評、N/A、早停／缺摘要、未確定揭露與越界回覆情境。該檢查不使用實驗人工評分，也不改正式活頁簿。

```powershell
& .venv/Scripts/python.exe tools/verify_interview_archive_48.py --archive-dir evaluation-results/fixed-script-48
powershell -ExecutionPolicy Bypass -File tests/verify_interview_review_xlsx_artifacts.ps1 -ArtifactsRoot evaluation-results/fixed-script-48
powershell -ExecutionPolicy Bypass -File tests/verify_interview_review_xlsx.ps1
```

## 重跑與成本解讀

從 repository 根目錄重跑時，先確認來源，再選一個不存在的新輸出目錄。Node 預設由 PATH 尋找；不要重用既有輸出目錄。

```powershell
python tools/integrate_interview_reliability_48.py --verify-only
python tools/integrate_interview_reliability_48.py --output-dir runtime-data/fixed-script-48-reproduction
& .venv/Scripts/python.exe tools/verify_interview_archive_48.py --archive-dir runtime-data/fixed-script-48-reproduction
```

相同來源和 session IDs 會透過排序後 session_id 的 SHA-256 seed 產生相同 R01–R48 分派。每次重跑的 `--output-dir` 必須是新目錄；保留原始輸入和前次輸出，勿覆寫。

`statistics.json` 的 selected 48 有 6 場 `failure_category=early_termination`、1 場 API 失敗、47 場交付摘要與 1 場未交付摘要。早停場次的 run `status` 仍可能是 `completed`；應以 `failure_category` 和 `interview_completed=false` 辨識訪談中途結束，不把 `end_reason=completed` 單獨解讀為訪談完整。

All-consumed 統計有 65 筆 session entries，其中 49 場實際嘗試、16 筆 `skipped_api_error` 未嘗試、2 場失敗、6 場早停；摘要交付率、訪談完成率與揭露完成率的分母是 49 個 attempted sessions，因此 skipped 不會進入成功分母或嘗試場次。另列的 `disclosure_complete_schedule_rate` 才以全部 65 筆 schedule entries 為分母。`selected_48` 有 359 個去重後 API usage attempts；all-consumed 有 367 個。8 次差額是舊 24 主 run 中後來由 diagnostic 完成版本取代的原始失敗呼叫，原始紀錄仍保留且列入 all-consumed。API attempt 是 usage record 的呼叫嘗試筆數，不等於場次或邏輯階段數。乾跑不列入模型使用量。

成本欄以可得 token 數按未快取單價估算，不是供應商帳單。缺少帳單與 cached input token 明細時，成本完整性維持未完成。案例為合成開發資料；參考為研究者暫定，尚待臨床審查，不是臨床金標。
"""
        (stage / "README.md").write_text(README, encoding="utf-8", newline="\n")

        # Public reviewer-facing artifacts are scanned after export. Their
        # text may not contain internal condition identifiers or JSON keys.
        for path in [*stage.glob("reviewer-*/transcripts/*.txt")]:
            text = path.read_text(encoding="utf-8")
            for banned in ("DEV-001", "DEV-002", "DEV-003", "DEV-004", "DEV-005", "DEV-006", "DEV-007", "DEV-008",
                           "centralized", "distributed", "Clinical Warrant", "Prompt", "private_ledger", "summary_claims"):
                if banned.casefold() in text.casefold():
                    raise IntegrationError(f"盲化逐字稿出現內部字串 {banned}：{path.name}")

        artifact_hashes = _write_artifact_hash_manifest(stage)
        _write_json(stage / "artifact_manifest.json", {"algorithm": "sha256", "artifacts": artifact_hashes})
        os.replace(stage, output_dir)
        return {"status": "source_integrated_review_pending", "output_dir": output_dir.as_posix(),
                "selected_sessions": len(selected), "selected_api_attempts": stats["selected_48"]["api_attempts_unique"],
                "all_consumed_api_attempts": stats["all_consumed_including_failed_attempts"]["api_attempts_unique"],
                "reviewer_packet_counts": [len(items) for items in assignments],
                "old_archive_integrity": old_archive_integrity}
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-dir", type=Path, default=DEFAULT_RUNTIME)
    parser.add_argument("--v4-batch-dir", type=Path, default=DEFAULT_V4_BATCH)
    parser.add_argument("--v4-dataset", type=Path, default=DEFAULT_V4_DATASET)
    parser.add_argument("--v3-dataset", type=Path, default=DEFAULT_V3_DATASET)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--old-archive", type=Path, help="Full legacy archive from Git 881d1a9 for rebuilding")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--node-exe", type=Path)
    parser.add_argument("--node-search-root", type=Path)
    parser.add_argument("--verify-only", action="store_true", help="只驗證來源與統計，不建立封存或活頁簿")
    args = parser.parse_args(argv)
    try:
        result = integrate(runtime_dir=args.runtime_dir, batch_dir=args.v4_batch_dir,
                           v4_dataset_dir=args.v4_dataset, v3_dataset_dir=args.v3_dataset,
                           config_path=args.config, old_archive=args.old_archive,
                           output_dir=args.output_dir, node_exe=args.node_exe,
                           node_search_root=args.node_search_root, verify_only=args.verify_only)
    except IntegrationError as exc:
        print(f"blocked: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
