# Versioned interview generation plan

Run the launcher from the repository root with Python's module form. Direct script invocation can put `scripts/` rather than the repository root on `sys.path` in Windows and fail to import the package. `-m scripts.run_interview_plan --validate-only` checks the immutable pilot/formal plan, dataset and knowledge-bundle hashes, and a fingerprint of the runtime source files. Pass the returned plan SHA with `--expected-plan-sha256` for every stage invocation.

```powershell
.\.venv\Scripts\python.exe -m scripts.run_interview_plan --validate-only
.\.venv\Scripts\python.exe -m scripts.run_interview_plan --stage pilot --dry-run --expected-plan-sha256 <sha-from-validation>
.\.venv\Scripts\python.exe -m scripts.run_interview_plan --stage formal --dry-run --expected-plan-sha256 <sha-from-validation>
```

Live execution uses the same plan SHA and an explicitly selected local credential file: `--stage pilot --live --expected-plan-sha256 <sha> --credential-file <local-file>`. A live formal run uses `--stage formal` after the pilot gate passes.

The dataset contains eight public synthetic profiles with only anonymous ID and gender as initial metadata, plus four approved CDC general-education sources. The model receives the visible conversation, public metadata, public task policy, and this shared source bundle; participant profiles, response catalogs, references, and hidden ledgers stay in the local simulator/evaluator. The pilot covers DEV-005 across A, A+, and B for both script versions. The formal stage covers DEV-001 through DEV-008 across the same six group/version combinations. Both stages use the same model and generation settings. The formal stage stays locked until all six pilot sessions complete with valid summaries and no technical or budget failure; `round_limit` is recorded separately and is allowed.

The plan sets local call limits of 240 pilot calls and 1,920 formal calls, with an aggregate local logical-call ceiling of 2,160. Cost values are estimate stop thresholds: $1 for the pilot, up to $4 for the formal stage, and $5 aggregate. They are not provider-side hard spending limits. Unknown usage retains the runner's per-attempt reservation in the aggregate ledger; it is never treated as zero. Repeated attempts consume remaining stage and aggregate allowances.

Run outputs, effective configs, and the aggregate ledger are written under ignored `runtime-data/interview-plan/`. The ledger records an attempt before execution, uses an exclusive lease to prevent concurrent launches, and reconciles a checkpoint after interruption. Missing or conflicting accounting evidence stops a new attempt. The source fingerprint covers runtime code rather than documentation, so documentation-only commits do not invalidate the plan.

Dry runs use the local visible-context fake and make zero model calls. Dry and live attempts have separate ledgers and output namespaces; a dry pilot cannot unlock a live formal run. Offline runs derive an explicit zero-reservation execution config and record `offline-zero-reservation-no-model-billing`; the frozen paid plan and live $0.01 unknown-usage reservation stay unchanged. Live runs require an explicit credential file and plan SHA. The launcher reads only `OPENAI_API_KEY` from that file into memory, disables automatic `.env` loading, passes a minimal environment to the child, and pins `https://api.openai.com/v1`; it does not print credentials or provider diagnostics.

The v2 simulator may not disclose every fact during a pilot. This plan does not alter cases or prompts to improve a group's result. Such omissions remain visible in the run and are reported as limitations for manual assessment.
