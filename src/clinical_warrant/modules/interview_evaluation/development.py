"""Convert the confirmed HIV interview development source into C09 packages."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any


SOURCE_FILES = ("README.md", "manifest.json", "validate.py", "cases.jsonl", "variants.jsonl", "review_references.jsonl")
MAPPING_VERSION = "hiv-development-v1-to-interview-package-v1"
EXPECTED_CASE_IDS = {f"DEV-{number:03}" for number in range(1, 9)}
STATUSES = {"known", "unknown", "declined", "not_applicable", "not_obtained", "unresolved", "not_defined", "superseded"}


class DevelopmentImportError(ValueError):
    pass


def _jsonl_bytes(data: bytes, name: str) -> list[dict[str, Any]]:
    try:
        rows = [json.loads(line) for line in data.decode("utf-8").splitlines() if line.strip()]
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DevelopmentImportError(f"invalid JSONL {name}: {exc}") from exc
    if not all(isinstance(row, dict) for row in rows):
        raise DevelopmentImportError(f"JSONL rows must be objects: {name}")
    return rows


def _dump(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _source(source_bytes: dict[str, bytes]) -> tuple[dict[str, Any], dict[str, dict[str, Any]], dict[str, list[dict[str, Any]]], dict[str, dict[str, Any]]]:
    try:
        manifest = json.loads(source_bytes["manifest.json"].decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DevelopmentImportError(f"invalid source manifest: {exc}") from exc
    cases = _jsonl_bytes(source_bytes["cases.jsonl"], "cases.jsonl")
    variants = _jsonl_bytes(source_bytes["variants.jsonl"], "variants.jsonl")
    references = _jsonl_bytes(source_bytes["review_references.jsonl"], "review_references.jsonl")
    if not isinstance(manifest, dict):
        raise DevelopmentImportError("source manifest must be a JSON object")
    ids = [c.get("case_id") for c in cases]
    expected_ids = manifest.get("case_ids")
    if (manifest.get("version") != "1.0.0" or manifest.get("language") != "zh-TW"
            or manifest.get("dataset_kind") != "development" or not isinstance(expected_ids, list)):
        raise DevelopmentImportError("source manifest must declare a development dataset and case_ids")
    if len(ids) != 8 or len(set(ids)) != 8 or set(ids) != EXPECTED_CASE_IDS or set(expected_ids) != EXPECTED_CASE_IDS or manifest.get("case_count") != 8:
        raise DevelopmentImportError("source must contain exactly the eight declared unique case IDs")
    if len(variants) != 16 or manifest.get("variant_count") != 16 or manifest.get("variants_per_case") != 2:
        raise DevelopmentImportError("source must contain exactly 16 variants")
    by_case: dict[str, list[dict[str, Any]]] = {cid: [] for cid in ids}
    variant_ids: set[str] = set()
    for variant in variants:
        cid = variant.get("case_id")
        vid = variant.get("variant_id")
        if cid not in by_case or not isinstance(vid, str) or vid in variant_ids:
            raise DevelopmentImportError(f"invalid or duplicate variant: {vid}")
        variant_ids.add(vid)
        by_case[cid].append(variant)
    for cid, pair in by_case.items():
        if len(pair) != 2 or {v.get("variant_type") for v in pair} != {"concentrated", "distributed"}:
            raise DevelopmentImportError(f"{cid} must have exactly one concentrated and one distributed variant")
        if {v.get("variant_id") for v in pair} != {f"{cid}-concentrated", f"{cid}-distributed"}:
            raise DevelopmentImportError(f"{cid}: source variant IDs do not match confirmed IDs")
    refs = {r.get("case_id"): r for r in references}
    if len(references) != 8 or set(refs) != set(ids):
        raise DevelopmentImportError("review references must uniquely cover all cases")
    for case in cases:
        if case.get("schema_version") != "dev-cases/1.0" or case.get("dataset_kind") != "development":
            raise DevelopmentImportError(f"{case.get('case_id')}: unsupported source case schema/kind")
    for row in variants:
        if row.get("schema_version") != "dev-cases/1.0" or row.get("dataset_kind") != "development":
            raise DevelopmentImportError(f"{row.get('variant_id')}: unsupported source variant schema/kind")
    for row in references:
        if row.get("schema_version") != "dev-cases/1.0" or row.get("dataset_kind") != "development":
            raise DevelopmentImportError(f"{row.get('case_id')}: unsupported reference schema/kind")
    return manifest, {c["case_id"]: c for c in cases}, by_case, refs


def _convert_case(case: dict[str, Any], variants: list[dict[str, Any]], reference: dict[str, Any], registry: Any) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    cid = case["case_id"]
    initial = case.get("initial_context", {})
    if set(initial) != {"anonymous_id", "self_reported_gender"} or initial["anonymous_id"] != cid:
        raise DevelopmentImportError(f"{cid}: malformed initial_context")
    raw_facts = case.get("hidden_profile", {}).get("facts")
    if not isinstance(raw_facts, list):
        raise DevelopmentImportError(f"{cid}: hidden_profile.facts must be a list")
    facts: dict[str, dict[str, Any]] = {}
    source_fact_ids: set[str] = set()
    event_ids = case.get("hidden_profile", {}).get("event_ids", [])
    if not isinstance(event_ids, list) or not all(isinstance(event_id, str) and event_id for event_id in event_ids):
        raise DevelopmentImportError(f"{cid}: event_ids must be unique strings")
    if len(event_ids) != len(set(event_ids)):
        raise DevelopmentImportError(f"{cid}: event_ids must be unique strings")
    for fact in raw_facts:
        if not isinstance(fact, dict):
            raise DevelopmentImportError(f"{cid}: facts must be objects")
        fid, status = fact.get("fact_id"), fact.get("status")
        if not isinstance(fid, str) or not fid or not isinstance(status, str) or status not in STATUSES:
            raise DevelopmentImportError(f"{cid}: malformed or duplicate fact {fid}")
        if fid in source_fact_ids:
            raise DevelopmentImportError(f"{cid}: duplicate fact {fid}")
        source_fact_ids.add(fid)
        if fact.get("event_id") is not None and fact["event_id"] not in event_ids:
            raise DevelopmentImportError(f"{cid}: fact {fid} references unknown source event")
        if fact.get("field") == "self_reported_gender":
            if fact.get("value") != initial["self_reported_gender"]:
                raise DevelopmentImportError(f"{cid}: gender fact disagrees with initial_context")
            continue
        if status == "not_defined":
            continue
        mapped_status = "known" if status == "superseded" else status
        out = {"status": mapped_status, "value": fact.get("value"), "source_status": status, "source_field": fact.get("field")}
        if fact.get("precision") is not None:
            out["precision"] = fact["precision"]
        facts[fid] = out

    required = reference.get("required_if_revealed")
    if (reference.get("reference_status") != "researcher_provisional_not_clinician_gold"
            or not isinstance(required, list) or not all(isinstance(fid, str) for fid in required)
            or not set(required) <= source_fact_ids):
        raise DevelopmentImportError(f"{cid}: malformed provisional reference or unknown fact IDs")

    catalog = case.get("patient_response_catalog")
    if not isinstance(catalog, list):
        raise DevelopmentImportError(f"{cid}: patient_response_catalog must be a list")
    for response in catalog:
        if not isinstance(response, dict):
            raise DevelopmentImportError(f"{cid}: patient responses must be objects")
        intent = response.get("intent_id")
        if response.get("event_id") is not None and response["event_id"] not in event_ids:
            raise DevelopmentImportError(f"{cid}: response {intent} references unknown source event")
        match = registry.question_for_intent(intent)
        if match is None:
            raise DevelopmentImportError(f"{cid}: no public canonical question for intent {intent}")
        for example in response.get("example_questions", []):
            if registry.resolve_intent(example, intent) is None:
                raise DevelopmentImportError(f"{cid}: source example does not match registered intent {intent}: {example}")
        reveals = response.get("reveals", [])
        if not isinstance(reveals, list) or not set(reveals) <= set(facts):
            raise DevelopmentImportError(f"{cid}: response {intent} reveals unknown, excluded, or undefined facts")

    version_docs: dict[str, Any] = {}
    for variant in variants:
        vname = "centralized" if variant["variant_type"] == "concentrated" else "distributed"
        opening_reveals = variant.get("initially_revealed_fact_ids", [])
        if not isinstance(opening_reveals, list) or not set(opening_reveals) <= set(facts):
            raise DevelopmentImportError(f"{cid}/{variant['variant_id']}: opening references excluded or missing fact")
        responses = []
        for index, source_response in enumerate(catalog, 1):
            intent = source_response["intent_id"]
            match = registry.question_for_intent(intent)
            if match is None:
                raise DevelopmentImportError(f"{cid}: no registry match for {intent}")
            reveals = [fid for fid in source_response.get("reveals", []) if fid in facts]
            target = match.target
            patterns = list(dict.fromkeys((match.canonical_question, *match.aliases, *source_response.get("example_questions", []))))
            row: dict[str, Any] = {"id": f"{variant['variant_id']}-response-{index:02d}", "target": target,
                "intent_id": intent, "question_patterns": patterns,
                "reply": source_response["answer"], "reveals": reveals,
                "source_event_id": source_response.get("event_id")}
            if source_response.get("event_id"):
                quote = _event_quote(source_response["event_id"], variant, catalog, len(event_ids))
                if quote:
                    row["event_ref"] = {"public_label": quote}
            if intent == "event_date_after_correction":
                row["requires_revealed"] = ["d5_correct"]
                row["correction_of"] = "d5_wrong"
            if intent.endswith("_repeat"):
                row["repeat_policy"] = "no_repeat"
            responses.append(row)
        spont = []
        for event in variant.get("scripted_spontaneous_events", []):
            reveal_ids = event.get("reveal_fact_ids", [])
            supersedes = event.get("supersedes", [])
            if not set(reveal_ids) <= set(facts) or not set(supersedes) <= set(facts):
                raise DevelopmentImportError(f"{cid}/{variant['variant_id']}: spontaneous event references excluded/missing fact")
            if not all(isinstance(event.get(key), str) and event[key] for key in ("event_id", "type", "trigger", "patient_message")):
                raise DevelopmentImportError(f"{cid}/{variant['variant_id']}: malformed spontaneous event")
            spont.append({k: event[k] for k in ("event_id", "type", "trigger", "patient_message", "reveal_fact_ids", "supersedes") if k in event})
        available = set(opening_reveals)
        for response in catalog:
            available.update(fid for fid in response.get("reveals", []) if fid in facts)
        for event in spont:
            available.update(event["reveal_fact_ids"])
        if available != set(facts):
            raise DevelopmentImportError(f"{cid}/{variant['variant_id']}: source facts lack a disclosure path: {sorted(set(facts)-available)}")
        version_docs[vname] = {"variant_id": variant["variant_id"], "variant_type": variant["variant_type"],
            "opening": variant["first_patient_message"], "opening_reveals": opening_reveals,
            "responses": responses, "spontaneous_events": spont}

    profile = {"version": "hiv-development-profile-v1", "case_id": cid,
        "source_private": {"case": case, "variants": variants}}
    script = {"version": "hiv-development-script-v1", "facts": facts, "versions": version_docs,
        "metadata_fact_map": {"self_gender": next(f["fact_id"] for f in raw_facts if f.get("field") == "self_reported_gender")}}
    ref = {"version": "hiv-development-reference-v1", "case_id": cid,
        "source_private": {"review_reference": reference}, "reference_status": reference.get("reference_status")}
    return profile, script, ref


def build_package(source_dir: str | Path, output_dir: str | Path, *, time_anchor: str | None = None) -> Path:
    source, output = Path(source_dir).resolve(), Path(output_dir).resolve()
    if output.exists():
        raise FileExistsError(output)
    original_bytes = {name: (source / name).read_bytes() for name in SOURCE_FILES}
    manifest, cases, variants, refs = _source(original_bytes)
    anchor = time_anchor or f"{manifest['created_date']}T00:00:00+08:00"
    try:
        parsed_anchor = datetime.fromisoformat(anchor)
    except ValueError as exc:
        raise DevelopmentImportError(f"invalid time_anchor: {anchor}") from exc
    if parsed_anchor.tzinfo is None or parsed_anchor.utcoffset() is None:
        raise DevelopmentImportError(f"time_anchor must include a timezone offset: {anchor}")
    from . import intent_mapping
    output.parent.mkdir(parents=True, exist_ok=True)
    stage_prefix = f".{output.name}-"
    stage: Path | None = None
    for _ in range(5):
        candidate = output.parent / f"{stage_prefix}{uuid.uuid4().hex}"
        try:
            # Path.mkdir inherits the parent directory's ACL on Windows. tempfile.mkdtemp
            # can instead create an OWNER RIGHTS-only ACL that blocks later Git access.
            candidate.mkdir()
            stage = candidate
            break
        except FileExistsError:
            continue
    if stage is None:
        raise FileExistsError(f"could not allocate a unique import stage under {output.parent}")
    try:
        package_files: dict[str, dict[str, str]] = {}
        package_cases = []
        for cid, case in cases.items():
            profile, script, reference = _convert_case(case, variants[cid], refs[cid], intent_mapping)
            for key, payload, version in (("profile", profile, "hiv-development-profile-v1"),
                                          ("script", script, "hiv-development-script-v1"),
                                          ("reference", reference, "hiv-development-reference-v1")):
                filename = f"{cid.lower()}_{key}.json"
                _dump(stage / filename, payload)
                package_files[filename] = {"version": version, "sha256": _sha((stage / filename).read_bytes())}
            package_cases.append({"case_id": cid, "profile": f"{cid.lower()}_profile.json", "script": f"{cid.lower()}_script.json",
                "reference_spec": f"{cid.lower()}_reference.json", "split": "development",
                "initial_metadata": {"anonymous_id": cid, "self_gender": case["initial_context"]["self_reported_gender"],
                                     "version": "development-metadata-v1"}})
        task = {"version": "hiv-development-task-v1", "core_targets": ["screening_motivation", "screening_history", "recent_sexual_activity", "event_date", "event_method", "partner_gender", "sexual_role", "condom_used", "hiv_diagnosis_status", "primary_concerns"], "max_rounds": 12, "stop_rules": ["Stop after participant requests it.", "Do not infer facts not disclosed by the participant."]}
        knowledge = {"version": "hiv-development-knowledge-v1", "sources": [], "rules": [], "status": "awaiting_reviewed_sources"}
        for name, content in (("task_policy.json", task), ("knowledge_bundle.json", knowledge)):
            _dump(stage / name, content)
            package_files[name] = {"version": content["version"], "sha256": _sha((stage / name).read_bytes())}
        provenance = {"version": "hiv-development-provenance-v1", "source_dataset_id": manifest["dataset_id"],
            "source_dataset_kind": manifest["dataset_kind"], "source_clinical_gold_status": manifest["clinical_gold_status"],
            "source_manifest_version": manifest["version"], "source_path": str(source),
            "source_schema": "dev-cases/1.0", "mapping_version": MAPPING_VERSION,
            "source_files": {name: {"path": str(source / name), "sha256": _sha(original_bytes[name])} for name in SOURCE_FILES},
            "time_anchor": anchor, "time_anchor_policy": "engineering anchor only; no case date inference"}
        _dump(stage / "provenance.json", provenance)
        package_files["provenance.json"] = {"version": provenance["version"], "sha256": _sha((stage / "provenance.json").read_bytes())}
        out_manifest = {"dataset_kind": "development", "origin_dataset_kind": manifest["dataset_kind"],
            "version": "1.0.0", "split": "development", "time_anchor": anchor,
            "task_policy": "task_policy.json", "knowledge_bundle": "knowledge_bundle.json", "files": package_files, "cases": package_cases}
        _dump(stage / "manifest.json", out_manifest)
        for name, content in original_bytes.items():
            if (source / name).read_bytes() != content:
                raise DevelopmentImportError(f"source changed during import: {name}")
        output.parent.mkdir(parents=True, exist_ok=True)
        os.rename(stage, output)
        return output
    except Exception:
        if stage.resolve().parent == output.parent and stage.name.startswith(stage_prefix) and stage != output:
            shutil.rmtree(stage, ignore_errors=True)
        raise


def _event_quote(source_event_id: str, variant: dict[str, Any], catalog: list[dict[str, Any]], event_count: int) -> str | None:
    """Return a public label only when the source answer has a literal quote in the opening."""
    opening = variant.get("first_patient_message", "")
    event_responses = [r for r in catalog if r.get("event_id") == source_event_id]

    def overlap(answer: str) -> str:
        # Longest common substring: public label is copied verbatim from a visible opening.
        previous = [0] * (len(opening) + 1)
        best = ""
        for char in answer:
            current = [0]
            for index, visible in enumerate(opening, 1):
                current.append(previous[index - 1] + 1 if char == visible else 0)
            length = max(current)
            if length > len(best):
                end = current.index(length)
                best = opening[end - length:end]
            previous = current
        return best

    specific = {"event_date": 0, "event_date_initial": 0, "event_date_after_correction": 0,
                "earlier_event": 0, "recent_event": 0, "event_method": 1}
    ordered = sorted(event_responses, key=lambda row: specific.get(row.get("intent_id"), 2))
    for response in ordered:
        quote = overlap(response.get("answer", ""))
        if len(quote.strip()) >= 4:
            return quote

    if event_count == 1:
        clauses = re.split(r"[，。！？；]", opening)
        for clause in clauses:
            if any(token in clause for token in ("性行為", "性交", "性接觸")) and len(clause.strip()) >= 4:
                return clause.strip()

    source_intents = {r.get("intent_id") for r in event_responses}
    anchors = []
    best = ""
    if "earlier_event" in source_intents:
        anchors.append("之前也有過另一段接觸")
    if "recent_event" in source_intents:
        anchors.append("最近跟伴侶有發生性行為")
    for anchor in anchors:
        if anchor in opening and len(anchor) > len(best):
            best = anchor
    if not best:
        best = max((overlap(r.get("answer", "")) for r in event_responses), key=len, default="")
    # Short generic matches such as "有性" are not reliable event anchors.
    return best if len(best.strip()) >= 4 else None
