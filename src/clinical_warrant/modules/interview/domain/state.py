"""Evidence-preserving interview facts. Facts are scoped to a session and event."""
from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from clinical_warrant.shared.domain.interview_contracts import FactStatus, FactUpdate, SourceRef


@dataclass(frozen=True)
class Inquiry:
    turn_id: str
    text: str


@dataclass(frozen=True)
class FactRevision:
    status: FactStatus
    value: Any
    sources: tuple[SourceRef, ...]
    time_text: str | None = None
    time_precision: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class Fact:
    field_key: str
    event_id: str | None
    current: FactRevision
    history: tuple[FactRevision, ...] = ()
    fact_id: str = ""
    revision: int = 1
    inquiries: tuple[Inquiry, ...] = ()


@dataclass(frozen=True)
class InterviewState:
    session_id: str
    facts: tuple[Fact, ...] = ()

    def record_inquiries(self, field_key: str, event_id: str | None, turn_id: str, questions: tuple[str, ...] | list[str]) -> "InterviewState":
        from dataclasses import replace
        facts = list(self.facts)
        additions = tuple(Inquiry(turn_id, text) for text in questions if text.strip())
        for index, fact in enumerate(facts):
            if fact.field_key == field_key and fact.event_id == event_id:
                facts[index] = replace(fact, inquiries=(*fact.inquiries, *additions))
                break
        else:
            if additions:
                import uuid
                facts.append(Fact(field_key, event_id,
                    FactRevision(FactStatus.NOT_OBTAINED, None, ()), (), str(uuid.uuid4()), 1, additions))
        return InterviewState(self.session_id, tuple(facts))

    def apply(self, updates: tuple[FactUpdate, ...] | list[FactUpdate]) -> "InterviewState":
        facts = list(self.facts)
        for update in updates:
            if not update.field_key:
                raise ValueError("field_key is required")
            if update.status in {FactStatus.UNKNOWN, FactStatus.DECLINED, FactStatus.NOT_APPLICABLE,
                                 FactStatus.UNRESOLVED} and not update.source_refs:
                raise ValueError(f"{update.status.value} requires explicit evidence")
            if update.status is FactStatus.KNOWN and (update.value is None or not update.source_refs):
                raise ValueError("known facts require a value and explicit evidence")
            if update.status is not FactStatus.KNOWN and update.value is not None:
                raise ValueError("non-known facts must not contain a value")
            if (update.value is not None and not isinstance(update.value, (str, int, float, bool))
                    or isinstance(update.value, float) and not math.isfinite(update.value)):
                raise ValueError("fact values must be finite JSON scalars")
            candidate = FactRevision(update.status, update.value, tuple(update.source_refs), update.time_text,
                                     update.time_precision, update.reason)
            index = next((i for i, fact in enumerate(facts)
                          if fact.field_key == update.field_key and fact.event_id == update.event_id), None)
            if index is None:
                import uuid
                facts.append(Fact(update.field_key, update.event_id, candidate, (), str(uuid.uuid4()), 1, ()))
                continue
            old = facts[index]
            if update.status is FactStatus.NOT_OBTAINED and not update.correction:
                continue
            if old.current.status is FactStatus.UNRESOLVED and not update.correction:
                facts[index] = Fact(old.field_key, old.event_id, old.current, old.history, old.fact_id,
                                    old.revision, old.inquiries)
                continue
            if old.current.status is FactStatus.NOT_OBTAINED and update.status is not FactStatus.NOT_OBTAINED:
                revision = FactRevision(update.status, update.value, tuple(dict.fromkeys((*old.current.sources, *candidate.sources))),
                                        update.time_text, update.time_precision, update.reason)
                facts[index] = Fact(old.field_key, old.event_id, revision, (*old.history, old.current), old.fact_id,
                                    old.revision + 1, old.inquiries)
                continue
            if old.current.status == candidate.status and old.current.value == candidate.value:
                revision = FactRevision(old.current.status, old.current.value,
                                        tuple(dict.fromkeys((*old.current.sources, *candidate.sources))),
                                        update.time_text or old.current.time_text,
                                        update.time_precision or old.current.time_precision, update.reason or old.current.reason)
                facts[index] = Fact(old.field_key, old.event_id, revision, old.history, old.fact_id,
                                    old.revision + (revision != old.current), old.inquiries)
                continue
            if update.correction:
                facts[index] = Fact(old.field_key, old.event_id, candidate, (*old.history, old.current), old.fact_id,
                                    old.revision + 1, old.inquiries)
            else:
                if old.current.status is FactStatus.KNOWN and update.status is not FactStatus.KNOWN and not update.correction:
                    unresolved = FactRevision(FactStatus.UNRESOLVED, {"previous": old.current.value, "candidate_status": update.status.value},
                                              (*old.current.sources, *candidate.sources), update.time_text, update.time_precision,
                                              "status conflicts with previously known information")
                    facts[index] = Fact(old.field_key, old.event_id, unresolved, (*old.history, old.current, candidate),
                                        old.fact_id, old.revision + 1, old.inquiries)
                    continue
                if old.current.status is not FactStatus.KNOWN or update.status is not FactStatus.KNOWN or old.current.value == update.value:
                    facts[index] = Fact(old.field_key, old.event_id, candidate, (*old.history, old.current), old.fact_id,
                                        old.revision + 1, old.inquiries)
                    continue
                conflict = FactRevision(FactStatus.UNRESOLVED, {"previous": old.current.value, "candidate": update.value},
                                        (*old.current.sources, *candidate.sources), update.time_text,
                                        update.time_precision, "conflicting statements require clarification")
                facts[index] = Fact(old.field_key, old.event_id, conflict, (*old.history, old.current, candidate), old.fact_id,
                                    old.revision + 1, old.inquiries)
        return InterviewState(self.session_id, tuple(facts))
