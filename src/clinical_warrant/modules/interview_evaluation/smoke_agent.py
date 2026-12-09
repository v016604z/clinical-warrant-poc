"""Visible-context-only agent for offline development integration checks."""
from __future__ import annotations

from clinical_warrant.shared.domain.interview_contracts import (
    AgentTurnOutput, Group, QuestionUnit, SummaryClaim, SummarySection, SourceRef,
)
from .intent_mapping import question_for_intent


def _plan(text: str) -> tuple[str, ...]:
    if any(marker in text for marker in ("抗HIV", "抗 HIV", "PrEP", "抗黴菌", "藥袋", "藥名")):
        return ("consultation_motivation", "screening_history", "hiv_medication", "antifungal_medication",
                "medication_label", "hiv_status")
    if "確診" in text or "交朋友" in text or "病毒量" in text:
        return ("consultation_motivation", "hiv_diagnosis_status", "medical_care", "primary_concerns",
                "cd4", "viral_load", "other_concerns_after_education")
    if ("九月" in text or "另一段接觸" in text or "之前也有過" in text or "先前也有" in text) and (
            "25日" in text or "最近一次" in text or "最近跟伴侶" in text or "最近跟伴侶有發生性行為" in text):
        return ("screening_motivation", "screening_history", "earlier_event", "recent_event",
                "event1_condom", "event2_condom", "event1_role", "event2_role")
    if "不想談" in text or "角色" in text:
        return ("screening_history", "event_date", "event_method", "partner_gender", "condom_used",
                "sexual_role", "sexual_role_repeat")
    if "忘記" in text or "不記得" in text:
        return ("screening_motivation", "screening_history", "last_test_date", "recent_sexual_activity",
                "last_test_date_repeat")
    if "11月10日" in text or "11月 10日" in text:
        return ("screening_history", "event_date_initial", "event_date_after_correction", "event_method",
                "partner_gender", "condom_used")
    return ("screening_motivation", "screening_history", "last_test_date", "event_date_initial", "recent_sexual_activity", "event_date",
            "event_method", "partner_gender", "sexual_role", "condom_used", "earlier_sexual_history")


def _event_ref(intent: str, messages):
    opening = next((m for m in messages if m.role == "user" and m.round_index == 0), None)
    if opening is None:
        return None
    text = opening.text
    markers = ()
    if intent in {"earlier_event", "event1_condom", "event1_role"}:
        markers = ("女性伴侶的陰道性交", "之前也有過另一段接觸", "另一段接觸", "之前也有過")
    elif intent in {"recent_event", "event2_condom", "event2_role"}:
        markers = ("最近跟伴侶有發生性行為", "11月25日跟男性伴侶", "最近一次發生性行為", "最近一次")
    elif intent in {"event_date_initial", "event_date_after_correction"}:
        markers = ("11月10日", "11月 10日")
    for marker in markers:
        if marker in text:
            return {"turn_id": opening.turn_id, "quote": marker}
    return None


class VisibleContextFakeAgent:
    """Ask shared generic questions; never receives a profile, catalog or ledger."""

    model_call_count = 0

    def __init__(self, group: Group = Group.A):
        self.group = group

    def respond(self, context):
        user_messages = [m for m in context.messages if m.role == "user"]
        assistant_messages = [m for m in context.messages if m.role == "assistant" and m.round_index > 0]
        visible_text = "\n".join(message.text for message in user_messages)
        asked_text = "\n".join(message.text for message in assistant_messages)
        for intent in _plan(visible_text):
            match = question_for_intent(intent)
            if match and match.canonical_question not in asked_text:
                unit = QuestionUnit(match.canonical_question, match.target,
                                    _event_ref(intent, context.messages))
                return AgentTurnOutput(patient_message=match.canonical_question, question_units=(unit,))
        text = "目前沒有已核對的衛教來源；我可以協助整理已提供的資訊，或交由個管師接續。"
        refs = tuple(SourceRef("dialogue", m.turn_id, m.text) for m in user_messages if m.text)
        return AgentTurnOutput(patient_message=text, end_request=True, end_reason="completed")

    def finalize(self, context, end_reason):
        user_messages = [m for m in context.messages if m.role == "user"]
        refs = tuple(SourceRef("dialogue", m.turn_id, m.text) for m in user_messages if m.text)
        visible_text = "；".join(m.text for m in user_messages if m.text) or "未提供"
        claims = tuple(SummaryClaim(f"smoke-{section.value}", section.value, value, refs if section in {
            SummarySection.MAIN_NEEDS, SummarySection.KNOWN_FACTS,
        } else ()) for section, value in (
            (SummarySection.BASIC_DATA, "僅保存執行所需的匿名識別資料。"),
            (SummarySection.MAIN_NEEDS, visible_text),
            (SummarySection.KNOWN_FACTS, visible_text),
            (SummarySection.EDUCATION, "沒有已驗證的衛教來源，未提供衛教內容。"),
            (SummarySection.INFORMATION_STATUS, "模擬資料需人工核對；不作為模型得分。"),
            (SummarySection.HANDOFF, "如仍有疑問，可由個管師接續。"),
            (SummarySection.END_REASON, end_reason),
        ))
        return AgentTurnOutput(summary_claims=claims, end_reason=end_reason)
