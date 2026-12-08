"""Thin strategy agents. Production sources and clinical rules are injected as bundles."""
from __future__ import annotations

from typing import Mapping, Any

from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput, Group, VisibleContext


class MockInterviewAgent:
    def __init__(self, group: Group, knowledge_bundle: Mapping[str, Any] | None = None):
        self.group, self.bundle = group, knowledge_bundle or {}

    def respond(self, context: VisibleContext) -> AgentTurnOutput:
        # Engineering-only deterministic prompt; contains no clinical advice.
        turns = sum(message.role == "patient" for message in context.messages)
        if turns == 0:
            return AgentTurnOutput(patient_message="請以一般文字描述你想討論的內容。")
        return AgentTurnOutput(patient_message="已記錄你提供的內容。若需要，請補充或提出其他問題。")

    def finalize(self, context: VisibleContext, end_reason: str) -> AgentTurnOutput:
        from clinical_warrant.shared.domain.interview_contracts import SummaryClaim
        claims = tuple(SummaryClaim(f"claim-{i}", "dialogue", m.text) for i, m in enumerate(context.messages, 1)
                       if m.role == "patient")
        return AgentTurnOutput(summary_claims=claims, end_reason=end_reason)


def build_agent(group: Group, *, mode: str, knowledge_bundle=None):
    if mode == "mock":
        return MockInterviewAgent(group, knowledge_bundle)
    if mode != "live":
        raise ValueError("mode must be mock or live")
    raise RuntimeError("live interview requires an injected model-backed agent and a reviewed knowledge bundle")
