"""Application composition for a single persisted interview session."""
from __future__ import annotations

import uuid
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any

from clinical_warrant.modules.interview.domain.event_refs import event_id_for_ref
from clinical_warrant.modules.interview.domain.state import InterviewState
from clinical_warrant.modules.interview.application.recovery import apply_checkpoint_updates, make_checkpoint, verified_checkpoint
from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput, FactStatus, Group, Message, RunConfig, SourceRef, SummarySnapshot, VisibleContext, to_dict


class InterviewService:
    def __init__(self, repository: Any, *, mode: str, config: RunConfig,
                 task_policy: dict[str, Any] | None = None, knowledge_bundle: dict[str, Any] | None = None,
                 agent_factory):
        self.repository = repository
        self.mode, self.config = mode, config
        self.task_policy, self.knowledge_bundle = task_policy or {}, knowledge_bundle or {}
        self.agent_factory = agent_factory
        self.lifecycles: dict[str, Any] = {}
        self.stop_checker = lambda _sid: False

    def context(self, session: dict[str, Any]) -> VisibleContext:
        messages = tuple(Message(**message) for message in session["messages"])
        checkpoint = deepcopy(session.get("verified_checkpoint"))
        if checkpoint and session.get("pending_verification"):
            checkpoint["pending_reconfirmation"] = True
        return VisibleContext(session["session_id"], {"anonymous_id": session["anonymous_id"],
            "self_gender": session["self_gender"], "version": "initial.v1"}, messages,
            self.task_policy, self.knowledge_bundle, self.config.time_anchor, checkpoint)

    @staticmethod
    def now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def run_turn(self, session: dict[str, Any], lifecycle, *, force_end_reason=None):
        if callable(getattr(lifecycle.agent, "bind_runtime", None)):
            lifecycle.agent.bind_runtime(lifecycle.reserve_attempt, lifecycle.record_usage)
        checkpoint_committed = False
        def commit_checkpoint(context, updates):
            nonlocal checkpoint_committed
            committed_state = []
            def transform(current):
                current_users = [item["turn_id"] for item in current.get("messages", []) if item["role"] == "user"]
                visible_users = [item.turn_id for item in context.messages if item.role == "user"]
                if context.session_id != session["session_id"] or current_users != visible_users:
                    raise ValueError("stale checkpoint operation cannot overwrite the current session")
                previous = verified_checkpoint(replace(context, verified_checkpoint=current.get("verified_checkpoint")))
                if previous is None and current.get("facts"):
                    current.setdefault("legacy_unverified_facts", deepcopy(current["facts"]))
                base = self.restore_state(current) if previous is not None else InterviewState(context.session_id)
                state = apply_checkpoint_updates(context, base, updates)
                current["verified_checkpoint"] = make_checkpoint(context, state, current.get("verified_checkpoint"))
                current["facts"], current["pending_verification"] = state.to_records(), []
                current["engine_calls"] = max(current.get("engine_calls", 0), lifecycle.calls_used)
                current["engine_rounds"] = lifecycle.rounds_used
                committed_state.append(state)
                return current
            updated = self.repository.update_session(session["session_id"], session["revision"], transform)
            session.clear()
            session.update(updated)
            checkpoint_committed = True
            if session.get("stop_requested") or self.stop_checker(session["session_id"]):
                raise RuntimeError("participant stop takes priority after checkpoint commit")
            return committed_state[0]
        if callable(getattr(lifecycle, "bind_checkpoint", None)):
            lifecycle.bind_checkpoint(commit_checkpoint)
        initial_forced = force_end_reason() if callable(force_end_reason) else force_end_reason
        if initial_forced:
            session["stop_requested"] = True
            self.mark_unverified_dialogue(session)
            result = lifecycle.finalize(self.context(session), initial_forced)
            self.save_final_summary(session, result, initial_forced)
            return result
        output = lifecycle.step(self.context(session))
        if output.checks:
            session.setdefault("diagnostics", []).append({"round_index": lifecycle.rounds_used,
                "calls_used": lifecycle.calls_used, "checks": to_dict(output.checks)})
        forced_reason = (force_end_reason() if callable(force_end_reason) else force_end_reason) or (
            "participant_stop" if session.get("stop_requested") else None)
        if forced_reason:
            session["stop_requested"] = True
            if output.end_reason in {"technical_failure", "budget_exhausted"}:
                self.mark_unverified_dialogue(session)
            self.save_final_summary(session, lifecycle.finalize(self.context(session), forced_reason), forced_reason)
            return output
        if output.end_reason == "technical_failure":
            self.mark_unverified_dialogue(session)
            self.save_final_summary(session, lifecycle.finalize(self.context(session), "technical_failure"), "technical_failure")
            session["status"] = "active"  # Existing explicit request-retry path; no automatic continuation.
            return output
        if output.end_reason == "budget_exhausted":
            self.mark_unverified_dialogue(session)
            self.save_final_summary(session, lifecycle.finalize(self.context(session), "budget_exhausted"),
                                    "budget_exhausted")
            return output
        state = self.restore_state(session) if checkpoint_committed else self.restore_state(session).apply(output.fact_updates)
        if output.patient_message:
            turn_id = str(uuid.uuid4())
            session["messages"].append({"turn_id": turn_id, "session_id": session["session_id"],
                "sequence": len(session["messages"])+1, "role": "assistant", "text": output.patient_message,
                "round_index": sum(m["role"] == "user" for m in session["messages"]),
                "created_at": self.now(), "status": "completed"})
            for question in output.question_units:
                event_id = event_id_for_ref(question.event_ref)
                state = state.record_inquiries(question.target, event_id, turn_id, [question.text])
        session["facts"] = self.serialize_state(state)
        if checkpoint_committed:
            # Keep program-generated assistant turns and recorded inquiries in
            # the verified checkpoint. The user prefix is unchanged, so this
            # refresh cannot promote an unprocessed user utterance.
            checkpoint_context = self.context(session)
            previous = verified_checkpoint(checkpoint_context)
            session["verified_checkpoint"] = make_checkpoint(checkpoint_context, state, previous)
        if session.get("failure_handoff"):
            session["failure_handoff"] = None
            session["summary_status"], session["summary_error"] = "not_started", None
            session["end_reason"] = None
        end_reason = lifecycle.should_finalize(output)
        if end_reason:
            if end_reason == "participant_stop":
                session["stop_requested"] = True
            self.save_final_summary(session, lifecycle.finalize(self.context(session), end_reason), end_reason)
        return output

    def finish(self, session: dict[str, Any], lifecycle, end_reason: str):
        if session.get("status") == "finished" and (session.get("summary") or session.get("failure_handoff")):
            return session.get("summary")
        self.mark_unverified_dialogue(session)
        if session.get("failure_handoff") and session.get("summary_status") == "failed":
            # An explicit finish after a failed turn is a metadata transition,
            # not permission to spend another model call on an already handed-off session.
            handoff = deepcopy(session["failure_handoff"])
            handoff["end_reason"] = end_reason
            failure_reason = handoff.get("original_failure", {}).get("reason", "technical_failure")
            output = AgentTurnOutput(end_reason=failure_reason, failure_handoff=handoff)
            return self.save_final_summary(session, output, end_reason)
        return self.save_final_summary(session, lifecycle.finalize(self.context(session), end_reason), end_reason)

    def mark_unverified_dialogue(self, session):
        context = self.context(session)
        try:
            checkpoint = verified_checkpoint(context)
        except ValueError:
            checkpoint = None
        through = checkpoint["last_user_sequence"] if checkpoint else -1
        pending = [to_dict(message) for message in context.messages if message.role == "user" and message.sequence > through]
        session["pending_verification"] = pending
        if pending:
            session["facts"] = self.restore_state(session).pending_reconfirmation().to_records()

    def save_final_summary(self, session: dict[str, Any], output, end_reason: str):
        failed = (output.end_reason in {"budget_exhausted", "technical_failure"}
                  or bool(output.failure_handoff))
        summary_id = str(uuid.uuid4())
        session["summary"] = None if failed else to_dict(SummarySnapshot(summary_id, session["revision"] + 1,
            output.summary_claims, end_reason, self.now()))
        session["summary_status"] = "failed" if failed else "succeeded"
        session["summary_error"] = output.end_reason if failed else None
        session["failure_handoff"] = deepcopy(output.failure_handoff) if failed else None
        session["status"] = "finished"
        session["end_reason"] = end_reason
        return session["summary"]

    def lifecycle(self, session: dict[str, Any]):
        sid = session["session_id"]
        existing = self.lifecycles.get(sid)
        if existing is None or getattr(existing, "_finalized", False):
            pending = {}
            def reserve_attempt(purpose, attempt):
                current = self.repository.get_session(sid)
                if self.stop_checker(sid) or current and current.get("stop_requested"):
                    return False
                if self.mode != "live":
                    return True
                row_id = self.repository.reserve_attempt(sid, purpose, attempt, self.config.model)
                if row_id is None:
                    return False
                pending[(purpose, attempt)] = row_id
                return True
            def record_usage(record):
                row_id = pending.pop((record.purpose, record.attempt), None)
                if row_id is not None:
                    self.repository.complete_attempt(row_id, to_dict(record))
                else:
                    self.repository.save_usage(sid, [to_dict(record)])
            if getattr(self.agent_factory, "__name__", None) == "build_interview_lifecycle":
                lifecycle = self.agent_factory(Group.B, mode=self.mode, config=self.config,
                    knowledge_bundle=self.knowledge_bundle, cost_guard=reserve_attempt,
                    cost_recorder=record_usage)
            else:
                lifecycle = self.agent_factory(Group.B, mode=self.mode, config=self.config,
                    knowledge_bundle=self.knowledge_bundle)
                lifecycle.cost_guard = reserve_attempt
                lifecycle.cost_recorder = record_usage
                if callable(getattr(lifecycle.agent, "bind_runtime", None)):
                    lifecycle.agent.bind_runtime(lifecycle.reserve_attempt, lifecycle.record_usage)
            lifecycle.calls_used = max(session.get("engine_calls", 0), self.repository.usage_count(sid))
            lifecycle.rounds_used = session.get("engine_rounds", 0)
            self.lifecycles[sid] = lifecycle
        return self.lifecycles[sid]

    @staticmethod
    def restore_state(session: dict[str, Any]) -> InterviewState:
        return InterviewState.from_records(session["session_id"], session.get("facts", []))

    @staticmethod
    def serialize_state(state: InterviewState) -> list[dict[str, Any]]:
        return state.to_records()
