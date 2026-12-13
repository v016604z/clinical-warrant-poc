"""Scheduled, isolated A/A+/B runner with immutable, resumable run records."""
from __future__ import annotations

import json
import math
import os
import sys
import time
from time import perf_counter
import uuid
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, Mapping

from clinical_warrant.modules.interview import (InterviewState, apply_checkpoint_updates, build_failure_handoff,
                                              evaluate_rule, make_checkpoint)
from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput, Group, Message, RunConfig, UsageRecord, VisibleContext, to_dict
from .dataset import load_dataset
from .simulator import ScriptedParticipant
from .summary import summary_text

LifecycleFactory = Callable[..., Any]
GROUPS = (Group.A, Group.A_PLUS, Group.B)
CONFIG_FIELDS = {"model", "max_rounds", "max_calls", "max_output_tokens", "time_anchor", "max_attempts", "reasoning_effort", "service_tier", "repetitions",
                 "total_cost_budget", "max_attempt_cost", "total_calls_budget", "input_cost_per_1k", "output_cost_per_1k", "mode"}


def classify_session_failure(task: Mapping[str, Any]) -> str | None:
    """Separate execution integrity from rejected model output; do not reclassify history."""
    if task.get("status") in {"budget_exhausted", "skipped_budget"}:
        return "budget_censored"
    if task.get("disclosure_mode") == "fixed_script" and task.get("early_termination") and task.get("status") == "completed":
        return "early_termination"
    if task.get("status") == "completed":
        return None
    if task.get("status") == "skipped_api_error":
        return "common_api_failure"
    if task.get("critical_provider_error"):
        return "common_api_failure"
    if task.get("status") == "skipped_engineering_error" or task.get("engineering_error_type"):
        return "engineering_failure"
    failures = [record for record in task.get("usage_records", [])
                if record.get("error") or record.get("parse_error")]
    if not failures:
        return "engineering_failure" if task.get("error") else "unattributed_failure"
    record = failures[-1]
    if task.get("disclosure_mode") == "fixed_script" and record.get("parse_error"):
        detail = record["parse_error"].casefold()
        if any(marker in detail for marker in ("evidence", "source quote", "cited", "source id/version/quote",
                "source kind", "source field", "version mismatch", "event reference", "event_ref", "time_text")):
            return "evidence_validation_failure"
        return "model_output_failure"
    if record.get("provider_status") is not None:
        return "common_api_failure"
    if record.get("error") == "JSONDecodeError":
        return "unattributed_output_format_failure"
    if record.get("error") in {"ValueError", "ValidationError"} and isinstance(record.get("raw_output"), str):
        return "model_output_or_evidence_failure"
    if record.get("error") == "ProviderRefusalError" or record.get("incomplete_reason") in {"content_filter", "max_output_tokens"}:
        return "model_generation_failure"
    return "unattributed_failure"


def _public_data(value: Any) -> Any:
    forbidden = {"profile", "script", "reference", "reference_spec", "gold", "labels", "ledger", "private",
                 "answer_key", "source_private", "hidden_profile", "patient_response_catalog",
                 "review_references", "reference_labels"}
    if isinstance(value, Mapping):
        if any(str(key).casefold() in forbidden for key in value):
            raise ValueError("public task policy or knowledge bundle contains a private field")
        return {key: _public_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_public_data(item) for item in value]
    return value


