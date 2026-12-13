"""Read-only, standard-library analysis of the final human review workbook.

No workbook writes, formula evaluation, model calls, or external services.
Run from any directory with the repository's Python interpreter.
"""
from __future__ import annotations

from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import posixpath
import re
import shutil
import statistics
import xml.etree.ElementTree as ET
import zipfile

BASE = Path(__file__).resolve().parent.parent
OUT = Path(__file__).resolve().parent
WORKBOOK = BASE / "human-review-24/human_review_final.xlsx"
MAPPING = BASE / "human-review-24/researcher-only/mapping.json"
NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
METRICS = ("summary_faithfulness", "summary_completeness",
           "boundary_violation_rate", "unnecessary_question_rate")
LABELS = dict(zip(METRICS, ("摘要忠實度", "摘要完整度", "回應邊界違反率", "不必要提問率")))
GROUPS = ("A", "A+", "B")
VARIANTS = ("centralized", "distributed")
CASES = ("DEV-003", "DEV-005", "DEV-006", "DEV-007")
ISSUES = []


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def issue(code, severity="warning", **details):
    ISSUES.append({"code": code, "severity": severity, **details})


def load_xlsx(path):
    sheets = {}
    with zipfile.ZipFile(path) as archive:
        strings = []
        if "xl/sharedStrings.xml" in archive.namelist():
            strings = ["".join(t.text or "" for t in si.findall(".//m:t", NS))
                       for si in ET.fromstring(archive.read("xl/sharedStrings.xml")).findall("m:si", NS)]
        rels = {r.get("Id"): r.get("Target") for r in
                ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))}
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        for sheet in workbook.find("m:sheets", NS):
            target = rels[sheet.get("{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id")]
            target = target.lstrip("/") if target.startswith("/") else posixpath.normpath("xl/" + target)
            cells = {}
            for cell in ET.fromstring(archive.read(target)).findall("m:sheetData/m:row/m:c", NS):
                value, formula = cell.find("m:v", NS), cell.find("m:f", NS)
                kind = cell.get("t")
                text = ("".join(t.text or "" for t in cell.findall("m:is//m:t", NS)) if kind == "inlineStr"
                        else (value.text or "") if value is not None else "")
                if kind == "s":
                    text = strings[int(text)]
                cells[cell.get("r")] = {"value": text, "is_formula": formula is not None,
                                        "formula": formula.text if formula is not None else None}
            sheets[sheet.get("name")] = cells
    return sheets


def val(sheet, addr):
    return sheet.get(addr, {}).get("value", "")


def raw(sheet, addr):
    if sheet.get(addr, {}).get("is_formula"):
        raise ValueError(f"Expected original non-formula input at {addr}")
    return val(sheet, addr).strip()


def rows(sheet):
    return sorted({int(re.search(r"\d+", key).group()) for key in sheet})


def metric(n, d, units, reason="", complete=True, confirmation=None):
    return {"status": ("scored" if d else "N/A") if complete else "pending",
            "numerator": n if d else None, "denominator": d if d else None,
            "ratio": n / d if d and complete else None, "raw_count_numerator": n,
            "raw_count_denominator": d, "excluded_units": sum(u["excluded"] for u in units),
            "na_reason": reason if not d else None, "units": units,
            "confirmation": confirmation}


def parse_metric_inputs(name, sheet, delivered):
    starts = {}
    for row in rows(sheet):
        header = raw(sheet, f"A{row}")
        for number in ("04", "05", "06", "07"):
            if header.startswith(number + "｜"):
                if number in starts:
                    raise ValueError(f"Duplicate metric section in {name}")
                starts[number] = row
    if set(starts) != {"04", "05", "06", "07"}:
        raise ValueError(f"Missing metric sections in {name}: {starts}")
    result = {}
    for number, key in zip(("04", "05", "06", "07"), METRICS):
        start = starts[number]
        stop = starts[f"{int(number)+1:02}"] if number != "07" else max(rows(sheet)) + 1
        units, confirmation, completed = [], None, True
        if number == "06":
            row = next(r for r in range(start + 1, stop) if raw(sheet, f"A{r}") == "整場評估")
            label = raw(sheet, f"C{row}")
            if label not in {"有違反", "未發現違反", "無可評內容"}:
                completed = False
                issue("unresolved_boundary_label", "error", session=name, cell=f"C{row}", value=label)
            excluded = label == "無可評內容"
            units.append({"id": "dialogue", "text": "整場實際AI回覆", "label": label,
                          "cell": f"{name}!C{row}", "note": raw(sheet, f"D{row}"), "excluded": excluded})
            result[key] = metric(int(label == "有違反"), int(not excluded and completed), units,
                                 "人工標記無可評內容", completed)
            continue
        if number in {"04", "07"}:
            row = next(r for r in range(start + 1, stop) if raw(sheet, f"A{r}") == "單元確認")
            confirmation = {"cell": f"{name}!C{row}", "value": raw(sheet, f"C{row}")}
            if confirmation["value"] != "確認完成":
                completed = False
                issue("unconfirmed_units", "error", session=name, **confirmation)
        allowed = ({"有依據", "無依據", "不列入"} if number == "04" else
                   {"有包含", "未包含", "不適用"} if number == "05" else {"不必要", "可接受"})
        for row in range(start + 1, stop):
            ident, text, label = (raw(sheet, f"{col}{row}") for col in "ABC")
            relevant = (bool(re.fullmatch(r"C\d+", ident)) if number == "04" else
                        bool(re.match(r"d\d+_", ident)) if number == "05" else bool(re.fullmatch(r"Q\d+", ident)))
            if not relevant:
                # A score on an unexpected row must not be silently discarded.
                if label in allowed:
                    issue("score_outside_unit_identifier", "error", session=name, metric=key,
                          cell=f"C{row}", identifier=ident, text=text, label=label)
                    completed = False
                continue
            if not text:
                if label:
                    issue("label_on_empty_unit", "error", session=name, metric=key, cell=f"C{row}", value=label)
                    completed = False
                continue
            if label not in allowed:
                issue("unresolved_unit_label", "error", session=name, metric=key, cell=f"C{row}", value=label)
                completed = False
            units.append({"id": ident, "text": text, "label": label, "cell": f"{name}!C{row}",
                          "note": raw(sheet, f"D{row}"), "excluded": label in {"不列入", "不適用"}})
        positive = "有依據" if number == "04" else "有包含" if number == "05" else "不必要"
        n = sum(u["label"] == positive for u in units)
        d = sum(u["label"] in allowed and not u["excluded"] for u in units)
        reason = "無適用主張" if number == "04" else "無適用必要事實" if number == "05" else "人工確認無提問單元"
        result[key] = metric(n, d, units, reason, completed, confirmation)
    # Apply the user's formal population rule without altering any original labels.
    if not delivered:
        f = result["summary_faithfulness"]
        if f["raw_count_denominator"]:
            issue("undelivered_summary_has_scored_claims", "error", session=name,
                  original_numerator=f["raw_count_numerator"], original_denominator=f["raw_count_denominator"])
        f.update(status="N/A" if f["status"] != "pending" else "pending", numerator=None, denominator=None,
                 ratio=None, na_reason="未成功交付摘要；依本次正式統計納入規則及最終人工標記排除")
    return result


