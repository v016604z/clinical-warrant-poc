import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import build_interview_reliability_48_supplement as supplement


def test_diagnostic_usage_includes_finalize_and_all_tokens():
    raw = json.loads(supplement.NEW_RUN.read_text(encoding="utf-8-sig"))
    usage = supplement.stage_usage(raw["schedule"][0], require_complete=True)

    assert usage["attempts"] == raw["model_calls"] == 16
    assert usage["stages"]["finalize"]["attempts"] == 1
    assert usage["input_tokens_reported"] == 390_129
    assert usage["output_tokens_reported"] == 9_768
    assert usage["total_tokens_reported"] == 399_897
    assert usage["token_complete"] is True


def test_replacement_statistics_preserve_baseline_and_add_diagnostic():
    data = supplement.build_payload(ROOT / "evaluation-results/fixed-script-48", supplement.NEW_RUN)
    stats = data["statistics"]

    assert stats["selected_48"]["baseline"]["api_attempts_unique"] == 359
    replacement = stats["selected_48"]["replacement_adjusted"]
    assert replacement["session_entries"] == 48
    assert replacement["api_attempts_unique"] == 362
    assert replacement["input_tokens_reported"] == 5_965_319
    assert replacement["output_tokens_reported"] == 167_219
    assert replacement["token_usage_records_incomplete"] == 0
    assert replacement["summary_delivered"] == 48
    assert replacement["interview_completed"] == 42
    assert replacement["disclosure_complete"] == 42
    assert replacement["early_termination_count"] == 6

    all_consumed = stats["all_consumed"]["with_diagnostic"]
    assert all_consumed["session_entries"] == 66
    assert all_consumed["attempted_sessions"] == 50
    assert all_consumed["not_attempted_session_count"] == 16
    assert all_consumed["api_attempts_unique"] == 383
    assert all_consumed["input_tokens_reported"] == 6_341_988
    assert all_consumed["output_tokens_reported"] == 178_259
    assert all_consumed["token_usage_records_incomplete"] == 2
    assert data["comparison"]["result"] == "本次補跑未重現先前 HTTP 400；根因未確認。"


def test_preview_refuses_existing_path_without_touching_it(tmp_path):
    out = tmp_path / "existing"
    out.mkdir()
    sentinel = out / "keep.txt"
    sentinel.write_text("untouched", encoding="utf-8")

    try:
        supplement.build_archive_preview(Path("unused"), Path("unused"), Path("unused"), out)
    except supplement.SupplementError as exc:
        assert "refusing to overwrite" in str(exc)
    else:
        raise AssertionError("existing output path should be rejected")
    assert sentinel.read_text(encoding="utf-8") == "untouched"


def test_supplement_readme_states_run_comparison_and_cost_limits():
    data = supplement.build_payload(ROOT / "evaluation-results/fixed-script-48", supplement.NEW_RUN)
    text = supplement._supplement_readme(data)

    for required in ("13", "16", "259,104 + 7,321", "390,129 + 9,768", "$0.0295709", "$0.0438969",
                     "111 個實驗程式檔", "實際費用不明", "本次補跑未重現先前 HTTP 400；根因未確認",
                     "--output-dir", "不會覆寫已存在"):
        assert required in text
