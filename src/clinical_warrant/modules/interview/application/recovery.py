"""Session-bound verified checkpoints and program-built failure handoffs."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
import json

from clinical_warrant.modules.interview.domain.state import InterviewState, PENDING_RECONFIRMATION_REASON
from clinical_warrant.shared.domain.interview_contracts import CHECKPOINT_VERSION, FactStatus, to_dict


HUMAN_CONTINUATION_MESSAGE = "訪談暫時無法自動繼續，請由工作人員接續確認；已保留可追溯紀錄與待處理原句。"


def dialogue_version(messages) -> str:
    content = [(item.turn_id, item.sequence, item.role, item.text) for item in messages]
    return hashlib.sha256(json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def verified_checkpoint(context):
    checkpoint = context.verified_checkpoint
    if checkpoint is None:
        return None
    count = checkpoint.get("message_count")
    prefix = context.messages[:count] if type(count) is int and 0 <= count <= len(context.messages) else ()
    users = [message for message in prefix if message.role == "user"]
    if (checkpoint.get("version") != CHECKPOINT_VERSION or checkpoint.get("session_id") != context.session_id
            or type(count) is not int or not 0 <= count <= len(context.messages)
            or type(checkpoint.get("revision")) is not int or checkpoint["revision"] < 1
            or checkpoint.get("dialogue_version") != dialogue_version(prefix)
            or checkpoint.get("last_user_turn_id") != (users[-1].turn_id if users else None)
            or checkpoint.get("last_user_sequence") != (users[-1].sequence if users else -1)
            or checkpoint.get("checkpoint_id") != _checkpoint_id(checkpoint)):
        raise ValueError("checkpoint does not match its session and verified dialogue prefix")
    return checkpoint


def state_from_context(context) -> InterviewState:
    checkpoint = verified_checkpoint(context)
    state = InterviewState.from_records(context.session_id, checkpoint["facts"]) if checkpoint else InterviewState(context.session_id)
    return state.pending_reconfirmation() if checkpoint and has_unverified_user(context, checkpoint) else state


def has_unverified_user(context, checkpoint) -> bool:
    return any(message.role == "user" and message.sequence > checkpoint["last_user_sequence"]
               for message in context.messages)


def apply_checkpoint_updates(context, base, updates):
    """Only this fully validated batch can reconfirm a program-pending old value."""
    restored = []
    for fact in base.facts:
        if (fact.current.status is FactStatus.UNRESOLVED
                and fact.current.reason == PENDING_RECONFIRMATION_REASON and fact.history
                and fact.history[-1].status is FactStatus.KNOWN):
            fact = replace(fact, current=fact.history[-1], history=fact.history[:-1], revision=max(1, fact.revision - 1))
        restored.append(fact)
    candidate = InterviewState(base.session_id, tuple(restored)).apply(updates)
    checkpoint = verified_checkpoint(context)
    if checkpoint and has_unverified_user(context, checkpoint):
        touched = {(update.field_key, update.event_id) for update in updates}
        candidate = InterviewState(candidate.session_id, tuple(
            fact if (fact.field_key, fact.event_id) in touched else
            InterviewState(candidate.session_id, (fact,)).pending_reconfirmation().facts[0]
            for fact in candidate.facts))
    return candidate


def _checkpoint_id(checkpoint):
    fields = ("version", "session_id", "revision", "dialogue_version", "message_count",
              "last_user_turn_id", "last_user_sequence", "facts")
    identity = {field: checkpoint.get(field) for field in fields}
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def make_checkpoint(context, state, previous=None):
    if state.session_id != context.session_id:
        raise ValueError("checkpoint state must belong to the current session")
    users = [message for message in context.messages if message.role == "user"]
    facts, version = state.to_records(), dialogue_version(context.messages)
    if previous and previous.get("dialogue_version") == version and previous.get("facts") == facts:
        return deepcopy(previous)
    checkpoint = {"version": CHECKPOINT_VERSION, "session_id": context.session_id,
            "revision": previous.get("revision", 0) + 1 if previous else 1,
            "dialogue_version": version, "message_count": len(context.messages),
            "last_user_turn_id": users[-1].turn_id if users else None,
            "last_user_sequence": users[-1].sequence if users else -1, "facts": facts}
    checkpoint["checkpoint_id"] = _checkpoint_id(checkpoint)
    return checkpoint


def build_failure_handoff(context, end_reason, output):
    try:
        checkpoint = verified_checkpoint(context)
    except ValueError:
        checkpoint = None  # Never expose another session's or a stale-prefix checkpoint.
    last_sequence = checkpoint["last_user_sequence"] if checkpoint else -1
    pending = [message for message in context.messages if message.role == "user" and message.sequence > last_sequence]
    stale = bool(pending)
    facts = deepcopy(checkpoint["facts"]) if checkpoint else []
    known = [fact for fact in facts if fact["status"] == FactStatus.KNOWN.value]
    unknown = [fact for fact in facts if fact["status"] != FactStatus.KNOWN.value]
    record = output.usage_records[-1] if output.usage_records else None
    failure = {"reason": output.end_reason or "technical_failure", "stage": record.purpose if record else None,
               "attempt": record.attempt if record else None,
               "call_ids": [item.call_id for item in output.usage_records],
               "validation_codes": [item.get("code") for usage in output.usage_records for item in usage.validation_errors]}
    identity = [context.session_id, dialogue_version(context.messages), checkpoint.get("checkpoint_id") if checkpoint else None,
                end_reason, failure["reason"], failure["stage"]]
    handoff_id = hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode("utf-8")).hexdigest()
    return {"handoff_id": handoff_id, "kind": "partial_handoff", "status": "requires_human",
            "session_id": context.session_id, "message": HUMAN_CONTINUATION_MESSAGE,
            "checkpoint_id": checkpoint.get("checkpoint_id") if checkpoint else None,
            "checkpoint_revision": checkpoint.get("revision") if checkpoint else None,
            "confirmed_facts": [] if stale else known, "uncertain_facts": unknown,
            "pending_reconfirmation": known if stale else [],
            "unprocessed_utterances": [to_dict(message) for message in pending],
            "dialogue": [to_dict(message) for message in context.messages],
            "end_reason": end_reason, "original_failure": failure, "needs_human": True,
            "recovery_method": "verified_checkpoint" if checkpoint else "raw_dialogue_only"}
