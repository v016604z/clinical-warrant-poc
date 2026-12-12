# Interview live preflight: DEV-005

This is a proposed, non-live configuration for the six-session DEV-005 pilot. It does not authorize API use. The model choice, the $1 estimated stop threshold, and sending the synthetic case context to an external API still require user authorization.

## Locked inputs and config

- Dataset: `evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212`
- Dataset manifest SHA-256: `f92399a8aa8917ebf1fd9dba1d2a42c1b40cb8af2f4712f206c73680596b1bfa`
- Knowledge bundle SHA-256: `97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba`
- The bundle has four approved general-education sources and no rules.
- Config: `evaluation/interview/configs/dev005-live-gpt6-luna.json`
- It sets one repetition, 12 rounds, 40 API calls per session, one attempt, 2,048 maximum output tokens, and a 240-call run budget. DEV-005 has two script versions and the runner schedules all three groups for each version, for six sessions.

The proposal uses `gpt-6-luna`, matching the repository's existing model preference. The checked official Standard prices on 2026-12-12 were $0.10 per 1M input tokens and $0.50 per 1M output tokens. The config converts these to $0.0001 and $0.0005 per 1K tokens. Estimated usage cost is:

`input_tokens * 0.0001 / 1000 + output_tokens * 0.0005 / 1000` USD.

This calculation prices every input token at the full uncached input rate, without a cache discount. Official pricing lists cached input separately and applies different rates for long contexts and some service tiers; cache-write or other applicable charges are not represented by the runner's two-rate formula. Therefore recorded estimates may understate actual charges when those conditions apply. If token usage is missing, cost is unknown and the run is marked incomplete.

The current model page says `reasoning.effort` defaults to `medium`; this request adapter does not send a reasoning setting, and the config schema has no reasoning field. Do not assume the 2,048 output-token allowance is available entirely for visible JSON: output-token use can include reasoning tokens. The adapter currently extracts `output_text` and token usage but does not preserve the response status or `incomplete_details`. A run record can contain visible `raw_output` text, `parse_error`, usage, and a response ID; it does not contain the complete API reply or the missing status/incomplete fields. An empty or unparsable output may be recorded as an error, but the saved record cannot establish that output-token exhaustion caused it. If the pilot shows incomplete or unparsable responses, treat the cause as unknown; any need to trace API incompletion requires a later adapter metadata change. Do not add unsupported config keys.

The `$1.00` `total_cost_budget` is a proposed estimated stop threshold, pending authorization, not a hard billing cap. The `$0.01` `max_attempt_cost` is a reservation assumption, not a worst-case request price. Before each call the runner reserves that amount; actual reported usage adjusts accounting afterward. A single request can exceed its reservation, so actual spend may exceed the threshold. The runner allows at most 240 model requests; this is not expected usage and does not hard-cap cost. `max_calls` covers model requests during responses, per-turn extraction, final summary, and any model-agent parse retry; it excludes the local synthetic participant and local scoring. With `max_attempts: 1`, the model agent does not retry a failed or unparsable response.

## Non-live checks

From the repository root in PowerShell:

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
$python = '.\.venv\Scripts\python.exe'
$dataset = 'evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212'
$config = 'evaluation/interview/configs/dev005-live-gpt6-luna.json'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$output = 'runtime-data/dev005-preflight-' + $stamp + '.json'

& $python scripts/run_interview_experiment.py --dataset $dataset --validate-only
& $python -c "import json; from clinical_warrant.modules.interview_evaluation.runner import CONFIG_FIELDS; c=json.load(open(r'$config', encoding='utf-8')); assert not (set(c)-CONFIG_FIELDS); assert c['model']=='gpt-6-luna' and c['max_rounds']==12 and c['max_calls']==40 and c['max_output_tokens']==2048 and c['max_attempts']==1 and c['repetitions']==1 and c['total_calls_budget']==240 and c['time_anchor']=='2026-12-08T00:00:00+08:00'; print('config contract valid')"
& $python scripts/run_interview_experiment.py --dataset $dataset --config $config --case-id DEV-005 --dry-run --output $output
```

The final command uses the mock lifecycle; it does not contact the model API. Confirm that it reports six scheduled sessions and that the resulting `runtime-data` artifact stays local and untracked. Never commit raw run artifacts. For the eventual live run, use `--live` and a new output filename only after model, estimated spending threshold, and external data transmission have been authorized. Supply `OPENAI_API_KEY` in the local process environment; do not put it in this repository or paste it into chat. This checkout had no `OPENAI_API_KEY` in the environment and no `.env` file at preflight time.

## Data handling and retention

The model request is built from public task policy, the approved public knowledge bundle, and the visible conversation. It does not send private profiles, reference answers, or the simulator's private disclosure ledger. The case fixtures are declared synthetic; the visible conversation can still contain sensitive health-context details and must be treated as sensitive when transmitted. Keep run outputs local: they may contain visible model response text (`raw_output`), visible messages, usage metadata, response IDs, and errors, but not the full API reply. Do not add run outputs or credentials to Git.

The adapter sends Responses API requests with `store: false`. This disables stored Responses state but does not mean zero retention: OpenAI's API data documentation says abuse-monitoring logs are generally retained for up to 30 days, subject to applicable controls and exceptions. Review current terms before transmitting data:

- [Your data in the OpenAI API](https://developers.openai.com/api/docs/guides/your-data)
- [GPT-6 Luna model and pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)
- [OpenAI API pricing](https://developers.openai.com/api/docs/pricing)
