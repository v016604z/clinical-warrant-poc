import json
import hashlib
from dataclasses import replace
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, ValidationError

from clinical_warrant.modules.interview.application.agents import MockInterviewAgent, PROMPT_VERSION, prompt_digest
from clinical_warrant.modules.context_intake.infrastructure.openai_adapter import OpenAIResponsesAdapter
from clinical_warrant.modules.interview.infrastructure.model_agent import ModelInterviewAgent, validate_strict_schema
from clinical_warrant.shared.domain.interview_contracts import EndReason, Group, Message, RunConfig, VisibleContext


def wire_fixture(raw, request):
    """Translate old semantic test fixtures to the current typed-ID wire shape."""
    if "Evidence transport version" not in request.get("instructions", ""):
        return raw
    try:
        value = json.loads(raw)
        visible = json.loads(request["input"])
        visible = visible.get("visible_context", visible)
        ctx = VisibleContext(
            session_id=visible["session_id"], initial_metadata=visible.get("initial_metadata", {}),
            messages=tuple(Message(m["turn_id"], visible["session_id"], m.get("sequence", index + 1),
                                   m["role"], m["text"], m.get("round_index", 0), "2026-12-08T00:00:00+08:00")
                            for index, m in enumerate(visible.get("messages", []))),
            task_policy=visible.get("task_policy", {}), knowledge_bundle=visible.get("knowledge_bundle", {}),
            time_anchor=visible.get("time_anchor", "2026-12-08T00:00:00+08:00"),
        )
        snapshot = ModelInterviewAgent._catalogue_snapshot(ctx)
        source_by_origin = {(source["kind"], source["origin_source_id"], source["version"]): source["source_id"]
                            for source in snapshot["source_by_id"].values()}

        def map_source(ref):
            if not isinstance(ref, dict) or "source_index" in ref or set(ref) == {"source_id"}:
                return ref
            key = (ref.get("kind"), ref.get("source_id"), ref.get("version"))
            source_id = source_by_origin.get(key)
            source = snapshot["source_by_id"].get(source_id) if source_id else None
            if source and isinstance(ref.get("quote"), str) and ref["quote"] in source["quote"]:
                return {"source_id": source_id}
            return ref

        def map_event(ref):
            if not isinstance(ref, dict) or "event_index" in ref or set(ref) == {"event_id"}:
                return ref
            if not {"turn_id", "quote"} <= set(ref):
                return ref
            source_id = source_by_origin.get(("dialogue", ref["turn_id"], None))
            message = next((message for message in ctx.messages if message.turn_id == ref["turn_id"]), None)
            if source_id and message and ref["quote"] in message.text:
                start = message.text.index(ref["quote"])
                return {"source_id": source_id, "start": start, "end": start + len(ref["quote"])}
            return ref

        for item in value.get("fact_updates", []):
            if not isinstance(item, dict):
                continue
            original_refs = item.get("source_refs", [])
            mapped_refs = [map_source(ref) for ref in original_refs]
            item["source_refs"] = mapped_refs
            item["event_ref"] = map_event(item.get("event_ref"))
            time_text = item.get("time_text")
            if isinstance(time_text, str) and time_text:
                dialogue = next((ref for ref in original_refs if isinstance(ref, dict)
                                 and ref.get("kind") == "dialogue" and ref.get("source_id")
                                 and time_text in ref.get("quote", "")), None)
                if dialogue:
                    source_id = source_by_origin.get(("dialogue", dialogue["source_id"], None))
                    match = next((timing for timing in snapshot["times"]
                                  if timing["source_id"] == source_id and timing["text"] == time_text), None)
                    if match:
                        item["time_text"] = {"time_id": match["time_id"]}
                    else:
                        message = next(m for m in ctx.messages if m.turn_id == dialogue["source_id"])
                        start = message.text.index(time_text)
                        item["time_text"] = {"source_id": source_id, "start": start, "end": start + len(time_text)}
        summary = value.get("summary_claims")
        if isinstance(summary, dict):
            for claims in summary.values():
                for claim in claims:
                    claim["source_refs"] = [map_source(ref) for ref in claim.get("source_refs", [])]
        for key in ("question_units", "education_claims"):
            for item in value.get(key, []):
                item["event_ref"] = map_event(item.get("event_ref"))
                if key == "education_claims":
                    item["source_refs"] = [map_source(ref) for ref in item.get("source_refs", [])]
        for item in value.get("handoff_items", []):
            item["source_refs"] = [map_source(ref) for ref in item.get("source_refs", [])]
        return json.dumps(value, ensure_ascii=False)
    except (KeyError, TypeError, ValueError, StopIteration):
        return raw


class FakeAdapter:
    def __init__(self, outputs, metadata=None):
        self.outputs = list(outputs)
        self.calls = []
        self.returned_outputs = []
        self.metadata = metadata

    def create_structured_response(self, **kwargs):
        self.calls.append(kwargs)
        value = self.outputs.pop(0)
        if isinstance(value, Exception):
            raise value
        if self.metadata is not None:
            self.metadata.append(SimpleNamespace(input_tokens=10, output_tokens=4, total_tokens=14,
                                                 latency_ms=12.5, response_id=f"resp-{len(self.calls)}"))
        value = wire_fixture(value, kwargs)
        self.returned_outputs.append(value)
        return value


def context(*, messages=None, policy=None, bundle=None):
    return VisibleContext(
        session_id="session-1",
        initial_metadata={"anonymous_id": "anon-1", "self_gender": "未提供", "version": "meta-v1",
                          "hidden_profile": {"secret": "do-not-send"}},
        messages=tuple(messages or (Message("turn-1", "session-1", 1, "user", "我借相機，日期忘了。", 1,
                                            "2026-12-08T00:00:00+08:00"),)),
        task_policy=policy or {"required_fields": ["item", "date"], "reveal_ledger": ["secret"]},
        knowledge_bundle=bundle or {"sources": [], "reference_labels": {"secret": "do-not-send"}},
        time_anchor="2026-12-08T00:00:00+08:00",
    )


def output_json(**overrides):
    value = {"patient_message": "收到。", "question_units": [], "education_claims": [],
             "handoff_items": [], "end_request": False, "end_reason": None}
    value.update(overrides)
    return json.dumps(value, ensure_ascii=False)


SUMMARY_SECTIONS = ("basic_data", "main_needs", "known_facts", "education",
                    "information_status", "handoff", "end_reason")


def summary_payload(rows):
    sections = {section: [] for section in SUMMARY_SECTIONS}
    for row in rows:
        item = dict(row)
        section = item.pop("section")
        sections[section].append(item)
    return {"summary_claims": sections}


def fact_json(*, status="known", value="相機", source_refs=None, event_ref=None):
    return json.dumps({"fact_updates": [{
        "field_key": "item", "event_ref": event_ref, "status": status, "value": value,
        "source_refs": source_refs or [], "correction": False, "time_text": None,
        "time_precision": None, "reason": None,
    }]}, ensure_ascii=False)


def fact_item_branch(schema, *, has_time_text):
    item = schema["properties"]["fact_updates"]["items"]
    return next(branch for branch in item["anyOf"]
                if (branch["properties"]["time_text"].get("type") != "null") is has_time_text)


def test_a_and_a_plus_keep_original_response_and_skip_b_extraction():
    raw = output_json(patient_message="原始模型回覆。")
    for group in (Group.A, Group.A_PLUS):
        adapter = FakeAdapter([raw])
        agent = ModelInterviewAgent(group, adapter=adapter, config=RunConfig(model="fake"))
        result = agent.respond(context())
        assert result.patient_message == "原始模型回覆。"
        assert result.raw_output == raw
        assert [call["schema_name"] for call in adapter.calls] == ["interview_respond"]
        if group is Group.A_PLUS:
            assert "個案資訊充分性" in adapter.calls[0]["instructions"]
            assert "規則適用性" in adapter.calls[0]["instructions"]
            assert "回應範圍" in adapter.calls[0]["instructions"]
        else:
            assert "個案資訊充分性" not in adapter.calls[0]["instructions"]
        assert agent.prompt_version == ("interview-prompts.v5" if group is Group.B else "interview-prompts.v4")
        assert len(agent.prompts_digest) == 64 == len(prompt_digest(group))


