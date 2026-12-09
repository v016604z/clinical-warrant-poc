import json
from pathlib import Path

import pytest

from clinical_warrant.modules.interview_evaluation import DatasetError, ScriptedParticipant, load_dataset


FIXTURE = Path(__file__).parents[1] / "fixtures" / "interview_engineering"


def test_loads_hash_locked_package_and_preserves_scenario_versions():
    data = load_dataset(FIXTURE)
    assert data["manifest"]["dataset_kind"] == "engineering"
    assert len(data["cases"]) == 1
    script = data["cases"][0]["script"]
    central, distributed = (script["versions"][v]["opening_reveals"] for v in ("centralized", "distributed"))
    assert central != distributed
    assert set(central) | {f for response in script["versions"]["centralized"]["responses"] for f in response["reveals"]} == set(script["facts"])
    assert set(distributed) | {f for response in script["versions"]["distributed"]["responses"] for f in response["reveals"]} == set(script["facts"])
    schema = json.loads((Path(__file__).parents[2] / "contracts/interview/v1/schema.json").read_text(encoding="utf-8-sig"))
    from jsonschema import Draft202012Validator
    Draft202012Validator({"$defs": schema["$defs"], "$ref": "#/$defs/dataset_manifest"}).validate(data["manifest"])


def test_hash_mismatch_is_rejected(tmp_path):
    for p in FIXTURE.iterdir():
        (tmp_path / p.name).write_bytes(p.read_bytes())
    (tmp_path / "profile.json").write_text("{}", encoding="utf-8")
    with pytest.raises(DatasetError, match="sha256 mismatch"):
        load_dataset(tmp_path)


def test_target_and_public_event_must_both_match_and_repeat_does_not_reveal_again():
    data = load_dataset(FIXTURE)["cases"][0]
    participant = ScriptedParticipant(data["profile"], data["script"], "centralized")
    visible = (type("M", (), {"text": data["script"]["versions"]["centralized"]["opening"], "turn_id": "opening"})(),)
    good_event = {"public_label": "First item"}
    assert participant.reply("which date?", "date_correction", good_event, assistant_text="which date?", visible_messages=visible).text.startswith("我不太確定")
    assert participant.reply("correct the date", "date_correction", good_event, assistant_text="Please correct the date.", visible_messages=visible).text == "Correction: I first said Friday, but meant Thursday."
    assert participant.reply("correct the date", "date_correction", {"public_label": "Second item"}, assistant_text="Please correct the date.", visible_messages=visible).text.startswith("我不太確定")
    assert participant.ledger_snapshot()[-1]["outcome"] == "mapping_mismatch"
    assert participant.reply("which item?", "item", good_event, assistant_text="which item?", visible_messages=visible).text == "I want to borrow a camera."
    assert participant.reply("which item?", "item", good_event, assistant_text="which item?", visible_messages=visible).text.startswith("這個部分")
    assert participant.reply("how old are you?", "age", good_event, assistant_text="how old are you?", visible_messages=visible).text.startswith("我不太確定")
    assert participant.ledger_snapshot()[-1]["outcome"] == "mapping_unresolved"
    distributed = ScriptedParticipant(data["profile"], data["script"], "distributed")
    visible_distributed = (type("M", (), {"text": data["script"]["versions"]["distributed"]["opening"], "turn_id": "opening"})(),)
    assert distributed.reply("contact details", "contact", good_event, assistant_text="Can you share contact details?", visible_messages=visible_distributed).text == "I prefer not to share my contact details."
    assert distributed.reply("return date", "return_date", {"public_label": "Second item"}, assistant_text="What is the return date?", visible_messages=visible_distributed).text == "I cannot remember the return date."
    assert distributed.reply("which item?", "item", {"public_label": "Second item"}, assistant_text="Which item?", visible_messages=visible_distributed).text == "I also want to borrow a projector."


def test_turn_quote_references_cannot_switch_events_or_use_empty_public_labels():
    data = load_dataset(FIXTURE)["cases"][0]
    participant = ScriptedParticipant(data["profile"], data["script"], "centralized")
    version = data["script"]["versions"]["centralized"]
    visible = (type("M", (), {"text": version["opening"], "turn_id": "opening"})(),)
    entries = version["responses"]
    expected_quote = {"turn_id": "opening", "quote": "First item: camera"}

    assert participant._reference_matches(expected_quote, expected_quote, visible, entries)
    assert not participant._reference_matches(
        expected_quote, {"turn_id": "opening", "quote": "Second item: projector"}, visible, entries)
    assert not participant._reference_matches(expected_quote, {"public_label": ""}, visible, entries)
    assert participant._reference_matches(expected_quote, {"public_label": "First item"}, visible, entries)
    assert not participant._reference_matches(expected_quote, {"public_label": "Second item"}, visible, entries)


def test_versions_are_checked_for_equal_accessible_information(tmp_path):
    for p in FIXTURE.iterdir():
        (tmp_path / p.name).write_bytes(p.read_bytes())
    script_path = tmp_path / "script.json"
    script = json.loads(script_path.read_text(encoding="utf-8-sig"))
    script["versions"]["distributed"]["responses"][0]["reply"] = "different answer"
    script_path.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8-sig"))
    import hashlib
    manifest["files"]["script.json"]["sha256"] = hashlib.sha256(script_path.read_bytes()).hexdigest()
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(DatasetError, match="do not preserve"):
        load_dataset(tmp_path)


def test_manifest_file_version_must_match_content_version(tmp_path):
    for p in FIXTURE.iterdir():
        (tmp_path / p.name).write_bytes(p.read_bytes())
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8-sig"))
    manifest["files"]["task_policy.json"]["version"] = "wrong-version"
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(DatasetError, match="content version"):
        load_dataset(tmp_path)