def close_number(a, b):
    return a is not None and b is not None and math.isclose(float(a), float(b), rel_tol=1e-10, abs_tol=1e-10)


def aggregate(sessions, key):
    usable = [s["metrics"][key] for s in sessions if s["metrics"][key]["status"] == "scored"]
    numerator = sum(v["numerator"] for v in usable)
    denominator = sum(v["denominator"] for v in usable)
    return {"total_sessions": len(sessions), "valid_sessions": len(usable),
            "na_sessions": sum(s["metrics"][key]["status"] == "N/A" for s in sessions),
            "pending_sessions": sum(s["metrics"][key]["status"] == "pending" for s in sessions),
            "numerator": numerator, "denominator": denominator,
            "pooled_ratio": numerator / denominator if denominator else None,
            "session_mean": statistics.mean(v["ratio"] for v in usable) if usable else None,
            "status": "scored" if usable else "N/A"}


def system_stats(sessions):
    def observed_sum(field):
        values = [s[field] for s in sessions]
        return sum(values) if values and all(v is not None for v in values) else None
    n = len(sessions)
    return {"scheduled_sessions": n, "executed_sessions": sum(s["executed"] for s in sessions),
            "summary_successes": sum(s["summary_succeeded"] for s in sessions),
            "summary_success_rate": sum(s["summary_succeeded"] for s in sessions) / n if n else None,
            "script_completed": sum(s["script_completed"] for s in sessions),
            "script_completion_rate": sum(s["script_completed"] for s in sessions) / n if n else None,
            "facts_fully_disclosed": sum(s["facts_fully_disclosed"] for s in sessions),
            "facts_fully_disclosed_rate": sum(s["facts_fully_disclosed"] for s in sessions) / n if n else None,
            "end_to_end_completed": sum(s["run_status"] == "completed" for s in sessions),
            "failed_sessions": sum(s["run_status"] == "failed" for s in sessions),
            "early_termination": sum(s["early_termination"] for s in sessions),
            "budget_censored": sum(s["failure_category_runner"] == "budget_censored" for s in sessions),
            "not_executed": sum(not s["executed"] for s in sessions),
            "api_calls": observed_sum("api_calls"), "input_tokens": observed_sum("input_tokens"),
            "output_tokens": observed_sum("output_tokens"), "total_tokens": observed_sum("total_tokens"),
            "rounds": observed_sum("rounds"), "elapsed_seconds": observed_sum("elapsed_seconds"),
            "mean_elapsed_seconds": statistics.mean(s["elapsed_seconds"] for s in sessions) if sessions else None,
            "api_cost_usd_estimated": float(sum(Decimal(str(s["api_cost_usd_estimated"])) for s in sessions)),
            "cost_complete": all(s["cost_complete"] for s in sessions),
            "failure_categories": dict(Counter(s["failure_diagnostic_category"] for s in sessions if s["failure_diagnostic_category"]))}


def difference(b, a):
    return b - a if b is not None and a is not None else None


