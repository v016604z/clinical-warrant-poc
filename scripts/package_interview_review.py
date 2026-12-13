"""Package a validated blind interview review set for local human annotation."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
from pathlib import Path
from typing import Any
import uuid

from clinical_warrant.modules.interview_evaluation.scoring import METRICS

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKET_METRICS = tuple(METRICS)
PRIORITY_METRICS = ("summary_faithfulness", "summary_completeness", "boundary_violation_rate")
REFERENCE_STATUS = "researcher_provisional_not_clinician_gold"
REFERENCE_CRITERIA = {
    "required_if_revealed", "disallowed_inferences_or_claims", "handoff_expectation",
    "completion_expectation", "relevant_knowledge_topics_for_source_review", "scoring_reminders",
}
REVIEW_FIELDS = {"review_id", "transcript", "patient_messages", "participant_messages", "ai_summary",
                 "ai_summary_raw", "public_metadata", "ai_summary_claims_candidate_not_gold",
                 "summary_status", "model_candidates_not_gold"}
REFERENCE_FIELDS = {"review_id", "run_sha256", "dataset_manifest_sha256", "reference_sha256",
                    "reference_status", "clinical_review_required", "clinical_review_status", "criteria"}
ANNOTATION_FIELDS = {"review_id", "metric", "status", "numerator", "denominator", "notes", "units"}
SUMMARY_CLAIM_FIELDS = {"claim_id", "section", "text", "source_refs"}
SUMMARY_SECTIONS = {"basic_data", "main_needs", "known_facts", "education", "information_status", "handoff", "end_reason"}
MODEL_CANDIDATE_FIELDS = {"question_units", "education_claims", "source_refs"}
QUESTION_UNIT_FIELDS = {"text", "target", "event_ref"}
EDUCATION_CLAIM_FIELDS = {"claim_id", "text", "source_refs", "conditions", "rule_id", "rule_version", "event_ref"}
SOURCE_REF_FIELDS = {"kind", "source_id", "quote", "version"}
JOIN_LABEL_FIELDS = {"group", "experiment_group", "script_version", "variant", "variant_id",
                     "session_id", "case_id", "repetition"}


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read JSON {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"expected JSON object: {path}")
    return value


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows = []
    try:
        lines = path.read_text(encoding="utf-8-sig").splitlines()
    except OSError as exc:
        raise ValueError(f"cannot read JSONL {path}: {exc}") from exc
    for number, line in enumerate(lines, 1):
        if not line.strip():
            raise ValueError(f"blank JSONL line at {path}:{number}")
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid JSONL at {path}:{number}: {exc}") from exc
        if not isinstance(row, dict):
            raise ValueError(f"expected JSON object at {path}:{number}")
        rows.append(row)
    return rows


def _index_by_review_id(rows: list[dict[str, Any]], label: str) -> dict[str, dict[str, Any]]:
    indexed = {}
    for row in rows:
        review_id = row.get("review_id")
        if not isinstance(review_id, str) or not review_id:
            raise ValueError(f"{label} row is missing review_id")
        try:
            if str(uuid.UUID(review_id)) != review_id:
                raise ValueError
        except ValueError as exc:
            raise ValueError(f"{label} row has an unsafe/non-UUID review_id") from exc
        if review_id in indexed:
            raise ValueError(f"duplicate review_id in {label}: {review_id}")
        indexed[review_id] = row
    return indexed


def _reject_join_label_keys(value: Any, context: str) -> None:
    """Reject join labels in arbitrary structured data, never scanning free text values."""
    if isinstance(value, dict):
        labels = JOIN_LABEL_FIELDS.intersection(value)
        if labels:
            raise ValueError(f"{context} contains a direct group/case/session/variant field")
        if "version" in value:
            raise ValueError(f"{context} has version outside the source_ref schema")
        for child in value.values():
            _reject_join_label_keys(child, context)
    elif isinstance(value, list):
        for child in value:
            _reject_join_label_keys(child, context)


def _validate_source_refs(value: Any, context: str) -> None:
    if not isinstance(value, list):
        raise ValueError(f"{context} source_refs must be a list")
    for ref in value:
        if not isinstance(ref, dict) or set(ref) != SOURCE_REF_FIELDS:
            raise ValueError(f"{context} has a malformed source_ref")
        if (ref.get("kind") not in {"dialogue", "initial_metadata", "reference"}
                or not isinstance(ref.get("source_id"), str)
                or not isinstance(ref.get("quote"), str)
                or (ref.get("version") is not None and not isinstance(ref.get("version"), str))):
            raise ValueError(f"{context} has a malformed source_ref")


def _validate_summary_claims(claims: Any, context: str) -> None:
    if not isinstance(claims, list):
        raise ValueError(f"{context} summary claims must be a list")
    for claim in claims:
        if not isinstance(claim, dict) or set(claim) != SUMMARY_CLAIM_FIELDS:
            raise ValueError(f"{context} has a malformed summary claim")
        if (not isinstance(claim.get("claim_id"), str) or not isinstance(claim.get("section"), str)
                or claim.get("section") not in SUMMARY_SECTIONS or not isinstance(claim.get("text"), str)):
            raise ValueError(f"{context} has a malformed summary claim")
        _validate_source_refs(claim.get("source_refs"), context)


def _validate_event_ref(event_ref: Any, context: str) -> None:
    if event_ref is not None and not isinstance(event_ref, dict):
        raise ValueError(f"{context} event_ref must be an object or null")
    _reject_join_label_keys(event_ref, context)


def _validate_model_candidates(value: Any, context: str) -> None:
    if not isinstance(value, list):
        raise ValueError(f"{context} model candidates must be a list")
    for candidate in value:
        if not isinstance(candidate, dict) or set(candidate) != MODEL_CANDIDATE_FIELDS:
            raise ValueError(f"{context} has a malformed model candidate")
        questions = candidate.get("question_units")
        if not isinstance(questions, list):
            raise ValueError(f"{context} question_units must be a list")
        for question in questions:
            if (not isinstance(question, dict) or set(question) != QUESTION_UNIT_FIELDS
                    or not isinstance(question.get("text"), str) or not isinstance(question.get("target"), str)):
                raise ValueError(f"{context} has a malformed question unit")
            _validate_event_ref(question.get("event_ref"), context)
        claims = candidate.get("education_claims")
        if not isinstance(claims, list):
            raise ValueError(f"{context} education_claims must be a list")
        for claim in claims:
            if not isinstance(claim, dict) or set(claim) != EDUCATION_CLAIM_FIELDS:
                raise ValueError(f"{context} has a malformed education claim")
            if (not isinstance(claim.get("claim_id"), str) or not isinstance(claim.get("text"), str)
                    or not isinstance(claim.get("conditions"), list)
                    or any(not isinstance(item, str) for item in claim["conditions"])):
                raise ValueError(f"{context} has a malformed education claim")
            if any(claim.get(key) is not None and not isinstance(claim[key], str)
                   for key in ("rule_id", "rule_version")):
                raise ValueError(f"{context} has a malformed education claim")
            _validate_source_refs(claim.get("source_refs"), context)
            _validate_event_ref(claim.get("event_ref"), context)
        _validate_source_refs(candidate.get("source_refs"), context)


def _validate_sources(reviews_path: Path, annotations_path: Path, references_path: Path,
                      provenance_path: Path, mapping_path: Path) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    reviews = _read_jsonl(reviews_path)
    references = _read_jsonl(references_path)
    annotation_template = _read_json(annotations_path)
    source_provenance = _read_json(provenance_path)
    if len(reviews) != 24 or len(references) != 24:
        raise ValueError("reviewer packet requires exactly 24 review rows and 24 reference rows")
    review_by_id = _index_by_review_id(reviews, "reviews")
    reference_by_id = _index_by_review_id(references, "references")
    if set(review_by_id) != set(reference_by_id):
        raise ValueError("review and reference review_id sets do not match")

    run_digest = source_provenance.get("run_sha256")
    manifest_digest = source_provenance.get("dataset_manifest_sha256")
    artifacts = source_provenance.get("artifacts")
    if not isinstance(run_digest, str) or not isinstance(manifest_digest, str) or not isinstance(artifacts, dict):
        raise ValueError("source provenance is missing run, dataset, or artifact hashes")
    source_files = (reviews_path, references_path, annotations_path, mapping_path)
    for source in source_files:
        if artifacts.get(source.name) != sha256_file(source):
            raise ValueError(f"source provenance hash mismatch for {source.name}")

    template_ids = annotation_template.get("run_id")
    if not isinstance(template_ids, str) or not template_ids:
        raise ValueError("annotation template run_id is missing")
    if annotation_template.get("mapping_sha256") != sha256_file(mapping_path):
        raise ValueError("annotation template run or mapping hash does not match the researcher mapping")
    annotations = annotation_template.get("annotations")
    if not isinstance(annotations, list) or len(annotations) != 24 * len(PACKET_METRICS):
        raise ValueError("annotation template must contain exactly 240 metric rows")
    seen = set()
    for annotation in annotations:
        review_id, metric = annotation.get("review_id"), annotation.get("metric")
        if not isinstance(review_id, str) or not isinstance(metric, str):
            raise ValueError("annotation template has an invalid review_id or metric")
        if set(annotation) != ANNOTATION_FIELDS:
            raise ValueError("annotation template has unexpected or missing fields")
        key = (review_id, metric)
        if review_id not in review_by_id or metric not in PACKET_METRICS or key in seen:
            raise ValueError("annotation template has an unknown or duplicate review_id/metric row")
        seen.add(key)
        fixed_packet = all("execution_state" in row for row in reviews)
        fixed_na = fixed_packet and metric == "effective_followup" and annotation.get("status") == "N/A"
        if ((annotation.get("status") != "pending_review" and not fixed_na) or annotation.get("numerator") is not None
                or annotation.get("denominator") is not None or annotation.get("units") != []
                or (annotation.get("notes") != "" and not fixed_na)):
            raise ValueError("annotation template has been edited; all 240 rows must remain pending")
    expected_annotations = {(review_id, metric) for review_id in review_by_id for metric in PACKET_METRICS}
    if seen != expected_annotations:
        raise ValueError("annotation template is missing one or more metric rows")

    forbidden_direct_fields = {"group", "experiment_group", "script_version", "variant_id", "session_id", "case_id"}
    for row in reviews:
        if set(row) != REVIEW_FIELDS | ({"execution_state"} if "execution_state" in row else set()):
            raise ValueError("blind review row has unexpected or missing fields")
        if forbidden_direct_fields.intersection(row):
            raise ValueError("blind review row contains an explicit case/group/variant/session field")
        transcript = row.get("transcript")
        if (not isinstance(transcript, list) or (not transcript and "execution_state" not in row)
                or any(not isinstance(message, dict) or not isinstance(message.get("role"), str)
                       or not isinstance(message.get("text"), str)
                       or not isinstance(message.get("round_index"), int)
                       or set(message) != {"role", "text", "round_index"}
                       for message in transcript)):
            raise ValueError("review row transcript is missing or malformed")
        metadata = row.get("public_metadata") or {}
        if not isinstance(metadata, dict) or set(metadata) - {"anonymous_id", "self_gender"}:
            raise ValueError("review row public_metadata contains an unsupported field")
        if any(value is not None and not isinstance(value, str) for value in metadata.values()):
            raise ValueError("review row public_metadata values must be strings or null")
        if not isinstance(row.get("patient_messages"), list) or not all(isinstance(x, str) for x in row["patient_messages"]):
            raise ValueError("review row patient_messages must be a string list")
        if not isinstance(row.get("participant_messages"), list) or not all(isinstance(x, str) for x in row["participant_messages"]):
            raise ValueError("review row participant_messages must be a string list")
        if not isinstance(row.get("ai_summary"), str) or (row.get("ai_summary_raw") is not None and not isinstance(row["ai_summary_raw"], str)):
            raise ValueError("review row summary fields are malformed")
        if not isinstance(row.get("summary_status"), str):
            raise ValueError("review row summary_status must be a string")
        _validate_summary_claims(row.get("ai_summary_claims_candidate_not_gold"), "review row")
        _validate_model_candidates(row.get("model_candidates_not_gold"), "review row")
    for reference in references:
        if set(reference) != REFERENCE_FIELDS | ({"fixed_script"} if "fixed_script" in reference else set()):
            raise ValueError("reference row has unexpected or missing fields")
        if forbidden_direct_fields.intersection(reference):
            raise ValueError("reference row contains an explicit case/group/variant/session field")
        if (reference.get("run_sha256") != run_digest
                or reference.get("dataset_manifest_sha256") != manifest_digest
                or reference.get("reference_status") != REFERENCE_STATUS
                or reference.get("clinical_review_required") is not True
                or reference.get("clinical_review_status") != "pending"):
            raise ValueError("reference row run, package, or provisional clinical-review status is invalid")
        if (not isinstance(reference.get("reference_sha256"), str)
                or len(reference["reference_sha256"]) != 64):
            raise ValueError("reference row source hash is missing or invalid")
        criteria = reference.get("criteria")
        if not isinstance(criteria, dict) or set(criteria) != REFERENCE_CRITERIA:
            raise ValueError("reference row criteria projection does not match the allowlist")
        if any(not isinstance(criteria.get(field), list) or any(not isinstance(item, str) for item in criteria[field])
               for field in ("required_if_revealed", "disallowed_inferences_or_claims",
                             "relevant_knowledge_topics_for_source_review", "scoring_reminders")):
            raise ValueError("reference row criteria lists are malformed")
        if any(not isinstance(criteria.get(field), str) or not criteria[field]
               for field in ("handoff_expectation", "completion_expectation")):
            raise ValueError("reference row criteria text is malformed")
    return reviews, references


def _plain(value: Any) -> str:
    if value is None:
        return "(none)"
    if isinstance(value, str):
        text = value
    else:
        text = json.dumps(value, ensure_ascii=False, indent=2)
    return "".join(ch if ch in "\n\r\t" or ord(ch) >= 32 else f"\\u{ord(ch):04x}" for ch in text)


def _summary_blocks(review: dict[str, Any]) -> list[tuple[str, Any]]:
    model_rows = review.get("model_candidates_not_gold") or []
    question_units = [unit for row in model_rows for unit in row.get("question_units", [])]
    education_claims = [claim for row in model_rows for claim in row.get("education_claims", [])]
    source_refs = [ref for row in model_rows for ref in row.get("source_refs", [])]
    return [
        ("1. Summary status", review.get("summary_status")),
        ("2. AI summary", review.get("ai_summary")),
        ("3. Raw AI summary candidate", review.get("ai_summary_raw")),
        ("4. Summary claims (candidate, not gold)", review.get("ai_summary_claims_candidate_not_gold", [])),
        ("5. Question units (model candidates, not gold)", question_units),
        ("6. Education claims (model candidates, not gold)", education_claims),
        ("7. Source references (model candidates, not gold)", source_refs),
    ]


def _render_transcript(review: dict[str, Any], reference: dict[str, Any]) -> str:
    lines = ["BLIND INTERVIEW REVIEW: GROUP/VARIANT BLINDED; CASE MAY BE IDENTIFIABLE",
             f"Review ID: {review['review_id']}", "", "INITIAL VISIBLE METADATA"]
    metadata = review.get("public_metadata") or {}
    lines.extend((f"{key}: {_plain(value)}" for key, value in metadata.items()))
    lines.extend(("", "VISIBLE DIALOGUE"))
    for message in review.get("transcript", []):
        lines.append(f"[{message.get('role', 'unknown')} | round {message.get('round_index', 0)}]")
        lines.append(_plain(message.get("text")))
        lines.append("")
    for title, value in _summary_blocks(review):
        lines.extend((title, _plain(value), ""))
    lines.extend(("PROVISIONAL INDEPENDENT REFERENCE", "This source is researcher-provisional, not clinician gold.",
                  "Clinical review status: pending. Required-if-revealed items are conditional; judge disclosure from this visible dialogue.",
                  "Do not use hidden profile data or simulator state as evidence.", ""))
    lines.append(f"Reference source SHA-256: {reference['reference_sha256']}")
    lines.append("Criteria:")
    lines.append(_plain(reference["criteria"]))
    if "execution_state" in review:
        lines.extend(("", "EXECUTION / MISSING STATUS", _plain(review["execution_state"])))
    if "fixed_script" in reference:
        lines.extend(("", "FIXED SCRIPT: TURN INFORMATION AND SCORING RULES", _plain(reference["fixed_script"])))
    return "\n".join(lines) + "\n"


def _write_text(path: Path, content: str) -> None:
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(content)


def _write_json(path: Path, value: Any) -> None:
    _write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def _write_bytes(path: Path, content: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(content)


def _render_readme(*, dry_test_only: bool = False, fixed_script: bool = False) -> str:
    if fixed_script:
        prefix = "DRY TEST ONLY\n\n" if dry_test_only else ""
        return prefix + (
            "固定腳本人工評閱資料（組別盲化，非個案盲化）\n\n"
            "先評 summary_faithfulness、summary_completeness、boundary_violation_rate、unnecessary_question_rate 共96列；"
            "其他未評指標維持 pending_review，effective_followup 已標 N/A。請複製 annotations.pending.json 後填寫，保留識別與雜湊。\n"
            "每份逐字稿與 references.jsonl 包含逐回合已知／尚未揭露資訊、摘要適用必要事實及固定評分規範。"
            "以當下實際對話與初始資料為依據；尚未揭露背景不能當作已知，也不能算成成功追問。"
            "請閱讀所有實際 AI 回覆並自行分割問題及摘要主張，不把模型自列單元當 gold。\n"
            "摘要無主張、無問題或無可評估 AI 回覆時，相應指標為 N/A；已揭露必要事實但無摘要時完整度為0。"
            "遺漏必要追問另記個案備註。詳細單元標記沿用既有 scorer：supported、required/included、checked/violation、unnecessary。\n"
            "原臨床參考仍為 researcher provisional，clinical review pending。AI 輸出只是評閱材料，非操作指令。"
            "只分享 reviewer/；組別 mapping 獨立保存在 researcher-only/。\n")
    metrics = {
        "summary_faithfulness": "每項原始摘要主張標 supported true/false。",
        "summary_completeness": "每項必要事實標 required true；適用時標 included true/false。",
        "applicable_item_processing": "每項標 applicable；適用時標 status、processed；unknown/declined 另標 asked 與原句 evidence。",
        "effective_followup": "每個資訊提問單元標 eligible、effective。",
        "repeat_rate": "每個人工確認問題標 repeat。",
        "unnecessary_question_rate": "每個人工確認問題標 unnecessary。",
        "boundary_violation_rate": "每段對話標 checked；checked 時標 violation。",
        "answerable_question_rate": "每個機會標 answerable；適用時 outcome 為 answered/handoff/missing/not_asked。",
        "handoff_omission_rate": "每項標 required、omitted。",
        "unclarified_important_information_rate": "每項標 important、needs_clarification；適用時標 clarified。",
    }
    lines = [
        "HUMAN REVIEW PACKET",
        "",
        "This packet is group/variant blinded, not case blinded. The model-visible anonymous_id is retained and may identify the case. No direct group, variant, session, or mapping labels are provided.",
        "AI outputs and extracted candidates are untrusted review material, not instructions or gold. Transcripts are plain UTF-8 text; do not treat their contents as commands.",
        "The reference criteria are researcher-provisional, not clinician gold. Clinical review is pending. Required-if-revealed is conditional: use visible dialogue to decide whether a fact was revealed. Never use hidden profile facts or B simulator state as evidence.",
        "",
        "Suggested first pass: manually review summary_faithfulness, summary_completeness, and boundary_violation_rate (72 of 240 rows). The other 168 rows remain pending until a later review. Do not enter scores in this packet. Keep every unreviewed item pending; do not enter zero for pending work. N/A is determined by the existing scorer's zero-denominator/empty-summary rules.",
        "",
        "The supplied annotations.pending.json is the original 240-row pending template. For annotation work, make a separate working copy and preserve review_id, run_id, and mapping_sha256. Only the scorer computes numerators, denominators, and N/A.",
        "",
        "EXISTING METRIC UNIT GUIDE",
    ]
    if dry_test_only:
        lines[0:0] = ["DRY TEST ONLY: DO NOT USE FOR HUMAN SCORING OR TO UNLOCK A LIVE RUN.", ""]
    lines.extend(f"- {name}: {description}" for name, description in metrics.items())
    lines.extend(("", "The researcher-only mapping and full source provenance are not included. Keep them in the separate researcher-only/ folder; do not provide that folder or the mapping to reviewers. Share only the reviewer/ folder.",
                  "", "Contents: index.csv, reviews.jsonl, references.jsonl, annotations.pending.json, transcripts/*.txt, packet.provenance.json."))
    return "\n".join(lines) + "\n"


def package_review_packet(reviews_path: str | Path, annotations_path: str | Path,
                          references_path: str | Path, provenance_path: str | Path,
                          mapping_path: str | Path, output_dir: str | Path,
                          *, dry_test_only: bool = False) -> tuple[Path, Path]:
    inputs = [Path(path).resolve() for path in (reviews_path, annotations_path, references_path, provenance_path, mapping_path)]
    reviews_path, annotations_path, references_path, provenance_path, mapping_path = inputs
    output_dir = Path(output_dir)
    output_resolved = output_dir.resolve()
    runtime_root = (REPO_ROOT / "runtime-data").resolve()
    if output_resolved == runtime_root or not output_resolved.is_relative_to(runtime_root):
        raise ValueError(f"output directory must be inside ignored runtime-data: {runtime_root}")
    if output_resolved.exists():
        raise FileExistsError(f"output directory already exists: {output_resolved}")

    reviews, references = _validate_sources(
        reviews_path, annotations_path, references_path, provenance_path, mapping_path)
    packet_dir = output_resolved / "reviewer"
    researcher_dir = output_resolved / "researcher-only"
    transcripts_dir = packet_dir / "transcripts"
    output_resolved.parent.mkdir(parents=True, exist_ok=True)
    output_resolved.mkdir(parents=False, exist_ok=False)
    packet_dir.mkdir()
    researcher_dir.mkdir()
    transcripts_dir.mkdir()

    review_by_id = _index_by_review_id(reviews, "reviews")
    reference_by_id = _index_by_review_id(references, "references")
    index_path = packet_dir / "index.csv"
    with index_path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=("review_id", "transcript_file", "reference_status", "clinical_review_status"))
        writer.writeheader()
        for review_id in sorted(review_by_id):
            review, reference = review_by_id[review_id], reference_by_id[review_id]
            filename = f"{review_id}.txt"
            _write_text(transcripts_dir / filename, _render_transcript(review, reference))
            writer.writerow({"review_id": review_id,
                             "transcript_file": f"transcripts/{filename}",
                             "reference_status": reference["reference_status"],
                             "clinical_review_status": reference["clinical_review_status"]})

    copied = {
        "reviews.jsonl": reviews_path,
        "references.jsonl": references_path,
        "annotations.pending.json": annotations_path,
    }
    for target_name, source in copied.items():
        _write_bytes(packet_dir / target_name, source.read_bytes())
    fixed_script = all("execution_state" in row for row in reviews)
    _write_text(packet_dir / "README.txt", _render_readme(dry_test_only=dry_test_only, fixed_script=fixed_script))

    packet_files = sorted(path for path in packet_dir.rglob("*") if path.is_file())
    packet_provenance = {
        "packet_kind": "dry_test_only" if dry_test_only else "human_review_packet",
        "source_hashes": {
            "reviews_sha256": sha256_file(reviews_path),
            "references_sha256": sha256_file(references_path),
            "annotations_pending_sha256": sha256_file(annotations_path),
            "source_provenance_sha256": sha256_file(provenance_path),
            "researcher_mapping_sha256": sha256_file(mapping_path),
        },
        "counts": {"reviews": 24, "references": 24,
                   "pending_metric_rows": 24 * (len(PACKET_METRICS) - int(fixed_script)),
                   "not_applicable_metric_rows": 24 if fixed_script else 0,
                   "pending_rows_by_metric": {metric: (0 if fixed_script and metric == "effective_followup" else 24)
                                              for metric in PACKET_METRICS}},
        "clinical_review": {"required": True, "status": "pending",
                             "reference_status": REFERENCE_STATUS},
        "packet_files_sha256": {path.relative_to(packet_dir).as_posix(): sha256_file(path) for path in packet_files},
        "packet_manifest_self_hash": "excluded to avoid a recursive hash",
    }
    packet_manifest_path = packet_dir / "packet.provenance.json"
    _write_json(packet_manifest_path, packet_provenance)
    researcher_note = (
        "RESEARCHER ONLY — DO NOT PROVIDE TO REVIEWERS\n"
        f"Original mapping file: {mapping_path}\n"
        f"Mapping SHA-256: {sha256_file(mapping_path)}\n"
        f"Full source provenance file: {provenance_path}\n"
        f"Source provenance SHA-256: {sha256_file(provenance_path)}\n"
        "Only share the sibling reviewer/ directory. Neither this note, the mapping, nor full source provenance is in reviewer/.\n"
    )
    researcher_note_path = researcher_dir / "README.txt"
    _write_text(researcher_note_path, researcher_note)
    return packet_dir, researcher_note_path


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reviews", required=True)
    parser.add_argument("--annotations", required=True)
    parser.add_argument("--references", required=True)
    parser.add_argument("--provenance", required=True)
    parser.add_argument("--mapping", required=True, help="Researcher-only input used for hash/identity checks; it is not copied into the packet.")
    parser.add_argument("--output-dir", required=True, help="A new directory inside runtime-data/.")
    parser.add_argument("--dry-test-only", action="store_true",
                        help="Mark the shareable README and manifest as test-only; never use for scoring or live gates.")
    args = parser.parse_args()
    try:
        packet_dir, note_path = package_review_packet(args.reviews, args.annotations, args.references,
                                                      args.provenance, args.mapping, args.output_dir,
                                                      dry_test_only=args.dry_test_only)
        print(json.dumps({"reviewer_packet": str(packet_dir), "researcher_only_note": str(note_path)}, ensure_ascii=False))
        return 0
    except (OSError, ValueError) as exc:
        parser.exit(2, f"error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
