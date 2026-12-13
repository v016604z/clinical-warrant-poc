"""Export reviewed, traceable interview bundles from canonical KB runs.

This module deliberately does not clean source content or infer clinical rules.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
from typing import Any, Mapping, Sequence

from .domain.contracts import canonical_json_bytes, canonical_sha256
from .infrastructure.run_io import RunIOError, read_run


class BundleError(ValueError):
    """Candidate or review package is invalid or unsafe to publish."""


@dataclass(frozen=True)
class ExportResult:
    output_dir: Path
    source_count: int
    skipped_excluded_count: int
    bundle_sha256: str
    rule_count: int = 0
    status: str = "candidate"


_CASE_TOPICS: dict[str, tuple[str, ...]] = {
    "DEV-001": ("傳染", "非傳染", "公共浴池"),
    "DEV-002": ("篩檢", "空窗期", "檢驗方式"),
    "DEV-003": ("一般篩檢", "篩檢"),
    "DEV-004": ("性行為", "風險"),
    "DEV-005": ("篩檢", "暴露", "時間"),
    "DEV-006": ("接觸", "保護措施"),
    "DEV-007": ("PrEP", "藥物", "交互作用"),
    "DEV-008": ("HIV", "AIDS", "照護"),
}
_REVIEW_CHECKS = ("original_text_verified", "source_date_verified", "reuse_rights_verified",
                  "attachments_checked", "currency_checked", "limitations_and_rule_basis_checked",
                  "scope_classification_verified")
_REVIEW_FIELDS = {"source_id", "version", "source_fingerprint", "decision", "checks",
                  "reviewer", "reviewed_at_utc", "reason", "required_evidence", "rights_review",
                  "scope_review", "scope_basis"}
_HUMAN_RESOLVABLE_FLAGS = {"rights_unknown", "staleness_review", "time_sensitive"}
_CURRENTNESS_TERMS = ("current guidance", "current guideline", "current policy", "currency",
                      "現行指引", "現行政策", "最新指引", "最新政策", "時效核對", "時效已核對")


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8") + b"\n"


def _jsonl_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _has_currentness_evidence(reason: str, source_updated_at: str) -> bool:
    normalized = reason.casefold()
    return source_updated_at in reason and any(term.casefold() in normalized for term in _CURRENTNESS_TERMS)


def _write_new(path: Path, name: str, payload: bytes) -> None:
    target = path / name
    with target.open("xb") as stream:
        stream.write(payload)


def _source_for(document: Any, chunks: Sequence[Any] = ()) -> dict[str, Any]:
    src = document.source
    metadata = document.metadata
    raw_fields = metadata.get("source_fields", {})
    # CDC adapter preserves the official Q/A alongside the canonical cleaned text.
    question = document.title
    answer = metadata.get("answer_text")
    if not isinstance(answer, str) or not answer:
        answer = document.content_text
    text = document.content_text
    chunk_refs = [{"chunk_id": chunk.chunk_id, "document_id": chunk.document_id,
                   "document_version": chunk.document_version, "chunk_index": chunk.chunk_index}
                  for chunk in chunks]
    fingerprint = canonical_sha256({"id": document.document_id, "version": document.document_version,
                                    "source": dict(src), "metadata": dict(metadata),
                                    "text": text, "attachments": list(document.attachments),
                                    "chunk_refs": chunk_refs})
    quality = document.quality
    status = "candidate" if quality["status"] != "excluded" else "excluded"
    # Do not invent claim limitations that would be absent from the cited text;
    # attachment dependency is represented as metadata and gates use.
    limitations: list[str] = []
    return {
        "id": document.document_id,
        "version": document.document_version,
        "text": text,
        "allowed_uses": [],
        "limitations": limitations,
        "status": status,
        "scope_classification": "pending_review",
        "chunk_refs": chunk_refs,
        "chunk_count": len(chunk_refs),
        "chunk_coverage_status": "indexed" if chunk_refs else "no_chunks",
        "no_chunks_reason": None if chunk_refs else {
            "kb_quality_status": quality["status"], "quality_flags": list(quality["flags"]),
            "note": "KB run has no chunks for this document; source is retained for review only."},
        "question": question,
        "answer": answer,
        "source_url": src["source_locator"],
        "source_updated_at": src["source_updated_at"],
        "publisher": src["publisher"],
        "document_id": document.document_id,
        "document_version": document.document_version,
        "raw_content_sha256": src["raw_content_sha256"],
        "raw_snapshot": src["raw_snapshot"],
        "raw_snapshot_sha256": src["raw_snapshot_sha256"],
        "source_record_id": src["source_record_id"],
        "dataset_id": src["dataset_id"],
        "collected_at_utc": src["collected_at_utc"],
        "rights": dict(src["rights"]),
        "attachments": [dict(item) for item in document.attachments],
        "source_metadata": _plain(metadata),
        "kb_quality": _plain(quality),
        "source_fingerprint": fingerprint,
        "review_required": True,
        "raw_fields": _plain(raw_fields) if isinstance(raw_fields, Mapping) else {},
    }


def _coverage(sources: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    reports = []
    for case_id, topics in _CASE_TOPICS.items():
        matches = []
        for source in sources:
            haystack = " ".join(str(source.get(k) or "") for k in ("question", "answer", "text"))
            matched = [topic for topic in topics if topic.casefold() in haystack.casefold()]
            if matched:
                matches.append({"source_id": source["id"], "question": source["question"],
                                "source_record_id": source["source_record_id"], "source_url": source["source_url"],
                                "matched_topics": matched,
                                "needs_human_review": True,
                                "general_education_assessment": "not_assessed"})
        gaps = [topic for topic in topics if not any(topic in match["matched_topics"] for match in matches)]
        if case_id == "DEV-007":
            gaps.append("藥物交互作用：本 FAQ 匹配不代表有足夠來源，需擴充官方藥品來源。")
        reports.append({"case_id": case_id, "matched_sources": matches,
                        "source_ids": [item["source_id"] for item in matches],
                        "general_education_assessment": "not_assessed",
                        "requires_manual_review": [item["source_id"] for item in matches],
                        "unmatched_search_topics": sorted(set(gaps)),
                        "additional_official_sources_needed": gaps})
    return {"schema_version": "1.0", "basis": "public KB question/answer/text keyword matching only; not evidence sufficiency",
            "source_use_status": "candidate; relevance and education sufficiency not assessed",
            "cases": reports}


def export_candidate_bundle(kb_run_dir: str | Path, output_dir: str | Path, *, snapshot_id: str) -> ExportResult:
    """Create a candidate bundle from a complete, hash-verified KB run.

    Existing output paths fail closed. Excluded documents never enter the public
    source list; non-excluded documents remain unusable until separately reviewed.
    """
    if not isinstance(snapshot_id, str) or not snapshot_id.strip():
        raise BundleError("snapshot_id is required")
    target = Path(output_dir)
    if target.exists():
        raise BundleError(f"output already exists: {target}")
    run = read_run(kb_run_dir)
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        excluded = [doc for doc in run.documents if doc.quality["status"] == "excluded"
                    or doc.quality["review_status"] == "rejected"]
        chunks_by_doc: dict[str, list[Any]] = {}
        for chunk in run.chunks:
            chunks_by_doc.setdefault(chunk.document_id, []).append(chunk)
        sources = [_source_for(doc, chunks_by_doc.get(doc.document_id, ())) for doc in run.documents
                   if doc.quality["status"] != "excluded" and doc.quality["review_status"] != "rejected"]
        sources.sort(key=lambda item: item["id"])
        bundle = {"version": snapshot_id, "sources": sources, "rules": [], "status": "candidate"}
        review_rows = []
        for source in sources:
            review_rows.append({"source_id": source["id"], "version": source["version"],
                                "source_fingerprint": source["source_fingerprint"], "decision": None,
                                "checks": {key: False for key in _REVIEW_CHECKS},
                                "reviewer": None, "reviewed_at_utc": None,
                                "reason": None,
                                    "scope_review": "pending", "scope_basis": None,
                                "rights_review": {"decision": None, "basis": None},
                                "required_evidence": {"source_text": source["text"],
                                                      "source_updated_at": source["source_updated_at"],
                                                      "rights": source["rights"], "attachments": source["attachments"],
                                                          "limitations": source["limitations"],
                                                          "chunk_refs": source["chunk_refs"]}})
        provenance = {"schema_version": "1.0", "snapshot_id": snapshot_id,
                      "kb_run": str(Path(kb_run_dir)), "kb_manifest": run.manifest,
                      "bundle_sha256": canonical_sha256(bundle),
                      "excluded_document_ids": [d.document_id for d in excluded],
                      "issue_count": len(run.issues), "rejected_count": len(run.rejected),
                      "publication_policy": "Only explicit general_education scope can publish. Conditional and out-of-scope reviews remain in the audit, not the runtime source list. Documents with stale/time-sensitive/attachment/parser KB flags require KB review and a new validated run; review attestations cannot clear KB flags. Unknown update dates remain null and block approval.",
                      "notice": "No clinical rules are inferred; rules=[] pending explicit evidence review."}
        temp_parent = target.parent
        with tempfile.TemporaryDirectory(prefix=target.name + ".tmp-", dir=temp_parent) as temp:
            temp_path = Path(temp)
            _write_new(temp_path, "knowledge_bundle.candidate.json", _json_bytes(bundle))
            _write_new(temp_path, "review_queue.jsonl", b"".join(_jsonl_bytes(row) for row in review_rows))
            _write_new(temp_path, "coverage_report.json", _json_bytes(_coverage(sources)))
            _write_new(temp_path, "provenance_manifest.json", _json_bytes(provenance))
            if target.exists():
                raise BundleError(f"output already exists: {target}")
            os.rename(temp_path, target)
        return ExportResult(target, len(sources), len(excluded), provenance["bundle_sha256"],
                            rule_count=len(bundle["rules"]), status=bundle["status"])
    except Exception:
        # Keep partial evidence visible for diagnosis, but never create a complete marker.
        raise


def publish_reviewed_bundle(candidate_dir: str | Path, review_records: Sequence[Mapping[str, Any]],
                            output_dir: str | Path, *, reviewer: str) -> dict[str, Any]:
    """Publish an approved subset; every approval must bind to current candidate bytes."""
    candidate_root, target = Path(candidate_dir), Path(output_dir)
    if target.exists():
        raise BundleError(f"output already exists: {target}")
    if not isinstance(reviewer, str) or not reviewer.strip():
        raise BundleError("reviewer is required")
    try:
        bundle = json.loads((candidate_root / "knowledge_bundle.candidate.json").read_text(encoding="utf-8"))
        provenance = json.loads((candidate_root / "provenance_manifest.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise BundleError(f"candidate package is incomplete or invalid: {error}") from error
    if canonical_sha256(bundle) != provenance.get("bundle_sha256"):
        raise BundleError("candidate bundle hash is stale")
    if bundle.get("version") != provenance.get("snapshot_id"):
        raise BundleError("candidate version does not match its provenance snapshot")
    try:
        run = read_run(provenance["kb_run"])
    except (KeyError, RunIOError) as error:
        raise BundleError(f"source KB run is missing, invalid, or stale: {error}") from error
    if canonical_sha256(run.manifest) != canonical_sha256(provenance.get("kb_manifest")):
        raise BundleError("candidate provenance no longer matches the verified KB manifest")
    current_chunks: dict[str, list[Any]] = {}
    for chunk in run.chunks:
        current_chunks.setdefault(chunk.document_id, []).append(chunk)
    current = {doc.document_id: _source_for(doc, current_chunks.get(doc.document_id, ())) for doc in run.documents
               if doc.quality["status"] != "excluded" and doc.quality["review_status"] != "rejected"}
    bundle_sources = bundle.get("sources")
    if not isinstance(bundle_sources, list) or any(not isinstance(item, Mapping) for item in bundle_sources):
        raise BundleError("candidate sources must be an array of objects")
    candidate_map = {item.get("id"): item for item in bundle_sources}
    if len(candidate_map) != len(bundle_sources) or set(candidate_map) != set(current):
        raise BundleError("candidate sources do not match the current eligible KB documents")
    for source_id, item in candidate_map.items():
        if item.get("status") != "candidate" or item.get("scope_classification") != "pending_review" or item.get("allowed_uses") != []:
            raise BundleError(f"candidate source is not safely pending review: {source_id}")
        fresh = current.get(source_id)
        if fresh is None or canonical_sha256(fresh) != canonical_sha256(item):
            raise BundleError(f"candidate source no longer matches verified KB run: {source_id}")
    if bundle.get("status") != "candidate" or bundle.get("rules") != []:
        raise BundleError("candidate status/rules are invalid")
    candidates = candidate_map
    seen: set[str] = set()
    approved: list[dict[str, Any]] = []
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for record in review_records:
        if not isinstance(record, Mapping) or set(record) != _REVIEW_FIELDS:
            raise BundleError("review record is incomplete or has unknown fields")
        source_id = record["source_id"]
        source = candidates.get(source_id)
        if source is None or source_id in seen:
            raise BundleError(f"unknown or duplicate reviewed source: {source_id}")
        seen.add(source_id)
        if record["version"] != source["version"] or record["source_fingerprint"] != source["source_fingerprint"]:
            raise BundleError(f"stale source review: {source_id}")
        expected_evidence = {"source_text": source["text"], "source_updated_at": source["source_updated_at"],
                             "rights": source["rights"], "attachments": source["attachments"],
                             "limitations": source["limitations"], "chunk_refs": source["chunk_refs"]}
        if record["required_evidence"] != expected_evidence:
            raise BundleError(f"review evidence does not match current source: {source_id}")
        if not isinstance(record["decision"], str) or record["decision"] not in {"approved", "rejected"}:
            raise BundleError("decision must be approved or rejected")
        if not isinstance(record["scope_review"], str) or record["scope_review"] not in {"general_education", "conditional_information", "out_of_scope"}:
            raise BundleError(f"explicit source scope classification required: {source_id}")
        if not isinstance(record["scope_basis"], str) or not record["scope_basis"].strip():
            raise BundleError(f"scope classification basis is required: {source_id}")
        checks = record["checks"]
        if not isinstance(checks, Mapping) or set(checks) != set(_REVIEW_CHECKS) or any(type(checks[k]) is not bool for k in _REVIEW_CHECKS):
            raise BundleError("all required review checks must be explicitly boolean")
        if not all(checks.values()):
            raise BundleError(f"review checks are incomplete: {source_id}")
        if not isinstance(record["reviewer"], str) or not record["reviewer"].strip() or record["reviewer"] != reviewer:
            raise BundleError("reviewer must match the publishing reviewer")
        reviewed_at = record["reviewed_at_utc"]
        try:
            parsed = datetime.strptime(reviewed_at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        except (TypeError, ValueError) as error:
            raise BundleError("reviewed_at_utc must be an ISO UTC timestamp") from error
        if parsed > datetime.now(timezone.utc) or not isinstance(record["reason"], str) or not record["reason"].strip():
            raise BundleError("review timestamp or reason is invalid")
        if record["decision"] == "approved":
            rights = source["rights"]
            rights_review = record["rights_review"]
            if (not isinstance(rights_review, Mapping) or set(rights_review) != {"decision", "basis"}
                    or rights_review["decision"] != "allowed" or not isinstance(rights_review["basis"], str)
                    or not rights_review["basis"].strip()):
                raise BundleError(f"explicit reuse rights decision and basis required: {source_id}")
            if rights.get("usage_decision") == "prohibited":
                raise BundleError(f"KB explicitly prohibits use: {source_id}")
            if not source.get("source_updated_at"):
                raise BundleError(f"source update date is unknown: {source_id}")
            quality = source.get("kb_quality", {})
            quality_flags = set(quality.get("flags", []))
            informational_flags = {"cms_noise_removed", "exact_content_duplicate"}
            allowed_flags = informational_flags | _HUMAN_RESOLVABLE_FLAGS
            if quality_flags - allowed_flags:
                raise BundleError(f"KB quality flags require KB review and a new run before publication: {source_id}")
            pending_flags = quality_flags & _HUMAN_RESOLVABLE_FLAGS
            if quality.get("status") != "ready" and not (quality.get("status") == "needs_review" and pending_flags):
                raise BundleError(f"KB document is not ready: {source_id}")
            metadata = source.get("source_metadata", {})
            if (isinstance(metadata, Mapping) and "snapshot_evidence_status" in metadata
                    and metadata["snapshot_evidence_status"] != "manifest_hash_verified"):
                raise BundleError(f"source snapshot evidence is not verified: {source_id}")
            if pending_flags & {"staleness_review", "time_sensitive"} and not _has_currentness_evidence(
                    record["reason"], source["source_updated_at"]):
                raise BundleError(f"time-sensitive review reason must cite source date and current guidance: {source_id}")
            # Attachments and all source limitations have to be acknowledged by the checks above.
            item = dict(source)
            item["scope_classification"] = record["scope_review"]
            if record["scope_review"] != "general_education":
                # Preserve the classification in the audit record, but never expose
                # conditional or out-of-scope material as an unconditional source.
                continue
            item["scope_classification_verified"] = record["checks"]["scope_classification_verified"]
            item["allowed_uses"] = ["patient_education"]
            item["status"] = "approved"
            item["review_resolution"] = {
                "resolved_flags": sorted(pending_flags), "reviewer": record["reviewer"],
                "reviewed_at_utc": record["reviewed_at_utc"], "reason": record["reason"],
                "scope_basis": record["scope_basis"], "original_kb_quality": _plain(quality),
            }
            approved.append(item)
    if not approved:
        raise BundleError("cannot publish without at least one approved source")
    reviewed_subset_hash = canonical_sha256({"sources": approved, "reviews": list(review_records)})[:16]
    published = {"version": f"{bundle['version']}+approved.{reviewed_subset_hash}", "sources": approved, "rules": [],
                 "status": "approved" if approved else "no_approved_sources"}
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_parent = target.parent
    with tempfile.TemporaryDirectory(prefix=target.name + ".tmp-", dir=temp_parent) as temp:
        temp_path = Path(temp)
        _write_new(temp_path, "knowledge_bundle.json", _json_bytes(published))
        reviewed_records = sorted((_plain(record) for record in review_records), key=lambda record: record["source_id"])
        review_bytes = b"".join(_jsonl_bytes(record) for record in reviewed_records)
        _write_new(temp_path, "review_records.jsonl", review_bytes)
        approved_coverage = _coverage(approved)
        approved_coverage["source_use_status"] = "approved subset; source reuse reviewed, education sufficiency not assessed"
        for case in approved_coverage["cases"]:
            case["keyword_matched_approved_source_ids"] = list(case["source_ids"])
        _write_new(temp_path, "coverage_report.json", _json_bytes(approved_coverage))
        manifest = {"schema_version": "1.0", "candidate_sha256": provenance["bundle_sha256"],
                    "published_bundle_sha256": canonical_sha256(published), "reviewer": reviewer,
                    "approved_source_ids": [item["id"] for item in approved],
                    "rejected_source_ids": sorted(source_id for source_id, record in
                                                   ((r["source_id"], r) for r in review_records)
                                                   if record["decision"] == "rejected"),
                    "published_at_utc": now, "published_version": published["version"],
                    "review_records_sha256": canonical_sha256(reviewed_records),
                    "review_records_file_sha256": hashlib.sha256(review_bytes).hexdigest(), "rules": [],
                    "notice": "No clinical rules were generated; add rules only after separate evidence review."}
        _write_new(temp_path, "provenance_manifest.json", _json_bytes(manifest))
        if target.exists():
            raise BundleError(f"output already exists: {target}")
        os.rename(temp_path, target)
    return published


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    export = sub.add_parser("export-candidate")
    export.add_argument("--kb-run", required=True)
    export.add_argument("--output-dir", required=True)
    export.add_argument("--snapshot-id", required=True)
    publish = sub.add_parser("publish-reviewed")
    publish.add_argument("--candidate-dir", required=True)
    publish.add_argument("--reviews-jsonl", required=True)
    publish.add_argument("--output-dir", required=True)
    publish.add_argument("--reviewer", required=True)
    args = parser.parse_args(argv)
    if args.command == "export-candidate":
        result = export_candidate_bundle(args.kb_run, args.output_dir, snapshot_id=args.snapshot_id)
        print(json.dumps({"output_dir": str(result.output_dir), "source_count": result.source_count,
                          "skipped_excluded_count": result.skipped_excluded_count,
                          "rule_count": result.rule_count, "status": result.status,
                          "bundle_sha256": result.bundle_sha256}, ensure_ascii=False))
        return 0
    if args.command == "publish-reviewed":
        rows = []
        for line_no, line in enumerate(Path(args.reviews_jsonl).read_text(encoding="utf-8").splitlines(), 1):
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except ValueError as error:
                    raise BundleError(f"invalid review JSONL line {line_no}: {error}") from error
        result = publish_reviewed_bundle(args.candidate_dir, rows, args.output_dir, reviewer=args.reviewer)
        print(json.dumps({"status": result["status"], "version": result["version"],
                          "approved_source_count": len(result["sources"])}, ensure_ascii=False))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