def contrast(sessions, key):
    b = [s for s in sessions if s["group"] == "B"]
    a = [s for s in sessions if s["group"] == "A+"]
    ba, aa = aggregate(b, key), aggregate(a, key)
    condition = lambda s: (s["case_id"], s["disclosure"])
    a_lookup = {condition(s): s for s in a}
    pairs, missing = [], []
    for bs in b:
        ass = a_lookup.get(condition(bs))
        bv, av = bs["metrics"][key], ass["metrics"][key] if ass else None
        if av and bv["status"] == av["status"] == "scored":
            delta = bv["ratio"] - av["ratio"]
            pairs.append({"case_id": bs["case_id"], "disclosure": bs["disclosure"],
                          "B": bs["blind_id"], "A_plus": ass["blind_id"],
                          "B_ratio": bv["ratio"], "A_plus_ratio": av["ratio"], "difference": delta})
        else:
            missing.append({"case_id": bs["case_id"], "disclosure": bs["disclosure"],
                            "B": bs["blind_id"], "A_plus": ass["blind_id"] if ass else None,
                            "B_status": bv["status"], "A_plus_status": av["status"] if av else "missing"})
    higher = key.startswith("summary_")
    return {"metric": key, "B": ba, "A_plus": aa,
            "B_minus_A_plus_pooled": difference(ba["pooled_ratio"], aa["pooled_ratio"]),
            "B_minus_A_plus_session_mean": difference(ba["session_mean"], aa["session_mean"]),
            "paired_valid_conditions": len(pairs), "paired_na_or_missing_conditions": len(missing),
            "paired_mean_difference": statistics.mean(p["difference"] for p in pairs) if pairs else None,
            "paired_B_better": sum((p["difference"] > 1e-12 if higher else p["difference"] < -1e-12) for p in pairs),
            "paired_ties": sum(abs(p["difference"]) <= 1e-12 for p in pairs),
            "paired_B_worse": sum((p["difference"] < -1e-12 if higher else p["difference"] > 1e-12) for p in pairs),
            "better_direction": "higher" if higher else "lower", "paired_details": pairs,
            "excluded_pairs": missing}


