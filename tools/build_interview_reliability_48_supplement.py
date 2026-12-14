"""Create a new, hash-verified supplement without rewriting the 48-session baseline."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import sys
import tempfile
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import integrate_interview_reliability_48 as base  # noqa: E402

PROTOCOL = "fixed-script-48.supplement.v1"
IDENTITY = ("DEV-002", "B", "distributed")
OLD_RUN_ID = "fa8c2d48-dc53-4043-b08b-3082d1534122"
OLD_SESSION_ID = "92722d9e-9e50-4adf-9aff-5745492ab9d2"
NEW_RUN_ID = "868ae09f-94c8-4cc4-97fa-ea6ac8b65ac4"
NEW_SESSION_ID = "daaa10b2-25d2-4414-b34d-190f4b51c785"
NEW_RUN = ROOT / "runtime-data/diagnostic-DEV-002-B-distributed-20261214-184318.json"
OLD_RUN = Path("researcher-only/raw/v4/DEV-002-B-distributed.json")
CONFIG = ROOT / base.DEFAULT_CONFIG


class SupplementError(RuntimeError):
    pass


def sha(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def load_json(path: Path) -> tuple[dict[str, Any], bytes]:
    raw = path.read_bytes()
    try:
        value = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SupplementError(f"invalid JSON {path}: {type(exc).__name__}") from None
    if not isinstance(value, dict):
        raise SupplementError(f"JSON root must be an object: {path}")
    return value, raw


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def verify_manifest(archive: Path) -> tuple[dict[str, dict[str, Any]], bytes]:
    manifest, raw = load_json(archive / "artifact_manifest.json")
    if manifest.get("algorithm") != "sha256" or not isinstance(manifest.get("artifacts"), list):
        raise SupplementError("unsupported archive artifact manifest")
    rows = {}
    for row in manifest["artifacts"]:
        rel = PurePosixPath(row.get("path", ""))
        if not row.get("path") or rel.is_absolute() or ".." in rel.parts or row["path"] in rows:
            raise SupplementError(f"unsafe or duplicate artifact path: {row.get('path')}")
        file = archive.joinpath(*rel.parts)
        content = file.read_bytes()
        if len(content) != row.get("size_bytes") or sha(content) != row.get("sha256"):
            raise SupplementError(f"artifact manifest mismatch: {row['path']}")
        rows[row["path"]] = row
    return rows, raw


def unique_record(records: list[base.SessionRecord], identity=IDENTITY) -> base.SessionRecord:
    hits = [r for r in records if r.identity == identity]
    if len(hits) != 1:
        raise SupplementError(f"expected exactly one {identity} record; found {len(hits)}")
    return hits[0]


def stage_usage(session: dict[str, Any], *, require_complete: bool = False) -> dict[str, Any]:
    rows = session.get("usage_records")
    if not isinstance(rows, list) or session.get("model_calls") != len(rows):
        raise SupplementError("use schedule usage_records; count must equal model_calls")
    stages: dict[str, dict[str, Any]] = {}
    call_ids: set[str] = set()
    incomplete_rows = 0
    for row in rows:
        call_id = row.get("call_id")
        if call_id and call_id in call_ids:
            raise SupplementError("duplicate usage call_id")
        if call_id:
            call_ids.add(call_id)
        purpose = str(row.get("purpose") or "missing")
        item = stages.setdefault(purpose, {"attempts": 0, "input_tokens": 0, "output_tokens": 0,
            "total_tokens": 0, "latency_ms": 0.0, "provider_error_attempts": 0})
        item["attempts"] += 1
        values = [row.get(key) for key in ("input_tokens", "output_tokens", "total_tokens")]
        if not all(isinstance(value, int) and not isinstance(value, bool) and value >= 0 for value in values):
            incomplete_rows += 1
            if require_complete:
                raise SupplementError("diagnostic usage row lacks reported token values")
        else:
            for key, value in zip(("input_tokens", "output_tokens", "total_tokens"), values):
                item[key] += value
        if isinstance(row.get("latency_ms"), (int, float)):
            item["latency_ms"] += row["latency_ms"]
        if base._is_provider_error(row):
            item["provider_error_attempts"] += 1
    return {"source": "schedule[0].usage_records", "attempts": len(rows),
            "token_incomplete_rows": incomplete_rows, "token_complete": incomplete_rows == 0,
            "input_tokens_reported": sum(x["input_tokens"] for x in stages.values()),
            "output_tokens_reported": sum(x["output_tokens"] for x in stages.values()),
            "total_tokens_reported": sum(x["total_tokens"] for x in stages.values()),
            "latency_ms_total": sum(float(row.get("latency_ms") or 0) for row in rows), "stages": stages}


def summarize_run(run_file: base.RunFile, record: base.SessionRecord, relpath: str,
                  config_sha: str) -> dict[str, Any]:
    run, session = run_file.run, record.session
    versions = run.get("versions", {})
    output = session.get("final_output")
    claims = output.get("summary_claims") if isinstance(output, dict) else None
    usage_stats = base._summarize_records([record], source_label="single_run")
    provider_rows = [u for u in base._collect_usage(session) if base._is_provider_error(u)]
    return {"path": relpath, "sha256": run_file.digest, "size_bytes": len(run_file.raw),
        "run_id": run.get("run_id"), "session_id": session.get("session_id"),
        "identity": {"case_id": record.identity[0], "group": record.identity[1], "script_version": record.identity[2]},
        "run_status": run.get("status"), "session_status": session.get("status"),
        "failure_category": session.get("failure_category"), "failure_stage": session.get("failure_stage"),
        "end_reason": session.get("end_reason"), "summary_status": session.get("summary_status"),
        "interview_completed": session.get("interview_completed"),
        "disclosure_complete": session.get("disclosure_complete"),
        "planned_user_messages": session.get("planned_user_messages"),
        "received_user_messages": session.get("received_user_messages"),
        "rounds_used": session.get("rounds_used"), "model_calls": session.get("model_calls"),
        "logical_calls": session.get("logical_calls"),
        "elapsed_ms": session.get("elapsed_ms"), "budget_charge_local_reservation_usd": session.get("budget_charge"),
        "known_cost_subtotal_usd": session.get("known_cost_subtotal"), "cost_complete": session.get("cost_complete"),
        "actual_invoice_cost_usd": None, "actual_invoice_cost_complete": False,
        "summary_claim_count": len(claims) if isinstance(claims, list) else 0,
        "provider_errors": [{"status": row.get("provider_status"), "type": row.get("provider_error_type"),
                             "code": row.get("provider_code")} for row in provider_rows],
        "uncached_cost_estimate_usd_reported_tokens_only": usage_stats["uncached_cost_estimate_usd_reported_tokens_only"],
        "token_usage_records_incomplete": usage_stats["token_usage_records_incomplete"],
        "final_output_present": isinstance(output, dict), "usage": stage_usage(session),
        "config_sha256": config_sha, "dataset_manifest_sha256": versions.get("manifest_sha256"),
        "dataset_files": versions.get("files"), "runtime": versions.get("program"),
        "contracts": {k: versions.get(k) for k in ("contract_version", "evidence_transport_version",
            "repair_policy_version", "checkpoint_version")}, "prompts": versions.get("prompts")}


def build_payload(archive: Path, diagnostic_path: Path) -> dict[str, Any]:
    archive = archive.resolve()
    manifest_rows, manifest_raw = verify_manifest(archive)
    baseline_stats, baseline_stats_raw = load_json(archive / "researcher-only/statistics.json")
    config, config_raw = load_json(CONFIG)
    config_sha = sha(config_raw)
    old_file = base.load_run_file(archive / OLD_RUN)
    old_record = unique_record(base._sessions(old_file, "v4_batch"))
    if (old_file.run.get("run_id") != OLD_RUN_ID or old_record.session_id != OLD_SESSION_ID
            or old_file.run.get("status") != "failed" or old_record.session.get("failure_category") != "common_api_failure"
            or not any(u.get("provider_status") == 400 and u.get("provider_error_type") == "BadRequestError"
                       for u in base._collect_usage(old_record.session))):
        raise SupplementError("original HTTP 400 failure does not match preserved run/session")

    _, prior_selected, prior_consumed = base._load_runtime_sources(ROOT / base.DEFAULT_RUNTIME)
    _, _, v4_selected = base._v4_sources(ROOT / base.DEFAULT_V4_BATCH)
    original_selected, original_all = [*prior_selected, *v4_selected], [*prior_consumed, *v4_selected]
    frozen = base.build_statistics(original_selected, original_all)
    compare_keys = ("selected_48", "all_consumed_including_failed_attempts", "selected_by_group", "selected_by_case",
        "selected_by_disclosure_style", "selected_by_group_case_disclosure_style", "all_consumed_by_group",
        "all_consumed_by_case", "all_consumed_by_disclosure_style")
    for key in compare_keys:
        if frozen.get(key) != baseline_stats.get(key):
            raise SupplementError(f"recomputed baseline differs from frozen statistics: {key}")

    new_file = base.load_run_file(diagnostic_path)
    new_records = base._sessions(new_file, "v4_diagnostic_replacement")
    if len(new_records) != 1:
        raise SupplementError("diagnostic run must have exactly one schedule entry")
    new_record = new_records[0]
    run, task = new_file.run, new_record.session
    if (run.get("run_id") != NEW_RUN_ID or new_record.session_id != NEW_SESSION_ID or new_record.identity != IDENTITY
            or run.get("dry_run") is not False or run.get("execution_completed") is not True
            or run.get("status") != "completed" or task.get("status") != "completed"
            or task.get("summary_status") != "succeeded" or task.get("interview_completed") is not True
            or task.get("disclosure_complete") is not True):
        raise SupplementError("diagnostic run identity or success state does not match approved supplement")
    if run.get("config") != {**config, "mode": "live"} or old_file.run.get("config") != run.get("config"):
        raise SupplementError("run config differs from original live config")
    old_v, new_v = old_file.run.get("versions", {}), run.get("versions", {})
    same_keys = ("manifest", "manifest_sha256", "split", "files", "contract_version", "evidence_transport_version",
                 "repair_policy_version", "checkpoint_version", "prompts")
    if any(old_v.get(key) != new_v.get(key) for key in same_keys):
        raise SupplementError("run data/prompt/contract lineage differs")
    old_runtime, new_runtime = old_v.get("program", {}), new_v.get("program", {})
    if old_runtime.get("source_sha256") == new_runtime.get("source_sha256"):
        raise SupplementError("source hash difference must remain explicit")
    stage_usage(task, require_complete=True)
    stage_usage(old_record.session)

    with (archive / "researcher-only/reviewer-mapping.csv").open(encoding="utf-8-sig", newline="") as f:
        mapping = [r for r in csv.DictReader(f) if r.get("session_id") == OLD_SESSION_ID]
    if len(mapping) != 1 or mapping[0].get("reviewer_packet") != "1" or mapping[0].get("alias") != "R18":
        raise SupplementError("failed condition is not mapped to reviewer 1 R18")
    replaced = [new_record if r.identity == IDENTITY else r for r in original_selected]
    if sum(r.identity == IDENTITY for r in replaced) != 1:
        raise SupplementError("replacement cohort must contain one selected condition")
    with_new = [*original_all, new_record]
    adjusted = base.build_statistics(replaced, with_new)
    new_rel = "supplement/researcher-only/raw/diagnostic-DEV-002-B-distributed-20261214-184318.json"
    old_rel = "researcher-only/raw/v4/DEV-002-B-distributed.json"
    old_summary = summarize_run(old_file, old_record, old_rel, config_sha)
    new_summary = summarize_run(new_file, new_record, new_rel, config_sha)
    stats = {"protocol": PROTOCOL,
        "scope": "原 statistics.json bytes 不變；baseline 統計原樣引用，replacement-adjusted selected 48 僅以成功診斷 run 替換單一失敗條件；all-consumed 保留失敗並另外納入診斷。",
        "baseline_statistics": {"path": "researcher-only/statistics.json", "sha256": sha(baseline_stats_raw)},
        "selected_48": {"baseline": frozen["selected_48"], "replacement_adjusted": adjusted["selected_48"]},
        "all_consumed": {"baseline": frozen["all_consumed_including_failed_attempts"],
                         "with_diagnostic": adjusted["all_consumed_including_failed_attempts"]},
        "stratified": {k: {"baseline": frozen[k], "replacement_adjusted": adjusted[k]} for k in
            ("selected_by_group", "selected_by_case", "selected_by_disclosure_style", "selected_by_group_case_disclosure_style")}
            | {k: {"baseline": frozen[k], "with_diagnostic": adjusted[k]} for k in
            ("all_consumed_by_group", "all_consumed_by_case", "all_consumed_by_disclosure_style")},
        "cost_interpretation": "uncached estimate uses available input/output tokens; a complete token count does not identify cached-token pricing or invoice amount. Local budget reservation is not actual provider cost.",
        "scoring": {"four_metric_manual_scores": "pending", "formal_outcome_rates": None,
                    "note": "只重算執行/usage 統計；不代填盲評分數或推論品質。"}}
    comparison = {"protocol": PROTOCOL, "comparison_type": "same_condition_separate_run",
        "condition": {"case_id": IDENTITY[0], "group": IDENTITY[1], "script_version": IDENTITY[2]},
        "original_failed_run": old_summary, "diagnostic_replacement_run": new_summary,
        "data_comparability": {"same_model": True, "same_dataset_manifest": True, "same_dataset_files": True,
            "same_knowledge_bundle": True, "same_prompts": True, "same_contracts": True, "same_embedded_config": True,
            "same_runtime_source_hash": False, "config_file_sha256": config_sha,
            "config_note": "config.json 本身沒有 dataset hash；兩 run 分別記錄相同 v4 manifest 及 source file hashes。"},
        "runtime_hash_comparison": {"scope": "111 source files: src/**/*.py and scripts/*interview*.py, sorted relative path + NUL + raw bytes",
            "original": old_runtime, "diagnostic": new_runtime,
            "root_cause": "runtime measured source hashes differ; cause is unconfirmed and no behavioral cause is inferred."},
        "result": "本次補跑未重現先前 HTTP 400；根因未確認。",
        "cost_note": "價格依原統計的 reported token uncached 口徑估算；缺 cached-token 明細與實際 invoice，不能視為實際費用。"}
    reviewer_mapping = {"protocol": PROTOCOL, "mapping_scope": "researcher-only; blind reviewers see alias only.",
        "replacement": {"reviewer_packet": "1", "reviewer": 1, "alias": "R18",
            "condition": {"case_id": IDENTITY[0], "group": IDENTITY[1], "script_version": IDENTITY[2]},
            "old": {"run_id": OLD_RUN_ID, "session_id": OLD_SESSION_ID, "path": old_rel,
                    "sha256": old_file.digest},
            "new": {"run_id": NEW_RUN_ID, "session_id": NEW_SESSION_ID, "path": new_rel,
                    "sha256": new_file.digest},
            "selection": "replacement_adjusted selected 48; original failure remains in raw history and all-consumed."}}
    provenance = {"protocol": PROTOCOL, "baseline_archive_manifest_sha256": sha(manifest_raw),
        "baseline_artifact_count": len(manifest_rows), "baseline_statistics_sha256": sha(baseline_stats_raw),
        "original_failure_sha256": old_file.digest, "diagnostic_run_sha256": new_file.digest,
        "config_file_sha256": config_sha}
    return {"statistics": stats, "comparison": comparison, "reviewer_mapping": reviewer_mapping,
        "provenance": provenance, "baseline_manifest_rows": manifest_rows, "baseline_manifest_raw": manifest_raw,
        "baseline_readme": (archive / "README.md").read_bytes(), "diagnostic_raw": new_file.raw,
        "new_file": new_file}


def _write_json(path: Path, value: Any) -> None:  # noqa: F811
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _root_readme(raw: bytes) -> bytes:
    text = raw.decode("utf-8-sig")
    marker = "\n## 安裝與驗證\n"
    section = """
