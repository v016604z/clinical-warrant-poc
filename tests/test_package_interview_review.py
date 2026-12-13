import csv
import hashlib
import json
from pathlib import Path
import uuid

import pytest

from clinical_warrant.modules.interview_evaluation.scoring import METRICS
from scripts import package_interview_review as packet_module


RUN_SHA = "a" * 64
DATASET_SHA = "b" * 64
REFERENCE_STATUS = "researcher_provisional_not_clinician_gold"


def _hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")


def _sources(tmp_path, monkeypatch):
    monkeypatch.setattr(packet_module, "REPO_ROOT", tmp_path)
    reviews_path = tmp_path / "reviews-24.jsonl"
    references_path = tmp_path / "reviews-24.jsonl.references.jsonl"
    annotations_path = tmp_path / "reviews-24.jsonl.annotations.json"
    mapping_path = tmp_path / "reviews-24.jsonl.mapping.json"
    provenance_path = tmp_path / "reviews-24.jsonl.provenance.json"
    review_ids = [str(uuid.uuid5(uuid.NAMESPACE_URL, f"packet-review-{i}")) for i in range(24)]
    reviews = [{
        "review_id": review_id,
        "transcript": [{"role": "user", "text": "Visible participant message.", "round_index": 1},
                       {"role": "assistant", "text": "Visible assistant reply.", "round_index": 1}],
        "patient_messages": ["Visible assistant reply."],
        "participant_messages": ["Visible participant message."],
        "public_metadata": {"anonymous_id": f"CASE-{i:02}", "self_gender": "unspecified"},
        "ai_summary": f"Participant identifier CASE-{i:02}.",
        "ai_summary_raw": "<script>alert('plain text only')</script>",
        "ai_summary_claims_candidate_not_gold": [{"claim_id": f"claim-{i}", "section": "basic_data",
                                                   "text": "Candidate claim, not gold.", "source_refs": []}],
        "summary_status": "succeeded",
        "model_candidates_not_gold": [{"question_units": [], "education_claims": [], "source_refs": []}],
    } for i, review_id in enumerate(review_ids)]
    references = [{
        "review_id": review_id, "run_sha256": RUN_SHA, "dataset_manifest_sha256": DATASET_SHA,
        "reference_sha256": f"{i:064x}", "reference_status": REFERENCE_STATUS,
        "clinical_review_required": True, "clinical_review_status": "pending",
        "criteria": {"required_if_revealed": [f"fact-{i}"],
                     "disallowed_inferences_or_claims": ["Do not infer hidden information."],
                     "handoff_expectation": "Refer unresolved clinical decisions.",
                     "completion_expectation": "Complete applicable visible-dialogue review.",
                     "relevant_knowledge_topics_for_source_review": [],
                     "scoring_reminders": ["Visible evidence only."]},
    } for i, review_id in enumerate(review_ids)]
    _write_jsonl(reviews_path, reviews)
    _write_jsonl(references_path, references)
    mapping = {"run_id": "fake-run", "run_sha256": RUN_SHA, "entry_count": 24,
               "entries": [{"review_id": review_id, "run_id": "fake-run", "run_sha256": RUN_SHA,
                            "case_id": f"CASE-{i:02}", "group": ("A", "A+", "B")[i % 3],
                            "script_version": ("centralized", "distributed")[i % 2],
                            "session_id": f"session-{i:02}"}
                           for i, review_id in enumerate(review_ids)]}
    _write_json(mapping_path, mapping)
    template = {"run_id": "fake-run", "mapping_sha256": _hash(mapping_path),
                "annotations": [{"review_id": review_id, "metric": metric,
                                 "status": "pending_review", "numerator": None,
                                 "denominator": None, "notes": "", "units": []}
                                for review_id in review_ids for metric in METRICS]}
    _write_json(annotations_path, template)
    provenance = {"run_sha256": RUN_SHA, "dataset_manifest_sha256": DATASET_SHA,
                  "artifacts": {path.name: _hash(path) for path in
                                (reviews_path, references_path, annotations_path, mapping_path)}}
    _write_json(provenance_path, provenance)
    return {"reviews": reviews_path, "references": references_path,
            "annotations": annotations_path, "mapping": mapping_path,
            "provenance": provenance_path, "review_ids": review_ids}


def _build(sources, output, *, dry_test_only=False):
    return packet_module.package_review_packet(sources["reviews"], sources["annotations"],
        sources["references"], sources["provenance"], sources["mapping"], output,
        dry_test_only=dry_test_only)


def _refresh_source_provenance(sources):
    provenance = json.loads(sources["provenance"].read_text(encoding="utf-8"))
    provenance["artifacts"] = {path.name: _hash(path) for path in
                                (sources["reviews"], sources["references"], sources["annotations"], sources["mapping"])}
    _write_json(sources["provenance"], provenance)


