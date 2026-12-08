"""Validate blind annotations and produce descriptive per-case paired results."""
from __future__ import annotations

import argparse
import json

from clinical_warrant.modules.interview_evaluation.reporting import write_report
from clinical_warrant.modules.interview_evaluation.scoring import score_experiment


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--mapping", required=True)
    parser.add_argument("--annotations", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        report = score_experiment(args.run, args.mapping, args.annotations)
        json_path, markdown_path = write_report(report, args.output)
        print(json.dumps({"json_report": str(json_path.resolve()), "markdown_report": str(markdown_path.resolve())}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(2, f"error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