def _validate_live_knowledge_bundle(bundle: Mapping[str, Any]) -> None:
    """Require an explicitly approved, versioned bundle for live runs.

    Bundles predating review status remain compatible with existing research
    packages. Once a bundle declares a status, however, only the current
    approved contract may be used for a live run.
    """
    if "status" not in bundle:
        # Preserve old no-status experiment bundles, but do not let a new
        # candidate source escape the live gate by dropping only root status.
        sources = bundle.get("sources", [])
        if isinstance(sources, list) and any(
                isinstance(source, Mapping)
                and (source.get("status") in {"candidate", "awaiting_reviewed_sources", "rejected"}
                     or source.get("allowed_uses") == [])
                for source in sources):
            raise ValueError("live runs cannot use candidate or unapproved sources")
        return
    if bundle.get("status") != "approved":
        raise ValueError("live runs require an approved knowledge bundle; candidate or unknown status is not allowed")
    version = bundle.get("version")
    if not isinstance(version, str) or not version.strip():
        raise ValueError("approved knowledge bundle must declare a non-empty version")
    for key in ("sources", "rules"):
        if not isinstance(bundle.get(key), list):
            raise ValueError(f"approved knowledge bundle {key} must be an array")
    if not bundle["sources"]:
        raise ValueError("approved knowledge bundle must contain at least one approved source")
    for source in bundle["sources"]:
        if not isinstance(source, Mapping):
            raise ValueError("approved knowledge bundle sources must contain objects")
        if source.get("status") != "approved":
            raise ValueError("approved knowledge bundle cannot contain a source without approved status")
        if (source.get("scope_classification") != "general_education"
                or source.get("scope_classification_verified") is not True):
            raise ValueError("approved knowledge bundle sources must have verified general education scope")
        if (not isinstance(source.get("id"), str) or not source["id"].strip()
                or not isinstance(source.get("version"), str) or not source["version"].strip()):
            raise ValueError("approved knowledge bundle sources need non-empty id and version")
        text_fields = ("text", "content", "statement", "excerpt", "template")
        if not any(isinstance(source.get(key), str) and source[key].strip() for key in text_fields):
            raise ValueError("approved knowledge bundle sources need citeable source text")
        uses = source.get("allowed_uses")
        if not isinstance(uses, list) or not {"education", "patient_education"}.intersection(uses):
            raise ValueError("approved knowledge bundle sources need an education allowed_uses entry")
    for rule in bundle["rules"]:
        if not isinstance(rule, Mapping):
            raise ValueError("approved knowledge bundle rules must contain objects")
        uses = rule.get("allowed_uses")
        if not isinstance(uses, list) or not {"education", "patient_education"}.intersection(uses):
            raise ValueError("approved knowledge bundle rules need an education allowed_uses entry")
        result = evaluate_rule(rule, InterviewState("bundle-validation"), event_id=None)
        if result.error:
            raise ValueError(f"approved knowledge bundle contains an invalid rule: {result.error}")


def _actual_cost(usage: UsageRecord, config: Mapping[str, Any]) -> float | None:
    if usage.cost is not None:
        return float(usage.cost)
    if usage.input_tokens is None or usage.output_tokens is None or not {"input_cost_per_1k", "output_cost_per_1k"} <= set(config):
        return None
    return (usage.input_tokens * config["input_cost_per_1k"] + usage.output_tokens * config["output_cost_per_1k"]) / 1000