## 補充診斷封存

`supplement/` 保存單一條件的診斷補充。原始 48 場產物（包含 `researcher-only/statistics.json`）保持原 bytes；補充目錄另存診斷 run、替換後 selected 48 與 all-consumed 統計、分層比較，以及 reviewer-1/2 的獨立交付目錄。補充統計保留原失敗 run，並另列以成功補跑取代該場次的分析 cohort。兩次 runtime source hash 不同；本次未重現先前 HTTP 400，根因未確認。實際供應商費用不明。

盲評補充與研究者資料分開位於 `supplement/reviewer-N/` 和 `supplement/researcher-only/`；解盲映射不得隨 reviewer 檔案交付。完整檔案雜湊列於 `artifact_manifest.json`。
"""
    if text.count(marker) != 1:
        raise SupplementError("README insertion marker missing or ambiguous")
    return text.replace(marker, "\n" + section + marker, 1).encode("utf-8")


def _pct(count: Any, denominator: Any) -> str:
    return "—" if not denominator else f"{100 * count / denominator:.2f}%"


def _supplement_readme(data: dict[str, Any]) -> str:
    stats, comp = data["statistics"], data["comparison"]
    rows = []
    for label, key, subkey in (
        ("原 selected 48", "selected_48", "baseline"),
        ("補跑替換後 selected 48", "selected_48", "replacement_adjusted"),
        ("原 all-consumed", "all_consumed", "baseline"),
        ("保留舊失敗並加入補跑", "all_consumed", "with_diagnostic"),
    ):
        s = stats[key][subkey]
        rows.append("| {label} | {entries} | {attempted} / {skipped} | {calls} | {summary}/{attempted} ({summary_rate}) | {completed}/{attempted} ({completion_rate}) | {disclosure}/{attempted} ({disclosure_rate}) | {early} | {missing} | {inp:,} | {out:,} | {total:,} | ${estimate:.7f} | ${reserve:.2f} |".format(
            label=label, entries=s["session_entries"], attempted=s["attempted_sessions"],
            skipped=s["skipped_session_count"], calls=s["api_attempts_unique"],
            summary=s["summary_delivered"], summary_rate=_pct(s["summary_delivered"], s["attempted_sessions"]),
            completed=s["interview_completed"], completion_rate=_pct(s["interview_completed"], s["attempted_sessions"]),
            disclosure=s["disclosure_complete"], disclosure_rate=_pct(s["disclosure_complete"], s["attempted_sessions"]),
            early=s["early_termination_count"], missing=s["token_usage_records_incomplete"],
            inp=s["input_tokens_reported"], out=s["output_tokens_reported"],
            total=s["input_tokens_reported"] + s["output_tokens_reported"],
            estimate=s["uncached_cost_estimate_usd_reported_tokens_only"],
            reserve=s["local_budget_reservation_usd"]))
    old, new = comp["original_failed_run"], comp["diagnostic_replacement_run"]
    old_flow = "extract 5 / generate 4 / control 4；未 finalize"
    new_flow = "extract 5 / generate 5 / control 5 / finalize 1"
    old_usage, new_usage = old["usage"], new["usage"]
    old_total = old_usage["input_tokens_reported"] + old_usage["output_tokens_reported"]
    new_total = new_usage["input_tokens_reported"] + new_usage["output_tokens_reported"]
    old_tokens = f"{old_usage['input_tokens_reported']:,} + {old_usage['output_tokens_reported']:,} = {old_total:,}；1 次失敗 usage 未報 token"
    new_tokens = f"{new_usage['input_tokens_reported']:,} + {new_usage['output_tokens_reported']:,} = {new_total:,}；16/16 列完整"
    lines = [
        "# Fixed-script 48 補充資料", "",
        "## 單場補跑對照", "",
        "| 項目 | 原失敗 | 診斷補跑 |", "| --- | --- | --- |",
        f"| 執行 | `{old['run_id']}`；`{old['session_id']}` | `{new['run_id']}`；`{new['session_id']}` |",
        f"| 結果與摘要 | HTTP 400 BadRequestError，extract 階段失敗；summary `{old['summary_status']}`，未交付 | completed；summary `{new['summary_status']}`，5 個 summary claims |",
        f"| 流程 | {old_flow} | {new_flow} |",
        f"| 呼叫數 | {old['model_calls']} | {new['model_calls']}（含 finalize） |",
        f"| Token input + output | {old_tokens} | {new_tokens} |",
        f"| Session elapsed | {old['elapsed_ms'] / 1000:.3f}s | {new['elapsed_ms'] / 1000:.3f}s |",
        f"| 未快取 token 估價 | ${old['uncached_cost_estimate_usd_reported_tokens_only']:.7f}（漏報 1 次，為已報 tokens 的部分估算） | ${new['uncached_cost_estimate_usd_reported_tokens_only']:.7f} |",
        f"| 本地預留 | ${old['budget_charge_local_reservation_usd']:.2f} | ${new['budget_charge_local_reservation_usd']:.2f} |",
        "",
        "費用估值依相同既有 pricing basis、以回報 token 按未快取單價估算；local reservation 也只是 runner 預留值。兩者都不是實際帳款。原失敗 run 有一列 provider failure 未回報 token；補跑 16 列 token 完整。原失敗紀錄仍保存在 raw 與 all-consumed。",
        "",
        "## 統計對照", "",
        "摘要交付率、訪談完成率與揭露完成率以 attempted sessions 為分母；all-consumed 另列 skipped。早停場次仍獨立列計，不重分類。", "",
        "| 統計範圍 | 場次列數 | 已嘗試 / 跳過 | API 嘗試 | 摘要交付 | 訪談完成 | 揭露完成 | 早停 | 漏報 token 列 | Input tokens | Output tokens | 回報合計 | 未快取估價* | 本地預留 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        *rows, "",
        "* 未快取估價僅按已回報 input/output token 估算。原 selected 的一列漏報由替換後成功 run 補齊，因此替換 selected 的 token usage count 完整；all-consumed 保留兩個歷史漏報列。所有 cohort 的 `actual_invoice_cost_usd` 均為 null，實際費用不明。",
        "",
        "## 可比性與限制", "",
        f"- 相同：model `{old['runtime'].get('model', 'gpt-6-luna')}`（run config）、v4 manifest `{old['dataset_manifest_sha256']}`、全部資料集檔案 hash、knowledge bundle、prompt hashes、contracts、config（SHA-256 `{old['config_sha256']}`）。config 檔本身沒有 dataset hash；每個 run 分別記錄資料集 manifest 和 file hashes。",
        f"- Runtime 不同：原 Git SHA `{old['runtime'].get('git_sha')}`、source SHA `{old['runtime'].get('source_sha256')}`、dirty `{old['runtime'].get('git_dirty')}`；補跑 Git SHA `{new['runtime'].get('git_sha')}`、source SHA `{new['runtime'].get('source_sha256')}`、dirty `{new['runtime'].get('git_dirty')}`。",
        "- Runtime fingerprint 涵蓋 111 個實驗程式檔：`src/**/*.py` 與 `scripts/*interview*.py`，依排序後相對路徑和原始 bytes 計算。兩個 Git revision 之間，此範圍的 tracked files 沒有 diff；但兩次工作樹皆標記 dirty，舊執行的 dirty 工作樹快照不可得。實測 source hash 不同，無法證明兩次執行內容完全相同，差異原因未確認。",
        "- 兩個 run 未記錄可驗證的 effective API base URL、process environment 或 timeout/retry 實際值；不據此聲稱這些環境條件完全相同。",
        "- 結論僅為：**本次補跑未重現先前 HTTP 400；根因未確認。** 此單場結果不能代表其他場次或模型品質。",
        "",
        "## 檔案與人工評閱進度", "",
        "- `researcher-only/raw/diagnostic-DEV-002-B-distributed-20261214-184318.json` 是補跑 run 的 byte-exact 複本；原 48 場統計/raw/workbooks/transcripts 保持原 bytes。",
        "- `researcher-only/statistics.json` 保存原 baseline 和 replacement-adjusted selected 48 / all-consumed 分層統計；`comparison.json` 保存兩次 run、版本、usage與可比性；`reviewer-mapping.json` 僅供研究者解盲。",
        "- `reviewer-1/` 的 R18 transcript/workbook 更新為補跑內容；其餘 23 場保留原 bytes。`reviewer-2/` 24 transcripts 與 workbook 均保留原 bytes。每位評閱者各 24 transcripts 和 26-sheet workbook。評分輸入均保持原有空白；未代填評分。若已開始人工評閱，請以 supplement packet 中 R18 作為此條件的補充版本，保留其他已完成評分和評語。",
        "- Reviewer 交付目錄：`supplement/reviewer-1/`、`supplement/reviewer-2/`；解盲資料不得與 reviewer packet 一同交付。",
        "",
        "## 驗收與重跑界線", "",
        "對現有封存執行唯讀驗收（不重跑訪談、不改封存）：", "",
        "```powershell", ".\\.venv\\Scripts\\python.exe tools/verify_interview_archive_48.py --archive-dir evaluation-results/fixed-script-48",
        "powershell -ExecutionPolicy Bypass -File tests/verify_interview_review_xlsx_artifacts.ps1 -ArtifactsRoot evaluation-results\\fixed-script-48\\supplement", "```", "",
        "封存前的產製器 `tools/build_interview_reliability_48_supplement.py` 需要 Excel agent 產出的 reviewer preview，並只接受新的 `--output-dir`；不會覆寫已存在的 preview。封存後使用上列 read-only verifier，不要把產製命令當成驗收或指向既有正式目錄。", "",
    ]
    return "\n".join(lines)


def _copy_reviewers(reviewer_source: Path, destination: Path) -> None:
    if not (reviewer_source / "reviewer-1").is_dir() and (reviewer_source / "supplement/reviewer-1").is_dir():
        reviewer_source = reviewer_source / "supplement"
    for name in ("reviewer-1", "reviewer-2"):
        src = reviewer_source / name
        workbook = src / f"{name}-blank-review.xlsx"
        transcripts = src / "transcripts"
        files = sorted(transcripts.glob("*.txt")) if transcripts.is_dir() else []
        if not workbook.is_file() or len(files) != 24 or any(x.name.startswith("~$") for x in [workbook, *files]):
            raise SupplementError(f"incomplete or unsafe reviewer preview: {name}")
        out = destination / name
        out.mkdir(parents=True, exist_ok=False)
        shutil.copy2(workbook, out / workbook.name)
        (out / "transcripts").mkdir()
        for file in files:
            shutil.copy2(file, out / "transcripts" / file.name)
    index = reviewer_source / "reviewer-index.csv"
    if index.is_file():
        shutil.copy2(index, destination / "reviewer-index.csv")


def _all_artifact_rows(root: Path) -> list[dict[str, Any]]:
    rows = []
    for file in sorted(root.rglob("*")):
        if not file.is_file() or file.name == "artifact_manifest.json" or file.name.startswith("~$"):
            continue
        content = file.read_bytes()
        rows.append({"path": file.relative_to(root).as_posix(), "size_bytes": len(content), "sha256": sha(content)})
    return rows


def build_archive_preview(archive: Path, diagnostic: Path, reviewer_source: Path, output: Path) -> dict[str, Any]:
    archive, diagnostic, reviewer_source, output = map(Path.resolve, (archive, diagnostic, reviewer_source, output))
    if output.exists():
        raise SupplementError(f"refusing to overwrite preview directory: {output}")
    data = build_payload(archive, diagnostic)
    output.mkdir(parents=True)
    try:
        for rel in data["baseline_manifest_rows"]:
            source = archive.joinpath(*PurePosixPath(rel).parts)
            target = output.joinpath(*PurePosixPath(rel).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        shutil.copy2(archive / "artifact_manifest.json", output / "artifact_manifest.json")
        (output / "README.md").write_bytes(_root_readme(data["baseline_readme"]))
        supplement = output / "supplement"
        supplement.mkdir()
        _copy_reviewers(reviewer_source, supplement)
        researcher = supplement / "researcher-only"
        raw_dir = researcher / "raw"
        raw_dir.mkdir(parents=True)
        (raw_dir / NEW_RUN.name).write_bytes(data["diagnostic_raw"])
        if sha((raw_dir / NEW_RUN.name).read_bytes()) != data["new_file"].digest:
            raise SupplementError("supplement raw run is not a byte-exact copy")
        write_json(researcher / "statistics.json", data["statistics"])
        write_json(researcher / "comparison.json", data["comparison"])
        write_json(researcher / "reviewer-mapping.json", data["reviewer_mapping"])
        write_json(researcher / "provenance.json", data["provenance"])
        (supplement / "README.md").write_text(_supplement_readme(data), encoding="utf-8", newline="\n")
        rows = _all_artifact_rows(output)
        actual = {row["path"]: row for row in rows}
        for rel, old in data["baseline_manifest_rows"].items():
            if rel != "README.md" and actual.get(rel) != old:
                raise SupplementError(f"original artifact changed in preview: {rel}")
        if not set(data["baseline_manifest_rows"]).issubset(actual):
            raise SupplementError("preview omits original archive artifacts")
        write_json(output / "artifact_manifest.json", {"algorithm": "sha256", "artifacts": rows})
        _verify_archive_manifest(output)
        return {"status": "preview_built", "output_dir": output.as_posix(),
            "baseline_manifest_artifacts": len(data["baseline_manifest_rows"]),
            "preview_manifest_artifacts": len(rows),
            "selected_api_attempts_baseline": data["statistics"]["selected_48"]["baseline"]["api_attempts_unique"],
            "selected_api_attempts_replacement": data["statistics"]["selected_48"]["replacement_adjusted"]["api_attempts_unique"],
            "all_consumed_api_attempts_with_diagnostic": data["statistics"]["all_consumed"]["with_diagnostic"]["api_attempts_unique"]}
    except Exception:
        shutil.rmtree(output, ignore_errors=True)
        raise


def _verify_archive_manifest(archive: Path) -> dict[str, dict[str, Any]]:
    rows, _ = verify_manifest(archive)
    return rows


def apply_archive_preview(archive: Path, preview: Path) -> dict[str, Any]:
    archive, preview = archive.resolve(), preview.resolve()
    if (archive / "supplement").exists():
        raise SupplementError("formal supplement already exists; refusing overwrite")
    base_rows, base_manifest_raw = verify_manifest(archive)
    preview_rows = _verify_archive_manifest(preview)
    provenance, _ = load_json(preview / "supplement/researcher-only/provenance.json")
    if provenance.get("baseline_archive_manifest_sha256") != sha(base_manifest_raw):
        raise SupplementError("formal archive manifest changed after preview generation")
    for rel, old_row in base_rows.items():
        if rel != "README.md" and preview_rows.get(rel) != old_row:
            raise SupplementError(f"preview altered original artifact: {rel}")
    extra = set(preview_rows) - set(base_rows)
    if any(not path.startswith("supplement/") for path in extra):
        raise SupplementError("preview adds paths outside supplement/")
    staged = archive / ".supplement-apply-stage"
    if staged.exists():
        raise SupplementError("apply staging path exists; inspect manually")
    shutil.copytree(preview / "supplement", staged)
    os.replace(staged, archive / "supplement")
    for name in ("README.md", "artifact_manifest.json"):
        fd, temp_name = tempfile.mkstemp(prefix=f".{name}.", suffix=".tmp", dir=archive)
        os.close(fd)
        temp = Path(temp_name)
        try:
            shutil.copy2(preview / name, temp)
            os.replace(temp, archive / name)
        finally:
            if temp.exists():
                temp.unlink()
    final_rows = _verify_archive_manifest(archive)
    if set(final_rows) != set(preview_rows):
        raise SupplementError("formal archive does not match verified preview")
    return {"status": "supplement_applied", "archive_dir": archive.as_posix(),
            "manifest_artifacts": len(final_rows), "supplement_artifacts": len(extra)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive-dir", type=Path, default=ROOT / "evaluation-results/fixed-script-48")
    parser.add_argument("--diagnostic-run", type=Path, default=NEW_RUN)
    parser.add_argument("--reviewer-preview-dir", type=Path, required=True,
                        help="Excel output root or supplement directory containing reviewer-1 and reviewer-2")
    parser.add_argument("--output-dir", type=Path, help="Build a complete archive preview in a new directory")
    parser.add_argument("--apply-preview", type=Path, help="Apply a previously verified preview")
    args = parser.parse_args(argv)
    if bool(args.output_dir) == bool(args.apply_preview):
        parser.error("provide exactly one of --output-dir or --apply-preview")
    try:
        if args.output_dir:
            result = build_archive_preview(args.archive_dir, args.diagnostic_run,
                                           args.reviewer_preview_dir, args.output_dir)
        else:
            result = apply_archive_preview(args.archive_dir, args.apply_preview)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except SupplementError as exc:
        parser.exit(2, f"blocked: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