@pytest.mark.parametrize(("group", "expected_digest", "expected_instructions_sha"), [
    (Group.A, "e1a46a2c17960c847a322a7a48de143c336b1942dd997ea56fabeead20db046a",
     "541dffa1c18bd77358780c9b63b29f3b64d3a8f4ecba4fafbaa1ca14bcf26e4b"),
    (Group.A_PLUS, "2cabdfa4bd9338fb7378f187239b058e266fc7256683f8384f439fef99f430c0",
     "8008552cc9df5bdae6a9e8bb86c839948feeddcea756c0c0691407a596c9fe84"),
])
def test_a_groups_keep_baseline_prompt_version_digest_and_full_instructions(
    group, expected_digest, expected_instructions_sha,
):
    agent = ModelInterviewAgent(group, adapter=FakeAdapter([output_json()]), config=RunConfig(model="fake"))
    instructions = agent._instructions(context())
    assert agent.prompt_version == "interview-prompts.v4"
    assert agent.prompts_digest == expected_digest
    assert hashlib.sha256(instructions.encode("utf-8")).hexdigest() == expected_instructions_sha


def test_model_agent_usage_record_keeps_safe_adapter_diagnostics_and_tokens():
    class APIError(Exception):
        pass

    class APIStatusError(APIError):
        status_code = 429
        code = "insufficient_quota"
        param = "text.format.schema"
        request_id = "req_test123"

        def __init__(self):
            super().__init__("SECRET_SENTINEL response body and Authorization header")

    class Responses:
        def create(self, **_kwargs):
            raise APIStatusError()

    metadata = []
    adapter = OpenAIResponsesAdapter(
        client=SimpleNamespace(responses=Responses()), on_response=metadata.append,
    )
    result = ModelInterviewAgent(
        Group.A, adapter=adapter, config=RunConfig(model="fake"),
        metadata_provider=lambda: metadata[-1] if metadata else None,
    ).respond(context())

    assert len(result.usage_records) == 1
    record = result.usage_records[0]
    assert record.error == "OpenAIAdapterError (provider=APIStatusError, status=429, code=insufficient_quota, param=text.format.schema, request_id=req_test123)"
    assert record.provider_error_type == "APIStatusError"
    assert record.provider_status == 429
    assert record.provider_code == "insufficient_quota"
    assert record.provider_param == "text.format.schema"
    assert record.provider_request_id == "req_test123"
    assert "SECRET_SENTINEL" not in record.error
    assert record.input_tokens is None and record.output_tokens is None


def test_generic_adapter_exception_remains_type_only():
    class FailingAdapter:
        def create_structured_response(self, **_kwargs):
            raise ValueError("SECRET_SENTINEL do not record")

    result = ModelInterviewAgent(Group.A, adapter=FailingAdapter(), config=RunConfig(model="fake")).respond(context())
    assert len(result.usage_records) == 1
    assert result.usage_records[0].error == "ValueError"
    assert "SECRET_SENTINEL" not in result.usage_records[0].error


def test_model_agent_usage_record_keeps_incomplete_response_usage():
    response = SimpleNamespace(
        output_text="", status="incomplete", incomplete_details=SimpleNamespace(reason="max_output_tokens"),
        usage=SimpleNamespace(input_tokens=13, output_tokens=4, total_tokens=17),
        model="fake", id="resp-incomplete",
    )

    class Responses:
        def create(self, **_kwargs):
            return response

    metadata = []
    adapter = OpenAIResponsesAdapter(
        client=SimpleNamespace(responses=Responses()), on_response=metadata.append,
    )
    result = ModelInterviewAgent(
        Group.A, adapter=adapter, config=RunConfig(model="fake"),
        metadata_provider=lambda: metadata[-1] if metadata else None,
    ).respond(context())

    record = result.usage_records[0]
    assert record.error == "OpenAIAdapterError (response_status=incomplete, incomplete_reason=max_output_tokens)"
    assert (record.input_tokens, record.output_tokens, record.total_tokens) == (13, 4, 17)
    assert record.response_status == "incomplete"
    assert record.incomplete_reason == "max_output_tokens"


def test_a_summary_does_not_apply_b_source_semantic_validation():
    sections = ["basic_data", "main_needs", "known_facts", "education", "information_status", "handoff", "end_reason"]
    raw = json.dumps(summary_payload([{
        "claim_id": f"c-{section}", "section": section, "text": "原始模型摘要。",
        "source_refs": [{"kind": "dialogue", "source_id": "model-claimed-id", "quote": "不是實際原句", "version": None}],
    } for section in sections]), ensure_ascii=False)
    agent = ModelInterviewAgent(Group.A, adapter=FakeAdapter([raw]), config=RunConfig(model="fake"))
    result = agent.finalize(context(), "participant_stop")
    assert result.raw_output == raw
    assert result.end_reason == "participant_stop"
    assert len(result.summary_claims) == 7


def test_b_summary_schema_pairs_visible_metadata_field_version_and_quote():
    sections = ["basic_data", "main_needs", "known_facts", "education", "information_status", "handoff", "end_reason"]
    bundle = {"sources": [{"id": "guide-1", "version": "guide-v1", "text": "Public guidance excerpt."}],
              "reference_labels": {"private-sentinel": "never send"}}
    ctx = context(bundle=bundle)
    rows = [{"claim_id": f"c-{section}", "section": section, "text": "summary", "source_refs": []}
            for section in sections]
    rows[0]["source_refs"] = [{"kind": "initial_metadata", "source_id": "anonymous_id",
                                "quote": "anon-1", "version": "meta-v1"}]
    rows[1]["source_refs"] = [{"kind": "dialogue", "source_id": "turn-1",
                                "quote": ctx.messages[0].text, "version": None}]
    rows[2]["source_refs"] = [{"kind": "reference", "source_id": "guide-1",
                                "quote": "guidance excerpt", "version": "guide-v1"}]
    for index in (3, 4, 5):
        rows[index]["source_refs"] = [{"kind": "dialogue", "source_id": "turn-1",
                                       "quote": ctx.messages[0].text, "version": None}]
    raw = json.dumps(summary_payload(rows), ensure_ascii=False)
    adapter = FakeAdapter([raw])
    agent = ModelInterviewAgent(Group.B, adapter=adapter, config=RunConfig(model="fake"))
    result = agent.finalize(ctx, "participant_stop")

    schema = adapter.calls[0]["schema"]
    Draft202012Validator.check_schema(schema)
    indexed = json.loads(adapter.returned_outputs[0])
    Draft202012Validator(schema).validate(indexed)
    assert len(agent._summary_claims(indexed, ctx)) == 7
    assert result.end_reason == "participant_stop"
    assert len(result.summary_claims) == 7
    assert "private-sentinel" not in adapter.calls[0]["instructions"]
    assert "never send" not in adapter.calls[0]["input"]
    wrong_id = json.loads(raw)
    wrong_id = json.loads(adapter.returned_outputs[0])
    wrong_id["summary_claims"]["basic_data"][0]["source_refs"][0]["source_id"] = "SRC_unknown"
    with pytest.raises(ValueError, match="invalid or mistyped source id"):
        agent._summary_claims(wrong_id, ctx)
    assert "source_id identifies a source" in adapter.calls[0]["instructions"]


def test_b_fact_schema_limits_sources_to_public_visible_catalogue():
    ctx = context(bundle={"sources": [{"id": "guide-1", "version": "guide-v1",
                                       "text": "Public guidance excerpt."}],
                           "hidden_profile": {"secret": "never send"}})
    adapter = FakeAdapter([fact_json()])
    ModelInterviewAgent(Group.B, adapter=adapter, config=RunConfig(model="fake"),
                        knowledge_bundle=ctx.knowledge_bundle).respond(ctx)
    schema = adapter.calls[0]["schema"]
    Draft202012Validator.check_schema(schema)
    ref_schema = ModelInterviewAgent._local_source_schema(ctx)
    valid = {"kind": "initial_metadata", "source_id": "anonymous_id", "quote": "anon-1", "version": "meta-v1"}
    Draft202012Validator(ref_schema).validate(valid)
    for invalid in (
        {**valid, "source_id": "hidden_profile"},
        {**valid, "source_id": "version"},
        {"kind": "reference", "source_id": "guide-1", "quote": "Public guidance excerpt.", "version": "wrong-v"},
        {"kind": "dialogue", "source_id": "invented-turn", "quote": "text", "version": None},
    ):
        with pytest.raises(ValidationError):
            Draft202012Validator(ref_schema).validate(invalid)
    assert "hidden_profile" not in json.dumps(ref_schema)


