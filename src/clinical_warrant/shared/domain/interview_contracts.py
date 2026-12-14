"""Versioned interview ports. No HTTP, SDK, hidden profiles or scoring state."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Mapping, Protocol

CONTRACT_VERSION = "interview.v1"
REPAIR_POLICY_VERSION = "validation-feedback.v1"
CHECKPOINT_VERSION = "verified-interview-state.v1"


class FactStatus(str, Enum):
    KNOWN = "known"
    NOT_OBTAINED = "not_obtained"
    UNKNOWN = "unknown"
    DECLINED = "declined"
    NOT_APPLICABLE = "not_applicable"
    UNRESOLVED = "unresolved"


class Group(str, Enum):
    A = "A"
    A_PLUS = "A+"
    B = "B"


class EndReason(str, Enum):
    COMPLETED = "completed"
    PARTICIPANT_STOP = "participant_stop"
    ROUND_LIMIT = "round_limit"
    HUMAN_HANDOFF = "human_handoff"
    TECHNICAL_FAILURE = "technical_failure"
    BUDGET_EXHAUSTED = "budget_exhausted"


class OperationStatus(str, Enum):
    PROCESSING = "processing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    INTERRUPTED = "interrupted"


class MessageRole(str, Enum):
    USER = "user"
    ASSISTANT = "assistant"


class SummarySection(str, Enum):
    BASIC_DATA = "basic_data"
    MAIN_NEEDS = "main_needs"
    KNOWN_FACTS = "known_facts"
    EDUCATION = "education"
    INFORMATION_STATUS = "information_status"
    HANDOFF = "handoff"
    END_REASON = "end_reason"


@dataclass(frozen=True)
class SourceRef:
    kind: str  # dialogue / initial_metadata / reference
    source_id: str  # turn_id / metadata field_key / reference ID
    quote: str
    version: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in {"dialogue", "initial_metadata", "reference"}:
            raise ValueError("unsupported source kind")
        if not self.source_id or not self.quote:
            raise ValueError("source_id and quote are required")


@dataclass(frozen=True)
class Message:
    turn_id: str
    session_id: str
    sequence: int
    role: str
    text: str
    round_index: int
    created_at: str
    status: str = "completed"


@dataclass(frozen=True)
class FactUpdate:
    field_key: str
    event_id: str | None
    status: FactStatus
    value: Any = None
    source_refs: tuple[SourceRef, ...] = ()
    correction: bool = False
    time_text: str | None = None
    time_precision: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class InquiryRecord:
    turn_id: str
    text: str


@dataclass(frozen=True)
class FactRecord:
    fact_id: str
    field_key: str
    event_id: str | None
    status: FactStatus
    value: Any
    source_refs: tuple[SourceRef, ...]
    revision: int
    inquiries: tuple[InquiryRecord, ...] = ()
    history: tuple[Mapping[str, Any], ...] = ()
    time_text: str | None = None
    time_precision: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class QuestionUnit:
    text: str
    target: str
    event_ref: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class SummaryClaim:
    claim_id: str
    section: str
    text: str
    source_refs: tuple[SourceRef, ...] = ()


@dataclass(frozen=True)
class SummarySnapshot:
    summary_id: str
    session_revision: int
    claims: tuple[SummaryClaim, ...]
    end_reason: str
    created_at: str


@dataclass(frozen=True)
class ReviewRevision:
    review_id: str
    session_id: str
    session_revision: int
    based_on_summary: str | None
    text: str
    created_at: str


@dataclass(frozen=True)
class UsageRecord:
    call_id: str
    purpose: str
    attempt: int
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    latency_ms: float | None = None
    response_id: str | None = None
    error: str | None = None
    raw_output: str | None = None
    parse_error: str | None = None
    cost: float | None = None
    reasoning_tokens: int | None = None
    output_text_length: int | None = None
    output_text_prefix_category: str | None = None
    output_type_counts: Mapping[str, int] | None = None
    provider_error_type: str | None = None
    provider_status: int | None = None
    provider_code: str | None = None
    provider_param: str | None = None
    provider_request_id: str | None = None
    response_status: str | None = None
    incomplete_reason: str | None = None
    provider_schema_error: str | None = None
    # Per-attempt diagnostics; defaults keep historical records readable.
    validation_errors: tuple[Mapping[str, Any], ...] = ()
    repair_of_attempt: int | None = None
    repair_outcome: str | None = None
    repair_policy_version: str | None = None


@dataclass(frozen=True)
class VisibleContext:
    session_id: str
    initial_metadata: Mapping[str, Any]
    messages: tuple[Message, ...]
    task_policy: Mapping[str, Any]
    knowledge_bundle: Mapping[str, Any]
    time_anchor: str
    # B alone may use its session-bound, previously validated public state.
    # A/A+ model inputs never include this field.
    verified_checkpoint: Mapping[str, Any] | None = None


@dataclass(frozen=True)
class AgentTurnOutput:
    patient_message: str = ""
    question_units: tuple[QuestionUnit, ...] = ()
    education_claims: tuple[Mapping[str, Any], ...] = ()
    handoff_items: tuple[Mapping[str, Any], ...] = ()
    end_request: bool = False
    end_reason: str | None = None
    usage_records: tuple[UsageRecord, ...] = ()
    fact_updates: tuple[FactUpdate, ...] = ()
    summary_claims: tuple[SummaryClaim, ...] = ()
    raw_output: str | None = None
    # Private diagnostic draft; never sent to the participant API.
    pre_control_output: str | None = None
    checks: tuple[Mapping[str, Any], ...] = ()
    # Program-built failure artifact, distinct from successful model summaries.
    failure_handoff: Mapping[str, Any] | None = None


class InterviewAgent(Protocol):
    def respond(self, context: VisibleContext) -> AgentTurnOutput: ...

    def finalize(self, context: VisibleContext, end_reason: str) -> AgentTurnOutput: ...


@dataclass(frozen=True)
class RunConfig:
    model: str
    max_rounds: int = 6
    max_calls: int = 30
    max_output_tokens: int = 2048
    time_anchor: str = "2026-12-08T00:00:00+08:00"
    max_attempts: int = 1
    reasoning_effort: str | None = None
    service_tier: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.model, str) or not self.model.strip() or not isinstance(self.time_anchor, str) or not self.time_anchor.strip():
            raise ValueError("model and time_anchor are required")
        try:
            anchor = datetime.fromisoformat(self.time_anchor.replace("Z", "+00:00"))
        except ValueError as error:
            raise ValueError("time_anchor must be an ISO datetime with timezone") from error
        if anchor.tzinfo is None:
            raise ValueError("time_anchor must include a timezone")
        for name in ("max_rounds", "max_calls", "max_output_tokens", "max_attempts"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if self.reasoning_effort is not None and (
            not isinstance(self.reasoning_effort, str)
            or self.reasoning_effort not in {"none", "low", "medium", "high", "xhigh", "max"}
        ):
            raise ValueError("reasoning_effort must be one of none, low, medium, high, xhigh, max")
        if self.service_tier is not None and (not isinstance(self.service_tier, str) or self.service_tier != "default"):
            raise ValueError("service_tier must be default when explicitly configured")


@dataclass(frozen=True)
class MetricValue:
    numerator: int | None
    denominator: int | None
    status: str  # scored / N/A / pending_review
    value: float | None
    reason: str | None = None


@dataclass(frozen=True)
class Annotation:
    review_id: str
    metric: str
    status: str = "pending_review"
    numerator: int | None = None
    denominator: int | None = None
    notes: str = ""
    # Semantic labels are human supplied; model proposals are never gold.
    units: tuple[Mapping[str, Any], ...] = field(default_factory=tuple)


def to_dict(value: Any) -> Any:
    """JSON-compatible codec for the immutable wire dataclasses."""
    if isinstance(value, Enum):
        return value.value
    if hasattr(value, "__dataclass_fields__"):
        return to_dict(asdict(value))
    if isinstance(value, Mapping):
        return {key: to_dict(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [to_dict(item) for item in value]
    return value
