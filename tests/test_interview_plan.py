import json
from pathlib import Path
import shutil
import sys

import pytest

from scripts import run_interview_plan as protocol

CURRENT_SOURCE_HASHES = protocol.source_hashes
CURRENT_SOURCE_PATHS = protocol.SOURCE_PATHS
HISTORICAL_SOURCE_PATHS = (
    set(CURRENT_SOURCE_PATHS)
    - {
        "src/clinical_warrant/infrastructure/__init__.py",
        "src/clinical_warrant/infrastructure/openai_adapter.py",
    }
    | {
        "src/clinical_warrant/modules/context_intake/__init__.py",
        "src/clinical_warrant/modules/context_intake/infrastructure/__init__.py",
        "src/clinical_warrant/modules/context_intake/infrastructure/openai_adapter.py",
    }
)


@pytest.fixture(autouse=True)
def historical_source_snapshot(monkeypatch):
    """Exercise the archived protocol in its own source context, without changing its lock."""
    frozen = json.loads(protocol.PLAN_PATH.read_text(encoding="utf-8"))["source_files"]
    assert set(frozen) == HISTORICAL_SOURCE_PATHS
    monkeypatch.setattr(protocol, "SOURCE_PATHS", tuple(frozen))
    monkeypatch.setattr(protocol, "source_hashes", lambda: frozen)


def test_historical_plan_rejects_new_runner_source(monkeypatch):
    monkeypatch.setattr(protocol, "SOURCE_PATHS", CURRENT_SOURCE_PATHS)
    current_hashes = CURRENT_SOURCE_HASHES()
    assert "src/clinical_warrant/infrastructure/openai_adapter.py" in current_hashes
    monkeypatch.setattr(protocol, "source_hashes", lambda: current_hashes)
    with pytest.raises(protocol.PlanError, match="source fingerprint changed"):
        protocol.validate_plan()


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
    assert plan["config_by_stage"]["pilot"]["total_calls_budget"] == 300
    assert plan["config_by_stage"]["formal"]["total_calls_budget"] == 1860
    assert plan["dataset_manifest_sha256"] and plan["knowledge_bundle_sha256"]
    assert len(plan["source_files"]) == len(protocol.SOURCE_PATHS)


def test_legacy_plan_without_carryforward_remains_valid(tmp_path, monkeypatch):
    snapshot = Path(__file__).resolve().parents[1] / "evaluation/interview/plans/history/gpt-6-luna-v2-plan-58d1bcf4.json"
    legacy = json.loads(snapshot.read_text(encoding="utf-8"))
    monkeypatch.setattr(protocol, "source_hashes", lambda: legacy["source_files"])
    path = tmp_path / "legacy-plan.json"
    path.write_text(json.dumps(legacy), encoding="utf-8")
    loaded, _ = protocol.validate_plan(path)
    assert "approved_carryforward" not in loaded


@pytest.mark.parametrize("snapshot_name", [
    "gpt-6-luna-v2-plan-6b1950c9.json",
    "gpt-6-luna-v2-plan-28b44cde.json",
])
def test_legacy_carryforward_plans_keep_their_original_stage_caps(tmp_path, monkeypatch, snapshot_name):
    snapshot = Path(__file__).resolve().parents[1] / "evaluation/interview/plans/history" / snapshot_name
    prior = json.loads(snapshot.read_text(encoding="utf-8"))
    monkeypatch.setattr(protocol, "source_hashes", lambda: prior["source_files"])
    path = tmp_path / snapshot_name
    path.write_text(json.dumps(prior), encoding="utf-8")
    loaded, _ = protocol.validate_plan(path)
    assert loaded["config_by_stage"]["pilot"]["total_calls_budget"] == 240
    assert loaded["config_by_stage"]["formal"]["total_calls_budget"] == 1920


