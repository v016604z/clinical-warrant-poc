# 訪談可靠性離線驗收與後續驗證

本次四階段開發使用既有 Python、Responses Structured Outputs、validator 和 Lifecycle。原 `evaluation-results/fixed-script-24/`、資料包、評分與鎖定計畫保持不變。以下離線結果不表示真實模型一定能完成修復。

## 驗證錯誤修復

`validation-feedback.v1` 由 `ModelInterviewAgent._request()` 單一迴圈管理。新設定 [reliability-validation.json](../../evaluation/interview/configs/reliability-validation.json) 使用 `max_attempts=3`，代表首次生成加最多兩次修復；舊設定與 `RunConfig` 的預設一次不變。SDK 的 `max_retries=0` 與 Lifecycle 的 managed-agent 單次呼叫維持不變。

只有明確標記的本地模型輸出驗證錯誤、JSON 解析錯誤與 schema 驗證錯誤可修復。Provider 拒絕、認證／設定／API 錯誤、一般程式例外與預算不足不當作輸出修復。每次實際模型呼叫前都重新 reserve；拒絕 reserve 時不呼叫 API。

首次請求保持原指令。修復請求保留同階段的原始可見 input、schema 與證據目錄快照，另附 stage、attempt、錯誤 code/path/received/expected 及必要的合法 typed IDs。失敗候選只提供經限長及憑證樣式遮蔽的錯誤片段，明確視為不可信資料；不把它當成新指令或已確認事實。模型必須完整重新輸出該階段 JSON，再經同一套本地驗證；程式不剝除前綴、不猜來源、不自動更改 status/value。

成功的 extract、generate 或 control 階段不因後續錯誤重跑，使用者訊息與訪談回合也不因修復重複接受。每次 usage 在保存前就記錄 `validation_errors`、`repair_of_attempt`、`repair_outcome` 和 `repair_policy_version`；outcome 是該次 attempt 的驗證結果，不修改已保存的舊紀錄。第三次仍不合法時記為 `exhausted`。若下一次 reserve 失敗，既有失敗 attempt 維持 `validation_failed`，整階段結束原因是 `budget_exhausted`，沒有虛構的 API usage。原 raw output、token/provider metadata 與耗時仍保留。沒有 provider 耗時時記錄本地量測值；沒有價格時 cost 保留 null，runner 將 cost completeness 標為不完整，不編造零成本。

新增 usage 欄位是 `interview.v1` 的選填診斷欄位，舊 usage 仍可讀取及通過契約。它們只進入內部紀錄與研究匯出，不出現在個案提示。A/A+ 首次 instructions、v4 prompt version 與 digest 不變；共通修復政策由 usage 及新的 runtime provenance 另行記錄。

## 離線驗收

```powershell
.\.venv-interview\Scripts\python.exe -m pytest tests/interview/test_reliability_regressions.py tests/interview/test_fact_status_contract.py tests/interview/test_validation_retry.py -q
.\.venv-interview\Scripts\python.exe -m pytest tests/interview tests/interview_evaluation tests/test_interview_contracts.py tests/test_interview_integration.py tests/test_architecture.py tests/test_package_interview_review.py tests/test_interview_knowledge_bundle_exporter.py -q
.\.venv-interview\Scripts\python.exe -m pytest tests/interview/test_validation_retry.py -vv -k all_five_archived
.\.venv-interview\Scripts\python.exe -m pytest tests/test_interview_plan.py -q
```

回歸直接讀封存五場失敗的 raw output 與當時可見對話，區分原始輸出非法、新 typed transport 阻止混用，以及 mock 合法修復能繼續三件事。R20 的明確否定修復為同一原句支持的 `known + false`，不猜測藥名或併用結論。來源／時間、六態與回應範圍驗證均維持；公開 `temporal_fields` 的能力及未宣告欄位限制見 [來源契約](../validation/interview-source-contract.md)。

## 後續實機驗證

本次未授權呼叫付費模型，開發及測試均使用本地 mock。未來需另行授權 API 與預算，再使用新設定和新的 runtime 輸出目錄。上述新設定的 `max_attempt_cost=0.05` 是本地每次呼叫的預留額，並非供應商費用的硬上限；`total_calls_budget=200`／`total_cost_budget=10` 是本地驗證限制，也不是報價或實際成本估計。執行前應確認當時的正式費率與足夠的每次保留額；若加入價格，另存新版設定，不改原實驗鎖。沒有價格時成本完整性應維持 incomplete。

