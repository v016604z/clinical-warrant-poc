from __future__ import annotations

from pathlib import Path

import pytest

from clinical_warrant.modules.interview_evaluation.dataset import load_dataset


ROOT = Path(__file__).resolve().parents[2]
V2_GENERAL_EDUCATION = (
    ROOT / "evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212"
)
V4_FIXED_SCRIPT = ROOT / "evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases"


@pytest.fixture
def v2_development_package() -> tuple[Path, dict]:
    """Load a fresh V2 package and verify its source lock against V4 for each test."""
    package = load_dataset(V2_GENERAL_EDUCATION)
    v4 = load_dataset(V4_FIXED_SCRIPT)
    assert package["manifest_sha256"] == v4["manifest"]["source_manifest_sha256"]
    return V2_GENERAL_EDUCATION, package
