"""Create blinded transcript JSONL, separate mapping, and pending annotation template."""
from __future__ import annotations

import argparse
import json

from clinical_warrant.modules.interview_evaluation.review import export_reviews


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    try:
        review_path, mapping_path, annotation_path = export_reviews(args.run, args.output)
        print(json.dumps({"reviews": str(review_path.resolve()), "mapping": str(mapping_path.resolve()),
                          "annotation_template": str(annotation_path.resolve())}, ensure_ascii=False))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        parser.exit(2, f"error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
