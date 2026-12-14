"""Read-only audit for the locked fixed-script live batch; --write is gated."""
import argparse
import hashlib
import itertools
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
BATCH = ROOT / "runtime-data/interview-reliability-v4-live-20261214-01"
OLD = ROOT / "runtime-data/interview-reliability-24-20261214-010147"
DATA = ROOT / "evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases"
DEST = ROOT / "docs/validation/interview-fixed-script-supplement.json"
CASES, GROUPS, VERSIONS = ("DEV-001", "DEV-002", "DEV-004", "DEV-008"), ("A", "A+", "B"), ("centralized", "distributed")
PARAMS = ("model", "max_rounds", "max_calls", "max_output_tokens", "time_anchor", "max_attempts",
          "reasoning_effort", "service_tier", "repetitions", "max_attempt_cost", "total_calls_budget", "total_cost_budget")
TERMINAL = {"completed", "failed", "halted_api_error"}


class AuditError(Exception):
    pass


def need(ok, msg):
    if not ok:
        raise AuditError(msg)


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def inside(path, base):
    p, b = Path(path).resolve(), Path(base).resolve()
    need(p == b or b in p.parents, f"path escapes locked directory: {p}")
    return p


def locked_versions(run):
    v = run["versions"]
    return {"source_sha256": v["program"]["source_sha256"], **{k: v[k] for k in
            ("contract_version", "evidence_transport_version", "repair_policy_version", "checkpoint_version", "prompts")}}


