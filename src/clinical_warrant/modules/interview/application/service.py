"""Application composition for a single persisted interview session."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from clinical_warrant.modules.interview.domain.event_refs import event_id_for_ref
from clinical_warrant.modules.interview.domain.state import Fact, FactRevision, Inquiry, InterviewState
from clinical_warrant.shared.domain.interview_contracts import FactStatus, Group, Message, RunConfig, SourceRef, SummarySnapshot, VisibleContext, to_dict


class InterviewService:
    def __init__(self, repository: Any, *, mode: str, config: RunConfig,
                 task_policy: dict[str, Any] | None = None, knowledge_bundle: dict[str, Any] | None = None,
                 agent_factory):
        self.repository = repository
        self.mode, self.config = mode, config
        self.task_policy, self.knowledge_bundle = task_policy or {}, knowledge_bundle or {}
        self.agent_factory = agent_factory
        self.lifecycles: dict[str, Any] = {}

    def context(self, session: dict[str, Any]) -> VisibleContext:
        messages = tuple(Message(**message) for message in session["messages"])
        return VisibleContext(session["session_id"], {"anonymous_id": session["anonymous_id"],
            "self_gender": session["self_gender"], "version": "initial.v1"}, messages,
            self.task_policy, self.knowledge_bundle, self.config.time_anchor)

    @staticmethod
    def now() -> str:
        return datetime.now(timezone.utc).isoformat()

    def run_turn(self, session: dict[str, Any], lifecycle, *, force_end_reason=None):
        output = lifecycle.step(self.context(session))
        if output.checks:
            session.setdefault("diagnostics", []).append({"round_index": lifecycle.rounds_used,
                "calls_used": lifecycle.calls_used, "checks": to_dict(output.checks)})
        forced_reason = force_end_reason() if callable(force_end_reason) else force_end_reason
        if forced_reason:
            session["stop_requested"] = True
            self.save_final_summary(session, lifecycle.finalize(self.context(session), forced_reason), forced_reason)
            return output
        if output.end_reason == "technical_failure":
            return output
        if output.end_reason == "budget_exhausted":
            self.save_final_summary(session, lifecycle.finalize(self.context(session), "budget_exhausted"),
                                    "budget_exhausted")
            return output
        state = self.restore_state(session).apply(output.fact_updates)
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
        end_reason = lifecycle.should_finalize(output)
        if end_reason:
            if end_reason == "participant_stop":
                session["stop_requested"] = True
            self.save_final_summary(session, lifecycle.finalize(self.context(session), end_reason), end_reason)
        return output

    def finish(self, session: dict[str, Any], lifecycle, end_reason: str):
        return self.save_final_summary(session, lifecycle.finalize(self.context(session), end_reason), end_reason)

    def save_final_summary(self, session: dict[str, Any], output, end_reason: str):
        failed = output.end_reason in {"budget_exhausted", "technical_failure"}
        summary_id = str(uuid.uuid4())
        session["summary"] = None if failed else to_dict(SummarySnapshot(summary_id, session["revision"] + 1,
            output.summary_claims, end_reason, self.now()))
        session["summary_status"] = "failed" if failed else "succeeded"
        session["summary_error"] = output.end_reason if failed else None
        session["status"] = "finished"
        session["end_reason"] = end_reason
        return session["summary"]

    def lifecycle(self, session: dict[str, Any]):
        sid = session["session_id"]
        if sid not in self.lifecycles:
            pending = {}
            def reserve_attempt(purpose, attempt):
                if self.mode != "live":
                    return True
                row_id = self.repository.reserve_attempt(sid, purpose, attempt, self.config.model)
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
        facts = []
        for item in session.get("facts", []):
            current = FactRevision(FactStatus(item["status"]), item.get("value"), tuple(SourceRef(**x) for x in item.get("source_refs", [])),
                                   item.get("time_text"), item.get("time_precision"), item.get("reason"))
            history = tuple(FactRevision(FactStatus(entry["status"]), entry.get("value"), tuple(SourceRef(**x) for x in entry.get("source_refs", [])),
                                         entry.get("time_text"), entry.get("time_precision"), entry.get("reason"))
                            for entry in item.get("history", []))
            inquiries = tuple(Inquiry(entry["turn_id"], entry["text"]) for entry in item.get("inquiries", []))
            facts.append(Fact(item["field_key"], item.get("event_id"), current, history, item["fact_id"], item.get("revision", 1), inquiries))
        return InterviewState(session["session_id"], tuple(facts))

    @staticmethod
    def serialize_state(state: InterviewState) -> list[dict[str, Any]]:
        return [{"fact_id": f.fact_id, "field_key": f.field_key, "event_id": f.event_id,
                 "status": f.current.status.value, "value": f.current.value,
                 "source_refs": [to_dict(x) for x in f.current.sources], "revision": f.revision,
                 "inquiries": [to_dict(x) for x in f.inquiries],
                 "history": [{"status": x.status.value, "value": x.value, "source_refs": [to_dict(s) for s in x.sources],
                              "time_text": x.time_text, "time_precision": x.time_precision, "reason": x.reason} for x in f.history],
                 "time_text": f.current.time_text, "time_precision": f.current.time_precision,
                 "reason": f.current.reason} for f in state.facts]
