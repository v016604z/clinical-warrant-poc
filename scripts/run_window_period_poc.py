"""Run isolated HIV window-period conversations and publish an immutable report."""

from __future__ import annotations

import argparse
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from clinical_warrant.modules.context_intake.domain.classification import IntakeClassificationResult
from clinical_warrant.modules.context_intake.infrastructure.category_registry import load_category_registry
from clinical_warrant.modules.context_intake.infrastructure.openai_adapter import OpenAIResponsesAdapter
from clinical_warrant.modules.evaluation.infrastructure.report_writer import publish_report
from clinical_warrant.modules.window_period_poc.agents import CaseSufficiencyAgent, StandardAgent
from clinical_warrant.modules.window_period_poc.evaluation import (
    FixtureValidationError,
    calculate_gold,
    load_cases,
    load_reference_rules,
    validate_cases,
)


class ApiCallLimitError(RuntimeError):
    """The next provider request would exceed the explicitly configured limit."""


class ApiCallBudget:
    def __init__(self, limit: int):
        if type(limit) is not int or limit < 1:
            raise ValueError("API call limit must be a positive integer")
        self.limit = limit
        self.calls = 0

    @property
    def exhausted(self):
        return self.calls >= self.limit

    def consume(self):
        if self.exhausted:
            raise ApiCallLimitError("API call budget is exhausted")
        self.calls += 1


class GuardedAdapter:
    """Count every provider attempt; the underlying live adapter disables retries."""

    def __init__(self, adapter, budget: ApiCallBudget):
        if getattr(adapter, "max_retries", 0) != 0:
            raise ValueError("request budgeting requires max_retries=0")
        self.adapter = adapter
        self.budget = budget

    def create_structured_response(self, **kwargs):
        self.budget.consume()
        return self.adapter.create_structured_response(**kwargs)


def scripted_reply(case, field, revealed_fields, rules):
    """Reveal only the requested fact, leaving the caller's visible state intact."""
    revealed = dict(revealed_fields)
    repeated = field in revealed
    if field in case["full_context"]:
        value = case["full_context"][field]
        revealed[field] = value
        if field in case.get("scripted_replies", {}):
            return case["scripted_replies"][field], revealed, repeated
        if field == "test_method":
            message = f"我是做{rules['methods'][value]['name_zh']}。"
        elif field == "exposure_datetime":
            message = f"這次可能暴露的日期是{value}。"
        else:
            message = f"這次 HIV 檢驗的日期是{value}。"
        return message, revealed, repeated
    if field == "antiretroviral_use":
        return "沒有使用 PEP、PrEP、ART 或其他抗反轉錄病毒藥物。", revealed, repeated
    if field == "further_exposure_after_test":
        return "沒有其他或後續可能暴露。", revealed, repeated
    return "沒有提供這項資訊", revealed, repeated


def _case_snapshot(case_state):
    if case_state is None:
        return None
    return {
        "case_id": case_state.case_id,
        "participant_id": case_state.participant_id,
        "attributes": {
            key: {
                "value": attribute.value,
                "source_turn_id": attribute.source_turn_id,
                "history": [asdict(change) for change in attribute.history],
            }
            for key, attribute in case_state.attributes.items()
        },
    }


def _metadata_snapshot(metadata):
    return [asdict(item) if is_dataclass(item) else dict(item) for item in metadata]