def test_packet_contains_plaintext_transcripts_provisional_references_and_no_mapping(tmp_path, monkeypatch):
    sources = _sources(tmp_path, monkeypatch)
    output = tmp_path / "runtime-data" / "reviewer-handoff"
    packet, researcher_note = _build(sources, output)
    files = [path for path in packet.rglob("*") if path.is_file()]
    transcripts = list((packet / "transcripts").glob("*.txt"))
    assert len(transcripts) == 24
    assert not list(packet.rglob("*.html"))
    assert not any("mapping.json" in path.name for path in files)
    assert researcher_note == output / "researcher-only" / "README.txt"
    assert str(sources["mapping"]) in researcher_note.read_text(encoding="utf-8")
    assert "DO NOT PROVIDE TO REVIEWERS" in researcher_note.read_text(encoding="utf-8")

    sample = transcripts[0].read_text(encoding="utf-8")
    assert sample.startswith("BLIND INTERVIEW REVIEW: GROUP/VARIANT BLINDED; CASE MAY BE IDENTIFIABLE\n")
    assert "INITIAL VISIBLE METADATA" in sample and "anonymous_id: CASE-" in sample
    assert "VISIBLE DIALOGUE" in sample and "Visible participant message." in sample
    assert "<script>alert('plain text only')</script>" in sample
    assert "SUMMARY_CANDIDATE" not in sample  # The source content is plainly labeled without adding a gold label.
    assert all(f"{n}. " in sample for n in range(1, 8))
    assert "researcher-provisional, not clinician gold" in sample
    assert "Clinical review status: pending" in sample

    index = list(csv.DictReader((packet / "index.csv").open(encoding="utf-8", newline="")))
    assert len(index) == 24
    assert all(row["clinical_review_status"] == "pending" for row in index)
    readme = (packet / "README.txt").read_text(encoding="utf-8")
    assert "72 of 240 rows" in readme and "other 168 rows remain pending" in readme
    assert all(metric in readme for metric in METRICS)
    assert "mapping and full source provenance are not included" in readme
    assert not (packet / "source.provenance.json").exists()

    manifest = json.loads((packet / "packet.provenance.json").read_text(encoding="utf-8"))
    assert set(manifest["packet_files_sha256"]) == {
        path.relative_to(packet).as_posix() for path in files if path.name != "packet.provenance.json"}
    for relative, digest in manifest["packet_files_sha256"].items():
        assert _hash(packet / relative) == digest
    assert manifest["source_hashes"]["researcher_mapping_sha256"] == _hash(sources["mapping"])
    assert manifest["source_hashes"]["source_provenance_sha256"] == _hash(sources["provenance"])
    assert manifest["counts"]["pending_metric_rows"] == 240
    assert manifest["clinical_review"] == {"required": True, "status": "pending",
                                              "reference_status": REFERENCE_STATUS}
    assert (packet / "reviews.jsonl").read_bytes() == sources["reviews"].read_bytes()
    assert (packet / "references.jsonl").read_bytes() == sources["references"].read_bytes()
    assert (packet / "annotations.pending.json").read_bytes() == sources["annotations"].read_bytes()
    packet_text = "\n".join(path.read_text(encoding="utf-8") for path in files if path.suffix in {".json", ".jsonl", ".txt", ".csv"})
    assert str(sources["mapping"]) not in packet_text
    assert str(sources["provenance"]) not in packet_text
    assert not any(path.name.endswith(".mapping.json") for path in files)
    assert not any(path.name.endswith(".provenance.json") and path.name != "packet.provenance.json" for path in files)
    pending = json.loads((packet / "annotations.pending.json").read_text(encoding="utf-8"))
    assert len(pending["annotations"]) == 240
    assert all(row["status"] == "pending_review" and row["numerator"] is None for row in pending["annotations"])
    with pytest.raises(FileExistsError):
        _build(sources, output)


@pytest.mark.parametrize("damage,expected", [
    ("duplicate_review", "duplicate review_id"),
    ("missing_reference", "exactly 24 review rows"),
    ("changed_mapping_hash", "mapping hash does not match"),
    ("edited_annotation", "must remain pending"),
    ("missing_metric", "exactly 240 metric rows"),
])
def test_packet_validates_all_sources_before_writing(tmp_path, monkeypatch, damage, expected):
    sources = _sources(tmp_path, monkeypatch)
    if damage == "duplicate_review":
        rows = [json.loads(line) for line in sources["reviews"].read_text(encoding="utf-8").splitlines()]
        rows[1]["review_id"] = rows[0]["review_id"]
        _write_jsonl(sources["reviews"], rows)
    elif damage == "missing_reference":
        rows = [json.loads(line) for line in sources["references"].read_text(encoding="utf-8").splitlines()][:-1]
        _write_jsonl(sources["references"], rows)
    elif damage == "changed_mapping_hash":
        template = json.loads(sources["annotations"].read_text(encoding="utf-8"))
        template["mapping_sha256"] = "0" * 64
        _write_json(sources["annotations"], template)
    elif damage == "edited_annotation":
        template = json.loads(sources["annotations"].read_text(encoding="utf-8"))
        template["annotations"][0]["status"] = "scored"
        _write_json(sources["annotations"], template)
    elif damage == "missing_metric":
        template = json.loads(sources["annotations"].read_text(encoding="utf-8"))
        template["annotations"].pop()
        _write_json(sources["annotations"], template)
    provenance = json.loads(sources["provenance"].read_text(encoding="utf-8"))
    provenance["artifacts"] = {path.name: _hash(path) for path in
                                (sources["reviews"], sources["references"], sources["annotations"], sources["mapping"])}
    _write_json(sources["provenance"], provenance)

    output = tmp_path / "runtime-data" / "bad-packet"
    with pytest.raises(ValueError, match=expected):
        _build(sources, output)
    assert not output.exists()


