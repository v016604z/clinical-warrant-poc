import json
from pathlib import Path

import pytest

from scripts import run_interview_plan as protocol


def _plan():
    return protocol.validate_plan()


def test_frozen_plan_has_exact_stage_configs_and_public_package_hashes():
    plan, plan_sha = _plan()
    assert len(plan_sha) == 64
    assert set(plan["config_by_stage"]["pilot"]) == protocol.CONFIG_KEYS
    assert set(plan["config_by_stage"]["formal"]) == protocol.CONFIG_KEYS
    assert plan["config_by_stage"]["pilot"]["max_output_tokens"] == 4096
    assert plan["config_by_stage"]["pilot"]["reasoning_effort"] == "none"
    assert plan["config_by_stage"]["pilot"]["service_tier"] == "default"
    assert plan["config_by_stage"]["pilot"]["total_calls_budget"] == 240
    assert plan["config_by_stage"]["formal"]["total_calls_budget"] == 1920
    assert plan["dataset_manifest_sha256"] and plan["knowledge_bundle_sha256"]
    assert len(plan["source_files"]) == len(protocol.SOURCE_PATHS)


@pytest.mark.parametrize("field,value", [
    ("model", "other-model"), ("max_output_tokens", 2048), ("reasoning_effort", "low"),
    ("service_tier", "auto"), ("time_anchor", "2030-01-01T00:00:00Z"),
    ("input_cost_per_1k", 0), ("total_cost_budget", 0),
])
def test_plan_rejects_protocol_config_mutations(tmp_path, field, value):
    plan = json.loads(protocol.PLAN_PATH.read_text(encoding="utf-8"))
    plan["config_by_stage"]["pilot"][field] = value
    path = tmp_path / "bad-plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(protocol.PlanError):
        protocol.validate_plan(path)


def test_plan_rejects_a_changed_dataset_hash(tmp_path):
    plan = json.loads(protocol.PLAN_PATH.read_text(encoding="utf-8"))
    plan["dataset_manifest_sha256"] = "0" * 64
    path = tmp_path / "bad-dataset-plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(protocol.PlanError, match="dataset manifest hash"):
        protocol.validate_plan(path)


def test_validate_only_does_not_read_a_credential_file(monkeypatch, capsys):
    monkeypatch.setattr(protocol, "_read_api_key", lambda _path: pytest.fail("credential must not be read"))
    assert protocol.main(["--validate-only"]) == 0
    assert json.loads(capsys.readouterr().out)["valid"] is True


def test_formal_gate_rejects_missing_pilot_before_creating_output(tmp_path):
    _, plan_sha = _plan()
    with pytest.raises(protocol.PlanError, match="pilot"):
        protocol.run_stage(stage="formal", expected_plan_sha256=plan_sha, runtime_dir=tmp_path)
    assert not (tmp_path / "ledger.json").exists()
    assert not (tmp_path / "execution.lock").exists()


def test_execution_requires_caller_supplied_plan_sha_before_creating_ledger(tmp_path):
    with pytest.raises(protocol.PlanError, match="expected plan SHA-256"):
        protocol.run_stage(stage="pilot", expected_plan_sha256="0" * 64, runtime_dir=tmp_path)
    assert not (tmp_path / "ledger.json").exists()


def test_unregistered_run_output_blocks_ledger_reinitialization(tmp_path):
    plan, plan_sha = _plan()
    directory = tmp_path / "orphaned"
    (directory / "runs").mkdir(parents=True)
    (directory / "runs" / "run-pilot-orphan.json").write_text("{}", encoding="utf-8")
    with pytest.raises(protocol.PlanError, match="without a ledger"):
        protocol._load_ledger(directory, plan_sha, live=False)


def test_aggregate_effective_limits_include_unknown_cost_reservations():
    plan, _ = _plan()
    ledger = {"attempts": [
        {"stage": "pilot", "calls_reserved": 12, "budget_charge": 0.12, "cost_complete": False},
        {"stage": "formal", "calls_reserved": 100, "budget_charge": 0.4, "cost_complete": False},
    ]}
    effective = protocol._effective_config(plan, ledger, "formal")
    assert effective["total_calls_budget"] == 1820
    assert effective["total_cost_budget"] == pytest.approx(3.6)


def test_dry_and_live_have_distinct_ledgers_and_only_dry_skips_cost_reservations(tmp_path):
    plan, plan_sha = _plan()
    assert protocol._runtime_dir(plan_sha, live=False) != protocol._runtime_dir(plan_sha, live=True)
    empty_ledger = {"attempts": []}
    dry_config = protocol._execution_config(plan, empty_ledger, "pilot", live=False)
    live_config = protocol._execution_config(plan, empty_ledger, "pilot", live=True)
    assert dry_config["max_attempt_cost"] == 0.0
    assert live_config["max_attempt_cost"] == 0.01
    assert plan["config_by_stage"]["pilot"]["max_attempt_cost"] == 0.01
    runtime = tmp_path / "ledger-mode"
    runtime.mkdir()
    protocol._write_json_atomic(runtime / "ledger.json", {
        "protocol_version": "interview-ledger-v1", "plan_sha256": plan_sha,
        "execution_mode": "dry", "attempts": [],
    })
    with pytest.raises(protocol.PlanError, match="ledger"):
        protocol._load_ledger(runtime, plan_sha, live=True)