def verify(write=False):
    lp = BATCH / "ledger.json"
    ledger = read(lp)
    plan, cfg = ledger["plan"], ledger["config"]
    cp = inside(plan["config_path"], ROOT)
    need(digest(cp) == plan["config_sha256"], "locked config SHA-256 mismatch")
    raw_cfg = read(cp)
    need({k: raw_cfg.get(k) for k in PARAMS} == {k: cfg.get(k) for k in PARAMS}, "shared config drift")
    versions = locked_versions(read(OLD / "run.json"))
    need(versions == plan["runtime_versions"], "runtime source/version lock differs from old reference")
    mp = DATA / "manifest.json"
    need(digest(mp) == plan["dataset_manifest_sha256"], "dataset manifest SHA-256 mismatch")
    manifest = read(mp)
    need((manifest.get("version"), manifest.get("split")) == ("4.0.0", "development"), "unexpected dataset version/split")
    for rel, meta in manifest["files"].items():
        p = inside(DATA / rel, DATA)
        need(digest(p) == meta["sha256"], f"dataset artifact hash mismatch: {rel}")
    expected = {f"{c}-{g}-{v}" for c, g, v in itertools.product(CASES, GROUPS, VERSIONS)}
    rows = ledger["conditions"]
    ids = [r.get("condition_id") for r in rows]
    need(len(ids) == len(set(ids)) and set(ids) == expected, "condition schedule is duplicate or differs from 24-cell design")
    need(plan["case_ids"] == list(CASES) and plan["groups"] == list(GROUPS) and
         plan["script_versions"] == list(VERSIONS) and plan["mode"] == "live", "design/mode lock mismatch")
    need(cfg["total_calls_budget"] == 600 and cfg["total_cost_budget"] == 6, "batch cap changed")

    outputs, pending, runs, sessions = [], [], set(), set()
    totals = dict(calls_reserved=0, budget_charge_usd=0.0, model_calls=0, retries=0,
                  input_tokens=0, output_tokens=0, token_calls_complete=True,
                  estimated_cost_usd=0.0, estimated_cost_complete=True,
                  known_tokens_uncached_estimate_usd=0.0)
    for c in sorted(rows, key=lambda x: x["condition_id"]):
        cid = c["condition_id"]
        if c.get("status") not in TERMINAL or not c.get("attempted"):
            pending.append(cid)
            continue
        p = inside(c["output_path"], BATCH)
        need(p.name == cid + ".json" and p.is_file(), f"missing/misnamed artifact: {cid}")
        sha = digest(p)
        need(sha == c.get("run_sha256"), f"artifact/ledger SHA-256 mismatch: {cid}")
        run = read(p)
        need(run.get("run_id") == c.get("run_id") and run.get("status") == c.get("run_status"), f"run identity/status mismatch: {cid}")
        need(run.get("dry_run") is False and run.get("config", {}).get("mode") == "live", f"non-live run: {cid}")
        need({k: run["config"].get(k) for k in PARAMS} == {k: cfg.get(k) for k in PARAMS}, f"run config drift: {cid}")
        need(run["versions"].get("manifest_sha256") == plan["dataset_manifest_sha256"] and
             locked_versions(run) == versions, f"dataset/runtime lock drift: {cid}")
        sched = run.get("schedule", [])
        need(len(sched) == 1, f"expected one scheduled session: {cid}")
        t = sched[0]
        need((t.get("case_id"), t.get("group"), t.get("script_version")) ==
             (c["case_id"], c["group"], c["script_version"]), f"session cell mismatch: {cid}")
        sid, rid = t.get("session_id"), run.get("run_id")
        need(sid and sid not in sessions and rid not in runs, f"duplicate/missing run or session ID: {cid}")
        sessions.add(sid); runs.add(rid)
        calls, charge = int(run.get("calls_reserved") or 0), float(run.get("budget_charge") or 0)
        need(calls == int(c.get("calls_reserved") or 0) and calls <= min(int(c["max_calls_upper"]), cfg["max_calls"]),
             f"per-condition call cap/accounting mismatch: {cid}")
        need(abs(charge - calls * cfg["max_attempt_cost"]) < 1e-8 and abs(charge - float(c.get("budget_charge") or 0)) < 1e-8,
             f"reserve mismatch: {cid}")
        use = t.get("usage_records") or []
        need(len(use) == int(t.get("model_calls") or 0) == int(run.get("model_calls") or 0), f"usage/call count mismatch: {cid}")
        retry = sum(int(u.get("attempt") or 1) > 1 or u.get("repair_of_attempt") is not None for u in use)
        complete = all(isinstance(u.get(k), int) for u in use for k in ("input_tokens", "output_tokens"))
        it = sum(u.get("input_tokens") or 0 for u in use if isinstance(u.get("input_tokens"), int))
        ot = sum(u.get("output_tokens") or 0 for u in use if isinstance(u.get("output_tokens"), int))
        estimate, estimate_complete = t.get("estimated_cost"), t.get("cost_complete") is True
        known_token_cost = (it * 0.10 + ot * 0.50) / 1_000_000
        totals["calls_reserved"] += calls; totals["budget_charge_usd"] += charge
        totals["model_calls"] += len(use); totals["retries"] += retry
        totals["input_tokens"] += it; totals["output_tokens"] += ot
        totals["known_tokens_uncached_estimate_usd"] += known_token_cost
        totals["token_calls_complete"] &= complete
        totals["estimated_cost_complete"] &= estimate_complete
        if isinstance(estimate, (int, float)): totals["estimated_cost_usd"] += estimate
        outputs.append({"condition_id": cid, "case_id": c["case_id"], "group": c["group"],
            "script_version": c["script_version"], "run_id": rid, "session_id": sid, "file": p.name, "sha256": sha,
            "condition_status": c["status"], "session_status": t.get("status"), "summary_status": t.get("summary_status"),
            "end_reason": t.get("end_reason"), "interview_completed": t.get("interview_completed"),
            "disclosure_complete": t.get("disclosure_complete"),
            "fixed_script_information_completion_rate": t.get("fixed_script_information_completion_rate"),
            "model_calls": len(use), "retry_count": retry,
            "tokens": {"input": it, "output": ot, "total": it + ot, "complete_for_all_calls": complete},
            "budget_charge_usd": charge, "estimated_cost_usd": estimate,
            "known_tokens_uncached_estimate_usd": known_token_cost,
            "estimated_cost_complete": estimate_complete, "early_termination": t.get("early_termination", False),
            "failure_category": t.get("failure_category"), "error_type": c.get("error_type")})

    ready = (not pending and len(outputs) == 24 and ledger.get("status") in
             {"completed", "failed", "completed_with_condition_failures"} and
             ledger["totals"].get("attempted_conditions") == 24)
    if ready:
        sums = ledger["totals"]
        need(totals["calls_reserved"] == sums.get("calls_reserved") and totals["model_calls"] == sums.get("model_calls", totals["model_calls"]),
             "aggregate call accounting differs from ledger")
        need(abs(totals["budget_charge_usd"] - float(sums.get("budget_charge") or 0)) < 1e-8, "aggregate reserve differs from ledger")
    need(float(ledger["totals"].get("budget_charge") or 0) <= cfg["total_cost_budget"] and
         int(ledger["totals"].get("calls_reserved") or 0) <= cfg["total_calls_budget"], "batch cap exceeded")
    totals["estimated_cost_usd"] = totals["estimated_cost_usd"] if totals["estimated_cost_complete"] else None
    result = {"schema_version": "interview-fixed-script-supplement.v1",
        "record_status": "complete_with_condition_failures" if ready and any(x["condition_status"] != "completed" or x["early_termination"] for x in outputs) else ("complete" if ready else "incomplete"),
        "formal_result_ready": ready, "batch_status": ledger.get("status"), "ledger_sha256": digest(lp),
        "ledger_plan_sha256": ledger.get("plan_sha256"),
        "design": {"dataset_version": manifest["version"], "dataset_manifest_sha256": digest(mp), "cases": list(CASES),
                   "groups": list(GROUPS), "script_versions": list(VERSIONS), "planned_conditions": 24},
        "lock": {"batch_protocol_version": ledger.get("protocol_version"),
                 "config_version": raw_cfg.get("version"), "config_sha256": plan["config_sha256"],
                 "config_raw": raw_cfg, "config": cfg, "runtime_versions": versions},
        "budget": {**totals, "calls_budget": cfg["total_calls_budget"], "cost_budget_usd": cfg["total_cost_budget"],
                   "max_attempt_cost_usd": cfg["max_attempt_cost"], "ledger_reserved_calls": ledger["totals"].get("calls_reserved"),
                   "ledger_budget_charge_usd": ledger["totals"].get("budget_charge")},
        "conditions": outputs, "pending_conditions": pending}
    if write:
        need(ready, "refusing formal output: all 24 conditions must have terminal artifacts")
        DEST.parent.mkdir(parents=True, exist_ok=True)
        with DEST.open("x", encoding="utf-8", newline="\n") as f:
            json.dump(result, f, ensure_ascii=False, indent=2, allow_nan=False); f.write("\n")
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--write", action="store_true", help="write the formal JSON only after all locked conditions terminate")
    args = ap.parse_args()
    try:
        result = verify(args.write)
    except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError, AuditError) as exc:
        print(json.dumps({"formal_result_ready": False, "error": str(exc)}, ensure_ascii=False)); return 2
    print(json.dumps({"formal_result_ready": result["formal_result_ready"], "batch_status": result["batch_status"],
                      "sessions": len(result["conditions"]), "pending": result["pending_conditions"],
                      "output": str(DEST) if args.write else None}, ensure_ascii=False))
    return 0 if result["formal_result_ready"] else 3


if __name__ == "__main__":
    sys.exit(main())
