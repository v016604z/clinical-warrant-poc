# Live Development Pilot v2: Engineering Report

**Status: pilot gate failed.** This is one live-model engineering pilot over a synthetic development case, scheduled as six group × script-version conditions. It is not a completed experiment, not a clinical evaluation, and not the formal 48-session run.

## Run outcome

The run scheduled all six conditions. Two completed with a successful model summary after reaching the 12-round limit; four ended in technical failure and have failed summary status. The pilot gate therefore did not pass. The 12-round limit is recorded separately from technical failure.

| Group | Script version | Session status / end reason | Rounds | Model calls | Input tokens | Output tokens | Estimated cost | Summary status | Sanitized diagnostic class |
|---|---|---|---:|---:|---:|---:|---:|---|---|
| A | centralized | completed / round_limit | 12 | 13 | 123,875 | 3,303 | $0.0140390 | succeeded | — |
| A | distributed | failed / technical_failure | 1 | 2 | 15,234 | 1,059 | $0.0020529 | failed | JSONDecodeError; parser detail withheld |
| A+ | centralized | failed / technical_failure | 1 | 2 | 15,436 | 4,608 | $0.0038476 | failed | incomplete response / max_output_tokens |
| A+ | distributed | completed / round_limit | 12 | 13 | 123,791 | 4,289 | $0.0145236 | succeeded | — |
| B | centralized | failed / technical_failure | 1 | 2 | 16,365 | 1,537 | $0.0024050 | failed | ValueError; source-reference visibility validation category |
| B | distributed | failed / technical_failure | 1 | 2 | 16,279 | 2,152 | $0.0027039 | failed | ValueError; source-reference visibility validation category |

The 34 usage records all contained input and output token counts. Totals are 310,980 input tokens and 16,948 output tokens. The usage-based estimate is $0.039572, recomputed with the run's configured rates: input tokens × $0.0001 / 1,000 plus output tokens × $0.0005 / 1,000. The run recorded `cost_complete=true`, known cost subtotal $0.039572, and budget charge $0.039572. This is an estimate, not an invoice or provider-side spending cap.

The run config reserved up to 240 pilot calls and used a $1 estimated stop threshold. The reviewed protocol's formal allowance is 1,920 calls / $4 estimated threshold, with 2,160 calls / $5 total across both stages. No formal-stage calls or cost were recorded. This failed pilot does not unlock the formal stage.

## Launcher checkpoint and ledger

Before the six-session run, the launcher wrote a separate `launcher_failure_checkpoint_v1` artifact. It records `ModuleNotFoundError` during `before_child_spawn`, `api_calls_possible=false`, zero reserved calls, and zero known cost. Its schedule count is zero, so it is not a session, model run, or part of the six-condition result.

The live ledger has two pilot attempts: the zero-call launcher checkpoint and the six-session run. Both have `attempt_passed=false`; the second attempt records 34 reserved calls, two round-limit sessions, four technical/budget failures, and four failed summaries. The ledger does not contain a formal attempt.

The diagnostics above are restricted to safe exception classes and allowlisted failure categories. Raw provider output, error text, transcripts, summaries, anonymous IDs, references, and credentials are not reproduced here. Root-cause diagnosis is still in progress; this report does not infer causes beyond the recorded categories.

## Ratings and interpretation

No human annotations were made. All ten human metrics remain pending; no zero scores, N/A values, or manual quality ratings are assigned in this report. The two model summaries marked `succeeded` are runner status only, not human-validated results.

The separate zero-model-call DRY TEST packet is not part of this live pilot and must not be used as human evidence or to unlock a stage. The formal 48-session run has not started. No model-quality, comparative-efficacy, or clinical-performance conclusion is made.

## Reproducibility and provenance

- Live run: `runtime-data/interview-plan/58d1bcf4aba4d71e/live/runs/run-pilot-1797068627-831a60d5f5.json`
- Live ledger: `runtime-data/interview-plan/58d1bcf4aba4d71e/live/ledger.json`
- Zero-call launcher checkpoint: `runtime-data/interview-plan/58d1bcf4aba4d71e/live/runs/run-pilot-1797068301-1f7f664705.json`
- Run SHA-256: `03e2120f0ee20f7d6d4570d8aca03b82367a86f53afe086bf062e0810ab793b0`
- Ledger SHA-256: `3b6d52f829ff13fd89f16c824e04ef6aeb63850b6b5be3626f183abecc28d6a6`
- Launcher checkpoint SHA-256: `39c8cac3b20eada635cd43eaa08390a957883123b042703b391301d22eb27231`
- Plan SHA-256: `58d1bcf4aba4d71edd7bd3f8e4794a118ca662c12555c60421e99b883fa209f0`
- Frozen plan source fingerprint: `ffc7fc7958943665582b83dbe6e573d8a8649fa4c620ca12802a0cd15835be98`
- Pilot config SHA-256: `5608980a42a3e9282e0e12093bb4f50f4ca5baee4aa05dd7c3c5c383cbaabd80`
- Dataset manifest SHA-256: `f92399a8aa8917ebf1fd9dba1d2a42c1b40cb8af2f4712f206c73680596b1bfa`
- Knowledge bundle SHA-256: `97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba`
- Runtime git revision: `6c78faf6b444836bb7b28512ba55a7ff550a1009`; runtime source SHA-256: `87bb6deb97f495376fa328fbf1d36327f34ab34623d6196dd3d0487c94e44c27`
- Contract: `interview.v1`; prompt set: `interview-prompts.v2`
- Prompt SHA-256: A `12ef1f645ed707ad9223a28df39e9144c76da9b4a25cbf96ba8ea8bb6a191237`; A+ `647efb042a77b1af28f5c18372aadc2e92e76f3a64077a6d2af562fd4f6a4310`; B `f1ae31f82291a964e7d80e0ab1b03ca498374bc7a3c71b36b82866ab97bbd35e`

Generation settings were `gpt-6-luna`, `reasoning_effort=none`, `max_output_tokens=4096`, default service tier, 12 rounds, 40 calls per session, and one attempt. Complete raw runtime artifacts remain in the gitignored `runtime-data/interview-plan/` tree for local reproduction; this report contains only engineering aggregates, allowlisted diagnostic categories, and hashes.

## Follow-up output size guard

After this run, the shared public response schema gained conservative field and array bounds to reduce the chance that unusually large structured outputs consume the 4,096-token response budget. These bounds apply equally to A, A+, and B public responses; final summaries and B extraction remain unchanged. They reduce output-size risk but do not guarantee completion within the token budget, and this follow-up does not establish that output length caused the pilot failures.
