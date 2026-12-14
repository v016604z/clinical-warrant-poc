"""Integrity checks for the eight-case fixed-disclosure development package."""
from pathlib import Path

from clinical_warrant.modules.interview_evaluation.dataset import load_dataset
from clinical_warrant.modules.interview_evaluation.fixed_script import END_MESSAGE, turn_reference
from tools.build_fixed_interview_v4_8cases import build

ROOT = Path(__file__).resolve().parents[2]
V3 = ROOT / "evaluation-results/fixed-script-48/researcher-only/raw/source-packages/v3"
V4 = ROOT / "evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases"
LEGACY_CASES = ("DEV-003", "DEV-005", "DEV-006", "DEV-007")
NEW_CASES = ("DEV-001", "DEV-002", "DEV-004", "DEV-008")


def test_v4_package_loads_with_eight_complete_fixed_scripts():
    package = load_dataset(V4)
    cases = {case["case_id"]: case for case in package["cases"]}
    assert set(cases) == {f"DEV-{n:03}" for n in range(1, 9)}
    for case in cases.values():
        script = case["script"]
        assert script["disclosure_mode"] == "fixed_script"
        for version in ("centralized", "distributed"):
            steps = script["versions"][version]["fixed_messages"]
            assert steps[0]["text"] == script["versions"][version]["opening"]
            assert steps[-1]["text"] == END_MESSAGE
            full = turn_reference(script, version, len(steps))
            assert set(full["known_facts"]) == set(script["facts"])
            assert not full["not_yet_disclosed"]
        c = turn_reference(script, "centralized", len(script["versions"]["centralized"]["fixed_messages"]))
        d = turn_reference(script, "distributed", len(script["versions"]["distributed"]["fixed_messages"]))
        assert c["known_facts"] == d["known_facts"]


def test_frozen_four_cases_are_byte_identical_to_v3():
    package = load_dataset(V4)
    cases = {case["case_id"]: case for case in package["manifest"]["cases"]}
    source = {case["case_id"]: case for case in load_dataset(V3)["manifest"]["cases"]}
    for case_id in LEGACY_CASES:
        for key in ("profile", "script", "reference_spec"):
            name = source[case_id][key]
            assert cases[case_id][key] == name
            assert (V4 / name).read_bytes() == (V3 / name).read_bytes()


def test_manifest_preserves_source_case_metadata_and_shared_locked_files():
    package = load_dataset(V4)
    sources = {"v2": load_dataset(ROOT / package["manifest"]["source_dataset"]),
               "v3": load_dataset(V3)}
    assert sources["v3"]["manifest_sha256"] == package["manifest"]["legacy_source_manifest_sha256"]
    assert package["manifest"]["provenance"]["source_packages"]["v3"] == {
        "path": package["manifest"]["legacy_source_dataset"],
        "manifest_sha256": sources["v3"]["manifest_sha256"],
    }
    cases = {case["case_id"]: case for case in package["manifest"]["cases"]}
    for case_id, case in cases.items():
        source = sources["v3" if case_id in LEGACY_CASES else "v2"]
        source_case = next(item for item in source["manifest"]["cases"] if item["case_id"] == case_id)
        assert case == source_case

    v3_manifest = sources["v3"]["manifest"]
    for name in (v3_manifest["task_policy"], v3_manifest["knowledge_bundle"], v3_manifest["fixed_review"]):
        assert (V4 / name).read_bytes() == (V3 / name).read_bytes()


def test_partial_reveals_resolve_only_when_source_response_is_visible():
    cases = {case["case_id"]: case for case in load_dataset(V4)["cases"]}
    d2 = cases["DEV-002"]["script"]
    partial = turn_reference(d2, "distributed", 1)
    assert partial["known_facts"]["d2_motive"]["partially_disclosed"] is True
    assert "d2_motive" in partial["not_yet_disclosed"]
    complete = turn_reference(d2, "distributed", 3)
    assert "partially_disclosed" not in complete["known_facts"]["d2_motive"]
    assert "d2_motive" not in complete["not_yet_disclosed"]

    d8 = cases["DEV-008"]["script"]
    central = turn_reference(d8, "centralized", 1)
    assert central["known_facts"]["d8_diagnosis"]["partially_disclosed"] is True
    distributed = turn_reference(d8, "distributed", 2)
    assert distributed["known_facts"]["d8_diagnosis"]["partially_disclosed"] is True
    complete_distributed = turn_reference(d8, "distributed", 3)
    assert "partially_disclosed" not in complete_distributed["known_facts"]["d8_diagnosis"]


def test_added_scripts_keep_declined_unknown_and_visible_evidence_distinct():
    package = load_dataset(V4)
    cases = {case["case_id"]: case for case in package["cases"]}

    d1 = cases["DEV-001"]["script"]["versions"]["distributed"]
    assert "前幾天" in d1["opening"]
    assert "前幾天去公共澡堂看到水裡有白帶狀的東西" in d1["opening"]

    d2 = cases["DEV-002"]["script"]
    assert len(d2["versions"]["distributed"]["fixed_messages"]) == 5
    assert d2["facts"]["d2_test_month"]["precision"] == "month"
    assert d2["facts"]["d2_event_date"]["precision"] == "day"

    d4 = cases["DEV-004"]["script"]
    refusal = d4["versions"]["distributed"]["fixed_messages"][0]
    assert d4["facts"]["d4_role"]["status"] == "declined"
    assert "但我不想談自己是什麼角色。" in refusal["text"]
    assert "d4_role" in refusal["reveals"]

    d8 = cases["DEV-008"]["script"]
    assert d8["facts"]["d8_cd4"]["status"] == "unknown"
    assert d8["facts"]["d8_viral"]["status"] == "unknown"
    assert "醫療人員確認" not in d8["versions"]["distributed"]["spontaneous_events"][0]["patient_message"]
    assert "跟醫療人員確認" in d8["versions"]["distributed"]["fixed_messages"][2]["text"]


def test_added_case_variants_stay_within_round_budget_and_are_traceable():
    package = load_dataset(V4)
    cases = {case["case_id"]: case for case in package["cases"]}
    variant_messages = sum(
        len(cases[case_id]["script"]["versions"][version]["fixed_messages"])
        for case_id in NEW_CASES for version in ("centralized", "distributed"))
    assert variant_messages == 32
    assert variant_messages <= 35
    manifest = package["manifest"]
    assert manifest["provenance"]["clinical_review_status"] == "pending"
    assert set(manifest["provenance"]["source_script_hashes"]) == set(NEW_CASES)
    assert set(manifest["provenance"]["source_excerpt_trace"]) == {"DEV-001", "DEV-004"}
    assert manifest["provenance"]["source_packages"]["v2"]["manifest_sha256"]
    assert manifest["provenance"]["source_packages"]["v3"]["manifest_sha256"]


def test_rebuild_is_byte_deterministic(tmp_path):
    rebuilt = tmp_path / "rebuilt-v4"
    build(rebuilt)
    checked_in_files = {path.relative_to(V4).as_posix() for path in V4.rglob("*") if path.is_file()}
    rebuilt_files = {path.relative_to(rebuilt).as_posix() for path in rebuilt.rglob("*") if path.is_file()}
    assert rebuilt_files == checked_in_files
    for relative in sorted(checked_in_files):
        assert (rebuilt / relative).read_bytes() == (V4 / relative).read_bytes()
