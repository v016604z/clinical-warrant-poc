"""Small, deterministic mapping from interview questions to dataset intents."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class IntentMatch:
    intent_id: str
    canonical_question: str
    aliases: tuple[str, ...]
    target: str


# Keep this registry deliberately literal: aliases are reviewable, and there is
# no model or domain inference at this trust boundary.
_QUESTIONS: dict[str, tuple[str, tuple[str, ...]]] = {
    "screening_history": ("以前做過 HIV 篩檢嗎？", ("以前有篩檢過嗎", "之前驗過 HIV 嗎", "這是第一次篩檢嗎", "上次篩檢是什麼時候")),
    "recent_sexual_activity": ("最近三個月有性行為嗎？", ("近三個月有沒有性行為", "最近有沒有性行為", "三個月內有性接觸嗎")),
    "screening_motivation": ("這次為什麼想來篩檢？", ("為什麼來篩檢", "這次來檢查的原因", "什麼事情讓你想篩檢")),
    "earlier_sexual_history": ("更早以前有性行為嗎？", ("更早之前有性行為嗎", "以前還有其他性接觸嗎")),
    "other_concerns_after_education": ("聽完說明後還有其他問題嗎？", ("還有其他問題嗎", "還有其他擔心嗎", "有沒有想再了解的")),
    "event_date": ("這次性接觸大約是什麼時候？", ("這次性接觸日期", "這次事件是幾月", "什麼時候發生", "哪一天發生")),
    "event_date_initial": ("你一開始提到的事件日期是什麼？", ("一開始說幾月幾號", "原本提到的日期", "最初說的日期")),
    "event_date_after_correction": ("你更正後的事件日期是什麼？", ("更正後日期", "正確日期是什麼", "後來更正成哪一天")),
    "event_method": ("這次事件是什麼性接觸方式？", ("發生什麼性行為", "性接觸方式", "做了什麼")),
    "partner_gender": ("這次事件的伴侶是什麼性別？", ("對方是男生還是女生", "伴侶性別", "對方性別")),
    "sexual_role": ("你在這次事件中的角色是什麼？", ("你的角色是什麼", "你是插入方還是接受方", "性行為角色")),
    "condom_used": ("這次有使用保險套嗎？", ("有沒有用保險套", "是否使用保險套", "有戴套嗎")),
    "test_type": ("上次使用什麼檢驗方式？", ("上次用什麼檢驗方式", "之前做哪一種檢查", "檢驗方式是什麼")),
    "last_test_date": ("你記得上次篩檢日期嗎？", ("上次是什麼時候", "還記得哪一天驗嗎")),
    "last_test_date_repeat": ("你可以再想想上次篩檢日期嗎？", ("再想一下上次日期", "上次日期想得起來嗎")),
    "event1_condom": ("較早那次有使用保險套嗎？", ("九月那次有用保險套嗎", "較早事件有沒有戴套", "第一件事有使用保險套嗎")),
    "event2_condom": ("最近那次有使用保險套嗎？", ("十一月那次有用保險套嗎", "最近事件有沒有戴套", "第二件事有使用保險套嗎")),
    "event1_role": ("較早那次你的角色是什麼？", ("九月那次你是什麼角色", "較早事件的角色", "第一件事你的角色")),
    "event2_role": ("最近那次你的角色是什麼？", ("十一月那次你是什麼角色", "最近事件的角色", "第二件事你的角色")),
    "consultation_motivation": ("這次想諮詢什麼事情？", ("這次想問什麼", "諮詢原因是什麼", "為什麼來諮詢")),
    "hiv_medication": ("你服用的抗 HIV 藥物名稱是什麼？", ("抗 HIV 藥叫什麼名字", "是不是 PrEP")),
    "antifungal_medication": ("口服抗黴菌藥的名稱是什麼？", ("抗黴菌藥叫什麼", "黴菌藥名稱")),
    "medication_name": ("你想問哪一種藥物的名稱？", ("藥名是什麼", "是哪一種藥", "藥物叫什麼名字")),
    "medication_label": ("你有藥袋或藥品照片嗎？", ("有藥袋嗎", "有藥品照片嗎", "能提供藥物標籤嗎")),
    "hiv_status": ("你是否有提供 HIV 狀態資訊？", ("你有沒有確診 HIV", "HIV 狀態是什麼", "是否確診 HIV")),
    "hiv_diagnosis_status": ("你最近是否已確診 HIV？", ("最近有確診 HIV 嗎", "確診 HIV 了嗎", "HIV 診斷狀態")),
    "medical_care": ("你目前有接受醫療照護嗎？", ("有在看醫生嗎", "目前有就醫嗎", "開始接受照護了嗎")),
    "primary_concerns": ("確診後你最擔心哪些事情？", ("最擔心什麼", "工作或人際關係會擔心嗎", "還擔心以後生活嗎")),
    "earlier_event": ("較早那次事件發生什麼事？", ("較早那次接觸", "之前那次接觸", "較早事件")),
    "recent_event": ("最近那次事件發生什麼事？", ("最近那次接觸", "最近的事件", "最近一次性接觸")),
    "sexual_role_repeat": ("你是否願意補充剛才拒答的角色資訊？", ("角色資訊願意補充嗎", "再問一次你的角色")),
    "cd4": ("你知道自己的 CD4 數值嗎？", ("CD4 數字是多少", "知道 CD4 嗎")),
    "viral_load": ("你知道目前的病毒量嗎？", ("病毒量是多少", "知道病毒量嗎")),
}

_SOURCE_TO_TARGET = {
    "event_date_initial": "event_date",
    "event_date_after_correction": "event_date",
}


def normalize_question(text: str) -> str:
    """Normalize typography and punctuation while retaining the original words."""
    if not isinstance(text, str):
        return ""
    value = unicodedata.normalize("NFKC", text).casefold()
    return re.sub(r"[\s\W_]+", "", value, flags=re.UNICODE)


def resolve_intent(text: str, intent_id: str | None = None) -> IntentMatch | None:
    """Return a unique literal/alias match, optionally checked against a target."""
    candidates = list(match_intents(text))
    if len(candidates) != 1 or (intent_id is not None and candidates[0].intent_id != intent_id):
        return None
    return candidates[0]


def match_intents(text: str) -> tuple[IntentMatch, ...]:
    """Find registered intents in a compound question; callers handle ambiguity."""
    normalized = normalize_question(text)
    spans: dict[str, set[tuple[int, int]]] = {}
    for key, (canonical, aliases) in _QUESTIONS.items():
        found: set[tuple[int, int]] = set()
        for phrase in (canonical, *aliases):
            needle = normalize_question(phrase)
            if not needle:
                continue
            start = 0
            while (position := normalized.find(needle, start)) >= 0:
                found.add((position, position + len(needle)))
                start = position + 1
        if found:
            spans[key] = found
    # A short generic alias inside a longer reviewed phrase is not a second
    # intent. Keep separate occurrences so genuinely compound questions remain
    # ambiguous and are routed to manual review.
    keys = set(spans)
    matches = []
    for key, (canonical, aliases) in _QUESTIONS.items():
        if key not in spans:
            continue
        if all(any(other != key and other_span[0] <= start and end <= other_span[1]
                   and other_span[1] - other_span[0] > end - start
                   for other in keys for other_span in spans.get(other, ()))
               for start, end in spans[key]):
            continue
        matches.append(IntentMatch(key, canonical, aliases, _SOURCE_TO_TARGET.get(key, key)))
    return tuple(matches)


def question_patterns(intent_id: str) -> tuple[str, ...]:
    """Return the canonical question and reviewed aliases for package generation."""
    if intent_id not in _QUESTIONS:
        raise KeyError(intent_id)
    canonical, aliases = _QUESTIONS[intent_id]
    return (canonical, *aliases)


def question_for_intent(intent_id: str) -> IntentMatch | None:
    """Look up the canonical prompt metadata for a source catalog intent."""
    item = _QUESTIONS.get(intent_id)
    if item is None:
        return None
    canonical, aliases = item
    return IntentMatch(intent_id, canonical, aliases, _SOURCE_TO_TARGET.get(intent_id, intent_id))
