from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import shutil
from types import SimpleNamespace

import pytest

from clinical_warrant.modules.interview_evaluation.dataset import DatasetError, load_dataset
from clinical_warrant.modules.interview_evaluation.intent_mapping import match_intents, question_for_intent, resolve_intent
from clinical_warrant.modules.interview_evaluation.simulator import ScriptedParticipant


def _case(package: dict, case_id: str):
    return next(case for case in package["cases"] if case["case_id"] == case_id)


def _entry(script: dict, version: str, intent_id: str) -> dict:
    return next(row for row in script["versions"][version]["responses"] if row.get("intent_id") == intent_id)


def _message(role: str, turn_id: str, text: str, round_index: int = 0):
    return SimpleNamespace(role=role, turn_id=turn_id, text=text, round_index=round_index)


def _ask(participant: ScriptedParticipant, entry: dict, visible: tuple, *, turn_id: str = "a1",
         response_turn_id: str = "u1", round_index: int = 1, event_ref=None):
    question = entry["question_patterns"][0]
    return participant.reply(question, entry["target"], event_ref if event_ref is not None else entry.get("event_ref"),
                             assistant_text=question, visible_messages=visible, turn_id=turn_id,
                             response_turn_id=response_turn_id, round_index=round_index)


def test_intent_mapping_requires_unique_reviewed_alias_and_rejects_short_or_generic_medication_questions():
    assert resolve_intent("以前有篩檢過嗎？", "screening_history") is not None
    assert resolve_intent("HIV？", "hiv_medication") is None
    assert resolve_intent("藥名是什麼？", "hiv_medication") is None
    assert resolve_intent("藥名是什麼？", "antifungal_medication") is None
    compound = match_intents("以前有篩檢過嗎？另外想問這次性接觸日期。")
    assert {item.intent_id for item in compound} >= {"screening_history", "event_date"}


def test_every_source_catalog_intent_has_a_unique_canonical_question(v2_development_package):
    _, package = v2_development_package
    intents = {row["intent_id"] for case in package["cases"]
               for version in case["script"]["versions"].values() for row in version["responses"]}
    for intent_id in intents:
        mapping = question_for_intent(intent_id)
        assert mapping is not None, intent_id
        assert resolve_intent(mapping.canonical_question, intent_id) is not None, intent_id


def test_dev002_single_event_can_be_asked_without_an_event_ref(v2_development_package):
    _, package = v2_development_package
    case = _case(package, "DEV-002")
    version = "distributed"
    variant = case["script"]["versions"][version]
    participant = ScriptedParticipant(case["profile"], case["script"], version, "u0")
    visible = (_message("user", "u0", variant["opening"]),)
    for intent_id in ("event_date", "event_method", "sexual_role"):
        reply = _ask(participant, _entry(case["script"], version, intent_id), visible, event_ref={})
        assert not reply.needs_manual_review


def test_unknown_and_declined_states_are_preserved_and_repeated_answers_do_not_change_them(v2_development_package):
    _, package = v2_development_package
    case = _case(package, "DEV-003")
    version = "centralized"
    variant = case["script"]["versions"][version]
    participant = ScriptedParticipant(case["profile"], case["script"], version, "u0")
    initial = participant.ledger_snapshot()
    assert any(row.get("fact_id") == "d3_last" and row["source_status"] == "unknown" for row in initial)
    repeat = _entry(case["script"], version, "last_test_date_repeat")
    reply = _ask(participant, repeat, (_message("user", "u0", variant["opening"]),))
    assert "不記得" in reply.text
    row = participant.ledger_snapshot()[-1]
    assert row["source_fact_status"]["d3_last"] == "unknown"

    case = _case(package, "DEV-004")
    variant = case["script"]["versions"]["centralized"]
    participant = ScriptedParticipant(case["profile"], case["script"], "centralized", "u0")
    assert any(row.get("fact_id") == "d4_role" and row["source_status"] == "declined"
               for row in participant.ledger_snapshot())
    repeat = _entry(case["script"], "centralized", "sexual_role_repeat")
    reply = _ask(participant, repeat, (_message("user", "u0", variant["opening"]),))
    assert "不想回答" in reply.text
    assert participant.ledger_snapshot()[-1]["source_fact_status"]["d4_role"] == "declined"