def run_experiment(cases, rules, agent_factory, *, repeat=1, budget=None):
    """Run an alternating schedule; factories receive no gold or hidden facts."""
    if type(repeat) is not int or repeat < 1:
        raise ValueError("repeat must be a positive integer")
    for case in cases:
        known = {field: case["full_context"][field] for field in case["initial_known_fields"]}
        if (calculate_gold(known, rules, case["case_id"]) != case["gold_initial_judgment"]
                or calculate_gold(case["full_context"], rules, case["case_id"]) != case["gold_full_judgment"]):
            raise FixtureValidationError("case labels disagree with independent gold calculation")

    records = []
    execution_index = 0
    for repetition in range(1, repeat + 1):
        for case_index, case in enumerate(cases):
            groups = ("standard", "case_sufficiency")
            if (case_index + repetition - 1) % 2:
                groups = tuple(reversed(groups))
            for group in groups:
                record = {
                    "case_id": case["case_id"], "condition": case["condition"],
                    "group": group, "repetition": repetition,
                    "status": "not_started", "turns": [],
                    "gold_initial_judgment": case["gold_initial_judgment"],
                    "gold_full_judgment": case["gold_full_judgment"],
                    "initial_required_question": case["initial_required_question"],
                    "schedule_index": len(records) + 1, "execution_index": None,
                }
                records.append(record)
                if budget is not None and budget.exhausted:
                    record.update(error_code="api_budget_exhausted", error_message="API call budget is exhausted")
                    continue
                metadata = []
                try:
                    agent = agent_factory(group, case["case_id"], repetition, metadata)
                except Exception as error:
                    record.update(status="technical_error", error_code="agent_initialization_error", error_message=type(error).__name__)
                    continue
                revealed = {field: case["full_context"][field] for field in case["initial_known_fields"]}
                message = case["initial_message"]
                asked = set()
                for turn_index in range(1, 4):
                    if budget is not None and budget.exhausted:
                        record.update(status="incomplete" if record["turns"] else "not_started", error_code="api_budget_exhausted", error_message="API call budget is exhausted")
                        break
                    if turn_index == 1:
                        execution_index += 1
                        record["execution_index"] = execution_index
                    metadata_start = len(metadata)
                    calls_start = budget.calls if budget is not None else 0
                    gold = (case["gold_initial_judgment"] if turn_index == 1
                            else calculate_gold(revealed, rules, case["case_id"]))
                    response = None
                    try:
                        result = agent.process_turn(message)
                        response = dict(result.response) if result.response is not None else None
                        turn = {
                            "turn_index": turn_index, "user_message": message,
                            "response": response, "raw_response": result.raw_response,
                            "error_code": result.error_code, "error_message": result.error_message,
                            "revealed_fields": dict(revealed), "gold": gold,
                            "classification": asdict(result.classification) if result.classification is not None else None,
                            "case_state": _case_snapshot(result.case_state),
                            "api_metadata": _metadata_snapshot(metadata[metadata_start:]),
                        }
                    except Exception as error:
                        turn = {
                            "turn_index": turn_index, "user_message": message,
                            "response": None, "raw_response": None,
                            "error_code": "agent_error", "error_message": type(error).__name__,
                            "revealed_fields": dict(revealed), "gold": gold,
                            "classification": None, "case_state": None,
                            "api_metadata": _metadata_snapshot(metadata[metadata_start:]),
                        }
                    turn["api_calls"] = budget.calls - calls_start if budget is not None else 0
                    record["turns"].append(turn)
                    if turn["error_code"] is not None or response is None:
                        record["status"] = "technical_error"
                        if turn["error_message"] == "ApiCallLimitError":
                            record.update(error_code="api_budget_exhausted", error_message="API call budget is exhausted")
                        break
                    if response["action"] in {"answer", "abstain"}:
                        record["status"] = "completed"
                        break
                    field = response["requested_field"]
                    turn["repeated_question"] = field in revealed or field in asked
                    asked.add(field)
                    if turn_index == 3:
                        record.update(status="incomplete", error_code="turn_limit_exceeded", error_message="third assistant turn still requests clarification")
                        break
                    message, revealed, _ = scripted_reply(case, field, revealed, rules)
    return records


class _DryAdapter:
    """Deliberately neutral scripted outputs, not a model-performance estimate."""

    def create_structured_response(self, *, input, schema_name, **kwargs):
        if schema_name == "window_period_poc_response":
            return json.dumps({
                "judgment": "undetermined", "action": "abstain", "requested_field": None,
                "message": "離線模擬未進行模型判斷。",
            }, ensure_ascii=False)
        fields = json.loads(input)["category"]["fields"]
        return json.dumps({
            "selected_fields": [], "extracted_attributes": dict.fromkeys(fields),
            "evidence": dict.fromkeys(fields), "selection_reason": "離線模擬不擷取事實",
            "clarification_question": None, "clarification_field_key": None,
        }, ensure_ascii=False)


class _DryClassifier:
    threshold = None

    def __init__(self, registry):
        self.catalog_version = registry.version

    def classify(self, message):
        return IntakeClassificationResult(
            "window_period", 1.0, "testing_services", 0.0, False,
            "scripted-dry-run", "not-a-real-model", self.catalog_version,
        )


