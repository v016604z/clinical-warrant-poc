import json
from pathlib import Path
import subprocess
import uuid

import pytest

from tools import run_interview_reliability_batch as batch


def _base_config():
    return {
        "model": "gpt-6-luna", "max_rounds": 12, "max_calls": 70,
        "max_output_tokens": 4096, "time_anchor": "2026-12-08T00:00:00+08:00",
        "max_attempts": 3, "reasoning_effort": "none", "service_tier": "default",
        "repetitions": 1, "max_attempt_cost": 0.01,
        "total_calls_budget": 600, "total_cost_budget": 6,
    }


def _real_inputs():
    dataset = batch.load_dataset(batch.ROOT / batch.DEFAULT_DATASET)
    config = _base_config()
    return dataset, config, batch.runtime_versions()


def _test_lineage(versions):
    v3 = batch.load_dataset(batch.ROOT / batch.V3_DATASET)
    return {
        "runtime_versions": batch._stable_runtime_versions(versions),
        "v3_manifest_sha256": v3["manifest_sha256"],
        "v3_shared_file_sha256": v3["file_hashes"],
    }


def _fake_child_run(command, mode, config, dataset, versions, *, outcome="completed"):
    args = dict(zip(command, command[1:]))
    case_id = args["--case-id"]
    group = args["--group"]
    script_version = args["--script-version"]
    case = next(item for item in dataset["cases"] if item["case_id"] == case_id)
    count = len(case["script"]["versions"][script_version]["fixed_messages"])
    normal = (3 if group == "B" else 1) * count + 1
    calls = normal * 3 if outcome == "output_failure" else normal
    if outcome == "api_failure":
        calls = 1
    records = []
    model_calls = 0 if mode == "dry-run" else calls
    if model_calls:
        records = [{"input_tokens": None, "output_tokens": None} if outcome == "api_failure"
                   else {"input_tokens": 10, "output_tokens": 5} for _ in range(model_calls)]
    failure = None
    status = "completed"
    critical = None
    halt_reason = None
    execution_completed = True
    if outcome == "output_failure":
        status = "failed"
        failure = "model_output_failure"
    elif outcome == "api_failure":
        status = "failed"
        failure = "common_api_failure"
        critical = {"provider_type": "BadRequestError", "http_status": 400}
        halt_reason = "common_api_failure"
    elif outcome == "interrupted":
        status = "running"
        failure = None
        execution_completed = False
    child = {
        "run_id": str(uuid.uuid4()), "status": status, "dry_run": mode == "dry-run",
        "versions": {**versions, "manifest_sha256": dataset["manifest_sha256"],
                     "files": dataset["file_hashes"]},
        "config": {**config, "mode": "mock" if mode == "dry-run" else "live"},
        "schedule": [{"case_id": case_id, "group": group, "script_version": script_version,
                      "status": status, "failure_category": failure, "usage_records": records}],
        "calls_reserved": calls, "budget_charge": calls * float(config["max_attempt_cost"]),
        "model_calls": model_calls, "execution_completed": execution_completed,
        "critical_provider_error": critical, "halt_reason": halt_reason,
    }
    output = Path(args["--output"])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(child, ensure_ascii=False), encoding="utf-8")
    return subprocess.CompletedProcess(command, 0 if status == "completed" else 1, "", "")


def _run_fake(tmp_path, monkeypatch, mode="dry-run", outcomes=None):
    dataset, config, versions = _real_inputs()
    runtime_root = tmp_path / "runtime-data"
    output_dir = runtime_root / "interview-reliability-v4-test"
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    original_config = config_path.read_bytes()
    calls = []

    def fake_runner(command, *, cwd, env):
        calls.append(command)
        outcome = outcomes.get(len(calls), "completed") if outcomes else "completed"
        return _fake_child_run(command, mode, config, dataset, versions, outcome=outcome)

    monkeypatch.setattr(batch, "_load_inputs", lambda *args, **kwargs: (
        dataset, config, versions, batch.sha256_file(config_path),
        batch.EXPECTED_RUNTIME_SOURCE_SHA256, _test_lineage(versions),
    ))
    monkeypatch.setattr(batch, "history_reference", lambda _path: {"accounting_scope": "reference_only"})
    ledger = batch.run_batch(
        dataset_path=batch.ROOT / batch.DEFAULT_DATASET,
        config_path=config_path,
        output_dir=output_dir,
        mode=mode,
        runtime_root=runtime_root,
        command_runner=fake_runner,
        versions_provider=lambda: versions,
    )
    assert config_path.read_bytes() == original_config
    return ledger, calls, output_dir, dataset, config, versions


def test_schedule_is_exact_24_and_budget_upper_bound_is_locked():
    dataset, config, _ = _real_inputs()
    schedule = batch.build_schedule(dataset)
    assert len(schedule) == 24
    assert len({item["condition_id"] for item in schedule}) == 24
    assert sum(item["normal_calls_upper"] for item in schedule) == 184
    assert sum(item["max_calls_upper"] for item in schedule) == 552
    assert max(item["max_calls_upper"] for item in schedule) == 66
    assert sum(item["max_calls_upper"] for item in schedule) * config["max_attempt_cost"] == pytest.approx(5.52)
    assert set(item["case_id"] for item in schedule) == set(batch.CASE_IDS)


