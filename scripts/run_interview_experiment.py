"""Validate or run a version-locked three-group interview experiment."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from clinical_warrant.modules.interview_evaluation import DatasetError, load_dataset, run_experiment


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", required=True)
    parser.add_argument("--config")
    parser.add_argument("--output")
    parser.add_argument("--validate-only", action="store_true")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Use the shared mock lifecycle without live model calls (default).")
    mode.add_argument("--live", action="store_true", help="Use the shared backend factory; requires explicit config.")
    args = parser.parse_args()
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
        config = json.loads(Path(args.config).read_text(encoding="utf-8-sig")) if args.config else {
            "model": "offline-fake", "max_rounds": 6, "max_calls": 30, "max_output_tokens": 2048,
            "time_anchor": dataset["manifest"]["time_anchor"], "max_attempts": 1,
        }
        config["mode"] = "live" if args.live else "mock"
        from clinical_warrant.bootstrap.interview import build_interview_lifecycle
        factory = build_interview_lifecycle
        run = run_experiment(args.dataset, args.output, config=config, lifecycle_factory=factory, dry_run=not args.live)
        print(json.dumps({"run_id": run["run_id"], "status": run["status"], "output": str(Path(args.output).resolve()),
                          "scheduled": len(run["schedule"]), "calls_reserved": run["calls_reserved"]}, ensure_ascii=False))
        return 0 if run["status"] == "completed" else 1
    except (DatasetError, OSError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(2, f"error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
