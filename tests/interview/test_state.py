from clinical_warrant.modules.interview.domain.state import InterviewState
from clinical_warrant.shared.domain.interview_contracts import FactStatus, FactUpdate, SourceRef


def test_multi_event_unknown_correction_and_conflict_preserve_evidence():
    a = SourceRef("dialogue", "turn-1", "I do not remember")
    b = SourceRef("dialogue", "turn-2", "Actually, it was event 2")
    state = InterviewState("s1").apply([
        FactUpdate("date", "event-1", FactStatus.UNKNOWN, source_refs=(a,)),
        FactUpdate("date", "event-2", FactStatus.KNOWN, "June", source_refs=(b,)),
    ])
    assert len(state.facts) == 2
    changed = state.apply([FactUpdate("date", "event-2", FactStatus.KNOWN, "July",
                                      source_refs=(b,), correction=True)])
    assert changed.facts[1].current.value == "July"
    assert changed.facts[1].history[0].value == "June"
    conflict = changed.apply([FactUpdate("date", "event-2", FactStatus.KNOWN, "August", source_refs=(a,))])
    assert conflict.facts[1].current.status is FactStatus.UNRESOLVED
    assert len(conflict.facts[1].current.sources) == 2


def test_unknown_requires_evidence():
    try:
        InterviewState("s1").apply([FactUpdate("x", None, FactStatus.UNKNOWN)])
    except ValueError as error:
        assert "evidence" in str(error)
    else:
        raise AssertionError("unknown without evidence must fail")
