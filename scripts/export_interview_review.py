"""Create blinded transcript JSONL, separate mapping, and pending annotation template."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from clinical_warrant.modules.interview_evaluation.review import export_reviews


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--case-id", action="append", dest="case_ids",
                        help="Export one case; repeat to select multiple cases. Each selected case must contain all six group × variant sessions.")
    parser.add_argument("--reference-dataset",
                        help="Optional locked package used to create a provisional, blinded reference sidecar.")
    args = parser.parse_args()
    try:
        review_path, mapping_path, annotation_path = export_reviews(
            args.run, args.output, case_ids=args.case_ids, reference_dataset=args.reference_dataset)
        result = {"reviews": str(review_path.resolve()), "mapping": str(mapping_path.resolve()),
                  "annotation_template": str(annotation_path.resolve())}
        if args.reference_dataset:
            result["references"] = str(Path(str(review_path) + ".references.jsonl").resolve())
            result["provenance"] = str(Path(str(review_path) + ".provenance.json").resolve())
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(2, f"error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