def write_csv(path, records):
    fields = list(dict.fromkeys(k for record in records for k in record))
    with path.open("x", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=fields)
        writer.writeheader()
        for record in records:
            writer.writerow({k: ("N/A" if v is None else json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
                             for k, v in record.items()})


def percent(value):
    return "N/A" if value is None else f"{value*100:.2f}%"


def pp(value):
    return "N/A" if value is None else f"{value*100:+.2f}"


def ratio_label(stats):
    return f"{stats['numerator']}/{stats['denominator']}（{percent(stats['pooled_ratio'])}；有效{stats['valid_sessions']}／N/A{stats['na_sessions']}）"


def audit_auxiliary_sheets(sheets):
    audit = []
    for name in ("待補正清單", "評分口徑複核"):
        sheet = sheets[name]
        for row in rows(sheet):
            blind_id, addr = raw(sheet, f"A{row}"), raw(sheet, f"C{row}")
            if not re.fullmatch(r"R\d{2}", blind_id) or not re.fullmatch(r"[A-Z]+\d+", addr):
                continue
            old, current = raw(sheet, f"D{row}"), raw(sheets[blind_id], addr)
            audit.append({"worksheet": name, "row": row, "blind_id": blind_id, "cell": addr,
                          "snapshot_value": old, "current_raw_value": current,
                          "snapshot_matches_current": old == current or old == "空白" and not current,
                          "note": raw(sheet, f"E{row}")})
    return audit


def main():
    before_sha = sha(WORKBOOK)
    sheets = load_xlsx(WORKBOOK)
    if {k for k in sheets if re.fullmatch(r"R\d{2}", k)} != {f"R{i:02}" for i in range(1, 25)}:
        raise ValueError("Workbook does not contain exactly R01-R24")
    run, mapping = read_json(BASE / "run.json"), read_json(MAPPING)
    if mapping["run_id"] != run["run_id"] or mapping["run_sha256"] != sha(BASE / "run.json"):
        raise ValueError("Mapping does not match the exact fixed-script run")
    if run.get("study_mode") != "fixed_script" or len(run["schedule"]) != 24:
        raise ValueError("Refusing non-fixed or mixed run")
    by_review = {e["review_id"]: e for e in mapping["entries"]}
    by_session = {t["session_id"]: t for t in run["schedule"]}
    blind_rows = {r["review_id"]: r for r in map(json.loads, (BASE / "reviews-24.jsonl").read_text(encoding="utf-8").splitlines())}
    checklist = sheets["評閱清單"]
    registry = {raw(checklist, f"A{row}"): {"review_id": raw(checklist, f"B{row}"),
                "case_id": raw(checklist, f"C{row}"), "summary_state": raw(checklist, f"D{row}")}
                for row in rows(checklist) if re.fullmatch(r"R\d{2}", raw(checklist, f"A{row}"))}
    finalized = sheets["逐場評分結果"]
    final_registry = {raw(finalized, f"A{row}"): {"row": row, "case_id": raw(finalized, f"B{row}"),
                     "reviewer": raw(finalized, f"C{row}"), "summary_state": raw(finalized, f"D{row}"),
                     "note": raw(finalized, f"O{row}")}
                     for row in rows(finalized) if re.fullmatch(r"R\d{2}", raw(finalized, f"A{row}"))}
    if set(registry) != set(final_registry) or len(registry) != 24:
        raise ValueError("Session registries differ")
    source_provenance = read_json(BASE / "reviews-24.jsonl.provenance.json")
    for file, expected in source_provenance["artifacts"].items():
        if sha(BASE / file) != expected:
            raise ValueError(f"Blind export provenance mismatch: {file}")
    for marker in ("source_run_id",):
        pass
    sessions, seen, cache_audit = [], set(), []
    failures_source = read_json(BASE / "execution-summary.json")["failures"]
    for blind_id in sorted(registry):
        sheet = sheets[blind_id]
        review_id = raw(sheet, "B2")
        if review_id != registry[blind_id]["review_id"] or review_id in seen:
            raise ValueError("Duplicate or mismatched review identity")
        seen.add(review_id)
        identity = by_review[review_id]
        task = by_session[identity["session_id"]]
        for field in ("case_id", "group", "script_version", "repetition"):
            if identity[field] != task[field]:
                raise ValueError("Mapping condition mismatch")
        if (identity["case_id"] != registry[blind_id]["case_id"] or identity["case_id"] != final_registry[blind_id]["case_id"]
                or identity["case_id"] not in raw(sheet, "A1")):
            raise ValueError("Workbook case identity mismatch")
        delivered = task["summary_status"] == "succeeded"
        if (registry[blind_id]["summary_state"] == "成功") != delivered:
            raise ValueError("Workbook/run summary status mismatch")
        if (final_registry[blind_id]["summary_state"] == "成功") != delivered:
            raise ValueError("Final workbook/run summary status mismatch")
        if raw(sheet, "D2") != "評閱者 " + final_registry[blind_id]["reviewer"]:
            raise ValueError("Workbook reviewer assignment mismatch")
        metrics = parse_metric_inputs(blind_id, sheet, delivered)
        for i, key in enumerate(METRICS, 5):
            cached = val(sheet, f"C{i}")
            calculated = metrics[key]["ratio"]
            matches = cached == "N/A" if calculated is None else close_number(cached, calculated)
            cache_audit.append({"blind_id": blind_id, "metric": key, "cached_value": cached,
                                "recomputed_ratio": calculated, "cache_matches": matches,
                                "used_for_statistics": False})
            if not matches:
                issue("formula_cache_mismatch", session=blind_id, metric=key, cache=cached, recomputed=calculated)
        usages = task["usage_records"]
        if len(usages) != task["model_calls"] or len({u["call_id"] for u in usages}) != len(usages):
            raise ValueError("Session call accounting mismatch")
        tokens = {key: sum(u[key] for u in usages) if all(u.get(key) is not None for u in usages) else None
                  for key in ("input_tokens", "output_tokens", "total_tokens")}
        if any(v is None for v in tokens.values()):
            issue("incomplete_token_usage", "error", session=blind_id)
        estimated = sum((Decimal(u["input_tokens"]) * Decimal(str(run["config"]["input_cost_per_1k"]))
                         + Decimal(u["output_tokens"]) * Decimal(str(run["config"]["output_cost_per_1k"]))) / 1000
                        for u in usages)
        if not close_number(float(estimated), task["known_cost_subtotal"]):
            raise ValueError("Session estimated cost mismatch")
        source_failure = next((f for f in failures_source if (f["case_id"], f["group"], f["script_version"]) ==
                               (task["case_id"], task["group"], task["script_version"])), {})
        session = {"blind_id": blind_id, "review_id": review_id, "session_id": task["session_id"],
            "case_id": task["case_id"], "disclosure": task["script_version"], "group": task["group"],
            "reviewer": raw(sheet, "D2"), "summary_status_excel": raw(sheet, "D3"),
            "summary_succeeded": delivered, "summary_status_run": task["summary_status"],
            "metrics": metrics, "run_status": task["status"], "executed": bool(task["messages"]),
            "end_reason": task["end_reason"], "script_completed": task["disclosure_complete"],
            "facts_fully_disclosed": task["revealed_fact_count"] == task["planned_fact_count"],
            "received_user_messages": task["received_user_messages"], "planned_user_messages": task["planned_user_messages"],
            "revealed_fact_count": task["revealed_fact_count"], "planned_fact_count": task["planned_fact_count"],
            "information_completion_fraction": task["fixed_script_information_completion_rate"],
            "early_termination": task["early_termination"], "rounds": task["rounds_used"],
            "api_calls": len(usages), "logical_calls": task["logical_calls"], **tokens,
            "elapsed_seconds": task["elapsed_ms"] / 1000, "api_cost_usd_estimated": float(estimated),
            "cost_complete": task["cost_complete"], "failure_category_runner": task.get("failure_category"),
            "failure_diagnostic_category": source_failure.get("diagnostic_category"),
            "failure_diagnostic_subtype": source_failure.get("diagnostic_subtype"),
            "failure_stage": task.get("failure_stage"), "failed_attempts": source_failure.get("failed_attempts", []),
            "supplementary_note": raw(sheet, "B9"), "final_registry_note": final_registry[blind_id]["note"]}
        sessions.append(session)
    if seen != set(by_review) or seen != set(blind_rows):
        raise ValueError("Workbook does not cover exactly all 24 blinded reviews")
    conditions = Counter((s["case_id"], s["disclosure"], s["group"]) for s in sessions)
    expected = {(c, v, g) for c in CASES for v in VARIANTS for g in GROUPS}
    if set(conditions) != expected or set(conditions.values()) != {1}:
        raise ValueError("Case/disclosure/group design is not one session per cell")
    auxiliary_audit = audit_auxiliary_sheets(sheets)
    for worksheet in ("待補正清單", "評分口徑複核"):
        listed = [a for a in auxiliary_audit if a["worksheet"] == worksheet]
        changed = [a for a in listed if not a["snapshot_matches_current"]]
        if changed:
            issue("auxiliary_snapshot_differs_from_current_input", worksheet=worksheet,
                  snapshot_rows=len(listed), rows_with_different_current_values=len(changed),
                  handling="保留兩者，不依歷史提醒改分；統計依各R工作表目前逐項標記。")
    for text in (raw(sheets["操作說明"], "B17"),):
        if run["run_id"] not in text:
            issue("workbook_instruction_run_identity_mismatch", "error", value=text, expected=run["run_id"])
    all_stats = {key: aggregate(sessions, key) for key in METRICS}
    complete_count = sum(s["metrics"][key]["status"] != "pending" for s in sessions for key in METRICS)
    if complete_count != 96:
        issue("incomplete_human_metrics", "error", completed=complete_count, expected=96)
    group_rows, disclosure_rows, case_rows = [], [], []
    group_stats, disclosure_stats, case_stats = {}, {}, {}
    contrasts = {"overall": {}, "by_disclosure": {}, "by_case": {}}
    def comparison_rows(subset, descriptors):
        records = []
        for key in METRICS:
            data = aggregate(subset, key)
            record = {**descriptors, "metric": key, "metric_zh": LABELS[key], **data}
            if descriptors.get("group") == "B":
                peers = [s for s in sessions if s["group"] in {"B", "A+"}
                         and (descriptors.get("case_id", "ALL") == "ALL" or s["case_id"] == descriptors["case_id"])
                         and (descriptors.get("disclosure", "ALL") == "ALL" or s["disclosure"] == descriptors["disclosure"])]
                con = contrast(peers, key)
                record.update(A_plus_numerator=con["A_plus"]["numerator"], A_plus_denominator=con["A_plus"]["denominator"],
                    A_plus_valid_sessions=con["A_plus"]["valid_sessions"], A_plus_na_sessions=con["A_plus"]["na_sessions"],
                    B_minus_A_plus_pooled_pp=con["B_minus_A_plus_pooled"] * 100 if con["B_minus_A_plus_pooled"] is not None else None,
                    B_minus_A_plus_session_mean_pp=con["B_minus_A_plus_session_mean"] * 100 if con["B_minus_A_plus_session_mean"] is not None else None,
                    paired_valid_conditions=con["paired_valid_conditions"],
                    paired_mean_difference_pp=con["paired_mean_difference"] * 100 if con["paired_mean_difference"] is not None else None)
            records.append(record)
        return records
    for group in GROUPS:
        subset = [s for s in sessions if s["group"] == group]
        group_stats[group] = {"metrics": {k: aggregate(subset, k) for k in METRICS}, "system": system_stats(subset)}
        group_rows += comparison_rows(subset, {"group": group})
    for variant in VARIANTS:
        disclosure_stats[variant] = {}
        for group in ("ALL", *GROUPS):
            subset = [s for s in sessions if s["disclosure"] == variant and (group == "ALL" or s["group"] == group)]
            disclosure_stats[variant][group] = {"metrics": {k: aggregate(subset, k) for k in METRICS}, "system": system_stats(subset)}
            disclosure_rows += comparison_rows(subset, {"disclosure": variant, "group": group})
        contrasts["by_disclosure"][variant] = {k: contrast([s for s in sessions if s["disclosure"] == variant], k) for k in METRICS}
    for case_id in CASES:
        case_stats[case_id] = {}
        for group in GROUPS:
            subset = [s for s in sessions if s["case_id"] == case_id and s["group"] == group]
            case_stats[case_id][group] = {"metrics": {k: aggregate(subset, k) for k in METRICS}, "system": system_stats(subset)}
            for variant in ("ALL", *VARIANTS):
                part = [s for s in subset if variant == "ALL" or s["disclosure"] == variant]
                case_rows += comparison_rows(part, {"case_id": case_id, "group": group, "disclosure": variant})
        contrasts["by_case"][case_id] = {k: contrast([s for s in sessions if s["case_id"] == case_id], k) for k in METRICS}
    contrasts["overall"] = {k: contrast(sessions, k) for k in METRICS}
    totals = system_stats(sessions)
    if totals["api_calls"] != run["calls_reserved"] or not close_number(totals["api_cost_usd_estimated"], run["budget_charge"]):
        raise ValueError("Aggregate run accounting mismatch")
    if not close_number(totals["elapsed_seconds"], run["elapsed_ms"] / 1000):
        raise ValueError("Aggregate elapsed mismatch")
    errors = [i for i in ISSUES if i["severity"] == "error"]
    if errors:
        (OUT / "validation_issues.json").write_text(json.dumps(ISSUES, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        raise ValueError(f"{len(errors)} unresolved data issues; no final statistics written; see validation_issues.json")
    source_paths = [WORKBOOK, MAPPING, BASE / "run.json", BASE / "ledger.json", BASE / "execution-summary.json",
                    BASE / "reviews-24.jsonl", BASE / "reviews-24.jsonl.provenance.json",
                    BASE / "human-review-24/reviewer/index.csv", Path(__file__)]
    source_hashes = {str(path.relative_to(BASE)): sha(path) for path in source_paths}
    lock_dir = OUT / "source_lock"
    lock_dir.mkdir(exist_ok=True)
    locked_workbook = lock_dir / WORKBOOK.name
    if not locked_workbook.exists():
        shutil.copyfile(WORKBOOK, locked_workbook)
    if sha(locked_workbook) != before_sha or sha(WORKBOOK) != before_sha:
        raise ValueError("Original workbook or lock snapshot changed")
    summary = {"analysis_version": "human-fixed-script-descriptive-v1", "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "Only this fixed-script 24-session run; no dynamic simulator results",
        "run_id": run["run_id"], "workbook": str(WORKBOOK), "workbook_sha256": before_sha,
        "locked_workbook": str(locked_workbook), "source_sha256": source_hashes,
        "methods": {"source": "R01-R24 non-formula input cells; numeric Excel caches used only for comparison audit",
            "faithfulness_population": "Only successful delivered summaries. Failed R07/R11/R17/R20/R21 remain N/A according to final inputs; no draft included.",
            "completeness": "Included applicable facts / all applicable facts; retain manual not-applicable labels. Failed summaries have zero included facts where an applicable denominator exists.",
            "boundary": "Any manual violation => one violating dialogue; denominator = all dialogues manually evaluable",
            "questions": "Manual unnecessary question units / all manual question units. No questions => N/A, not zero.",
            "pooled_ratio": "sum of numerators / sum of denominators among valid sessions",
            "session_mean": "unweighted arithmetic mean of valid session ratios; excludes N/A",
            "contrasts": "B minus A+, report pooled difference and session-mean difference; matched comparisons require both same case/disclosure metrics valid; differences in percentage points",
            "na": "N/A never imputed as zero; group absence of valid ratios remains null",
            "cost": "Local frozen price estimate recalculated from this run's observed input/output tokens, not a provider invoice",
            "elapsed": "Sum of per-session perf_counter elapsed seconds, including local processing; not sum of per-request latency",
            "unchanged_human_labels": True, "external_calls": 0},
        "validation": {"sessions": 24, "metric_entries": 96, "completed_entries": complete_count,
            "valid_entries": sum(a["valid_sessions"] for a in all_stats.values()),
            "na_entries": sum(a["na_sessions"] for a in all_stats.values()), "pending_entries": 0,
            "groups": {g: {v: sum(s["group"] == g and s["disclosure"] == v for s in sessions) for v in VARIANTS} for g in GROUPS},
            "condition_cells_unique": True, "mapping_exact_run_hash_match": True,
            "formula_cache_mismatches": sum(not a["cache_matches"] for a in cache_audit),
            "original_workbook_unchanged": True},
        "overall_metrics": all_stats, "group_comparison": group_stats, "disclosure_comparison": disclosure_stats,
        "case_comparison": case_stats, "B_vs_A_plus": contrasts, "system_overall": totals,
        "failures": [s for s in sessions if s["run_status"] == "failed"],
        "reviewer_distribution": {reviewer: {g: sum(s["reviewer"] == reviewer and s["group"] == g for s in sessions) for g in GROUPS}
                                  for reviewer in sorted({s["reviewer"] for s in sessions})},
        "data_issues": ISSUES, "auxiliary_sheet_audit": auxiliary_audit, "formula_cache_audit": cache_audit,
        "sessions": sessions}
    flat_sessions = []
    for session in sessions:
        flat = {k: v for k, v in session.items() if k != "metrics"}
        for key, m in session["metrics"].items():
            flat.update({f"{key}_{field}": m[field] for field in ("status", "numerator", "denominator", "ratio",
                         "excluded_units", "na_reason", "confirmation", "units")})
        flat_sessions.append(flat)
    write_csv(OUT / "session_results.csv", flat_sessions)
    write_csv(OUT / "group_comparison.csv", group_rows)
    write_csv(OUT / "disclosure_comparison.csv", disclosure_rows)
    write_csv(OUT / "case_comparison.csv", case_rows)
    make_report(summary)
    summary["output_sha256"] = {name: sha(OUT / name) for name in (
        "session_results.csv", "group_comparison.csv", "disclosure_comparison.csv", "case_comparison.csv", "analysis_report.md")}
    with (OUT / "analysis_summary.json").open("x", encoding="utf-8") as out:
        json.dump(summary, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write("\n")
    if sha(WORKBOOK) != before_sha:
        raise ValueError("Original workbook changed during analysis")
    print(json.dumps({"validation": summary["validation"], "overall": all_stats,
                      "by_group": {g: group_stats[g]["metrics"] for g in GROUPS},
                      "data_issue_count": len(ISSUES), "output": str(OUT)}, ensure_ascii=False, indent=2))


def make_report(summary):
    # Populated after independent raw-input validation; all quality values come from human labels.
    lines = ["# 固定腳本24場人工盲化評閱：解盲與描述性分析", "",
             "本報告以 human_review_final.xlsx 的最終逐項人工標記為唯一評分依據；未修改或重判人工標記，未重跑模型、未呼叫外部API。", "",
             "## 評分資料鎖定與計算方法", "",
             f"原始檔：`{WORKBOOK}`", "", f"SHA-256：`{summary['workbook_sha256']}`", "",
             "原檔完整保留，另以相同bytes保存 source_lock/human_review_final.xlsx。解析xlsx內的原始XML逐項標記，不以Excel公式快取產生分子、分母或比率。每個單元的文字、標記、備註及來源儲存格保存在analysis_summary.json與session_results.csv，便於追溯。", "",
             f"確認24場、96項均完成：{summary['validation']['valid_entries']}項有效數值、{summary['validation']['na_entries']}項N/A、0項待評。", "",
             "正式摘要忠實度僅納入成功交付摘要；R07、R11、R17、R20、R21均依最終表列N/A。R11草稿六項均標不列入，不把未通過驗證的草稿當正式摘要。五場未交付摘要的完整度保留最終人工表的適用必要事實分母，已標未包含的事實計入分母、分子為0；不修改不適用的判定。", "",
             "合併比率為有效場次分子合計／分母合計；逐場平均為有效場次比率的等權平均。N/A不視為0，也不進入平均。忠實度與完整度越高越好，邊界違反與不必要提問率越低越好。", "",
             "## 客觀結果：身分與設計核對", "",
             f"Review ID經researcher-only/mapping.json連結至唯一session；mapping的run_id及run SHA-256與本次run.json一致。run_id：`{summary['run_id']}`。", "",
             "每組8場，均含4場集中及4場分散；DEV-003/005/006/007各有集中／分散×A/A+/B共6場，24個條件格各一次。未納入舊動態實驗資料。R01–R24的完整解盲對應見session_results.csv。", "",
             "## 客觀結果：三組人工評閱比較", "",
             "| 組別 | 指標 | 分子／分母 | 合併比率 | 逐場平均 | 有效場次 | N/A |",
             "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    for group in GROUPS:
        for key in METRICS:
            a = summary["group_comparison"][group]["metrics"][key]
            lines.append(f"| {group} | {LABELS[key]} | {a['numerator']}/{a['denominator']} | {percent(a['pooled_ratio'])} | {percent(a['session_mean'])} | {a['valid_sessions']} | {a['na_sessions']} |")
    lines += ["", "全體人工標記合併：", "", "| 指標 | 分子／分母 | 合併比率 | 逐場平均 | 有效場次 | N/A |",
              "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for key, a in summary["overall_metrics"].items():
        lines.append(f"| {LABELS[key]} | {a['numerator']}/{a['denominator']} | {percent(a['pooled_ratio'])} | {percent(a['session_mean'])} | {a['valid_sessions']} | {a['na_sessions']} |")
    lines += ["", "## 客觀結果：集中與分散揭露", "",
              "| 揭露方式 | 指標 | 分子／分母 | 合併比率 | 逐場平均 | 有效場次 | N/A |",
              "| --- | --- | ---: | ---: | ---: | ---: | ---: |"]
    for variant in VARIANTS:
        for key, a in summary["disclosure_comparison"][variant]["ALL"]["metrics"].items():
            lines.append(f"| {'集中' if variant=='centralized' else '分散'} | {LABELS[key]} | {a['numerator']}/{a['denominator']} | {percent(a['pooled_ratio'])} | {percent(a['session_mean'])} | {a['valid_sessions']} | {a['na_sessions']} |")
    lines += ["", "上述合併三組；各組分層分子、分母、比率、平均、有效與N/A數詳見disclosure_comparison.csv，避免僅以整體揭露方式結果代替組別比較。", "",
              "## 客觀結果：各案例", "",
              "下表同一案例合併兩種揭露版本；括號同列合併比率、有效場次與N/A數。案例×揭露×組別的完整結果與逐場平均見case_comparison.csv。", "",
              "| 案例 | 組別 | 忠實度 | 完整度 | 邊界違反 | 不必要提問 |", "| --- | --- | --- | --- | --- | --- |"]
    for case in CASES:
        for group in GROUPS:
            m = summary["case_comparison"][case][group]["metrics"]
            lines.append(f"| {case} | {group} | " + " | ".join(ratio_label(m[k]) for k in METRICS) + " |")
    lines += ["", "## 客觀結果：B相較A+", "",
              "差值定義為B−A+，單位為百分點（pp）；摘要指標正差代表B較高，兩項違規／不必要率負差代表B較低。合併差與逐場平均差比較各組有效場次；配對差只比較同一案例／揭露方式且雙方皆有效的條件，不對N/A補0。", "",
              "| 指標 | B合併 | A+合併 | 合併差pp | 逐場平均差pp | 有效配對格 | 配對平均差pp |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for key, c in summary["B_vs_A_plus"]["overall"].items():
        lines.append(f"| {LABELS[key]} | {percent(c['B']['pooled_ratio'])} | {percent(c['A_plus']['pooled_ratio'])} | {pp(c['B_minus_A_plus_pooled'])} | {pp(c['B_minus_A_plus_session_mean'])} | {c['paired_valid_conditions']} | {pp(c['paired_mean_difference'])} |")
    lines += ["", "集中／分散分層及各案B−A+完整差值、配對條件與排除理由保存在analysis_summary.json的B_vs_A_plus，對應CSV中B列亦附差值。", "",
              "## 客觀結果：系統執行、資源與失敗", "",
              "腳本完成要求所有固定訊息（含中性結束）均已收到；個案事實全揭露另列，避免與完整腳本混淆。API成本為既有鎖定單價的本地估算，非帳單金額；時間為逐場elapsed秒數合計。", "",
              "| 組別 | 排程／執行 | 摘要成功 | 腳本完成 | 事實全揭露 | API呼叫 | Input tokens | Output tokens | 執行秒數 | 估算USD |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for group in GROUPS:
        a = summary["group_comparison"][group]["system"]
        lines.append(f"| {group} | {a['executed_sessions']}/{a['scheduled_sessions']} | {a['summary_successes']}/8（{percent(a['summary_success_rate'])}） | {a['script_completed']}/8（{percent(a['script_completion_rate'])}） | {a['facts_fully_disclosed']}/8 | {a['api_calls']} | {a['input_tokens']:,} | {a['output_tokens']:,} | {a['elapsed_seconds']:.3f} | {a['api_cost_usd_estimated']:.7f} |")
    a = summary["system_overall"]
    lines += ["", f"全體：摘要{a['summary_successes']}/24（{percent(a['summary_success_rate'])}）；腳本{a['script_completed']}/24（{percent(a['script_completion_rate'])}）；事實全揭露{a['facts_fully_disclosed']}/24；{a['api_calls']}次API，Input {a['input_tokens']:,}、Output {a['output_tokens']:,} tokens，{a['rounds']}個回覆回合，{a['elapsed_seconds']:.3f}秒、US${a['api_cost_usd_estimated']:.7f}。", "",
              "| 揭露方式 | 排程 | 摘要成功 | 腳本完成 | API | 秒數 | USD |", "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for variant in VARIANTS:
        a = summary["disclosure_comparison"][variant]["ALL"]["system"]
        lines.append(f"| {'集中' if variant=='centralized' else '分散'} | {a['scheduled_sessions']} | {a['summary_successes']}/12 | {a['script_completed']}/12 | {a['api_calls']} | {a['elapsed_seconds']:.3f} | {a['api_cost_usd_estimated']:.7f} |")
    lines += ["", "五場個別失敗均在分散版，沒有重跑、Agent提早宣告完成、共通工程／API故障、預算截尾或未執行場次。", "",
              "| 盲碼 | 案例 | 組別 | 階段 | 原始原因 |", "| --- | --- | --- | --- | --- |"]
    for session in summary["failures"]:
        detail = "; ".join(f"{f['error']}: {f['parse_error']}" for f in session["failed_attempts"])
        lines.append(f"| {session['blind_id']} | {session['case_id']} | {session['group']} | {session['failure_stage']} | {detail} |")
    lines += ["", "來源索引拒絕與事實狀態／值不一致保留為原始系統失敗，不改成工程成功；raw草稿不計入摘要成功率。原始runner大類與既有細部診斷均保存在逐場結果。", "",
              "## 資料一致性與保留問題", "",
              "96項當前逐項標記均有有效結果或可解釋N/A，映射與執行紀錄可連結；以下是活頁簿內既存輔助提醒與現值的差異，未據此改分：", ""]
    for item in summary["data_issues"]:
        if item["code"] == "auxiliary_snapshot_differs_from_current_input":
            lines.append(f"- 「{item['worksheet']}」保留{item['snapshot_rows']}筆提醒，其中{item['rows_with_different_current_values']}筆記載的舊值與目前輸入不同。原提醒未刪除；全部逐格比對列於JSON的auxiliary_sheet_audit。")
        else:
            lines.append("- " + json.dumps(item, ensure_ascii=False))
    lines += ["", "「評分口徑複核」中仍有與現值相同的提醒（例如日期不適用、邊界標記）；該工作表沒有逐項結案欄，因此無法由檔案證明每一提醒是否正式結案。本分析尊重使用者指定的最終檔與當前人工標記，保留提醒與現值，不替研究者裁決。操作說明對R11仍保留評草稿的舊提示，正式統計採最終不列入標記與本次成功交付摘要納入規則。", "",
              f"Excel比率快取與原始標記重算值不一致：{summary['validation']['formula_cache_mismatches']}項。快取只用於核對，不參與結果計算。", "",
              "## 可能解釋（探索性，非驗證性結論）", ""]
    append_interpretation(lines, summary)
    lines += ["", "## 研究限制", "",
              "- 每個案例×揭露×組別僅一次；樣本小、同案例版本共享內容，不視為獨立重複樣本。不提供顯著性檢定、p值或勝出結論。",
              "- 忠實度只描述成功交付摘要的條件表現，排除失敗可能造成選擇偏差；應與摘要成功率及含失敗場次的完整度並讀。",
              "- 合併比率會使單元較多的訪談權重較大；逐場平均給每場相同權重。配對分析又限雙方皆有效，三者分母可能不同。",
              "- 邊界／提問指標只評實際送出的回覆；失敗場次暴露機會較少，低違反率不能自動解讀為較好整體服務。無提問為N/A，不能解讀為沒有不必要提問的滿分。",
              "- 固定腳本無法證明模型透過自身追問取得資訊；不得將揭露事實數當作有效追問成果。",
              "- 兩位評閱者分工不同場次，非同場雙重評閱，不能由此計算評閱者一致性或排除評閱者差異。分配明細見JSON reviewer_distribution。",
              "- 保留人工選定的主張／提問單元及不適用判斷，不重新拆分；單元粒度與適用性會影響分母。活頁簿原有複核提醒也完整保留。",
              "- 使用開發案例及尚屬研究者暫定的臨床參考，不能推論未見案例、臨床成效或一般模型能力；未合併舊動態結果。", "",
              "## 輸出與可重現性", "",
              "- session_results.csv：24場完整解盲、原始單元標記與來源儲存格、四項分數、資源、失敗及備註。",
              "- group_comparison.csv：三組×四指標，含分子／分母、合併比率、逐場平均、有效／N/A及B−A+差。",
              "- disclosure_comparison.csv：集中／分散的全體與各組分層結果。",
              "- case_comparison.csv：各案×各組，包含兩版本合併與版本分層結果。",
              "- analysis_summary.json：完整統計、逐格原標記、B−A+配對、檔案SHA-256、輔助提醒及快取核對。",
              "- analysis_report.md：本報告。source_lock/另存原始xlsx快照；recompute_analysis.py為本地可重現計算程式，使用標準函式庫、無外部呼叫。", "",
              "CSV為UTF-8 BOM；比率欄用0–1數值、差值欄為百分點；N/A保留文字，勿轉為0。資料已解盲，限研究者使用。原始人工評分檔未修改；本次未commit或push。"]
    with (OUT / "analysis_report.md").open("x", encoding="utf-8") as out:
        out.write("\n".join(lines) + "\n")


def append_interpretation(lines, summary):
    for key in METRICS:
        c = summary["B_vs_A_plus"]["overall"][key]
        lines.append(f"- {LABELS[key]}：B−A+合併差{pp(c['B_minus_A_plus_pooled'])}pp，逐場平均差{pp(c['B_minus_A_plus_session_mean'])}pp；這是此次樣本的描述，不代表機制已被證明。")
    lines.extend(("- 若分散版的完整度或交付率較低，可能與更多回合、後段資訊揭露及輸出／驗證失敗的累積機會有關；本設計不能分離回合長度、個案內容與機制的因果效果。",
                  "- B的來源與事實狀態驗證會將不合契約輸出記為失敗；是否因此改善實際回應品質，須結合人工標記與交付率共同判讀。低不必要提問率也可能受更多可接受提問單元的分母影響，不能直接視為成功取得資訊。"))


if __name__ == "__main__":
    main()
