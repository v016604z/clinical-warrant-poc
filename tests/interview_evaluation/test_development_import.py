import hashlib
import json
import shutil
from pathlib import Path

import pytest

from clinical_warrant.modules.interview_evaluation.dataset import DatasetError, load_dataset
from clinical_warrant.modules.interview_evaluation.development import DevelopmentImportError, build_package


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "data/incoming/dev_hiv_interview_cases_v1"
SOURCE_FILES = ("README.md", "manifest.json", "validate.py", "cases.jsonl", "variants.jsonl", "review_references.jsonl")


def _json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _jsonl(path: Path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_import_produces_isolated_loadable_package_and_preserves_source(tmp_path):
    source_hashes = {name: hashlib.sha256((SOURCE / name).read_bytes()).hexdigest() for name in SOURCE_FILES}
    output = tmp_path / "dev_hiv_interview_v1"

    build_package(SOURCE, output)
    package = load_dataset(output)

    assert len(package["cases"]) == 8
    assert {case["case_id"] for case in package["cases"]} == {f"DEV-{n:03}" for n in range(1, 9)}
    assert package["manifest"]["time_anchor"] == "2026-12-08T00:00:00+08:00"
    assert package["knowledge_bundle"]["status"] == "awaiting_reviewed_sources"
    assert package["knowledge_bundle"]["sources"] == []
    assert package["knowledge_bundle"]["rules"] == []

    by_id = {case["case_id"]: case for case in package["cases"]}
    raw_cases = {case["case_id"]: case for case in _jsonl(SOURCE / "cases.jsonl")}
    raw_variants = _jsonl(SOURCE / "variants.jsonl")
    raw_references = {ref["case_id"]: ref for ref in _jsonl(SOURCE / "review_references.jsonl")}
    for case_id, row in by_id.items():
        assert row["initial_metadata"]["anonymous_id"] == case_id
        assert row["initial_metadata"]["self_gender"] in {"male", "female"}
        assert row["initial_metadata"]["version"] == "development-metadata-v1"
        script = row["script"]
        assert set(script["versions"]) == {"centralized", "distributed"}
        assert script["versions"]["centralized"]["variant_type"] == "concentrated"
        assert script["versions"]["distributed"]["variant_type"] == "distributed"
        assert all(fact["source_status"] != "not_defined" for fact in script["facts"].values())
        assert all(fact["source_field"] != "self_reported_gender" for fact in script["facts"].values())
        assert row["profile"]["source_private"]["case"] == raw_cases[case_id]
        assert row["profile"]["source_private"]["variants"] == [v for v in raw_variants if v["case_id"] == case_id]
        assert row["reference_spec"]["source_private"]["review_reference"] == raw_references[case_id]
        for version in script["versions"].values():
            assert all(response["question_patterns"] for response in version["responses"])
            assert all("source_event_id" in response for response in version["responses"])
            source_variant = next(v for v in raw_variants if v["variant_id"] == version["variant_id"])
            assert version["variant_type"] == source_variant["variant_type"]
            assert version["opening"] == source_variant["first_patient_message"]
            assert version["opening_reveals"] == source_variant["initially_revealed_fact_ids"]
            assert version["spontaneous_events"] == source_variant["scripted_spontaneous_events"]
            for response in version["responses"]:
                if response.get("source_event_id"):
                    assert response["event_ref"]
                    assert response["event_ref"]["public_label"] in version["opening"]
            for normalized, source_response in zip(version["responses"], raw_cases[case_id]["patient_response_catalog"]):
                assert normalized["reply"] == source_response["answer"]
                assert normalized["reveals"] == source_response["reveals"]
                assert normalized["source_event_id"] == source_response.get("event_id")

    d5 = by_id["DEV-005"]["script"]
    assert d5["facts"]["d5_wrong"]["status"] == "known"
    assert d5["facts"]["d5_wrong"]["source_status"] == "superseded"
    correction = d5["versions"]["centralized"]["spontaneous_events"][0]
    assert correction["supersedes"] == ["d5_wrong"]
    assert correction["reveal_fact_ids"] == ["d5_correct"]
    d6_distributed = by_id["DEV-006"]["script"]["versions"]["distributed"]
    assert all(response.get("event_ref") and response["event_ref"]["public_label"] in d6_distributed["opening"]
               for response in d6_distributed["responses"] if response.get("source_event_id"))
    assert {r["intent_id"]: r["event_ref"]["public_label"] for r in d6_distributed["responses"]
            if r["intent_id"] in {"earlier_event", "recent_event"}} == {
                "earlier_event": "之前也有過另一段接觸", "recent_event": "最近跟伴侶有發生性行為"}
    assert not any("source_event_id" in response.get("event_ref", {})
                   for response in d6_distributed["responses"])
    d4_centralized = by_id["DEV-004"]["script"]["versions"]["centralized"]
    assert all(response["event_ref"]["public_label"] == "發生肛交"
               for response in d4_centralized["responses"] if response.get("source_event_id"))

    for name, expected in source_hashes.items():
        assert hashlib.sha256((SOURCE / name).read_bytes()).hexdigest() == expected
        assert _json(output / "provenance.json")["source_files"][name]["sha256"] == expected
    for path in output.glob("*.json"):
        assert b"\r\n" not in path.read_bytes()

    with pytest.raises(FileExistsError):
        build_package(SOURCE, output)


def test_source_not_defined_facts_are_retained_only_in_private_raw_profile(tmp_path):
    output = tmp_path / "dev_hiv_interview_v1"
    build_package(SOURCE, output)
    package = load_dataset(output)
    by_id = {case["case_id"]: case for case in package["cases"]}

    d1 = by_id["DEV-001"]
    assert "d1_earlier" not in d1["script"]["facts"]
    assert any(fact["fact_id"] == "d1_earlier" and fact["status"] == "not_defined"
               for fact in d1["profile"]["source_private"]["case"]["hidden_profile"]["facts"])
    assert d1["script"]["metadata_fact_map"]["self_gender"] == "dev-001_gender"
    assert d1["initial_metadata"]["self_gender"] == "male"

    # Review references remain in their private package file; they are not task or knowledge input.
    assert "source_private" in d1["reference_spec"]
    assert "source_private" not in package["task_policy"]
    assert "source_private" not in package["knowledge_bundle"]


@pytest.mark.parametrize("mutation", ["held_out", "unknown_fact"])
def test_import_rejects_relabelled_or_dangling_sources_without_publishing(tmp_path, mutation):
    source = tmp_path / "source"
    source.mkdir()
    for name in SOURCE_FILES:
        shutil.copyfile(SOURCE / name, source / name)
    if mutation == "held_out":
        manifest_path = source / "manifest.json"
        manifest = _json(manifest_path)
        manifest["dataset_kind"] = "held_out"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    else:
        variants_path = source / "variants.jsonl"
        variants = _jsonl(variants_path)
        variants[0]["initially_revealed_fact_ids"].append("fact-that-does-not-exist")
        variants_path.write_text("".join(json.dumps(v, ensure_ascii=False) + "\n" for v in variants), encoding="utf-8", newline="\n")
    output = tmp_path / "normalized"

    with pytest.raises(DevelopmentImportError):
        build_package(source, output)
    assert not output.exists()


def test_loader_rejects_development_package_relabelled_as_held_out(tmp_path):
    output = tmp_path / "normalized"
    build_package(SOURCE, output)
    manifest_path = output / "manifest.json"
    manifest = _json(manifest_path)
    manifest["dataset_kind"] = "held_out"
    manifest["split"] = "held_out"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")

    with pytest.raises(DatasetError, match="origin_dataset_kind"):
        load_dataset(output)
