"""Create a new immutable interview dataset package pinned to an approved bundle."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile

from clinical_warrant.modules.interview_evaluation.dataset import load_dataset
from clinical_warrant.modules.interview_evaluation.runner import _validate_live_knowledge_bundle


def lock_bundle(source_dataset: str | Path, bundle_path: str | Path, output_dir: str | Path) -> Path:
    source = Path(source_dataset).resolve()
    bundle_file = Path(bundle_path).resolve()
    target = Path(output_dir).resolve()
    if target.exists():
        raise FileExistsError(f"output already exists: {target}")
    if source == target or source in target.parents or target in source.parents:
        raise ValueError("output directory must be separate from the source dataset")

    # Validate both inputs before creating any output.
    original = load_dataset(source)
    try:
        bundle = json.loads(bundle_file.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(f"cannot read published knowledge bundle: {error}") from error
    if not isinstance(bundle, dict):
        raise ValueError("published knowledge bundle must be an object")
    _validate_live_knowledge_bundle(bundle)
    if bundle.get("status") != "approved":
        raise ValueError("only an approved knowledge bundle can be locked into a dataset")

    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=target.name + ".tmp-", dir=target.parent) as temporary:
        stage = Path(temporary) / target.name
        shutil.copytree(source, stage)
        manifest = original["manifest"]
        bundle_name = manifest["knowledge_bundle"]
        # Keep published bytes exact so the exporter's content hash remains the
        # artifact hash after locking and manifest pinning.
        bundle_bytes = bundle_file.read_bytes()
        (stage / bundle_name).write_bytes(bundle_bytes)
        manifest["files"][bundle_name] = {
            "version": bundle["version"],
            "sha256": hashlib.sha256(bundle_bytes).hexdigest(),
        }
        manifest["knowledge_bundle_lock"] = {
            "version": bundle["version"],
            "sha256": hashlib.sha256(bundle_bytes).hexdigest(),
            "source_dataset_manifest_sha256": original["manifest_sha256"],
        }
        (stage / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
        # Confirm that the package resolves and the new file hash is pinned.
        locked = load_dataset(stage)
        if locked["knowledge_bundle"] != bundle:
            raise ValueError("locked package does not contain the approved bundle")
        os.rename(stage, target)
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dataset", required=True)
    parser.add_argument("--bundle", required=True, help="Published knowledge_bundle.json")
    parser.add_argument("--output-dir", required=True, help="New versioned package directory; must not exist")
    args = parser.parse_args()
    output = lock_bundle(args.source_dataset, args.bundle, args.output_dir)
    locked = load_dataset(output)
    bundle_name = locked["manifest"]["knowledge_bundle"]
    print(json.dumps({"output_dir": str(output), "bundle_version": locked["knowledge_bundle"]["version"],
                      "bundle_sha256": locked["file_hashes"][bundle_name],
                      "manifest_sha256": locked["manifest_sha256"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