def test_config_requires_three_attempts_and_does_not_accept_larger_call_cap():
    _, config, _ = _real_inputs()
    batch.validate_config(config)
    changed = dict(config, max_attempts=4)
    with pytest.raises(batch.BatchError, match="max_attempts"):
        batch.validate_config(changed)
    changed = dict(config, max_calls=71)
    with pytest.raises(batch.BatchError, match="max_calls"):
        batch.validate_config(changed)


def test_dry_run_writes_24_independent_runs_and_raw_hashes(tmp_path, monkeypatch):
    ledger, calls, output_dir, _, _, _ = _run_fake(tmp_path, monkeypatch)
    assert ledger["status"] == "completed"
    assert len(calls) == 24
    assert ledger["totals"]["planned_max_calls_upper"] == 552
    assert ledger["totals"]["calls_reserved"] == 184
    assert ledger["totals"]["budget_charge"] == pytest.approx(1.84)
    assert ledger["totals"]["input_tokens"] is None
    assert ledger["totals"]["usage_complete"] is False
    for item in ledger["conditions"]:
        path = Path(item["output_path"])
        assert path.parent == output_dir
        assert item["run_sha256"] == batch.sha256_file(path)
        child = json.loads(path.read_text(encoding="utf-8"))
        assert child["dry_run"] is True
        assert len(child["schedule"]) == 1


def test_output_attempt_exhaustion_is_recorded_and_next_condition_runs(tmp_path, monkeypatch):
    ledger, calls, _, _, _, _ = _run_fake(tmp_path, monkeypatch, mode="live", outcomes={1: "output_failure"})
    assert ledger["status"] == "completed_with_condition_failures"
    assert len(calls) == 24
    assert ledger["conditions"][0]["status"] == "failed"
    assert ledger["conditions"][0]["error_type"] == "model_output_failure"
    assert ledger["conditions"][1]["status"] == "completed"


def test_common_api_error_halts_then_resume_skips_failed_original(tmp_path, monkeypatch):
    dataset, config, versions = _real_inputs()
    runtime_root = tmp_path / "runtime-data"
    output_dir = runtime_root / "interview-reliability-v4-resume"
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    calls = []

    def run(mode_outcome):
        def fake_runner(command, *, cwd, env):
            calls.append(command)
            outcome = mode_outcome if len(calls) == 1 else "completed"
            return _fake_child_run(command, "live", config, dataset, versions, outcome=outcome)
        return fake_runner

    lineage = _test_lineage(versions)
    monkeypatch.setattr(batch, "_load_inputs", lambda *args, **kwargs: (
        dataset, config, versions, batch.sha256_file(config_path), batch.EXPECTED_RUNTIME_SOURCE_SHA256, lineage))
    monkeypatch.setattr(batch, "history_reference", lambda _path: {"accounting_scope": "reference_only"})
    first = batch.run_batch(dataset_path=batch.ROOT / batch.DEFAULT_DATASET, config_path=config_path,
                            output_dir=output_dir, mode="live", runtime_root=runtime_root,
                            command_runner=run("api_failure"), versions_provider=lambda: versions)
    assert first["status"] == "halted_api_error"
    assert len(calls) == 1
    assert first["conditions"][0]["input_tokens"] is None
    assert first["conditions"][0]["usage_complete"] is False
    second = batch.run_batch(dataset_path=batch.ROOT / batch.DEFAULT_DATASET, config_path=config_path,
                             output_dir=output_dir, mode="live", resume=True, runtime_root=runtime_root,
                             command_runner=run("completed"), versions_provider=lambda: versions)
    assert second["status"] == "completed_with_condition_failures"
    assert len(calls) == 24
    selected = [(item["case_id"], item["group"], item["script_version"]) for item in second["conditions"]]
    expected = {(case, group, version) for case in batch.CASE_IDS
                for group in batch.GROUPS for version in batch.SCRIPT_VERSIONS}
    assert len(selected) == len(set(selected)) == 24
    assert set(selected) == expected
    assert second["conditions"][0]["status"] == "halted_api_error"


def test_incomplete_run_is_not_replayed_on_resume(tmp_path, monkeypatch):
    dataset, config, versions = _real_inputs()
    runtime_root = tmp_path / "runtime-data"
    output_dir = runtime_root / "interview-reliability-v4-interrupted"
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(config), encoding="utf-8")
    lineage = _test_lineage(versions)
    monkeypatch.setattr(batch, "_load_inputs", lambda *args, **kwargs: (
        dataset, config, versions, batch.sha256_file(config_path), batch.EXPECTED_RUNTIME_SOURCE_SHA256, lineage))
    monkeypatch.setattr(batch, "history_reference", lambda _path: {"accounting_scope": "reference_only"})
    runner_calls = []

    def fake_runner(command, *, cwd, env):
        runner_calls.append(command)
        return _fake_child_run(command, "live", config, dataset, versions, outcome="interrupted")

    first = batch.run_batch(dataset_path=batch.ROOT / batch.DEFAULT_DATASET, config_path=config_path,
                            output_dir=output_dir, mode="live", runtime_root=runtime_root,
                            command_runner=fake_runner, versions_provider=lambda: versions)
    assert first["status"] == "blocked_interrupted"
    assert len(runner_calls) == 1
    with pytest.raises(batch.BatchError, match="incomplete existing run"):
        batch.run_batch(dataset_path=batch.ROOT / batch.DEFAULT_DATASET, config_path=config_path,
                        output_dir=output_dir, mode="live", resume=True, runtime_root=runtime_root,
                        command_runner=fake_runner, versions_provider=lambda: versions)
    assert len(runner_calls) == 1