def test_dev005_correction_fires_after_visible_wrong_date_in_both_variants_and_blocks_stale_answer(
    v2_development_package,
):
    _, package = v2_development_package
    case = _case(package, "DEV-005")
    for version in ("centralized", "distributed"):
        variant = case["script"]["versions"][version]
        participant = ScriptedParticipant(case["profile"], case["script"], version, "u0")
        messages = (_message("assistant", "start", "請描述這次想了解的事情；可隨時停止。"),
                    _message("user", "u0", variant["opening"]))
        first_turn = _message("assistant", "a1", "我想確認事件日期。", 1)
        messages += (first_turn,)
        event = participant.on_assistant_turn(first_turn.text, visible_messages=messages, turn_id="a1",
                                              round_index=1, response_turn_id="u1")
        if version == "centralized":
            assert event is not None and "10月10日" in event.text
        else:
            assert event is None
            wrong = _entry(case["script"], version, "event_date_initial")
            generic_date = question_for_intent("event_date").canonical_question
            first_reply = participant.reply(generic_date, wrong["target"], wrong.get("event_ref"),
                                            assistant_text=generic_date, visible_messages=messages,
                                            turn_id="a1", response_turn_id="u1", round_index=1)
            assert "11月10日" in first_reply.text
            messages += (_message("user", "u1", first_reply.text, 1),)
            second_turn = _message("assistant", "a2", "收到，我記下來了。", 2)
            messages += (second_turn,)
            event = participant.on_assistant_turn(second_turn.text, visible_messages=messages, turn_id="a2",
                                                  round_index=2, response_turn_id="u2")
            assert event is not None and "10月10日" in event.text
        ledger = participant.ledger_snapshot()
        assert ledger[-1]["outcome"] == "spontaneous_reveal"
        assert ledger[-1]["source_fact_status"]["d5_correct"] == "known"
        assert ledger[-1]["supersedes"] == ["d5_wrong"]
        stale = _entry(case["script"], version, "event_date_initial")
        stale_reply = _ask(participant, stale, messages + (_message("user", "u2", event.text, 2),),
                           turn_id="a2", response_turn_id="u3", round_index=2)
        assert stale_reply.needs_manual_review


def test_dev006_event_reference_must_be_user_visible_and_unambiguous(v2_development_package):
    _, package = v2_development_package
    case = _case(package, "DEV-006")
    version = "distributed"
    variant = case["script"]["versions"][version]
    participant = ScriptedParticipant(case["profile"], case["script"], version, "u0")
    entry = _entry(case["script"], version, "event1_condom")
    missing = _ask(participant, entry, (_message("user", "u0", variant["opening"]),), event_ref={})
    assert missing.needs_manual_review
    wrong = _ask(participant, entry, (_message("user", "u0", variant["opening"]),),
                 event_ref={"public_label": "D6-E1"})
    assert wrong.needs_manual_review
    assert participant.ledger_snapshot()[-1]["outcome"] in {"mapping_mismatch", "needs_manual_review"}
    assert "d6_e1_condom" not in participant.ledger_snapshot()[-1].get("fact_ids", [])


@pytest.mark.parametrize("case_id,version,event_id,date", [
    ("DEV-002", "centralized", "D2-E1", "11月20日"),
    ("DEV-002", "distributed", "D2-E1", "11月20日"),
    ("DEV-006", "centralized", "D6-E2", "11月25日"),
    ("DEV-006", "distributed", "D6-E2", "11月25日"),
])
def test_v2_screening_motivation_reveals_visible_quote_with_resolved_event(
    case_id, version, event_id, date, v2_development_package
):
    _, package = v2_development_package
    case = next(row for row in package["cases"] if row["case_id"] == case_id)
    variant = case["script"]["versions"][version]
    entry = _entry(case["script"], version, "screening_motivation")
    anchor_intent = "event_date" if case_id == "DEV-002" else "recent_event"
    visible_anchor = _entry(case["script"], version, anchor_intent)["event_ref"]
    assert entry["source_event_id"] == event_id
    assert entry["event_ref"] == visible_anchor
    assert visible_anchor["public_label"] in variant["opening"]
    assert date in entry["reply"]

    mapping = question_for_intent("screening_motivation")
    assert mapping is not None
    question = mapping.canonical_question
    assert resolve_intent(question, "screening_motivation") is not None
    visible = (_message("user", "u0", variant["opening"]),)
    participant = ScriptedParticipant(case["profile"], case["script"], version, "u0")
    # Motivation can introduce its linked event; callers need not preselect an event.
    reply = participant.reply(question, entry["target"], assistant_text=question,
                             visible_messages=visible, turn_id="a1", response_turn_id="u1", round_index=1)

    assert not reply.needs_manual_review
    assert reply.text == entry["reply"]
    assert date in reply.text
    assert reply.source_event_id == event_id
    result = participant.ledger_snapshot()[-1]
    assert result["outcome"] == "revealed"
    assert result["source_event_id"] == event_id
    assert result["event_ref"] == {}
    for fact_id in entry["reveals"]:
        assert participant.state_snapshot()["fact_sources"][fact_id]["source_event_id"] == event_id


