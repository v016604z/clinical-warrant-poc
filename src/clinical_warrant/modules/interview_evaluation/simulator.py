"""Finite scripted participant simulator; private answers never enter model context."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping


@dataclass
class SimulatedReply:
    text: str
    ledger: list[dict[str, Any]] = field(default_factory=list)


class ScriptedParticipant:
    def __init__(self, profile: Mapping[str, Any], script: Mapping[str, Any]):
        self._profile = profile
        self._script = script
        self._seen: set[str] = set()
        self._ledger: list[dict[str, Any]] = []

    @property
    def ledger(self) -> tuple[dict[str, Any], ...]:
        return tuple(self._ledger)

    def reply(self, question_text: str, target: str, event_ref: Mapping[str, Any] | None = None) -> SimulatedReply:
        entries = self._script.get("responses", [])
        event_ref = dict(event_ref or {})
        matched = [entry for entry in entries if self._matches(entry, question_text, target, event_ref)]
        if len(matched) != 1:
            reason = "mapping_mismatch" if any(e.get("target") == target for e in entries) else "mapping_unresolved"
            self._ledger.append({"target": target, "event_ref": event_ref, "outcome": reason})
            return SimulatedReply("我不太確定你問的是哪一件事，可以換個方式問嗎？", self._ledger)
        entry = matched[0]
        key = entry.get("id", f"{target}:{entry.get('event_ref')}")
        if entry.get("repeat_policy") == "no_repeat" and key in self._seen:
            self._ledger.append({"target": target, "event_ref": event_ref, "outcome": "repeat_declined"})
            return SimulatedReply("這個部分我剛才已經回答過了。", self._ledger)
        self._seen.add(key)
        reply = str(entry.get("reply", ""))
        self._ledger.append({"target": target, "event_ref": event_ref, "outcome": "revealed", "response_id": key})
        return SimulatedReply(reply, self._ledger)

    @staticmethod
    def _event_matches(expected: Any, actual: Mapping[str, Any]) -> bool:
        if expected is None:
            return not actual
        if not isinstance(expected, Mapping) or not expected:
            return False
        return all(actual.get(key) == value for key, value in expected.items())

    def _matches(self, entry: Mapping[str, Any], text: str, target: str, event_ref: Mapping[str, Any]) -> bool:
        return (entry.get("target") == target
                and self._event_matches(entry.get("event_ref"), event_ref)
                and any(phrase.casefold() in text.casefold() for phrase in entry.get("question_patterns", [])))