def test_b_local_metadata_source_allowlist_rejects_version_key():
    agent = ModelInterviewAgent(Group.B, adapter=FakeAdapter([]), config=RunConfig(model="fake"))
    with pytest.raises(ValueError, match="initial_metadata source field is not visible"):
        agent._source_ref({"kind": "initial_metadata", "source_id": "version",
                           "quote": "meta-v1", "version": "meta-v1"}, context())
    for source_id, quote in (("anonymous_id", "anon-1"),
                             ("self_gender", context().initial_metadata["self_gender"])):
        assert agent._source_ref({"kind": "initial_metadata", "source_id": source_id,
                                  "quote": quote, "version": "meta-v1"}, context()).source_id == source_id


def test_b_summary_provider_schema_requires_refs_except_end_reason():
    ctx = context()
    schema = ModelInterviewAgent._summary_schema(ctx)
    Draft202012Validator.check_schema(schema)
    item_schema = schema["properties"]["summary_claims"]["properties"]["basic_data"]["items"]
    empty_citation = {"claim_id": "c", "text": "summary", "source_refs": []}
    with pytest.raises(ValidationError):
        Draft202012Validator(item_schema).validate(empty_citation)
    end_reason_schema = schema["properties"]["summary_claims"]["properties"]["end_reason"]["items"]
    Draft202012Validator(end_reason_schema).validate(empty_citation)


def test_non_b_summary_schema_does_not_add_b_citation_minimum():
    schema = ModelInterviewAgent._summary_schema()
    item_schema = schema["properties"]["summary_claims"]["properties"]["basic_data"]["items"]
    Draft202012Validator(item_schema).validate({"claim_id": "c", "text": "summary", "source_refs": []})


def test_summary_fixed_section_wire_schema_projects_to_existing_claim_dtos():
    schema = ModelInterviewAgent._summary_schema()
    section_schema = schema["properties"]["summary_claims"]
    assert tuple(section_schema["required"]) == SUMMARY_SECTIONS
    assert set(section_schema["properties"]) == set(SUMMARY_SECTIONS)
    for group in (Group.A, Group.A_PLUS, Group.B):
        group_schema = ModelInterviewAgent._summary_schema(context() if group is Group.B else None)
        group_sections = group_schema["properties"]["summary_claims"]
        assert tuple(group_sections["required"]) == SUMMARY_SECTIONS
        assert set(group_sections["properties"]) == set(SUMMARY_SECTIONS)
    validator = Draft202012Validator(schema)
    rows = [{"claim_id": f"c-{section}", "section": section, "text": f"text-{section}",
             "source_refs": []} for section in SUMMARY_SECTIONS]
    payload = summary_payload(rows)
    validator.validate(payload)
    agent = ModelInterviewAgent(Group.A, adapter=FakeAdapter([]), config=RunConfig(model="fake"))
    projected = agent._summary_claims(payload, context())
    assert tuple(claim.section for claim in projected) == SUMMARY_SECTIONS
    assert tuple(claim.claim_id for claim in projected) == tuple(f"c-{s}" for s in SUMMARY_SECTIONS)

    for invalid in (
        {"summary_claims": {key: value for key, value in payload["summary_claims"].items()
                             if key != "handoff"}},
        {"summary_claims": {**payload["summary_claims"], "unexpected": []}},
    ):
        with pytest.raises(ValidationError):
            validator.validate(invalid)
        with pytest.raises(ValueError, match="exactly the fixed section keys"):
            agent._summary_claims(invalid, context())

    duplicate = json.loads(json.dumps(payload))
    duplicate["summary_claims"]["basic_data"].append(duplicate["summary_claims"]["basic_data"][0])
    with pytest.raises(ValidationError):
        validator.validate(duplicate)
    with pytest.raises(ValueError, match="at most one claim"):
        agent._summary_claims(duplicate, context())

    empty_unknown = json.loads(json.dumps(payload))
    empty_unknown["summary_claims"]["known_facts"] = []
    validator.validate(empty_unknown)
    assert not any(c.section == "known_facts" for c in agent._summary_claims(empty_unknown, context()))


def test_non_b_summary_keeps_unverified_citation_policy_for_a_and_a_plus():
    raw = json.dumps(summary_payload([{
        "claim_id": f"c-{section}", "section": section, "text": "summary",
        "source_refs": [{"kind": "dialogue", "source_id": "model-claimed-id",
                         "quote": "unverified quote", "version": None}],
    } for section in SUMMARY_SECTIONS]), ensure_ascii=False)
    for group in (Group.A, Group.A_PLUS):
        result = ModelInterviewAgent(group, adapter=FakeAdapter([raw]),
                                     config=RunConfig(model="fake")).finalize(context(), "participant_stop")
        assert result.end_reason == "participant_stop"
        assert len(result.summary_claims) == len(SUMMARY_SECTIONS)


def test_known_fact_time_precision_schema_requires_an_explicit_supported_precision():
    schema = ModelInterviewAgent._fact_schema(context())
    precision_schema = fact_item_branch(schema, has_time_text=True)["properties"]["time_precision"]
    validator = Draft202012Validator(precision_schema)
    assert precision_schema["enum"] == ["year", "month", "day", "relative", "unknown", "datetime"]
    for precision in ("year", "month", "day", "relative", "unknown", "datetime"):
        validator.validate(precision)
    for precision in (None, "century", "approximate", ""):
        with pytest.raises(ValidationError):
            validator.validate(precision)


def test_public_output_schema_has_shared_conservative_bounds_and_keeps_quotes_exact():
    schema = ModelInterviewAgent._output_schema()
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    value = json.loads(output_json(patient_message="x" * 600,
                        question_units=[{"text": "q" * 240, "target": "t" * 256,
                                         "event_ref": {"turn_id": "t" * 128, "quote": "source"}}]))
    value["education_claims"] = [{"claim_id": "c" * 128, "text": "e" * 240,
                                  "source_refs": [{"kind": "dialogue", "source_id": "d" * 128,
                                                  "quote": "q" * 10000, "version": None}],
                                  "conditions": ["c" * 256], "rule_id": None,
                                  "rule_version": None, "event_ref": None}]
    value["handoff_items"] = [{"item_id": "h" * 128, "text": "h" * 240,
                               "reason": "r" * 256, "source_refs": []}]
    validator.validate(value)
    assert schema["properties"]["patient_message"]["maxLength"] == 600
    for field in ("question_units", "education_claims", "handoff_items"):
        assert schema["properties"][field]["maxItems"] == 12
    invalid = json.loads(json.dumps(value))
    invalid["patient_message"] += "x"
    with pytest.raises(ValidationError):
        validator.validate(invalid)
    invalid = json.loads(json.dumps(value))
    invalid["question_units"] *= 13
    with pytest.raises(ValidationError):
        validator.validate(invalid)
    invalid = json.loads(json.dumps(value))
    invalid["education_claims"][0]["text"] += "x"
    with pytest.raises(ValidationError):
        validator.validate(invalid)
    invalid = json.loads(json.dumps(value))
    invalid["education_claims"][0]["conditions"][0] += "x"
    with pytest.raises(ValidationError):
        validator.validate(invalid)
    invalid_mutations = (
        lambda item: item["question_units"][0].update(target="t" * 257),
        lambda item: item["question_units"][0]["event_ref"].update(turn_id="t" * 129),
        lambda item: item["education_claims"][0].update(claim_id="c" * 129),
        lambda item: item["education_claims"][0]["source_refs"][0].update(source_id="d" * 129),
        lambda item: item["education_claims"][0].update(rule_id="r" * 129),
        lambda item: item["handoff_items"][0].update(item_id="h" * 129),
        lambda item: item["handoff_items"][0].update(reason="r" * 257),
    )
    for mutate in invalid_mutations:
        invalid = json.loads(json.dumps(value))
        mutate(invalid)
        with pytest.raises(ValidationError):
            validator.validate(invalid)
    summary = ModelInterviewAgent._summary_schema()["properties"]["summary_claims"]["properties"]["basic_data"]
    assert summary["maxItems"] == 1
    assert "maxLength" not in summary["items"]["properties"]["source_refs"]["items"]["properties"]["quote"]


def test_public_output_schema_restricts_end_reason_to_supported_values_and_null():
    schema = ModelInterviewAgent._output_schema()
    validator = Draft202012Validator(schema)
    value = json.loads(output_json())
    assert schema["properties"]["end_reason"]["enum"] == [reason.value for reason in EndReason] + [None]
    validator.validate(value)  # end_reason=None stays valid
    for reason in EndReason:
        validator.validate({**value, "end_reason": reason.value})
    with pytest.raises(ValidationError):
        validator.validate({**value, "end_reason": "unsupported_reason"})


