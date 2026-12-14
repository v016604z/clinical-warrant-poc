from pathlib import Path
import json

import pytest

from tools.integrate_interview_reliability_48 import (
    IntegrationError,
    RunFile,
    SessionRecord,
    _project_fixed_review,
    _reviewer_payload,
    _resolve_v4_batch_run,
)


def test_rebases_original_windows_absolute_path_to_selected_batch(tmp_path: Path):
    batch = tmp_path / "interview-reliability-v4-live-20261214-01"
    expected = batch / "DEV-002-B-distributed.json"
    path = _resolve_v4_batch_run(
        batch,
        r"C:\GitHub\clinical-warrant-poc\runtime-data\interview-reliability-v4-live-20261214-01\DEV-002-B-distributed.json",
        ("DEV-002", "B", "distributed"),
    )
    assert path == expected.resolve()


@pytest.mark.parametrize(
    "recorded_path",
    [
        r"C:\GitHub\clinical-warrant-poc\runtime-data\wrong-batch\DEV-002-B-distributed.json",
        r"C:\GitHub\clinical-warrant-poc\runtime-data\interview-reliability-v4-live-20261214-01\DEV-004-B-distributed.json",
        r"C:\GitHub\clinical-warrant-poc\runtime-data\..\interview-reliability-v4-live-20261214-01\DEV-002-B-distributed.json",
    ],
)
def test_rejects_mismatched_or_traversing_ledger_path(tmp_path: Path, recorded_path: str):
    batch = tmp_path / "interview-reliability-v4-live-20261214-01"
    with pytest.raises(IntegrationError):
        _resolve_v4_batch_run(batch, recorded_path, ("DEV-002", "B", "distributed"))


def test_reviewer_payload_uses_blinded_reference_in_xlsx_payload(monkeypatch):
    reference = {
        "notice": "DEV-005 reference",
        "required_if_revealed": [{
            "item": "DEV-005 item", "reference": "DEV-005 value", "condition": "visible",
            "disclosure_status": "已揭露", "turn_label": "第1則", "visible_excerpt": "DEV-005 quote",
        }],
        "disallowed_inferences_or_claims": [], "handoff_expectation": "", "completion_expectation": "",
    }
    monkeypatch.setattr(
        "tools.integrate_interview_reliability_48.build_reviewer_reference",
        lambda *_args, **_kwargs: reference,
    )
    run = RunFile(Path("source.json"), b"{}", "0" * 64, {"run_id": "run-1", "versions": {}})
    record = SessionRecord(run, {
        "case_id": "DEV-005", "group": "A", "script_version": "centralized", "session_id": "session-1",
        "summary_status": "succeeded", "final_output": {"summary_claims": [{"section": "main_needs", "text": "summary"}]},
        "visible_transcript": [{"role": "user", "text": "participant text"}],
    }, 0, "test")

    packets, transcript_rows = _reviewer_payload(
        [{"alias": "R01", "record": record}], {}, {"summary_faithfulness": "rule"}
    )
    serialized = str(transcript_rows[0]["reference"])
    assert "DEV-005" not in serialized
    assert transcript_rows[0]["reference"] == packets[0]["reference"]


def test_shared_rubric_projection_removes_case_code_and_records_source_hash():
    source = {
        "summary_completeness": "DEV-005 must preserve the correction.",
        "unnecessary_question_rate": "人工辨識所有實際回覆中的提問單元，不限模型自列 question_units。",
    }
    source_bytes = json.dumps(source, ensure_ascii=False).encode("utf-8")
    projected, provenance = _project_fixed_review(source, source_bytes)
    assert projected["summary_completeness"] == "有日期更正的個案 must preserve the correction."
    assert "DEV-005" not in json.dumps(projected, ensure_ascii=False)
    assert projected["unnecessary_question_rate"] == "人工辨識所有實際回覆中的提問單元，不限模型自行列出的提問項目。"
    assert provenance["source_sha256"]
    assert provenance["projected_sha256"]
    assert provenance["substitutions"] == [
        {"json_field": "summary_completeness", "from": "DEV-005", "to": "有日期更正的個案", "occurrences": 1},
        {"json_field": "unnecessary_question_rate", "from": "不限模型自列 question_units",
         "to": "不限模型自行列出的提問項目", "occurrences": 1},
    ]
