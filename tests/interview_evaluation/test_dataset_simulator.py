import json
from pathlib import Path

import pytest

from clinical_warrant.modules.interview_evaluation import DatasetError, ScriptedParticipant, load_dataset


FIXTURE = Path(__file__).parents[1] / "fixtures" / "interview_engineering"


def test_loads_hash_locked_package_and_preserves_scenario_versions():
    data = load_dataset(FIXTURE)
    assert data["manifest"]["dataset_kind"] == "engineering"
    assert len(data["cases"]) == 1


def test_hash_mismatch_is_rejected(tmp_path):
    for p in FIXTURE.iterdir():
        (tmp_path / p.name).write_bytes(p.read_bytes())
    (tmp_path / "profile.json").write_text("{}", encoding="utf-8")
    with pytest.raises(DatasetError, match="sha256 mismatch"):
        load_dataset(tmp_path)


def test_target_and_public_event_must_both_match_and_repeat_does_not_reveal_again():
    data = load_dataset(FIXTURE)["cases"][0]
    participant = ScriptedParticipant(data["profile"], data["script"])
    good_event = {"public_label": "借用相機"}
    assert participant.reply("日期是哪一天？", "date", good_event).text == "我忘了日期。"
    assert participant.reply("日期是哪一天？", "date", {"public_label": "第二件借用"}).ledger[-1]["outcome"] == "mapping_mismatch"
    assert participant.reply("物品是什麼？", "item", good_event).text == "我想借相機。"
    assert participant.reply("物品是什麼？", "item", good_event).ledger[-1]["outcome"] == "repeat_declined"
    assert participant.reply("你幾歲？", "age", good_event).ledger[-1]["outcome"] == "mapping_unresolved"


def test_versions_are_checked_for_equal_accessible_information(tmp_path):
    for p in FIXTURE.iterdir():
        (tmp_path / p.name).write_bytes(p.read_bytes())
    script_path = tmp_path / "script.json"
    script = json.loads(script_path.read_text(encoding="utf-8-sig"))
    script["versions"]["分散"]["responses"][0]["reply"] = "不同答案"
    script_path.write_text(json.dumps(script, ensure_ascii=False), encoding="utf-8")
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8-sig"))
    import hashlib
    manifest["files"]["script.json"]["sha256"] = hashlib.sha256(script_path.read_bytes()).hexdigest()
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(DatasetError, match="do not preserve"):
        load_dataset(tmp_path)
