# DEV005 live pilot iterations (2026-12-12)

> **Historical scope:** This report covers only the first four DEV-005 live pilot rounds on 2026-12-12. Progress, gate, budget, authorization, and unresolved-error statements below describe that historical snapshot, not the current project state. The original records are retained unchanged.
>
> **Follow-up as of 2026-12-13:** The subsequently reproduced B-extract HTTP 400 compatibility issue was addressed by replacing dialogue literals in the provider Schema with indexed evidence and retaining local validation. The exploratory 48-session formal experiment has completed, with 37 valid summaries and 11 retained failures; human review is pending. See the [current generation plan](../validation/interview-generation-plan.md) for current gate and budget status.

This report records engineering run outcomes for four live pilot iterations. It contains run identifiers, checksums, aggregate token and cost fields, and allowlisted failure categories. It does not contain dialogue, participant identifiers, references, provider response bodies, or credentials.

## Scope and interpretation

Each run used the approved `gpt-6-luna` configuration with `reasoning_effort=none`, `service_tier=default`, and a 4096 output-token limit. All four runs ended with `status=failed`; successful summaries below describe run completion only. They do not establish research metric results, clinical performance, or clinical validity. The 48-session formal run has not run, the fixed 24-session formal human packet has not been generated, and all ten human metrics remain pending.

The source/plan fingerprints changed across iterations. The third pilot exposed a recurring B-central temporal value mismatch and a B-distributed dialogue source quote mismatch. The fourth pilot ran with deterministic time projection from validated visible source text and canonical full-turn dialogue quotes (commit `327c97b`) and the frozen protocol carry-forward (commit `9a11245`); the pilot still failed, including a B-central `unsupported_time_precision` failure. These changes have not established a successful pilot gate. See the [source contract](../validation/interview-source-contract.md) and [second pilot report](dev005-live-pilot-v2-20261212.md).

## Run records

| Iteration | Runtime run artifact | Plan SHA-256 | Source fingerprint SHA-256 | Run artifact SHA-256 | Sessions | Model calls | Known input tokens | Known output tokens | Known cost | Budget charge | Cost complete | Summary status |
|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|---|
| 1 | `58d1bcf4aba4d71e/live/runs/run-pilot-1797068627-831a60d5f5.json` | `58d1bcf4aba4d71edd7bd3f8e4794a118ca662c12555c60421e99b883fa209f0` | `ffc7fc7958943665582b83dbe6e573d8a8649fa4c620ca12802a0cd15835be98` | `03e2120f0ee20f7d6d4570d8aca03b82367a86f53afe086bf062e0810ab793b0` | 6 | 34 | 310,980 | 16,948 | $0.0395720 | $0.0395720 | yes | succeeded 2 / failed 4 |
| 2 | `6b1950c9a3f4b951/live/runs/run-pilot-1797070114-c2d2c21d6c.json` | `6b1950c9a3f4b951b6531dce70096e2167c306e574474ac23126e5b81b95c049` | `c144f4b9c5d29693e1b8cc5818dfddf97ece220a009adf9a562a74bbadafd432` | `3d63d897377bb412419905f55addacdbd840c5cc7da57770b89fe94bfc3145ed` | 6 | 39 | 347,698 | 10,697 | $0.0401183 | $0.0401183 | yes | succeeded 2 / failed 4 |
| 3 | `28b44cdea69883fa/live/runs/run-pilot-1797071418-fe4ded4ff9.json` | `28b44cdea69883fa1ab62648b5ad1748453dbb30903eb748b12a8bcc07183090` | `0948c21c617d66702dd9a7644e338ccf08a0346090cb5b854062bd76b4b43441` | `3f108fab3646a926a80eb4b1b2a274f86295526122a84d9467716a068beaf21c` | 6 | 58 | 570,546 | 27,579 | $0.0708441 | $0.0708441 | yes | succeeded 4 / failed 2 |
| 4 | `fd4dabce019c42ed/live/runs/run-pilot-1797073387-3ba28bacca.json` | `fd4dabce019c42ed7d6eb2f1f95fc9931ab850bdc029da5fc2fdea9f1e0ff704` | `7604574c0019ac44c8a6029c4bced78bf4a0ffa7c5b93bd37fcb0de3534b1fb6` | `9d2d43b2d2b4087677c69def447ae2799a41e3f036ddf588efef22717450824c` | 6 | 42 | 367,746 | 15,259 | $0.0444041 | $0.0544041 | no | succeeded 2 / failed 4 |
| **Total** |  |  |  |  | **24** | **173** | **1,596,970** | **70,483** | **$0.1949385** | **$0.2049385** | **no** | **succeeded 10 / failed 14** |

The fourth run has one call without usage data; its input/output token totals show only 41 calls with recorded usage. The budget charge includes a $0.01 reservation for that unknown call. The first three run artifacts report `cost_complete=true`; the fourth reports `false`. Across the 24 terminal outcomes, 13 have `technical_failure`, 10 have `round_limit`, and one has `human_handoff`; the latter 11 are nontechnical terminal outcomes. Costs are estimates from recorded run ledger fields, not invoices. Successful summaries do not mean research metrics or human review are complete.

