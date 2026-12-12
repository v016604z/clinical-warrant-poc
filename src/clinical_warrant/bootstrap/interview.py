"""Composition root for the interview agent and shared lifecycle."""
from clinical_warrant.modules.interview.application.agents import build_agent
from clinical_warrant.modules.interview.application.lifecycle import Lifecycle
from clinical_warrant.shared.domain.interview_contracts import Group, RunConfig


def build_interview_lifecycle(group: Group, *, mode: str = "mock", config: RunConfig,
                              knowledge_bundle=None, agent=None, cost_guard=None, cost_recorder=None) -> Lifecycle:
    if agent is not None:
        active_agent = agent
    elif mode == "mock":
        active_agent = build_agent(group, mode=mode, knowledge_bundle=knowledge_bundle)
    elif mode == "live":
        from clinical_warrant.modules.context_intake.infrastructure.openai_adapter import OpenAIResponsesAdapter
        from clinical_warrant.modules.interview.infrastructure.model_agent import ModelInterviewAgent
        metadata = []
        adapter = OpenAIResponsesAdapter(model=config.model, max_retries=0,
            max_output_tokens=config.max_output_tokens, reasoning_effort=config.reasoning_effort,
            service_tier=config.service_tier, on_response=metadata.append)
        active_agent = ModelInterviewAgent(group, adapter=adapter, config=config,
            metadata_provider=lambda: metadata[-1] if metadata else None, knowledge_bundle=knowledge_bundle)
    else:
        raise ValueError("mode must be mock or live")
    return Lifecycle(active_agent, config, cost_guard=cost_guard, cost_recorder=cost_recorder)