def test_fd4_predecessor_snapshot_is_immutable_and_retains_reallocated_caps():
    snapshot = Path(__file__).resolve().parents[1] / "evaluation/interview/plans/history/gpt-6-luna-v2-plan-fd4dabce.json"
    assert protocol._sha256_file(snapshot) == protocol.FD4_PLAN_SHA256
    prior = json.loads(snapshot.read_text(encoding="utf-8"))
    assert prior["source_fingerprint_sha256"] == protocol.FD4_SOURCE_FINGERPRINT_SHA256
    assert prior["config_by_stage"]["pilot"]["total_calls_budget"] == 300
    assert prior["config_by_stage"]["formal"]["total_calls_budget"] == 1860
    assert prior["approved_carryforward"] == protocol._approved_carryforward_131()


def test_current_plan_carryforward_manifest_is_pinned(tmp_path, monkeypatch):
    plan = json.loads(protocol.PLAN_PATH.read_text(encoding="utf-8"))
    plan["source_files"] = protocol.source_hashes()
    plan["source_fingerprint_sha256"] = protocol._sha256_bytes(protocol._canonical(plan["source_files"]))
    path = tmp_path / "current-plan.json"
    path.write_text(json.dumps(plan), encoding="utf-8")
    loaded, _ = protocol.validate_plan(path)
    assert loaded["approved_carryforward"] == protocol._approved_carryforward()

    plan["approved_carryforward"]["totals"]["calls_reserved"] += 1
    path.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(protocol.PlanError, match="carry-forward manifest"):
        protocol.validate_plan(path)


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


def test_direct_script_bootstrap_resolves_repository_package():
    result = protocol.subprocess.run(
        [sys.executable, str(protocol.ROOT / "scripts/run_interview_plan.py"), "--help"],
        cwd=protocol.ROOT, capture_output=True, text=True, check=False)
    assert result.returncode == 0
    assert "usage:" in result.stdout.lower()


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
    assert effective["total_calls_budget"] == 1760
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
    plan, _ = _plan()
    plan.pop("formal_admission", None)
    strict_path = tmp_path / "strict-plan.json"
    protocol._write_json_atomic(strict_path, plan)
    _, plan_sha = protocol.validate_plan(strict_path)
    monkeypatch.setattr(protocol, "RUNTIME_ROOT", tmp_path)
    dry_dir = protocol._runtime_dir(plan_sha, live=False)
    dry_dir.mkdir(parents=True)
    protocol._write_json_atomic(dry_dir / "ledger.json", {
        "protocol_version": "interview-ledger-v1", "plan_sha256": plan_sha,
        "execution_mode": "dry", "attempts": [{"stage": "pilot", "status": "completed",
            "pilot_gate_passed": True}],
    })
    with pytest.raises(protocol.PlanError, match="pilot"):
        protocol.run_stage(stage="formal", plan_path=strict_path, expected_plan_sha256=plan_sha, live=True)


