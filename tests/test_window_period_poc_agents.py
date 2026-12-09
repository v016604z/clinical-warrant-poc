"""Offline A/B agent checks use extra synthetic cases and no provider network."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from clinical_warrant.modules.context_intake import (
    IntakeClassificationResult,
    IntakeQuestionClassifier,
    load_category_registry,
    load_intake_prototype_catalog,
)
from clinical_warrant.modules.context_intake.infrastructure.openai_adapter import OpenAIResponsesAdapter
from clinical_warrant.modules.window_period_poc.agents import (
    CaseSufficiencyAgent,
    StandardAgent,
    build_common_context,
    parse_agent_response,
)


RULES_PATH = Path(__file__).parents[1] / "evaluation/window_period_poc/reference_rules.json"
EXPOSURE = "2025-07-01"
FIELDS = tuple(load_category_registry().get("window_period").fields)


@pytest.fixture
def rules():
    return json.loads(RULES_PATH.read_text(encoding="utf-8"))


def reply(judgment="met", action="answer", field=None, message="已達到空窗期上限。"):
    return {"judgment": judgment, "action": action, "requested_field": field, "message": message}


def extraction(values, *, question=None, question_field=None, evidence=None):
    return json.dumps({
        "selected_fields": list(dict.fromkeys([*values, *([question_field] if question_field else [])])),
        "extracted_attributes": {key: values.get(key) for key in FIELDS},
        "evidence": {
            key: (evidence or {}).get(key, value) if value is not None else None
            for key, value in ((key, values.get(key)) for key in FIELDS)
        },
        "selection_reason": "只擷取當輪原文明示的內容。",
        "clarification_question": question,
        "clarification_field_key": question_field,
    }, ensure_ascii=False)


class ScriptedResponses:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.calls = []

    def create(self, **request):
        self.calls.append(request)
        output = next(self.outputs)
        if isinstance(output, Exception):
            raise output
        return SimpleNamespace(output_text=output, usage=None)


def adapter_for(*outputs):
    provider = ScriptedResponses(outputs)
    adapter = OpenAIResponsesAdapter(
        client=SimpleNamespace(responses=provider), model="offline/shared-model",
        timeout=12, max_retries=0,
    )
    return adapter, provider


class FakeClassifier:
    threshold = 0.61

    def __init__(self, result=None):
        self.calls = []
        self.result = result if result is not None else IntakeClassificationResult(
            top1_category_id="window_period", top1_similarity=0.9,
            top2_category_id="hiv_basics", top2_similarity=0.4, is_unknown=False,
            model_id="fake/classifier", model_revision="test", catalog_version=load_category_registry().version,
        )

    def classify(self, message):
        self.calls.append(message)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def make_b(rules, *outputs, classifier=None, **kwargs):
    adapter, provider = adapter_for(*outputs)
    classifier = classifier if classifier is not None else FakeClassifier()
    agent = CaseSufficiencyAgent(adapter=adapter, rules=rules, classifier=classifier, **kwargs)
    return agent, provider, classifier


@pytest.mark.parametrize("payload", [
    reply(), reply("not_met", message="未達到空窗期上限。"),
    reply("undetermined", "abstain", message="目前無法判定。"),
    *[reply("undetermined", "clarify", field, "請問這項資料是什麼？") for field in (*FIELDS, "other")],
])
def test_output_contract_accepts_only_valid_combinations_and_is_immutable(payload):
    parsed = parse_agent_response(json.dumps(payload, ensure_ascii=False))
    assert dict(parsed) == payload
    with pytest.raises(TypeError):
        parsed["judgment"] = "not_met"


@pytest.mark.parametrize("payload", [
    {**reply(), "extra": "hidden"}, {key: value for key, value in reply().items() if key != "message"},
    reply(judgment="unknown"), reply(judgment=True), reply(action="clarify", field="test_date"),
    reply("undetermined"), reply("not_met", "abstain"), reply(field="test_date"),
    reply("undetermined", "abstain", "other"), reply("undetermined", "clarify"),
    reply("undetermined", "clarify", "unregistered", "請問日期？"),
    reply("undetermined", "clarify", ["test_date", "test_method"], "請問日期？"),
    reply("undetermined", "clarify", "test_date", "請問日期？請問方式？"),
    reply(message=""), reply(message="   "), reply(message=3), reply(action=[]), reply(field=True),
])
def test_output_contract_rejects_invalid_shapes_types_and_combinations(payload):
    with pytest.raises(ValueError):
        parse_agent_response(json.dumps(payload, ensure_ascii=False))


@pytest.mark.parametrize("raw", [
    '[]', 'null', 'not json', '```json\n{}\n```',
    '{"judgment":"not_met","judgment":"met","action":"answer","requested_field":null,"message":"ok"}',
    '{"judgment":"met","action":"answer","requested_field":null,"message":NaN}',
])
def test_output_contract_does_not_repair_non_strict_json(raw):
    with pytest.raises(ValueError):
        parse_agent_response(raw)


def test_a_uses_only_visible_history_and_preserves_raw_output(rules):
    question = reply("undetermined", "clarify", "test_method", "請問使用什麼檢驗方式？")
    answer = reply("not_met", message="尚未達到上限。")
    raw_question, raw_answer = (json.dumps(item, ensure_ascii=False, indent=2) for item in (question, answer))
    adapter, provider = adapter_for(raw_question, raw_answer)
    agent = StandardAgent(adapter=adapter, rules=rules)
    first = agent.process_turn("我在2025-07-01暴露，2025-08-22檢驗。")
    snapshot = agent.history
    assert dict(first.response) == question
    assert first.raw_response == raw_question
    assert not agent.finished
    second = agent.process_turn("使用抗體檢驗。")
    assert second.raw_response == raw_answer
    assert dict(second.response) == answer
    assert second.classification is None and second.case_state is None
    assert agent.finished
    assert len(snapshot) == 2 and len(agent.history) == 4
    assert json.loads(json.loads(provider.calls[1]["input"])[1]["content"]) == question
    assert "使用抗體檢驗。" in provider.calls[1]["input"]
    for call in provider.calls:
        assert call["model"] == "offline/shared-model" and call["store"] is False
        text = call["input"] + call["instructions"]
        assert all(token not in text for token in ("gold", "full_context", "initial_known_fields", "hidden", "known_attributes", "Category Registry"))


def test_a_and_b_share_frozen_rules_premises_and_the_same_adapter(rules):
    values = {"exposure_datetime": EXPOSURE, "test_date": "2025-10-14"}
    adapter, provider = adapter_for(json.dumps(reply()), extraction(values))
    a = StandardAgent(adapter=adapter, rules=rules)
    b = CaseSufficiencyAgent(adapter=adapter, rules=rules, classifier=FakeClassifier())
    message = "暴露2025-07-01，檢驗2025-10-14。"
    assert a.process_turn(message).error_code is None
    assert b.process_turn(message).error_code is None
    assert a.common_context == b.common_context == build_common_context(rules)
    assert a.common_context and all(len(item) <= 500 for item in a.common_context)
    b_input = json.loads(provider.calls[1]["input"])
    assert b_input["context"][:2] == list(a.common_context)
    assert all(item in provider.calls[0]["instructions"] for item in a.common_context)
    common = " ".join(a.common_context)
    for spec in rules["methods"].values():
        assert spec["name_zh"] in common and str(spec["upper_bound_days"]) in common
    assert all(token in common for token in ("PEP", "PrEP", "ART"))
    assert b_input["message"] == message
    assert b_input["known_attributes"] == {}
    assert set(b_input["category"]["fields"]) == set(FIELDS)
    assert all(call["model"] == "offline/shared-model" for call in provider.calls)


@pytest.mark.parametrize(("test_date", "method", "judgment"), [
    ("2025-08-04", "核酸檢驗（NAT）", "met"),
    ("2025-08-14", "靜脈血實驗室抗原／抗體檢驗", "not_met"),
    ("2025-10-14", None, "met"), ("2025-07-25", None, "not_met"),
])
def test_b_answers_when_sufficient_and_ignores_extractor_extra_question(rules, test_date, method, judgment):
    values = {"exposure_datetime": EXPOSURE, "test_date": test_date}
    if method is not None:
        values["test_method"] = method
    raw = extraction(values, question="請問檢驗結果？", question_field="test_result")
    agent, provider, classifier = make_b(rules, raw)
    result = agent.process_turn("，".join(values.values()))
    assert result.error_code is None
    assert result.response["judgment"] == judgment
    assert result.response["action"] == "answer" and result.response["requested_field"] is None
    assert agent.finished and len(provider.calls) == 1 and len(classifier.calls) == 1
    assert "test_result" not in agent.case_state.attributes
    if method is not None:
        assert agent.case_state.attributes["test_method"].value in {"nat", "lab_ag_ab"}


def test_b_clarifies_then_uses_the_same_case_without_reclassification(rules):
    initial = {"exposure_datetime": EXPOSURE, "test_date": "2025-08-22"}
    agent, provider, classifier = make_b(
        rules, extraction(initial), extraction({"test_method": "抗體檢驗"}), case_id="synthetic-one",
    )
    first = agent.process_turn("暴露2025-07-01，檢驗2025-08-22。")
    state_before = agent.case_state
    assert first.response["judgment"] == "undetermined"
    assert first.response["requested_field"] == "test_method"
    second = agent.process_turn("使用抗體檢驗。")
    assert second.error_code is None and second.response["judgment"] == "not_met"
    assert len(classifier.calls) == 1 and len(provider.calls) == 2
    assert agent.case_state.case_id == "synthetic-one"
    assert "test_method" not in state_before.attributes
    assert agent.case_state.attributes["test_method"].value == "antibody"
    assert json.loads(provider.calls[1]["input"])["known_attributes"] == initial
    assert agent.classification_threshold == classifier.threshold
    assert agent.registry_version == load_category_registry().version


def test_b_uses_real_classifier_registry_and_extractor_with_fake_encoder(rules):
    class Encoder:
        model_id, revision = "fake/encoder", "offline"

        def __init__(self):
            self.calls = []
            self.window_texts = set(next(item for item in load_intake_prototype_catalog() if item.category_id == "window_period").prototypes)

        def encode(self, texts):
            self.calls.append(tuple(texts))
            return [[1.0, 0.0] if text in self.window_texts or text == "暴露2025-07-01。" else [0.0, 1.0] for text in texts]

    registry = load_category_registry()
    encoder = Encoder()
    classifier = IntakeQuestionClassifier(encoder, registry=registry, prototypes=load_intake_prototype_catalog(), threshold=0.7)
    agent, provider, _ = make_b(rules, extraction({"exposure_datetime": EXPOSURE}), classifier=classifier, registry=registry)
    result = agent.process_turn("暴露2025-07-01。")
    assert result.classification.top1_category_id == "window_period"
    assert result.classification.top1_similarity == pytest.approx(1.0)
    assert result.response["requested_field"] == "test_date"
    assert len(encoder.calls) == 2 and len(provider.calls) == 1


@pytest.mark.parametrize("kind", ["unknown", "other", "registry"])
def test_b_records_classification_mismatch_before_any_extraction(rules, kind):
    classifier = FakeClassifier()
    updates = {"is_unknown": True} if kind == "unknown" else (
        {"top1_category_id": "testing_services"} if kind == "other" else {"catalog_version": "different-registry"}
    )
    classifier.result = replace(classifier.result, **updates)
    agent, provider, _ = make_b(rules, classifier=classifier)
    result = agent.process_turn("暴露2025-07-01。")
    assert result.error_code == ("classification_error" if kind == "registry" else "classification_mismatch")
    assert result.response is None and not provider.calls and agent.finished
    if kind != "registry":
        assert result.classification == classifier.result
    assert not agent.case_state.attributes


def test_b_records_classifier_failure_without_calling_provider(rules):
    agent, provider, _ = make_b(rules, classifier=FakeClassifier(RuntimeError("encoder failed")))
    result = agent.process_turn("暴露2025-07-01。")
    assert result.error_code == "classification_error" and result.response is None
    assert not provider.calls and agent.finished


@pytest.mark.parametrize("kind", ["malformed", "wrong_type", "ungrounded", "api", "policy"])
def test_b_failures_are_recorded_and_do_not_publish_partial_state(rules, kind):
    first = extraction({"exposure_datetime": EXPOSURE})
    outputs = {
        "malformed": "{}",
        "wrong_type": extraction({"test_date": 20250822}, evidence={"test_date": "20250822"}),
        "ungrounded": extraction({"test_date": "2025-08-22"}, evidence={"test_date": "prior hidden text"}),
        "api": TimeoutError("offline timeout"),
        "policy": extraction({"test_date": "2025-02-30"}),
    }
    agent, _, _ = make_b(rules, first, outputs[kind])
    agent.process_turn("暴露2025-07-01。")
    before = agent.case_state
    result = agent.process_turn("檢驗2025-08-22，20250822，2025-02-30。")
    assert result.error_code == {"api": "api_error", "policy": "policy_error"}.get(kind, "extraction_error")
    assert result.response is None and agent.finished and agent.case_state is before
    assert "test_date" not in agent.case_state.attributes
    assert result.raw_response == (None if kind == "api" else outputs[kind])


def test_b_rejects_prior_turn_evidence_and_preserves_initial_state(rules):
    first = extraction({"exposure_datetime": EXPOSURE, "test_date": "2025-08-22"})
    second = extraction({"test_method": "核酸檢驗（NAT）"})
    agent, _, _ = make_b(rules, first, second)
    agent.process_turn("暴露2025-07-01，檢驗2025-08-22。核酸檢驗（NAT）是什麼？")
    before = agent.case_state
    result = agent.process_turn("沒有提供這項資訊。")
    assert result.error_code == "extraction_error" and agent.case_state is before
    assert "test_method" not in before.attributes
    assert result.raw_response == second


def test_b_conflicting_update_is_atomic_and_does_not_replace_known_value(rules):
    agent, _, _ = make_b(rules, extraction({"test_date": "2025-08-22"}), extraction({
        "exposure_datetime": EXPOSURE, "test_date": "2025-08-23",
    }))
    agent.process_turn("檢驗2025-08-22。")
    before = agent.case_state
    result = agent.process_turn("暴露2025-07-01，檢驗改為2025-08-23。")
    assert result.error_code == "state_conflict" and result.response is None
    assert agent.case_state is before and agent.case_state.attributes["test_date"].value == "2025-08-22"
    assert "exposure_datetime" not in agent.case_state.attributes


def test_b_capture_preserves_provider_metadata_callback_and_original_text(rules):
    raw = extraction({"exposure_datetime": EXPOSURE})
    provider = ScriptedResponses([raw])
    metadata = []
    adapter = OpenAIResponsesAdapter(
        client=SimpleNamespace(responses=provider), model="offline/shared-model",
        max_retries=0, on_response=metadata.append,
    )
    agent = CaseSufficiencyAgent(adapter=adapter, rules=rules, classifier=FakeClassifier())
    result = agent.process_turn("暴露2025-07-01。")
    assert result.raw_response == raw and '"evidence"' in result.raw_response
    assert len(metadata) == 1 and metadata[0].model == "offline/shared-model"
    assert metadata[0].latency_ms >= 0 and metadata[0].error_type is None


def test_b_instances_never_share_case_state_or_history(rules):
    first, _, _ = make_b(rules, extraction({"exposure_datetime": EXPOSURE}), case_id="case-first")
    second, provider, _ = make_b(rules, extraction({"test_date": "2025-10-14"}), case_id="case-second")
    first.process_turn("暴露2025-07-01。")
    result = second.process_turn("檢驗2025-10-14。")
    assert result.response["requested_field"] == "exposure_datetime"
    assert not first.finished and not second.finished
    assert set(first.case_state.attributes) == {"exposure_datetime"}
    assert set(second.case_state.attributes) == {"test_date"}
    assert json.loads(provider.calls[0]["input"])["known_attributes"] == {}
    assert EXPOSURE not in provider.calls[0]["input"]


@pytest.mark.parametrize(("output", "error"), [("{}", "response_error"), (TimeoutError("offline timeout"), "api_error")])
def test_a_preserves_invalid_output_and_records_failure_instead_of_fabricating_reply(rules, output, error):
    adapter, _ = adapter_for(output)
    agent = StandardAgent(adapter=adapter, rules=rules)
    result = agent.process_turn("僅提供2025-07-01。")
    assert result.error_code == error and result.response is None and agent.finished
    assert result.raw_response == (output if isinstance(output, str) else None)
    assert agent.turns == (result,)


@pytest.mark.parametrize("kind", ["a_answer", "a_abstain", "a_error", "b_answer", "b_error"])
def test_finished_agents_reject_further_turns_without_mutation(rules, kind):
    if kind.startswith("a"):
        output = "{}" if kind == "a_error" else json.dumps(reply("undetermined", "abstain") if kind == "a_abstain" else reply())
        adapter, provider = adapter_for(output)
        agent = StandardAgent(adapter=adapter, rules=rules)
    else:
        output = "{}" if kind == "b_error" else extraction({"exposure_datetime": EXPOSURE, "test_date": "2025-10-14"})
        agent, provider, _ = make_b(rules, output)
    agent.process_turn("暴露2025-07-01，檢驗2025-10-14。")
    turns, history, count = agent.turns, agent.history, len(provider.calls)
    with pytest.raises(ValueError):
        agent.process_turn("新訊息。")
    assert agent.turns == turns and agent.history == history and len(provider.calls) == count


@pytest.mark.parametrize("message", [None, "", " \t", {}, 12])
@pytest.mark.parametrize("kind", ["a", "b"])
def test_invalid_input_is_rejected_before_calls_or_history(rules, kind, message):
    if kind == "a":
        adapter, provider = adapter_for()
        agent = StandardAgent(adapter=adapter, rules=rules)
    else:
        agent, provider, _ = make_b(rules)
    with pytest.raises(ValueError):
        agent.process_turn(message)
    assert not provider.calls and not agent.turns and not agent.history and not agent.finished
