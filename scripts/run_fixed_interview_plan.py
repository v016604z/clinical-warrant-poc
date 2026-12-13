"""Lock, preflight and execute the separate 24-session fixed-script experiment."""
from __future__ import annotations

import argparse
from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from scripts import run_interview_plan as prior
from scripts.run_interview_experiment import runtime_versions

DATASET = ROOT / "evaluation/interview/development/dev_hiv_interview_v3_fixed_script_20261213"
PLAN = ROOT / "evaluation/interview/plans/fixed-script-24-plan.json"
HISTORY = ROOT / "runtime-data/interview-plan/3d10233ec98d4bac/live"
HISTORY_SHA = "9247187b08c1a48e7320171a5158c6cad2b46f40791950a1e4279a2b550ce88e"
RUNTIME = ROOT / "runtime-data/interview-fixed-script-24"
CASES = {"DEV-003", "DEV-005", "DEV-006", "DEV-007"}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def history_budget():
    ledger_path = HISTORY / "ledger.json"
    if digest(ledger_path) != HISTORY_SHA:
        raise ValueError("historical ledger changed; reconcile before paid execution")
    ledger = read(ledger_path)
    plan = read(prior.PLAN_PATH)
    if ledger["plan_sha256"] != digest(prior.PLAN_PATH):
        raise ValueError("historical plan identity mismatch")
    for entry in ledger["attempts"]:
        artifact = HISTORY / entry["run_path"]
        if entry["status"] == "running" or digest(artifact) != entry["artifact_sha256"]:
            raise ValueError("historical attempt missing, modified or unresolved")
        run = read(artifact)
        if (run["calls_reserved"] != entry["calls_reserved"] or
                abs(run["budget_charge"] - entry["budget_charge"]) > 1e-9):
            raise ValueError("historical attempt accounting mismatch")
    config = prior._effective_config(plan, ledger, "formal")
    return config, {"ledger_path": ledger_path.relative_to(ROOT).as_posix(), "ledger_sha256": HISTORY_SHA,
                    "plan_sha256": ledger["plan_sha256"], "attempts": ledger["attempts"],
                    "aggregate_calls_reserved": prior._totals(ledger)[0],
                    "aggregate_budget_charge": prior._totals(ledger)[1]}


def source_lock():
    return {"runtime_source_sha256": runtime_versions()["program"]["source_sha256"],
            "builder_sha256": digest(ROOT / "tools/build_fixed_interview_package.py")}


def preflight(*, freeze=False):
    from clinical_warrant.modules.interview_evaluation.dataset import load_dataset
    from clinical_warrant.modules.interview_evaluation.runner import _validate_live_knowledge_bundle
    dataset = load_dataset(DATASET)
    original = load_dataset(ROOT / dataset["manifest"]["source_dataset"])
    if original["manifest_sha256"] != dataset["manifest"]["source_manifest_sha256"]:
        raise ValueError("v2 source package changed")
    if {c["case_id"] for c in dataset["cases"]} != CASES:
        raise ValueError("fixed plan must contain exactly the four authorized cases")
    refs = {c["case_id"]: c for c in original["cases"]}
    for case in dataset["cases"]:
        source = refs[case["case_id"]]
        if any(case[key] != source[key] for key in ("profile", "reference_spec", "initial_metadata")):
            raise ValueError("profile/reference/metadata changed")
        if case["script"]["facts"] != source["script"]["facts"]:
            raise ValueError("case facts changed")
        for name, variant in case["script"]["versions"].items():
            if {k: v for k, v in variant.items() if k != "fixed_messages"} != source["script"]["versions"][name]:
                raise ValueError("original v2 script changed")
    if dataset["knowledge_bundle"] != original["knowledge_bundle"] or dataset["task_policy"] != original["task_policy"]:
        raise ValueError("shared knowledge/policy changed")
    _validate_live_knowledge_bundle(dataset["knowledge_bundle"].get("public", dataset["knowledge_bundle"]))
    config, history = history_budget()
    steps = [len(v["fixed_messages"]) for c in dataset["cases"] for v in c["script"]["versions"].values()]
    # A/A+ use one request/turn, B extract/generate/control uses three; one finalize/session.
    planned_calls = sum(steps) * 5 + 24
    reserve_estimate = planned_calls * config["max_attempt_cost"]
    if (max(steps) > config["max_rounds"] or max(steps) * 3 + 1 > config["max_calls"] or
            24 * config["max_calls"] > config["total_calls_budget"] or
            reserve_estimate > config["total_cost_budget"]):
        raise ValueError("remaining budget/lifecycle limits insufficient for fixed 24 sessions")
    snapshot = {"protocol_version": "fixed-script-24-v1", "dataset_path": DATASET.relative_to(ROOT).as_posix(),
                "dataset_manifest_sha256": dataset["manifest_sha256"], "source_lock": source_lock(),
                "official_base_url": prior.OFFICIAL_BASE_URL,
                "config": config, "history": history,
                "admission": "authorized_exploratory_single_attempt_no_pilot_reruns",
                "planned_sessions": 24, "planned_calls_if_normal": planned_calls,
                "normal_call_reservation_estimate": reserve_estimate,
                "max_session_calls_total": 24 * config["max_calls"],
                "knowledge_bundle_sha256": dataset["file_hashes"][dataset["manifest"]["knowledge_bundle"]]}
    if freeze:
        with PLAN.open("x", encoding="utf-8", newline="\n") as out:
            json.dump(snapshot, out, ensure_ascii=False, indent=2)
            out.write("\n")
    elif snapshot != read(PLAN):
        raise ValueError("frozen fixed-script plan/source/config mismatch")
    return snapshot