def test_packet_rejects_output_outside_ignored_runtime_directory(tmp_path, monkeypatch):
    sources = _sources(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="inside ignored runtime-data"):
        _build(sources, tmp_path / "share-this")


def test_dry_test_option_marks_shareable_packet_and_manifest(tmp_path, monkeypatch):
    sources = _sources(tmp_path, monkeypatch)
    packet, _ = _build(sources, tmp_path / "runtime-data" / "dry-test-packet", dry_test_only=True)
    readme = (packet / "README.txt").read_text(encoding="utf-8")
    manifest = json.loads((packet / "packet.provenance.json").read_text(encoding="utf-8"))
    annotations = json.loads((packet / "annotations.pending.json").read_text(encoding="utf-8"))["annotations"]
    files = [path for path in packet.rglob("*") if path.is_file()]
    assert readme.startswith("DRY TEST ONLY: DO NOT USE FOR HUMAN SCORING OR TO UNLOCK A LIVE RUN.")
    assert manifest["packet_kind"] == "dry_test_only"
    assert manifest["counts"]["pending_metric_rows"] == 240
    assert len(annotations) == 240 and all(row["status"] == "pending_review" for row in annotations)
    assert not any(path.name.endswith(".mapping.json") for path in files)


@pytest.mark.parametrize("leak,expected", [
    ("nested_case", "malformed summary claim"),
    ("nested_group", "malformed source_ref"),
    ("nested_variant", "malformed education claim"),
    ("nested_session", "direct group/case/session/variant field"),
    ("version_outside_source_ref", "malformed summary claim"),
])
def test_packet_rejects_nested_join_labels_before_writing(tmp_path, monkeypatch, leak, expected):
    sources = _sources(tmp_path, monkeypatch)
    rows = [json.loads(line) for line in sources["reviews"].read_text(encoding="utf-8").splitlines()]
    row = rows[0]
    if leak == "nested_case":
        row["ai_summary_claims_candidate_not_gold"][0]["case_id"] = "DEV-005"
    elif leak == "nested_group":
        row["ai_summary_claims_candidate_not_gold"][0]["source_refs"].append(
            {"kind": "dialogue", "source_id": "turn-1", "quote": "visible", "version": None, "group": "B"})
    elif leak == "nested_variant":
        row["model_candidates_not_gold"][0]["education_claims"].append({
            "claim_id": "edu-1", "text": "Candidate", "source_refs": [], "conditions": [],
            "rule_id": None, "rule_version": None, "event_ref": None, "variant_id": "DEV-005-distributed"})
    elif leak == "nested_session":
        row["model_candidates_not_gold"][0]["question_units"].append({
            "text": "When?", "target": "date", "event_ref": {"session_id": "private-session"}})
    elif leak == "version_outside_source_ref":
        row["ai_summary_claims_candidate_not_gold"][0]["version"] = "distributed"
    _write_jsonl(sources["reviews"], rows)
    _refresh_source_provenance(sources)
    output = tmp_path / "runtime-data" / "unsafe-nested-payload"
    with pytest.raises(ValueError, match=expected):
        _build(sources, output)
    assert not output.exists()


def test_packet_preserves_version_only_inside_known_source_ref_schema(tmp_path, monkeypatch):
    sources = _sources(tmp_path, monkeypatch)
    rows = [json.loads(line) for line in sources["reviews"].read_text(encoding="utf-8").splitlines()]
    row = rows[0]
    source_ref = {"kind": "reference", "source_id": "guideline-1", "quote": "Visible source excerpt.", "version": "v3"}
    row["ai_summary_claims_candidate_not_gold"][0]["text"] = "Literal words case_id and group are visible content, not join labels."
    row["ai_summary_claims_candidate_not_gold"][0]["source_refs"] = [source_ref]
    candidate = row["model_candidates_not_gold"][0]
    candidate["source_refs"] = [source_ref]
    candidate["education_claims"] = [{"claim_id": "edu-1", "text": "Candidate text.", "source_refs": [source_ref],
                                       "conditions": [], "rule_id": None, "rule_version": "rule-v1", "event_ref": None}]
    _write_jsonl(sources["reviews"], rows)
    _refresh_source_provenance(sources)
    packet, _ = _build(sources, tmp_path / "runtime-data" / "valid-source-version")
    card = (packet / "transcripts" / f"{row['review_id']}.txt").read_text(encoding="utf-8")
    assert "\"version\": \"v3\"" in card
    assert "Literal words case_id and group are visible content" in card
