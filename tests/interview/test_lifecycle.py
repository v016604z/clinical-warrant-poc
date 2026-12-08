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
