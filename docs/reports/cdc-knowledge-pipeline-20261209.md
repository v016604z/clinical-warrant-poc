# CDC HIV FAQ Knowledge Pipeline — 2026-12-09

## Checkout version

Work was performed on branch `dev` at HEAD `a686fe25cc3c6f85b30bbf598c001df15b9cd63e`. Local `refs/heads/dev`, local `refs/remotes/origin/dev`, and read-only `git ls-remote origin refs/heads/dev` all reported the same SHA.

## Run locations and commands

- Raw snapshot: `data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/`
- Verified KB run: `evaluation-runs/kb-cdc/snapshot-20261209-verified/`
- Candidate Interview bundle: `evaluation-runs/interview-knowledge/snapshot-20261209-verified/`
- Original pre-verification KB and candidate runs remain at the same paths without the `-verified` suffix. They were not overwritten.

The first sandbox attempt stopped at `robots.txt` with Windows `WinError 10013`; it left an incomplete raw manifest. The failed command was:

```powershell
python tools/crawl_cdc_hiv_qa.py `
  --output-dir data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209 `
  --build-kb `
  --kb-output evaluation-runs/kb-cdc/snapshot-20261209 `
  --bundle-output evaluation-runs/interview-knowledge/snapshot-20261209
```

The subsequent approved network run resumed that new snapshot, rechecked robots, and completed the fetch. This is the actual successful command used to build the verified outputs. Those exact output paths now exist, so do not rerun this command verbatim:

```powershell
python tools/crawl_cdc_hiv_qa.py `
  --output-dir data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209 `
  --resume `
  --build-kb `
  --kb-output evaluation-runs/kb-cdc/snapshot-20261209-verified `
  --bundle-output evaluation-runs/interview-knowledge/snapshot-20261209-verified `
  --as-of 2026-12-09 `
  --stale-after-days 1095
```

For a future fresh collection, use a new snapshot ID and matching new KB/bundle output paths. For example:

```powershell
$snapshotId = "snapshot-$(Get-Date -Format yyyyMMdd-HHmmss)"
$asOf = Get-Date -Format yyyy-MM-dd
python tools/crawl_cdc_hiv_qa.py `
  --output-dir "data/archive/datasets/tw_cdc_hiv_qa/$snapshotId" `
  --build-kb `
  --kb-output "evaluation-runs/kb-cdc/$snapshotId" `
  --bundle-output "evaluation-runs/interview-knowledge/$snapshotId" `
  --as-of $asOf `
  --stale-after-days 1095
