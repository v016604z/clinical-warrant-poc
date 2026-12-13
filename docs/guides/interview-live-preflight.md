# Interview live preflight: DEV-005

The original six-condition proposal remains at `evaluation/interview/configs/dev005-live-gpt6-luna.json` with its 240-call/$1.00 budget. The first sandbox attempt reserved 6 calls/$0.06; actual cost is unknown. A later attempt completed one API call (7,705 input and 853 output tokens), estimated at $0.001197 under the locked rates, but stopped on a Windows checkpoint error before the session completed. Conservatively allocate the full $0.01 attempt reservation for that call, including an $0.008803 buffer; this is an allocation, not its actual charge. Thus 7 calls/$0.07 are allocated to prior attempts, leaving 233 calls/$0.93 under the original 240-call/$1.00 authorization. The active config describes a new six-condition engineering run, not a checkpoint resume. Earlier failed logs remain preserved and are excluded from the formal 48 results. The session's authorization applies to this run only; the config file does not authorize future executions.

## Locked inputs and config

- Dataset: `evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212`
- Dataset manifest SHA-256: `f92399a8aa8917ebf1fd9dba1d2a42c1b40cb8af2f4712f206c73680596b1bfa`
- Knowledge bundle SHA-256: `97b728ce1f93e83d6fc9aa008f1adafa334a34b959430fa1d949add5250c38ba`
- The bundle has four approved general-education sources and no rules.
- Historical proposal: `evaluation/interview/configs/dev005-live-gpt6-luna.json` (240 calls/$1.00; retained unchanged).
- Active run config: `evaluation/interview/configs/dev005-live-gpt6-luna-retry-after-io.json` (233 calls/$0.93).
- Both configs set one repetition, 12 rounds, 40 API calls per session, one attempt, and 2,048 maximum output tokens. DEV-005 has two script versions and the runner schedules all three groups for each version, for six sessions. All non-budget settings are unchanged from the original config.

The proposal uses `gpt-6-luna`, matching the repository's existing model preference. The checked official Standard prices on 2026-12-12 were $0.10 per 1M input tokens and $0.50 per 1M output tokens. The config converts these to $0.0001 and $0.0005 per 1K tokens. Estimated usage cost is:

`input_tokens * 0.0001 / 1000 + output_tokens * 0.0005 / 1000` USD.

This calculation prices every input token at the full uncached input rate, without a cache discount. Official pricing lists cached input separately and applies different rates for long contexts and some service tiers; cache-write or other applicable charges are not represented by the runner's two-rate formula. Therefore recorded estimates may understate actual charges when those conditions apply. If token usage is missing, cost is unknown and the run is marked incomplete.

The current model page says `reasoning.effort` defaults to `medium`; this request adapter does not send a reasoning setting, and the config schema has no reasoning field. Do not assume the 2,048 output-token allowance is available entirely for visible JSON: output-token use can include reasoning tokens. For a returned incomplete response, the adapter records the allowlisted response status and incomplete reason alongside available token usage; the model agent copies these into the `UsageRecord.error` summary. For provider request failures, that same summary can include the exception class, HTTP status, allowlisted provider code, and a request ID matching the `req_` format. These are selected diagnostic fields only: the run does not save the provider error message, response body, headers, or credentials, and it does not preserve the complete API reply. If the provider omits usage, cost remains unknown. Do not add unsupported config keys.

The active run's `$0.93` `total_cost_budget` is an estimated stop threshold for this new run, not a hard billing cap. Combined with the prior `$0.07` allocation, it stays within the original `$1.00` estimate. The prior six-call cost remains unknown; the later successful call's `$0.001197` is a usage-based estimate, while its `$0.01` reservation (including `$0.008803` buffer) is not its actual charge. The `$0.01` `max_attempt_cost` is a reservation assumption, not a worst-case request price. Before each call the runner reserves that amount; actual reported usage adjusts accounting afterward. A single request can exceed its reservation, so actual spend may exceed the threshold. The active run allows at most 233 model requests; combined with the prior 7 allocated calls this totals 240, but it does not hard-cap cost. `max_calls` covers model requests during responses, per-turn extraction, final summary, and any model-agent parse retry; it excludes the local synthetic participant and local scoring. With `max_attempts: 1`, the model agent does not retry a failed or unparsable response.

