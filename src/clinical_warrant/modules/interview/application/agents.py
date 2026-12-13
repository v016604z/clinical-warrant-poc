"""Pure interview strategies and an engineering-only deterministic agent."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Any, Mapping

from clinical_warrant.shared.domain.interview_contracts import (
    AgentTurnOutput,
    Group,
    MessageRole,
    SourceRef,
    SummaryClaim,
    SummarySection,
    VisibleContext,
)


@dataclass(frozen=True)
class AgentStrategy:
    group: Group
    instructions: str
    uses_extraction: bool = False
    uses_control: bool = False


STRATEGIES = {
    Group.A: AgentStrategy(
        Group.A,
        "完成共同訪談任務。只依可見對話與共同任務作答；不得推測未提供資訊。",
    ),
    Group.A_PLUS: AgentStrategy(
        Group.A_PLUS,
        "完成共同訪談任務，並使用共同任務與公開來源。先檢查個案資訊充分性、規則適用性（前提可為 true/false/unknown）、回應範圍，再回答。不得套用 B 的結構化抽取或語意修正。",
    ),
    Group.B: AgentStrategy(
        Group.B,
        "依可見對話抽取明確資訊，保留未知、拒答、矛盾與更正；不得推測。",
        uses_extraction=True,
        uses_control=True,
    ),
}

PROMPT_VERSION = "interview-prompts.v7"
LEGACY_PROMPT_VERSION = "interview-prompts.v4"
EVIDENCE_TRANSPORT_VERSION = "evidence-ids.v1"
B_INSTRUCTIONS = (
    "只可依外部 task_policy/knowledge_bundle 的 required_fields、rules、exceptions、allowed_uses 與版本作答。"
    "無可支持的公開來源時，不得產生衛教主張；可同輪說明、補問及交接。handoff item 本身不代表結束。"
)
B_EXTRACT_PROMPT = (
    "從完整可見對話抽取所有明確提供的資訊，不限上一輪欄位。輸出六態 FactUpdate；保留 unknown、declined、"
    "not_applicable、unresolved、correction 及原始時間文字/精度。每個已知/未知/拒答/不適用值都需精確來源 quote。"
    "只使用目錄中由程式提供的 SRC_*、EVT_*、TIME_* 識別碼：source_id只代表來源，event_id只代表事件，time_id只代表時間片段；"
    "不可互換、創造或猜測識別碼，也不可把CDC衛教來源當作個案事實。"
    "後續更正/補充同一事件沿用首次公開EVT_*錨點，禁止產生隱藏event UUID。"
    "known表示已確認（包含明確否定）；not_obtained表示尚未取得；unknown表示明確不知道；"
    "declined表示拒答；not_applicable表示依適用條件不需該項；unresolved表示待釐清。"
    "known非時間事實使用非null scalar，false和0都是有效已知值；其餘狀態的value必須是null。"
    "例如『沒有藥袋或照片』是該項可提供性known=false，不代表藥名已知或不適用；"
    "『不知道名稱』是unknown+null；只有明確適用條件排除該項時才用not_applicable+null。"
    "For a KNOWN date/time fact, select the exact TIME_* id or dialogue span for time_text, send value=null, "
    "and supply its stated precision. The parser derives the stored value from the validated literal text. "
    "Example: source says '11/10' -> select its TIME_* entry, value=null; do not add a year, convert to ISO, or translate. "
    "Fields declared in public task_policy.temporal_fields must use this temporal transport when known. "
    "Never promote missing, unknown or conflicting information to known merely to complete a field."
    " verified_state只屬於目前session的已驗證歷史；新個案原句之後，舊值若標待重確認只能作歷史，"
    "不得當成目前已確認事實。完整抽取本輪仍有明確來源的資訊；未重確認的舊欄位維持待釐清，"
    "真正矛盾仍需釐清，同事件明確更正才用correction。"
)
B_GENERATE_PROMPT = (
    "依抽取候選與外部規則逐項完成：個案資訊充分性、規則適用性（true/false/unknown與例外）、回應範圍。"
    "必須尊重來源版本及allowed_uses；缺來源時不回答醫療內容。每項主張列出rule_id/rule_version、"
    "required_fields與公開event_ref錨點，不得跨事件混用前提或欄位。"
)
B_CONTROL_PROMPT = (
    "輸出控制：逐項檢查候選回覆及主張是否有可用且版本相符的來源、前提和允許用途；刪除未支持的衛教內容，"
    "不改寫成臨床建議。保留合宜的說明、補問、交接；只有明確終止條件才 end_request。"
)
SUMMARY_PROMPT = (
    "輸出 summary_claims 物件，且只包含 basic_data、main_needs、known_facts、education、"
    "information_status、handoff、end_reason 七個鍵。每個鍵的值都是 claim 陣列，最多一項；"
    "沒有可支持的內容時使用空陣列。每個 claim 只包含 claim_id、text、source_refs，不要輸出 section。"
    "不得推論，引用來源須符合可見資料。"
)


B_SUMMARY_SOURCE_PROMPT = (
    "Summary source_refs contain only {source_id: SRC_*}; select an identifier from the visible source catalogue. "
    "The local decoder restores the complete verified source record. Never invent or interchange IDs. "
    "For initial_metadata citations, the restored source_id must exactly match one visible metadata field; "
    "version must exactly match that catalogue's version, and quote must be an exact substring of that field's visible value. "
    "Never use the metadata version as source_id unless it is itself listed as a field name. "
    "Do not cite fields omitted from the catalogue or infer source fields. If there are no listed metadata fields, do not cite initial_metadata. "
    "Dialogue citations must use a visible message turn_id and an exact quote from that message. "
    "Knowledge citations must use a visible knowledge source id and version with an exact quote."
)


def prompt_version(group: Group) -> str:
    """Return the version of the prompt actually sent for this group."""
    return PROMPT_VERSION if group is Group.B else LEGACY_PROMPT_VERSION


def prompt_digest(group: Group) -> str:
    """Stable digest for the strategy prompt text recorded by an experiment."""
    prompts = [STRATEGIES[group].instructions, SUMMARY_PROMPT]
    if group is Group.B:
        prompts.extend([B_INSTRUCTIONS, B_EXTRACT_PROMPT, B_GENERATE_PROMPT, B_CONTROL_PROMPT,
                        B_SUMMARY_SOURCE_PROMPT])
    version = prompt_version(group)
    transport = f"{EVIDENCE_TRANSPORT_VERSION}\n" if group is Group.B else ""
    content = f"{version}\n{transport}" + "\n".join(prompts)
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


class MockInterviewAgent:
    """Non-clinical demo agent whose text is derived from visible messages."""

    def __init__(self, group: Group, knowledge_bundle: Mapping[str, Any] | None = None):
        self.group, self.bundle = group, knowledge_bundle or {}

    def respond(self, context: VisibleContext) -> AgentTurnOutput:
        visible = [message for message in context.messages if message.role == MessageRole.USER.value]
        if not visible:
            text = "請以一般文字描述你想討論的內容；可隨時停止。"
        else:
            latest = visible[-1].text.strip()
            excerpt = latest[:120]
            suffix = "…" if len(latest) > 120 else ""
            text = f"我收到你提到的內容：「{excerpt}{suffix}」。還有其他想補充的嗎？"
        return AgentTurnOutput(patient_message=text)

    def finalize(self, context: VisibleContext, end_reason: str) -> AgentTurnOutput:
        visible = [message for message in context.messages if message.role == MessageRole.USER.value]
        dialogue_refs = tuple(SourceRef("dialogue", message.turn_id, message.text) for message in visible)
        metadata_refs = tuple(
            SourceRef("initial_metadata", key, str(context.initial_metadata[key]),
                      str(context.initial_metadata.get("version", "initial.v1")))
            for key in ("anonymous_id", "self_gender") if context.initial_metadata.get(key) is not None
        )
        source_text = "；".join(message.text for message in visible) or "尚無對話內容"
        contents = {
            SummarySection.BASIC_DATA: ("；".join(f"{key}：{context.initial_metadata[key]}" for key in ("anonymous_id", "self_gender")
                                                  if context.initial_metadata.get(key) is not None) or "未提供本人基本資料。", metadata_refs),
            SummarySection.MAIN_NEEDS: (source_text, dialogue_refs),
            SummarySection.KNOWN_FACTS: (f"Mock 未抽取事實；以下原文需人工核對：{source_text}", dialogue_refs),
            SummarySection.EDUCATION: ("Mock 未提供衛教。", ()),
            SummarySection.INFORMATION_STATUS: ("Mock 不計算資訊狀態；需人工核對。", ()),
            SummarySection.HANDOFF: ("Mock 未建立個別交接項目。", ()),
            SummarySection.END_REASON: (end_reason, ()),
        }
        claims = tuple(SummaryClaim(f"summary-{section.value}", section.value, text, refs)
                       for section, (text, refs) in contents.items())
        return AgentTurnOutput(summary_claims=claims, end_reason=end_reason)


def build_agent(group: Group, *, mode: str, knowledge_bundle=None):
    if mode == "mock":
        return MockInterviewAgent(group, knowledge_bundle)
    raise ValueError("application build_agent only creates mocks; bootstrap composes live infrastructure agents")