def execute(*, live=False, credential_file=None):
    from clinical_warrant.bootstrap.interview import build_interview_lifecycle
    from clinical_warrant.modules.interview_evaluation.runner import run_experiment
    from clinical_warrant.modules.interview_evaluation.smoke_agent import VisibleContextFakeAgent
    from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput
    plan = preflight()
    directory = RUNTIME / ("live" if live else "dry")
    directory.mkdir(parents=True, exist_ok=True)
    lease = directory / "execution.lock"
    with lease.open("x", encoding="utf-8") as out:
        out.write(str(os.getpid()))
    try:
        ledger_path = directory / "ledger.json"
        if ledger_path.exists():
            raise ValueError("single fixed-script attempt already exists; inspect checkpoint, do not rerun")
        offline = RUNTIME / "dry/offline-acceptance.json"
        if live:
            acceptance = read(offline) if offline.is_file() else {}
            if (acceptance.get("plan_sha256") != digest(PLAN) or acceptance.get("validated_sessions") != 24
                    or acceptance.get("run_sha256") != digest(RUNTIME / "dry/run.json")
                    or acceptance.get("same_input_per_condition") is not True
                    or acceptance.get("blind_packet_rows") != 24):
                raise ValueError("matching offline acceptance is required before paid execution")
        config = dict(plan["config"])
        key = prior._read_api_key(Path(credential_file)) if live and credential_file else None
        if live and not key:
            raise ValueError("live requires a selected credential file")
        if not live:
            config.update(mode="mock", max_attempt_cost=0)
        output = directory / "run.json"
        config_path = directory / "effective-config.json"
        prior._write_json_atomic(config_path, config)
        ledger = {"protocol_version": "fixed-script-ledger-v1", "execution_mode": "live" if live else "dry",
                  "plan_sha256": digest(PLAN), "history": plan["history"],
                  "remaining_before": {"calls": plan["config"]["total_calls_budget"],
                                       "cost": plan["config"]["total_cost_budget"]},
                  "attempts": [{"status": "running", "run_path": "run.json", "calls_reserved": 0,
                                "budget_charge": 0, "started_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}]}
        prior._write_json_atomic(ledger_path, ledger)
        if live:
            command = [sys.executable, "scripts/run_interview_experiment.py", "--dataset", str(DATASET),
                       "--config", str(config_path), "--output", str(output), "--live"]
            _, child_summary, critical = prior._capture_live(command,
                env=prior._child_environment(key, config["model"]), output=output, secret=key)
            ledger["attempts"][0].update(child_summary=child_summary, critical_provider_error=critical)
        else:
            class FixedFake(VisibleContextFakeAgent):
                def respond(self, context):
                    return AgentTurnOutput(patient_message="請繼續提供你預定補充的資訊。")
            run_experiment(DATASET, output, config=config, lifecycle_factory=build_interview_lifecycle,
                           agent=FixedFake(), version_metadata=runtime_versions())
        run = read(output)
        run.update(plan_sha256=digest(PLAN), study_mode="fixed_script")
        prior._write_json_atomic(output, run)
        entry = ledger["attempts"][0]
        entry.update(prior._run_accounting(run), status=run["status"], artifact_sha256=digest(output),
                     finished_at_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        ledger["remaining_after"] = {"calls": plan["config"]["total_calls_budget"] - (run["calls_reserved"] if live else 0),
                                     "cost": plan["config"]["total_cost_budget"] - (run["budget_charge"] if live else 0)}
        prior._write_json_atomic(ledger_path, ledger)
        analyze(output, directory)
        if not live:
            from clinical_warrant.modules.interview_evaluation.dataset import load_dataset
            cases = {c["case_id"]: c for c in load_dataset(DATASET)["cases"]}
            assert len(run["schedule"]) == 24
            for task in run["schedule"]:
                expected = cases[task["case_id"]]["script"]["versions"][task["script_version"]]["fixed_messages"]
                assert [m["text"] for m in task["messages"] if m["role"] == "user"] == [s["text"] for s in expected]
                assert task["disclosure_complete"] and task["summary_status"] == "succeeded" and task["interview_completed"]
            prior._write_json_atomic(offline, {"plan_sha256": digest(PLAN), "run_sha256": digest(output),
                "validated_sessions": 24, "same_input_per_condition": True,
                "blind_packet_rows": 24, "paid_calls": 0})
        print(json.dumps({"status": run["status"], "run": str(output), "calls_reserved": run["calls_reserved"],
                          "remaining": ledger["remaining_after"]}, ensure_ascii=False))
    finally:
        lease.unlink(missing_ok=True)


def analyze(output, directory):
    from clinical_warrant.modules.interview_evaluation.review import export_reviews
    from clinical_warrant.modules.interview_evaluation.scoring import score_experiment
    from clinical_warrant.modules.interview_evaluation.reporting import write_report
    from scripts.package_interview_review import package_review_packet
    reviews, mapping, annotations = export_reviews(output, directory / "reviews-24.jsonl", reference_dataset=DATASET)
    write_report(score_experiment(output, mapping, annotations), directory / "metrics-report.json")
    packet, _ = package_review_packet(reviews, annotations, str(reviews) + ".references.jsonl",
        str(reviews) + ".provenance.json", mapping, directory / "human-review-24", dry_test_only=read(output)["dry_run"])
    # Store the mapping physically outside the reviewer folder, in addition to the validated source sidecar.
    import shutil
    shutil.copyfile(mapping, packet.parent / "researcher-only/mapping.json")
    run = read(output)
    groups = {}
    for group in ("A", "A+", "B"):
        for version in (None, "centralized", "distributed"):
            tasks = [t for t in run["schedule"] if t["group"] == group and (version is None or t["script_version"] == version)]
            records = [u for t in tasks for u in t.get("usage_records", [])]
            def token_sum(field):
                return sum(u[field] for u in records) if records and all(u.get(field) is not None for u in records) else None
            key = group if version is None else f"{group}:{version}"
            completed = sum(t.get("interview_completed") is True for t in tasks)
            groups[key] = {"scheduled": len(tasks), "executed": sum(bool(t.get("messages")) for t in tasks),
                "interview_completed": completed, "completion_rate": completed / len(tasks),
                "disclosure_completed": sum(t.get("disclosure_complete") is True for t in tasks),
                "information_disclosure_rate_mean": sum(t.get("fixed_script_information_completion_rate", 0) for t in tasks) / len(tasks),
                "summary_succeeded": sum(t.get("summary_status") == "succeeded" for t in tasks),
                "early_termination": sum(t.get("early_termination") is True for t in tasks),
                "budget_censored": sum(t.get("failure_category") == "budget_censored" for t in tasks),
                "not_executed": sum(not bool(t.get("messages")) for t in tasks),
                "rounds": sum(t.get("rounds_used") or 0 for t in tasks),
                "api_calls": len(records) if not run["dry_run"] else 0,
                "input_tokens": token_sum("input_tokens"), "output_tokens": token_sum("output_tokens"),
                "elapsed_ms": sum(t.get("elapsed_ms") or 0 for t in tasks),
                "estimated_cost": sum(t.get("known_cost_subtotal", 0) for t in tasks),
                "budget_charge": sum(t.get("budget_charge", 0) for t in tasks),
                "cost_complete": all(t.get("cost_complete", False) for t in tasks),
                "failure_categories": dict(Counter(t.get("failure_category") for t in tasks if t.get("failure_category")))}
    failures = [{k: t.get(k) for k in ("case_id", "group", "script_version", "status", "end_reason", "early_termination",
                 "failure_category", "failure_stage", "summary_status", "error")} | {"failed_attempts": [
                 {k: u.get(k) for k in ("purpose", "error", "parse_error", "incomplete_reason", "provider_status")}
                 for u in t.get("usage_records", []) if u.get("error") or u.get("parse_error")]}
                 for t in run["schedule"] if t.get("status") != "completed" or t.get("early_termination")]
    summary = {"study_mode": "fixed_script", "run_sha256": digest(output), "by_group_and_disclosure": groups,
               "failures": failures, "human_scoring": "pending_review", "effective_followup": "N/A",
               "remaining_budget": read(directory / "ledger.json")["remaining_after"],
               "research_limitation": "固定資訊輸入不能證明 LLM 透過追問取得資訊；每條件一次，與舊動態結果分開。"}
    prior._write_json_atomic(directory / "execution-summary.json", summary)
    with (directory / "group-disclosure-summary.csv").open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=["condition", *next(iter(groups.values())).keys()])
        writer.writeheader()
        writer.writerows({"condition": k, **v} for k, v in groups.items())
    with (directory / "sessions.csv").open("x", encoding="utf-8-sig", newline="") as out:
        fields = ("case_id", "group", "script_version", "status", "interview_completed", "disclosure_complete",
                  "early_termination", "summary_status", "rounds_used", "model_calls", "elapsed_ms", "estimated_cost", "failure_category")
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        writer.writerows({k: t.get(k) for k in fields} for t in run["schedule"])
    lines = ["# 固定腳本24場實驗", "", "人工四項核心評分 pending；effective_followup 不適用。", "",
             "| 組別／版本 | 排程 | 執行 | 完成 | 完整揭露 | 摘要 | 提早結束 | API calls | 費用 USD |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for key, counts in groups.items():
        lines.append(f"| {key} | {counts['scheduled']} | {counts['executed']} | {counts['interview_completed']} | {counts['disclosure_completed']} | {counts['summary_succeeded']} | {counts['early_termination']} | {counts['api_calls']} | {counts['estimated_cost']:.7f} |")
    lines.extend(("", f"剩餘預算：{summary['remaining_budget']}", "", summary["research_limitation"], "",
                  "失敗細節、token、回合及時間請見 execution-summary.json、sessions.csv、group-disclosure-summary.csv。",
                  "盲化評閱：human-review-24/reviewer/；mapping：human-review-24/researcher-only/mapping.json。"))
    (directory / "execution-report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freeze", action="store_true")
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--credential-file")
    args = parser.parse_args()
    if sum((args.freeze, args.preflight, args.dry_run, args.live)) != 1:
        parser.error("choose exactly one action")
    if args.freeze or args.preflight:
        plan = preflight(freeze=args.freeze)
        print(json.dumps({k: v for k, v in plan.items() if k not in {"history", "source_lock"}}, ensure_ascii=False))
    else:
        execute(live=args.live, credential_file=args.credential_file)


if __name__ == "__main__":
    main()
