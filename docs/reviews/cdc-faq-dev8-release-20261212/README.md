# CDC FAQ DEV-8 reviewed bundle release

This audit package records the exact publisher inputs and outputs for a four-source general-education subset. It is not clinical approval or individual risk guidance. The `inputs/` folders preserve the full 119-source candidate and KB run for audit replay; they do not mean all 119 sources were reviewed or approved. The runtime bundle contains only the four approved sources and zero rules.

- Candidate: `evaluation-runs/interview-knowledge/snapshot-20261209-verified`; byte-identical copy: `inputs/candidate/`.
- Source KB run: `evaluation-runs/kb-cdc/snapshot-20261209-verified`; byte-identical copy: `inputs/kb-run/`.
- Review basis: `../cdc-faq-dev8-source-evidence-20261212.json` (SHA-256 in `release_manifest.json`).
- Published bundle: `knowledge_bundle.json`; exact publisher provenance and coverage report are retained alongside it.
- New locked dataset: `../../evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212`.

## Offline publisher replay

The candidate provenance stores its original KB run path. In a new checkout, restore `inputs/kb-run/` byte-for-byte to `evaluation-runs/kb-cdc/snapshot-20261209-verified/` only if that target does not exist. If it exists, compare each file against `release_manifest.json`; stop if any hash differs. Do not overwrite it. The raw snapshot lives at the tracked `data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/`. Then run:

```powershell
python -m clinical_warrant.modules.knowledge_base.bundle_exporter publish-reviewed `
  --candidate-dir docs/reviews/cdc-faq-dev8-release-20261212/inputs/candidate `
  --reviews-jsonl docs/reviews/cdc-faq-dev8-release-20261212/review_queue.reviewed.jsonl `
  --output-dir evaluation-runs/interview-knowledge/replay2-dev8-general-education `
  --reviewer "Codex automated source review"
```

Use a new, empty output path such as `evaluation-runs/interview-knowledge/replay2-dev8-general-education`. The publisher refuses existing output paths; do not overwrite an existing replay. The published bundle bytes are deterministic for these inputs; release provenance includes publication time and will be regenerated.

## Validation

The exact candidate replay produced byte-identical `knowledge_bundle.json`, `coverage_report.json`, and publisher `review_records.jsonl`; hashes are in `release_manifest.json`. The new dataset loads with version `2.0.0`, four approved sources, and no rules. Focused tests passed: 28. The Fake-agent development smoke completed 48/48 scheduled sessions with 0 failed sessions, 480 logical calls, 0 model calls, and 90 sessions needing manual review. This is an engineering smoke result, not a model-quality result; reserved calls are not API usage.

The historical package was derived from the then-present v1 source package, which is no longer in the working tree. This release records the resulting locked dataset and hashes; it does not retain a runnable reconstruction command for that removed source. For a current lock operation, use the retained CDC package and a new output directory as described in [`docs/guides/rag-kb-usage.md`](../../guides/rag-kb-usage.md); this does not recreate the removed v1 package.

Publisher `published_bundle_sha256` is the canonical JSON digest (sorted keys, compact separators) used by provenance. `published_bundle_file_sha256` is SHA-256 of the exact UTF-8 file bytes; the dataset lock pins this file-byte hash. Both are recorded separately in `release_manifest.json`.