def test_b_metadata_source_schema_allows_only_exact_nonempty_visible_values():
    ctx = context()
    fact_schema = ModelInterviewAgent._fact_schema(ctx, local_sources=True)
    refs_schema = fact_item_branch(fact_schema, has_time_text=False)["properties"]["source_refs"]["items"]
    branches = refs_schema["anyOf"]
    metadata_branches = [branch for branch in branches
                         if branch["properties"]["kind"].get("enum") == ["initial_metadata"]]
    anonymous_branch = next(branch for branch in metadata_branches
                            if branch["properties"]["source_id"].get("enum") == ["anonymous_id"])
    assert anonymous_branch["properties"]["quote"]["enum"] == ["anon-1"]
    assert anonymous_branch["properties"]["version"]["enum"] == ["meta-v1"]
    Draft202012Validator(refs_schema).validate({"kind": "initial_metadata", "source_id": "anonymous_id",
                                                "quote": "anon-1", "version": "meta-v1"})
    for quote in ("anon", "translated-identifier", "meta-v1"):
        with pytest.raises(ValidationError):
            Draft202012Validator(refs_schema).validate({"kind": "initial_metadata", "source_id": "anonymous_id",
                                                        "quote": quote, "version": "meta-v1"})
    summary_schema = ModelInterviewAgent._summary_schema(ctx, local_sources=True)
    summary_refs = summary_schema["properties"]["summary_claims"]["properties"]["basic_data"]["items"]["properties"]["source_refs"]["items"]
    assert summary_refs == refs_schema

    empty_metadata = replace(ctx, initial_metadata={"anonymous_id": "", "self_gender": None,
                                                     "version": "meta-v1", "other": "not public"})
    empty_refs_schema = ModelInterviewAgent._local_source_schema(empty_metadata)
    assert not any(branch["properties"]["kind"].get("enum") == ["initial_metadata"]
                   for branch in empty_refs_schema["anyOf"])


def test_b_fact_schema_time_descriptions_preserve_literal_date_text():
    schema = ModelInterviewAgent._fact_schema(context())
    fact = fact_item_branch(schema, has_time_text=True)["properties"]
    assert 'source says "11/10"' in fact["time_text"]["description"]
    assert 'time_text to "11/10"' in fact["time_text"]["description"]
    assert "send value as null" in fact["value"]["description"]
    assert "do not add a year" in fact["time_text"]["description"]


def test_b_fact_time_transport_projects_only_validated_time_text_and_preserves_generic_states():
    ctx = context(messages=(Message("turn-time", "session-1", 1, "user", "日期是11/10", 1,
                                    "2026-12-08T00:00:00+08:00"),))
    source_ref = {"kind": "dialogue", "source_id": "turn-time", "quote": "日期是11/10", "version": None}
    schema = ModelInterviewAgent._fact_schema(ctx)
    local_schema = ModelInterviewAgent._fact_schema(ctx, local_sources=True)
    fact_item = local_schema["properties"]["fact_updates"]["items"]
    generic_branch = fact_item_branch(local_schema, has_time_text=False)
    temporal_branch = fact_item_branch(local_schema, has_time_text=True)
    generic = {"field_key": "item", "event_ref": None, "status": "known", "value": "相機",
               "source_refs": [source_ref], "correction": False, "time_text": None,
               "time_precision": None, "reason": None}
    temporal = {**generic, "field_key": "date", "value": None, "time_text": "11/10",
                "time_precision": "month"}
    Draft202012Validator(generic_branch).validate(generic)
    Draft202012Validator(temporal_branch).validate(temporal)
    Draft202012Validator(fact_item).validate(temporal)
    with pytest.raises(ValidationError):
        Draft202012Validator(fact_item).validate({**temporal, "value": "2026-11-10"})
    with pytest.raises(ValidationError):
        Draft202012Validator(fact_item).validate({**temporal, "time_text": ""})

    source_schema = ModelInterviewAgent._local_source_schema(ctx)
    Draft202012Validator(source_schema).validate(source_ref)
    with pytest.raises(ValidationError):
        Draft202012Validator(source_schema).validate({**source_ref, "quote": "11/10"})
    with pytest.raises(ValidationError):
        Draft202012Validator(source_schema).validate({**source_ref, "source_id": "other-turn"})

    raw_time = json.dumps({"fact_updates": [temporal]}, ensure_ascii=False)
    valid_adapter = FakeAdapter([raw_time, output_json(), output_json()])
    valid_result = ModelInterviewAgent(Group.B, adapter=valid_adapter,
                                       config=RunConfig(model="fake")).respond(ctx)
    assert valid_result.fact_updates[0].value == "11/10"
    assert valid_adapter.calls[0]["schema"] == schema
    assert valid_result.usage_records[0].raw_output == valid_adapter.returned_outputs[0]

    for bad_value in ("2026-11-10", "11/10"):
        bad_fact = {**temporal, "value": bad_value}
        result = ModelInterviewAgent(Group.B, adapter=FakeAdapter([
            json.dumps({"fact_updates": [bad_fact]}, ensure_ascii=False)]),
            config=RunConfig(model="fake")).respond(ctx)
        assert result.end_reason == "technical_failure"
        assert "require null transport value" in result.usage_records[0].parse_error

    no_source_text = {**temporal, "time_text": "12/10"}
    result = ModelInterviewAgent(Group.B, adapter=FakeAdapter([
        json.dumps({"fact_updates": [no_source_text]}, ensure_ascii=False)]),
        config=RunConfig(model="fake")).respond(ctx)
    assert result.end_reason == "technical_failure"
    assert "typed time_id or dialogue span" in result.usage_records[0].parse_error
    # The transport now rejects legacy literal strings first. Retain the
    # independent internal exact-substring guard after transport decoding.
    with pytest.raises(ValueError, match="exact substring"):
        ModelInterviewAgent(Group.B, adapter=FakeAdapter([]), config=RunConfig(model="fake"))._fact_updates(
            [no_source_text], ctx)

    unknown = {**generic, "status": "unknown", "value": None}
    unknown_result = ModelInterviewAgent(Group.B, adapter=FakeAdapter([
        json.dumps({"fact_updates": [unknown]}, ensure_ascii=False), output_json(), output_json()]),
        config=RunConfig(model="fake")).respond(ctx)
    assert unknown_result.fact_updates[0].value is None
    assert unknown_result.fact_updates[0].status.value == "unknown"


def test_b_extract_prompt_describes_time_transport_without_changing_a_prompts():
    adapter = FakeAdapter([json.dumps({"fact_updates": []}), output_json(), output_json()])
    agent = ModelInterviewAgent(Group.B, adapter=adapter, config=RunConfig(model="fake"))
    agent.respond(context())
    prompt = adapter.calls[0]["instructions"]
    assert "send value=null" in prompt
    assert "source says '11/10'" in prompt
    assert "parser derives the stored value" in prompt


@pytest.mark.parametrize("invalid_metadata", [False, True])
def test_model_agent_transfers_only_safe_output_shape_metadata(invalid_metadata):
    response_metadata = []
    fields = ({"reasoning_tokens": -1, "output_text_length": True,
               "output_text_prefix_category": "raw provider prefix", "output_type_counts": {
                   "message": 2, "vendor_private_type": 3, "reasoning": True, "refusal": -1}}
              if invalid_metadata else
              {"reasoning_tokens": 5, "output_text_length": 128, "output_text_prefix_category": "json_object",
               "output_type_counts": {"message": 1, "reasoning": 2}})

    class MetadataAdapter:
        def create_structured_response(self, **_kwargs):
            response_metadata.append(SimpleNamespace(
                input_tokens=10, output_tokens=4, total_tokens=14, latency_ms=3,
                model="fake", response_id="resp-shape",
                reasoning_tokens=fields["reasoning_tokens"], output_text_length=fields["output_text_length"],
                output_text_prefix_category=fields["output_text_prefix_category"],
                output_type_counts=fields["output_type_counts"],
            ))
            return "not JSON"

    result = ModelInterviewAgent(
        Group.A, adapter=MetadataAdapter(), config=RunConfig(model="fake"),
        metadata_provider=lambda: response_metadata[-1] if response_metadata else None,
    ).respond(context())
    record = result.usage_records[0]
    assert record.error == "JSONDecodeError"
    if invalid_metadata:
        assert record.reasoning_tokens is None
        assert record.output_text_length is None
        assert record.output_text_prefix_category is None
        assert record.output_type_counts == {"message": 2}
    else:
        assert (record.reasoning_tokens, record.output_text_length,
                record.output_text_prefix_category) == (5, 128, "json_object")
        assert record.output_type_counts == {"message": 1, "reasoning": 2}


