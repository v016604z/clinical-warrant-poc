"""Recompute archived human statistics into a new directory, using no external API."""
from __future__ import annotations

import argparse
import importlib.util
from pathlib import Path
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="A new output directory outside this archive.")
    args = parser.parse_args()
    archive = Path(__file__).resolve().parent
    output = args.output.resolve()
    if output == archive or archive in output.parents:
        parser.error("choose a new directory outside the immutable archive")
    if output.exists():
        parser.error("output already exists; archived and previous results will not be overwritten")
    source = archive / "analysis/recompute_analysis.py"
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("fixed_script_archived_human_analysis", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    output.mkdir(parents=True, exist_ok=False)
    module.OUT = output
    module.main()


if __name__ == "__main__":
    main()
