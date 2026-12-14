"""Validate or run a version-locked three-group interview experiment."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

from clinical_warrant.modules.interview_evaluation import DatasetError, load_dataset, run_experiment


def runtime_versions() -> dict:
    from clinical_warrant.modules.interview.application.agents import (
        EVIDENCE_TRANSPORT_VERSION, prompt_digest, prompt_version,
    )
    from clinical_warrant.shared.domain.interview_contracts import CONTRACT_VERSION, CHECKPOINT_VERSION, REPAIR_POLICY_VERSION, Group
    root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for path in sorted([*(root / "src").rglob("*.py"), *(root / "scripts").glob("*interview*.py")]):
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    try:
        sha = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], stderr=subprocess.DEVNULL).decode().strip()
        dirty = bool(subprocess.check_output(["git", "-C", str(root), "status", "--porcelain"], stderr=subprocess.DEVNULL).strip())
    except (OSError, subprocess.CalledProcessError):
        sha, dirty = None, None
    return {"program": {"git_sha": sha, "git_dirty": dirty, "source_sha256": digest.hexdigest()},
            "contract_version": CONTRACT_VERSION,
            "evidence_transport_version": EVIDENCE_TRANSPORT_VERSION,
            "repair_policy_version": REPAIR_POLICY_VERSION,
            "checkpoint_version": CHECKPOINT_VERSION,
            "prompts": {"version": prompt_version(Group.B), "version_by_group": {
                g.value: prompt_version(g) for g in Group},
                "sha256_by_group": {g.value: prompt_digest(g) for g in Group}}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--config")
    parser.add_argument("--output")
    parser.add_argument("--validate-only", action="store_true")
    parser.add_argument("--case-id", help="Run only this case from the immutable package (use a new output path).")
    parser.add_argument("--group", choices=("A", "A+", "B"), help="Select one existing group; default schedules all groups.")
    parser.add_argument("--script-version", help="Select an existing disclosure condition; default schedules all conditions.")
    parser.add_argument("--development-smoke", action="store_true",
                        help="Use the visible-context-only offline fake for a development integration run.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Use the shared mock lifecycle without live model calls (default).")
    mode.add_argument("--live", action="store_true", help="Use the shared backend factory; requires explicit config.")
    args = parser.parse_args()
    if args.development_smoke and (not args.dry_run or args.live):
        parser.error("--development-smoke requires --dry-run")
    try:
        dataset = load_dataset(args.dataset)
        if args.validate_only:
            print(json.dumps({"valid": True, "dataset_kind": dataset["manifest"]["dataset_kind"],
                              "version": dataset["manifest"]["version"], "split": dataset["manifest"]["split"],
                              "case_count": len(dataset["cases"]), "manifest_sha256": dataset["manifest_sha256"]}, ensure_ascii=False))
            return 0
        if not args.output:
            parser.error("--output is required unless --validate-only is used")
        if args.live and not args.config:
            parser.error("--live requires --config")
        if args.development_smoke and dataset["manifest"]["dataset_kind"] != "development":
            parser.error("--development-smoke requires a dataset_kind=development package")
        config = json.loads(Path(args.config).read_text(encoding="utf-8-sig")) if args.config else {
            "model": "offline-fake", "max_rounds": 12 if args.development_smoke else 6, "max_calls": 40 if args.development_smoke else 30, "max_output_tokens": 2048,
            "time_anchor": dataset["manifest"]["time_anchor"], "max_attempts": 1,
        }
        if args.development_smoke and args.config:
            parser.error("--development-smoke uses its fixed offline config; omit --config")
        config["mode"] = "live" if args.live else "mock"
        from clinical_warrant.bootstrap.interview import build_interview_lifecycle
        factory = build_interview_lifecycle
        agent = None
        if args.development_smoke:
            from clinical_warrant.modules.interview_evaluation.smoke_agent import VisibleContextFakeAgent
            # The factory is called per scheduled group; this single strategy is deliberately shared.
            agent = VisibleContextFakeAgent()
        root = str(Path(__file__).resolve().parents[1])
        if root not in sys.path:
            sys.path.insert(0, root)
        from clinical_warrant.modules.interview_evaluation.provider_safety import critical_provider_error
        run = run_experiment(args.dataset, args.output, config=config, lifecycle_factory=factory,
                             dry_run=not args.live, version_metadata=runtime_versions(),
                             case_id=args.case_id, agent=agent,
                             group=args.group, script_version=args.script_version,
                             provider_error_check=critical_provider_error if args.live else None)
        print(json.dumps({"run_id": run["run_id"], "status": run["status"], "output": str(Path(args.output).resolve()),
                          "scheduled": len(run["schedule"]), "calls_reserved": run["calls_reserved"]}, ensure_ascii=False))
        return 0 if run["status"] == "completed" else 1
    except (DatasetError, OSError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(2, f"error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