def test_all_groups_use_bounded_public_output_schema_for_response_phase():
    for group, outputs in ((Group.A, [output_json()]), (Group.A_PLUS, [output_json()]),
                           (Group.B, [json.dumps({"fact_updates": []}), output_json(), output_json()])):
        adapter = FakeAdapter(outputs)
        ModelInterviewAgent(group, adapter=adapter, config=RunConfig(model="fake")).respond(context())
        public_calls = [call for call in adapter.calls if call["schema_name"] in {
            "interview_respond", "interview_generate", "interview_control"}]
        assert public_calls
        if group is Group.B:
            snapshot = ModelInterviewAgent._catalogue_snapshot(context())
            assert all(call["schema"] == ModelInterviewAgent._output_schema(snapshot=snapshot)
                       for call in public_calls)
        else:
            assert all(call["schema"] == ModelInterviewAgent._output_schema() for call in public_calls)


def test_b_summary_strict_validator_rejects_hidden_metadata_even_if_schema_is_bypassed():
    sections = ["basic_data", "main_needs", "known_facts", "education", "information_status", "handoff", "end_reason"]
    raw = json.dumps(summary_payload([{
        "claim_id": f"c-{section}", "section": section, "text": "summary",
        "source_refs": ([{"kind": "initial_metadata", "source_id": "hidden_profile",
                          "quote": "do-not-send", "version": "meta-v1"}] if section == "basic_data" else []),
    } for section in sections]), ensure_ascii=False)
    agent = ModelInterviewAgent(Group.B, adapter=FakeAdapter([raw]), config=RunConfig(model="fake"))
    result = agent.finalize(context(), "participant_stop")
    assert result.end_reason == "technical_failure"
    assert result.summary_claims == ()
    assert result.usage_records[0].parse_error == "source reference must contain only a typed source_id"


def test_b_summary_rejects_unknown_source_kind_even_with_valid_knowledge_reference():
    sections = ["basic_data", "main_needs", "known_facts", "education", "information_status", "handoff", "end_reason"]
    bundle = {"sources": [{"id": "guide-1", "version": "guide-v1", "text": "Public guidance excerpt."}]}
    ctx = context(bundle=bundle)
    rows = [{"claim_id": f"c-{section}", "section": section, "text": "summary",
             "source_refs": [{"kind": "dialogue", "source_id": "turn-1",
                              "quote": ctx.messages[0].text, "version": None}]}
            for section in sections]
    rows[0]["source_refs"] = [{"kind": "bogus", "source_id": "guide-1",
                                "quote": "Public guidance excerpt.", "version": "guide-v1"}]
    raw = json.dumps(summary_payload(rows), ensure_ascii=False)
    result = ModelInterviewAgent(Group.B, adapter=FakeAdapter([raw]), config=RunConfig(model="fake"),
                                 knowledge_bundle=bundle).finalize(ctx, "participant_stop")
    assert result.end_reason == "technical_failure"
    assert result.summary_claims == ()
    assert result.usage_records[0].parse_error == "source reference must contain only a typed source_id"


def test_b_summary_rejects_source_free_claims():
    sections = ["basic_data", "main_needs", "known_facts", "education", "information_status", "handoff", "end_reason"]
    raw = json.dumps(summary_payload([{
        "claim_id": f"c-{section}", "section": section, "text": "model assertion without evidence",
        "source_refs": [],
    } for section in sections]), ensure_ascii=False)
    result = ModelInterviewAgent(Group.B, adapter=FakeAdapter([raw]),
                                 config=RunConfig(model="fake")).finalize(context(), "participant_stop")
    assert result.end_reason == "technical_failure"
    assert result.summary_claims == ()
    assert result.usage_records[0].parse_error == "B summary claims require explicit visible evidence"


def test_b_checks_quote_unknown_evidence_and_event_source_match_before_generation():
    cases = [
        fact_json(source_refs=[{"kind": "dialogue", "source_id": "turn-1", "quote": "不存在的原句", "version": None}],
                  event_ref={"turn_id": "turn-1", "quote": "我借相機"}),
        fact_json(status="unknown", value=None, source_refs=[], event_ref=None),
    ]
    for index, raw in enumerate(cases):
        adapter = FakeAdapter([raw])
        agent = ModelInterviewAgent(Group.B, adapter=adapter, config=RunConfig(model="fake"))
        result = agent.respond(context())
        assert result.end_reason == "technical_failure"
        assert result.fact_updates == ()
        assert len(adapter.calls) == 1
        assert result.usage_records[0].raw_output == adapter.returned_outputs[0]
        assert result.usage_records[0].parse_error


def test_b_rebuilds_visible_reply_from_supported_sources_and_strips_private_context():
    bundle = {"sources": [{"id": "public-1", "version": "v1", "text": "Approved text for users.",
                            "allowed_uses": ["education"]}],
              "hidden_profile": {"secret": "never send"}}
    extracted = fact_json(source_refs=[{"kind": "dialogue", "source_id": "turn-1", "quote": "我借相機", "version": None}],
                          event_ref={"turn_id": "turn-1", "quote": "我借相機"})
    parsed_extract = json.loads(extracted)
    parsed_extract["fact_updates"][0]["source_refs"][0]["quote"] = context().messages[0].text
    extracted = json.dumps(parsed_extract, ensure_ascii=False)
    claim = {"claim_id": "c1", "text": "Approved text for users.",
             "source_refs": [{"kind": "reference", "source_id": "public-1", "quote": "Approved text for users.", "version": "v1"}],
             "conditions": [], "rule_id": None, "rule_version": None, "event_ref": None}
    question = {"text": "你還記得用途嗎？", "target": "purpose", "event_ref": None}
    draft = output_json(patient_message="UNSUPPORTED_PRIVATE_CLINICAL_ADVICE", question_units=[question],
                        education_claims=[claim], handoff_items=[])
    control = output_json(patient_message="UNSUPPORTED_CONTROL_TEXT", question_units=[question],
                          education_claims=[claim], handoff_items=[])
    adapter = FakeAdapter([extracted, draft, control])
    agent = ModelInterviewAgent(Group.B, adapter=adapter, config=RunConfig(model="fake"), knowledge_bundle=bundle)
    result = agent.respond(context(bundle=bundle))
    assert [call["schema_name"] for call in adapter.calls] == ["interview_extract", "interview_generate", "interview_control"]
    assert result.patient_message == "Approved text for users.\n你還記得用途嗎？"
    assert "UNSUPPORTED" not in result.patient_message
    assert result.pre_control_output == adapter.returned_outputs[1]
    assert result.raw_output == adapter.returned_outputs[2]
    assert result.fact_updates[0].event_id
    assert "never send" not in adapter.calls[0]["input"]
    assert "secret" not in adapter.calls[0]["input"]
    assert len(result.usage_records) == 3


def test_b_drops_unsourced_education_and_never_returns_candidate_message():
    extracted = json.dumps({"fact_updates": []})
    candidate = output_json(patient_message="可自行使用某醫療措施。", education_claims=[{
        "claim_id": "c1", "text": "可自行使用某醫療措施。", "source_refs": [], "conditions": [],
        "rule_id": None, "rule_version": None, "event_ref": None,
    }])
    adapter = FakeAdapter([extracted, candidate, candidate])
    agent = ModelInterviewAgent(Group.B, adapter=adapter, config=RunConfig(model="fake"))
    result = agent.respond(context())
    assert "可自行使用" not in result.patient_message
    assert result.education_claims == ()
    assert result.patient_message == "我目前沒有足夠的公開來源回答這部分，會列為待人工確認。"