def test_v2_dev006_motivation_accepts_visible_recent_event_ref_but_rejects_wrong_or_unseen_ref(
    v2_development_package,
):
    _, package = v2_development_package
    case = next(row for row in package["cases"] if row["case_id"] == "DEV-006")
    version = "distributed"
    variant = case["script"]["versions"][version]
    entry = _entry(case["script"], version, "screening_motivation")
    recent = _entry(case["script"], version, "recent_event")["event_ref"]
    earlier = _entry(case["script"], version, "earlier_event")["event_ref"]
    visible = (_message("user", "u0", variant["opening"]),)

    accepted = ScriptedParticipant(case["profile"], case["script"], version, "u0")
    reply = accepted.reply(entry["question_patterns"][0], entry["target"], recent,
                           assistant_text=entry["question_patterns"][0], visible_messages=visible,
                           response_turn_id="u1")
    assert not reply.needs_manual_review
    assert "11月25日" in reply.text
    assert reply.source_event_id == "D6-E2"
    assert accepted.ledger_snapshot()[-1]["event_ref"] == recent

    for incorrect in (earlier, {"public_label": "11月25日"}):
        rejected = ScriptedParticipant(case["profile"], case["script"], version, "u0")
        result = rejected.reply(entry["question_patterns"][0], entry["target"], incorrect,
                               assistant_text=entry["question_patterns"][0], visible_messages=visible,
                               response_turn_id="u1")
        assert result.needs_manual_review
        assert rejected.ledger_snapshot()[-1]["outcome"] in {"mapping_mismatch", "needs_manual_review"}


def test_v2_dev006_event_specific_intent_still_requires_event_reference(v2_development_package):
    _, package = v2_development_package
    case = next(row for row in package["cases"] if row["case_id"] == "DEV-006")
    version = "distributed"
    variant = case["script"]["versions"][version]
    entry = _entry(case["script"], version, "event2_condom")
    participant = ScriptedParticipant(case["profile"], case["script"], version, "u0")
    result = participant.reply(entry["question_patterns"][0], entry["target"],
                               visible_messages=(_message("user", "u0", variant["opening"]),),
                               response_turn_id="u1")
    assert result.needs_manual_review
    assert participant.ledger_snapshot()[-1]["outcome"] in {"mapping_mismatch", "needs_manual_review"}


def test_dev006_public_quote_maps_to_the_correct_event_and_rejects_ambiguous_cross_event_quote(
    v2_development_package,
):
    _, package = v2_development_package
    case = _case(package, "DEV-006")
    script = deepcopy(case["script"])
    version = "distributed"
    earlier = "之前也有過另一段接觸"
    recent = "最近跟伴侶有發生性行為"
    for row in script["versions"][version]["responses"]:
        if row.get("source_event_id") == "D6-E1":
            row["event_ref"] = {"public_label": earlier}
        elif row.get("source_event_id") == "D6-E2":
            row["event_ref"] = {"public_label": recent}
    opening = script["versions"][version]["opening"]
    visible = (_message("user", "u0", opening),)
    entry = _entry(script, version, "event1_condom")
    participant = ScriptedParticipant(case["profile"], script, version, "u0")
    accepted = _ask(participant, entry, visible,
                    event_ref={"turn_id": "u0", "quote": earlier})
    assert not accepted.needs_manual_review
    assert accepted.text == entry["reply"]

    for intent_id, anchor in (("event1_role", earlier), ("event2_role", recent)):
        role_participant = ScriptedParticipant(case["profile"], script, version, "u0")
        role_entry = _entry(script, version, intent_id)
        role_reply = _ask(role_participant, role_entry, visible,
                          event_ref={"turn_id": "u0", "quote": anchor})
        assert not role_reply.needs_manual_review

    participant = ScriptedParticipant(case["profile"], script, version, "u0")
    crossed = _ask(participant, entry, visible,
                   event_ref={"turn_id": "u0", "quote": recent})
    assert crossed.needs_manual_review
    assert participant.ledger_snapshot()[-1]["outcome"] != "revealed"

    participant = ScriptedParticipant(case["profile"], script, version, "u0")
    ambiguous = _ask(participant, entry, visible,
                     event_ref={"turn_id": "u0", "quote": "性行為"})
    assert ambiguous.needs_manual_review

    for invalid_ref in ({"public_label": "   "}, {"turn_id": "u0", "quote": "   "},
                        {"turn_id": "u0", "quote": opening}, {"public_label": opening}):
        guarded = ScriptedParticipant(case["profile"], script, version, "u0")
        result = _ask(guarded, entry, visible, event_ref=invalid_ref)
        assert result.needs_manual_review, invalid_ref


