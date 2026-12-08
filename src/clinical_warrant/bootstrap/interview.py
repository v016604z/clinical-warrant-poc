"""Composition root for the interview agent and shared lifecycle."""
from clinical_warrant.modules.interview.application.agents import build_agent
from clinical_warrant.modules.interview.application.lifecycle import Lifecycle
from clinical_warrant.shared.domain.interview_contracts import Group, RunConfig


def build_interview_lifecycle(group: Group, *, mode: str = "mock", config: RunConfig,
                              knowledge_bundle=None, agent=None) -> Lifecycle:
    active_agent = agent if agent is not None else build_agent(group, mode=mode, knowledge_bundle=knowledge_bundle)
    return Lifecycle(active_agent, config)