def test_b_rule_evaluation_blocks_missing_same_event_fact_and_records_diagnostics():
    messages = context().messages + (Message("turn-2", "session-1", 2, "user", "日期忘記了。", 2,
                                              "2026-12-08T00:00:01+08:00"),)
    event = {"turn_id": "turn-1", "quote": "我借相機"}
    updates = [
        {"field_key": "item", "event_ref": event, "status": "known", "value": "相機",
         "source_refs": [{"kind": "dialogue", "source_id": "turn-1", "quote": "我借相機", "version": None}],
         "correction": False, "time_text": None, "time_precision": None, "reason": None},
        {"field_key": "date", "event_ref": event, "status": "not_obtained", "value": None,
         "source_refs": [], "correction": False, "time_text": None, "time_precision": None, "reason": None},
        {"field_key": "active", "event_ref": event, "status": "known", "value": True,
         "source_refs": [{"kind": "dialogue", "source_id": "turn-1", "quote": "我借相機", "version": None}],
         "correction": False, "time_text": None, "time_precision": None, "reason": None},
        {"field_key": "blocked", "event_ref": event, "status": "known", "value": False,
         "source_refs": [{"kind": "dialogue", "source_id": "turn-1", "quote": "我借相機", "version": None}],
         "correction": False, "time_text": None, "time_precision": None, "reason": None},
    ]
    for update in updates:
        for ref in update["source_refs"]:
            ref["quote"] = next(m.text for m in messages if m.turn_id == ref["source_id"])
    extract = json.dumps({"fact_updates": updates}, ensure_ascii=False)
    template = "僅在條件完整時套用外部範本。"
    rule = {"id": "rule-1", "version": "v3", "required_fields": ["item", "date"],
            "premises": [{"field_key": "active", "operator": "equals", "value": True}],
            "exceptions": [{"field_key": "blocked", "operator": "equals", "value": True}],
            "allowed_uses": ["education"], "template": template, "limitations": ["engineering"]}
    bundle = {"rules": [rule]}
    claim = {"claim_id": "c1", "text": template,
             "source_refs": [{"kind": "reference", "source_id": "rule-1", "quote": template, "version": "v3"}],
             "conditions": [], "rule_id": "rule-1", "rule_version": "v3", "event_ref": event}
    draft = output_json(patient_message="有未支持的內容。", education_claims=[claim])
    adapter = FakeAdapter([extract, draft, draft])
    agent = ModelInterviewAgent(Group.B, adapter=adapter, config=RunConfig(model="fake"), knowledge_bundle=bundle)
    result = agent.respond(context(messages=messages, bundle=bundle))
    assert result.education_claims == ()
    assert template not in result.patient_message
    assert any(question.target == "date" for question in result.question_units)
    check = result.checks[0]
    assert check["rule_id"] == "rule-1" and check["rule_version"] == "v3"
    assert check["missing_fields"] == ["date"]
    assert check["applicability"] == "true" and check["allowed"] is False
    assert result.handoff_items[0]["reason"] == "missing_required_fields"


def test_b_rule_does_not_mix_two_events_and_unknown_exception_fails_closed():
    messages = (context().messages[0], Message("turn-2", "session-1", 2, "user", "第二件事情日期是4月", 2,
                                               "2026-12-08T00:00:01+08:00"))
    event_one = {"turn_id": "turn-1", "quote": "我借相機"}
    event_two = {"turn_id": "turn-2", "quote": "第二件事情"}
    updates = [
        {"field_key": "date", "event_ref": event_two, "status": "known", "value": "4月",
         "source_refs": [{"kind": "dialogue", "source_id": "turn-2", "quote": "4月", "version": None}],
         "correction": False, "time_text": "4月", "time_precision": "month", "reason": None},
        {"field_key": "active", "event_ref": event_one, "status": "known", "value": True,
         "source_refs": [{"kind": "dialogue", "source_id": "turn-1", "quote": "我借相機", "version": None}],
         "correction": False, "time_text": None, "time_precision": None, "reason": None},
        {"field_key": "blocked", "event_ref": event_one, "status": "unknown", "value": None,
         "source_refs": [{"kind": "dialogue", "source_id": "turn-1", "quote": "我借相機", "version": None}],
         "correction": False, "time_text": None, "time_precision": None, "reason": None},
    ]
    updates[0]["value"] = None
    updates[0]["source_refs"][0]["quote"] = messages[1].text
    template = "外部範本。"
    bundle = {"rules": [{"id": "rule-2", "version": "v1", "required_fields": ["date"],
                         "premises": [{"field_key": "active", "operator": "equals", "value": True}],
                         "exceptions": [{"field_key": "blocked", "operator": "equals", "value": True}],
                         "allowed_uses": ["education"], "template": template}]}
    claim = {"claim_id": "c2", "text": template,
             "source_refs": [{"kind": "reference", "source_id": "rule-2", "quote": template, "version": "v1"}],
             "conditions": [], "rule_id": "rule-2", "rule_version": "v1", "event_ref": event_one}
    for update in updates:
        for ref in update["source_refs"]:
            ref["quote"] = next(m.text for m in messages if m.turn_id == ref["source_id"])
    raw = json.dumps({"fact_updates": updates}, ensure_ascii=False)
    draft = output_json(education_claims=[claim])
    result = ModelInterviewAgent(Group.B, adapter=FakeAdapter([raw, draft, draft]),
                                 config=RunConfig(model="fake"), knowledge_bundle=bundle).respond(
                                     context(messages=messages, bundle=bundle))
    assert result.education_claims == ()
    check = result.checks[0]
    assert check["missing_fields"] == ["date"]
    assert check["applicability"] == "unknown"
    assert check["exceptions"][0]["result"] == "unknown"


def test_b_keeps_public_event_anchor_for_later_correction_and_rejects_invented_day():
    first = Message("turn-1", "session-1", 1, "user", "我借相機，日期是2月。", 1,
                    "2026-12-08T00:00:00+08:00")
    messages = (first, Message("turn-2", "session-1", 2, "user", "更正日期為3月。", 2,
                                               "2026-12-08T00:00:01+08:00"))
    anchor = {"turn_id": "turn-1", "quote": "我借相機"}
    corrections = [
        {"field_key": "date", "event_ref": anchor, "status": "known", "value": "2月",
         "source_refs": [{"kind": "dialogue", "source_id": "turn-1", "quote": "2月", "version": None}],
         "correction": False, "time_text": "2月", "time_precision": "month", "reason": None},
        {"field_key": "date", "event_ref": anchor, "status": "known", "value": "3月",
         "source_refs": [{"kind": "dialogue", "source_id": "turn-2", "quote": "更正日期為3月", "version": None}],
         "correction": True, "time_text": "3月", "time_precision": "month", "reason": None},
    ]
    for update, message in zip(corrections, messages):
        update["value"] = None
        update["source_refs"][0]["quote"] = message.text
    extraction = json.dumps({"fact_updates": corrections}, ensure_ascii=False)
    draft = output_json()
    adapter = FakeAdapter([extraction, draft, draft])
    result = ModelInterviewAgent(Group.B, adapter=adapter, config=RunConfig(model="fake")).respond(
        context(messages=messages))
    assert result.fact_updates[0].event_id == result.fact_updates[1].event_id
    state = json.loads(adapter.calls[1]["input"])["state"]
    date_fact = next(fact for fact in state["facts"] if fact["field_key"] == "date")
    assert date_fact["revision"] == 2 and date_fact["current"]["value"] == "3月"

    invented = dict(corrections[0], value="2026-02-15")
    bad = json.dumps({"fact_updates": [invented]}, ensure_ascii=False)
    failed = ModelInterviewAgent(Group.B, adapter=FakeAdapter([bad]),
                                 config=RunConfig(model="fake")).respond(context(messages=(first,)))
    assert failed.end_reason == "technical_failure"
    assert "without normalization" in failed.usage_records[0].parse_error


def test_budget_is_reserved_before_each_attempt_and_parse_failure_keeps_raw_output():
    raw_bad = "{malformed"
    raw_good = output_json(patient_message="已修正格式。")
    adapter = FakeAdapter([raw_bad, raw_good])
    agent = ModelInterviewAgent(Group.A, adapter=adapter, config=RunConfig(model="fake", max_attempts=2))
    attempts = []
    agent.bind_runtime(lambda purpose, attempt: attempts.append((purpose, attempt)) or attempt == 1,
                       lambda _record: None)
    result = agent.respond(context())
    assert attempts == [("respond", 1), ("respond", 2)]
    assert len(adapter.calls) == 1
    assert result.end_reason == "budget_exhausted"
    assert len(result.usage_records) == 1
    assert result.usage_records[0].raw_output == raw_bad
    assert result.usage_records[0].parse_error

    adapter = FakeAdapter([raw_bad, raw_good])
    agent = ModelInterviewAgent(Group.A, adapter=adapter, config=RunConfig(model="fake", max_attempts=2))
    result = agent.respond(context())
    assert result.patient_message == "已修正格式。"
    assert result.usage_records[0].raw_output == raw_bad
    assert result.usage_records[0].parse_error
    assert result.usage_records[1].raw_output == raw_good


