from pathlib import Path
import sys

from scripts.dev005_live_safety import read_checkpoint_snapshot, sanitize_diagnostic_text
from scripts.run_dev005_safely import EXPECTED, OFFICIAL_BASE_URL, _validate_config, capture_child
import pytest


def test_sanitizer_redacts_credentials_but_preserves_winerror_and_path():
    sentinel = "sk-proj-FAKE_SENTINEL_0123456789abcdef"
    diagnostic = (
        f"error: [WinError 32] sharing violation for C:\\Project\\clinical\\runtime-data\\run.json; "
        f"OPENAI_API_KEY={sentinel}\nAuthorization: Bearer {sentinel}\n"
        f"provider body token=token-FAKE_SENTINEL_987654321"
    )

    safe = sanitize_diagnostic_text(diagnostic, sentinel)

    assert sentinel not in safe
    assert "[REDACTED]" in safe
    assert "OPENAI_API_KEY=[REDACTED]" in safe
    assert "[REDACTED_TOKEN]" in safe
    assert "[WinError 32]" in safe
    assert "C:\\Project\\clinical\\runtime-data\\run.json" in safe


def test_checkpoint_reader_retries_sharing_violation_and_reads_after_close(tmp_path, monkeypatch):
    target = tmp_path / "run.json"
    target.write_text('{"status":"running","calls_reserved":1}', encoding="utf-8")
    original_open = Path.open
    calls = 0

    def sharing_violation_once(path, *args, **kwargs):
        nonlocal calls
        if path == target and calls == 0:
            calls += 1
            raise PermissionError(32, "sharing violation", str(path))
        if path == target:
            calls += 1
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", sharing_violation_once)
    snapshot = read_checkpoint_snapshot(target, attempts=3, retry_delay=0)

    assert calls == 2
    assert snapshot == {"status": "running", "calls_reserved": 1}


def test_launcher_capture_keeps_safe_winerror_path_and_redacts_fake_key():
    sentinel = "sk-proj-FAKE_SENTINEL_0123456789abcdef"
    message = (
        f"error: [WinError 5] access denied: C:\\Project\\clinical\\runtime-data\\run.json; "
        f"OPENAI_API_KEY={sentinel}; Authorization: Bearer {sentinel}"
    )
    code, stdout, stderr = capture_child(
        [sys.executable, "-c", "import sys; sys.stderr.write(sys.argv[1])", message],
        secret=sentinel,
    )

    assert code == 0
    assert stdout == ""
    assert sentinel not in stderr
    assert "[WinError 5]" in stderr
    assert "C:\\Project\\clinical\\runtime-data\\run.json" in stderr
    assert "OPENAI_API_KEY=[REDACTED]" in stderr


@pytest.mark.parametrize("mutation", [
    lambda config: config.update(input_cost_per_1k=0),
    lambda config: config.update(time_anchor="2026-12-09T00:00:00+08:00"),
    lambda config: config.update(unapproved_field=True),
    lambda config: config.pop("output_cost_per_1k"),
    lambda config: config.update(total_calls_budget=True),
])
def test_launcher_rejects_config_changes_that_break_the_locked_contract(mutation):
    config = dict(EXPECTED)
    mutation(config)

    with pytest.raises(ValueError):
        _validate_config(config)


def test_launcher_accepts_exact_remaining_budget_config():
    _validate_config(dict(EXPECTED))


def test_launcher_pins_official_api_destination():
    assert OFFICIAL_BASE_URL == "https://api.openai.com/v1"