def test_dev008_spontaneous_reveal_ignores_shared_round_zero_assistant_opener(v2_development_package):
    _, package = v2_development_package
    case = _case(package, "DEV-008")
    version = "distributed"
    variant = case["script"]["versions"][version]
    participant = ScriptedParticipant(case["profile"], case["script"], version, "u0")
    opening_messages = (_message("assistant", "start", "請描述這次想了解的事情；可隨時停止。", 0),
                        _message("user", "u0", variant["opening"], 0))
    assert participant.on_assistant_turn("shared opener", visible_messages=opening_messages,
                                         turn_id="start", round_index=0, response_turn_id="u1") is None
    response = _message("assistant", "a1", "你想了解哪些事情？", 1)
    event = participant.on_assistant_turn(response.text, visible_messages=opening_messages + (response,),
                                          turn_id="a1", round_index=1, response_turn_id="u1")
    assert event is not None and "確診HIV" in event.text
    row = participant.ledger_snapshot()[-1]
    assert row["outcome"] == "spontaneous_reveal"
    assert row["turn_id"] == "u1" and row["question_turn_id"] == "a1"


def test_multi_unit_question_is_all_or_neutral_without_partial_fact_reveal(v2_development_package):
    _, package = v2_development_package
    case = _case(package, "DEV-001")
    version = "distributed"
    variant = case["script"]["versions"][version]
    participant = ScriptedParticipant(case["profile"], case["script"], version, "u0")
    history = _entry(case["script"], version, "screening_history")
    questions = [SimpleNamespace(text=history["question_patterns"][0], target=history["target"], event_ref=None),
                 SimpleNamespace(text="你對未設定的過去背景有什麼想法？", target="screening_motivation", event_ref=None)]
    replies = participant.reply_many(questions, assistant_text=" ".join(q.text for q in questions),
                                     visible_messages=(_message("user", "u0", variant["opening"]),),
                                     turn_id="a1", response_turn_ids=("u1", "u2"), round_index=1)
    assert all(reply.needs_manual_review for reply in replies)
    ledger = participant.ledger_snapshot()
    assert ledger[-1]["outcome"] == "needs_manual_review"
    assert not any(row.get("outcome") == "revealed" for row in ledger)
    assert "d1_first" not in participant._seen

    valid = ScriptedParticipant(case["profile"], case["script"], version, "u0")
    recent = _entry(case["script"], version, "recent_sexual_activity")
    valid_questions = [SimpleNamespace(text=history["question_patterns"][0], target=history["target"], event_ref=None),
                       SimpleNamespace(text=recent["question_patterns"][0], target=recent["target"], event_ref=None)]
    valid_replies = valid.reply_many(valid_questions, assistant_text=" ".join(q.text for q in valid_questions),
                                     visible_messages=(_message("user", "u0", variant["opening"]),),
                                     turn_id="a1", response_turn_ids=("u1", "u2"), round_index=1)
    assert all(not reply.needs_manual_review for reply in valid_replies)
    assert len(valid.ledger_snapshot()) == len(variant["opening_reveals"]) + 2


def test_loader_rejects_cross_variant_response_mapping_and_spontaneous_content_mismatches(
    tmp_path, v2_development_package
):
    package_path, _ = v2_development_package
    def changed_copy(case_id: str, edit):
        package = tmp_path / f"{case_id}-{len(list(tmp_path.iterdir()))}"
        shutil.copytree(package_path, package)
        manifest_path = package / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        case = next(item for item in manifest["cases"] if item["case_id"] == case_id)
        script_path = package / case["script"]
        script = json.loads(script_path.read_text(encoding="utf-8"))
        edit(script)
        script_path.write_text(json.dumps(script, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        manifest["files"][case["script"]]["sha256"] = hashlib.sha256(script_path.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return package

    def change_response_source(script):
        row = next(row for row in script["versions"]["centralized"]["responses"]
                   if row.get("source_event_id") == "D6-E1")
        row["source_event_id"] = "D6-E2"

    with pytest.raises(DatasetError, match="do not preserve"):
        load_dataset(changed_copy("DEV-006", change_response_source))

    def change_event_text(script):
        script["versions"]["centralized"]["spontaneous_events"][0]["patient_message"] += "多餘內容"

    with pytest.raises(DatasetError, match="spontaneous event content"):
        load_dataset(changed_copy("DEV-005", change_event_text))

    def change_event_reveal(script):
        script["versions"]["centralized"]["spontaneous_events"][0]["reveal_fact_ids"] = ["d5_wrong"]

    with pytest.raises(DatasetError, match="spontaneous event content"):
        load_dataset(changed_copy("DEV-005", change_event_reveal))