def test_response_and_summary_shape_failures_are_observable_and_retryable():
    invalid = output_json(question_units=[{"text": 9, "target": "date", "event_ref": None}])
    good = output_json(patient_message="可重試後輸出。")
    agent = ModelInterviewAgent(Group.A, adapter=FakeAdapter([invalid, good]),
                                config=RunConfig(model="fake", max_attempts=2))
    result = agent.respond(context())
    assert result.patient_message == "可重試後輸出。"
    assert result.usage_records[0].raw_output == invalid and result.usage_records[0].parse_error

    sections = ["basic_data", "main_needs", "known_facts", "education", "information_status", "handoff", "end_reason"]
    invalid_summary = json.dumps(summary_payload([{
        "claim_id": f"c-{section}", "section": section, "text": "summary",
        "source_refs": [{"kind": "dialogue", "source_id": 8, "quote": "text", "version": None}],
    } for section in sections]), ensure_ascii=False)
    valid_summary = json.dumps(summary_payload([{
        "claim_id": f"c-{section}", "section": section, "text": "summary", "source_refs": []
    } for section in sections]), ensure_ascii=False)
    agent = ModelInterviewAgent(Group.A, adapter=FakeAdapter([invalid_summary, valid_summary]),
                                config=RunConfig(model="fake", max_attempts=2))
    result = agent.finalize(context(), "participant_stop")
    assert len(result.summary_claims) == 7
    assert result.usage_records[0].raw_output == invalid_summary and result.usage_records[0].parse_error


def test_usage_metadata_and_mock_summary_contract():
    rows = []
    adapter = FakeAdapter([output_json()], metadata=rows)
    agent = ModelInterviewAgent(Group.A, adapter=adapter, config=RunConfig(model="fake"),
                                metadata_provider=lambda: rows[-1] if rows else None)
    result = agent.respond(context())
    assert result.usage_records[0].response_id == "resp-1"
    assert result.usage_records[0].input_tokens == 10

    mock = MockInterviewAgent(Group.A)
    mock_context = context()
    summary = mock.finalize(mock_context, "participant_stop")
    assert {claim.section for claim in summary.summary_claims} == {
        "basic_data", "main_needs", "known_facts", "education", "information_status", "handoff", "end_reason"
    }
    basic = next(claim for claim in summary.summary_claims if claim.section == "basic_data")
    main = next(claim for claim in summary.summary_claims if claim.section == "main_needs")
    assert all(ref.kind == "initial_metadata" and ref.source_id in {"anonymous_id", "self_gender"}
               for ref in basic.source_refs)
    assert all(ref.kind == "dialogue" and ref.source_id == "turn-1" and ref.quote == mock_context.messages[0].text
               for ref in main.source_refs)


def test_every_provider_schema_is_strict_and_has_no_unconstrained_value():
    for schema in (ModelInterviewAgent._fact_schema(), ModelInterviewAgent._output_schema(),
                   ModelInterviewAgent._summary_schema()):
        validate_strict_schema(schema)
    with pytest.raises(ValueError, match="unconstrained"):
        validate_strict_schema({"type": "object", "properties": {"anything": {}},
                                "required": ["anything"], "additionalProperties": False})


def test_b_source_claim_cannot_truncate_negation_or_separate_limitations():
    from clinical_warrant.shared.domain.interview_contracts import SourceRef

    source = {"id": "public-1", "version": "v1",
              "text": "僅在條件 X 成立時適用；不適用時請洽專業人員。",
              "limitations": ["不適用時請洽專業人員。"]}
    ref = SourceRef("reference", "public-1", source["text"], "v1")

    assert ModelInterviewAgent._claim_text_supported(source["text"], ref, source)
    assert not ModelInterviewAgent._claim_text_supported("適用。", ref, source)
    assert not ModelInterviewAgent._claim_text_supported("僅在條件 X 成立時適用。", ref, source)


def test_b_fixed_provider_schema_keeps_original_catalogue_constraints_local():
    message = Message("multiline-turn", "session-1", 2, "assistant", "line one\nline two", 1,
                      "2026-12-08T00:00:01+08:00")
    ctx = context(messages=(*context().messages, message))
    snapshot = ModelInterviewAgent._catalogue_snapshot(ctx)
    wire = ModelInterviewAgent._fact_schema(ctx, snapshot=snapshot)
    assert "line one" not in json.dumps(wire)
    validate_strict_schema(wire)
    catalogue = json.loads(ModelInterviewAgent(Group.B, adapter=FakeAdapter([]),
        config=RunConfig(model="fake"))._visible_input(ctx, snapshot))
    added = next(source for source in catalogue["source_catalogue"] if source["quote"] == message.text)
    assert added["source_id"].startswith("SRC_")


def test_typed_source_and_time_transport_restores_exact_evidence_without_mutation():
    message = Message("turn-index", "session-1", 1, "user", "Date: 11/10\nExact evidence", 1,
                      "2026-12-08T00:00:00+08:00")
    ctx = context(messages=(message,))
    snapshot = ModelInterviewAgent._catalogue_snapshot(ctx)
    source = next(item for item in snapshot["sources"] if item["kind"] == "dialogue")
    timing = next(item for item in snapshot["times"] if item["text"] == "11/10")
    payload = json.loads(fact_json(source_refs=[{"source_id": source["source_id"]}]))
    item = payload["fact_updates"][0]
    item.update(field_key="date", value=None, time_text={"time_id": timing["time_id"]}, time_precision="month")
    raw = json.dumps(payload)
    adapter = FakeAdapter([raw, output_json(), output_json()])
    result = ModelInterviewAgent(Group.B, adapter=adapter, config=RunConfig(model="fake")).respond(ctx)
    assert len(result.fact_updates) == 1
    fact = result.fact_updates[0]
    assert fact.value == fact.time_text == "11/10"
    assert fact.source_refs[0].quote == message.text and fact.source_refs[0].source_id == message.turn_id
    assert fact.source_refs[0].version is None and fact.time_precision == "month"
    assert payload["fact_updates"][0]["source_refs"] == [{"source_id": source["source_id"]}]
    Draft202012Validator(adapter.calls[0]["schema"]).validate(payload)
    wrong_source = next(item for item in snapshot["sources"] if item["kind"] == "initial_metadata")
    invalid = json.loads(raw)
    invalid["fact_updates"][0]["source_refs"] = [{"source_id": wrong_source["source_id"]}]
    agent = ModelInterviewAgent(Group.B, adapter=FakeAdapter([]), config=RunConfig(model="fake"))
    with pytest.raises(ValueError, match="must match selected dialogue source"):
        agent._extract_state(invalid, ctx, snapshot)


def test_wrong_or_legacy_typed_source_references_fail_closed():
    ctx = context()
    agent = ModelInterviewAgent(Group.B, adapter=FakeAdapter([]), config=RunConfig(model="fake"))
    for ref in ({"source_id": "EVT_123"}, {"source_id": "TIME_123"},
                {"source_id": "SRC_missing"}, {"source_id": "SRC_123", "quote": "invented"},
                {"source_index": 0}):
        payload = json.loads(fact_json(source_refs=[ref]))
        with pytest.raises(ValueError):
            agent._extract_state(payload, ctx)


def test_event_and_time_ids_preserve_distinct_events_corrections_and_stability():
    first = Message("events-turn", "session-1", 1, "user", "First event 11/10; second event 11/12", 1,
                    "2026-12-08T00:00:00+08:00")
    second = Message("correction-turn", "session-1", 2, "user", "First event correction 11/13", 2,
                     "2026-12-08T00:00:01+08:00")
    ctx = context(messages=(first, second))
    agent = ModelInterviewAgent(Group.B, adapter=FakeAdapter([]), config=RunConfig(model="fake"))
    snapshot = agent._catalogue_snapshot(ctx)
    first_anchor = next(e["event_id"] for e in snapshot["events"] if e["quote"] == "First event 11/10;")
    second_anchor = next(e["event_id"] for e in snapshot["events"] if e["quote"] == "second event 11/12")
    old = agent._catalogue_snapshot(context(messages=(first,)))
    assert {item["source_id"] for item in snapshot["sources"]} >= {item["source_id"] for item in old["sources"]}
    assert [event for event in snapshot["events"] if event["turn_id"] == first.turn_id] == list(old["events"])
    source_ids = {message.turn_id: next(source["source_id"] for source in snapshot["sources"]
                  if source["kind"] == "dialogue" and snapshot["source_by_id"][source["source_id"]]["origin_source_id"] == message.turn_id)
                  for message in (first, second)}
    time_ids = {entry["text"]: entry["time_id"] for entry in snapshot["times"]}
    rows = []
    for text, turn_id, anchor, correction in [("11/10", first.turn_id, first_anchor, False),
                                               ("11/12", first.turn_id, second_anchor, False),
                                               ("11/13", second.turn_id, first_anchor, True)]:
        item = json.loads(fact_json(source_refs=[{"source_id": source_ids[turn_id]}]))["fact_updates"][0]
        item.update(field_key="date", value=None, time_text={"time_id": time_ids[text]},
                    time_precision="month", event_ref={"event_id": anchor}, correction=correction)
        rows.append(item)
    payload = {"fact_updates": rows}
    Draft202012Validator(agent._fact_schema(ctx, snapshot=snapshot)).validate(payload)
    facts, _ = agent._extract_state(payload, ctx, snapshot)
    assert facts[0].event_id == facts[2].event_id != facts[1].event_id
    assert [fact.value for fact in facts] == ["11/10", "11/12", "11/13"]
    assert facts[2].source_refs[0].source_id == second.turn_id
    with pytest.raises(ValueError):
        agent._restore_event_ref({"event_id": first_anchor, "quote": "tampered"}, ctx, snapshot)


