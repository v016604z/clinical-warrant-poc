import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
import shutil

import pytest

from clinical_warrant.interfaces.cli import main as cli_main
from clinical_warrant.modules.interview_evaluation.dataset import load_dataset
from clinical_warrant.modules.knowledge_base.bundle_exporter import (
    _REVIEW_CHECKS,
    export_candidate_bundle,
    publish_reviewed_bundle,
)
from tools.lock_interview_knowledge_bundle import lock_bundle


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "tests/fixtures/interview_engineering"


def _approved_bundle():
    return {"version": "cdc-hiv-20261209+approved.0123456789abcdef", "status": "approved",
            "sources": [{"id": "cdc-faq-1", "version": "sha256:source-v1", "status": "approved",
                         "scope_classification": "general_education", "scope_classification_verified": True,
                         "allowed_uses": ["patient_education"], "text": "A complete approved statement."}],
            "rules": []}


def _build_published_bundle(tmp_path):
    rights_path = tmp_path / "rights.json"
    rights_path.write_text(json.dumps({"status": "unknown", "statement": "Review is required.",
        "policy_locators": [], "intended_use": "fixture education review", "usage_decision": "unknown"}),
        encoding="utf-8")
    input_path = tmp_path / "faq.jsonl"
    row = {"id": "faq-runtime-e2e", "title": "HIV transmission FAQ",
           "text": ("This synthetic fixture describes general public health education only. "
                    "It contains no individualized medical condition, clinical threshold, "
                    "or treatment recommendation. Reuse requires explicit source review."),
           "source_name": "Fixture publisher", "source_url": "https://example.test/faq/runtime-e2e",
           "updated_at": "2026-12-01"}
    input_path.write_text(json.dumps(row, ensure_ascii=False) + "\n", encoding="utf-8")
    kb_run = tmp_path / "kb-run"
    assert cli_main(["kb", "build", "--adapter", "generic_jsonl", "--input", str(input_path),
                     "--output-dir", str(kb_run), "--dataset-id", "runtime_fixture",
                     "--attribution", "Fixture publisher", "--rights-config", str(rights_path),
                     "--as-of", "2026-12-09", "--stale-after-days", "1095"]) == 0

    candidate = tmp_path / "candidate"
    export_candidate_bundle(kb_run, candidate, snapshot_id="runtime-fixture")
    queue = json.loads((candidate / "review_queue.jsonl").read_text(encoding="utf-8").splitlines()[0])
    queue.update({"decision": "approved", "checks": {key: True for key in _REVIEW_CHECKS},
                  "reviewer": "fixture reviewer",
                  "reviewed_at_utc": datetime.now(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ"),
                  "reason": "The recorded source and currentness evidence were reviewed for this fixture use.",
                  "rights_review": {"decision": "allowed", "basis": "Fixture reuse basis explicitly reviewed."},
                  "scope_review": "general_education",
                  "scope_basis": "The text is general education without individual conditions."})
    published_dir = tmp_path / "published"
    publish_reviewed_bundle(candidate, [queue], published_dir, reviewer="fixture reviewer")
    return published_dir / "knowledge_bundle.json"


def test_lock_creates_new_package_with_manifest_hash_and_preserves_source(tmp_path):
    original_hashes = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in SOURCE.iterdir()}
    bundle_path = tmp_path / "published" / "knowledge_bundle.json"
    bundle_path.parent.mkdir()
    published_bytes = (json.dumps(_approved_bundle(), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    bundle_path.write_bytes(published_bytes)
    target = tmp_path / "new-versioned-dataset"

    result = lock_bundle(SOURCE, bundle_path, target)
    package = load_dataset(result)
    bundle_name = package["manifest"]["knowledge_bundle"]

    assert package["knowledge_bundle"] == _approved_bundle()
    assert package["manifest"]["knowledge_bundle_lock"]["version"] == _approved_bundle()["version"]
    assert package["file_hashes"][bundle_name] == hashlib.sha256((target / bundle_name).read_bytes()).hexdigest()
    assert (target / bundle_name).read_bytes() == published_bytes
    assert package["file_hashes"][bundle_name] == hashlib.sha256(published_bytes).hexdigest()
    assert package["manifest"]["knowledge_bundle_lock"]["source_dataset_manifest_sha256"] == hashlib.sha256(
        (SOURCE / "manifest.json").read_bytes()).hexdigest()
    assert {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in SOURCE.iterdir()} == original_hashes


@pytest.mark.parametrize("status", ["candidate", "unknown", None])
def test_lock_rejects_non_approved_bundle_without_creating_output(tmp_path, status):
    bundle = _approved_bundle()
    bundle["status"] = status
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(bundle), encoding="utf-8")
    target = tmp_path / "locked"

    with pytest.raises(ValueError):
        lock_bundle(SOURCE, bundle_path, target)
    assert not target.exists()


def test_lock_refuses_to_overwrite_an_existing_package(tmp_path):
    bundle_path = tmp_path / "bundle.json"
    bundle_path.write_text(json.dumps(_approved_bundle()), encoding="utf-8")
    target = tmp_path / "locked"
    shutil.copytree(SOURCE, target)
    with pytest.raises(FileExistsError):
        lock_bundle(SOURCE, bundle_path, target)


def test_real_exported_published_bundle_passes_runtime_gate_and_locks_to_new_dataset(tmp_path):
    published_path = _build_published_bundle(tmp_path)
    published_bytes = published_path.read_bytes()
    published_bundle = json.loads(published_bytes)
    assert published_bundle["status"] == "approved"
    assert published_bundle["sources"][0]["scope_classification_verified"] is True
    assert published_bundle["sources"][0]["review_resolution"]["resolved_flags"] == ["rights_unknown"]

    target = tmp_path / "locked-runtime-package"
    lock_bundle(SOURCE, published_path, target)
    package = load_dataset(target)
    bundle_name = package["manifest"]["knowledge_bundle"]
    assert package["knowledge_bundle"] == published_bundle
    assert (target / bundle_name).read_bytes() == published_bytes
    assert package["file_hashes"][bundle_name] == hashlib.sha256(published_bytes).hexdigest()
