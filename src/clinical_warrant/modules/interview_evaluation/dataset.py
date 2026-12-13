"""Loading and validating versioned interview experiment packages."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator


class DatasetError(ValueError):
    pass


def _json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DatasetError(f"cannot read JSON {path}: {exc}") from exc


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_dataset(root: str | Path) -> dict[str, Any]:
    root = Path(root).resolve()
    manifest_path = root / "manifest.json"
    manifest = _json(manifest_path)
    schema = {"type": "object", "required": ["dataset_kind", "version", "split", "time_anchor", "files", "cases"],
              "properties": {"dataset_kind": {"enum": ["engineering", "development", "held_out"]},
                             "version": {"type": "string", "minLength": 1}, "split": {"type": "string", "minLength": 1},
                             "time_anchor": {"type": "string", "minLength": 1}, "files": {"type": "object"}, "cases": {"type": "array"}}}
    errors = sorted(Draft202012Validator(schema).iter_errors(manifest), key=lambda e: list(e.path))
    if errors:
        raise DatasetError("invalid dataset manifest: " + "; ".join(e.message for e in errors))
    if manifest["dataset_kind"] not in {"engineering", "development", "held_out"}:
        raise DatasetError("unsupported dataset_kind")
    origin_kind = manifest.get("origin_dataset_kind")
    if origin_kind is not None and (origin_kind not in {"engineering", "development", "held_out"}
                                    or origin_kind != manifest["dataset_kind"]):
        raise DatasetError("origin_dataset_kind must match dataset_kind")
    if (manifest["dataset_kind"] == "held_out") != (manifest["split"] == "held_out"):
        raise DatasetError("held_out dataset_kind and split must agree")
    if not manifest["cases"]:
        raise DatasetError("dataset must contain at least one case")
    if any(not isinstance(c, dict) or not isinstance(c.get("case_id"), str) or not c["case_id"] for c in manifest["cases"]):
        raise DatasetError("each case needs a non-empty string case_id")
    if len({c["case_id"] for c in manifest["cases"]}) != len(manifest["cases"]):
        raise DatasetError("case_id values must be unique")
    files: dict[str, Any] = {}
    for relative, expected in manifest["files"].items():
        if not isinstance(relative, str) or not relative:
            raise DatasetError("file paths must be non-empty strings")
        if not isinstance(expected, dict) or not expected.get("version") or not expected.get("sha256"):
            raise DatasetError(f"file entry needs version and sha256: {relative}")
        path = (root / relative).resolve()
        if root not in path.parents:
            raise DatasetError(f"file path escapes package: {relative}")
        if not path.is_file():
            raise DatasetError(f"missing package file: {relative}")
        actual = sha256(path)
        wanted = expected["sha256"]
        if actual != wanted:
            raise DatasetError(f"sha256 mismatch: {relative}")
        content = _json(path)
        if not isinstance(content, dict) or content.get("version") != expected["version"]:
            raise DatasetError(f"{relative}: content version does not match manifest file version")
        files[relative] = content
    for key in ("task_policy", "knowledge_bundle"):
        ref = manifest.get(key)
        if not isinstance(ref, str) or ref not in files:
            raise DatasetError(f"manifest must reference hashed {key}")
    cases = []
    for ref in manifest["cases"]:
        if not isinstance(ref, dict) or not all(isinstance(ref.get(k), str) and ref[k] for k in ("case_id", "profile", "script", "reference_spec")):
            raise DatasetError("each case requires case_id, profile, script, and reference_spec paths")
        if ref.get("split", manifest["split"]) != manifest["split"]:
            raise DatasetError(f"case {ref['case_id']} belongs to a different split")
        metadata = ref.get("initial_metadata", {})
        if (not isinstance(metadata, dict) or set(metadata) - {"anonymous_id", "self_gender", "version"}
                or any(not isinstance(value, str) or not value for value in metadata.values())):
            raise DatasetError(f"case {ref['case_id']}: initial_metadata allows only non-empty anonymous_id, self_gender, and version strings")
        if "anonymous_id" in metadata and metadata["anonymous_id"] != ref["case_id"]:
            raise DatasetError(f"case {ref['case_id']}: initial_metadata anonymous_id must match case_id")
        try:
            profile, script, reference = (files[ref[k]] for k in ("profile", "script", "reference_spec"))
        except KeyError as exc:
            raise DatasetError(f"case references unhashed or missing file: {exc.args[0]}") from exc
        cases.append({"case_id": ref["case_id"], "profile": profile, "script": script, "reference_spec": reference,
                      "initial_metadata": {"anonymous_id": ref["case_id"], **metadata}})
        if not isinstance(profile, dict) or profile.get("case_id") != ref["case_id"]:
            raise DatasetError(f"case {ref['case_id']}: profile case_id does not match manifest")
        _validate_script(script, ref["case_id"])
        if script.get("disclosure_mode") == "fixed_script":
            from .fixed_script import validate_fixed_script
            try:
                validate_fixed_script(script, ref["case_id"])
            except (ValueError, KeyError, TypeError, IndexError) as exc:
                raise DatasetError(f"invalid fixed script: {exc}") from exc
        elif script.get("disclosure_mode") is not None:
            raise DatasetError("unsupported disclosure_mode")
    _validate_two_versions(cases)
    return {"root": root, "manifest": manifest, "files": files, "task_policy": files[manifest["task_policy"]],
            "knowledge_bundle": files[manifest["knowledge_bundle"]], "cases": cases,
            "manifest_sha256": sha256(manifest_path),
            "file_hashes": {p: v["sha256"] for p, v in manifest["files"].items()}}


def _validate_two_versions(cases: list[dict[str, Any]]) -> None:
    """If alternate scripts are supplied, their public facts and triggers must match."""
    for case in cases:
        versions = case["script"].get("versions")
        if not isinstance(versions, dict) or set(versions) != {"centralized", "distributed"}:
            raise DatasetError(f"{case['case_id']}: script must contain centralized and distributed versions")
        projections = []
        all_fact_ids = set(case["script"].get("facts", {}))
        for name, version in sorted(versions.items()):
            if not isinstance(version, dict) or not isinstance(version.get("responses"), list):
                raise DatasetError(f"{case['case_id']}: malformed script version {name}")
            normalized = [json.dumps({"target": r.get("target"), "intent_id": r.get("intent_id"),
                                      "source_event_id": r.get("source_event_id"),
                                      "legacy_event_ref": r.get("event_ref") if "source_event_id" not in r else None,
                                      "repeat_policy": r.get("repeat_policy"),
                                      "triggers": sorted(r.get("question_patterns", r.get("triggers", []))),
                                      "reply": r.get("reply"), "reveals": r.get("reveals"),
                                      "requires_revealed": r.get("requires_revealed"), "correction_of": r.get("correction_of")},
                                     sort_keys=True, ensure_ascii=False)
                          for r in version["responses"]]
            revealed = set(version.get("opening_reveals", []))
            for entry in version["responses"]:
                revealed.update(entry.get("reveals", []))
            for event in version.get("spontaneous_events", []):
                revealed.update(event.get("reveal_fact_ids", []))
            if revealed != all_fact_ids:
                raise DatasetError(f"{case['case_id']}: version {name} does not expose the same complete fact set")
            projections.append(sorted(normalized))
        if projections[0] != projections[1]:
            raise DatasetError(f"{case['case_id']}: two script versions do not preserve accessible information")
        spontaneous_projections = []
        for name, version in sorted(versions.items()):
            events = version.get("spontaneous_events", [])
            projection = {event["event_id"]: {key: event.get(key, []) for key in
                                                ("type", "patient_message", "reveal_fact_ids", "supersedes")}
                          for event in events}
            spontaneous_projections.append(projection)
        shared_event_ids = set(spontaneous_projections[0]) & set(spontaneous_projections[1])
        if any(spontaneous_projections[0][event_id] != spontaneous_projections[1][event_id]
               for event_id in shared_event_ids):
            raise DatasetError(f"{case['case_id']}: spontaneous event content differs across script versions")


def _validate_script(script: Any, case_id: str) -> None:
    if not isinstance(script, dict) or not isinstance(script.get("facts"), dict):
        raise DatasetError(f"{case_id}: script needs a facts object")
    facts = script["facts"]
    allowed_statuses = {"known", "not_obtained", "unknown", "declined", "not_applicable", "unresolved"}
    for fact_id, fact in facts.items():
        if (not isinstance(fact_id, str) or not isinstance(fact, dict) or fact.get("status") not in allowed_statuses
                or "value" not in fact or fact.get("source_status", fact.get("status")) not in
                (allowed_statuses | {"superseded", "not_defined"})):
            raise DatasetError(f"{case_id}: invalid fact {fact_id}")
    versions = script.get("versions")
    if not isinstance(versions, dict):
        raise DatasetError(f"{case_id}: versions must be an object")
    for version_name, version in versions.items():
        if not isinstance(version, dict):
            raise DatasetError(f"{case_id}: invalid version {version_name}")
        if not isinstance(version.get("opening"), str) or not version["opening"] or not isinstance(version.get("opening_reveals"), list):
            raise DatasetError(f"{case_id}: invalid opening in {version_name}")
        if not all(isinstance(item, str) for item in version["opening_reveals"]) or not set(version["opening_reveals"]) <= set(facts):
            raise DatasetError(f"{case_id}: unknown opening reveal in {version_name}")
        entries = version.get("responses")
        if not isinstance(entries, list):
            raise DatasetError(f"{case_id}: responses must be a list in {version_name}")
        ids: set[str] = set()
        for entry in entries:
            if (not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or entry["id"] in ids
                    or not isinstance(entry.get("target"), str) or not entry["target"]
                    or not isinstance(entry.get("reply"), str) or not entry["reply"].strip()
                    or not isinstance(entry.get("question_patterns"), list) or not entry["question_patterns"]
                    or not all(isinstance(q, str) and q.strip() for q in entry["question_patterns"])
                    or not isinstance(entry.get("reveals"), list) or not all(isinstance(item, str) for item in entry["reveals"])
                    or not isinstance(entry.get("requires_revealed", []), list)
                    or not all(isinstance(item, str) for item in entry.get("requires_revealed", []))):
                raise DatasetError(f"{case_id}: malformed or duplicate response in {version_name}")
            ids.add(entry["id"])
            if not set(entry["reveals"]) <= set(facts) or not set(entry.get("requires_revealed", [])) <= set(facts):
                raise DatasetError(f"{case_id}: response references unknown fact in {version_name}")
            if entry.get("correction_of") and (not isinstance(entry["correction_of"], str) or entry["correction_of"] not in facts):
                raise DatasetError(f"{case_id}: correction references unknown fact in {version_name}")
            event_ref = entry.get("event_ref")
            valid_ref = False
            if isinstance(event_ref, dict):
                if set(event_ref) == {"turn_id", "quote"}:
                    valid_ref = all(isinstance(event_ref[k], str) and event_ref[k] for k in event_ref)
                elif set(event_ref) == {"ordinal"}:
                    valid_ref = isinstance(event_ref["ordinal"], int) and not isinstance(event_ref["ordinal"], bool) and event_ref["ordinal"] > 0
                elif set(event_ref) == {"public_label"}:
                    valid_ref = isinstance(event_ref["public_label"], str) and bool(event_ref["public_label"].strip())
            if event_ref is not None and not valid_ref:
                raise DatasetError(f"{case_id}: event_ref must be a public non-empty object in {version_name}")
        spontaneous = version.get("spontaneous_events", [])
        if not isinstance(spontaneous, list):
            raise DatasetError(f"{case_id}: spontaneous_events must be a list in {version_name}")
        spontaneous_ids: set[str] = set()
        allowed_triggers = {"first_assistant_response_after_initial_utterance",
                            "first_assistant_response_after_initial_wrong_date_visible",
                            "first_assistant_response_after_event_date_initial_answer"}
        for event in spontaneous:
            if (not isinstance(event, dict) or not isinstance(event.get("event_id"), str) or not event["event_id"]
                    or event["event_id"] in spontaneous_ids
                    or event.get("type") not in {"spontaneous_correction", "spontaneous_context_reveal"}
                    or event.get("trigger") not in allowed_triggers
                    or not isinstance(event.get("patient_message"), str) or not event["patient_message"].strip()
                    or not isinstance(event.get("reveal_fact_ids"), list)
                    or not all(isinstance(item, str) and item in facts for item in event["reveal_fact_ids"])
                    or not isinstance(event.get("supersedes", []), list)
                    or not all(isinstance(item, str) and item in facts for item in event.get("supersedes", []))):
                raise DatasetError(f"{case_id}: malformed or unsupported spontaneous event in {version_name}")
            spontaneous_ids.add(event["event_id"])
        if not set(version["opening_reveals"]) <= set(facts):
            raise DatasetError(f"{case_id}: unknown opening reveal in {version_name}")
