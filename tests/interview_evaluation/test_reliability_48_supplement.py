import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from pathlib import PurePosixPath
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))

import build_interview_reliability_48_supplement as supplement


BASELINE_ARCHIVE_COMMIT = "14d33516e42d2828b73c9c778648dba42dd9e94c"
BASELINE_ARCHIVE_PREFIX = "evaluation-results/fixed-script-48/"


@pytest.fixture(scope="session")
def original_48_archive(tmp_path_factory):
    """Export the complete, committed baseline archive without touching worktree data."""
    export_root = tmp_path_factory.mktemp("fixed-script-48-git-archive")
    zip_path = export_root / "fixed-script-48.zip"
    result = subprocess.run(
        ["git", "archive", "--format=zip", f"--output={zip_path}", BASELINE_ARCHIVE_COMMIT,
         "--", "evaluation-results/fixed-script-48"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        pytest.fail(
            "required fixed-script-48 baseline Git archive is unavailable; "
            f"git archive exited {result.returncode}: {result.stderr.strip()}"
        )

    archive = export_root / "evaluation-results" / "fixed-script-48"
    archive.mkdir(parents=True)
    seen = set()
    with ZipFile(zip_path) as bundle:
        for item in bundle.infolist():
            name = item.filename
            relative = PurePosixPath(name)
            normalized = name.rstrip("/")
            if ("\\" in name or relative.is_absolute() or ".." in relative.parts
                    or normalized not in {"evaluation-results", "evaluation-results/fixed-script-48"}
                    and not name.startswith(BASELINE_ARCHIVE_PREFIX)):
                pytest.fail(f"unsafe path in Git archive fixture: {name!r}")
            suffix = PurePosixPath(*relative.parts[2:])
            if not suffix.parts:
                continue
            target = archive.joinpath(*suffix.parts)
            if target in seen:
                pytest.fail(f"duplicate path in Git archive fixture: {name!r}")
            seen.add(target)
            if not target.resolve().is_relative_to(archive.resolve()):
                pytest.fail(f"Git archive fixture path escapes extraction root: {name!r}")
            mode = item.external_attr >> 16
            if stat.S_ISLNK(mode):
                pytest.fail(f"symlink is not allowed in Git archive fixture: {name!r}")
            if item.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(bundle.read(item))

    if not (archive / "artifact_manifest.json").is_file():
        pytest.fail("Git archive fixture did not contain artifact_manifest.json")
    return archive


def test_diagnostic_usage_includes_finalize_and_all_tokens():
    raw = json.loads(supplement.NEW_RUN.read_text(encoding="utf-8-sig"))
    usage = supplement.stage_usage(raw["schedule"][0], require_complete=True)

    assert usage["attempts"] == raw["model_calls"] == 16
    assert usage["stages"]["finalize"]["attempts"] == 1
    assert usage["input_tokens_reported"] == 390_129
    assert usage["output_tokens_reported"] == 9_768
    assert usage["total_tokens_reported"] == 399_897
    assert usage["token_complete"] is True


def test_replacement_statistics_preserve_baseline_and_add_diagnostic(original_48_archive):
    data = supplement.build_payload(original_48_archive, supplement.NEW_RUN)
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


def test_supplement_readme_states_run_comparison_and_cost_limits(original_48_archive):
    data = supplement.build_payload(original_48_archive, supplement.NEW_RUN)
    text = supplement._supplement_readme(data)

    for required in ("13", "16", "259,104 + 7,321", "390,129 + 9,768", "$0.0295709", "$0.0438969",
                     "111 個實驗程式檔", "實際費用不明", "本次補跑未重現先前 HTTP 400；根因未確認",
                     "--output-dir", "不會覆寫已存在"):
        assert required in text


def test_build_payload_rejects_modified_archive_artifact(original_48_archive, tmp_path):
    copied_archive = tmp_path / "fixed-script-48-tampered-copy"
    shutil.copytree(original_48_archive, copied_archive)
    changed = copied_archive / "supplement/reviewer-2/transcripts/R25.txt"
    changed.write_bytes(changed.read_bytes() + b"\n")

    with pytest.raises(supplement.SupplementError, match="artifact manifest mismatch:"):
        supplement.build_payload(copied_archive, supplement.NEW_RUN)
