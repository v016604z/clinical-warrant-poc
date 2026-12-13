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
.\.venv\Scripts\python.exe -m pytest tests/interview/test_reliability_regressions.py tests/interview/test_fact_status_contract.py tests/interview/test_validation_retry.py -q
.\.venv\Scripts\python.exe -m pytest tests/interview tests/interview_evaluation tests/test_architecture.py -q
```

回歸直接讀封存五場失敗的 raw output 與當時可見對話，區分原始輸出非法、新 typed transport 阻止混用，以及 mock 合法修復能繼續三件事。R20 的明確否定修復為同一原句支持的 `known + false`，不猜測藥名或併用結論。來源／時間、六態與回應範圍驗證均維持；公開 `temporal_fields` 的能力及未宣告欄位限制見 [來源契約](../validation/interview-source-contract.md)。

## 後續實機驗證

本次未授權呼叫付費模型，開發及測試均使用本地 mock。未來需另行授權 API 與預算，再使用新設定和新的 runtime 輸出目錄。上述新設定的 `max_attempt_cost=0.05` 是本地每次呼叫的預留額，並非供應商費用的硬上限；`total_calls_budget=200`／`total_cost_budget=10` 是本地驗證限制，也不是報價或實際成本估計。執行前應確認當時的正式費率與足夠的每次保留額；若加入價格，另存新版設定，不改原實驗鎖。沒有價格時成本完整性應維持 incomplete。

新設定沒有改動原公開 task policy 的時間欄位型別；若另加 `temporal_fields`，需建立新的公開 policy 版本並記錄 hash。針對已知五場失敗的再驗證不屬新的公平對照；若要研究比較，須採共同政策重新執行完整 24 場並另行盲評，保留原結果。
