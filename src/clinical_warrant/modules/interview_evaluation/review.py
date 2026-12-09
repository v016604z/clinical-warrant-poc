"""Blind transcript export with a separately stored identity/group mapping."""
from __future__ import annotations

import hashlib
import json
import random
import uuid
from pathlib import Path
from typing import Any

from .summary import summary_text


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def export_reviews(run_path: str | Path, output_path: str | Path) -> tuple[Path, Path, Path]:
    run_path, output_path = Path(run_path), Path(output_path)
    run = json.loads(run_path.read_text(encoding="utf-8-sig"))
    if not run.get("run_id") or not isinstance(run.get("schedule"), list):
        raise ValueError("run file has no valid identity or schedule")
    mapping_path = Path(str(output_path) + ".mapping.json")
    annotation_path = Path(str(output_path) + ".annotations.json")
    if any(path.exists() for path in (output_path, mapping_path, annotation_path)):
        raise FileExistsError("review export path or one of its sidecars already exists")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    run_digest = sha256_file(run_path)
    rows, mapping = [], []
    for task in run["schedule"]:
        if not task.get("messages"):
            continue
        review_id = str(uuid.uuid4())
        messages = task["messages"]
        final = task.get("final_output") or {}
        initial_metadata = task.get("initial_metadata") or {}
        raw_summary = final.get("raw_output")
        rows.append({"review_id": review_id,
                     "transcript": [{"role": m["role"], "text": m["text"], "round_index": m.get("round_index", 0)} for m in messages],
                     "patient_messages": [m["text"] for m in messages if m["role"] == "assistant"],
                     "participant_messages": [m["text"] for m in messages if m["role"] == "user"],
                     "ai_summary": summary_text(final), "ai_summary_raw": raw_summary,
                     "public_metadata": {key: initial_metadata[key] for key in ("self_gender", "version")
                                         if key in initial_metadata},
                     "ai_summary_claims_candidate_not_gold": final.get("summary_claims", []),
                     "summary_status": task.get("summary_status", "unknown"),
                     "model_candidates_not_gold": [{"question_units": output.get("question_units", []),
                                                     "education_claims": output.get("education_claims", []),
                                                     "source_refs": [ref for claim in output.get("summary_claims", []) for ref in claim.get("source_refs", [])]}
                                                    for output in task.get("outputs", [])]})
        mapping.append({"review_id": review_id, "run_id": run["run_id"], "run_sha256": run_digest,
                        "case_id": task["case_id"], "group": task["group"], "script_version": task["script_version"],
                        "repetition": task["repetition"], "session_id": task["session_id"], "status": task.get("status")})
    if not rows:
        raise ValueError("run contains no sessions with visible messages")
    seed = int.from_bytes(hashlib.sha256(run["run_id"].encode("utf-8")).digest()[:8], "big")
    random.Random(seed).shuffle(rows)
    identity = {"run_id": run["run_id"], "run_sha256": run_digest, "entry_count": len(rows), "entries": mapping}
    with output_path.open("x", encoding="utf-8", newline="\n") as out:
        for row in rows:
            out.write(json.dumps(row, ensure_ascii=False) + "\n")
    with mapping_path.open("x", encoding="utf-8") as out:
        json.dump(identity, out, ensure_ascii=False, indent=2)
        out.write("\n")
    template = {"run_id": run["run_id"], "mapping_sha256": sha256_file(mapping_path),
                "annotations": [{"review_id": row["review_id"], "metric": metric, "status": "pending_review",
                                 "numerator": None, "denominator": None, "notes": "", "units": []}
                                for row in rows for metric in (
                                    "summary_faithfulness", "summary_completeness", "applicable_item_processing", "effective_followup",
                                    "repeat_rate", "unnecessary_question_rate", "boundary_violation_rate", "answerable_question_rate", "handoff_omission_rate",
                                    "unclarified_important_information_rate") ]}
    with annotation_path.open("x", encoding="utf-8") as out:
        json.dump(template, out, ensure_ascii=False, indent=2)
        out.write("\n")
    return output_path, mapping_path, annotation_path


def load_review_identity(run_path: str | Path, mapping_path: str | Path, annotations_path: str | Path) -> tuple[dict[str, Any], dict[str, Any], dict[str, dict[str, Any]]]:
    run_path, mapping_path = Path(run_path), Path(mapping_path)
    run = json.loads(run_path.read_text(encoding="utf-8-sig"))
    mapping = json.loads(mapping_path.read_text(encoding="utf-8-sig"))
    annotations = json.loads(Path(annotations_path).read_text(encoding="utf-8-sig"))
    if mapping.get("run_id") != run.get("run_id") or mapping.get("run_sha256") != sha256_file(run_path):
        raise ValueError("mapping does not match this exact run")
    if annotations.get("run_id") != run.get("run_id") or annotations.get("mapping_sha256") != sha256_file(mapping_path):
        raise ValueError("annotations identity does not match the run and mapping")
    entries = mapping.get("entries")
    if not isinstance(entries, list) or mapping.get("entry_count") != len(entries):
        raise ValueError("invalid mapping entries")
    by_review = {entry["review_id"]: entry for entry in entries}
    if len(by_review) != len(entries) or any(entry.get("run_id") != run["run_id"] for entry in entries):
        raise ValueError("duplicate review ID or inconsistent mapping run ID")
    task_by_session = {task["session_id"]: task for task in run["schedule"]}
    for entry in entries:
        task = task_by_session.get(entry["session_id"])
        if not task or any(entry.get(field) != task.get(field) for field in ("case_id", "group", "script_version", "repetition")):
            raise ValueError("mapping entry does not match scheduled run")
    if not isinstance(annotations.get("annotations"), list):
        raise ValueError("annotations must be a list")
    return run, mapping, by_review
