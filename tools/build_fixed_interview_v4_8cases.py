"""Build the eight-case fixed-disclosure package from locked source packages."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE_V2 = ROOT / "evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212"
SOURCE_V3 = ROOT / "evaluation-results/fixed-script-48/researcher-only/raw/source-packages/v3"
# Preserve the original v4 provenance field, independently of the archived copy's location.
V3_ORIGIN = "evaluation/interview/development/dev_hiv_interview_v3_fixed_script_20261213"
V3_MANIFEST_SHA256 = "204bda73fc3b37e3127bd75503eba3d7bfe8ec99b4b23c7360229d900ce0019d"
TARGET = ROOT / "evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases"
CASE_IDS = tuple(f"DEV-{n:03}" for n in range(1, 9))
LEGACY_CASES = ("DEV-003", "DEV-005", "DEV-006", "DEV-007")
NEW_CASES = ("DEV-001", "DEV-002", "DEV-004", "DEV-008")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_json(path: Path, value) -> bytes:
    data = (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    path.write_bytes(data)
    return data


def _source_excerpt(source_text: str, excerpt: str, label: str) -> str:
    if not excerpt or source_text.count(excerpt) != 1:
        raise ValueError(f"{label}: expected one exact source excerpt")
    return excerpt


def _batch(variant, response_indexes):
    responses = variant["responses"]
    return {
        "text": "".join(responses[index]["reply"] for index in response_indexes),
        "reveals": list(dict.fromkeys(
            fact for index in response_indexes for fact in responses[index]["reveals"])),
        "source_fragments": [f"response:{index}" for index in response_indexes],
    }


def _steps(script, variant_name):
    variant = script["versions"][variant_name]
    steps = [{"text": variant["opening"], "reveals": list(variant["opening_reveals"]),
              "source_fragments": ["opening"]}]
    cid = script["case_id"]
    if cid == "DEV-002" and variant_name == "distributed":
        steps[0]["reveals"] = [fact for fact in steps[0]["reveals"] if fact != "d2_motive"]
        steps[0]["partial_reveals"] = {"d2_motive": variant["opening"]}
    if cid == "DEV-008" and variant_name == "centralized":
        steps[0]["reveals"] = [fact for fact in steps[0]["reveals"] if fact != "d8_diagnosis"]
        steps[0]["partial_reveals"] = {"d8_diagnosis": variant["opening"]}
    if cid == "DEV-001":
        if variant_name == "centralized":
            steps.append(_batch(variant, [4]))
        else:
            steps.extend((_batch(variant, [0, 1]), _batch(variant, [4])))
    elif cid == "DEV-002":
        if variant_name == "distributed":
            # The first response supplies the prior test; the next anchors the event date.
            date_step = _batch(variant, [1])
            steps.extend((_batch(variant, [0]), date_step, _batch(variant, [3, 4, 5, 6])))
    elif cid == "DEV-004":
        if variant_name == "distributed":
            steps.append(_batch(variant, [2, 4]))
    elif cid == "DEV-008":
        event = variant.get("spontaneous_events", [])[0] if variant.get("spontaneous_events") else None
        if variant_name == "distributed":
            if event is None:
                raise ValueError("DEV-008 distributed needs its existing context-reveal event")
            steps.append({"text": event["patient_message"],
                          "reveals": [fact for fact in event["reveal_fact_ids"] if fact != "d8_diagnosis"],
                          "partial_reveals": {"d8_diagnosis": event["patient_message"]},
                          "source_fragments": ["event:0"]})
        # Keep the existing explicit diagnosis wording and the two unknown laboratory values visible.
        steps.extend((_batch(variant, [1]), _batch(variant, [4]),
                      _batch(variant, [5]), _batch(variant, [6])))
    else:
        raise ValueError(f"unsupported new case: {cid}")
    from clinical_warrant.modules.interview_evaluation.fixed_script import END_MESSAGE
    steps.append({"text": END_MESSAGE, "reveals": [], "source_fragments": []})
    return steps


def build(target=TARGET):
    from clinical_warrant.modules.interview_evaluation.dataset import load_dataset

    target = Path(target).resolve()
    if target.exists():
        raise FileExistsError(f"refusing to overwrite {target}")
    v2 = load_dataset(SOURCE_V2)
    v3 = load_dataset(SOURCE_V3)
    if v3["manifest_sha256"] != V3_MANIFEST_SHA256:
        raise ValueError("archived v3 manifest does not match the original v4 source lock")
    source_v2_manifest = v2["manifest"]
    source_v3_manifest = v3["manifest"]
    target.mkdir(parents=True)

    # Shared public inputs and the already-fixed cases come from the locked v3 package.
    fixed_review_name = source_v3_manifest["fixed_review"]
    files = {}
    needed_shared = [source_v3_manifest["task_policy"], source_v3_manifest["knowledge_bundle"], fixed_review_name]
    for name in needed_shared:
        data = (SOURCE_V3 / name).read_bytes()
        (target / name).write_bytes(data)
        descriptor = source_v3_manifest["files"][name]
        files[name] = {"version": descriptor["version"], "sha256": _sha(data)}

    v3_cases = {case["case_id"]: case for case in source_v3_manifest["cases"]}
    v2_cases = {case["case_id"]: case for case in source_v2_manifest["cases"]}
    v2_scripts = {case["case_id"]: v2["files"][case["script"]] for case in source_v2_manifest["cases"]}
    case_refs = []
    fragment_trace = {}

    for cid in CASE_IDS:
        if cid in LEGACY_CASES:
            source_case = v3_cases[cid]
            refs = {key: source_case[key] for key in ("profile", "script", "reference_spec")}
            for name in refs.values():
                data = (SOURCE_V3 / name).read_bytes()
                (target / name).write_bytes(data)
                descriptor = source_v3_manifest["files"][name]
                if _sha(data) != descriptor["sha256"]:
                    raise ValueError(f"source hash mismatch before copying {cid}/{name}")
                files[name] = {"version": descriptor["version"], "sha256": _sha(data)}
            case_refs.append(deepcopy(source_case))
            continue

        source_case = v2_cases[cid]
        refs = {key: source_case[key] for key in ("profile", "script", "reference_spec")}
        for key in ("profile", "reference_spec"):
            name = refs[key]
            data = (SOURCE_V2 / name).read_bytes()
            (target / name).write_bytes(data)
            files[name] = {"version": source_v2_manifest["files"][name]["version"], "sha256": _sha(data)}

        script_name = refs["script"]
        script = deepcopy(v2_scripts[cid])
        script["case_id"] = cid
        script.update(version="hiv-development-fixed-script-v4", disclosure_mode="fixed_script",
                      source_script_sha256=v2["file_hashes"][script_name])

        if cid == "DEV-001":
            centralized = script["versions"]["centralized"]
            distributed = script["versions"]["distributed"]
            sentence = _source_excerpt(centralized["opening"],
                "前幾天去公共澡堂看到水裡有白帶狀的東西，我怕這樣會感染愛滋病。", cid)
            distributed["opening"] = sentence
            fragment_trace[cid] = [{"target": "versions.distributed.opening", "source_dataset": "v2",
                "source_file": script_name, "source_field": "versions.centralized.opening",
                "source_excerpt": sentence, "source_excerpt_sha256": _sha(sentence.encode("utf-8"))}]
        elif cid == "DEV-004":
            centralized = script["versions"]["centralized"]
            distributed = script["versions"]["distributed"]
            refusal = _source_excerpt(centralized["opening"], "但我不想談自己是什麼角色。", cid)
            distributed["opening"] += refusal
            distributed["opening_reveals"].append("d4_role")
            fragment_trace[cid] = [{"target": "versions.distributed.opening", "source_dataset": "v2",
                "source_file": script_name, "source_field": "versions.centralized.opening",
                "source_excerpt": refusal, "source_excerpt_sha256": _sha(refusal.encode("utf-8")),
                "transformation": "append_exact_source_excerpt"}]

        for name, variant in script["versions"].items():
            variant["fixed_messages"] = _steps({**script, "case_id": cid}, name)
        data = _write_json(target / script_name, script)
        files[script_name] = {"version": script["version"], "sha256": _sha(data)}
        case_refs.append(deepcopy(source_case))

    provenance = {
        "source_packages": {
            "v2": {"path": str(SOURCE_V2.relative_to(ROOT)).replace("\\", "/"),
                   "manifest_sha256": v2["manifest_sha256"]},
            "v3": {"path": V3_ORIGIN,
                   "manifest_sha256": v3["manifest_sha256"]},
        },
        "legacy_case_byte_copy_source": "v3",
        "new_case_source": "v2 profile, script, and reference spec; fixed messages use only source opening/response/event fragments",
        "source_script_hashes": {cid: v2["file_hashes"][v2_cases[cid]["script"]] for cid in NEW_CASES},
        "source_excerpt_trace": fragment_trace,
        "normalization_notes": {
            "DEV-002": "distributed opening only partially supports the motive fact; retain the exact date and full fact at the existing dated response",
            "DEV-008": "the opening and spontaneous reveal express self-reported diagnosis but do not say medical staff confirmed it; the existing response supplies that exact detail",
            "fact_values_are_labels": "normalized values and reference criteria do not replace evidence in visible text",
        },
        "clinical_review_status": "pending",
        "clinical_review_required": True,
        "generated_by": "tools/build_fixed_interview_v4_8cases.py",
        "generator_version": "1.0.0",
    }
    manifest = {
        "dataset_kind": "development", "origin_dataset_kind": "development",
        "version": "4.0.0", "split": "development",
        "time_anchor": source_v2_manifest["time_anchor"],
        "disclosure_mode": "fixed_script",
        "source_dataset": str(SOURCE_V2.relative_to(ROOT)).replace("\\", "/"),
        "source_manifest_sha256": v2["manifest_sha256"],
        "legacy_source_dataset": V3_ORIGIN,
        "legacy_source_manifest_sha256": v3["manifest_sha256"],
        "task_policy": source_v3_manifest["task_policy"],
        "knowledge_bundle": source_v3_manifest["knowledge_bundle"],
        "fixed_review": fixed_review_name,
        "files": files, "cases": case_refs, "provenance": provenance,
    }
    _write_json(target / "manifest.json", manifest)
    package = load_dataset(target)
    if len(package["cases"]) != 8:
        raise ValueError("generated package must contain eight cases")
    for cid in LEGACY_CASES:
        for key in ("profile", "script", "reference_spec"):
            source_name = v3_cases[cid][key]
            if (SOURCE_V3 / source_name).read_bytes() != (target / source_name).read_bytes():
                raise ValueError(f"legacy case changed during copy: {cid}/{key}")
    total_new_messages = sum(
        len(package_case["script"]["versions"][version]["fixed_messages"])
        for package_case in package["cases"] if package_case["case_id"] in NEW_CASES
        for version in ("centralized", "distributed"))
    if total_new_messages > 35:
        raise ValueError(f"new-case fixed message count {total_new_messages} exceeds 35")
    print(f"built {target}; cases=8; new_case_variant_messages={total_new_messages}")


if __name__ == "__main__":
    build()