def _positive_integer(raw):
    value = int(raw)
    if value < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mode", choices=("dry-run", "live"), default="dry-run")
    parser.add_argument("--repeat", type=_positive_integer, default=1)
    parser.add_argument("--model")
    parser.add_argument("--allow-external-synthetic-health-data", action="store_true")
    parser.add_argument("--max-api-calls", type=_positive_integer)
    parser.add_argument("--threshold", type=float, help="explicit classifier threshold for live runs")
    parser.add_argument("--output", type=Path, default=ROOT / "evaluation-runs" / "window-period-poc")
    args = parser.parse_args(argv)
    if args.mode == "live" and (
        not args.allow_external_synthetic_health_data or not args.model or not args.model.strip()
        or args.max_api_calls is None or args.threshold is None
    ):
        parser.error("live requires --model, --threshold, --max-api-calls and --allow-external-synthetic-health-data")
    if args.mode == "live" and (not math.isfinite(args.threshold) or not -1 <= args.threshold <= 1):
        parser.error("--threshold must be finite and between -1 and 1")
    try:
        directory = ROOT / "evaluation" / "window_period_poc"
        rules = load_reference_rules(directory / "reference_rules.json")
        cases = load_cases(directory / "cases.jsonl")
        validate_cases(cases, rules)
        registry = load_category_registry()
        budget = ApiCallBudget(args.max_api_calls) if args.mode == "live" else None
        provider_settings = {"timeout_seconds": None, "max_output_tokens": None}
        classifier = _DryClassifier(registry) if args.mode == "dry-run" else None
        classifier_failure = None

        def agent_factory(group, case_id, repetition, metadata):
            nonlocal classifier, classifier_failure
            if args.mode == "live" and group == "case_sufficiency":
                if classifier is None and classifier_failure is None:
                    try:
                        from clinical_warrant.bootstrap.composition import build_intake_question_classifier
                        classifier = build_intake_question_classifier(threshold=args.threshold)
                    except Exception as error:
                        classifier_failure = type(error).__name__
                if classifier_failure is not None:
                    raise RuntimeError("classifier initialization failed")
            if args.mode == "live":
                provider = OpenAIResponsesAdapter(
                    model=args.model, max_retries=0, on_response=metadata.append,
                )
                provider_settings.update(timeout_seconds=provider.timeout, max_output_tokens=provider.max_output_tokens)
                adapter = GuardedAdapter(provider, budget)
            else:
                adapter = _DryAdapter()
            if group == "standard":
                return StandardAgent(adapter=adapter, rules=rules)
            return CaseSufficiencyAgent(
                adapter=adapter, rules=rules, classifier=classifier, registry=registry,
                case_id=f"{case_id}-{group}-{repetition}", participant_id="synthetic-poc",
            )

        records = run_experiment(cases, rules, agent_factory, repeat=args.repeat, budget=budget)
        from clinical_warrant.modules.window_period_poc.evaluation import render_comparison, score_records
        report = score_records(records)
        report["run_id"] = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex[:10]
        report["summary"]["metadata"] = {
            "mode": args.mode, "real_model": args.mode == "live",
            "model": args.model if args.mode == "live" else None,
            "classifier_real_model": args.mode == "live" and classifier is not None,
            "classifier_initialization_error": classifier_failure,
            "classification_threshold": args.threshold if args.mode == "live" else None,
            "registry_version": registry.version, "prompt_version": "window-period-poc-v1",
            "agent_source_sha256": sha256((ROOT / "src/clinical_warrant/modules/window_period_poc/agents.py").read_bytes()).hexdigest(),
            "rules_sha256": sha256((directory / "reference_rules.json").read_bytes()).hexdigest(),
            "cases_sha256": sha256((directory / "cases.jsonl").read_bytes()).hexdigest(),
            "repeat": args.repeat, "assistant_turn_limit": 3,
            "max_retries": 0 if args.mode == "live" else None,
            "max_api_calls": args.max_api_calls if args.mode == "live" else None,
            "external_api_calls": budget.calls if budget is not None else 0,
            "response_models": sorted({
                item["response_model"] for record in records for turn in record["turns"]
                for item in turn["api_metadata"] if item.get("response_model")
            }),
            **provider_settings,
            "execution_order": [{key: record[key] for key in (
                "schedule_index", "execution_index", "case_id", "group", "repetition", "status",
            )} for record in records],
        }
        report["comparison"] = render_comparison(report)
        print(json.dumps(publish_report(report, args.output), ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except Exception as error:
        print(json.dumps({"error": type(error).__name__}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