def run_experiment(dataset_path: str | Path, output_path: str | Path, *, config: Mapping[str, Any],
                   lifecycle_factory: LifecycleFactory | None = None, dry_run: bool = True,
                   version_metadata: Mapping[str, Any] | None = None,
                   case_id: str | None = None, group: Group | str | None = None,
                   script_version: str | None = None, agent=None,
                   provider_error_check: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None) -> dict[str, Any]:
    unknown = set(config) - CONFIG_FIELDS
    if unknown:
        raise ValueError(f"unsupported run config fields: {', '.join(sorted(unknown))}")
    required = ("model", "max_rounds", "max_calls", "max_output_tokens", "time_anchor", "max_attempts")
    run_config = RunConfig(**{key: config[key] for key in (*required, "reasoning_effort", "service_tier") if key in config})
    dataset = load_dataset(dataset_path)
    knowledge_bundle = dataset["knowledge_bundle"].get("public", dataset["knowledge_bundle"])
    if not dry_run:
        if not isinstance(knowledge_bundle, Mapping):
            raise ValueError("live runs require a knowledge bundle object")
        _validate_live_knowledge_bundle(knowledge_bundle)
    if case_id is not None:
        selected = [case for case in dataset["cases"] if case["case_id"] == case_id]
        if not selected:
            raise ValueError(f"case_id not found in dataset: {case_id}")
        dataset = {**dataset, "cases": selected}
    total_budget = config.get("total_cost_budget")
    reserve = config.get("max_attempt_cost", 0)
    for name, value in (("total_cost_budget", total_budget), ("max_attempt_cost", reserve),
                        ("input_cost_per_1k", config.get("input_cost_per_1k")),
                        ("output_cost_per_1k", config.get("output_cost_per_1k"))):
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))
                                  or not math.isfinite(value) or value < 0):
            raise ValueError(f"{name} must be a finite non-negative number")
    total_calls_budget = config.get("total_calls_budget")
    if total_calls_budget is not None and (isinstance(total_calls_budget, bool) or not isinstance(total_calls_budget, int) or total_calls_budget < 1):
        raise ValueError("total_calls_budget must be a positive integer")
    if not dry_run and total_budget is not None and reserve <= 0:
        raise ValueError("live runs with a total_cost_budget require a positive max_attempt_cost")
    repetitions = config.get("repetitions", 1)
    if isinstance(repetitions, bool) or not isinstance(repetitions, int) or repetitions < 1:
        raise ValueError("repetitions must be a positive integer")
    if lifecycle_factory is None:
        raise ValueError("inject the shared interview lifecycle factory for mock or live execution")
    factory = lifecycle_factory
    selected_group = Group(group) if group is not None else None

    schedule = []
    for case_index, case in enumerate(dataset["cases"]):
        versions = tuple(case["script"]["versions"])
        for repetition in range(repetitions):
            for version_index, version in enumerate(versions):
                if script_version is not None and version != script_version:
                    continue
                for group_index in range(len(GROUPS)):
                    group = GROUPS[(group_index + case_index + repetition) % len(GROUPS)]
                    if selected_group is not None and group is not selected_group:
                        continue
                    schedule.append({"case_id": case["case_id"], "repetition": repetition + 1, "group": group.value,
                                     "experiment_group": group.value, "script_version": version,
                                     "variant_id": case["script"]["versions"][version].get("variant_id", version),
                                     "session_id": str(uuid.uuid4()), "status": "planned",
                                     "messages": [], "outputs": [], "usage_records": [], "summary_status": "not_started", "error": None})
    if not schedule:
        raise ValueError("selection filters do not match any scheduled condition")
    run = {"run_id": str(uuid.uuid4()), "dataset_kind": dataset["manifest"]["dataset_kind"],
           **({"validation_purpose": "development_integration"} if dataset["manifest"]["dataset_kind"] == "development" else {}),
           "status": "running", "dry_run": dry_run,
           "versions": {"manifest": dataset["manifest"]["version"], "manifest_sha256": dataset["manifest_sha256"],
                        "files": dataset["file_hashes"], "split": dataset["manifest"]["split"],
                        **dict(version_metadata or {})},
           "config": {key: value for key, value in config.items() if key in CONFIG_FIELDS}, "schedule": schedule,
           "known_cost_subtotal": 0.0, "cost_complete": True, "budget_charge": 0.0, "total_cost_budget": total_budget,
           "total_calls_budget": total_calls_budget, "calls_reserved": 0}
    if case_id is not None or selected_group is not None or script_version is not None:
        run["selection_filter"] = {"case_id": case_id, "group": selected_group.value if selected_group else None,
                                   "script_version": script_version}
    path = Path(output_path)
    if provider_error_check is not None:
        run["provider_stop_enabled"] = True

    def provider_stopped() -> bool:
        if run.get("engineering_failure"):
            return True
        details = provider_error_check(run) if provider_error_check is not None else None
        if details is not None:
            run["critical_provider_error"] = details
        return run.get("critical_provider_error") is not None

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8"):
        pass
    _write(path, run)
    exhausted = False
    for task in schedule:
        if provider_stopped():
            task["status"] = "skipped_engineering_error" if run.get("engineering_failure") else "skipped_api_error"
            task["error"] = "not executed after common execution failure"
            task["failure_category"] = classify_session_failure(task)
            task.update(logical_calls=0, model_calls=0, rounds_used=0, elapsed_ms=0.0, interview_completed=False)
            _write(path, run)
            continue
        if exhausted:
            task["status"] = "skipped_budget"
            task["failure_category"] = "budget_censored"
            task.update(logical_calls=0, model_calls=0, rounds_used=0, elapsed_ms=0.0, interview_completed=False)
            _write(path, run)
            continue
        task["status"] = "running"
        task_started = perf_counter()
        _write(path, run)
        case = next(item for item in dataset["cases"] if item["case_id"] == task["case_id"])
        try:
            _run_session(task, case, dataset, run_config, config, factory, run, lambda: _write(path, run),
                         agent=agent, provider_stopped=provider_stopped)
            if provider_stopped():
                task["status"] = "failed"
                task["end_reason"] = "technical_failure"
                task["summary_status"] = "failed"
                if run.get("critical_provider_error"):
                    task["critical_provider_error"] = run["critical_provider_error"]
            if task.get("end_reason") == "budget_exhausted":
                task["status"] = "budget_exhausted"
                exhausted = True
        except BudgetExhausted as exc:
            task["status"], task["error"] = "budget_exhausted", str(exc)
            exhausted = True
        except Exception as exc:
            task["status"], task["error"] = "failed", f"{type(exc).__name__}: {exc}"
            task["engineering_error_type"] = type(exc).__name__
        finally:
            task.setdefault("elapsed_ms", round((perf_counter() - task_started) * 1000, 3))
            task.setdefault("logical_calls", None)
            task.setdefault("model_calls", None)
            task.setdefault("rounds_used", None)
            if task["status"] == "failed" and task.get("summary_status") == "not_started":
                task["summary_status"] = "failed"
        task["failure_category"] = classify_session_failure(task)
        if task.get("disclosure_mode") == "fixed_script":
            failures = [u for u in task.get("usage_records", []) if u.get("error") or u.get("parse_error")]
            if failures:
                task["failure_stage"] = failures[-1].get("purpose")
            elif task.get("engineering_error_type"):
                task["failure_stage"] = "engineering"
        task["interview_completed"] = (task.get("end_reason") == "script_complete" if
            task.get("disclosure_mode") == "fixed_script" else task.get("end_reason") in {
            "completed", "round_limit", "participant_stop", "human_handoff"})
        if task["failure_category"] == "engineering_failure":
            run["engineering_failure"] = {"error_type": task.get("engineering_error_type", "session_execution_error"),
                                          "session_id": task["session_id"]}
        if task["failure_category"] in {"engineering_failure", "common_api_failure", "budget_censored"}:
            run["halt_reason"] = task["failure_category"]
        _write(path, run)
    run["status"] = "failed" if any(item["status"] == "failed" for item in schedule) else "completed"
    run["logical_calls"] = _sum_observed(schedule, "logical_calls")
    run["model_calls"] = _sum_observed(schedule, "model_calls")
    elapsed_total = _sum_observed(schedule, "elapsed_ms")
    run["elapsed_ms"] = round(elapsed_total, 3) if elapsed_total is not None else None
    run["failed_sessions"] = sum(task["status"] == "failed" for task in schedule)
    run["execution_completed"] = all(task["status"] in {"completed", "failed"} for task in schedule)
    run["needs_manual_review_count"] = _sum_observed(schedule, "needs_manual_review_count")
    _write(path, run)
    return run


