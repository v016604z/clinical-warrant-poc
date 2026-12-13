"""Offline end-to-end acceptance using captured-shape CDC HTML fixtures."""

import hashlib
import json
from pathlib import Path

from cdc_test_helpers import build_snapshot
from clinical_warrant.interfaces.cli import main
from clinical_warrant.modules.knowledge_base.bundle_exporter import export_candidate_bundle
from clinical_warrant.modules.knowledge_base.infrastructure.adapters import CdcQaAdapter
from clinical_warrant.modules.knowledge_base.infrastructure.run_io import read_run


def _tree_hashes(root: Path) -> dict[str, str]:
    paths = [root / "qa.jsonl", root / "manifest.json", *sorted((root / "raw").rglob("*"))]
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths if path.is_file()
    }


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_html_fixture_crawl_build_bundle_preserves_source_and_verifies_snapshots(tmp_path):
    snapshot = tmp_path / "snapshot"
    assert build_snapshot(snapshot)["complete"] is True
    source_hashes_before = _tree_hashes(snapshot)
    raw_records = _jsonl(snapshot / "qa.jsonl")
    source_manifest = json.loads((snapshot / "manifest.json").read_text(encoding="utf-8"))
    verified_paths = {page["raw_snapshot"] for page in source_manifest["pages"]
                      if page.get("kind") != "category" and page.get("raw_snapshot")}
    adapter = CdcQaAdapter(source_manifest, intended_use="e2e_test_only", usage_decision="allowed",
                           verified_snapshot_paths=verified_paths)
    source_records = {record.source_record_id: record for record in map(adapter.adapt, raw_records)}
    output = tmp_path / "kb-run"
    bundle_dir = tmp_path / "bundle"

    assert main([
        "kb", "build", "--adapter", "cdc_qa", "--source-root", str(snapshot),
        "--input", str(snapshot / "qa.jsonl"), "--output-dir", str(output),
        "--intended-use", "e2e_test_only", "--usage-decision", "allowed",
        "--as-of", "2026-12-09", "--stale-after-days", "10000",
    ]) == 0
    assert main(["kb", "validate", "--dataset", str(output)]) == 0

    run = read_run(output)
    report = run.quality_report
    documents = {document.source["source_record_id"]: document for document in run.documents}
    assert report["input_count"] == len(raw_records) == len(source_records) == len(documents)
    assert report["rejected_count"] == len(run.rejected) == 0
    assert report["document_count"] == len(raw_records)
    assert report["missing_source_date_count"] == len(raw_records)
    assert "snapshot_not_verified" not in report["flag_counts"]
    assert report["ready_count"] > 0 and report["chunk_count"] > 0

    raw_by_id = {record["id"]: record for record in raw_records}
    for source_id, document in documents.items():
        source = source_records[source_id]
        raw = raw_by_id[source_id]
        expected_source = {
            **source.to_dict()["provenance"], "dataset_id": source.dataset_id,
            "source_record_id": source_id,
        }
        assert document.to_dict()["source"] == expected_source
        assert document.to_dict()["metadata"] == source.to_dict()["metadata"]
        assert document.source["source_updated_at"] is None
        assert document.source["raw_snapshot"] == raw["raw_snapshot"]
        assert document.metadata["snapshot_evidence_status"] == "manifest_hash_verified"
        assert document.metadata["answer_text"] == raw["answer_text"]
        assert "第一項" in document.content_text and "第二項" in document.content_text
        assert "第一項" in document.content_text and "第二項" in document.content_text
        assert document.to_dict()["metadata"]["source_attachments"] == raw["attachments"]
        assert all(item["included"] is False for item in document.attachments)
        assert document.source["rights"]["usage_decision"] == "allowed"

    documents_by_id = {document.document_id: document for document in run.documents}
    chunks_by_document: dict[str, list] = {}
    for chunk in run.chunks:
        document = documents_by_id[chunk.document_id]
        chunk.validate_reference(document, run.manifest["chunking_config"])
        assert chunk.source_locator == document.source["source_locator"]
        assert chunk.text == document.content_text[chunk.char_start:chunk.char_end]
        chunks_by_document.setdefault(chunk.document_id, []).append(chunk)
    for document in run.documents:
        if document.quality["status"] == "ready":
            chunks = chunks_by_document[document.document_id]
            assert chunks and chunks[0].char_start == 0
            assert chunks[-1].char_end == len(document.content_text)

    table_document = next(document for document in run.documents if "保留表格內容" in document.content_text)
    assert "方式 | 說明" in table_document.content_text
    assert "例子 | 保留表格內容" in table_document.content_text
    assert table_document.attachments[0]["locator"].endswith("/File/guide.pdf")
    assert table_document.quality["status"] == "needs_review"
    assert table_document.document_id not in chunks_by_document

    result = export_candidate_bundle(output, bundle_dir, snapshot_id="fixture-snapshot")
    bundle = json.loads((bundle_dir / "knowledge_bundle.candidate.json").read_text(encoding="utf-8"))
    assert result.source_count == len(raw_records)
    assert bundle["status"] == "candidate" and bundle["rules"] == []
    assert len(bundle["sources"]) == len(raw_records)
    assert all(source["allowed_uses"] == [] for source in bundle["sources"])
    assert all(source["source_updated_at"] is None for source in bundle["sources"])
    assert all(source["source_metadata"]["snapshot_evidence_status"] == "manifest_hash_verified"
               for source in bundle["sources"])
    bundled_table = next(source for source in bundle["sources"] if "保留表格內容" in source["text"])
    assert bundled_table["chunk_coverage_status"] == "no_chunks"
    assert bundled_table["attachments"][0]["included"] is False
    assert any(source["chunk_refs"] for source in bundle["sources"])
    assert _tree_hashes(snapshot) == source_hashes_before