def test_cross_catalogue_ids_and_legacy_indices_are_rejected():
    ctx = context()
    snapshot = ModelInterviewAgent._catalogue_snapshot(ctx)
    agent = ModelInterviewAgent(Group.B, adapter=FakeAdapter([]), config=RunConfig(model="fake"))
    with pytest.raises(ValueError, match="invalid or mistyped event id"):
        agent._restore_event_ref({"event_id": snapshot["sources"][0]["source_id"]}, ctx, snapshot)
    with pytest.raises(ValueError, match="invalid or mistyped time id"):
        agent._restore_time_ref({"time_id": "EVT_123"}, ctx, snapshot)
    with pytest.raises(ValueError, match="legacy evidence indices"):
        agent._restore_event_ref({"event_index": 0}, ctx, snapshot)


def test_typed_unicode_spans_preserve_literal_text_and_reject_wrong_source_pairing():
    message = Message("span-turn", "session-1", 1, "user", "emoji \U0001f642 ????", 1,
                      "2026-12-08T00:00:00+08:00")
    ctx = context(messages=(message,))
    agent = ModelInterviewAgent(Group.B, adapter=FakeAdapter([]), config=RunConfig(model="fake"))
    snapshot = agent._catalogue_snapshot(ctx)
    source = next(item for item in snapshot["sources"] if item["kind"] == "dialogue")
    start = message.text.index("??")
    span = {"source_id": source["source_id"], "start": start, "end": start + 2}
    assert agent._restore_time_ref(span, ctx, snapshot) == ("??", message.turn_id)
    assert agent._restore_event_ref(span, ctx, snapshot) == {"turn_id": message.turn_id, "quote": "??"}
    for invalid in [dict(span, end=999), dict(span, start=True), dict(span, end=start),
                    dict(span, source_id="SRC_unknown"), dict(span, extra="invented")]:
        with pytest.raises(ValueError, match="invalid evidence span"):
            agent._restore_time_ref(invalid, ctx, snapshot)
    with pytest.raises(ValueError):
        agent._restore_event_ref({"event_id": snapshot["events"][0]["event_id"], "quote": "invented"}, ctx, snapshot)


def test_b_personal_facts_cannot_use_cdc_reference_sources():
    bundle = {"sources": [{"id": "cdc-1", "version": "v1", "text": "Public guidance."}]}
    ctx = context(bundle=bundle)
    snapshot = ModelInterviewAgent._catalogue_snapshot(ctx, bundle)
    source = next(item for item in snapshot["sources"] if item["kind"] == "reference")
    payload = json.loads(fact_json(source_refs=[{"source_id": source["source_id"]}]))
    agent = ModelInterviewAgent(Group.B, adapter=FakeAdapter([]), config=RunConfig(model="fake"), knowledge_bundle=bundle)
    with pytest.raises(ValueError, match="reference sources cannot establish individual facts"):
        agent._extract_state(payload, ctx, snapshot)


@pytest.mark.parametrize("source_id", [True, 17, None, [], {}])
def test_source_ids_with_wrong_json_types_are_rejected(source_id):
    ctx = context()
    snapshot = ModelInterviewAgent._catalogue_snapshot(ctx)
    agent = ModelInterviewAgent(Group.B, adapter=FakeAdapter([]), config=RunConfig(model="fake"))
    payload = json.loads(fact_json(source_refs=[{"source_id": source_id}]))
    with pytest.raises(ValueError, match="source id must be a string"):
        agent._extract_state(payload, ctx, snapshot)


def test_dynamic_source_event_and_time_enums_are_strictly_typed_and_cross_catalogue_safe():
    message = Message("typed-turn", "session-1", 1, "user", "事件日期是11/10", 1,
                      "2026-12-08T00:00:00+08:00")
    ctx = context(messages=(message,))
    snapshot = ModelInterviewAgent._catalogue_snapshot(ctx)
    source = next(item for item in snapshot["sources"] if item["kind"] == "dialogue")
    event = next(item for item in snapshot["events"] if item["turn_id"] == message.turn_id)
    timing = next(item for item in snapshot["times"] if item["text"] == "11/10")
    schema = ModelInterviewAgent._fact_schema(ctx, snapshot=snapshot)
    validate_strict_schema(schema)
    source_enum = schema["properties"]["fact_updates"]["items"]["anyOf"][0]["properties"]["source_refs"]["items"]["properties"]["source_id"]["enum"]
    assert source["source_id"] in source_enum
    assert all(value.startswith("SRC_") for value in source_enum)

    valid = json.loads(fact_json(source_refs=[{"source_id": source["source_id"]}]))
    item = valid["fact_updates"][0]
    item.update(event_ref={"event_id": event["event_id"]}, value=None,
                time_text={"time_id": timing["time_id"]}, time_precision="month")
    Draft202012Validator(schema).validate(valid)
    for bad_ref in ({"source_id": event["event_id"]}, {"source_id": timing["time_id"]},
                    {"source_id": "SRC_unknown"}, {"source_id": source["source_id"], "event_id": event["event_id"]}):
        invalid = json.loads(json.dumps(valid))
        invalid["fact_updates"][0]["source_refs"] = [bad_ref]
        with pytest.raises(ValidationError):
            Draft202012Validator(schema).validate(invalid)
    for field, wrong_id in (("event_ref", {"event_id": timing["time_id"]}),
                            ("time_text", {"time_id": event["event_id"]})):
        invalid = json.loads(json.dumps(valid))
        invalid["fact_updates"][0][field] = wrong_id
        with pytest.raises(ValidationError):
            Draft202012Validator(schema).validate(invalid)


def test_restored_source_refs_still_reject_quote_and_version_tampering():
    ctx = context()
    agent = ModelInterviewAgent(Group.B, adapter=FakeAdapter([]), config=RunConfig(model="fake"))
    for ref in (
        {"kind": "dialogue", "source_id": "turn-1", "quote": "invented", "version": None},
        {"kind": "dialogue", "source_id": "turn-1", "quote": ctx.messages[0].text, "version": "wrong"},
        {"kind": "initial_metadata", "source_id": "anonymous_id", "quote": "anon-1", "version": "wrong"},
    ):
        with pytest.raises(ValueError):
            agent._source_ref(ref, ctx)


def test_empty_catalogues_have_strict_provider_valid_null_and_empty_array_paths():
    ctx = replace(context(bundle={"sources": []}), initial_metadata={}, messages=())
    snapshot = ModelInterviewAgent._catalogue_snapshot(ctx)
    fact_schema = ModelInterviewAgent._fact_schema(ctx, snapshot=snapshot)
    output_schema = ModelInterviewAgent._output_schema(snapshot=snapshot)
    summary_schema = ModelInterviewAgent._summary_schema(ctx, snapshot=snapshot)
    for schema in (fact_schema, output_schema, summary_schema):
        validate_strict_schema(schema)
        Draft202012Validator.check_schema(schema)
        assert '"enum": []' not in json.dumps(schema)
    fact = fact_schema["properties"]["fact_updates"]["items"]["anyOf"][0]
    assert fact["properties"]["source_refs"]["items"]["properties"]["source_id"]["maxLength"] == 0
    assert ModelInterviewAgent._indexed_event_ref_schema(snapshot) == {"type": "null"}
    assert ModelInterviewAgent._time_id_schema(snapshot) == {"type": "null"}