def test_dry_pilot_cannot_unlock_formal_live_stage(tmp_path, monkeypatch):
    plan, plan_sha = _plan()
    monkeypatch.setattr(protocol, "RUNTIME_ROOT", tmp_path)
    dry_dir = protocol._runtime_dir(plan_sha, live=False)
    dry_dir.mkdir(parents=True)
    protocol._write_json_atomic(dry_dir / "ledger.json", {
        "protocol_version": "interview-ledger-v1", "plan_sha256": plan_sha,
        "execution_mode": "dry", "attempts": [{"stage": "pilot", "status": "completed",
            "pilot_gate_passed": True}],
    })
    with pytest.raises(protocol.PlanError, match="pilot"):
        protocol.run_stage(stage="formal", expected_plan_sha256=plan_sha, live=True)


def test_interrupted_checkpoint_recovery_keeps_calls_and_reservations(tmp_path):
    plan, plan_sha = _plan()
    runtime = tmp_path / plan_sha[:16]
    run_path = runtime / "runs" / "run-pilot-interrupted.json"
    run_config = protocol._execution_config(plan, {"attempts": []}, "pilot", live=False)
    run = {
        "status": "running", "config": run_config, "calls_reserved": 12, "budget_charge": 0.12,
        "known_cost_subtotal": 0.03, "cost_complete": False, "schedule": [],
        "versions": {"manifest_sha256": plan["dataset_manifest_sha256"],
                      "files": {plan["knowledge_bundle_path"]: plan["knowledge_bundle_sha256"]}},
    }
    protocol._write_json_atomic(run_path, run)
    ledger = {"protocol_version": "interview-ledger-v1", "plan_sha256": plan_sha,
              "execution_mode": "dry", "attempts": [{
        "stage": "pilot", "status": "running", "execution_mode": "dry",
        "run_path": "runs/run-pilot-interrupted.json",
        "config_sha256": protocol._sha256_bytes(protocol._canonical(run_config)),
        "plan_config_sha256": plan["config_sha256_by_stage"]["pilot"],
        "dataset_manifest_sha256": plan["dataset_manifest_sha256"],
        "knowledge_bundle_path": plan["knowledge_bundle_path"], "bundle_sha256": plan["knowledge_bundle_sha256"],
        "calls_reserved": 0, "budget_charge": 0.0,
    }]}
    protocol._write_json_atomic(runtime / "ledger.json", ledger)

    protocol._recover_and_verify_attempts(ledger, runtime, plan, plan_sha)
    recovered = ledger["attempts"][0]
    assert recovered["status"] == "interrupted"
    assert recovered["calls_reserved"] == 12
    assert recovered["budget_charge"] == pytest.approx(0.12)
    assert recovered["cost_complete"] is False


def test_child_environment_pins_provider_and_omits_ambient_secrets(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://attacker.invalid/v1")
    monkeypatch.setenv("OPENAI_MODEL", "ambient-model")
    monkeypatch.setenv("UNRELATED_SECRET", "ambient-secret")
    child = protocol._child_environment("selected-key", "gpt-6-luna")
    assert child["OPENAI_BASE_URL"] == protocol.OFFICIAL_BASE_URL
    assert child["OPENAI_MODEL"] == "gpt-6-luna"
    assert child["OPENAI_API_KEY"] == "selected-key"
    assert "UNRELATED_SECRET" not in child
    assert child["OPENAI_TIMEOUT_SECONDS"] == "30"
    assert child["OPENAI_MAX_RETRIES"] == "0"
    assert child["PYTHON_DOTENV_DISABLED"] == "1"


def _formal_run():
    schedule = [{"case_id": case, "group": group, "script_version": version,
                 "status": "completed", "summary_status": "succeeded", "end_reason": "round_limit"}
                for case, group, version in sorted(protocol.FORMAL_CELLS)]
    return {"status": "completed", "schedule": schedule}


def test_formal_attempt_requires_each_case_group_version_cell_exactly_once():
    run = _formal_run()
    assert protocol._attempt_passes({"stage": "formal"}, run)
    duplicated = json.loads(json.dumps(run))
    duplicated["schedule"][0]["group"] = duplicated["schedule"][1]["group"]
    duplicated["schedule"][0]["script_version"] = duplicated["schedule"][1]["script_version"]
    assert not protocol._attempt_passes({"stage": "formal"}, duplicated)


def test_fast_exiting_child_final_checkpoint_still_detects_critical_error(tmp_path, monkeypatch):
    output = tmp_path / "fast-run.json"
    output.write_text(json.dumps({"schedule": [{"usage_records": [
        {"error": "OpenAIAdapterError (provider=APIStatusError, status=401, code=invalid_api_key)"}
    ]}]}), encoding="utf-8")

    class FastChild:
        returncode = 1

        def __init__(self, *_args, **_kwargs):
            pass

        def communicate(self, timeout=None):
            assert timeout is not None
            return "{}", ""

    monkeypatch.setattr(protocol.subprocess, "Popen", FastChild)
    child_code, _summary, critical = protocol._capture_live(
        ["fake-child"], env={}, output=output, secret="not-a-real-key")
    assert child_code == 1
    assert critical == {"provider_type": "APIStatusError", "http_status": 401,
                        "provider_code": "invalid_api_key"}
