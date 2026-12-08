"""Shared API/runner lifecycle budget and exactly-once finalize wrapper."""
from __future__ import annotations

from typing import Any
from collections.abc import Callable
from time import perf_counter
from uuid import uuid4

from clinical_warrant.shared.domain.interview_contracts import AgentTurnOutput, RunConfig, UsageRecord, VisibleContext


class Lifecycle:
    def __init__(self, agent: Any, config: RunConfig, *, cost_guard: Callable[[str, int], bool] | None = None,
                 cost_recorder: Callable[[Any], None] | None = None):
        self.agent, self.config = agent, config
        self.cost_guard, self.cost_recorder = cost_guard, cost_recorder
        self.calls_used = 0
        self.rounds_used = 0
        self.max_calls = config.max_calls
        self.max_rounds = config.max_rounds
        self._finalized = False
        self.finalize_output: AgentTurnOutput | None = None
        self.last_step_output: AgentTurnOutput | None = None
        self.usage_records: list[Any] = []
        self._managed_attempts = callable(getattr(agent, "bind_runtime", None))
        if self._managed_attempts:
            agent.bind_runtime(self.reserve_attempt, self.record_usage)

    def reserve_attempt(self, purpose: str, attempt: int = 1) -> bool:
        if self.calls_used >= self.max_calls:
            return False
        if self.cost_guard and not self.cost_guard(purpose, attempt):
            return False
        self.calls_used += 1
        return True

    def record_usage(self, record: Any) -> None:
        self.usage_records.append(record)
        if self.cost_recorder:
            self.cost_recorder(record)

    def _call(self, fn, *args):
        last_error = None
        for attempt in range(1, (2 if self._managed_attempts else self.config.max_attempts + 1)):
            if not self._managed_attempts and not self.reserve_attempt(fn.__name__, attempt):
                return AgentTurnOutput(end_reason="budget_exhausted")
            started = perf_counter()
            try:
                result = fn(*args)
                if not self._managed_attempts:
                    for record in result.usage_records:
                        self.record_usage(record)
                return result
            except Exception as error:
                last_error = error
                if not self._managed_attempts:
                    self.record_usage(UsageRecord(str(uuid4()), fn.__name__, attempt, self.config.model,
                                                  latency_ms=(perf_counter() - started) * 1000,
                                                  error=type(error).__name__))
        return AgentTurnOutput(end_reason="technical_failure", raw_output=None)

    def step(self, context: VisibleContext) -> AgentTurnOutput:
        if self._finalized:
            raise RuntimeError("lifecycle is finalized")
        if self.rounds_used >= self.max_rounds:
            return AgentTurnOutput(end_reason="round_limit")
        self.rounds_used += 1
        result = self._call(self.agent.respond, context)
        self.last_step_output = result
        return result

    def should_finalize(self, output: AgentTurnOutput | None = None) -> str | None:
        output = output or self.last_step_output
        if output and output.end_request:
            return output.end_reason or "participant_stop"
        if output and output.end_reason in {"technical_failure", "budget_exhausted"}:
            return output.end_reason
        if self.rounds_used >= self.max_rounds:
            return "round_limit"
        return None

    def finalize(self, context: VisibleContext, end_reason: str) -> AgentTurnOutput:
        if self._finalized:
            return self.finalize_output or AgentTurnOutput(end_reason=end_reason)
        self._finalized = True
        if self.calls_used >= self.max_calls:
            self.finalize_output = AgentTurnOutput(end_reason="budget_exhausted")
            return self.finalize_output
        self.finalize_output = self._call(self.agent.finalize, context, end_reason)
        return self.finalize_output