## Safe failure summary

- **Iteration 1:** summary status was succeeded for two sessions and failed for four, all four with technical failure status. The prior iteration report contains the safe failure breakdown.
- **Iteration 2:** four technical failures included `unsupported_end_reason`, `json_decode`, `time_value_mismatch`, and `metadata_quote_mismatch`; two sessions completed successfully.
- **Iteration 3:** two B sessions failed: B-central reported a temporal value that did not preserve the validated cited source text, and B-distributed reported `dialogue_source_quote_mismatch`. Four summaries succeeded.
- **Iteration 4:** A-central returned a completed `respond` call with a non-JSON prefix category (`other`, 542 characters; 273 output tokens). A+-central reached `round_limit` and then failed finalization with a required section missing. B-central failed extraction on `unsupported_time_precision`. B-distributed failed on an HTTP 400 `BadRequestError` without recorded provider error code, parameter, response ID, or usage. Three calls in that B-distributed session had known usage costing $0.004964; the fourth is charged at its $0.01 unknown-usage reservation. The HTTP 400 cause is unresolved and is not attributed to quota, credentials, or clinical behavior.

Only allowlisted technical categories are named here. Detailed runtime error payloads remain in ignored runtime artifacts.

An offline schema audit of the B-distributed failing request counted 71 properties, depth 5, 52 enum values, and 1,604 total enum-string characters. Those counts are below the documented Structured Outputs constraints, so schema size is not a supported explanation for the HTTP 400. The provider `code` and `param` are still missing and require log evidence. The [official Structured Outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs) describes the supported schema constraints.

The offline source correction is in commit `bdf3e9e`: it aligns `time_precision` with the local enum and uses the v4 fixed seven-key summary wire projected into the existing domain representation. It has not run or been live-validated. This does not resolve the fourth run's HTTP 400 or establish a successful pilot gate.

## API log cross-check for iteration 4

A local researcher-only handoff is at `runtime-data/api-review-handoff-fd4dabce-1797073387/researcher-only/`. The diagnostics JSON SHA-256 is `84ba6f911c5ce9ab61f10317cd46c45fc96c3058d4c351e6927c1cfb9395aa34`; the user-facing README is `README.md` with SHA-256 `a031d7e05c6fc98b217f58ca487b8c204e04bcdf4af1ac032ff8e3f72863b875`. The handoff contains only the calls' available safe identifiers, request settings, timestamps, and shape diagnostics. Provider IDs are not copied into this report. The manual check asks whether the service accepted the strict `text.format.schema` request for each call and, for the HTTP 400, whether logs expose a safe `code` and `param`. The request used `store=false`; the handoff does not assume response bodies are retrievable from a dashboard. No new API call or key action is part of this check. For troubleshooting requests and latency, see [OpenAI API troubleshooting guidance](https://help.openai.com/en/articles/1000499-troubleshooting-api-errors-and-latency).

## Launcher checkpoint

A separate pre-child launcher checkpoint failed with `ModuleNotFoundError` before a child process was spawned. It reserved zero calls and incurred zero model cost; no provider request was possible. It is excluded from the four-run totals of 24 sessions and 173 calls. Its runtime artifact SHA-256 is `39c8cac3b20eada635cd43eaa08390a957883123b042703b391301d22eb27231`.

## Budget accounting

The total authorization for this work is 2,160 calls with a $5 estimated stop threshold. The current allocation is 300 pilot calls / $1 estimated stop threshold and 1,860 formal calls / $4 estimated stop threshold. The four pilot attempts used 173 calls. Their known usage subtotal is $0.1949385; including the one $0.01 unknown-usage reservation, the recorded budget charge is $0.2049385. Within the current allocation, 127 pilot calls / $0.7950615 and 1,860 formal calls / $4 remain, or 1,987 calls / $4.7950615 total. These stage thresholds are estimates, not guarantees of maximum actual spend.

## Offline candidate plan

The current candidate plan SHA-256 is `9dc166eff469bbeab38019fd1c6648ece02c246cb0b6388afdb6e620c8f210d9`; its source fingerprint is `132fe52f9847b396999d271c0247d1f7c136f544a62fad30f79efa79971ef43b`. It carries five failed attempts and retains the fourth run's `cost_complete=false` and $0.01 unknown-usage reservation. The fd4 predecessor snapshot is pinned at `fd4dabce019c42ed7d6eb2f1f95fc9931ab850bdc029da5fc2fdea9f1e0ff704`. The candidate passes offline validation and 48 plan-focused tests but has not run live. The API log cross-check remains pending; formal calls remain zero, and all ten human metrics remain pending.

## Reproducibility and retained data

The run JSON files and raw runtime data remain under the ignored `runtime-data/interview-plan/<plan-prefix>/live/` directories. This report includes artifact checksums for integrity checks and does not copy the runtime data into version control. Fake runs and the separate launcher checkpoint are not included in the four-run pilot totals. The 48-session formal run, formal human packet, and all ten human metrics remain pending.
