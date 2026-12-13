"""Model-backed interview agents. The Responses adapter is injected by bootstrap."""
from __future__ import annotations

import json
import hashlib
import math
import re
import uuid
from dataclasses import replace
from collections.abc import Callable, Mapping
from typing import Any
from jsonschema import Draft202012Validator

from clinical_warrant.shared.provider_metadata import safe_provider_param
from clinical_warrant.modules.interview.application.agents import (
    B_CONTROL_PROMPT,
    B_EXTRACT_PROMPT,
    B_GENERATE_PROMPT,
    B_INSTRUCTIONS,
    B_SUMMARY_SOURCE_PROMPT,
    EVIDENCE_TRANSPORT_VERSION,
    STRATEGIES,
    SUMMARY_PROMPT,
    prompt_digest,
    prompt_version,
)
from clinical_warrant.modules.interview.domain.policy import RuleEvaluation, evaluate_rule
from clinical_warrant.modules.interview.domain.event_refs import event_id_for_ref
from clinical_warrant.modules.interview.domain.state import InterviewState
from clinical_warrant.shared.domain.interview_contracts import (
    AgentTurnOutput,
    EndReason,
    FactStatus,
    FactUpdate,
    Group,
    QuestionUnit,
    RunConfig,
    SourceRef,
    SummaryClaim,
    UsageRecord,
    VisibleContext,
    to_dict,
)


def validate_strict_schema(schema: Mapping[str, Any]) -> None:
    """Fail locally before a provider 400 if a strict schema is malformed."""
    def visit(node: Any, path: str) -> None:
        if not isinstance(node, Mapping):
            return
        if node.get("type") == "object":
            properties = node.get("properties")
            required = node.get("required")
            if (not isinstance(properties, Mapping) or node.get("additionalProperties") is not False
                    or not isinstance(required, list) or set(required) != set(properties)):
                raise ValueError(f"invalid strict object schema at {path}")
        if node == {}:
            raise ValueError(f"unconstrained schema is not supported at {path}")
        for key, value in node.items():
            if isinstance(value, Mapping):
                visit(value, f"{path}.{key}")
            elif isinstance(value, list):
                for index, item in enumerate(value):
                    visit(item, f"{path}.{key}[{index}]")
    visit(schema, "$" )


