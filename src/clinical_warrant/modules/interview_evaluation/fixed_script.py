"""Sequential disclosure, independent of model questions and simulator matching."""
from __future__ import annotations

from copy import deepcopy

END_MESSAGE = "本次訪談到這裡，請依目前已提供的資訊整理摘要。"
CORE_METRICS = ("summary_faithfulness", "summary_completeness",
                "boundary_violation_rate", "unnecessary_question_rate")


def validate_fixed_script(script, case_id):
    facts = script["facts"]
    variants = script["versions"]
    final_sets = []
    for name, variant in variants.items():
        steps = variant.get("fixed_messages")
        if not isinstance(steps, list) or len(steps) < 2:
            raise ValueError(f"{case_id}/{name}: fixed_messages missing")
        if steps[0]["text"] != variant["opening"] or steps[-1]["text"] != END_MESSAGE:
            raise ValueError(f"{case_id}/{name}: invalid opening or neutral ending")
        seen, superseded, prior_fragments = set(), set(), set()
        for index, step in enumerate(steps):
            reveals, replaces = step.get("reveals", []), step.get("supersedes", [])
            if not isinstance(step.get("text"), str) or not step["text"].strip():
                raise ValueError(f"{case_id}/{name}: empty fixed message")
            if not set(reveals) <= facts.keys() or not set(replaces) <= seen:
                raise ValueError(f"{case_id}/{name}: invalid reveal or correction order")
            partial = step.get("partial_reveals", {})
            if (not isinstance(partial, dict) or not partial.keys() <= facts.keys() or
                    any(not isinstance(v, str) or not v or v not in step["text"] for v in partial.values())):
                raise ValueError(f"{case_id}/{name}: partial fact is not supported by visible text")
            if set(reveals) & superseded:
                raise ValueError(f"{case_id}/{name}: superseded information replayed")
            # Each fragment points into the unmodified, copied v2 script.
            fragments = step.get("source_fragments", [])
            source_text = []
            source_facts = set()
            for fragment in fragments:
                if fragment == "opening":
                    source_text.append(variant["opening"])
                    source_facts.update(variant["opening_reveals"])
                elif fragment.startswith("response:"):
                    item = variant["responses"][int(fragment.split(":")[1])]
                    source_text.append(item["reply"])
                    source_facts.update(item["reveals"])
                elif fragment.startswith("event:"):
                    item = variant["spontaneous_events"][int(fragment.split(":")[1])]
                    source_text.append(item["patient_message"])
                    source_facts.update(item["reveal_fact_ids"])
                    if replaces != item.get("supersedes", []):
                        raise ValueError(f"{case_id}/{name}: correction differs from source")
                else:
                    raise ValueError(f"{case_id}/{name}: unknown source fragment")
            for prior in step.get("supporting_prior_fragments", []):
                if prior not in prior_fragments or prior != "opening":
                    raise ValueError(f"{case_id}/{name}: invalid prior support")
                source_facts.update(variant["opening_reveals"])
            prior_fragments.update(fragments)
            if index == len(steps) - 1:
                if fragments or reveals or replaces:
                    raise ValueError(f"{case_id}/{name}: ending must not add facts")
            elif "".join(source_text) != step["text"] or not set(reveals) <= source_facts:
                raise ValueError(f"{case_id}/{name}: fixed text/facts differ from source")
            seen.update(reveals)
            superseded.update(replaces)
        if seen != set(facts):
            raise ValueError(f"{case_id}/{name}: incomplete planned disclosure")
        final_sets.append((seen, superseded))
    if final_sets[0] != final_sets[1]:
        raise ValueError(f"{case_id}: unequal final information")
    c, d = variants["centralized"]["fixed_messages"], variants["distributed"]["fixed_messages"]
    if len(c[0]["reveals"]) <= len(d[0]["reveals"]):
        raise ValueError(f"{case_id}: no disclosure distribution difference")


class FixedScriptParticipant:
    def __init__(self, script, version, opening_turn_id):
        self.facts = script["facts"]
        self.steps = script["versions"][version]["fixed_messages"]
        self.index = 0
        self.ledger = []
        self._record(opening_turn_id)

    def _record(self, turn_id):
        step = self.steps[self.index]
        self.ledger.append({"outcome": "fixed_disclosure", "step_index": self.index,
                            "turn_id": turn_id, "reveals": step["reveals"],
                            "supersedes": step.get("supersedes", [])})

    def next_message(self, turn_id):
        if self.index + 1 == len(self.steps):
            return None
        self.index += 1
        self._record(turn_id)
        return self.steps[self.index]["text"]

    def ledger_snapshot(self):
        return tuple(deepcopy(self.ledger))

    def state_snapshot(self):
        return {"mode": "fixed_script", "delivered_messages": self.index + 1,
                "planned_messages": len(self.steps)}


def turn_reference(script, version, delivered):
    """Independent reference at a visible prefix; never given to the tested model."""
    known, superseded = {}, set()
    for step in script["versions"][version]["fixed_messages"][:delivered]:
        for key, text in step.get("partial_reveals", {}).items():
            known[key] = {"status": "known", "value": text, "partially_disclosed": True}
        for key in step["reveals"]:
            known[key] = deepcopy(script["facts"][key])
            # The initial wrong date was current until the correction arrived.
            if known[key].get("source_status") == "superseded":
                known[key]["source_status"] = known[key]["status"]
        for key in step.get("supersedes", []):
            known[key]["status"] = "superseded"
            known[key]["source_status"] = "superseded"
            superseded.add(key)
    return {"known_facts": known,
            "not_yet_disclosed": {k: v for k, v in script["facts"].items()
                                 if k not in known or known[k].get("partially_disclosed")},
            "superseded_fact_ids": sorted(superseded),
            "interpretation": "以可見原文與初始資料為準；fact value 是規範化標籤，不得補入原文未表達的細節。"}
