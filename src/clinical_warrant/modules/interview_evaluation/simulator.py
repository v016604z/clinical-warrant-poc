"""Finite scripted participant simulator; private answers never enter model context."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping

from .intent_mapping import match_intents, normalize_question, resolve_intent


@dataclass
class SimulatedReply:
    text: str
    needs_manual_review: bool = False
    source_event_id: str | None = None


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
        self._fact_status: dict[str, str] = {}
        self._fact_sources: dict[str, dict[str, Any]] = {}
        self._source_event_ids: dict[str, str] = {}
        self._superseded: set[str] = set()
        self._fired_events: set[str] = set()
        facts = script.get("facts", {})
        self._source_origin_status = {fact_id: fact.get("source_status") for fact_id, fact in facts.items()
                                      if fact.get("source_status") is not None}
        event_ids = {fact.get("event_id") for fact in facts.values()
                     if isinstance(fact, Mapping) and isinstance(fact.get("event_id"), str)}
        event_ids.update(entry.get("source_event_id") for version_data in (versions or {}).values()
                         for entry in version_data.get("responses", [])
                         if isinstance(entry.get("source_event_id"), str))
        labels_by_version = [{entry["event_ref"]["public_label"] for entry in version_data.get("responses", [])
                              if isinstance(entry.get("event_ref"), Mapping)
                              and isinstance(entry["event_ref"].get("public_label"), str)}
                             for version_data in (versions or {}).values()]
        self._requires_event_ref = (len(event_ids) > 1 or
                                    (not event_ids and any(len(labels) > 1 for labels in labels_by_version)))
        for fact_id in facts:
            self._fact_status[fact_id] = "not_obtained"
        self._version = version or "default"
        initial = versions[version].get("opening_reveals", []) if versions else []
        for fact_id in initial:
            self._seen.add(fact_id)
            self._fact_status[fact_id] = facts.get(fact_id, {}).get("status", "known")
            opening = versions[version].get("opening", "")
            self._fact_sources[fact_id] = {"text": opening, "turn_id": opening_turn_id,
                                           "source_event_id": facts.get(fact_id, {}).get("event_id")}
            self._ledger.append({"outcome": "revealed_in_opening", "fact_id": fact_id, "turn_id": opening_turn_id,
                                 "round_index": 0, "version": self._version,
                                 "source_status": facts.get(fact_id, {}).get("status", "known"),
                                 "source_origin_status": facts.get(fact_id, {}).get("source_status")})
        self._spontaneous_events = versions[version].get("spontaneous_events", []) if versions else []

    def ledger_snapshot(self) -> tuple[dict[str, Any], ...]:
        return tuple(deepcopy(self._ledger))

    def state_snapshot(self) -> dict[str, Any]:
        """Return private simulator state for the run artifact, never for agent context."""
        return deepcopy({"version": self._version,
                         "fact_status": self._fact_status,
                         "source_origin_status": self._source_origin_status,
                         "fact_sources": {fact_id: {key: source.get(key) for key in ("turn_id", "source_event_id")}
                                          for fact_id, source in self._fact_sources.items()},
                         "ledger": self._ledger,
                         "fired_events": sorted(self._fired_events)})

    def reply(self, question_text: str, target: str, event_ref: Mapping[str, Any] | None = None, *,
              assistant_text: str = "", visible_messages: tuple[Any, ...] = (), turn_id: str = "", round_index: int = 0,
              version: str = "", response_turn_id: str | None = None) -> SimulatedReply:
        entries = self._responses
        event_ref = dict(event_ref or {})
        normalized_intents = match_intents(question_text)
        ambiguous_intents = len(normalized_intents) > 1
        matched = [entry for entry in entries if self._matches(entry, question_text, target, assistant_text or "")
                   and set(entry.get("requires_revealed", [])) <= self._seen
                   and not any(fact_id in self._superseded for fact_id in entry.get("reveals", []))
                   and not (self._requires_event_ref and entry.get("source_event_id") and not event_ref
                            and entry.get("intent_id") != "screening_motivation")
                   and self._reference_matches(entry.get("event_ref"), event_ref, visible_messages, entries,
                                               entry.get("source_event_id"),
                                               allow_unanchored=(entry.get("intent_id") == "screening_motivation"
                                                                  and bool(entry.get("source_event_id"))))]
        matched = [entry for entry in matched if self._intent_matches_entry(question_text, target, entry)]
        if ambiguous_intents:
            matched = []
        if len(matched) != 1:
            reason = "needs_manual_review" if ambiguous_intents else ("mapping_mismatch" if any(e.get("target") == target for e in entries) else "mapping_unresolved")
            self._ledger.append({"target": target, "event_ref": deepcopy(event_ref), "outcome": reason, "turn_id": turn_id,
                                 "round_index": round_index, "version": version, "needs_manual_review": True})
            return SimulatedReply("我不太確定你問的是哪一件事，可以換個方式問嗎？", needs_manual_review=True)
        entry = matched[0]
        key = entry.get("id", f"{target}:{entry.get('event_ref')}")
        if entry.get("repeat_policy") == "no_repeat" and key in self._seen:
            self._ledger.append({"target": target, "event_ref": deepcopy(event_ref), "outcome": "repeat_declined", "turn_id": turn_id,
                                 "round_index": round_index, "version": version})
            return SimulatedReply("這個部分我剛才已經回答過了。")
        self._seen.add(key)
        self._seen.update(entry.get("reveals", []))
        reply = str(entry.get("reply", ""))
        source_event_id = entry.get("source_event_id")
        source_turn_id = response_turn_id or turn_id
        for fact_id in entry.get("reveals", []):
            fact = self._script.get("facts", {}).get(fact_id, {})
            status = fact.get("status", entry.get("source_fact_status", "known"))
            self._fact_status[fact_id] = status
            self._fact_sources[fact_id] = {"text": reply, "turn_id": source_turn_id,
                                           "source_event_id": source_event_id or fact.get("event_id")}
            if source_event_id:
                self._source_event_ids[fact_id] = source_event_id
        for fact_id in entry.get("supersedes", []):
            self._superseded.add(fact_id)
            self._fact_status[fact_id] = "superseded"
            self._source_event_ids[fact_id] = source_event_id or ""
        self._ledger.append({"target": target, "event_ref": deepcopy(event_ref), "outcome": "revealed", "response_id": key,
                             "fact_ids": entry.get("reveals", [key]), "correction": bool(entry.get("correction_of")),
                             "turn_id": source_turn_id, "question_turn_id": turn_id, "round_index": round_index, "version": version,
                             "source_event_id": source_event_id,
                             "source_fact_status": {fact_id: self._fact_status.get(fact_id) for fact_id in entry.get("reveals", [])},
                             "source_origin_status": {fact_id: self._script.get("facts", {}).get(fact_id, {}).get("source_status")
                                                      for fact_id in entry.get("reveals", [])
                                                      if self._script.get("facts", {}).get(fact_id, {}).get("source_status") is not None},
                             "unmapped_source_fact_status": entry.get("source_fact_status") if not entry.get("reveals") else None,
                             "supersedes": list(entry.get("supersedes", []))})
        return SimulatedReply(reply, source_event_id=source_event_id)

    def _intent_matches_entry(self, question_text: str, target: str, entry: Mapping[str, Any]) -> bool:
        intent_id = entry.get("intent_id")
        if not isinstance(intent_id, str):
            return True
        if target != entry.get("target", intent_id):
            return False
        match = resolve_intent(question_text)
        if match is None or match.target != target:
            return False
        if intent_id == "event_date_initial":
            return match.intent_id in {intent_id, "event_date"} and "d5_wrong" not in self._superseded
        if intent_id == "event_date_after_correction":
            return match.intent_id in {intent_id, "event_date"} and "d5_correct" in self._seen
        return match.intent_id == intent_id

    def reply_many(self, questions: tuple[Any, ...] | list[Any], *, assistant_text: str = "",
                   visible_messages: tuple[Any, ...] = (), turn_id: str = "", round_index: int = 0,
                   version: str = "", response_turn_ids: tuple[str, ...] | list[str] | None = None) -> list[SimulatedReply]:
        """Reply to separate units; a unit that mixes intents is held for review."""
        results = []
        before = (set(self._seen), deepcopy(self._ledger), deepcopy(self._fact_status), deepcopy(self._fact_sources),
                  deepcopy(self._source_event_ids), set(self._superseded))
        for index, question in enumerate(questions):
            text = getattr(question, "text", "") if not isinstance(question, Mapping) else question.get("text", "")
            target = getattr(question, "target", "") if not isinstance(question, Mapping) else question.get("target", "")
            event_ref = getattr(question, "event_ref", None) if not isinstance(question, Mapping) else question.get("event_ref")
            results.append(self.reply(text, target, event_ref, assistant_text=assistant_text,
                                      visible_messages=visible_messages, turn_id=turn_id,
                                      round_index=round_index, version=version,
                                      response_turn_id=(response_turn_ids[index] if response_turn_ids and index < len(response_turn_ids) else None)))
        if any(result.needs_manual_review for result in results):
            targets = [getattr(question, "target", "") if not isinstance(question, Mapping) else question.get("target", "")
                       for question in questions]
            self._seen, self._ledger, self._fact_status, self._fact_sources, self._source_event_ids, self._superseded = before
            self._ledger.append({"outcome": "needs_manual_review", "reason": "compound_question_unresolved",
                                 "targets": targets, "turn_id": turn_id, "round_index": round_index,
                                 "version": version, "needs_manual_review": True})
            return [SimulatedReply("我不太確定你問的是哪一件事，可以換個方式問嗎？", needs_manual_review=True)
                    for _ in questions]
        return results

    def on_assistant_turn(self, assistant_text: str, *, visible_messages: tuple[Any, ...], turn_id: str,
                          round_index: int, response_turn_id: str | None = None) -> SimulatedReply | None:
        """Emit only a scripted event whose fixed trigger is now observable."""
        if not self._spontaneous_events:
            return None
        if round_index < 1:
            return None
        assistant_messages = [m for m in visible_messages if getattr(m, "role", None) == "assistant"
                              and getattr(m, "round_index", 0) > 0]
        if not assistant_messages or getattr(assistant_messages[-1], "turn_id", None) != turn_id:
            return None
        user_messages = [m for m in visible_messages if getattr(m, "role", None) == "user"]
        for event in self._spontaneous_events:
            event_id, trigger = event.get("event_id"), event.get("trigger")
            if not isinstance(event_id, str) or event_id in self._fired_events:
                continue
            if trigger in {"first_assistant_response_after_initial_utterance",
                           "first_assistant_response_after_initial_wrong_date_visible"}:
                eligible = len(assistant_messages) == 1
                if trigger == "first_assistant_response_after_initial_wrong_date_visible":
                    eligible = eligible and self._fact_visible("d5_wrong", user_messages)
            elif trigger == "first_assistant_response_after_event_date_initial_answer":
                eligible = (len(assistant_messages) > 1 and self._fact_visible("d5_wrong", user_messages)
                            and self._fact_sources.get("d5_wrong", {}).get("turn_id") is not None)
            else:
                eligible = False
            if not eligible:
                continue
            revealed = event.get("reveal_fact_ids", [])
            if not isinstance(revealed, list) or not all(isinstance(fact_id, str) for fact_id in revealed):
                self._ledger.append({"outcome": "needs_manual_review", "reason": "invalid_spontaneous_event",
                                     "source_event_id": event_id, "turn_id": turn_id, "round_index": round_index,
                                     "version": self._version})
                return SimulatedReply("", needs_manual_review=True, source_event_id=event_id)
            self._fired_events.add(event_id)
            for fact_id in event.get("supersedes", []):
                self._superseded.add(fact_id)
                self._fact_status[fact_id] = "superseded"
                self._source_event_ids[fact_id] = event_id
            for fact_id in revealed:
                fact = self._script.get("facts", {}).get(fact_id, {})
                self._seen.add(fact_id)
                self._fact_status[fact_id] = fact.get("status", "known")
                self._fact_sources[fact_id] = {"text": event.get("patient_message", ""), "turn_id": turn_id,
                                               "source_event_id": event_id}
                self._source_event_ids[fact_id] = event_id
            self._ledger.append({"outcome": "spontaneous_reveal", "source_event_id": event_id,
                                 "trigger": trigger, "fact_ids": list(revealed),
                                 "source_fact_status": {fact_id: self._fact_status.get(fact_id) for fact_id in revealed},
                                 "source_origin_status": {fact_id: self._script.get("facts", {}).get(fact_id, {}).get("source_status")
                                                          for fact_id in revealed
                                                          if self._script.get("facts", {}).get(fact_id, {}).get("source_status") is not None},
                                 "supersedes": list(event.get("supersedes", [])), "turn_id": response_turn_id or turn_id,
                                 "question_turn_id": turn_id,
                                 "round_index": round_index, "version": self._version})
            for fact_id in revealed:
                if fact_id in self._fact_sources:
                    self._fact_sources[fact_id]["turn_id"] = response_turn_id or turn_id
            return SimulatedReply(str(event.get("patient_message", "")), source_event_id=event_id)
        return None

    def _fact_visible(self, fact_id: str, user_messages: list[Any]) -> bool:
        source = self._fact_sources.get(fact_id, {}).get("text")
        return bool(source) and any(source in getattr(message, "text", "") for message in user_messages)

    @staticmethod
    def _event_matches(expected: Any, actual: Mapping[str, Any]) -> bool:
        if expected is None:
            return not actual
        if not isinstance(expected, Mapping) or not expected:
            return False
        return all(actual.get(key) == value for key, value in expected.items())

    def _reference_matches(self, expected: Any, actual: Mapping[str, Any], messages: tuple[Any, ...],
                           entries: list[Mapping[str, Any]], source_event_id: str | None = None,
                           allow_unanchored: bool = False) -> bool:
        if "public_label" in actual and (not isinstance(actual["public_label"], str)
                                          or not actual["public_label"].strip()):
            return False
        if expected is None:
            return not actual
        if not isinstance(expected, Mapping) or not expected:
            return False
        if not actual:
            return (allow_unanchored or not self._requires_event_ref) and "public_label" in expected
        visible = [message for message in messages if getattr(message, "role", "user") == "user"]
        actual_label = actual.get("public_label")
        if "turn_id" in actual and "quote" in actual:
            if not isinstance(actual.get("turn_id"), str) or not actual["turn_id"] or not isinstance(actual.get("quote"), str) or not actual["quote"].strip():
                return False
            matched_messages = [message for message in visible
                                if getattr(message, "turn_id", None) == actual["turn_id"]
                                and actual["quote"] in getattr(message, "text", "")]
            if len(matched_messages) != 1:
                return False
            text = getattr(matched_messages[0], "text", "")
            if "turn_id" in expected and "quote" in expected:
                return (expected["turn_id"] == actual["turn_id"]
                        and expected["quote"] == actual["quote"] and expected["quote"] in text)
            if "public_label" in expected:
                label = expected["public_label"]
                if not isinstance(label, str) or not label.strip():
                    return False
                labels = {entry.get("event_ref", {}).get("public_label") for entry in entries
                          if isinstance(entry.get("event_ref"), Mapping)
                          and isinstance(entry["event_ref"].get("public_label"), str)
                          and entry["event_ref"]["public_label"].strip()}
                quote_labels = {label_value for label_value in labels
                                if label_value in text and actual["quote"] in label_value}
                return label in text and actual["quote"] in text and quote_labels == {label}
            return False
        if "public_label" in actual and "public_label" in expected:
            actual_label, expected_label = actual["public_label"], expected["public_label"]
            if (not isinstance(actual_label, str) or not actual_label.strip()
                    or not isinstance(expected_label, str) or not expected_label.strip()):
                return False
            labels = {entry.get("event_ref", {}).get("public_label") for entry in entries
                      if isinstance(entry.get("event_ref"), Mapping)
                      and isinstance(entry["event_ref"].get("public_label"), str)
                      and entry["event_ref"]["public_label"].strip()}
            if actual_label != expected_label:
                return False
            for message in visible:
                text = getattr(message, "text", "")
                if actual_label not in text:
                    continue
                if expected_label in labels and expected_label in text:
                    return True
            return False
        if "turn_id" in expected and "quote" in expected and "public_label" in actual:
            label = actual["public_label"]
            quote = expected["quote"]
            labels = {entry.get("event_ref", {}).get("public_label") for entry in entries
                      if isinstance(entry.get("event_ref"), Mapping)
                      and isinstance(entry["event_ref"].get("public_label"), str)
                      and entry["event_ref"]["public_label"].strip()}
            if (not isinstance(quote, str) or not quote.strip() or label not in labels
                    or label not in quote):
                return False
            quote_labels = {candidate for candidate in labels if candidate in quote}
            return (quote_labels == {label}
                    and any(getattr(message, "turn_id", None) == expected["turn_id"]
                            and quote in getattr(message, "text", "")
                            and label in getattr(message, "text", "") for message in visible))
        return ScriptedParticipant._event_matches(expected, actual)

    def _matches(self, entry: Mapping[str, Any], text: str, target: str, assistant_text: str) -> bool:
        intent_id = entry.get("intent_id")
        phrase_matches = (self._intent_matches_entry(text, target, entry) if isinstance(intent_id, str) else
                          any(phrase.casefold() in text.casefold() for phrase in entry.get("question_patterns", [])))
        return (entry.get("target") == target
                and text and normalize_question(text) in normalize_question(assistant_text)
                and phrase_matches)

    @staticmethod
    def _reference_visible(reference: Any, messages: tuple[Any, ...]) -> bool:
        if reference is None:
            return True
        visible = [message for message in messages if getattr(message, "role", "user") == "user"]
        texts = [getattr(message, "text", "") for message in visible]
        if "turn_id" in reference and "quote" in reference:
            return any(getattr(m, "turn_id", None) == reference["turn_id"] and reference["quote"] in getattr(m, "text", "") for m in visible)
        if "ordinal" in reference:
            ordinal = str(reference["ordinal"])
            return any(f"第{ordinal}次" in text or f"第{ordinal}件" in text or f"{ordinal}件" in text for text in texts)
        if "public_label" in reference:
            return any(reference["public_label"] in text for text in texts)
        return False
