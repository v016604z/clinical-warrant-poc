"""Scheduled, isolated A/A+/B runner with immutable, resumable run records."""
from __future__ import annotations

import json
import math
import os
import uuid
from pathlib import Path
from typing import Any, Callable, Mapping

from clinical_warrant.shared.domain.interview_contracts import Group, Message, RunConfig, UsageRecord, VisibleContext, to_dict
from .dataset import load_dataset
from .simulator import ScriptedParticipant
from .summary import summary_text

LifecycleFactory = Callable[..., Any]
GROUPS = (Group.A, Group.A_PLUS, Group.B)
CONFIG_FIELDS = {"model", "max_rounds", "max_calls", "max_output_tokens", "time_anchor", "max_attempts", "repetitions",
                 "total_cost_budget", "max_attempt_cost", "total_calls_budget", "input_cost_per_1k", "output_cost_per_1k", "mode"}


def _public_data(value: Any) -> Any:
    forbidden = {"profile", "script", "reference", "reference_spec", "gold", "labels", "ledger", "private", "answer_key"}
    if isinstance(value, Mapping):
        if any(str(key).casefold() in forbidden for key in value):
            raise ValueError("public task policy or knowledge bundle contains a private field")
        return {key: _public_data(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_public_data(item) for item in value]
    return value


def _actual_cost(usage: UsageRecord, config: Mapping[str, Any]) -> float | None:
    if usage.cost is not None:
        return float(usage.cost)
    if usage.input_tokens is None or usage.output_tokens is None or not {"input_cost_per_1k", "output_cost_per_1k"} <= set(config):
        return None
    return (usage.input_tokens * config["input_cost_per_1k"] + usage.output_tokens * config["output_cost_per_1k"]) / 1000


def run_experiment(dataset_path: str | Path, output_path: str | Path, *, config: Mapping[str, Any],
                   lifecycle_factory: LifecycleFactory | None = None, dry_run: bool = True,
                   version_metadata: Mapping[str, Any] | None = None) -> dict[str, Any]:
    unknown = set(config) - CONFIG_FIELDS
    if unknown:
        raise ValueError(f"unsupported run config fields: {', '.join(sorted(unknown))}")
    required = ("model", "max_rounds", "max_calls", "max_output_tokens", "time_anchor", "max_attempts")
    run_config = RunConfig(**{key: config[key] for key in required})
    dataset = load_dataset(dataset_path)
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

    schedule = []
    for case_index, case in enumerate(dataset["cases"]):
        versions = tuple(case["script"]["versions"])
        for repetition in range(repetitions):
            for version_index, version in enumerate(versions):
                for group_index in range(len(GROUPS)):
                    group = GROUPS[(group_index + case_index + repetition) % len(GROUPS)]
                    schedule.append({"case_id": case["case_id"], "repetition": repetition + 1, "group": group.value,
                                     "script_version": version, "session_id": str(uuid.uuid4()), "status": "planned",
                                     "messages": [], "outputs": [], "usage_records": [], "summary_status": "not_started", "error": None})
    run = {"run_id": str(uuid.uuid4()), "dataset_kind": dataset["manifest"]["dataset_kind"], "status": "running", "dry_run": dry_run,
           "versions": {"manifest": dataset["manifest"]["version"], "manifest_sha256": dataset["manifest_sha256"],
                        "files": dataset["file_hashes"], "split": dataset["manifest"]["split"],
                        **dict(version_metadata or {})},
           "config": {key: value for key, value in config.items() if key in CONFIG_FIELDS}, "schedule": schedule,
           "known_cost_subtotal": 0.0, "cost_complete": True, "budget_charge": 0.0, "total_cost_budget": total_budget,
           "total_calls_budget": total_calls_budget, "calls_reserved": 0}
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8"):
        pass
    _write(path, run)
    exhausted = False
    for task in schedule:
        if exhausted:
            task["status"] = "skipped_budget"
            _write(path, run)
            continue
        task["status"] = "running"
        _write(path, run)
        case = next(item for item in dataset["cases"] if item["case_id"] == task["case_id"])
        try:
            _run_session(task, case, dataset, run_config, config, factory, run, lambda: _write(path, run))
            if task.get("end_reason") == "budget_exhausted":
                task["status"] = "budget_exhausted"
                exhausted = True
        except BudgetExhausted as exc:
            task["status"], task["error"] = "budget_exhausted", str(exc)
            exhausted = True
        except Exception as exc:
            task["status"], task["error"] = "failed", f"{type(exc).__name__}: {exc}"
        _write(path, run)
    run["status"] = "failed" if any(item["status"] == "failed" for item in schedule) else "completed"
    _write(path, run)
    return run


class BudgetExhausted(RuntimeError):
    pass


def _run_session(task: dict[str, Any], case: dict[str, Any], dataset: dict[str, Any], run_config: RunConfig,
                 config: Mapping[str, Any], factory: LifecycleFactory, run: dict[str, Any], checkpoint: Callable[[], None]) -> None:
    sid, anchor = task["session_id"], run_config.time_anchor
    variant = case["script"]["versions"][task["script_version"]]
    initial_metadata = {"anonymous_id": case["case_id"], "self_gender": "未提供", "version": "initial.v1",
                        **case.get("initial_metadata", {})}
    messages = [Message(f"{sid}-start", sid, 0, "assistant", "請描述這次想了解的事情；可隨時停止。", 0, anchor),
                Message(f"{sid}-user-0", sid, 1, "user", variant["opening"], 0, anchor)]
    task["messages"] = [to_dict(message) for message in messages]
    checkpoint()
    participant = ScriptedParticipant(case["profile"], case["script"], task["script_version"], opening_turn_id=f"{sid}-user-0")
    task["private_ledger"] = list(participant.ledger_snapshot())
    policy = _public_data(dataset["task_policy"].get("public", dataset["task_policy"]))
    knowledge = _public_data(dataset["knowledge_bundle"].get("public", dataset["knowledge_bundle"]))
    reserve = float(config.get("max_attempt_cost", 0))
    session_cost = 0.0
    session_charge = 0.0
    session_cost_complete = True
    guard_blocked = False

    def guard(_purpose: str, _attempt: int) -> bool:
        nonlocal session_charge, guard_blocked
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

    lifecycle = factory(Group(task["group"]), mode=config.get("mode", "mock"), config=run_config,
                        knowledge_bundle=knowledge, cost_guard=guard, cost_recorder=record)
    end_reason = "round_limit"
    for round_index in range(1, run_config.max_rounds + 1):
        if lifecycle.calls_used >= lifecycle.max_calls:
            end_reason = "budget_exhausted"
            break
        context = VisibleContext(sid, initial_metadata, tuple(messages), policy, knowledge, anchor)
        try:
            output = lifecycle.step(context)
        except Exception as exc:
            task["error"], end_reason = f"step {type(exc).__name__}: {exc}", "technical_failure"
            break
        task["outputs"].append({"round": round_index, **to_dict(output)})
        _append_usage(task, output.usage_records)
        messages.append(Message(f"{sid}-assistant-{round_index}", sid, len(messages), "assistant", output.patient_message, round_index, anchor))
        task["messages"] = [to_dict(message) for message in messages]
        checkpoint()
        if guard_blocked:
            end_reason = "budget_exhausted"
            break
        if output.end_request:
            end_reason = output.end_reason or "completed"
            break
        for unit in output.question_units:
            reply = participant.reply(unit.text, unit.target, unit.event_ref, assistant_text=output.patient_message,
                                      visible_messages=tuple(messages), turn_id=messages[-1].turn_id,
                                      round_index=round_index, version=task["script_version"])
            messages.append(Message(f"{sid}-user-{round_index}-{len(messages)}", sid, len(messages), "user", reply.text, round_index, anchor))
            task["private_ledger"] = list(participant.ledger_snapshot())
            task["messages"] = [to_dict(message) for message in messages]
            checkpoint()
        reason = lifecycle.should_finalize(output) if hasattr(lifecycle, "should_finalize") else None
        if reason:
            end_reason = str(reason)
            break
        if round_index == run_config.max_rounds:
            end_reason = "round_limit"
    if end_reason != "budget_exhausted" and lifecycle.calls_used >= lifecycle.max_calls:
        end_reason = "budget_exhausted"
    task["end_reason"] = end_reason
    context = VisibleContext(sid, initial_metadata, tuple(messages), policy, knowledge, anchor)
    if end_reason != "budget_exhausted" and lifecycle.calls_used < lifecycle.max_calls:
        try:
            output = lifecycle.finalize(context, end_reason)
            task["final_output"] = to_dict(output)
            _append_usage(task, output.usage_records)
            last_attempt_failed = bool(output.usage_records and
                                       (output.usage_records[-1].error or output.usage_records[-1].parse_error))
            failed = output.end_reason in {"technical_failure", "budget_exhausted"} or last_attempt_failed
            task["summary_status"] = "succeeded" if summary_text(task["final_output"]).strip() and not failed else "failed"
            checkpoint()
            if guard_blocked:
                task["summary_status"] = "failed_budget"
                task["end_reason"] = "budget_exhausted"
        except Exception as exc:
            task["summary_status"] = "failed"
            task["error"] = f"finalize {type(exc).__name__}: {exc}"
    else:
        task["summary_status"] = "failed_budget"
    task["messages"] = [to_dict(message) for message in messages]
    task["visible_transcript"] = [{"role": message.role, "text": message.text} for message in messages]
    task["private_ledger"] = list(participant.ledger_snapshot())
    task["known_cost_subtotal"], task["cost_complete"], task["budget_charge"] = session_cost, session_cost_complete, session_charge
    task["calls_used"], task["rounds_used"] = lifecycle.calls_used, lifecycle.rounds_used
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
    with temporary.open("w", encoding="utf-8") as temp:
        json.dump(run, temp, ensure_ascii=False, indent=2, default=str)
        temp.write("\n")
        temp.flush()
        os.fsync(temp.fileno())
    os.replace(temporary, path)