def _sum_observed(tasks: list[dict[str, Any]], key: str) -> int | float | None:
    values = [task.get(key) for task in tasks]
    return sum(values) if values and all(value is not None for value in values) else None


class BudgetExhausted(RuntimeError):
    pass


def _run_session(task: dict[str, Any], case: dict[str, Any], dataset: dict[str, Any], run_config: RunConfig,
                 config: Mapping[str, Any], factory: LifecycleFactory, run: dict[str, Any], checkpoint: Callable[[], None], *,
                 agent=None, provider_stopped: Callable[[], bool] = lambda: False) -> None:
    started_at = perf_counter()
    sid, anchor = task["session_id"], run_config.time_anchor
    variant = case["script"]["versions"][task["script_version"]]
    fixed = case["script"].get("disclosure_mode") == "fixed_script"
    if fixed:
        from .fixed_script import FixedScriptParticipant
        task.update(disclosure_mode="fixed_script", planned_user_messages=len(variant["fixed_messages"]),
                    received_user_messages=0, disclosure_complete=False, early_termination=False)
    initial_metadata = {"anonymous_id": case["case_id"], "self_gender": "未提供", "version": "initial.v1",
                        **case.get("initial_metadata", {})}
    messages = [Message(f"{sid}-start", sid, 0, "assistant", "請描述這次想了解的事情；可隨時停止。", 0, anchor),
                Message(f"{sid}-user-0", sid, 1, "user", variant["opening"], 0, anchor)]
    task["messages"] = [to_dict(message) for message in messages]
    checkpoint()
    participant = (FixedScriptParticipant(case["script"], task["script_version"], f"{sid}-user-0") if fixed else
        ScriptedParticipant(case["profile"], case["script"], task["script_version"], opening_turn_id=f"{sid}-user-0"))
    task["private_ledger"] = list(participant.ledger_snapshot())
    task["private_simulator_initial_state"] = participant.state_snapshot()
    task["initial_metadata"] = {key: initial_metadata[key] for key in ("anonymous_id", "self_gender", "version")}
    policy = _public_data(dataset["task_policy"].get("public", dataset["task_policy"]))
    knowledge = _public_data(dataset["knowledge_bundle"].get("public", dataset["knowledge_bundle"]))
    reserve = float(config.get("max_attempt_cost", 0))
    session_cost = 0.0
    session_charge = 0.0
    session_cost_complete = True
    guard_blocked = False

    def guard(_purpose: str, _attempt: int) -> bool:
        nonlocal session_charge, guard_blocked
        if provider_stopped():
            guard_blocked = True
            return False
        if run["total_calls_budget"] is not None and run["calls_reserved"] >= run["total_calls_budget"]:
            guard_blocked = True
            return False
        if run["total_cost_budget"] is not None:
            if run["budget_charge"] + reserve > run["total_cost_budget"]:
                guard_blocked = True
                return False
            run["budget_charge"] += reserve
            session_charge += reserve
        run["calls_reserved"] += 1
        checkpoint()
        return True

    def record(usage: UsageRecord) -> None:
        nonlocal session_cost, session_charge, session_cost_complete
        actual = _actual_cost(usage, config)
        if actual is not None and (not math.isfinite(actual) or actual < 0):
            actual = None
        if actual is None:
            session_cost_complete = run["cost_complete"] = False
        else:
            session_cost += actual
            run["known_cost_subtotal"] += actual
            if run["total_cost_budget"] is not None:
                run["budget_charge"] += actual - reserve
                session_charge += actual - reserve
                if actual > reserve:
                    run["budget_overrun"] = True
        task["usage_records"].append(to_dict(usage))
        checkpoint()

    lifecycle_kwargs = {"mode": config.get("mode", "mock"), "config": run_config,
                        "knowledge_bundle": knowledge, "cost_guard": guard, "cost_recorder": record}
    if agent is not None:
        lifecycle_kwargs["agent"] = agent
    lifecycle = factory(Group(task["group"]), **lifecycle_kwargs)
    def commit_verified(context, updates):
        if context.session_id != sid or tuple(context.messages) != tuple(messages):
            raise ValueError("checkpoint must match the current isolated runner session")
        previous = task.get("verified_checkpoint")
        base = InterviewState.from_records(sid, previous["facts"]) if previous else InterviewState(sid)
        state = apply_checkpoint_updates(context, base, updates)
        verified = make_checkpoint(context, state, previous)
        if verified != previous:
            task["verified_checkpoint"] = verified
            checkpoint()
        return state
    if callable(getattr(lifecycle, "bind_checkpoint", None)):
        lifecycle.bind_checkpoint(commit_verified)
    task["round_records"] = []
    end_reason = "round_limit"
    last_output = None
    for round_index in range(1, run_config.max_rounds + 1):
        if lifecycle.calls_used >= lifecycle.max_calls:
            end_reason = "budget_exhausted"
            break
        context = VisibleContext(sid, initial_metadata, tuple(messages), policy, knowledge, anchor,
                                 task.get("verified_checkpoint") if task["group"] == Group.B.value else None)
        if fixed:
            task["received_user_messages"] = sum(message.role == "user" for message in messages)
            task["disclosure_complete"] = task["received_user_messages"] == task["planned_user_messages"]
        try:
            output = lifecycle.step(context)
            last_output = output
        except Exception as exc:
            task["error"], end_reason = f"step {type(exc).__name__}: {exc}", "technical_failure"
            break
        task["outputs"].append({"round": round_index, **to_dict(output)})
        _append_usage(task, output.usage_records)
        messages.append(Message(f"{sid}-assistant-{round_index}", sid, len(messages), "assistant", output.patient_message, round_index, anchor))
        assistant_turn_id = messages[-1].turn_id
        task["messages"] = [to_dict(message) for message in messages]
        checkpoint()
        round_record = {"round": round_index, "assistant_turn_id": assistant_turn_id,
                        "patient_message": output.patient_message, "question_units": to_dict(output.question_units),
                        "agent_fact_updates": to_dict(output.fact_updates), "participant_replies": [],
                        "private_simulator_disclosure_changes": []}
        if fixed:
            task["round_records"].append(round_record)
            if guard_blocked:
                end_reason = "budget_exhausted"
                break
            reason = lifecycle.should_finalize(output) if hasattr(lifecycle, "should_finalize") else None
            if output.end_reason in {"technical_failure", "budget_exhausted"}:
                end_reason = output.end_reason
                break
            if output.end_request or reason:
                end_reason = output.end_reason or str(reason or "completed")
                if not task["disclosure_complete"]:
                    task["early_termination"] = True
                    task["early_termination_reason"] = end_reason
                elif end_reason not in {"technical_failure", "budget_exhausted"}:
                    end_reason = "script_complete"
                break
            if task["disclosure_complete"]:
                end_reason = "script_complete"
                break
            if round_index == run_config.max_rounds:
                end_reason = "round_limit"
                task["early_termination"] = True
                task["early_termination_reason"] = end_reason
                break
            user_turn_id = f"{sid}-user-fixed-{round_index}"
            text = participant.next_message(user_turn_id)
            messages.append(Message(user_turn_id, sid, len(messages), "user", text, round_index, anchor))
            round_record["participant_replies"].append({"text": text, "turn_id": user_turn_id,
                "source_assistant_turn_id": assistant_turn_id, "fixed_script": True})
            task["private_ledger"] = list(participant.ledger_snapshot())
            task["messages"] = [to_dict(message) for message in messages]
            checkpoint()
        else:
            # A failed assistant turn is not a disclosure turn. Stop before the
            # simulator sees it or emits any further participant information.
            if guard_blocked or output.end_reason in {"technical_failure", "budget_exhausted"}:
                task["round_records"].append(round_record)
                end_reason = "budget_exhausted" if guard_blocked else output.end_reason
                break
            ledger_before = len(participant.ledger_snapshot())
            spontaneous_turn_id = f"{sid}-user-spontaneous-{round_index}"
            spontaneous = participant.on_assistant_turn(output.patient_message, visible_messages=tuple(messages),
                                                        turn_id=assistant_turn_id, round_index=round_index,
                                                        response_turn_id=spontaneous_turn_id)
            if spontaneous is not None:
                round_record["private_simulator_disclosure_changes"].extend(participant.ledger_snapshot()[ledger_before:])
                if spontaneous.text:
                    user_turn_id = spontaneous_turn_id
                    messages.append(Message(user_turn_id, sid, len(messages), "user", spontaneous.text, round_index, anchor))
                    round_record["participant_replies"].append({"text": spontaneous.text, "turn_id": user_turn_id,
                        "source_assistant_turn_id": assistant_turn_id, "source_event_id": spontaneous.source_event_id,
                        "spontaneous": True, "needs_manual_review": spontaneous.needs_manual_review})
            task["private_ledger"] = list(participant.ledger_snapshot())
            task["messages"] = [to_dict(message) for message in messages]
            checkpoint()
            if guard_blocked:
                task["round_records"].append(round_record)
                end_reason = "budget_exhausted"
                break
            response_turn_ids = [f"{sid}-user-{round_index}-{index}"
                                 for index in range(1, len(output.question_units) + 1)]
            reply_ledger_before = len(participant.ledger_snapshot())
            replies = participant.reply_many(output.question_units, assistant_text=output.patient_message,
                                             visible_messages=tuple(messages), turn_id=assistant_turn_id,
                                             round_index=round_index, version=task["script_version"],
                                             response_turn_ids=response_turn_ids)
            for index, (unit, reply) in enumerate(zip(output.question_units, replies), start=1):
                user_turn_id = response_turn_ids[index - 1]
                messages.append(Message(user_turn_id, sid, len(messages), "user", reply.text, round_index, anchor))
                round_record["participant_replies"].append({"text": reply.text, "turn_id": user_turn_id,
                    "source_assistant_turn_id": assistant_turn_id, "source_event_id": reply.source_event_id,
                    "spontaneous": False, "needs_manual_review": reply.needs_manual_review})
                task["private_ledger"] = list(participant.ledger_snapshot())
                task["messages"] = [to_dict(message) for message in messages]
                checkpoint()
            round_record["private_simulator_disclosure_changes"].extend(
                participant.ledger_snapshot()[reply_ledger_before:])
            task["round_records"].append(round_record)
            if output.end_request:
                end_reason = output.end_reason or "completed"
                break
            reason = lifecycle.should_finalize(output) if hasattr(lifecycle, "should_finalize") else None
            if reason:
                end_reason = str(reason)
                break
            if round_index == run_config.max_rounds:
                end_reason = "round_limit"
    if end_reason != "budget_exhausted" and lifecycle.calls_used >= lifecycle.max_calls:
        end_reason = "budget_exhausted"
    task["end_reason"] = end_reason
    context = VisibleContext(sid, initial_metadata, tuple(messages), policy, knowledge, anchor,
                             task.get("verified_checkpoint") if task["group"] == Group.B.value else None)
    if end_reason in {"technical_failure", "budget_exhausted"}:
        # Stop automatic judgment. A failed stage must never trigger another
        # paid finalize request or send later fixed-script disclosures.
        failed = last_output if last_output and last_output.end_reason in {"technical_failure", "budget_exhausted"} else AgentTurnOutput(end_reason=end_reason)
        artifact = build_failure_handoff(context, end_reason, failed)
        task["failure_handoff"] = artifact
        task["summary_status"] = "failed_budget" if end_reason == "budget_exhausted" else "failed"
        task["failure_stage"] = artifact["original_failure"]["stage"]
    elif end_reason != "budget_exhausted" and lifecycle.calls_used < lifecycle.max_calls:
        try:
            output = lifecycle.finalize(context, "completed" if fixed and end_reason == "script_complete" else end_reason)
            task["final_output"] = to_dict(output)
            _append_usage(task, output.usage_records)
            last_attempt_failed = bool(output.usage_records and
                                       (output.usage_records[-1].error or output.usage_records[-1].parse_error))
            failed = output.end_reason in {"technical_failure", "budget_exhausted"} or last_attempt_failed
            if failed or output.failure_handoff:
                artifact = output.failure_handoff or build_failure_handoff(context, end_reason, output)
                task["failure_handoff"] = artifact
                task["failure_stage"] = artifact["original_failure"]["stage"]
                task["final_output"] = to_dict(replace(output, summary_claims=(), failure_handoff=artifact))
            task["summary_status"] = "succeeded" if summary_text(task["final_output"]).strip() and not failed and not output.failure_handoff else "failed"
            checkpoint()
            if guard_blocked:
                task["summary_status"] = "failed_budget"
                task["end_reason"] = "budget_exhausted"
        except Exception as exc:
            task["summary_status"] = "failed"
            task["error"] = f"finalize {type(exc).__name__}: {exc}"
            task["failure_handoff"] = build_failure_handoff(context, end_reason, AgentTurnOutput(end_reason="technical_failure"))
    else:
        task["summary_status"] = "failed_budget"
    task["messages"] = [to_dict(message) for message in messages]
    task["visible_transcript"] = [{"role": message.role, "text": message.text} for message in messages]
    task["private_ledger"] = list(participant.ledger_snapshot())
    task["private_simulator_final_state"] = participant.state_snapshot()
    task["known_cost_subtotal"], task["cost_complete"], task["budget_charge"] = session_cost, session_cost_complete, session_charge
    task["calls_used"], task["rounds_used"] = lifecycle.calls_used, lifecycle.rounds_used
    task["logical_calls"] = lifecycle.calls_used
    task["model_calls"] = getattr(agent, "model_call_count", len(task["usage_records"]))
    task["usage_available"] = any(any(record.get(field) is not None for field in
        ("input_tokens", "output_tokens", "total_tokens", "cost")) for record in task["usage_records"])
    if task["model_calls"] < task["logical_calls"]:
        task["cost_complete"] = session_cost_complete = run["cost_complete"] = False
    task["estimated_cost"] = session_cost if task["cost_complete"] and task["usage_available"] else None
    task["elapsed_ms"] = round((perf_counter() - started_at) * 1000, 3)
    task["needs_manual_review_count"] = sum(bool(item.get("needs_manual_review")) for item in task["private_ledger"])
    if fixed:
        steps = variant["fixed_messages"][:task["received_user_messages"]]
        revealed = {key for step in steps for key in step["reveals"]}
        task["fixed_script_information_completion_rate"] = len(revealed) / len(case["script"]["facts"])
        task["revealed_fact_count"] = len(revealed)
        task["planned_fact_count"] = len(case["script"]["facts"])
        if task["early_termination"]:
            task["failure_stage"] = "disclosure"
    task["status"] = ("budget_exhausted" if task["end_reason"] == "budget_exhausted" else
                       "failed" if task.get("error") or task["end_reason"] == "technical_failure" or task["summary_status"] == "failed" else "completed")
    checkpoint()


def _append_usage(task: dict[str, Any], records: tuple[UsageRecord, ...]) -> None:
    seen = {record.get("call_id") for record in task["usage_records"]}
    for record in records:
        item = to_dict(record)
        if item.get("call_id") not in seen:
            task["usage_records"].append(item)
            seen.add(item.get("call_id"))


def _write(path: Path, run: dict[str, Any]) -> None:
    temporary = path.with_name(path.name + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as temp:
            json.dump(run, temp, ensure_ascii=False, indent=2, default=str)
            temp.write("\n")
            temp.flush()
            os.fsync(temp.fileno())
        _replace_checkpoint(temporary, path)
    finally:
        try:
            temporary.unlink()
        except OSError:
            # Do not mask a write/replace failure with a best-effort cleanup failure.
            pass


def _replace_checkpoint(temporary: Path, target: Path) -> None:
    delays = (0.02, 0.04, 0.08, 0.16, 0.32)
    for attempt in range(len(delays) + 1):
        try:
            os.replace(temporary, target)
            return
        except OSError as error:
            if (sys.platform != "win32" or getattr(error, "winerror", None) not in {5, 32, 33}
                    or attempt == len(delays)):
                raise
            time.sleep(delays[attempt])