def test_interrupted_checkpoint_recovery_keeps_calls_and_reservations(tmp_path):
    plan, plan_sha = _plan()
    runtime = tmp_path / plan_sha[:16]
    run_path = runtime / "runs" / "run-pilot-interrupted.json"
    run_config = protocol._execution_config(plan, {"attempts": []}, "pilot", live=False)
    run = {
        "status": "running", "config": run_config, "calls_reserved": 12, "budget_charge": 0.12,
        "known_cost_subtotal": 0.03, "cost_complete": False, "schedule": [],
        "plan_sha256": plan_sha, "source_fingerprint_sha256": plan["source_fingerprint_sha256"],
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


def _carryforward_fixture(tmp_path, monkeypatch, *, current=False):
    root = Path(__file__).resolve().parents[1]
    plan = json.loads(protocol.PLAN_PATH.read_text(encoding="utf-8"))
    if not current:
        plan.pop("formal_admission", None)
        plan["approved_carryforward"] = protocol._approved_carryforward_173()
        monkeypatch.setattr(protocol, "_approved_carryforward", protocol._approved_carryforward_173)
    plan["source_fingerprint_sha256"] = "a" * 64
    monkeypatch.setattr(protocol, "ROOT", tmp_path)
    manifest_relative = Path("evaluation/interview/plans/history/gpt-6-luna-v2-carryforward-197.json")
    (tmp_path / manifest_relative).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(root / manifest_relative, tmp_path / manifest_relative)
    manifest_relative = Path("evaluation/interview/plans/history/gpt-6-luna-v2-carryforward-199.json")
    shutil.copyfile(root / manifest_relative, tmp_path / manifest_relative)
    manifest_relative = Path("evaluation/interview/plans/history/gpt-6-luna-v2-carryforward-242.json")
    shutil.copyfile(root / manifest_relative, tmp_path / manifest_relative)
    manifest_relative = Path("evaluation/interview/plans/history/gpt-6-luna-v2-carryforward-300.json")
    shutil.copyfile(root / manifest_relative, tmp_path / manifest_relative)
    for relative in (plan["approved_carryforward"]["prior_plan_path"],
                     plan["approved_carryforward"]["prior_ledger_path"]):
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        source = root / relative
        shutil.copyfile(source, target)
    evidence = [protocol._approved_carryforward_58d(), protocol._approved_carryforward_73(),
                protocol._approved_carryforward_131(), protocol._approved_carryforward_173()]
    for item in evidence:
        for relative in (item["prior_plan_path"], item["prior_ledger_path"]):
            source = root / relative
            target = tmp_path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                shutil.copyfile(source, target)
    for item in plan["approved_carryforward"]["attempts"]:
        for runtime_directory, artifact_path in (
                (plan["approved_carryforward"]["prior_runtime_directory"], item["artifact_path"]),
                (item["origin_runtime_directory"], item["origin_artifact_path"])):
            source = root / runtime_directory / artifact_path
            target = tmp_path / runtime_directory / artifact_path
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                shutil.copyfile(source, target)
    return plan, "b" * 64


def test_live_plan_seeds_exact_failed_history_and_remaining_aggregate_budget(tmp_path, monkeypatch):
    plan, plan_sha = _carryforward_fixture(tmp_path, monkeypatch)
    directory = tmp_path / "new-plan" / "live"
    ledger = protocol._load_ledger(directory, plan_sha, live=True, plan=plan)
    assert [entry["attempt_id"] for entry in ledger["attempts"]] == [
        item["attempt_id"] for item in plan["approved_carryforward"]["attempts"]]
    assert all(entry["status"] == "failed" and entry["carryforward_seeded"] for entry in ledger["attempts"])
    assert [entry.get("carryforward_imported") for entry in ledger["attempts"]] == [True, True, None, None, None]
    assert [entry.get("carryforward_seeded") for entry in ledger["attempts"]] == [True, True, True, True, True]
    assert [entry.get("origin_plan_sha256") for entry in ledger["attempts"]] == [
        protocol.PRIOR_PLAN_SHA256, protocol.PRIOR_PLAN_SHA256,
        protocol.CHAIN_PLAN_SHA256, protocol.CURRENT_PLAN_SHA256, protocol.FD4_PLAN_SHA256]
    assert ledger["attempts"][-1]["calls_reserved"] == 42
    assert ledger["attempts"][-1]["known_cost_subtotal"] == pytest.approx(0.0444041)
    assert ledger["attempts"][-1]["budget_charge"] == pytest.approx(0.0544041)
    assert ledger["attempts"][-1]["cost_complete"] is False
    assert protocol._totals(ledger, "pilot")[0] == 173
    assert protocol._totals(ledger)[1] == pytest.approx(0.2049385)
    assert ledger["carryforward_manifest_sha256"] == protocol._sha256_bytes(
        protocol._canonical(plan["approved_carryforward"]))

    protocol._recover_and_verify_attempts(ledger, directory, plan, plan_sha)
    pilot = protocol._execution_config(plan, ledger, "pilot", live=True)
    formal = protocol._execution_config(plan, ledger, "formal", live=True)
    assert pilot["total_calls_budget"] == 127
    assert pilot["total_cost_budget"] == pytest.approx(0.7950615)
    assert formal["total_calls_budget"] == 1860
    assert formal["total_cost_budget"] == pytest.approx(4.0)
    assert plan["total_logical_call_cap"] - protocol._totals(ledger)[0] == 1987
    assert plan["estimated_cost_stop_threshold"] - protocol._totals(ledger)[1] == pytest.approx(4.7950615)

    reloaded = protocol._load_ledger(directory, plan_sha, live=True, plan=plan)
    assert len(reloaded["attempts"]) == 5
    assert reloaded["attempts"][-1]["cost_complete"] is False
    assert reloaded["attempts"][-1]["budget_charge"] == pytest.approx(0.0544041)
    assert protocol._totals(reloaded) == pytest.approx((173, 0.2049385))
    with pytest.raises(protocol.PlanError, match="current source plan"):
        protocol._check_formal_gate(reloaded, directory, plan, plan_sha)


def test_dry_namespace_does_not_import_live_carryforward(tmp_path):
    plan = json.loads(protocol.PLAN_PATH.read_text(encoding="utf-8"))
    plan["source_fingerprint_sha256"] = "a" * 64
    ledger = protocol._load_ledger(tmp_path / "dry", "c" * 64, live=False, plan=plan)
    assert ledger["attempts"] == []
    protocol._recover_and_verify_attempts(ledger, tmp_path / "dry", plan, "c" * 64)


@pytest.mark.parametrize("damage", ["missing_first", "missing_second", "missing_third", "missing_fourth",
                                    "missing_fifth", "tampered_second", "tampered_third", "tampered_fourth",
                                    "tampered_fifth", "tampered_ledger"])
def test_carryforward_evidence_must_be_complete_and_unchanged(tmp_path, monkeypatch, damage):
    plan, plan_sha = _carryforward_fixture(tmp_path, monkeypatch)
    prior = plan["approved_carryforward"]
    if damage in {"missing_first", "missing_second", "missing_third", "missing_fourth", "missing_fifth"}:
        index = {"missing_first": 0, "missing_second": 1, "missing_third": 2,
                 "missing_fourth": 3, "missing_fifth": 4}[damage]
        (tmp_path / prior["prior_runtime_directory"] / prior["attempts"][index]["artifact_path"]).unlink()
    elif damage in {"tampered_second", "tampered_third", "tampered_fourth", "tampered_fifth"}:
        index = {"tampered_second": 1, "tampered_third": 2, "tampered_fourth": 3,
                 "tampered_fifth": 4}[damage]
        path = tmp_path / prior["prior_runtime_directory"] / prior["attempts"][index]["artifact_path"]
        path.write_bytes(path.read_bytes() + b" ")
    else:
        ledger_path = tmp_path / prior["prior_ledger_path"]
        ledger_path.write_bytes(ledger_path.read_bytes() + b" ")
    with pytest.raises(protocol.PlanError, match="changed|missing"):
        protocol._load_ledger(tmp_path / "new-live", plan_sha, live=True, plan=plan)
    target_runs = tmp_path / "new-live" / "runs"
    if target_runs.exists():
        assert not list(target_runs.glob("run-*.json"))
    assert not (tmp_path / "new-live" / "ledger.json").exists()


@pytest.mark.parametrize("failure", ["copy_error", "checksum_error"])
def test_failed_carryforward_publish_cleans_only_new_outputs_and_can_retry(tmp_path, monkeypatch, failure):
    plan, plan_sha = _carryforward_fixture(tmp_path, monkeypatch)
    directory = tmp_path / "new-live"
    original_copy = protocol.shutil.copyfileobj
    original_hash = protocol._sha256_file

    if failure == "copy_error":
        calls = 0

        def fail_on_second_copy(source, target, *args, **kwargs):
            nonlocal calls
            calls += 1
            original_copy(source, target, *args, **kwargs)
            if calls == 2:
                raise OSError("injected copy failure")

        monkeypatch.setattr(protocol.shutil, "copyfileobj", fail_on_second_copy)
        expected_error = OSError
    else:
        def fail_target_hash(path):
            if "carryforward-" in path.name:
                return "0" * 64
            return original_hash(path)

        monkeypatch.setattr(protocol, "_sha256_file", fail_target_hash)
        expected_error = protocol.PlanError

    with pytest.raises(expected_error):
        protocol._load_ledger(directory, plan_sha, live=True, plan=plan)
    assert not list((directory / "runs").glob("run-*.json"))
    assert not (directory / "ledger.json").exists()

    monkeypatch.setattr(protocol.shutil, "copyfileobj", original_copy)
    monkeypatch.setattr(protocol, "_sha256_file", original_hash)
    ledger = protocol._load_ledger(directory, plan_sha, live=True, plan=plan)
    assert len(ledger["attempts"]) == 5
    assert protocol._totals(ledger) == pytest.approx((173, 0.2049385))


def test_carryforward_source_identity_tampering_fails_recovery(tmp_path, monkeypatch):
    plan, plan_sha = _carryforward_fixture(tmp_path, monkeypatch)
    directory = tmp_path / "new-plan" / "live"
    ledger = protocol._load_ledger(directory, plan_sha, live=True, plan=plan)
    ledger["attempts"][0]["origin_source_fingerprint_sha256"] = "0" * 64
    with pytest.raises(protocol.PlanError, match="origin"):
        protocol._recover_and_verify_attempts(ledger, directory, plan, plan_sha)


@pytest.mark.parametrize("replacement", [False, 1, None])
def test_carryforward_predecessor_marker_requires_boolean_identity(tmp_path, monkeypatch, replacement):
    plan, plan_sha = _carryforward_fixture(tmp_path, monkeypatch)
    directory = tmp_path / "new-plan" / "live"
    ledger = protocol._load_ledger(directory, plan_sha, live=True, plan=plan)
    ledger["attempts"][0]["carryforward_imported"] = replacement
    with pytest.raises(protocol.PlanError, match="origin"):
        protocol._recover_and_verify_attempts(ledger, directory, plan, plan_sha)


@pytest.mark.parametrize("tamper", ["origin", "duplicate_id", "inherited_marker", "seeded_marker"])
def test_carryforward_rejects_unapproved_chain_overlap(tmp_path, monkeypatch, tamper):
    plan, plan_sha = _carryforward_fixture(tmp_path, monkeypatch)
    attempts = plan["approved_carryforward"]["attempts"]
    if tamper == "origin":
        attempts[0]["origin_plan_sha256"] = "0" * 64
    elif tamper == "duplicate_id":
        attempts[2]["attempt_id"] = attempts[1]["attempt_id"]
    elif tamper == "inherited_marker":
        attempts[0]["prior_entry_carryforward_imported"] = False
    else:
        attempts[2]["prior_entry_carryforward_seeded"] = False
    with pytest.raises(protocol.PlanError, match="manifest|predecessor|origin|attempt"):
        protocol._load_ledger(tmp_path / "chain-tamper", plan_sha, live=True, plan=plan)
    out = tmp_path / "chain-tamper"
    assert not (out / "ledger.json").exists()
    if (out / "runs").exists():
        assert not list((out / "runs").glob("run-*.json"))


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


@pytest.mark.parametrize("diagnostic,expected", [
    ("provider=APIStatusError, status=401, code=invalid_api_key",
     {"provider_type": "APIStatusError", "http_status": 401, "provider_code": "invalid_api_key"}),
    ("provider=APIStatusError, status=400",
     {"provider_type": "APIStatusError", "http_status": 400, "provider_code": None}),
    ("provider=BadRequestError",
     {"provider_type": "BadRequestError", "http_status": None, "provider_code": None}),
    ("code=invalid_request_error",
     {"provider_type": None, "http_status": None, "provider_code": "invalid_request_error"}),
])
def test_fast_exiting_child_final_checkpoint_still_detects_critical_error(tmp_path, monkeypatch, diagnostic, expected):
    output = tmp_path / "fast-run.json"
    output.write_text(json.dumps({"schedule": [{"usage_records": [
        {"error": f"OpenAIAdapterError ({diagnostic})"}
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
    assert critical == expected


def test_guarded_child_is_allowed_to_finish_failure_accounting(tmp_path, monkeypatch):
    output = tmp_path / "guarded-run.json"
    snapshot = {"provider_stop_enabled": True, "schedule": [{"usage_records": [
        {"error": "OpenAIAdapterError (provider=BadRequestError, status=400)"}]}]}
    output.write_text(json.dumps(snapshot), encoding="utf-8")

    class GuardedChild:
        returncode = 1
        polls = 0

        def __init__(self, *_args, **_kwargs):
            pass

        def communicate(self, timeout=None):
            self.polls += 1
            if self.polls == 1:
                raise protocol.subprocess.TimeoutExpired("fake", timeout)
            snapshot["schedule"].append({"status": "skipped_api_error"})
            output.write_text(json.dumps(snapshot), encoding="utf-8")
            return "{}", ""

        def terminate(self):
            pytest.fail("guarded child must finish its accounting")

    monkeypatch.setattr(protocol.subprocess, "Popen", GuardedChild)
    code, _, critical = protocol._capture_live(["fake"], env={}, output=output, secret="unused")
    assert code == 1 and critical["http_status"] == 400
    assert json.loads(output.read_text())["schedule"][-1]["status"] == "skipped_api_error"


def test_current_extension_preserves_fifth_pilot_and_diagnostic_budget(tmp_path, monkeypatch):
    plan, sha = _carryforward_fixture(tmp_path, monkeypatch, current=True)
    directory = tmp_path / "new-current" / "live"
    ledger = protocol._load_ledger(directory, sha, live=True, plan=plan)
    protocol._recover_and_verify_attempts(ledger, directory, plan, sha)
    assert len(ledger["attempts"]) == 12
    assert ledger["attempts"][-3]["diagnostic_only"] is True
    assert protocol._totals(ledger) == pytest.approx((300, 0.4047998))
    with pytest.raises(protocol.PlanError, match="cap is exhausted"):
        protocol._execution_config(plan, ledger, "pilot", live=True)
    remaining = protocol._execution_config(plan, ledger, "formal", live=True)
    assert remaining["total_calls_budget"] == 1860
    assert remaining["total_cost_budget"] == pytest.approx(4.0)
    assert ledger["attempts"][-1]["pilot_gate_passed"] is False
    protocol._check_formal_gate(ledger, directory, plan, sha)
    assert ledger["attempts"][-1]["pilot_gate_passed"] is False
    ledger["attempts"].append({"stage": "formal", "status": "interrupted"})
    with pytest.raises(protocol.PlanError, match="already registered"):
        protocol._check_formal_gate(ledger, directory, plan, sha)


@pytest.mark.parametrize("failure", ["tampered_diagnostic", "copy_error"])
def test_current_extension_rejects_damage_and_cleans_unpublished_outputs(tmp_path, monkeypatch, failure):
    plan, sha = _carryforward_fixture(tmp_path, monkeypatch, current=True)
    directory = tmp_path / "new-current" / "live"
    if failure == "tampered_diagnostic":
        manifest = plan["approved_carryforward"]
        diagnostic = next(item for item in reversed(manifest["attempts"])
                          if "diagnostic" in item["origin_artifact_path"])
        source = tmp_path / manifest["prior_runtime_directory"] / diagnostic["artifact_path"]
        source.write_bytes(source.read_bytes() + b" ")
        expected = protocol.PlanError
    else:
        original_copy = protocol.shutil.copyfileobj
        calls = 0
        def fail_copy(source, target):
            nonlocal calls
            calls += 1
            original_copy(source, target)
            if calls == 2:
                raise OSError("injected copy error")
        monkeypatch.setattr(protocol.shutil, "copyfileobj", fail_copy)
        expected = OSError
    with pytest.raises(expected):
        protocol._load_ledger(directory, sha, live=True, plan=plan)
    assert not (directory / "ledger.json").exists()
    assert not list((directory / "runs").glob("run-*.json"))


def test_exploratory_admission_cannot_reclassify_or_tamper_with_prior_pilot(tmp_path, monkeypatch):
    plan, sha = _carryforward_fixture(tmp_path, monkeypatch, current=True)
    directory = tmp_path / "admission" / "live"
    ledger = protocol._load_ledger(directory, sha, live=True, plan=plan)
    ledger["attempts"][-1]["pilot_gate_passed"] = True
    with pytest.raises(protocol.PlanError, match="reclassified"):
        protocol._check_formal_gate(ledger, directory, plan, sha)


@pytest.mark.parametrize("diagnostic", ["provider=APIConnectionError", "provider=APITimeoutError", "status=503"])
def test_common_provider_faults_halt_exploratory_execution(diagnostic):
    run = {"schedule": [{"usage_records": [{"error": f"OpenAIAdapterError ({diagnostic})"}]}]}
    assert protocol._critical_provider_error(run) is not None
