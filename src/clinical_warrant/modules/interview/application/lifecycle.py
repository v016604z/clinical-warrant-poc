"""Shared API/runner lifecycle budget and exactly-once finalize wrapper."""
from __future__ import annotations

from typing import Any

from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput, RunConfig, VisibleContext


class Lifecycle:
    def __init__(self, agent: Any, config: RunConfig):
        self.agent, self.config = agent, config
        self.calls_used = 0
        self.rounds_used = 0
        self.max_calls = config.max_calls
        self.max_rounds = config.max_rounds
        self._finalized = False

    def _call(self, fn, *args):
        last_error = None
        for _ in range(self.config.max_attempts):
            if self.calls_used >= self.max_calls:
                return AgentTurnOutput(end_reason="budget_exhausted")
            self.calls_used += 1
            try:
                return fn(*args)
            except Exception as error:
                last_error = error
        return AgentTurnOutput(end_reason="technical_failure", raw_output=str(last_error))

    def step(self, context: VisibleContext) -> AgentTurnOutput:
        if self._finalized:
            raise RuntimeError("lifecycle is finalized")
        if self.rounds_used >= self.max_rounds:
            return self.finalize(context, "round_limit")
        self.rounds_used += 1
        result = self._call(self.agent.respond, context)
        if result.end_request or result.end_reason in {"technical_failure", "budget_exhausted"}:
            return self.finalize(context, result.end_reason or "participant_stop")
        return result

    def finalize(self, context: VisibleContext, end_reason: str) -> AgentTurnOutput:
        if self._finalized:
            return AgentTurnOutput(end_reason=end_reason)
        self._finalized = True
        if self.calls_used >= self.max_calls:
            return AgentTurnOutput(end_reason="budget_exhausted")
        return self._call(self.agent.finalize, context, end_reason)
