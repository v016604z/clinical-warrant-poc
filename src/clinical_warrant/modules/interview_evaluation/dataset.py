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
    if (manifest["dataset_kind"] == "held_out") != (manifest["split"] == "held_out"):
        raise DatasetError("held_out dataset_kind and split must agree")
    if not manifest["cases"]:
        raise DatasetError("dataset must contain at least one case")
    if len({c.get("case_id") for c in manifest["cases"]}) != len(manifest["cases"]):
        raise DatasetError("case_id values must be unique")
    files: dict[str, Any] = {}
    for relative, expected in manifest["files"].items():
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
        files[relative] = _json(path)
    for key in ("task_policy", "knowledge_bundle"):
        ref = manifest.get(key)
        if not isinstance(ref, str) or ref not in files:
            raise DatasetError(f"manifest must reference hashed {key}")
    cases = []
    for ref in manifest["cases"]:
        if not isinstance(ref, dict) or not all(ref.get(k) for k in ("case_id", "profile", "script", "reference_spec")):
            raise DatasetError("each case requires case_id, profile, script, and reference_spec paths")
        if ref.get("split", manifest["split"]) != manifest["split"]:
            raise DatasetError(f"case {ref['case_id']} belongs to a different split")
        try:
            profile, script, reference = (files[ref[k]] for k in ("profile", "script", "reference_spec"))
        except KeyError as exc:
            raise DatasetError(f"case references unhashed or missing file: {exc.args[0]}") from exc
        cases.append({"case_id": ref["case_id"], "profile": profile, "script": script, "reference_spec": reference})
    _validate_two_versions(cases)
    return {"root": root, "manifest": manifest, "files": files, "task_policy": files[manifest["task_policy"]],
            "knowledge_bundle": files[manifest["knowledge_bundle"]], "cases": cases,
            "manifest_sha256": sha256(manifest_path),
            "file_hashes": {p: v["sha256"] for p, v in manifest["files"].items()}}


def _validate_two_versions(cases: list[dict[str, Any]]) -> None:
    """If alternate scripts are supplied, their public facts and triggers must match."""
    for case in cases:
        versions = case["script"].get("versions")
        if versions is None:
            continue
        if not isinstance(versions, dict) or len(versions) != 2:
            raise DatasetError(f"{case['case_id']}: script versions must contain exactly two versions")
        projections = []
        all_fact_ids = set(case["script"].get("facts", {}))
        for name, version in sorted(versions.items()):
            if not isinstance(version, dict) or not isinstance(version.get("responses"), list):
                raise DatasetError(f"{case['case_id']}: malformed script version {name}")
            normalized = [json.dumps({"target": r.get("target"), "triggers": sorted(r.get("question_patterns", r.get("triggers", []))),
                                      "reply": r.get("reply"), "event_ref": r.get("event_ref")}, sort_keys=True, ensure_ascii=False)
                          for r in version["responses"]]
            revealed = set(version.get("opening_reveals", []))
            for entry in version["responses"]:
                revealed.update(entry.get("reveals", []))
            if revealed != all_fact_ids:
                raise DatasetError(f"{case['case_id']}: version {name} does not expose the same complete fact set")
            projections.append((sorted(normalized), tuple(sorted(revealed))))
        if projections[0] != projections[1]:
            raise DatasetError(f"{case['case_id']}: two script versions do not preserve accessible information")