## Non-live checks

From the repository root in PowerShell:

```powershell
$env:PYTHONPATH = Join-Path $PWD 'src'
$python = '.\.venv\Scripts\python.exe'
$dataset = 'evaluation/interview/development/dev_hiv_interview_v2_cdc_general_education_20261212'
$config = 'evaluation/interview/configs/dev005-live-gpt6-luna-retry-after-io.json'
$originalConfig = 'evaluation/interview/configs/dev005-live-gpt6-luna.json'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$output = 'runtime-data/dev005-preflight-' + $stamp + '.json'

& $python scripts/run_interview_experiment.py --dataset $dataset --validate-only
& $python -c "import json; from clinical_warrant.modules.interview_evaluation.runner import CONFIG_FIELDS; c=json.load(open(r'$config', encoding='utf-8-sig')); b=json.load(open(r'$originalConfig', encoding='utf-8-sig')); assert not (set(c)-CONFIG_FIELDS); assert set(c)==set(b); assert {k:v for k,v in c.items() if c[k]!=b[k]}=={'total_calls_budget':233,'total_cost_budget':0.93}; assert c['model']=='gpt-6-luna' and c['max_rounds']==12 and c['max_calls']==40 and c['max_output_tokens']==2048 and c['max_attempts']==1 and c['repetitions']==1 and c['total_calls_budget']==233 and c['total_cost_budget']==0.93 and c['time_anchor']=='2026-12-08T00:00:00+08:00'; assert c['total_calls_budget']+7==240 and round(c['total_cost_budget']+0.07,2)==1.0 and round(0.01-0.001197,6)==0.008803; print('active config and remaining budget valid')"
& $python scripts/run_interview_experiment.py --dataset $dataset --config $config --case-id DEV-005 --dry-run --output $output
```

The final command uses the mock lifecycle; it does not contact the model API. Confirm that it reports six scheduled sessions and that the resulting `runtime-data` artifact stays local and untracked. Never commit raw run artifacts. For the specifically authorized live run, use the active config with `--live` and a new output filename. This is a new six-condition run rather than resuming the prior checkpoint. Supply `OPENAI_API_KEY` in the local process environment; do not put it in this repository or paste it into chat. A config file alone does not grant authorization for a later run.

On Windows, a monitor that keeps the checkpoint open without delete sharing can temporarily block the writer's atomic `os.replace` (reproduced locally as `PermissionError`, WinError 5). The checkpoint writer retries only Windows sharing/lock codes 5, 32, and 33, at most five times after the initial attempt; other errors fail immediately. If the lock persists, the write fails, the prior checkpoint remains intact, and the run is not marked completed. The previous live attempt's launcher discarded the underlying stderr code/path, so this reproduced race is a plausible cause of its exit 2, not a confirmed diagnosis.

## Data handling and retention

The model request is built from public task policy, the approved public knowledge bundle, and the visible conversation. It does not send private profiles, reference answers, or the simulator's private disclosure ledger. The case fixtures are declared synthetic; the visible conversation can still contain sensitive health-context details and must be treated as sensitive when transmitted. Keep run outputs local: they may contain visible model response text (`raw_output`), visible messages, usage metadata, response IDs, and errors, but not the full API reply. Do not add run outputs or credentials to Git.

The adapter sends Responses API requests with `store: false`. This disables stored Responses state but does not mean zero retention: OpenAI's API data documentation says abuse-monitoring logs are generally retained for up to 30 days, subject to applicable controls and exceptions. Review current terms before transmitting data:

- [Your data in the OpenAI API](https://developers.openai.com/api/docs/guides/your-data)
- [GPT-6 Luna model and pricing](https://developers.openai.com/api/docs/models/gpt-6-luna)
- [OpenAI API pricing](https://developers.openai.com/api/docs/pricing)
