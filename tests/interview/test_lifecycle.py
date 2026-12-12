from clinical_warrant.bootstrap.interview import build_interview_lifecycle
from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput, Group, RunConfig, VisibleContext


class Fake:
    def __init__(self): self.finalize_count = 0
    def respond(self, context): return AgentTurnOutput(patient_message="ok")
    def finalize(self, context, end_reason):
        self.finalize_count += 1
        return AgentTurnOutput(end_reason=end_reason)


def test_shared_lifecycle_counts_rounds_and_finalizes_once():
    fake = Fake()
    life = build_interview_lifecycle(Group.A, mode="mock", config=RunConfig("fake", max_rounds=1), agent=fake)
    context = VisibleContext("s", {}, (), {}, {}, "time")
    assert life.step(context).patient_message == "ok"
    result = life.step(context)
    assert result.end_reason == "round_limit"
    assert life.calls_used == 1
    assert life.rounds_used == 1
    assert life.should_finalize(result) == "round_limit"
    life.finalize(context, "round_limit")
    assert fake.finalize_count == 1


def test_live_bootstrap_passes_same_explicit_generation_settings_for_every_group(monkeypatch):
    import clinical_warrant.bootstrap.interview as bootstrap

    created = []

    class Adapter:
        def __init__(self, **kwargs):
            created.append(kwargs)

    class Agent:
        def __init__(self, group, **kwargs):
            self.group = group
            self.adapter = kwargs["adapter"]

    monkeypatch.setattr(bootstrap, "OpenAIResponsesAdapter", Adapter, raising=False)
    # The adapter is imported inside the factory, so patch its source module too.
    import clinical_warrant.modules.context_intake.infrastructure.openai_adapter as adapter_module
    monkeypatch.setattr(adapter_module, "OpenAIResponsesAdapter", Adapter)
    monkeypatch.setattr("clinical_warrant.modules.interview.infrastructure.model_agent.ModelInterviewAgent", Agent)

    config = RunConfig("gpt-6-luna", max_output_tokens=4096, reasoning_effort="none", service_tier="default")
    lifecycles = [bootstrap.build_interview_lifecycle(group, mode="live", config=config)
                  for group in (Group.A, Group.A_PLUS, Group.B)]
    assert [life.agent.group for life in lifecycles] == [Group.A, Group.A_PLUS, Group.B]
    assert len(created) == 3
    assert all({key: value for key, value in kwargs.items() if key != "on_response"} == {
        "model": "gpt-6-luna", "max_retries": 0, "max_output_tokens": 4096,
        "reasoning_effort": "none", "service_tier": "default",
    } for kwargs in created)
    assert len({id(life.agent.adapter) for life in lifecycles}) == 3
