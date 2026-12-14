import hashlib
import json
import sys
import shutil
from pathlib import Path

import pytest

from clinical_warrant.modules.interview_evaluation import runner as runner_module
from clinical_warrant.modules.interview_evaluation.runner import run_experiment
from clinical_warrant.modules.interview_evaluation.provider_safety import critical_provider_error
from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput, Group, QuestionUnit, UsageRecord


FIXTURE = Path(__file__).parents[1] / "fixtures" / "interview_engineering"
CONFIG = {"model": "fake", "max_rounds": 1, "max_calls": 4, "max_output_tokens": 256,
          "time_anchor": "2026-12-08T00:00:00+08:00", "max_attempts": 2, "total_calls_budget": 4,
          "max_attempt_cost": 0.01, "total_cost_budget": 1.0}


def _bundle_package(tmp_path, status):
    package = tmp_path / "package"
    shutil.copytree(FIXTURE, package)
    bundle_path = package / "knowledge_bundle.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    if status is not None:
        bundle["status"] = None if status == "null" else status
    if status == "approved":
        bundle["version"] = "cdc-hiv-public-v1"
        bundle["sources"] = [{"id": "cdc-hiv-1", "version": "2026-12", "status": "approved",
                              "scope_classification": "general_education",
                              "scope_classification_verified": True,
                              "allowed_uses": ["patient_education"], "text": "Approved public statement."}]
        bundle["rules"] = []
    bundle_path.write_text(json.dumps(bundle, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    manifest_path = package / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["knowledge_bundle.json"]["sha256"] = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
    manifest["files"]["knowledge_bundle.json"]["version"] = bundle["version"]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return package


class FakeLifecycle:
    def __init__(self, group, config, cost_guard, cost_recorder, context_seen):
        self.group, self.max_calls, self.max_rounds = group, config.max_calls, config.max_rounds
        self.calls_used = self.rounds_used = 0
        self.guard, self.recorder, self.context_seen = cost_guard, cost_recorder, context_seen

    def _attempt(self, purpose):
        if not self.guard(purpose, 1):
            return False
        self.calls_used += 1
        usage = UsageRecord(f"{self.group.value}-{self.calls_used}", purpose, 1, "fake", 5, 3, 8, 2.0, cost=0.001)
        self.recorder(usage)
        return True

    def step(self, context):
        self.context_seen.append((self.group.value, context))
        self._attempt("respond")
        self.rounds_used += 1
        prompt = "Which item would you like to borrow?"
        return AgentTurnOutput(patient_message=prompt, question_units=(QuestionUnit(prompt, "item", {"public_label": "First item"}),))

    def should_finalize(self, output):
        return "round_limit"

    def finalize(self, context, end_reason):
        self._attempt("finalize")
        return AgentTurnOutput(raw_output="fake summary")


@pytest.mark.parametrize("diagnostic", ["provider=BadRequestError, status=400", "code=invalid_request_error"])
def test_provider_error_stops_same_session_calls_and_preserves_unexecuted_sessions(tmp_path, diagnostic):
    paid_calls = []

    class FailingLifecycle(FakeLifecycle):
        def _attempt(self, purpose):
            if not self.guard(purpose, 1):
                return False
            paid_calls.append(purpose)
            self.calls_used += 1
            self.recorder(UsageRecord("failed-call", purpose, 1, "fake",
                                     error=f"OpenAIAdapterError ({diagnostic})"))
            return True

        def step(self, context):
            output = super().step(context)
            self._attempt("next-phase")
            return output

    out = tmp_path / "stopped.json"
    run = run_experiment(FIXTURE, out, config=CONFIG, dry_run=False,
                         lifecycle_factory=lambda group, **kw: FailingLifecycle(
                             group, kw["config"], kw["cost_guard"], kw["cost_recorder"], []),
                         provider_error_check=critical_provider_error)
    assert paid_calls == ["respond"]
    assert run["status"] == "failed" and run["calls_reserved"] == 1
    assert run["budget_charge"] == pytest.approx(0.01)
    assert run["cost_complete"] is False
    assert run["schedule"][0]["status"] == "failed"
    assert run["schedule"][0]["summary_status"] == "failed"
    assert len(run["schedule"][0]["usage_records"]) == 1
    assert all(task["status"] == "skipped_api_error" for task in run["schedule"][1:])
    assert json.loads(out.read_text(encoding="utf-8")) == run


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
def test_critical_provider_error_extracts_allowlisted_diagnostics(diagnostic, expected):
    run = {"schedule": [{"usage_records": [{"error": f"OpenAIAdapterError ({diagnostic})"}]}]}

    assert critical_provider_error(run) == expected


@pytest.mark.parametrize("diagnostic", [
    "provider=APIConnectionError",
    "provider=APITimeoutError",
    "status=503",
])
def test_critical_provider_error_recognizes_shared_api_faults(diagnostic):
    run = {"schedule": [{"usage_records": [{"error": f"OpenAIAdapterError ({diagnostic})"}]}]}

    assert critical_provider_error(run) is not None


def test_runner_schedules_every_group_and_version_blinds_context_and_keeps_budget_skips(tmp_path):
    contexts = []

    def factory(group, *, config, cost_guard, cost_recorder, **kwargs):
        return FakeLifecycle(group, config, cost_guard, cost_recorder, contexts)

    out = tmp_path / "new-run.json"
    run = run_experiment(FIXTURE, out, config=CONFIG, lifecycle_factory=factory, dry_run=False)
    assert len(run["schedule"]) == 6
    assert {(x["group"], x["script_version"]) for x in run["schedule"]} == {
        (g, v) for g in ("A", "A+", "B") for v in ("centralized", "distributed")
    }
    assert run["calls_reserved"] == 4
    assert sum(x["status"] == "skipped_budget" for x in run["schedule"]) == 3
    assert sum(x["status"] == "budget_exhausted" for x in run["schedule"]) == 1
    assert run["cost_complete"] is True
    assert run["known_cost_subtotal"] == pytest.approx(0.004)
    assert all(x["summary_status"] == "succeeded" for x in run["schedule"] if x["status"] == "completed")
    assert next(x for x in run["schedule"] if x["status"] == "budget_exhausted")["summary_status"] == "failed_budget"
    for _, context in contexts:
        serialized = json.dumps({"metadata": context.initial_metadata, "messages": [m.text for m in context.messages],
                                 "policy": context.task_policy, "knowledge": context.knowledge_bundle}, ensure_ascii=False)
        assert "PROFILE_ONLY_SENTINEL" not in serialized
        assert "HIDDEN_PROFILE_OPENING_SENTINEL" not in serialized
        assert not any("reference" in str(key).casefold() for key in context.knowledge_bundle)
        assert context.initial_metadata == {"anonymous_id": "ENG-001", "self_gender": "unspecified",
                                            "version": "engineering-metadata-v1"}
    assert {group for group, _ in contexts} == {"A", "A+", "B"}
    assert len({json.dumps(context.knowledge_bundle, ensure_ascii=False, sort_keys=True)
                for _, context in contexts}) == 1
    visible = run["schedule"][0]["visible_transcript"]
    assert any("Friday" in message["text"] and "Thursday" in message["text"] for message in visible)
    assert run["schedule"][0]["private_ledger"][0]["version"] == "centralized"
    latest_answer = next(row for row in reversed(run["schedule"][0]["private_ledger"])
                         if row.get("outcome") == "revealed")
    assert latest_answer["turn_id"].endswith("user-1-1")
    assert latest_answer["question_turn_id"].endswith("assistant-1")
    assert run["schedule"][0]["usage_records"][0]["purpose"] == "respond"
    with pytest.raises(FileExistsError):
        run_experiment(FIXTURE, out, config=CONFIG, lifecycle_factory=factory, dry_run=False)


def test_runner_rejects_secrets_in_config_before_creating_run(tmp_path):
    config = {**CONFIG, "api_key": "never-save-this"}
    with pytest.raises(ValueError, match="unsupported run config"):
        run_experiment(FIXTURE, tmp_path / "run.json", config=config)
    assert not (tmp_path / "run.json").exists()


def test_runner_persists_explicit_generation_settings_and_preserves_legacy_omission(tmp_path):
    configured = {**CONFIG, "reasoning_effort": "none", "service_tier": "default"}
    out = tmp_path / "configured.json"
    run_experiment(FIXTURE, out, config=configured,
                   lifecycle_factory=lambda *args, **kwargs: FakeLifecycle(
                       args[0], kwargs["config"], kwargs["cost_guard"], kwargs["cost_recorder"], []))
    saved = json.loads(out.read_text(encoding="utf-8"))
    assert saved["config"]["reasoning_effort"] == "none"
    assert saved["config"]["service_tier"] == "default"
    assert "reasoning_effort" not in CONFIG and "service_tier" not in CONFIG


@pytest.mark.parametrize("field,value", [("reasoning_effort", True), ("reasoning_effort", "unknown"),
                                          ("service_tier", "auto"), ("service_tier", False)])
def test_runner_rejects_invalid_generation_settings_before_creating_run(tmp_path, field, value):
    with pytest.raises(ValueError, match=field):
        run_experiment(FIXTURE, tmp_path / "bad.json", config={**CONFIG, field: value})
    assert not (tmp_path / "bad.json").exists()


@pytest.mark.parametrize("status", ["candidate", "awaiting_reviewed_sources", "reviewed", "unknown", "null"])
def test_live_runner_rejects_declared_non_approved_bundle_before_creating_run(tmp_path, status):
    package = _bundle_package(tmp_path, status)
    output = tmp_path / "run.json"
    with pytest.raises(ValueError, match="approved knowledge bundle"):
        run_experiment(package, output, config=CONFIG, lifecycle_factory=lambda *args, **kwargs: None,
                       dry_run=False)
    assert not output.exists()


def test_live_runner_accepts_versioned_approved_bundle(tmp_path):
    package = _bundle_package(tmp_path, "approved")
    output = tmp_path / "approved-run.json"
    run = run_experiment(package, output, config=CONFIG,
                         lifecycle_factory=lambda *args, **kwargs: FakeLifecycle(
                             args[0], kwargs["config"], kwargs["cost_guard"], kwargs["cost_recorder"], []),
                         dry_run=False)
    assert run["status"] == "completed"
    assert run["versions"]["files"]["knowledge_bundle.json"] == hashlib.sha256(
        (package / "knowledge_bundle.json").read_bytes()).hexdigest()


@pytest.mark.parametrize("mutation", ["empty_version", "pending_source", "empty_uses", "unverified_scope"])
def test_live_runner_rejects_approved_bundle_with_unreviewed_content_before_run_creation(tmp_path, mutation):
    package = _bundle_package(tmp_path, "approved")
    bundle_path = package / "knowledge_bundle.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    if mutation == "empty_version":
        bundle["version"] = " "
    elif mutation == "pending_source":
        bundle["sources"][0]["status"] = "candidate"
    elif mutation == "empty_uses":
        bundle["sources"][0]["allowed_uses"] = []
    else:
        bundle["sources"][0]["scope_classification"] = "conditional_information"
        bundle["sources"][0]["scope_classification_verified"] = False
    bundle_path.write_text(json.dumps(bundle, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    manifest_path = package / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["knowledge_bundle.json"]["sha256"] = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
    manifest["files"]["knowledge_bundle.json"]["version"] = bundle["version"]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    output = tmp_path / "invalid-approved-run.json"
    with pytest.raises(ValueError):
        run_experiment(package, output, config=CONFIG, lifecycle_factory=lambda *args, **kwargs: None,
                       dry_run=False)
    assert not output.exists()


def test_live_runner_rejects_candidate_source_even_if_root_status_was_removed(tmp_path):
    package = _bundle_package(tmp_path, None)
    bundle_path = package / "knowledge_bundle.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    bundle["sources"] = [{"id": "cdc-hiv-1", "version": "v1", "status": "candidate", "allowed_uses": []}]
    bundle_path.write_text(json.dumps(bundle, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    manifest_path = package / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest["files"]["knowledge_bundle.json"]["sha256"] = hashlib.sha256(bundle_path.read_bytes()).hexdigest()
    manifest["files"]["knowledge_bundle.json"]["version"] = bundle["version"]
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    output = tmp_path / "missing-status-candidate-run.json"
    with pytest.raises(ValueError, match="candidate or unapproved"):
        run_experiment(package, output, config=CONFIG, lifecycle_factory=lambda *args, **kwargs: None,
                       dry_run=False)
    assert not output.exists()


@pytest.mark.parametrize("field,value", [("total_cost_budget", float("nan")), ("max_attempt_cost", float("inf")),
                                         ("input_cost_per_1k", -0.1), ("output_cost_per_1k", True)])
def test_runner_rejects_nonfinite_or_invalid_costs_before_run_creation(tmp_path, field, value):
    config = {**CONFIG, field: value}
    called = False

    def factory(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("factory must not be called for invalid config")

    with pytest.raises(ValueError, match=field):
        run_experiment(FIXTURE, tmp_path / "run.json", config=config, lifecycle_factory=factory)
    assert not called
    assert not (tmp_path / "run.json").exists()


def test_technical_failure_skips_finalize_and_keeps_failure_usage_stats(tmp_path):
    class FailingLifecycle:
        calls_used, rounds_used, max_calls, max_rounds = 0, 0, 4, 1
        finalize_calls = 0

        def step(self, context):
            self.calls_used += 1
            self.rounds_used += 1
            return AgentTurnOutput(end_reason="technical_failure", usage_records=(
                UsageRecord("failed-step", "respond", 1, "fake", error="TimeoutError"),))

        def finalize(self, context, end_reason):
            self.finalize_calls += 1
            return AgentTurnOutput(raw_output="A recoverable summary")

        @staticmethod
        def should_finalize(output):
            return output.end_reason

    lifecycle = FailingLifecycle()
    run = run_experiment(FIXTURE, tmp_path / "failure.json", config={**CONFIG, "total_calls_budget": 2},
                         lifecycle_factory=lambda *args, **kwargs: lifecycle, dry_run=False)
    task = run["schedule"][0]
    assert task["end_reason"] == "technical_failure"
    assert task["status"] == "failed"
    assert task["summary_status"] == "failed"
    assert task.get("final_output") is None
    assert task["calls_used"] == task["logical_calls"] == task["model_calls"] == 1
    assert [item["call_id"] for item in task["usage_records"]] == ["failed-step"]
    assert task["usage_records"][0]["error"] == "TimeoutError"
    assert lifecycle.finalize_calls == 0


@pytest.mark.parametrize("recovered", [True, False])
def test_summary_status_uses_final_attempt_without_discarding_failed_history(tmp_path, recovered):
    class RetriedSummary:
        calls_used, rounds_used, max_calls, max_rounds = 0, 0, 4, 1

        def step(self, context):
            self.calls_used += 1
            self.rounds_used += 1
            return AgentTurnOutput(patient_message="Done.", end_request=True, end_reason="completed")

        def finalize(self, context, end_reason):
            self.calls_used += 2
            return AgentTurnOutput(raw_output="Recovered summary" if recovered else "invalid JSON",
                end_reason=end_reason if recovered else "technical_failure", usage_records=(
                    UsageRecord("failed-1", "finalize", 1, "fake", error="TimeoutError"),
                    UsageRecord("last-2", "finalize", 2, "fake", parse_error=None if recovered else "invalid JSON")))

    run = run_experiment(FIXTURE, tmp_path / "retried.json", config=CONFIG,
                         lifecycle_factory=lambda *args, **kwargs: RetriedSummary(), dry_run=False)
    assert run["schedule"][0]["summary_status"] == ("succeeded" if recovered else "failed")
    assert run["schedule"][0]["usage_records"][0]["error"] == "TimeoutError"


def _windows_reader_without_delete_sharing(path):
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create_file = kernel32.CreateFileW
    create_file.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p,
                            ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p]
    create_file.restype = ctypes.c_void_p
    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [ctypes.c_void_p]
    handle = create_file(str(path), 0x80000000, 0x1 | 0x2, None, 3, 0, None)
    if handle == ctypes.c_void_p(-1).value:
        raise OSError(ctypes.get_last_error(), "CreateFileW failed")
    return handle, close_handle


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows file sharing semantics")
def test_checkpoint_replace_retries_until_windows_reader_closes(tmp_path, monkeypatch):
    target = tmp_path / "checkpoint.json"
    old_run = {"status": "running", "calls_reserved": 1}
    new_run = {"status": "running", "calls_reserved": 1, "usage_records": 1}
    runner_module._write(target, old_run)
    handle, close_handle = _windows_reader_without_delete_sharing(target)
    delays = []
    reader_open = True

    def close_on_retry(delay):
        nonlocal reader_open
        delays.append(delay)
        if reader_open:
            close_handle(handle)
            reader_open = False

    monkeypatch.setattr(runner_module.time, "sleep", close_on_retry)
    try:
        runner_module._write(target, new_run)
    finally:
        if reader_open:
            close_handle(handle)

    assert delays == [0.02]
    assert json.loads(target.read_text(encoding="utf-8")) == new_run
    assert not target.with_name(target.name + ".tmp").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="requires native Windows file sharing semantics")
def test_checkpoint_replace_stops_after_five_retries_and_preserves_old_file(tmp_path, monkeypatch):
    target = tmp_path / "checkpoint.json"
    old_run = {"status": "running", "calls_reserved": 1}
    runner_module._write(target, old_run)
    handle, close_handle = _windows_reader_without_delete_sharing(target)
    delays = []
    monkeypatch.setattr(runner_module.time, "sleep", delays.append)

    try:
        with pytest.raises(PermissionError):
            runner_module._write(target, {"status": "completed"})
    finally:
        close_handle(handle)

    assert delays == [0.02, 0.04, 0.08, 0.16, 0.32]
    assert json.loads(target.read_text(encoding="utf-8")) == old_run
    assert not target.with_name(target.name + ".tmp").exists()


def test_checkpoint_replace_does_not_retry_unrelated_windows_error(tmp_path, monkeypatch):
    target = tmp_path / "checkpoint.json"
    old_run = {"status": "running", "calls_reserved": 1}
    runner_module._write(target, old_run)
    replace_calls, delays = [], []

    class OtherWindowsError(OSError):
        winerror = 87

    def fail_replace(_source, _target):
        replace_calls.append(True)
        raise OtherWindowsError("unrelated filesystem failure")

    monkeypatch.setattr(runner_module.sys, "platform", "win32")
    monkeypatch.setattr(runner_module.os, "replace", fail_replace)
    monkeypatch.setattr(runner_module.time, "sleep", delays.append)
    with pytest.raises(OtherWindowsError):
        runner_module._write(target, {"status": "completed"})

    assert len(replace_calls) == 1 and delays == []
    assert json.loads(target.read_text(encoding="utf-8")) == old_run
    assert not target.with_name(target.name + ".tmp").exists()



@pytest.mark.parametrize("error_type,category", [("ValueError", "model_output_or_evidence_failure"),
    ("JSONDecodeError", "unattributed_output_format_failure"), ("TypeError", "unattributed_failure")])
def test_exploratory_runner_continues_model_and_unattributed_failures_with_raw_records(tmp_path, error_type, category):
    raw = "invalid candidate preserved"
    class RejectedLifecycle(FakeLifecycle):
        def step(self, context):
            assert self.guard("extract", 1)
            self.calls_used += 1
            usage = UsageRecord(f"{self.group.value}-failed", "extract", 1, "fake", 3, 2, 5,
                                cost=0.001, error=error_type, raw_output=raw, parse_error="rejected")
            self.recorder(usage)
            return AgentTurnOutput(end_request=True, end_reason="technical_failure", usage_records=(usage,), raw_output=raw)
    run = run_experiment(FIXTURE, tmp_path / "exploratory.json", config={**CONFIG, "total_calls_budget": 6},
        lifecycle_factory=lambda group, **kw: RejectedLifecycle(group, kw["config"], kw["cost_guard"], kw["cost_recorder"], []))
    assert run["calls_reserved"] == 6 and run["execution_completed"] is True
    assert all(t["status"] == "failed" and t["failure_category"] == category for t in run["schedule"])
    assert all(t["usage_records"][0]["raw_output"] == raw for t in run["schedule"])


def test_engineering_failure_stops_following_sessions_without_more_reservations(tmp_path):
    factories = []
    def broken_factory(*args, **kwargs):
        factories.append(1)
        raise RuntimeError("broken integration")
    run = run_experiment(FIXTURE, tmp_path / "engineering.json", config=CONFIG, lifecycle_factory=broken_factory)
    assert factories == [1] and run["calls_reserved"] == 0
    assert run["schedule"][0]["failure_category"] == "engineering_failure"
    assert all(t["status"] == "skipped_engineering_error" for t in run["schedule"][1:])
    assert run["execution_completed"] is False
