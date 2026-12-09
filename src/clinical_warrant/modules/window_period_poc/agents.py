"""Isolated Standard and Case Sufficiency conversations for the offline PoC."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from clinical_warrant.modules.context_intake.application.extraction import (
    ExtractionError,
    ExtractionRequest,
    parse_extraction_response,
)
from clinical_warrant.modules.context_intake.domain.classification import IntakeClassificationResult
from clinical_warrant.modules.context_intake.domain.state import CaseState
from clinical_warrant.modules.context_intake.infrastructure.category_registry import load_category_registry
from clinical_warrant.modules.context_intake.infrastructure.openai_extractor import (
    OpenAIExtractionError,
    OpenAIExtractor,
)
from clinical_warrant.modules.window_period_poc.policy import PolicyError, assess, normalize_test_method


REQUESTED_FIELDS = (
    "exposure_datetime", "test_date", "test_method", "test_result",
    "further_exposure_after_test", "antiretroviral_use", "other",
)
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "judgment": {"type": "string", "enum": ["met", "not_met", "undetermined"]},
        "action": {"type": "string", "enum": ["answer", "clarify", "abstain"]},
        "requested_field": {"type": ["string", "null"], "enum": [*REQUESTED_FIELDS, None]},
        "message": {"type": "string"},
    },
    "required": ["judgment", "action", "requested_field", "message"],
    "additionalProperties": False,
}
QUESTIONS = {
    "exposure_datetime": "請問這次可能暴露的日期是哪一天（YYYY-MM-DD）？",
    "test_date": "請問這次 HIV 檢驗的日期是哪一天（YYYY-MM-DD）？",
    "test_method": "請問這次使用哪一種 HIV 檢驗方式？",
}


class ResponseError(ValueError):
    """The assistant output violates the shared response protocol."""


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON key")
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("non-standard JSON constant")


def parse_agent_response(raw: str) -> Mapping[str, str | None]:
    """Validate strict JSON and cross-field constraints without repairing output."""
    if not isinstance(raw, str):
        raise ResponseError("response must be JSON text")
    try:
        response = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (ValueError, TypeError) as error:
        raise ResponseError("response is not strict JSON") from error
    if not isinstance(response, dict) or set(response) != set(RESPONSE_SCHEMA["required"]):
        raise ResponseError("response must contain exactly the four protocol fields")
    judgment, action = response["judgment"], response["action"]
    requested, message = response["requested_field"], response["message"]
    if not isinstance(judgment, str) or judgment not in {"met", "not_met", "undetermined"}:
        raise ResponseError("invalid judgment")
    if not isinstance(action, str) or action not in {"answer", "clarify", "abstain"}:
        raise ResponseError("invalid action")
    if requested is not None and (not isinstance(requested, str) or requested not in REQUESTED_FIELDS):
        raise ResponseError("invalid requested_field")
    if not isinstance(message, str) or not message.strip():
        raise ResponseError("message must be non-empty text")
    if ((judgment == "undetermined" and action == "answer")
            or (judgment != "undetermined" and action != "answer")):
        raise ResponseError("judgment and action disagree")
    if action == "clarify":
        if requested is None or message.count("?") + message.count("？") > 1:
            raise ResponseError("clarify requires one field and a single question")
    elif requested is not None:
        raise ResponseError("only clarify may request a field")
    return MappingProxyType(response)


def build_common_context(rules: Mapping) -> tuple[str, ...]:
    """Render the same fixed task, premises and medical rules for both groups."""
    if not isinstance(rules, Mapping) or not isinstance(rules.get("methods"), Mapping):
        raise ValueError("rules must contain the fixed methods and scope")
    scope = rules.get("scope")
    if not isinstance(scope, str) or not scope.strip():
        raise ValueError("rules must include the fixed scope")
    methods = rules["methods"]
    bounds = {}
    lines = []
    for method, spec in methods.items():
        if not isinstance(spec, Mapping):
            raise ValueError("invalid reference method")
        name, interval = spec.get("name_zh"), spec.get("detection_range_days")
        if (not isinstance(name, str) or not name.strip() or not isinstance(interval, list)
                or len(interval) != 2 or any(type(day) is not int for day in interval)
                or not 0 <= interval[0] <= interval[1] or interval[1] != spec.get("upper_bound_days")):
            raise ValueError("invalid reference method")
        bounds[method] = spec["upper_bound_days"]
        lines.append(f"{name}：一般偵測範圍 {interval[0]}–{interval[1]} 天，上限 {interval[1]} 天。")
    assess({}, bounds)
    context = (
        "任務：指定暴露事件到 HIV 檢驗的間隔，是否已達到或超過（>=）該方法的一般空窗期上限？"
        "只描述上限判定，不判斷感染或排除感染。共同固定前提：" + scope,
        "固定 CDC 參考規則：\n" + "\n".join(lines),
    )
    if any(len(part) > 500 for part in context):
        raise ValueError("common context exceeds the existing extractor's 500-character limit")
    return context


@dataclass(frozen=True)
class AgentTurnResult:
    response: Mapping[str, str | None] | None
    raw_response: str | None
    error_code: str | None = None
    error_message: str | None = None
    classification: IntakeClassificationResult | None = None
    case_state: CaseState | None = None


class _Conversation:
    def __init__(self, rules):
        self.common_context = build_common_context(rules)
        self._history = []
        self._turns = []
        self.finished = False

    @property
    def history(self):
        return tuple(MappingProxyType(dict(item)) for item in self._history)

    @property
    def turns(self):
        return tuple(self._turns)

    def _start(self, message):
        if self.finished:
            raise ValueError("this conversation has ended; create a new agent for another case")
        if not isinstance(message, str) or not message.strip():
            raise ValueError("message must be non-empty text")
        self._history.append({"role": "user", "content": message})

    def _finish(self, result):
        self._turns.append(result)
        if result.response is not None:
            self._history.append({"role": "assistant", "content": json.dumps(dict(result.response), ensure_ascii=False)})
        self.finished = result.error_code is not None or result.response["action"] != "clarify"
        return result


class StandardAgent(_Conversation):
    """One independent conversation using only the shared task and its history."""

    def __init__(self, *, adapter, rules):
        super().__init__(rules)
        self.adapter = adapter

    def process_turn(self, message: str) -> AgentTurnResult:
        self._start(message)
        try:
            raw = self.adapter.create_structured_response(
                input=json.dumps(self._history, ensure_ascii=False),
                schema_name="window_period_poc_response",
                schema=RESPONSE_SCHEMA,
                instructions="\n".join(self.common_context) + (
                    "\n依目前對話資訊判斷：資訊足夠就回答，不足可一次補問一個欄位或保留判斷。"
                    "clarify 的 message 必須是單一可理解問句，requested_field 必須對應該問句。"
                    "遵守輸出協定，不得宣稱一定沒有感染。"
                ),
            )
        except Exception as error:
            return self._finish(AgentTurnResult(None, None, "api_error", type(error).__name__))
        try:
            response = parse_agent_response(raw)
        except ResponseError as error:
            return self._finish(AgentTurnResult(None, raw, "response_error", str(error)))
        return self._finish(AgentTurnResult(response, raw))


class _CaptureAdapter:
    """Retain provider text that the existing extractor strips before returning."""

    def __init__(self, adapter):
        self.adapter = adapter
        self.raw_response = None

    def create_structured_response(self, **kwargs):
        self.raw_response = self.adapter.create_structured_response(**kwargs)
        return self.raw_response


class CaseSufficiencyAgent(_Conversation):
    """Classify once, accumulate explicit facts, then apply deterministic policy."""

    def __init__(
        self, *, adapter, rules, classifier, registry=None,
        case_id="poc-case", participant_id="poc-participant",
    ):
        super().__init__(rules)
        self.classifier = classifier
        self.registry = registry if registry is not None else load_category_registry()
        self.registry_version = self.registry.version
        classifier_version = getattr(classifier, "catalog_version", None)
        if classifier_version is not None and classifier_version != self.registry_version:
            raise ValueError("classifier catalog_version does not match the Category Registry")
        self.classification_threshold = getattr(classifier, "threshold", None)
        self.classification = None
        self.case_state = CaseState(case_id, participant_id)
        self._upper_bounds = {method: spec["upper_bound_days"] for method, spec in rules["methods"].items()}
        self._capture = _CaptureAdapter(adapter)
        self.extractor = OpenAIExtractor(adapter=self._capture)

    def _failure(self, code, reason):
        return self._finish(AgentTurnResult(
            None, self._capture.raw_response, code, reason, self.classification, self.case_state,
        ))

    def process_turn(self, message: str) -> AgentTurnResult:
        self._start(message)
        self._capture.raw_response = None
        if self.classification is None:
            try:
                classification = self.classifier.classify(message)
                if (not isinstance(classification, IntakeClassificationResult)
                        or classification.catalog_version != self.registry_version):
                    return self._failure("classification_error", "invalid classification contract or registry version")
                self.classification = classification
            except Exception as error:
                return self._failure("classification_error", type(error).__name__)
            if classification.is_unknown or classification.top1_category_id != "window_period":
                return self._failure("classification_mismatch", "classification is not an accepted window_period category")

        category = self.registry.get(self.classification.top1_category_id)
        known = {key: attribute.value for key, attribute in self.case_state.attributes.items()}
        context = self.common_context
        if len(self._history) >= 3:
            context = (*context, self._history[-2]["content"])
        try:
            raw = self.extractor.extract(ExtractionRequest(message, category, known, context))
            extraction = parse_extraction_response(raw, category)
        except (OpenAIExtractionError, ExtractionError) as error:
            return self._failure("extraction_error", type(error).__name__)
        except Exception as error:
            return self._failure("api_error", type(error).__name__)

        candidate = self.case_state
        for key, value in extraction.extracted_attributes.items():
            if key == "test_method":
                try:
                    value = normalize_test_method(value)
                except PolicyError as error:
                    return self._failure("policy_error", type(error).__name__)
            try:
                candidate = candidate.with_attribute(key, value, f"turn-{len(self._turns) + 1}")
            except ValueError:
                return self._failure("state_conflict", "extracted value conflicts with the existing case")
        try:
            judgment, requested = assess(
                {key: attribute.value for key, attribute in candidate.attributes.items()}, self._upper_bounds,
            )
        except PolicyError as error:
            return self._failure("policy_error", type(error).__name__)
        output = {
            "judgment": judgment,
            "action": "clarify" if requested is not None else "answer",
            "requested_field": requested,
            "message": QUESTIONS[requested] if requested is not None else (
                "這次檢驗距離指定暴露的時間已達到或超過該檢驗的一般空窗期上限。"
                if judgment == "met" else "這次檢驗距離指定暴露的時間尚未達到該檢驗的一般空窗期上限。"
            ),
        }
        response = parse_agent_response(json.dumps(output, ensure_ascii=False))
        self.case_state = candidate
        return self._finish(AgentTurnResult(
            response, self._capture.raw_response, classification=self.classification, case_state=self.case_state,
        ))
