#!/usr/bin/env python3
"""Import the confirmed HIV interview development dataset into a C09 package."""
from __future__ import annotations

import argparse
from pathlib import Path

from clinical_warrant.modules.interview_evaluation.development import build_package


ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=ROOT / "data/incoming/dev_hiv_interview_cases_v1")
    parser.add_argument("--output", type=Path, default=ROOT / "evaluation/interview/development/dev_hiv_interview_v1")
    parser.add_argument("--time-anchor", help="Explicit ISO-8601 engineering anchor; defaults to source created_date at midnight +08:00.")
    args = parser.parse_args()
    result = build_package(args.source, args.output, time_anchor=args.time_anchor)
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
