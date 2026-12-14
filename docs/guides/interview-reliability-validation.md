# 訪談可靠性離線驗收與後續驗證

固定腳本研究與補充結果見[48 場封存](../../evaluation-results/fixed-script-48/README.md)及[八案 v4 資料包](../../evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases/)。封存的 24 場 v3 baseline 是目前研究比較的一部分，與已淘汰的舊 v2 pilot plan 不同；baseline 原始來源與 run 保存在封存的 `researcher-only/raw/runtime24/`。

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
```

回歸測試涵蓋驗證修復、事實狀態、來源證據與訪談整合。`temporal_fields` 的能力及未宣告欄位限制見[來源契約](../validation/interview-source-contract.md)。

五個既有 sidecar 條件另有版本鎖定的離線重驗：設定位於 `evaluation/interview/configs/reliability-five/`，條件索引為 `evaluation/interview/plans/reliability-validation-five.json`。測試會從 48 場封存載入 v3 資料包，核對 manifest SHA-256，並以離線 runner 對五個條件各做一次零模型呼叫 dry-run；這不是重新執行舊 live 批次。

```powershell
.\.venv-interview\Scripts\python.exe -m pytest -q tests/interview_evaluation/test_reliability_validation.py::test_five_sidecar_conditions_have_exact_dry_run_schedules_and_zero_model_calls
```

## 後續實機驗證

Live 執行須另有明確授權、設定及預算，並使用新的 runtime 輸出路徑。設定中的預留額與停止門檻是本機 accounting controls，不是供應商費率、硬性支出上限或實際帳單；執行前應核對當時的模型設定與價格，保留原有實驗鎖。沒有足夠 usage 時成本完整性應維持 incomplete。

公開 task policy 的欄位若有變更，需建立新版本並記錄 hash；不得回寫已封存實驗使用的政策或結果。

## 已驗證 checkpoint 與失敗交接

`verified-interview-state.v1` checkpoint 存在既有 session/task JSON payload，沒有新資料表或 SQLite 版本遷移。它只由完整 extract 批次驗證成功後的 callback 建立，先在複本套用整批更新，再原子保存。內容綁定 session、對話 prefix hash、已驗證的最後 user turn、checkpoint revision 及 facts，checkpoint ID 涵蓋這些內容並在讀取時核對。舊 payload 沒有 checkpoint 時不會直接把既有 facts 升為已驗證；原始對話仍保留。

任何 checkpoint 後新增的 user 原句都使先前 known 資訊先標待重確認。當輪完整 extract 通過後，只有本批帶有效證據、且符合既有狀態轉換的欄位能重新確認；遺漏欄位維持 `unresolved + value=null`，歷史保留舊值及來源。真正的矛盾仍需釐清，不因程式的 pending 標示而自動升為 known。B prompt v7 與其模型輸入明確區分歷史／待確認資訊；A/A+ 不取得 checkpoint、來源目錄或 B 控制資料。

API 使用既有 session payload 保存 checkpoint，extract 成功而 generate/control 失敗時不會遺失該批資訊，也不會在正常回合提交時重複套用。SQLite 最新 payload 的 checkpoint 與 stop 更新各自以 `BEGIN IMMEDIATE` 原子讀改；一般保存保留 monotonic stop 及較新 checkpoint。每次呼叫的 reservation transaction 再檢查 stop，並與 engine_calls/usage 預留一起提交。這是模型呼叫被接受的線性化點：接受之後才到達的 stop 屬於 in-flight，沒有聲稱能取消已送出的請求。

extract/generate/control 耗盡後停止自動流程，不再多呼叫模型 finalize，也不再提供後續固定腳本原句。finalize 本身耗盡時，由程式產生獨立 `failure_handoff`：已確認資訊、不確定事項、待重確認舊值、未處理原句、結束原因及可追溯的原失敗階段／call IDs。未驗證模型摘要草稿不作為正式摘要交付。沒有可靠 checkpoint 時只保留原始對話並要求人工整理。

API 的 `summary` 為 null、`summary_status` 為 failed，交接另標 `kind=partial_handoff`、`status=requires_human`。個案只收到安全的人工接續提示，內部驗證訊息留在 usage。既有明確 request retry 路徑保留；沒有背景自動恢復。GET session、handoff 與 export 的 session 物件提供獨立交接資料。finish request 重播及程序重啟後重播返回原 artifact，不再次呼叫模型或寫入摘要。runner 同樣把人工交接視為失敗／待人工，不計入正常 summary success。

停止要求優先於後續抽取、補問或模型摘要。stop 已生效而不能接受新的 reservation，或 in-flight 階段本身失敗時，直接提供程式交接；不能因訪談已停止就把它標為摘要成功。
