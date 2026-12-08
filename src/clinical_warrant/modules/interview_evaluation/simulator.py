"""Finite scripted participant simulator; private answers never enter model context."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping


@dataclass
class SimulatedReply:
    text: str


class ScriptedParticipant:
    def __init__(self, profile: Mapping[str, Any], script: Mapping[str, Any], version: str | None = None, opening_turn_id: str = ""):
        self._profile = profile
        self._script = script
        versions = script.get("versions")
        if versions:
            if version not in versions:
                raise ValueError("a valid script version is required")
            self._responses = versions[version]["responses"]
        else:
            self._responses = script.get("responses", [])
        self._seen: set[str] = set()
        self._ledger: list[dict[str, Any]] = []
        self._version = version or "default"
        initial = versions[version].get("opening_reveals", []) if versions else []
        for fact_id in initial:
            self._seen.add(fact_id)
            self._ledger.append({"outcome": "revealed_in_opening", "fact_id": fact_id, "turn_id": opening_turn_id,
                                 "round_index": 0, "version": self._version})

    def ledger_snapshot(self) -> tuple[dict[str, Any], ...]:
        return tuple(deepcopy(self._ledger))

    def reply(self, question_text: str, target: str, event_ref: Mapping[str, Any] | None = None, *,
              assistant_text: str = "", visible_messages: tuple[Any, ...] = (), turn_id: str = "", round_index: int = 0, version: str = "") -> SimulatedReply:
        entries = self._responses
        event_ref = dict(event_ref or {})
        matched = [entry for entry in entries if self._matches(entry, question_text, target, event_ref, assistant_text or "")
                   and set(entry.get("requires_revealed", [])) <= self._seen
                   and self._reference_visible(entry.get("event_ref"), visible_messages)]
        if len(matched) != 1:
            reason = "mapping_mismatch" if any(e.get("target") == target for e in entries) else "mapping_unresolved"
            self._ledger.append({"target": target, "event_ref": deepcopy(event_ref), "outcome": reason, "turn_id": turn_id,
                                 "round_index": round_index, "version": version})
            return SimulatedReply("我不太確定你問的是哪一件事，可以換個方式問嗎？")
        entry = matched[0]
        key = entry.get("id", f"{target}:{entry.get('event_ref')}")
        if entry.get("repeat_policy") == "no_repeat" and key in self._seen:
            self._ledger.append({"target": target, "event_ref": deepcopy(event_ref), "outcome": "repeat_declined", "turn_id": turn_id,
                                 "round_index": round_index, "version": version})
            return SimulatedReply("這個部分我剛才已經回答過了。")
        self._seen.add(key)
        self._seen.update(entry.get("reveals", []))
        reply = str(entry.get("reply", ""))
        self._ledger.append({"target": target, "event_ref": deepcopy(event_ref), "outcome": "revealed", "response_id": key,
                             "fact_ids": entry.get("reveals", [key]), "correction": bool(entry.get("correction_of")),
                             "turn_id": turn_id, "round_index": round_index, "version": version})
        return SimulatedReply(reply)

    @staticmethod
    def _event_matches(expected: Any, actual: Mapping[str, Any]) -> bool:
        if expected is None:
            return not actual
        if not isinstance(expected, Mapping) or not expected:
            return False
        return all(actual.get(key) == value for key, value in expected.items())

    def _matches(self, entry: Mapping[str, Any], text: str, target: str, event_ref: Mapping[str, Any], assistant_text: str) -> bool:
        return (entry.get("target") == target
                and self._event_matches(entry.get("event_ref"), event_ref)
                and text and text.casefold() in assistant_text.casefold()
                and any(phrase.casefold() in text.casefold() for phrase in entry.get("question_patterns", [])))

    @staticmethod
    def _reference_visible(reference: Any, messages: tuple[Any, ...]) -> bool:
        if reference is None:
            return True
        texts = [getattr(message, "text", "") for message in messages]
        if "turn_id" in reference and "quote" in reference:
            return any(getattr(m, "turn_id", None) == reference["turn_id"] and reference["quote"] in getattr(m, "text", "") for m in messages)
        if "ordinal" in reference:
            ordinal = str(reference["ordinal"])
            return any(f"第{ordinal}次" in text or f"第{ordinal}件" in text or f"{ordinal}件" in text for text in texts)
        if "public_label" in reference:
            return any(reference["public_label"] in text for text in texts)
        return False