class ModelInterviewAgent:
    """A/A+/B strategy runner with observable calls and evidence checks for B."""

    def __init__(
        self,
        group: Group,
        *,
        adapter: Any,
        config: RunConfig,
        metadata_provider: Callable[[], Any | None] | None = None,
        classifier: Any | None = None,
        knowledge_bundle: Mapping[str, Any] | None = None,
    ) -> None:
        if group not in STRATEGIES:
            raise ValueError("unsupported interview group")
        if not callable(getattr(adapter, "create_structured_response", None)):
            raise TypeError("adapter must provide create_structured_response")
        self.group, self.adapter, self.config = group, adapter, config
        self.metadata_provider = metadata_provider
        self.classifier = classifier
        self.knowledge_bundle = knowledge_bundle
        self._reserve: Callable[[str, int], bool] = lambda _purpose, _attempt: True
        self._record: Callable[[UsageRecord], None] = lambda _record: None
        self._records: list[UsageRecord] = []
        self._active_state: InterviewState | None = None

    @property
    def prompt_version(self) -> str:
        return prompt_version(self.group)

    @property
    def prompts_digest(self) -> str:
        return prompt_digest(self.group)

    def bind_runtime(self, reserve: Callable[[str, int], bool], record: Callable[[UsageRecord], None]) -> None:
        self._reserve, self._record = reserve, record

    def respond(self, context: VisibleContext) -> AgentTurnOutput:
        self._records = []
        if self.group is not Group.B:
            parsed, raw, reason, budget = self._request(
                "respond", self._output_schema(), self._instructions(context), self._visible_input(context),
                parser=lambda value: self._output(value, None, context),
            )
            if reason:
                return self._failed(raw, reason, budget)
            return replace(parsed, raw_output=raw, usage_records=tuple(self._records))

        snapshot = self._catalogue_snapshot(context)
        extractor_input = self._visible_input(context, snapshot)
        extracted, extract_raw, reason, budget = self._request(
            "extract", self._fact_schema(context, self.knowledge_bundle, snapshot=snapshot),
            self._b_extract_instructions(context, snapshot), extractor_input,
            parser=lambda value: self._extract_state(value, context, snapshot),
        )
        if reason:
            return self._failed(extract_raw, reason, budget)
        updates, state = extracted
        self._active_state = state

        topic_hint = self._topic_hint(context)
        generation_input = json.dumps(
            {"visible_context": json.loads(extractor_input), "extracted_facts": to_dict(extracted),
             "topic_hint": topic_hint, "state": to_dict(state)}, ensure_ascii=False, separators=(",", ":")
        )
        generated, pre_control, reason, budget = self._request(
            "generate", self._output_schema(snapshot=snapshot),
            self._b_generate_instructions(context, snapshot), generation_input,
        )
        if reason:
            failed = self._failed(pre_control, reason, budget)
            return AgentTurnOutput(**{**failed.__dict__, "fact_updates": tuple(updates),
                                      "pre_control_output": pre_control})

        control_input = json.dumps(
            {"visible_context": json.loads(extractor_input), "extracted_facts": to_dict(extracted),
             "candidate_output": generated, "state": to_dict(state)}, ensure_ascii=False, separators=(",", ":")
        )
        controlled, raw, reason, budget = self._request(
            "control", self._output_schema(snapshot=snapshot),
            self._b_control_instructions(context, snapshot), control_input,
            parser=lambda value: self._output(value, None, context, snapshot),
        )
        if reason:
            failed = self._failed(raw, reason, budget)
            return AgentTurnOutput(**{**failed.__dict__, "fact_updates": tuple(updates),
                                      "pre_control_output": pre_control})
        output = controlled
        # B never returns the free-form controlled draft verbatim. Rebuild visible
        # text from source-checked claim/question units so omitted claim labels
        # cannot conceal unsupported education in patient_message.
        claims_list = []
        policy_handoffs = []
        check_results = []
        questions = list(output.question_units)
        for claim in output.education_claims:
            supported, checks, reason = self._check_claim(claim, context, state)
            check_results.extend(checks)
            if supported:
                claims_list.append(claim)
            else:
                missing = sorted({key for check in checks for key in check.get("missing_fields", [])})
                claim_id = str(claim.get("claim_id", "unverified-claim"))
                rule_label = f"規則 {claim.get('rule_id') or '未指定'}（版本 {claim.get('rule_version') or '未指定'}）"
                handoff_text = (f"待補充欄位：{'、'.join(missing)}。" if missing
                                else f"待人工核對{rule_label}的前提、例外與來源用途。")
                policy_handoffs.append({"item_id": f"review-{claim_id}",
                                        "text": handoff_text,
                                        "reason": reason, "source_refs": []})
                for field_key in missing:
                    fact = next((f for f in state.facts if f.field_key == field_key
                                 and (f.event_id == self._event_id(claim.get("event_ref")) or f.event_id is None)), None)
                    if fact is None or fact.current.status in {FactStatus.NOT_OBTAINED, FactStatus.UNRESOLVED}:
                        question_text = (f"關於「{field_key}」，請補充目前能確認的資訊。" if fact is None
                                         or fact.current.status is FactStatus.NOT_OBTAINED
                                         else f"關於「{field_key}」，請協助釐清前後不同的資訊。")
                        questions.append(QuestionUnit(question_text, field_key, claim.get("event_ref")))
        claims = tuple(claims_list)
        visible_handoffs = tuple(item for item in output.handoff_items if self._supported_handoff(item, context))
        handoffs = (*visible_handoffs, *policy_handoffs)
        visible_parts = [str(claim["text"]) for claim in claims]
        visible_parts.extend(question.text for question in questions)
        visible_parts.extend(str(item["text"]) for item in visible_handoffs)
        if not visible_parts:
            visible_parts.append("我目前沒有足夠的公開來源回答這部分，會列為待人工確認。")
        return AgentTurnOutput(
            patient_message="\n".join(visible_parts),
            question_units=tuple(questions),
            education_claims=claims,
            handoff_items=handoffs,
            end_request=output.end_request,
            end_reason=output.end_reason,
            usage_records=tuple(self._records),
            checks=tuple(check_results),
            fact_updates=tuple(updates),
            raw_output=raw,
            pre_control_output=pre_control,
        )

    def finalize(self, context: VisibleContext, end_reason: str) -> AgentTurnOutput:
        self._records = []
        if end_reason not in {reason.value for reason in EndReason}:
            raise ValueError("unsupported end_reason")
        prompt = self._instructions(context) + "\n\n" + SUMMARY_PROMPT
        snapshot = self._catalogue_snapshot(context) if self.group is Group.B else None
        if self.group is Group.B:
            prompt += "\n\n" + B_SUMMARY_SOURCE_PROMPT + self._source_id_instructions(snapshot)
        result, raw, reason, budget = self._request(
            "finalize", self._summary_schema(context if self.group is Group.B else None,
                                             self.knowledge_bundle, snapshot=snapshot), prompt,
            json.dumps({"visible_context": json.loads(self._visible_input(context, snapshot)), "end_reason": end_reason},
                       ensure_ascii=False, separators=(",", ":")),
            parser=lambda value: self._summary_claims(value, context, snapshot),
        )
        if reason:
            return self._failed(raw, reason, budget)
        claims = result
        return AgentTurnOutput(summary_claims=claims, end_reason=end_reason, usage_records=tuple(self._records), raw_output=raw)

    def _request(self, purpose: str, schema: Mapping[str, Any], instructions: str, input_text: str,
                 *, parser: Callable[[dict[str, Any]], Any] | None = None):
        validate_strict_schema(schema)
        last_raw: str | None = None
        for attempt in range(1, self.config.max_attempts + 1):
            if not self._reserve(purpose, attempt):
                return None, last_raw, "budget exhausted", True
            before = self.metadata_provider() if self.metadata_provider else None
            error_type = None
            parse_error = None
            attempt_raw: str | None = None
            try:
                attempt_raw = self.adapter.create_structured_response(
                    input=input_text, schema_name=f"interview_{purpose}", schema=schema, instructions=instructions
                )
                last_raw = attempt_raw if isinstance(attempt_raw, str) else None
                decoded = json.loads(attempt_raw) if isinstance(attempt_raw, str) else None
                parsed = self._validate_shape(purpose, decoded)
                if parser is not None:
                    parsed = parser(parsed)
            except Exception as error:
                parsed = None
                error_type = type(error).__name__
                if attempt_raw is not None:
                    parse_error = str(error)[:240]
            after = self.metadata_provider() if self.metadata_provider else None
            metadata = after if after is not before else None
            usage_error = error_type
            if error_type == "OpenAIAdapterError" and metadata is not None:
                usage_error = self._safe_adapter_error(metadata)
            record = UsageRecord(
                call_id=str(uuid.uuid4()), purpose=purpose, attempt=attempt,
                model=self._string(metadata, "response_model") or self._string(metadata, "model") or self.config.model,
                input_tokens=self._integer(metadata, "input_tokens"),
                output_tokens=self._integer(metadata, "output_tokens"),
                total_tokens=self._integer(metadata, "total_tokens"),
                latency_ms=self._number(metadata, "latency_ms"),
                response_id=getattr(metadata, "response_id", None) if isinstance(getattr(metadata, "response_id", None), str) else None,
                reasoning_tokens=self._nonnegative_integer(metadata, "reasoning_tokens"),
                output_text_length=self._nonnegative_integer(metadata, "output_text_length"),
                output_text_prefix_category=self._allowed(metadata, "output_text_prefix_category", {
                    "empty", "json_object", "json_array", "markdown_fence", "other"}),
                output_type_counts=self._safe_output_type_counts(metadata),
                provider_error_type=self._string(metadata, "provider_error_type"),
                provider_status=self._integer(metadata, "provider_status"),
                provider_code=self._string(metadata, "provider_code"),
                provider_param=self._string(metadata, "provider_param"),
                provider_request_id=self._string(metadata, "provider_request_id"),
                response_status=self._allowed(metadata, "response_status", {
                    "completed", "incomplete", "failed", "in_progress", "cancelled", "queued"}),
                incomplete_reason=self._allowed(metadata, "incomplete_reason", {
                    "content_filter", "max_output_tokens"}),
                provider_schema_error=self._string(metadata, "provider_schema_error"),
                error=usage_error, raw_output=attempt_raw if isinstance(attempt_raw, str) else None, parse_error=parse_error,
            )
            self._records.append(record)
            self._record(record)
            if error_type is None:
                return parsed, last_raw, None, False
        return None, last_raw, "model request or response parsing failed", False

    @staticmethod
    def _validate_shape(purpose: str, value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise ValueError("model output must be a JSON object")
        required = {"fact_updates"} if purpose == "extract" else {"summary_claims"} if purpose == "finalize" else {
            "patient_message", "question_units", "education_claims", "handoff_items", "end_request", "end_reason"
        }
        if not required <= value.keys():
            raise ValueError("model output is missing required fields")
        if purpose == "extract":
            if not isinstance(value["fact_updates"], list):
                raise ValueError("fact_updates must be an array")
        elif purpose == "finalize":
            if not isinstance(value["summary_claims"], dict):
                raise ValueError("summary_claims must be an object")
        else:
            for name in ("patient_message",):
                if not isinstance(value[name], str):
                    raise ValueError(f"{name} must be a string")
            if not isinstance(value["end_request"], bool):
                raise ValueError("end_request must be a boolean")
            if value["end_reason"] is not None and value["end_reason"] not in {item.value for item in EndReason}:
                raise ValueError("end_reason is not a supported EndReason")
            for name in ("question_units", "education_claims", "handoff_items"):
                if not isinstance(value[name], list) or any(not isinstance(item, dict) for item in value[name]):
                    raise ValueError(f"{name} must be an array of objects")
        return value

    def _failed(self, raw: str | None, reason: str, budget: bool) -> AgentTurnOutput:
        return AgentTurnOutput(end_reason="budget_exhausted" if budget else "technical_failure",
                               usage_records=tuple(self._records), raw_output=raw,
                               pre_control_output=raw if self.group is Group.B else None)

    def _output(self, value: Mapping[str, Any], raw: str | None,
                context: VisibleContext | None = None,
                snapshot: Mapping[str, Any] | None = None) -> AgentTurnOutput:
        if self.group is Group.B and context is not None:
            snapshot = snapshot or self._catalogue_snapshot(context)
            value = {**value, **{
                key: [{**item,
                       **({"event_ref": self._restore_event_ref(item.get("event_ref"), context, snapshot)}
                          if key in {"question_units", "education_claims"} else {}),
                       **({"source_refs": self._restore_source_refs(item.get("source_refs", []), snapshot)}
                          if key in {"education_claims", "handoff_items"} else {})}
                      for item in value[key]]
                for key in ("question_units", "education_claims", "handoff_items")}}
        questions_list = []
        for item in value["question_units"]:
            if not isinstance(item.get("text"), str) or not item["text"].strip():
                raise ValueError("question unit text must be a non-empty string")
            if not isinstance(item.get("target"), str) or not item["target"].strip():
                raise ValueError("question unit target must be a non-empty string")
            questions_list.append(QuestionUnit(item["text"], item["target"], item.get("event_ref")))
        questions = tuple(questions_list)
        for question in questions:
            if question.event_ref is not None and not isinstance(question.event_ref, Mapping):
                raise ValueError("event_ref must be a public event object or null")
            if self.group is Group.B and question.event_ref is not None:
                if context is None:
                    raise ValueError("B question event reference requires visible context")
                self._validate_event_ref(question.event_ref, context)
        return AgentTurnOutput(
            patient_message=value["patient_message"], question_units=questions,
            education_claims=tuple(self._normalise_claim(c, "education") for c in value.get("education_claims", [])),
            handoff_items=tuple(self._normalise_claim(c, "handoff") for c in value.get("handoff_items", [])),
            end_request=value["end_request"], end_reason=value.get("end_reason"),
            usage_records=tuple(self._records), raw_output=raw,
        )

    def _extract_state(self, value: Mapping[str, Any], context: VisibleContext,
                       snapshot: Mapping[str, Any] | None = None):
        snapshot = snapshot or self._catalogue_snapshot(context)
        items = self._restore_source_items(value.get("fact_updates", []), context, snapshot)
        if any(ref.get("kind") == "reference" for item in items if isinstance(item, Mapping)
               for ref in item.get("source_refs", []) if isinstance(ref, Mapping)):
            raise ValueError("reference sources cannot establish individual facts")
        updates = self._fact_updates(items, context)
        source_validator = Draft202012Validator(self._local_source_schema(context, self.knowledge_bundle))
        for item in items:
            for ref in item.get("source_refs", []):
                source_validator.validate(ref)
        return updates, InterviewState(context.session_id).apply(updates)

    def _summary_claims(self, value: Mapping[str, Any], context: VisibleContext,
                        snapshot: Mapping[str, Any] | None = None) -> tuple[SummaryClaim, ...]:
        sections = ("basic_data", "main_needs", "known_facts", "education", "information_status", "handoff", "end_reason")
        transported = value.get("summary_claims")
        if not isinstance(transported, Mapping) or set(transported) != set(sections):
            raise ValueError("summary must contain exactly the fixed section keys")
        if self.group is Group.B:
            snapshot = snapshot or self._catalogue_snapshot(context)
            transported = {section: self._restore_source_items(items, context, snapshot)
                           for section, items in transported.items()}
        claims_list = []
        for section in sections:
            items = transported[section]
            if not isinstance(items, list) or len(items) > 1:
                raise ValueError("each summary section must contain at most one claim")
            for item in items:
                if not isinstance(item, Mapping) or "section" in item:
                    raise ValueError("summary claim must not supply its section")
                claims_list.append(self._summary_claim({**item, "section": section}, context,
                                                       strict_sources=self.group is Group.B))
        claims = tuple(claims_list)
        if self.group is Group.B:
            source_validator = Draft202012Validator(self._local_source_schema(context, self.knowledge_bundle))
            for items in transported.values():
                for item in items:
                    for ref in item.get("source_refs", []):
                        source_validator.validate(ref)
        if self.group is Group.B and any(not claim.source_refs for claim in claims
                                         if claim.section != "end_reason"):
            raise ValueError("B summary claims require explicit visible evidence")
        return claims

    def _fact_updates(self, items: Any, context: VisibleContext) -> list[FactUpdate]:
        if not isinstance(items, list):
            raise ValueError("fact_updates must be an array")
        temporal_fields = self._temporal_fields(context)
        result = []
        for item in items:
            if not isinstance(item, Mapping):
                raise ValueError("fact update must be an object")
            field_key = item.get("field_key")
            if not isinstance(field_key, str) or not field_key.strip():
                raise ValueError("field_key must be a non-empty string")
            status = FactStatus(item["status"])
            source_values = item.get("source_refs", [])
            if not isinstance(source_values, list):
                raise ValueError("source_refs must be an array")
            sources = tuple(self._source_ref(ref, context) for ref in source_values)
            value = item.get("value")
            correction = item.get("correction", False)
            if not isinstance(correction, bool):
                raise ValueError("correction must be a boolean")
            if status in {FactStatus.UNKNOWN, FactStatus.DECLINED, FactStatus.NOT_APPLICABLE, FactStatus.UNRESOLVED} and not sources:
                raise ValueError(f"{status.value} requires explicit evidence")
            time_text = item.get("time_text")
            if status is FactStatus.KNOWN and not sources:
                raise ValueError("known facts require a value and explicit evidence")
            if status is FactStatus.KNOWN and value is None and time_text is None:
                raise ValueError("known facts require a value and explicit evidence")
            if status is not FactStatus.KNOWN and value is not None:
                raise ValueError("non-known facts must not contain a value")
            if value is not None and not isinstance(value, (str, int, float, bool)):
                raise ValueError("fact values must be JSON scalars")
            if isinstance(value, float) and not math.isfinite(value):
                raise ValueError("fact values must be finite JSON scalars")
            if status is FactStatus.KNOWN and field_key in temporal_fields and time_text is None:
                raise ValueError("declared temporal fields require literal time evidence when known")
            event_ref = item.get("event_ref")
            event_id = None
            if event_ref is not None:
                self._validate_event_ref(event_ref, context)
                event_id = self._event_id(event_ref)
            time_precision = item.get("time_precision")
            if time_precision is not None and not isinstance(time_precision, str):
                raise ValueError("time_precision must be a string or null")
            if time_precision is not None and time_precision not in {"year", "month", "day", "relative", "unknown", "datetime"}:
                raise ValueError("unsupported time_precision")
            if time_text is not None:
                if not isinstance(time_text, str) or not time_text:
                    raise ValueError("time_text must be a non-empty source substring")
                if not any(ref.kind == "dialogue" and time_text in ref.quote for ref in sources):
                    raise ValueError("time_text must be an exact substring of cited dialogue evidence")
                if status is FactStatus.KNOWN:
                    if value is not None:
                        raise ValueError("known time facts require null transport value; derive from cited time_text without normalization")
                    if time_precision is None:
                        raise ValueError("known time facts require explicit time_precision")
                    value = time_text
            elif time_precision is not None:
                raise ValueError("time_precision requires time_text")
            reason = item.get("reason")
            if reason is not None and not isinstance(reason, str):
                raise ValueError("reason must be a string or null")
            result.append(FactUpdate(
                field_key=field_key, event_id=event_id, status=status, value=value,
                source_refs=sources, correction=correction,
                time_text=time_text, time_precision=time_precision, reason=reason,
            ))
        return result

    @staticmethod
    def _temporal_fields(context: VisibleContext | None) -> tuple[str, ...]:
        """Only public type declarations can classify otherwise open field keys."""
        values = context.task_policy.get("temporal_fields", []) if context is not None else []
        if (not isinstance(values, list)
                or any(not isinstance(value, str) or not value.strip() for value in values)
                or len(values) != len(set(values))):
            raise ValueError("task_policy.temporal_fields must be a unique array of non-empty field keys")
        return tuple(values)

    @staticmethod
    def _event_id(event_ref: Any) -> str | None:
        return event_id_for_ref(event_ref)

    def _source_ref(self, value: Any, context: VisibleContext) -> SourceRef:
        if not isinstance(value, Mapping):
            raise ValueError("source_ref must be an object")
        if (not isinstance(value.get("kind"), str) or not isinstance(value.get("source_id"), str)
                or not isinstance(value.get("quote"), str)
                or (value.get("version") is not None and not isinstance(value.get("version"), str))):
            raise ValueError("source_ref fields must use the declared string/null types")
        ref = SourceRef(value["kind"], value["source_id"], value["quote"], value.get("version"))
        if ref.kind == "dialogue":
            source = next((m for m in context.messages if m.turn_id == ref.source_id), None)
            if source is None or ref.version is not None or ref.quote not in source.text:
                raise ValueError("dialogue source quote must be an exact substring of its cited turn")
        elif ref.kind == "initial_metadata":
            visible_metadata = self._clean(context.initial_metadata)
            if (not isinstance(visible_metadata, Mapping)
                    or ref.source_id not in {"anonymous_id", "self_gender"}
                    or ref.source_id not in visible_metadata):
                raise ValueError("initial_metadata source field is not visible")
            actual = self._text(visible_metadata[ref.source_id])
            if ref.quote not in actual:
                raise ValueError("initial_metadata quote must be present in its cited field")
            version = visible_metadata.get("version", "initial.v1")
            if not ref.version or ref.version != str(version):
                raise ValueError("initial_metadata version mismatch")
        elif ref.kind == "reference":
            if not ref.version:
                raise ValueError("reference source version is required")
            if not self._reference_quote_exists(ref, context):
                raise ValueError("reference source id/version/quote is not in the visible knowledge bundle")
        else:
            raise ValueError("unsupported source kind")
        return ref

    def _reference_quote_exists(self, ref: SourceRef, context: VisibleContext) -> bool:
        bundle = self._clean(self.knowledge_bundle if self.knowledge_bundle is not None else context.knowledge_bundle)
        for source in self._reference_items(bundle):
            source_id = source.get("id", source.get("source_id", source.get("rule_id")))
            version = source.get("version", source.get("source_version", source.get("rule_version")))
            text = " ".join(str(source.get(key, "")) for key in ("text", "content", "statement", "excerpt", "template"))
            if source_id == ref.source_id and version == ref.version and ref.quote and ref.quote in text:
                return True
        return False

    def _check_claim(self, claim: Mapping[str, Any], context: VisibleContext,
                     state: InterviewState) -> tuple[bool, tuple[Mapping[str, Any], ...], str]:
        claim_id = claim.get("claim_id")
        refs = claim.get("source_refs", [])
        if not isinstance(refs, list) or not refs:
            return False, ({"claim_id": claim_id, "allowed": False, "applicability": "unknown",
                           "reason": "missing_source_refs"},), "missing_source_refs"
        try:
            parsed = [self._source_ref(ref, context) for ref in refs]
        except (TypeError, ValueError, KeyError):
            return False, ({"claim_id": claim_id, "allowed": False, "applicability": "unknown",
                            "reason": "invalid_source_ref"},), "invalid_source_ref"
        text = claim.get("text")
        if not isinstance(text, str) or not text.strip():
            return False, ({"claim_id": claim_id, "allowed": False, "applicability": "unknown",
                           "reason": "empty_claim_text"},), "empty_claim_text"
        bundle = self.knowledge_bundle or context.knowledge_bundle
        referenced: list[tuple[SourceRef, Mapping[str, Any]]] = []
        for ref in parsed:
            if ref.kind != "reference":
                continue
            for source in self._reference_items(bundle):
                source_id = source.get("id", source.get("source_id", source.get("rule_id")))
                version = source.get("version", source.get("source_version", source.get("rule_version")))
                if source_id == ref.source_id and version == ref.version and ref.quote:
                    referenced.append((ref, source))
        constrained = [(ref, source) for ref, source in referenced
                       if any(key in source for key in ("required_fields", "premises", "exceptions"))]
        rule_id = claim.get("rule_id")
        if rule_id is not None:
            constrained = [(ref, source) for ref, source in referenced
                           if source.get("id", source.get("rule_id")) == rule_id]
            if not constrained:
                return False, ({"claim_id": claim_id, "rule_id": rule_id, "allowed": False,
                                "applicability": "unknown", "reason": "rule_source_not_found"},), "rule_source_not_found"
            rule_version = claim.get("rule_version")
            if rule_version is not None and all(source.get("version", source.get("rule_version")) != rule_version
                                                for _, source in constrained):
                return False, ({"claim_id": claim_id, "rule_id": rule_id, "rule_version": rule_version,
                                "allowed": False, "applicability": "unknown", "reason": "rule_version_mismatch"},), "rule_version_mismatch"

        diagnostics = []
        if constrained:
            event_ref = claim.get("event_ref")
            if event_ref is not None:
                try:
                    self._validate_event_ref(event_ref, context)
                except (TypeError, ValueError):
                    return False, ({"claim_id": claim_id, "allowed": False, "applicability": "unknown",
                                    "reason": "invalid_public_event_ref"},), "invalid_public_event_ref"
            event_id = self._event_id(event_ref)
            all_allowed = True
            for ref, source in constrained:
                evaluation = evaluate_rule(source, state, event_id=event_id,
                                           global_values=context.initial_metadata)
                diag = to_dict(evaluation)
                diag.update({"claim_id": claim_id, "source_id": ref.source_id,
                             "source_version": ref.version, "source_quote": ref.quote})
                diagnostics.append(diag)
                if not evaluation.allowed or not self._claim_text_supported(text, ref, source):
                    all_allowed = False
            if all_allowed:
                return True, tuple(diagnostics), ""
            if any(diag.get("error") for diag in diagnostics):
                reason = "invalid_rule"
            elif any(not diag.get("sufficient") for diag in diagnostics):
                reason = "missing_required_fields"
            elif any(diag.get("applicability") != "true" for diag in diagnostics):
                reason = "premise_or_exception_not_satisfied"
            elif any(not diag.get("allowed") for diag in diagnostics):
                reason = "education_not_allowed"
            else:
                reason = "claim_text_outside_source_template"
            return False, tuple(diagnostics), reason

        for ref, source in referenced:
            allowed = source.get("allowed_uses", [])
            claim_allowed = (isinstance(allowed, list)
                             and bool({"education", "patient_education"} & set(allowed))
                             and self._claim_text_supported(text, ref, source))
            diagnostics.append({"claim_id": claim_id, "rule_id": None, "rule_version": None,
                                "source_id": ref.source_id, "source_version": ref.version,
                                "sufficient": claim_allowed, "missing_fields": [], "premises": [],
                                "exceptions": [], "applicability": "true" if claim_allowed else "unknown",
                                "allowed": claim_allowed, "limitations": source.get("limitations", [])})
            if claim_allowed:
                return True, tuple(diagnostics), ""
        reason = "no_versioned_unconditional_education_source"
        return False, tuple(diagnostics) or ({"claim_id": claim_id, "allowed": False,
                                               "applicability": "unknown", "reason": reason},), reason

    @staticmethod
    def _claim_text_supported(text: str, ref: SourceRef, source: Mapping[str, Any]) -> bool:
        # A quote identifies a source location; it is not permission to rewrite
        # or truncate that source. Accept only a complete public statement or
        # the exact approved template so negations and conditions cannot be
        # removed by selecting a convenient substring.
        statements = [source.get(key) for key in ("template", "text", "content", "statement", "excerpt")]
        if not any(isinstance(statement, str) and statement.strip() == text.strip()
                   for statement in statements):
            return False
        limitations = source.get("limitations", [])
        if limitations is None:
            limitations = []
        if not isinstance(limitations, list) or any(not isinstance(item, str) or not item.strip()
                                                     for item in limitations):
            return False
        return all(item in text for item in limitations)

    def _supported_handoff(self, item: Mapping[str, Any], context: VisibleContext) -> bool:
        refs = item.get("source_refs", [])
        if not refs:
            return False
        try:
            parsed = [self._source_ref(ref, context) for ref in refs]
        except (TypeError, ValueError, KeyError):
            return False
        text = item.get("text")
        return (isinstance(text, str) and any(ref.kind in {"dialogue", "initial_metadata"}
                                               and text in ref.quote for ref in parsed))

    @staticmethod
    def _reference_items(value: Any):
        if isinstance(value, Mapping):
            for key in ("sources", "references", "rules"):
                entries = value.get(key)
                if isinstance(entries, list):
                    yield from (item for item in entries if isinstance(item, Mapping))

    def _summary_claim(self, value: Any, context: VisibleContext, *, strict_sources: bool) -> SummaryClaim:
        if not isinstance(value, Mapping):
            raise ValueError("summary claim must be an object")
        refs = tuple(self._source_ref(ref, context) if strict_sources else self._unverified_source_ref(ref)
                     for ref in value.get("source_refs", []))
        if (not isinstance(value.get("claim_id"), str) or not value["claim_id"].strip()
                or not isinstance(value.get("section"), str) or not isinstance(value.get("text"), str)):
            raise ValueError("summary claim id, section, and text must be strings")
        return SummaryClaim(value["claim_id"], value["section"], value["text"], refs)

    @staticmethod
    def _unverified_source_ref(value: Any) -> SourceRef:
        """A/A+ keep model claims intact; only parse the shared source-ref shape."""
        if not isinstance(value, Mapping):
            raise ValueError("source_ref must be an object")
        if (not isinstance(value.get("kind"), str) or not isinstance(value.get("source_id"), str)
                or not isinstance(value.get("quote"), str)
                or (value.get("version") is not None and not isinstance(value.get("version"), str))):
            raise ValueError("source_ref fields must use the declared string/null types")
        return SourceRef(value["kind"], value["source_id"], value["quote"], value.get("version"))

    def _normalise_claim(self, value: Any, kind: str) -> Mapping[str, Any]:
        if not isinstance(value, Mapping):
            raise ValueError("claims and handoff items must be objects")
        result = dict(value)
        required = ({"claim_id", "text", "source_refs", "conditions", "rule_id", "rule_version", "event_ref"}
                    if kind == "education" else {"item_id", "text", "reason", "source_refs"})
        if not required <= result.keys() or any(not isinstance(result[key], str) or not result[key].strip()
                                                for key in (("claim_id", "text") if kind == "education" else ("item_id", "text", "reason"))):
            raise ValueError(f"{kind} item is missing required non-empty string fields")
        if not isinstance(result["source_refs"], list):
            raise ValueError("source_refs must be an array")
        for ref in result["source_refs"]:
            self._unverified_source_ref(ref)
        if kind == "education":
            if not isinstance(result["conditions"], list) or any(not isinstance(item, str) for item in result["conditions"]):
                raise ValueError("claim conditions must be an array of strings")
            if result["rule_id"] is not None and not isinstance(result["rule_id"], str):
                raise ValueError("rule_id must be a string or null")
            if result["rule_version"] is not None and not isinstance(result["rule_version"], str):
                raise ValueError("rule_version must be a string or null")
            if result["event_ref"] is not None and not isinstance(result["event_ref"], Mapping):
                raise ValueError("event_ref must be a public event object or null")
        return result

    def _topic_hint(self, context: VisibleContext) -> str | None:
        if self.classifier is None:
            return None
        text = next((m.text for m in reversed(context.messages) if m.role == "user"), None)
        if not text:
            return None
        try:
            result = self.classifier.classify(text)
        except Exception:
            return None
        category = getattr(result, "top1_category_id", getattr(result, "category", None))
        return str(getattr(category, "value", category)) if category is not None else None

    def _instructions(self, context: VisibleContext) -> str:
        instructions = STRATEGIES[self.group].instructions
        if self.group is Group.B:
            instructions += "\n" + B_INSTRUCTIONS
        return instructions + f"\nPrompt version: {self.prompt_version}; digest: {self.prompts_digest}."

    def _b_extract_instructions(self, context: VisibleContext,
                                snapshot: Mapping[str, Any] | None = None) -> str:
        snapshot = snapshot or self._catalogue_snapshot(context)
        return B_EXTRACT_PROMPT + self._source_id_instructions(snapshot) + (
            "\nTransport time rule: when time_text is null, time_precision MUST be null. "
            "For temporal facts use a TIME_* id or {source_id: SRC_*, start: integer, end: integer} "
            "from a visible dialogue source; copy exact characters, including separators and spacing. "
            "Do not use metadata or CDC reference ids as evidence for an individual's time fact."
        ) + self._indexed_evidence_instructions(snapshot)

    @staticmethod
    def _source_id_instructions(snapshot: Mapping[str, Any]) -> str:
        ids = [item["source_id"] for item in snapshot["sources"]]
        return (f"\nEvidence transport version: {EVIDENCE_TRANSPORT_VERSION}. Each source_refs item is exactly "
                "{source_id: SRC_*}; event_ref is null or exactly {event_id: EVT_*}; a temporal "
                "time_text is null or exactly {time_id: TIME_*} (a precise dialogue span is also allowed). "
                "Choose only ids shown in the corresponding source_catalogue, event_catalogue, or time_catalogue. "
                "source_id identifies a source; event_id identifies an event; time_id identifies a time span. "
                "Never interchange, invent, infer, or reuse an id from another catalogue. The decoder restores "
                "the exact verified source reference. Catalogues expose public evidence text only. "
                f"Visible source-id count: {len(ids)}.")

    def _restore_source_items(self, items: Any, context: VisibleContext,
                              snapshot: Mapping[str, Any] | None = None) -> Any:
        if not isinstance(items, list):
            return items
        snapshot = snapshot or self._catalogue_snapshot(context)
        restored = []
        for item in items:
            if not isinstance(item, Mapping) or not isinstance(item.get("source_refs"), list):
                restored.append(item)
                continue
            refs = self._restore_source_refs(item["source_refs"], snapshot)
            restored.append({**item, "source_refs": refs})
            if "event_ref" in item:
                restored[-1]["event_ref"] = self._restore_event_ref(item["event_ref"], context, snapshot)
            if isinstance(item.get("time_text"), Mapping):
                text, turn_id = self._restore_time_ref(item["time_text"], context, snapshot)
                if not any(isinstance(ref, Mapping) and ref.get("kind") == "dialogue"
                           and ref.get("source_id") == turn_id and text in ref.get("quote", "") for ref in refs):
                    raise ValueError("indexed time evidence must match selected dialogue source")
                restored[-1]["time_text"] = text
        return restored

    @staticmethod
    def _restore_source_refs(refs: Any, snapshot: Mapping[str, Any]) -> list[dict[str, Any]]:
        if not isinstance(refs, list):
            raise ValueError("source_refs must be an array")
        restored = []
        for ref in refs:
            if not isinstance(ref, Mapping) or set(ref) != {"source_id"}:
                raise ValueError("source reference must contain only a typed source_id")
            source_id = ref.get("source_id")
            if not isinstance(source_id, str):
                raise ValueError("source id must be a string")
            source = snapshot["source_by_id"].get(source_id)
            if source is None:
                raise ValueError("invalid or mistyped source id")
            restored.append({"kind": source["kind"], "source_id": source["origin_source_id"],
                             "quote": source["quote"], "version": source["version"]})
        return restored

    @staticmethod
    def _indexed_evidence_instructions(snapshot: Mapping[str, Any] | None = None) -> str:
        return ("\nEvidence transport: event_ref is null or {event_id: EVT_*} selected from event_catalogue. "
                "Reuse the same earliest public anchor for corrections to the SAME event; do not merge separate events. "
                "For time_text select {time_id: TIME_*} from time_catalogue, and cite that entry's source_id "
                "in source_refs. The local decoder copies the exact source characters without normalization. "
                "If the required exact substring is absent from the time catalogue, use an explicit span "
                "{source_id: SRC_*, start: integer, end: integer}, with zero-based Python Unicode character "
                "offsets and exclusive end, from a visible dialogue source. No invented indices or guessed evidence. "
                "For time_text=null keep time_precision=null; temporal transport requires value=null. "
                "The catalogues enumerate text only; they do not determine which event or fact is true.")

    @staticmethod
    def _typed_id(prefix: str, identity: Any) -> str:
        encoded = json.dumps(identity, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return f"{prefix}_{hashlib.sha256(encoded).hexdigest()[:20]}"

    @classmethod
    def _catalogue_snapshot(cls, context: VisibleContext,
                            knowledge_bundle: Mapping[str, Any] | None = None) -> dict[str, Any]:
        sources = []
        source_by_id = {}
        dialogue_source_by_turn = {}
        for source in cls._source_catalogue(context, knowledge_bundle):
            identity = [source["kind"], source["source_id"], source["version"], source["quote"]]
            typed_id = cls._typed_id("SRC", identity)
            role = next((message.role for message in context.messages if message.turn_id == source["source_id"]), None)
            item = {"source_id": typed_id, "kind": source["kind"], "role": role,
                    "quote": source["quote"], "version": source["version"]}
            sources.append(item)
            source_by_id[typed_id] = {**item, "origin_source_id": source["source_id"]}
            if source["kind"] == "dialogue":
                dialogue_source_by_turn[source["source_id"]] = typed_id

        events, times = [], []
        legacy_events, legacy_times = cls._evidence_catalogues(context)
        for event in legacy_events:
            identity = [event["turn_id"], event["start"], event["end"], event["quote"]]
            events.append({"event_id": cls._typed_id("EVT", identity),
                           "source_id": dialogue_source_by_turn[event["turn_id"]],
                           "turn_id": event["turn_id"],
                           "quote": event["quote"], "start": event["start"], "end": event["end"]})
        for timing in legacy_times:
            identity = [timing["turn_id"], timing["start"], timing["end"], timing["text"]]
            times.append({"time_id": cls._typed_id("TIME", identity),
                          "source_id": dialogue_source_by_turn[timing["turn_id"]],
                          "text": timing["text"], "start": timing["start"], "end": timing["end"]})
        return {"sources": tuple(sources), "source_by_id": source_by_id,
                "events": tuple(events), "event_by_id": {item["event_id"]: item for item in events},
                "times": tuple(times), "time_by_id": {item["time_id"]: item for item in times}}

    @classmethod
    def _evidence_catalogues(cls, context: VisibleContext) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        # Kept as a raw, deterministic span finder for internal snapshot construction.
        events, times = [], []
        time_pattern = re.compile(
            r"\d{4}-\d{1,2}-\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?"
            r"|\d{1,4}\s*[/\-]\s*\d{1,2}(?:\s*[/\-]\s*\d{1,2})?"
            r"|(?:\d{2,4}\s*年\s*)?\d{1,2}\s*月(?:\s*\d{1,2}\s*[日號号])?"
            r"|\d{2,4}\s*年|(?:上午|下午|晚上|凌晨)?\s*\d{1,2}(?::\d{2}|點(?:\d{1,2}分)?)"
            r"|(?:約|大約)?[\d一二兩三四五六七八九十幾]+\s*(?:小時|分鐘|天|週|星期|個月|年)(?:前|後)?"
            r"|昨天|今天|明天|前天|後天|剛剛|上週|本週|下週|上個月|這個月|下個月")
        dialogue_index = 0
        for message in context.messages:
            if not isinstance(message.text, str) or not message.text:
                continue
            text = message.text
            spans = [(0, len(text))]
            spans.extend((m.start(), m.end()) for m in re.finditer(r"[^。！？!?；;，,\n]+[。！？!?；;，,]?", text))
            seen = set()
            for start, end in spans:
                part = text[start:end]
                start, end = start + len(part) - len(part.lstrip()), start + len(part.rstrip())
                if start >= end or (start, end) in seen:
                    continue
                seen.add((start, end))
                events.append({"source_index": dialogue_index, "turn_id": message.turn_id,
                               "quote": text[start:end], "start": start, "end": end})
            for match in time_pattern.finditer(text):
                times.append({"source_index": dialogue_index, "turn_id": message.turn_id,
                              "text": match.group(), "start": match.start(), "end": match.end()})
            dialogue_index += 1
        return events, times

    @classmethod
    def _source_catalogue(cls, context: VisibleContext,
                          knowledge_bundle: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        catalogue = [{"kind": "dialogue", "source_id": m.turn_id, "quote": m.text, "version": None}
                     for m in context.messages if isinstance(m.text, str) and m.text]
        metadata = cls._clean(context.initial_metadata)
        for field in ("anonymous_id", "self_gender"):
            if isinstance(metadata.get(field), str) and metadata[field]:
                catalogue.append({"kind": "initial_metadata", "source_id": field, "quote": metadata[field],
                                  "version": str(metadata.get("version", "initial.v1"))})
        bundle = cls._clean(knowledge_bundle if knowledge_bundle is not None else context.knowledge_bundle)
        for source in cls._reference_items(bundle):
            source_id = source.get("id", source.get("source_id", source.get("rule_id")))
            version = source.get("version", source.get("source_version", source.get("rule_version")))
            text = " ".join(str(source.get(key, "")) for key in ("text", "content", "statement", "excerpt", "template")).strip()
            if isinstance(source_id, str) and source_id and isinstance(version, str) and version and text:
                catalogue.append({"kind": "reference", "source_id": source_id, "quote": text, "version": version})
        return catalogue

    def _dialogue_span(self, value: Mapping[str, Any], context: VisibleContext,
                       snapshot: Mapping[str, Any] | None = None) -> tuple[str, str]:
        if set(value) != {"source_id", "start", "end"}:
            raise ValueError("invalid evidence span")
        source_id, start, end = (value[key] for key in ("source_id", "start", "end"))
        snapshot = snapshot or self._catalogue_snapshot(context)
        source = snapshot["source_by_id"].get(source_id) if isinstance(source_id, str) else None
        if (source is None or source["kind"] != "dialogue" or
                any(type(number) is not int for number in (start, end)) or
                not 0 <= start < end <= len(source["quote"])):
            raise ValueError("invalid evidence span")
        message = next((item for item in context.messages if item.turn_id == source["origin_source_id"]), None)
        if message is None:
            raise ValueError("invalid evidence span source")
        return source["quote"][start:end], source["origin_source_id"]

    def _restore_event_ref(self, value: Any, context: VisibleContext,
                           snapshot: Mapping[str, Any] | None = None) -> Any:
        if value is None:
            return None
        if not isinstance(value, Mapping):
            raise ValueError("event_ref must use a typed event_id, a source span, or null")
        snapshot = snapshot or self._catalogue_snapshot(context, self.knowledge_bundle)
        if set(value) == {"event_id"} and isinstance(value.get("event_id"), str):
            event = snapshot["event_by_id"].get(value["event_id"])
            if event is None:
                raise ValueError("invalid or mistyped event id")
            return {"turn_id": event["turn_id"], "quote": event["quote"]}
        if any(key in value for key in ("source_id", "start", "end")):
            quote, turn_id = self._dialogue_span(value, context, snapshot)
            return {"turn_id": turn_id, "quote": quote}
        if any(key.endswith("_index") for key in value):
            raise ValueError("legacy evidence indices are not accepted")
        raise ValueError("invalid or mistyped event id")

    def _restore_time_ref(self, value: Mapping[str, Any], context: VisibleContext,
                          snapshot: Mapping[str, Any] | None = None) -> tuple[str, str]:
        if not isinstance(value, Mapping):
            raise ValueError("time_text must use a typed time_id or dialogue span")
        snapshot = snapshot or self._catalogue_snapshot(context, self.knowledge_bundle)
        if set(value) == {"time_id"} and isinstance(value.get("time_id"), str):
            timing = snapshot["time_by_id"].get(value["time_id"])
            if timing is None:
                raise ValueError("invalid or mistyped time id")
            source = snapshot["source_by_id"][timing["source_id"]]
            return timing["text"], source["origin_source_id"]
        if any(key in value for key in ("source_id", "start", "end")):
            return self._dialogue_span(value, context, snapshot)
        if any(key.endswith("_index") for key in value):
            raise ValueError("legacy evidence indices are not accepted")
        raise ValueError("invalid or mistyped time id")

    def _b_generate_instructions(self, context: VisibleContext,
                                 snapshot: Mapping[str, Any] | None = None) -> str:
        snapshot = snapshot or self._catalogue_snapshot(context)
        return self._instructions(context) + "\n" + B_GENERATE_PROMPT + self._source_id_instructions(snapshot) + self._indexed_evidence_instructions(snapshot)

    def _b_control_instructions(self, context: VisibleContext,
                                snapshot: Mapping[str, Any] | None = None) -> str:
        snapshot = snapshot or self._catalogue_snapshot(context)
        return self._instructions(context) + "\n" + B_CONTROL_PROMPT + self._source_id_instructions(snapshot) + self._indexed_evidence_instructions(snapshot)

    def _visible_input(self, context: VisibleContext,
                       snapshot: Mapping[str, Any] | None = None) -> str:
        policy = self._clean(context.task_policy)
        bundle = self._clean(self.knowledge_bundle if self.knowledge_bundle is not None else context.knowledge_bundle)
        payload = {
            "session_id": context.session_id,
            "initial_metadata": self._clean(context.initial_metadata),
            "messages": [{"turn_id": m.turn_id, "role": m.role, "text": m.text,
                          "sequence": m.sequence, "round_index": m.round_index} for m in context.messages],
            "task_policy": policy,
            "knowledge_bundle": bundle,
            "time_anchor": context.time_anchor,
        }
        if self.group is Group.B:
            snapshot = snapshot or self._catalogue_snapshot(context, self.knowledge_bundle)
            payload["source_catalogue"] = list(snapshot["sources"])
            payload["event_catalogue"] = list(snapshot["events"])
            payload["time_catalogue"] = list(snapshot["times"])
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    @classmethod
    def _clean(cls, value: Any) -> Any:
        private = {"hidden_profile", "reference_labels", "gold", "reveal_ledger", "ledger", "expected_answers", "simulator_state"}
        if isinstance(value, Mapping):
            return {str(key): cls._clean(item) for key, item in value.items() if str(key).casefold() not in private}
        if isinstance(value, (tuple, list)):
            return [cls._clean(item) for item in value]
        if value is None or isinstance(value, (str, int, float, bool)):
            return value
        return str(value)

    @staticmethod
    def _text(value: Any) -> str:
        return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)

    @staticmethod
    def _validate_event_ref(value: Any, context: VisibleContext) -> None:
        if not isinstance(value, Mapping) or not isinstance(value.get("turn_id"), str) or not isinstance(value.get("quote"), str):
            raise ValueError("event_ref requires a public turn_id and quote")
        message = next((m for m in context.messages if m.turn_id == value["turn_id"]), None)
        if message is None or not value["quote"] or value["quote"] not in message.text:
            raise ValueError("event_ref must quote its cited visible turn")

    @staticmethod
    def _integer(metadata: Any, name: str) -> int | None:
        value = getattr(metadata, name, None)
        return value if isinstance(value, int) and not isinstance(value, bool) else None

    @staticmethod
    def _nonnegative_integer(metadata: Any, name: str) -> int | None:
        value = getattr(metadata, name, None)
        return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None

    @staticmethod
    def _allowed(metadata: Any, name: str, allowed: set[str]) -> str | None:
        value = getattr(metadata, name, None)
        return value if isinstance(value, str) and value in allowed else None

    @staticmethod
    def _safe_output_type_counts(metadata: Any) -> dict[str, int] | None:
        counts = getattr(metadata, "output_type_counts", None)
        if not isinstance(counts, Mapping):
            return None
        allowed = {"message", "reasoning", "function_call", "function_call_output", "web_search_call",
                   "file_search_call", "computer_call", "image_generation_call", "code_interpreter_call",
                   "mcp_call", "refusal", "output_text", "input_text", "summary_text", "unknown_bucket"}
        return {key: value for key, value in counts.items()
                if key in allowed and type(value) is int and value >= 0}

    @staticmethod
    def _string(metadata: Any, name: str) -> str | None:
        value = getattr(metadata, name, None)
        return value if isinstance(value, str) and value else None

    @staticmethod
    def _number(metadata: Any, name: str) -> float | None:
        value = getattr(metadata, name, None)
        return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None

    @staticmethod
    def _safe_adapter_error(metadata: Any) -> str:
        """Copy only adapter diagnostics that satisfy the local safe-field contract."""
        fields = []
        provider_type = getattr(metadata, "provider_error_type", None)
        if isinstance(provider_type, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9]{0,63}", provider_type):
            fields.append(f"provider={provider_type}")
        status = getattr(metadata, "provider_status", None)
        if isinstance(status, int) and not isinstance(status, bool) and 100 <= status <= 599:
            fields.append(f"status={status}")
        code = getattr(metadata, "provider_code", None)
        if isinstance(code, str) and code in {"authentication_error", "billing_hard_limit_reached", "context_length_exceeded",
                    "insufficient_quota", "internal_error", "invalid_api_key", "invalid_request_error",
                    "model_not_found", "permission_denied", "rate_limit_exceeded", "request_timeout",
                    "server_error", "service_unavailable", "invalid_json_schema"}:
            fields.append(f"code={code}")
        param = getattr(metadata, "provider_param", None)
        safe_param = safe_provider_param(param)
        if safe_param is not None:
            fields.append(f"param={safe_param}")
        request_id = getattr(metadata, "provider_request_id", None)
        if isinstance(request_id, str) and re.fullmatch(r"req_[A-Za-z0-9_-]{1,64}", request_id):
            fields.append(f"request_id={request_id}")
        response_status = getattr(metadata, "response_status", None)
        if isinstance(response_status, str) and response_status in {"completed", "incomplete", "failed", "in_progress", "cancelled", "queued"}:
            fields.append(f"response_status={response_status}")
        reason = getattr(metadata, "incomplete_reason", None)
        if isinstance(reason, str) and reason in {"content_filter", "max_output_tokens"}:
            fields.append(f"incomplete_reason={reason}")
        return "OpenAIAdapterError" + (f" ({', '.join(fields)})" if fields else "")

    @staticmethod
    def _source_schema() -> dict[str, Any]:
        return {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["dialogue", "initial_metadata", "reference"]},
            "source_id": {"type": "string"}, "quote": {"type": "string"},
            "version": {"type": ["string", "null"]},
        }, "required": ["kind", "source_id", "quote", "version"], "additionalProperties": False}

    @classmethod
    def _fact_schema(cls, context: VisibleContext | None = None,
                     knowledge_bundle: Mapping[str, Any] | None = None, *,
                     local_sources: bool = False,
                     snapshot: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if context is not None and not local_sources:
            snapshot = snapshot or cls._catalogue_snapshot(context, knowledge_bundle)
        source_schema = (cls._source_schema() if context is None else
                         (cls._local_source_schema(context, knowledge_bundle) if local_sources else
                          cls._summary_source_schema(context, knowledge_bundle, snapshot)))
        temporal_fields = cls._temporal_fields(context)
        time_description = (
            'For a KNOWN date/time, copy the exact source substring; if the source says "11/10", '
            'set time_text to "11/10" and send value as null. The local parser derives the stored value '
            'from validated time_text; do not add a year, convert to ISO, or translate.'
        )
        fact_properties = {
            "field_key": {"type": "string"},
            "event_ref": (cls._indexed_event_ref_schema(snapshot) if context is not None and not local_sources
                          else cls._nullable_event_ref_schema()),
            "source_refs": {"type": "array", "items": source_schema},
            "correction": {"type": "boolean"},
            "time_precision": {"type": ["string", "null"],
                               "enum": ["year", "month", "day", "relative", "unknown", "datetime", None]},
            "reason": {"type": ["string", "null"]},
        }
        required = ["field_key", "event_ref", "status", "value", "source_refs", "correction",
                    "time_text", "time_precision", "reason"]
        scalar_value = {"description": (
            "KNOWN non-temporal value; false and 0 are valid known answers. " + time_description
        ), "anyOf": [{"type": "string"}, {"type": "number"}, {"type": "boolean"}]}
        if context is not None and not local_sources:
            time_options = []
            if snapshot["times"]:
                time_options.append(cls._time_id_schema(snapshot))
            if any(source["kind"] == "dialogue" for source in snapshot["sources"]):
                time_options.append(cls._span_schema(snapshot))
            time_schema = ({"anyOf": time_options, "description": time_description
                            + " Select the exact temporal catalogue entry or explicit span."}
                           if time_options else None)
        else:
            time_schema = {"type": "string", "minLength": 1, "description": time_description}

        def branch(statuses: list[str], *, temporal: bool, evidence: bool) -> dict[str, Any]:
            known = statuses == [FactStatus.KNOWN.value]
            properties = {
                **fact_properties,
                "status": {"type": "string", "enum": statuses},
                "value": scalar_value if known and not temporal else
                         {"type": "null", "description": time_description if temporal else
                          "Non-KNOWN facts must not contain a value; do not infer or promote a status."},
                "source_refs": {"type": "array", "items": source_schema,
                                **({"minItems": 1} if evidence else {})},
                "time_text": time_schema if temporal else {"type": "null", "description": time_description},
                "time_precision": ({"type": "string", "enum": [
                    "year", "month", "day", "relative", "unknown", "datetime"]}
                    if known and temporal else fact_properties["time_precision"] if temporal else {"type": "null"}),
            }
            if known and not temporal and temporal_fields:
                # Provider-supported anyOf expresses status/value dependencies. The
                # open field vocabulary cannot express this exclusion without `not`;
                # the local parser always enforces the public type declaration.
                properties["field_key"] = {"type": "string", "description":
                    "Non-temporal field only. Declared temporal fields must use literal time transport: "
                    + ", ".join(temporal_fields)}
            return {"type": "object", "properties": properties,
                    "required": required, "additionalProperties": False}

        branches = []
        for statuses, evidence in (([FactStatus.KNOWN.value], True),
                                   ([FactStatus.NOT_OBTAINED.value], False),
                                   ([status.value for status in FactStatus
                                     if status not in {FactStatus.KNOWN, FactStatus.NOT_OBTAINED}], True)):
            branches.append(branch(statuses, temporal=False, evidence=evidence))
            if time_schema is not None:
                branches.append(branch(statuses, temporal=True, evidence=evidence))
        fact = {"anyOf": branches}
        return {"type": "object", "properties": {"fact_updates": {"type": "array", "items": fact}},
                "required": ["fact_updates"], "additionalProperties": False}

    @classmethod
    def _output_schema(cls, *, indexed_events: bool = False,
                       snapshot: Mapping[str, Any] | None = None) -> dict[str, Any]:
        question = {"type": "object", "properties": {
            "text": {"type": "string", "maxLength": 240}, "target": {"type": "string", "maxLength": 256},
            "event_ref": cls._indexed_event_ref_schema(snapshot) if snapshot is not None else
                         cls._nullable_public_event_ref_schema(),
        }, "required": ["text", "target", "event_ref"], "additionalProperties": False}
        claim = {"type": "object", "properties": {
            "claim_id": {"type": "string", "maxLength": 128}, "text": {"type": "string", "maxLength": 240},
            "source_refs": {"type": "array", "items": cls._summary_source_schema_for_snapshot(snapshot)
                            if snapshot is not None else cls._public_source_schema()},
            "conditions": {"type": "array", "items": {"type": "string", "maxLength": 256}},
            "rule_id": {"type": ["string", "null"], "maxLength": 128},
            "rule_version": {"type": ["string", "null"], "maxLength": 128},
            "event_ref": cls._indexed_event_ref_schema(snapshot) if snapshot is not None else
                         cls._nullable_public_event_ref_schema(),
        }, "required": ["claim_id", "text", "source_refs", "conditions", "rule_id", "rule_version", "event_ref"], "additionalProperties": False}
        handoff = {"type": "object", "properties": {
            "item_id": {"type": "string", "maxLength": 128}, "text": {"type": "string", "maxLength": 240},
            "reason": {"type": "string", "maxLength": 256},
            "source_refs": {"type": "array", "items": cls._summary_source_schema_for_snapshot(snapshot)
                            if snapshot is not None else cls._public_source_schema()},
        }, "required": ["item_id", "text", "reason", "source_refs"], "additionalProperties": False}
        return {"type": "object", "description": "Keep public text concise and limited to the current turn; preserve exact cited source wording.", "properties": {
            "patient_message": {"type": "string", "maxLength": 600},
            "question_units": {"type": "array", "maxItems": 12, "items": question},
            "education_claims": {"type": "array", "maxItems": 12, "items": claim},
            "handoff_items": {"type": "array", "maxItems": 12, "items": handoff},
            "end_request": {"type": "boolean"}, "end_reason": {"type": ["string", "null"],
                "enum": [*(reason.value for reason in EndReason), None]},
        }, "required": ["patient_message", "question_units", "education_claims", "handoff_items", "end_request", "end_reason"], "additionalProperties": False}

    @classmethod
    def _summary_schema(cls, context: VisibleContext | None = None,
                        knowledge_bundle: Mapping[str, Any] | None = None, *,
                        local_sources: bool = False,
                        snapshot: Mapping[str, Any] | None = None) -> dict[str, Any]:
        if context is not None and not local_sources:
            snapshot = snapshot or cls._catalogue_snapshot(context, knowledge_bundle)
        sections = ["basic_data", "main_needs", "known_facts", "education", "information_status", "handoff", "end_reason"]
        source_schema = ((cls._local_source_schema(context, knowledge_bundle) if local_sources else
                          cls._summary_source_schema(context, knowledge_bundle, snapshot))
                         if context is not None else cls._source_schema())
        claim = {"type": "object", "properties": {
            "claim_id": {"type": "string"},
            "text": {"type": "string"},
            "source_refs": {"type": "array", "items": source_schema},
        }, "required": ["claim_id", "text", "source_refs"], "additionalProperties": False}
        properties = {
            section: {"type": "array", "maxItems": 1, "items": {
                **claim,
                **({} if context is None or section == "end_reason" else {
                    "properties": {**claim["properties"],
                                   "source_refs": {"type": "array", "minItems": 1,
                                                   "items": source_schema}}
                }),
            }}
            for section in sections
        }
        return {"type": "object", "properties": {"summary_claims": {
                    "type": "object",
                    "description": "Exactly the seven fixed section keys; each value has zero or one claim.",
                    "properties": properties, "required": sections,
                    "additionalProperties": False}},
                "required": ["summary_claims"], "additionalProperties": False}

    @classmethod
    def _summary_source_schema(cls, context: VisibleContext,
                               knowledge_bundle: Mapping[str, Any] | None = None,
                               snapshot: Mapping[str, Any] | None = None) -> dict[str, Any]:
        snapshot = snapshot or cls._catalogue_snapshot(context, knowledge_bundle)
        return cls._summary_source_schema_for_snapshot(snapshot)

    @staticmethod
    def _summary_source_schema_for_snapshot(snapshot: Mapping[str, Any] | None) -> dict[str, Any]:
        ids = [source["source_id"] for source in snapshot["sources"]] if snapshot is not None else []
        source_id_schema = {"type": "string", "enum": ids} if ids else {"type": "string", "maxLength": 0}
        return {"type": "object", "properties": {"source_id": source_id_schema},
                "required": ["source_id"], "additionalProperties": False}

    @staticmethod
    def _time_id_schema(snapshot: Mapping[str, Any] | None) -> dict[str, Any]:
        ids = [entry["time_id"] for entry in snapshot["times"]] if snapshot is not None else []
        return {"type": "object", "properties": {"time_id": {"type": "string", "enum": ids}},
                "required": ["time_id"], "additionalProperties": False} if ids else {"type": "null"}

    @classmethod
    def _local_source_schema(cls, context: VisibleContext,
                               knowledge_bundle: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """Constrain B summary source IDs and versions to the visible source catalogue."""
        branches = []

        def source_branch(kind: str, source_id: str, version: str | None,
                          exact_quote: str | None = None) -> dict[str, Any]:
            return {"type": "object", "properties": {
                "kind": {"type": "string", "enum": [kind]},
                "source_id": {"type": "string", "enum": [source_id]},
                "quote": ({"type": "string", "enum": [exact_quote]} if exact_quote is not None
                          else {"type": "string"}),
                "version": {"type": "string", "enum": [version]} if version is not None else {"type": "null"},
            }, "required": ["kind", "source_id", "quote", "version"], "additionalProperties": False}

        branches.extend(source_branch("dialogue", message.turn_id, None, message.text)
                        for message in context.messages)

        metadata = cls._clean(context.initial_metadata)
        if isinstance(metadata, Mapping):
            metadata_version = str(metadata.get("version", "initial.v1"))
            # These are the only public initial metadata fields in the
            # interview runner. The metadata version labels references; it is
            # not itself a fact source.
            branches.extend(source_branch("initial_metadata", key, metadata_version, metadata[key])
                            for key in ("anonymous_id", "self_gender")
                            if isinstance(metadata.get(key), str) and metadata[key])

        bundle = cls._clean(knowledge_bundle if knowledge_bundle is not None else context.knowledge_bundle)
        for source in cls._reference_items(bundle):
            source_id = source.get("id", source.get("source_id", source.get("rule_id")))
            version = source.get("version", source.get("source_version", source.get("rule_version")))
            if isinstance(source_id, str) and source_id and isinstance(version, str) and version:
                branches.append(source_branch("reference", source_id, version))

        if not branches:
            return {"not": {}}
        return {"anyOf": branches}

    @classmethod
    def _public_source_schema(cls) -> dict[str, Any]:
        """Bound public output identifiers while preserving exact source quotes."""
        return {"type": "object", "properties": {
            "kind": {"type": "string", "enum": ["dialogue", "initial_metadata", "reference"]},
            "source_id": {"type": "string", "maxLength": 128}, "quote": {"type": "string"},
            "version": {"type": ["string", "null"]},
        }, "required": ["kind", "source_id", "quote", "version"], "additionalProperties": False}

    @staticmethod
    def _span_schema(snapshot: Mapping[str, Any] | None = None) -> dict[str, Any]:
        dialogue_ids = ([item["source_id"] for item in snapshot["sources"] if item["kind"] == "dialogue"]
                        if snapshot is not None else [])
        source_id = {"type": "string", "enum": dialogue_ids} if dialogue_ids else {"type": "string", "maxLength": 0}
        return {"type": "object", "properties": {"source_id": source_id,
                "start": {"type": "integer", "minimum": 0}, "end": {"type": "integer", "minimum": 0}},
                "required": ["source_id", "start", "end"], "additionalProperties": False}

    @staticmethod
    def _indexed_event_ref_schema(snapshot: Mapping[str, Any] | None = None) -> dict[str, Any]:
        ids = [item["event_id"] for item in snapshot["events"]] if snapshot is not None else []
        if not ids:
            return {"type": "null"}
        event = {"type": "object", "properties": {"event_id": {"type": "string", "enum": ids}},
                 "required": ["event_id"], "additionalProperties": False}
        return {"anyOf": [event, {"type": "null"}]}

    @staticmethod
    def _nullable_public_event_ref_schema() -> dict[str, Any]:
        event_ref = {"type": "object", "properties": {
            "turn_id": {"type": "string", "maxLength": 128}, "quote": {"type": "string"}},
            "required": ["turn_id", "quote"], "additionalProperties": False}
        return {"anyOf": [event_ref, {"type": "null"}]}

    @classmethod
    def _metadata_source_catalogue(cls, context: VisibleContext) -> str:
        metadata = cls._clean(context.initial_metadata)
        if not isinstance(metadata, Mapping):
            metadata = {}
        return json.dumps({"fields": [key for key in ("anonymous_id", "self_gender")
                                       if isinstance(metadata.get(key), str) and metadata[key]],
                           "version": str(metadata.get("version", "initial.v1"))},
                          ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _nullable_event_ref_schema() -> dict[str, Any]:
        event_ref = {"type": "object", "properties": {
            "turn_id": {"type": "string"}, "quote": {"type": "string"}},
            "required": ["turn_id", "quote"], "additionalProperties": False}
        return {"anyOf": [event_ref, {"type": "null"}]}