新設定沒有改動原公開 task policy 的時間欄位型別；若另加 `temporal_fields`，需建立新的公開 policy 版本並記錄 hash。針對已知五場失敗的再驗證不屬新的公平對照；若要研究比較，須採共同政策重新執行完整 24 場並另行盲評，保留原結果。

## 已驗證 checkpoint 與失敗交接

`verified-interview-state.v1` checkpoint 存在既有 session/task JSON payload，沒有新資料表或 SQLite 版本遷移。它只由完整 extract 批次驗證成功後的 callback 建立，先在複本套用整批更新，再原子保存。內容綁定 session、對話 prefix hash、已驗證的最後 user turn、checkpoint revision 及 facts，checkpoint ID 涵蓋這些內容並在讀取時核對。舊 payload 沒有 checkpoint 時不會直接把既有 facts 升為已驗證；原始對話仍保留。

任何 checkpoint 後新增的 user 原句都使先前 known 資訊先標待重確認。當輪完整 extract 通過後，只有本批帶有效證據、且符合既有狀態轉換的欄位能重新確認；遺漏欄位維持 `unresolved + value=null`，歷史保留舊值及來源。真正的矛盾仍需釐清，不因程式的 pending 標示而自動升為 known。B prompt v7 與其模型輸入明確區分歷史／待確認資訊；A/A+ 不取得 checkpoint、來源目錄或 B 控制資料。

API 使用既有 session payload 保存 checkpoint，extract 成功而 generate/control 失敗時不會遺失該批資訊，也不會在正常回合提交時重複套用。SQLite 最新 payload 的 checkpoint 與 stop 更新各自以 `BEGIN IMMEDIATE` 原子讀改；一般保存保留 monotonic stop 及較新 checkpoint。每次呼叫的 reservation transaction 再檢查 stop，並與 engine_calls/usage 預留一起提交。這是模型呼叫被接受的線性化點：接受之後才到達的 stop 屬於 in-flight，沒有聲稱能取消已送出的請求。

extract/generate/control 耗盡後停止自動流程，不再多呼叫模型 finalize，也不再提供後續固定腳本原句。finalize 本身耗盡時，由程式產生獨立 `failure_handoff`：已確認資訊、不確定事項、待重確認舊值、未處理原句、結束原因及可追溯的原失敗階段／call IDs。未驗證模型摘要草稿不作為正式摘要交付。沒有可靠 checkpoint 時只保留原始對話並要求人工整理。

API 的 `summary` 為 null、`summary_status` 為 failed，交接另標 `kind=partial_handoff`、`status=requires_human`。個案只收到安全的人工接續提示，內部驗證訊息留在 usage。既有明確 request retry 路徑保留；沒有背景自動恢復。GET session、handoff 與 export 的 session 物件提供獨立交接資料。finish request 重播及程序重啟後重播返回原 artifact，不再次呼叫模型或寫入摘要。runner 同樣把人工交接視為失敗／待人工，不計入正常 summary success。

停止要求優先於後續抽取、補問或模型摘要。stop 已生效而不能接受新的 reservation，或 in-flight 階段本身失敗時，直接提供程式交接；不能因訪談已停止就把它標為摘要成功。

## 五個單條件驗證設定與命令

[reliability-validation-five.json](../../evaluation/interview/plans/reliability-validation-five.json) 是新驗證 sidecar，保留原資料包與 CDC 知識包 hash，另外固定 runtime source fingerprint、B v7／A v4 prompt digests、repair/checkpoint/transport 版本及五份新 config hash。它不走舊 24／48 場鎖定計畫的執行入口，也不修改其排程語意。一般 runner 新增選填 `--group`／`--script-version`；不指定時維持原全部排程，指定時在 run 記錄 `selection_filter`。

| 順序 | 條件 | 最大 rounds | 最大呼叫數 | 本地預留估值（USD） |
| --- | --- | --- | --- | --- |
| 1 | DEV-006 / B / distributed | 6 | 57 | 0.57 |
| 2 | DEV-005 / B / distributed | 7 | 66 | 0.66 |
| 3 | DEV-007 / B / distributed | 6 | 57 | 0.57 |
| 4 | DEV-005 / A / distributed | 7 | 24 | 0.24 |
| 5 | DEV-006 / A / distributed | 6 | 21 | 0.21 |