```

The successful run's stdout reported `complete=true`, `qa_count=119`, a valid KB run, and a candidate Bundle. A separate verification command also succeeded:

```powershell
python -m clinical_warrant.interfaces.cli kb validate --dataset evaluation-runs/kb-cdc/snapshot-20261209-verified
```

In this workspace the equivalent executable used for validation was `.venv\Scripts\python.exe`.

## Crawl and source evidence

The final raw manifest records **13/13 scoped routes with HTTP 200** (11 Q&A pages and two category listings), zero failed routes, zero manifest errors, and 119 FAQ records. The two reuse-policy pages were also captured successfully in the manifest's separate policy provenance list. FAQ count is observed from the collected pages and is not a pipeline constant. All 119 records have a source update date, ranging from 2019-07-26 through 2026-05-06.

| Source update date | FAQ count |
|---|---:|
| 2019-07-26 | 5 |
| 2019-07-28 | 7 |
| 2019-08-13 | 39 |
| 2019-08-16 | 1 |
| 2020-09-30 | 1 |
| 2020-12-03 | 2 |
| 2021-02-08 | 17 |
| 2021-03-06 | 21 |
| 2021-03-23 | 2 |
| 2021-06-25 | 6 |
| 2022-03-14 | 2 |
| 2022-03-16 | 1 |
| 2023-01-13 | 5 |
| 2023-01-16 | 1 |
| 2023-05-19 | 2 |
| 2024-02-20 | 3 |
| 2024-12-31 | 1 |
| 2025-01-06 | 2 |
| 2026-05-06 | 1 |

The initial `snapshot-20261209` KB run had 119 `snapshot_not_verified` flags even though the CLI had already checked the raw HTML against its CDC manifest. The cause was that document preparation did not receive the result of the CLI's byte-hash check. The verified run now passes only hash-verified page paths into the CDC adapter; source rows that do not come through that check remain marked unverified. The final KB has no `snapshot_not_verified` flag. An input row cannot set that verification status itself.

## KB and candidate bundle

| Measure | Result |
|---|---:|
| Input FAQ / Documents | 119 / 119 |
| Rejected / excluded Documents | 0 / 0 |
| Ready / needs-review Documents | 0 / 119 |
| Chunks | 0 |
| Quality issues | 409 |
| Missing source dates | 0 |
| Attachment dependencies | 1 |
| Candidate sources / rules | 119 / 0 |

The remaining review flags are substantive gate conditions: reuse rights are unknown for all 119 sources, 112 records exceed the configured staleness window, and 58 match the time-sensitive content heuristic. The single attachment-dependent item is also kept for review. Consequently, the KB creates no chunks; the exporter still retains every non-excluded source as a traceable, unusable candidate. Every candidate has `allowed_uses=[]`, and no rules were inferred from FAQ text. The Bundle publisher can now resolve `rights_unknown`, `staleness_review`, and `time_sensitive` only through complete, source-specific review for general-education use; time-related reasons must cite the recorded source date and current guidance. Those attestations are retained in each published source's `review_resolution` and in `review_records.jsonl`; they do not alter the original KB quality flags. Missing dates, prohibited rights, attachment dependencies, and parser/snapshot verification problems remain blocking. No human reviews have been applied to this real candidate: this Bundle is still not approved for live use by A, A+, or B.

The prior KB output without `-verified` retains 119 needs-review documents, 528 issues, and the earlier preparation-stage snapshot warnings. It is preserved as an earlier run; use the `-verified` KB and candidate paths above for the corrected evidence flow. The first successful command's console summary did not include a rule count and showed it as null; the saved candidate JSON was checked and has `rules: []` (zero rules). The exporter now reports the rule count explicitly.

## DEV case source coverage

Counts below are keyword matches in the exported question, answer, and cleaned text. They do not measure evidence sufficiency or clinical applicability. Full matching FAQ names and source IDs are in `evaluation-runs/interview-knowledge/snapshot-20261209-verified/coverage_report.json`.

| Case | Matched source count | Search gaps / follow-up |
|---|---:|---|
| DEV-001 | 39 | Non-transmission coverage needs review. |
| DEV-002 | 17 | Testing-method coverage needs review. |
| DEV-003 | 13 | General screening coverage needs review. |
| DEV-004 | 45 | No keyword gap; relevance and sufficiency unassessed. |
| DEV-005 | 34 | No keyword gap; relevance and sufficiency unassessed. |
| DEV-006 | 15 | No keyword gap; relevance and sufficiency unassessed. |
| DEV-007 | 48 | Drug interaction information requires additional official medication sources. |
| DEV-008 | 17 | No keyword gap; relevance and sufficiency unassessed. |

No DEV case data, hidden profile details, or reference answers were added to the public candidate Bundle.

## Offline verification and remaining limits

Offline crawler fixtures produce a variable FAQ count and exercise tables, lists, attachments, null source dates, raw snapshot hashes, KB conversion, chunk references, and candidate Bundle provenance. A tampered HTML snapshot is rejected by the KB CLI hash check. Tests do not depend on a checked-in 119-record snapshot, which this checkout does not contain.

Validated suites:

- `.venv\Scripts\python.exe -m pytest tests/test_cdc_hiv_qa_crawler.py tests/test_kb_adapters.py tests/test_kb_cdc_e2e.py tests/test_kb_preparation.py tests/test_kb_cli.py -q` — 102 passed.
- `.venv\Scripts\python.exe -m pytest tests -k kb -q` — 251 passed, 688 deselected.
- `.venv\Scripts\python.exe -m pytest tests/interview tests/interview_evaluation tests/test_interview_integration.py tests/test_interview_contracts.py -q` — 98 passed, including the 48-session development dry-run.
- `.venv\Scripts\python.exe -m pytest tests/interview_evaluation/test_bundle_lock.py tests/interview_evaluation/test_runner.py -q` — 25 passed.
- `.venv\Scripts\python.exe -m pytest tests/test_kb_adapters.py tests/test_kb_cdc_e2e.py tests/test_cdc_hiv_qa_crawler.py tests/test_interview_knowledge_bundle_exporter.py -q` — 73 passed.

Initially, the crawler tests were skipped because `beautifulsoup4` was unavailable in `.venv`, and archive-dependent KB tests failed because the checkout does not contain the documented 119-record source archive. After the virtual environment dependencies were made available and those tests were updated to generate offline snapshots from HTML fixtures, the listed suites passed. The initial network-denied attempt was recorded separately from the successful authorized resume. No OpenAI paid API, formal evaluation cases, frontend, commit, push, or deployment was used. The source FAQ collection and pipeline do not establish clinical accuracy or expert review.
