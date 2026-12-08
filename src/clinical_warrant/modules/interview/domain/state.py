"""Evidence-preserving interview facts. Facts are scoped to a session and event."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from clinical_warrant.shared.domain.interview_contracts import FactStatus, FactUpdate, SourceRef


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


@dataclass(frozen=True)
class InterviewState:
    session_id: str
    facts: tuple[Fact, ...] = ()

    def apply(self, updates: tuple[FactUpdate, ...] | list[FactUpdate]) -> "InterviewState":
        facts = list(self.facts)
        for update in updates:
            if not update.field_key:
                raise ValueError("field_key is required")
            if update.status in {FactStatus.UNKNOWN, FactStatus.DECLINED, FactStatus.NOT_APPLICABLE} and not update.source_refs:
                raise ValueError(f"{update.status.value} requires explicit evidence")
            if update.status is FactStatus.KNOWN and update.value is None:
                raise ValueError("known facts require a value")
            candidate = FactRevision(update.status, update.value, tuple(update.source_refs), update.time_text,
                                     update.time_precision, update.reason)
            index = next((i for i, fact in enumerate(facts)
                          if fact.field_key == update.field_key and fact.event_id == update.event_id), None)
            if index is None:
                facts.append(Fact(update.field_key, update.event_id, candidate))
                continue
            old = facts[index]
            if old.current == candidate:
                continue
            if update.correction:
                facts[index] = Fact(old.field_key, old.event_id, candidate, (*old.history, old.current))
            else:
                conflict = FactRevision(FactStatus.UNRESOLVED, {"previous": old.current.value, "candidate": update.value},
                                        (*old.current.sources, *candidate.sources), update.time_text,
                                        update.time_precision, "conflicting statements require clarification")
                facts[index] = Fact(old.field_key, old.event_id, conflict, (*old.history, old.current, candidate))
        return InterviewState(self.session_id, tuple(facts))