合計最多 225 次呼叫；每次本地預留 0.01 美元，合計 2.25 美元。B 的上界為 rounds × 3 stages × 3 attempts + 3 finalize attempts；A 為 rounds × 3 attempts + 3 finalize attempts。這是本地保留估值，不是供應商帳單上限。五份 config 刻意不填 token 費率；原鎖定計畫的費率只屬歷史估值，未當成最新定價。真實執行前須另確認授權、正式現行費率、模型可用性與預留額；缺少價格仍須標成本 incomplete。

在 repository root 執行以下離線 preflight，先核對新 sidecar 鎖定的公開資料、程式與設定：

```powershell
$python = '.\.venv-interview\Scripts\python.exe'
@'
import hashlib, json
from pathlib import Path
from scripts.run_interview_experiment import runtime_versions
p = json.loads(Path('evaluation/interview/plans/reliability-validation-five.json').read_text(encoding='utf-8'))
r = runtime_versions()
actual = {'source_sha256': r['program']['source_sha256'], **{k: r[k] for k in
    ('contract_version', 'evidence_transport_version', 'repair_policy_version', 'checkpoint_version', 'prompts')}}
assert actual == p['expected_runtime'], 'runtime changed: create and review a new validation sidecar'
for name, key in [('manifest.json', 'dataset_manifest_sha256'), ('task_policy.json', 'task_policy_sha256'),
                  ('knowledge_bundle.json', 'knowledge_bundle_sha256')]:
    assert hashlib.sha256((Path(p['dataset_path']) / name).read_bytes()).hexdigest() == p[key]
for e in p['entries']:
    assert hashlib.sha256(Path(e['config_path']).read_bytes()).hexdigest() == e['config_sha256']
print('validation inputs and runtime match')
'@ | & $python -
if ($LASTEXITCODE -ne 0) { throw 'Preflight failed' }
```

接著執行五場 mock 乾跑。每場應為 schedule=1、model_calls=0，且 disclosure_complete=true；validate-only 只驗 dataset，不能取代這個排程驗收：

```powershell
$plan = Get-Content 'evaluation/interview/plans/reliability-validation-five.json' -Raw -Encoding utf8 | ConvertFrom-Json
$runMode = '--dry-run'
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss-fff'
$outputRoot = 'runtime-data/interview-reliability-five-' + $stamp
foreach ($entry in $plan.entries) {
    $name = $entry.case_id + '-' + $entry.group + '-' + $entry.script_version + '.json'
    $output = Join-Path $outputRoot $name
    & $python scripts/run_interview_experiment.py --dataset $plan.dataset_path --config $entry.config_path `
        --case-id $entry.case_id --group $entry.group --script-version $entry.script_version $runMode --output $output
    if ($LASTEXITCODE -ne 0) { throw ('Condition failed: ' + $name) }
}
```

本次實際離線執行產物：`runtime-data/interview-reliability-five-offline-final-20261213/`，使用最終 runtime fingerprint；五個條件均 schedule=1、model_calls=0、completed 且 disclosure_complete=true。原始檔留在 ignored runtime-data，未納入 Git。先前 `...27c9be92/` 是舊 WIP 產物，不代表本次 fingerprint。

## 驗收紀錄

本次離線驗收結果、hash 保護清單及限制列於[訪談可靠性驗收紀錄](../validation/interview-reliability-acceptance.md)。舊歷史計畫要求的 `runtime-data/interview-plan/*/live/ledger.json` 與 run artifacts 不在此 checkout；`tests/test_interview_plan.py` 會因缺少原始且 hash 匹配的歷史檔而失敗。不要以固定腳本實驗輸出代替，也不要略過或放寬正式 hash gate。

後續取得 API 與預算明確授權後，先重跑上述 preflight，再將迴圈中的 `$runMode` 明確改為 `'--live'`，並重新產生 `$stamp`／全新輸出路徑。沿用專案既有的本地環境變數注入方式提供 `OPENAI_API_KEY`，不把憑證寫入 config 或貼入對話。本次沒有執行該 live 命令；實機結果必須另存原始輸出、每次修復、summary／partial handoff、tokens、耗時與成本完整性，不能取代原 24 場分數。
