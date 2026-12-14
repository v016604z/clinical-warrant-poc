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
    assert conflict.facts[1].current.value is None
    assert [entry.value for entry in conflict.facts[1].history[-2:]] == ["July", "August"]
    assert len(conflict.facts[1].current.sources) == 2


def test_unknown_requires_evidence():
    try:
        InterviewState("s1").apply([FactUpdate("x", None, FactStatus.UNKNOWN)])
    except ValueError as error:
        assert "evidence" in str(error)
    else:
        raise AssertionError("unknown without evidence must fail")


def test_inquiry_requires_explicit_asked_question_and_unresolved_needs_correction():
    source = SourceRef("dialogue", "answer-turn", "It was in spring")
    state = InterviewState("s").apply([FactUpdate("time", "event", FactStatus.KNOWN, "spring", source_refs=(source,))])
    assert state.facts[0].inquiries == ()
    state = state.record_inquiries("time", "event", "question-turn", ["When did it happen?"])
    assert state.facts[0].inquiries[0].text == "When did it happen?"
    conflict = state.apply([FactUpdate("time", "event", FactStatus.KNOWN, "summer", source_refs=(source,))])
    still_unresolved = conflict.apply([FactUpdate("time", "event", FactStatus.KNOWN, "fall", source_refs=(source,))])
    assert still_unresolved.facts[0].current.status is FactStatus.UNRESOLVED
    assert still_unresolved.facts[0].current.value is None
    assert [entry.value for entry in still_unresolved.facts[0].history[-2:]] == ["spring", "summer"]
    corrected = still_unresolved.apply([FactUpdate("time", "event", FactStatus.KNOWN, "fall", source_refs=(source,), correction=True)])
    assert corrected.facts[0].current.value == "fall"


def test_not_obtained_does_not_erase_known_and_questions_create_not_obtained_fact():
    source = SourceRef("dialogue", "turn-1", "May")
    state = InterviewState("s").apply([FactUpdate("date", "event", FactStatus.KNOWN, "May", source_refs=(source,))])
    state = state.apply([FactUpdate("date", "event", FactStatus.NOT_OBTAINED)])
    assert state.facts[0].current.value == "May"
    asked = InterviewState("s").record_inquiries("purpose", "event", "assistant-1", ["What was the purpose?"])
    assert asked.facts[0].current.status is FactStatus.NOT_OBTAINED
    assert asked.facts[0].inquiries[0].turn_id == "assistant-1"
