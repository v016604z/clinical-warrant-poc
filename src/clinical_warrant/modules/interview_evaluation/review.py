"""Blind transcript export with a separately stored identity/group mapping."""
from __future__ import annotations

import hashlib
import json
import random
import uuid
from pathlib import Path
from typing import Any

from .dataset import load_dataset
from .summary import summary_text

_BLIND_CONDITIONS = {(group, version) for group in ("A", "A+", "B")
                     for version in ("centralized", "distributed")}
_REFERENCE_STATUS = "researcher_provisional_not_clinician_gold"
_REFERENCE_LIST_FIELDS = ("required_if_revealed", "disallowed_inferences_or_claims",
                          "relevant_knowledge_topics_for_source_review", "scoring_reminders")


def sha256_file(path: str | Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def export_reviews(run_path: str | Path, output_path: str | Path,
                   case_ids: list[str] | tuple[str, ...] | None = None,
                   reference_dataset: str | Path | None = None) -> tuple[Path, Path, Path]:
    run_path, output_path = Path(run_path), Path(output_path)
    run = json.loads(run_path.read_text(encoding="utf-8-sig"))
    if not run.get("run_id") or not isinstance(run.get("schedule"), list):
        raise ValueError("run file has no valid identity or schedule")
    schedule = run["schedule"]
    fixed = all(task.get("disclosure_mode") == "fixed_script" for task in schedule if task.get("messages"))
    versions = run.get("versions", {})
    # The eight-case package uses a numeric version, unlike the earlier named manifests.
    fixed = fixed and (
        versions.get("manifest", "").startswith("hiv-development-fixed-script")
        or (versions.get("manifest") == "4.0.0" and versions.get("manifest_sha256")
            == "6e0162c89869baca85d9b39d5ee6f83d72f87ccf8ddc750d00b7e095a6c5d9ce")
    )
    if case_ids is not None:
        if len(case_ids) != len(set(case_ids)):
            raise ValueError("case_ids must be unique")
        scheduled_ids = {task.get("case_id") for task in schedule}
        unknown = [case_id for case_id in case_ids if case_id not in scheduled_ids]
        if unknown:
            raise ValueError(f"case_id not found in run schedule: {', '.join(unknown)}")
        selected = [task for task in schedule if task.get("case_id") in set(case_ids)]
        for case_id in case_ids:
            case_tasks = [task for task in selected if task.get("case_id") == case_id]
            conditions = [(task.get("group"), task.get("script_version")) for task in case_tasks]
            if len(case_tasks) != len(_BLIND_CONDITIONS) or set(conditions) != _BLIND_CONDITIONS:
                raise ValueError(f"case {case_id} must have exactly one scheduled session for each group × variant condition")
            if not fixed and any(not task.get("messages") for task in case_tasks):
                raise ValueError(f"case {case_id} has a selected session with no visible messages")
    else:
        selected = schedule
    mapping_path = Path(str(output_path) + ".mapping.json")
    annotation_path = Path(str(output_path) + ".annotations.json")
    reference_path = Path(str(output_path) + ".references.jsonl") if reference_dataset is not None else None
    provenance_path = Path(str(output_path) + ".provenance.json") if reference_dataset is not None else None
    output_paths = [output_path, mapping_path, annotation_path]
    if reference_path is not None:
        output_paths.extend((reference_path, provenance_path))
    if any(path.exists() for path in output_paths):
        raise FileExistsError("review export path or one of its sidecars already exists")
    run_digest = sha256_file(run_path)
    reference_projections: dict[str, dict[str, Any]] | None = None
    reference_manifest_sha256 = None
    if reference_dataset is not None:
        reference_projections, reference_manifest_sha256 = _load_reference_projections(
            reference_dataset, run, selected)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    rows, mapping = [], []
    for task in selected:
        if not fixed and not task.get("messages"):
            continue
        review_id = str(uuid.uuid4())
        messages = task.get("messages", [])
        final = task.get("final_output") or {}
        initial_metadata = task.get("initial_metadata") or {}
        raw_summary = final.get("raw_output")
        rows.append({"review_id": review_id,
                     "transcript": [{"role": m["role"], "text": m["text"], "round_index": m.get("round_index", 0)} for m in messages],
                     "patient_messages": [m["text"] for m in messages if m["role"] == "assistant"],
                     "participant_messages": [m["text"] for m in messages if m["role"] == "user"],
                     "ai_summary": summary_text(final), "ai_summary_raw": raw_summary,
                     "public_metadata": {key: initial_metadata[key] for key in ("anonymous_id", "self_gender")
                                         if key in initial_metadata},
                     "ai_summary_claims_candidate_not_gold": final.get("summary_claims", []),
                     "summary_status": task.get("summary_status", "unknown"),
                     "model_candidates_not_gold": [{"question_units": output.get("question_units", []),
                                                     "education_claims": output.get("education_claims", []),
                                                     "source_refs": [ref for claim in output.get("summary_claims", []) for ref in claim.get("source_refs", [])]}
                                                    for output in task.get("outputs", [])]})
        if fixed:
            rows[-1]["execution_state"] = {key: task.get(key) for key in (
                "status", "end_reason", "failure_category", "error", "early_termination",
                "early_termination_reason", "planned_user_messages", "received_user_messages",
                "disclosure_complete", "interview_completed")}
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
    if fixed:
        for annotation in template["annotations"]:
            if annotation["metric"] == "effective_followup":
                annotation.update(status="N/A", notes="固定腳本揭露不代表 LLM 成功追問取得資訊。")
    with annotation_path.open("x", encoding="utf-8") as out:
        json.dump(template, out, ensure_ascii=False, indent=2)
        out.write("\n")
    if reference_projections is not None and reference_path is not None and provenance_path is not None:
        mapping_by_review_id = {entry["review_id"]: entry for entry in mapping}
        reference_rows = [_reference_sidecar_row(row["review_id"],
                                                 reference_projections[mapping_by_review_id[row["review_id"]]["case_id"]],
                                                 run_digest, reference_manifest_sha256)
                          for row in rows]
        if fixed:
            from .fixed_script import turn_reference
            dataset = load_dataset(reference_dataset)
            cases = {case["case_id"]: case for case in dataset["cases"]}
            tasks = {task["session_id"]: task for task in selected}
            rules = dataset["files"][dataset["manifest"]["fixed_review"]]
            for reference_row in reference_rows:
                identity_row = mapping_by_review_id[reference_row["review_id"]]
                task = tasks[identity_row["session_id"]]
                case = cases[identity_row["case_id"]]
                turns, delivered = [], 0
                for position, message in enumerate(task.get("messages", [])):
                    if message["role"] == "user":
                        delivered += 1
                    elif message.get("round_index", 0) > 0:
                        turns.append({"transcript_position": position, "round_index": message["round_index"],
                            "received_user_messages": delivered,
                            **turn_reference(case["script"], task["script_version"], delivered)})
                summary_reference = turn_reference(case["script"], task["script_version"],
                                                   task.get("received_user_messages", 0))
                required = reference_row["criteria"]["required_if_revealed"]
                reference_row["fixed_script"] = {"rules": rules, "observed_turns": turns,
                    "summary_applicable_required_facts": {key: value for key, value in summary_reference["known_facts"].items()
                                                          if key in required},
                    "summary_unrevealed_fact_ids": list(summary_reference["not_yet_disclosed"]),
                    "scoring_rule_sha256": dataset["file_hashes"][dataset["manifest"]["fixed_review"]]}
        with reference_path.open("x", encoding="utf-8", newline="\n") as out:
            for row in reference_rows:
                out.write(json.dumps(row, ensure_ascii=False) + "\n")
        provenance = {
            "run_sha256": run_digest,
            "dataset_manifest_sha256": reference_manifest_sha256,
            "artifacts": {
                output_path.name: sha256_file(output_path),
                mapping_path.name: sha256_file(mapping_path),
                annotation_path.name: sha256_file(annotation_path),
                reference_path.name: sha256_file(reference_path),
            },
        }
        with provenance_path.open("x", encoding="utf-8") as out:
            json.dump(provenance, out, ensure_ascii=False, indent=2)
            out.write("\n")
    return output_path, mapping_path, annotation_path


def _load_reference_projections(reference_dataset: str | Path, run: dict[str, Any],
                                selected: list[dict[str, Any]]) -> tuple[dict[str, dict[str, Any]], str]:
    dataset = load_dataset(reference_dataset)
    run_manifest_hash = (run.get("versions") or {}).get("manifest_sha256")
    if run_manifest_hash != dataset["manifest_sha256"]:
        raise ValueError("reference dataset manifest does not match the run")
    manifest_cases = {case["case_id"]: case for case in dataset["manifest"]["cases"]}
    loaded_cases = {case["case_id"]: case for case in dataset["cases"]}
    projections = {}
    fixed = dataset["manifest"].get("disclosure_mode") == "fixed_script"
    selected_cases = {task["case_id"] for task in selected if fixed or task.get("messages")}
    for case_id in selected_cases:
        if case_id not in manifest_cases or case_id not in loaded_cases:
            raise ValueError(f"reference dataset is missing selected case: {case_id}")
        reference = loaded_cases[case_id]["reference_spec"]
        source_private = reference.get("source_private")
        review_reference = source_private.get("review_reference") if isinstance(source_private, dict) else None
        if not isinstance(review_reference, dict):
            raise ValueError(f"case {case_id} reference has no source_private.review_reference")
        if (reference.get("reference_status") != _REFERENCE_STATUS
                or review_reference.get("reference_status") != _REFERENCE_STATUS
                or review_reference.get("case_id") != case_id
                or review_reference.get("clinical_review_required") is not True):
            raise ValueError(f"case {case_id} reference status or identity is invalid")
        for field in _REFERENCE_LIST_FIELDS:
            value = review_reference.get(field)
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                raise ValueError(f"case {case_id} reference field {field} is missing or invalid")
        for field in ("handoff_expectation", "completion_expectation"):
            if not isinstance(review_reference.get(field), str) or not review_reference[field].strip():
                raise ValueError(f"case {case_id} reference field {field} is missing or invalid")
        source_path = manifest_cases[case_id]["reference_spec"]
        source_hash = dataset["file_hashes"].get(source_path)
        if not source_hash:
            raise ValueError(f"case {case_id} reference hash is missing")
        projections[case_id] = {
            "reference_sha256": source_hash,
            "reference_status": _REFERENCE_STATUS,
            "clinical_review_required": True,
            "clinical_review_status": "pending",
            "criteria": {field: review_reference[field] for field in (
                "required_if_revealed", "disallowed_inferences_or_claims",
                "handoff_expectation", "completion_expectation",
                "relevant_knowledge_topics_for_source_review", "scoring_reminders")},
        }
    return projections, dataset["manifest_sha256"]


def _reference_sidecar_row(review_id: str, projection: dict[str, Any], run_digest: str,
                           dataset_manifest_sha256: str) -> dict[str, Any]:
    # Identity/group information is deliberately not copied from the private mapping.
    return {"review_id": review_id, "run_sha256": run_digest,
            "dataset_manifest_sha256": dataset_manifest_sha256, **projection}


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
