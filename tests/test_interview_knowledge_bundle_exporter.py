"""Candidate export and audited publication for interview knowledge bundles."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from clinical_warrant.interfaces.cli import main as cli_main
from clinical_warrant.modules.knowledge_base.bundle_exporter import (
    BundleError,
    _REVIEW_CHECKS,
    export_candidate_bundle,
    publish_reviewed_bundle,
)
from clinical_warrant.modules.knowledge_base.domain.contracts import KnowledgeDocument, canonical_sha256
from clinical_warrant.modules.knowledge_base.domain.runs import RunData
from clinical_warrant.modules.knowledge_base.infrastructure.run_io import read_run
from clinical_warrant.modules.knowledge_base import bundle_exporter
from clinical_warrant.modules.interview.domain.state import InterviewState
from clinical_warrant.modules.interview.infrastructure.model_agent import ModelInterviewAgent
from clinical_warrant.shared.domain.interview_contracts import Group, RunConfig, VisibleContext


def _kb_run(tmp_path: Path, *, rights_decision: str = "allowed", count: int = 1,
            include_update_date: bool = True, updated_at: str = "2026-11-20",
            source_text: str = "Synthetic public health information.",
            stale_after_days: int = 1095, require_time_sensitive_review: bool = False) -> Path:
    tmp_path.mkdir(parents=True, exist_ok=True)
    rights = {
        "status": "recorded" if rights_decision != "unknown" else "unknown",
        "statement": "Fixture rights record", "policy_locators": ["fixture:reuse-policy"],
        "intended_use": "fixture education review", "usage_decision": rights_decision,
    }
    rights_path = tmp_path / "rights.json"
    rights_path.write_text(json.dumps(rights), encoding="utf-8")
    input_path = tmp_path / "faq.jsonl"
    rows = []
    for n in range(1, count + 1):
        row = {"id": f"faq-{n}", "title": f"HIV 公共浴池問題 {n}", "text": "官方問題與答案原文：一般知識說明。",
               "source_name": "Fixture CDC", "source_url": f"https://example.test/faq/{n}"}
        row["title"] = f"HIV public FAQ {n}"
        row["text"] = source_text
        if include_update_date:
            row["updated_at"] = updated_at
        rows.append(row)
    input_path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
    output = tmp_path / "kb-run"
    args = ["kb", "build", "--adapter", "generic_jsonl", "--input", str(input_path),
                     "--output-dir", str(output), "--dataset-id", "fixture_source",
                     "--attribution", "Fixture CDC", "--rights-config", str(rights_path),
                     "--as-of", "2026-11-22", "--stale-after-days", str(stale_after_days)]
    if require_time_sensitive_review:
        args.append("--require-time-sensitive-review")
    assert cli_main(args) == 0
    return output


def _approved_review(candidate_dir: Path, *, reviewer: str = "reviewer") -> dict:
    queue = json.loads((candidate_dir / "review_queue.jsonl").read_text(encoding="utf-8").splitlines()[0])
    queue.update({"decision": "approved", "checks": {key: True for key in _REVIEW_CHECKS},
                  "reviewer": reviewer, "reviewed_at_utc": datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "reason": "核對 FAQ 原文、日期、使用權利、附件與時效；來源不支持醫療規則。",
                  "rights_review": {"decision": "allowed", "basis": "Fixture reuse policy checked by reviewer."},
                  "scope_review": "general_education", "scope_basis": "Question and answer provide general public information without individual conditions."})
    return queue


def test_export_is_runtime_shaped_unapproved_and_jsonl(tmp_path):
    kb = _kb_run(tmp_path)
    target = tmp_path / "candidate"
    result = export_candidate_bundle(kb, target, snapshot_id="snapshot-fixture")
    bundle = json.loads((target / "knowledge_bundle.candidate.json").read_text(encoding="utf-8"))
    queue_lines = (target / "review_queue.jsonl").read_text(encoding="utf-8").splitlines()
    assert len(queue_lines) == 1
    assert result.source_count == 1
    assert result.rule_count == 0 and result.status == "candidate"
    assert bundle["status"] == "candidate"
    assert bundle["rules"] == []
    source = bundle["sources"][0]
    assert source["allowed_uses"] == []
    assert source["scope_classification"] == "pending_review"
    assert source["chunk_count"] == 1 and source["chunk_refs"][0]["document_version"] == source["version"]
    assert source["question"] in source["text"]
    assert source["source_url"].startswith("https://")
    assert source["source_updated_at"] == "2026-11-20"
    assert source["raw_content_sha256"] and source["document_version"].startswith("sha256:")
    coverage = json.loads((target / "coverage_report.json").read_text(encoding="utf-8"))
    assert [case["case_id"] for case in coverage["cases"]] == [f"DEV-{n:03}" for n in range(1, 9)]
    assert all("hidden_profile" not in json.dumps(case) and "expected_answers" not in json.dumps(case)
               for case in coverage["cases"])


def test_reviewed_publish_assigns_rights_only_after_explicit_review(tmp_path):
    kb = _kb_run(tmp_path)
    candidate = tmp_path / "candidate"
    export_candidate_bundle(kb, candidate, snapshot_id="snapshot-fixture")
    output = tmp_path / "published"
    published = publish_reviewed_bundle(candidate, [_approved_review(candidate)], output, reviewer="reviewer")
    assert published["status"] == "approved"
    assert published["version"].startswith("snapshot-fixture+approved.")
    assert len(published["sources"]) == 1
    assert published["sources"][0]["allowed_uses"] == ["patient_education"]
    assert published["sources"][0]["scope_classification"] == "general_education"
    assert published["sources"][0]["limitations"] == []
    assert json.loads((output / "knowledge_bundle.json").read_text(encoding="utf-8")) == published
    # Exercise the exact quote/version/allowed-use checks used by B's runtime.
    class Adapter:
        def create_structured_response(self, **kwargs):
            raise AssertionError("direct source check must not call model")

    agent = ModelInterviewAgent(Group.B, adapter=Adapter(), config=RunConfig(model="fake"),
                                knowledge_bundle=published)
    source = published["sources"][0]
    quote = source["text"]
    claim = {"claim_id": "c1", "text": quote,
             "source_refs": [{"kind": "reference", "source_id": source["id"],
                              "quote": quote, "version": source["version"]}],
             "conditions": [], "rule_id": None, "rule_version": None, "event_ref": None}
    context = VisibleContext("session", {}, (), {}, published, "2026-12-09T00:00:00+00:00")
    allowed, diagnostics, reason = agent._check_claim(claim, context, InterviewState("session"))
    assert allowed and reason == "" and diagnostics[0]["allowed"] is True, diagnostics


def test_stale_or_incomplete_reviews_and_existing_output_fail_closed(tmp_path):
    kb = _kb_run(tmp_path)
    candidate = tmp_path / "candidate"
    export_candidate_bundle(kb, candidate, snapshot_id="snapshot-fixture")
    review = _approved_review(candidate)
    with pytest.raises(BundleError, match="stale"):
        publish_reviewed_bundle(candidate, [{**review, "version": "sha256:" + "0" * 64}], tmp_path / "bad", reviewer="reviewer")
    incomplete = {**review, "checks": {key: True for key in _REVIEW_CHECKS[:-1]}}
    with pytest.raises(BundleError, match="checks"):
        publish_reviewed_bundle(candidate, [incomplete], tmp_path / "bad2", reviewer="reviewer")
    duplicate = [_approved_review(candidate), _approved_review(candidate)]
    with pytest.raises(BundleError, match="duplicate"):
        publish_reviewed_bundle(candidate, duplicate, tmp_path / "bad3", reviewer="reviewer")
    evidence_tampered = _approved_review(candidate)
    evidence_tampered["required_evidence"]["source_text"] = "modified"
    with pytest.raises(BundleError, match="evidence"):
        publish_reviewed_bundle(candidate, [evidence_tampered], tmp_path / "bad4", reviewer="reviewer")
    with pytest.raises(BundleError, match="already exists"):
        export_candidate_bundle(kb, candidate, snapshot_id="snapshot-fixture")
    assert not any((tmp_path / f"bad{suffix}").exists() for suffix in ("", "2", "3", "4"))


def test_unknown_rights_require_explicit_allowed_rights_review(tmp_path):
    kb = _kb_run(tmp_path, rights_decision="unknown")
    candidate = tmp_path / "candidate"
    export_candidate_bundle(kb, candidate, snapshot_id="snapshot-rights")
    review = _approved_review(candidate)
    rights_source = json.loads((candidate / "knowledge_bundle.candidate.json").read_text(encoding="utf-8"))["sources"][0]
    assert rights_source["chunk_count"] == 0 and rights_source["chunk_coverage_status"] == "no_chunks"
    output = tmp_path / "published"
    published = publish_reviewed_bundle(candidate, [review], output, reviewer="reviewer")
    assert published["sources"][0]["allowed_uses"] == ["patient_education"]
    assert published["sources"][0]["rights"]["usage_decision"] == "unknown"

    candidate2 = tmp_path / "candidate2"
    export_candidate_bundle(kb, candidate2, snapshot_id="snapshot-rights-2")
    denied = _approved_review(candidate2)
    denied["rights_review"] = {"decision": "unknown", "basis": "No reuse policy located."}
    with pytest.raises(BundleError, match="explicit reuse rights"):
        publish_reviewed_bundle(candidate2, [denied], tmp_path / "denied", reviewer="reviewer")


def test_tampered_candidate_and_kb_run_are_rejected(tmp_path):
    kb = _kb_run(tmp_path)
    candidate = tmp_path / "candidate"
    export_candidate_bundle(kb, candidate, snapshot_id="snapshot-fixture")
    bundle_path = candidate / "knowledge_bundle.candidate.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    bundle["sources"][0]["text"] = "tampered content"
    bundle_path.write_text(json.dumps(bundle, ensure_ascii=False), encoding="utf-8")
    provenance_path = candidate / "provenance_manifest.json"
    provenance = json.loads(provenance_path.read_text(encoding="utf-8"))
    provenance["bundle_sha256"] = canonical_sha256(bundle)
    provenance_path.write_text(json.dumps(provenance, ensure_ascii=False), encoding="utf-8")
    with pytest.raises(BundleError, match="source no longer matches"):
        publish_reviewed_bundle(candidate, [_approved_review(candidate)], tmp_path / "tampered-publish", reviewer="reviewer")

    candidate2 = tmp_path / "candidate2"
    export_candidate_bundle(kb, candidate2, snapshot_id="snapshot-fixture-2")
    (kb / "documents.jsonl").write_text("tampered\n", encoding="utf-8")
    with pytest.raises(BundleError, match="KB run"):
        publish_reviewed_bundle(candidate2, [_approved_review(candidate2)], tmp_path / "stale-kb", reviewer="reviewer")


def test_reviewed_subset_version_is_bound_to_approved_sources(tmp_path):
    kb = _kb_run(tmp_path, count=2)
    candidate = tmp_path / "candidate"
    export_candidate_bundle(kb, candidate, snapshot_id="snapshot-subset")
    queue = [json.loads(line) for line in (candidate / "review_queue.jsonl").read_text(encoding="utf-8").splitlines()]
    first = _approved_review(candidate)
    first["source_id"] = queue[0]["source_id"]
    first["version"] = queue[0]["version"]
    first["source_fingerprint"] = queue[0]["source_fingerprint"]
    first["required_evidence"] = queue[0]["required_evidence"]
    second = dict(queue[1])
    second.update({"decision": "approved", "checks": {key: True for key in _REVIEW_CHECKS},
                   "reviewer": "reviewer", "reviewed_at_utc": datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "reason": "Review complete.", "rights_review": {"decision": "allowed", "basis": "Fixture reuse policy checked."},
                   "scope_review": "general_education", "scope_basis": "General public information."})
    one = publish_reviewed_bundle(candidate, [first], tmp_path / "one", reviewer="reviewer")
    both = publish_reviewed_bundle(candidate, [first, second], tmp_path / "both", reviewer="reviewer")
    assert one["version"] != both["version"]
    assert (tmp_path / "both" / "review_records.jsonl").read_text(encoding="utf-8").count("\n") == 2


def test_conditional_and_out_of_scope_reviews_remain_audited_but_not_published(tmp_path):
    kb = _kb_run(tmp_path, count=3)
    candidate = tmp_path / "candidate"
    export_candidate_bundle(kb, candidate, snapshot_id="snapshot-scope")
    records = [json.loads(line) for line in (candidate / "review_queue.jsonl").read_text(encoding="utf-8").splitlines()]
    general = _approved_review(candidate)
    conditional = dict(records[1])
    conditional.update({"decision": "approved", "checks": {key: True for key in _REVIEW_CHECKS},
                        "reviewer": "reviewer", "reviewed_at_utc": datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
                        "reason": "Source depends on individual conditions.",
                        "rights_review": {"decision": "allowed", "basis": "Fixture reuse policy checked."},
                        "scope_review": "conditional_information", "scope_basis": "Requires a confirmed individual condition."})
    out_of_scope = dict(records[2])
    out_of_scope.update({"decision": "approved", "checks": {key: True for key in _REVIEW_CHECKS},
                         "reviewer": "reviewer", "reviewed_at_utc": datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
                         "reason": "No usable education supported by this source.",
                         "rights_review": {"decision": "allowed", "basis": "Fixture reuse policy checked."},
                         "scope_review": "out_of_scope", "scope_basis": "Outside general HIV education scope."})
    published = publish_reviewed_bundle(candidate, [general, conditional, out_of_scope], tmp_path / "published-scope", reviewer="reviewer")
    assert [source["id"] for source in published["sources"]] == [general["source_id"]]
    audit = [json.loads(line) for line in (tmp_path / "published-scope" / "review_records.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [record["scope_review"] for record in audit] == ["general_education", "conditional_information", "out_of_scope"]


def test_unknown_dates_and_prohibited_rights_never_publish(tmp_path):
    missing_date_kb = _kb_run(tmp_path / "missing-date", include_update_date=False)
    missing_candidate = tmp_path / "candidate-missing-date"
    export_candidate_bundle(missing_date_kb, missing_candidate, snapshot_id="snapshot-null-date")
    source = json.loads((missing_candidate / "knowledge_bundle.candidate.json").read_text(encoding="utf-8"))["sources"][0]
    assert source["source_updated_at"] is None
    with pytest.raises(BundleError, match="date is unknown"):
        publish_reviewed_bundle(missing_candidate, [_approved_review(missing_candidate)],
                                tmp_path / "unknown-date", reviewer="reviewer")

    prohibited_kb = _kb_run(tmp_path / "prohibited", rights_decision="prohibited")
    prohibited_candidate = tmp_path / "candidate-prohibited"
    export_candidate_bundle(prohibited_kb, prohibited_candidate, snapshot_id="snapshot-prohibited")
    prohibited = json.loads((prohibited_candidate / "knowledge_bundle.candidate.json").read_text(encoding="utf-8"))
    assert prohibited["sources"] == []
    with pytest.raises(BundleError, match="without at least one approved source"):
        publish_reviewed_bundle(prohibited_candidate, [], tmp_path / "prohibited-publish", reviewer="reviewer")


def test_currentness_review_can_resolve_only_human_resolvable_flags(tmp_path):
    kb = _kb_run(tmp_path / "time-sensitive", updated_at="2020-01-01",
                 source_text="PEP information; consult current guidance.", stale_after_days=10,
                 require_time_sensitive_review=True)
    candidate = tmp_path / "candidate"
    export_candidate_bundle(kb, candidate, snapshot_id="snapshot-time-sensitive")
    original = json.loads((candidate / "knowledge_bundle.candidate.json").read_text(encoding="utf-8"))["sources"][0]
    assert original["kb_quality"]["status"] == "needs_review"
    assert {"staleness_review", "time_sensitive"} <= set(original["kb_quality"]["flags"])

    complete = _approved_review(candidate)
    complete["reason"] = "Reviewed source date 2020-01-01; checked currency against current guidance."
    approved = publish_reviewed_bundle(candidate, [complete], tmp_path / "published", reviewer="reviewer")
    resolved = approved["sources"][0]["review_resolution"]
    assert resolved["resolved_flags"] == ["staleness_review", "time_sensitive"]
    assert resolved["original_kb_quality"] == original["kb_quality"]
    assert approved["sources"][0]["kb_quality"] == original["kb_quality"]

    candidate_missing = tmp_path / "candidate-missing-currency"
    export_candidate_bundle(kb, candidate_missing, snapshot_id="snapshot-time-sensitive-2")
    missing = _approved_review(candidate_missing)
    missing["reason"] = "Reviewed source date 2020-01-01."
    with pytest.raises(BundleError, match="current guidance"):
        publish_reviewed_bundle(candidate_missing, [missing], tmp_path / "missing-currentness", reviewer="reviewer")
    missing_check = _approved_review(candidate_missing)
    missing_check["reason"] = "Reviewed source date 2020-01-01; checked currency against current guidance."
    missing_check["checks"]["currency_checked"] = False
    with pytest.raises(BundleError, match="checks"):
        publish_reviewed_bundle(candidate_missing, [missing_check], tmp_path / "missing-currency-check", reviewer="reviewer")


def test_non_resolvable_quality_flags_are_never_overridden(tmp_path, monkeypatch):
    kb = _kb_run(tmp_path)
    original = read_run(kb)
    payload = original.documents[0].to_dict()
    payload["quality"]["status"] = "needs_review"
    payload["quality"]["flags"] = ["staleness_review", "unsupported_parser_issue"]
    document = KnowledgeDocument.from_dict(payload)
    synthetic_run = RunData((document,), (), original.issues, original.rejected,
                            original.quality_report, original.manifest, original.reviews)
    monkeypatch.setattr(bundle_exporter, "read_run", lambda _path: synthetic_run)
    candidate = tmp_path / "candidate"
    export_candidate_bundle(kb, candidate, snapshot_id="snapshot-parser-flag")
    review = _approved_review(candidate)
    review["reason"] = "Reviewed source date 2026-11-20; checked currency against current guidance."
    with pytest.raises(BundleError, match="KB quality flags"):
        publish_reviewed_bundle(candidate, [review], tmp_path / "should-not-publish", reviewer="reviewer")
