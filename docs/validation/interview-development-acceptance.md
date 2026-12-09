# 訪談 Development Set 離線整合驗收

## 範圍與限制

本文件記錄八個開發個案、兩種揭露版本及 A、A+、B 三組的離線整合驗收。48 場均使用同一個 VisibleContextFakeAgent，模型呼叫數為 0。此結果只證明開發資料可通過目前離線執行、記錄、盲審匯出與待人工標註報表流程；它不是 LLM 效能、醫療效能或臨床成效。

本資料包沒有經審核的醫療知識來源，因此沒有呼叫付費 API，也沒有提供醫療衛教內容。正式模型評估須先核准衛教知識來源，再以獨立 held_out 資料執行；development 資料不得替代 held_out 驗收。

## 48 場 run

- Run ID：47d33a66-63d2-46ba-9001-447617a6e16c
- Run JSON：runtime-data/runner-finish/development-48-final.json
- SHA-256：f4e50f7a64d9e95cea34b0a4045155b500b2a65352d9b8e4e41c79370c358106
- 狀態：48/48 completed，0 failed，48/48 summary succeeded。
- 組別：A 16、A+ 16、B 16；集中與分散兩種版本皆納入。
- 呼叫：model_calls 0、logical_calls 480、usage_available false，token 與成本未知。
- 共用設定：離線 fake、max_rounds 12，與 task_policy 的 12 輪一致；三組共用同一 config、task policy 與 knowledge bundle。

### 關鍵案例檢查

- DEV-003：6 場終態均為 unknown；每場均有 last_test_date 的來源狀態 unknown 回覆證據。
- DEV-004：6 場終態均為 declined；每場均有拒答角色資訊的來源回覆證據。
- DEV-005：6 場均出現 D5-CORR 更正揭露。
- DEV-006：6 場皆涵蓋較早與最近兩次事件，以及兩事件各自的 role 和 condom 回覆。
- DEV-007：6 場皆有抗 HIV 藥、抗黴菌藥、藥袋／照片追問的來源回覆；終態 unknown 資訊保留，摘要含交接內容。
- DEV-008：分散版 3 場皆在第一輪觸發主動揭露。

以上是合成資料與決定性 fake 的流程檢查，不代表模型判斷或臨床品質。模擬器與參考資料僅供診斷，不會被評分器當作人工 gold。

## 盲審與報表

- 盲審逐字稿：runtime-data/runner-finish/development-48-review.jsonl
- 身分／組別對照：runtime-data/runner-finish/development-48-review.jsonl.mapping.json
- 人工標註範本：runtime-data/runner-finish/development-48-review.jsonl.annotations.json
- JSON 報表：runtime-data/runner-finish/development-48-report.json
- Markdown 報表：runtime-data/runner-finish/development-48-report.md
- 匯出 48 筆 review_id；逐字稿提供 self_gender 與 version，沒有 anonymous_id、組別或 hidden labels。
- 10 個獨立人工指標 × 48 場 = 480 筆 pending_review。尚未有人工作業，因此不得解讀為分數或 B 組改善結果。
- 原 AI structured claims、raw candidate 及逐場輸出保留為待審候選，不當作 gold。

## 實際執行命令

以下命令均使用專案指定的 venv；未執行 live API。

    .\.venv-interview\Scripts\python.exe scripts/run_interview_experiment.py --dataset evaluation/interview/development/dev_hiv_interview_v1 --dry-run --development-smoke --output runtime-data/runner-finish/development-48-final.json
    Exit code: 0；scheduled 48；status completed。

    .\.venv-interview\Scripts\python.exe scripts/run_interview_experiment.py --dataset evaluation/interview/development/dev_hiv_interview_v1 --dry-run --development-smoke --case-id DEV-005 --output runtime-data/runner-finish/development-dev005-6.json
    Exit code: 0；scheduled 6；status completed。

    .\.venv-interview\Scripts\python.exe scripts/export_interview_review.py --run runtime-data/runner-finish/development-48-final.json --output runtime-data/runner-finish/development-48-review.jsonl
    Exit code: 0。

    .\.venv-interview\Scripts\python.exe scripts/score_interview_experiment.py --run runtime-data/runner-finish/development-48-final.json --mapping runtime-data/runner-finish/development-48-review.jsonl.mapping.json --annotations runtime-data/runner-finish/development-48-review.jsonl.annotations.json --output runtime-data/runner-finish/development-48-report.json
    Exit code: 0；480/480 指標仍為 pending_review。

另一次較早的 48 場 run 在 DEV-006 寫 checkpoint 時遇到 Windows PermissionError，run 標記失敗；未覆寫該檔。後續以不同輸出路徑重跑，取得上述 48/48 成功 artifact。

## 來源待研究者確認

來源檢查發現兩個 response catalog 關聯缺口，匯入時未自行補造來源事件識別碼：

- DEV-002 的 screening_motivation response reveals 含 d2_event_date（來源事件 D2-E1），但 response 未提供 event_id。
- DEV-006 的 screening_motivation response reveals 含 d6_e2_date（來源事件 D6-E2），但 response 未提供 event_id。

這些欄位結構可通過 validator，回答文字與 facts 沒有明顯衝突；事件連結仍須研究者確認。其他個案內容與版本 facts 的檢查未發現衝突。

## 驗證結果與後續

重跑下列測試前，先建立專用暫存父目錄並啟用 UTF-8：

```powershell
$env:PYTHONUTF8='1'
New-Item -ItemType Directory -Force runtime-data/root-dev-runner-review, runtime-data/root-interview-regression, runtime-data/root-dev-review | Out-Null
```

- 已完成 48 場成功 CLI run、DEV-005 六場 CLI run、盲審匯出及待審報表實際執行。
- 新增 development runner 測試：6 passed，67.21 秒，exit 0。

    .\.venv-interview\Scripts\python.exe -m pytest -q tests/interview_evaluation/test_development_runner.py -o cache_dir=runtime-data/root-dev-runner-review/cache --basetemp=runtime-data/root-dev-runner-review/temp

- 既有訪談／合約／整合回歸：56 passed，6.52 秒，exit 0。

    .\.venv-interview\Scripts\python.exe -m pytest -q tests/interview tests/test_interview_contracts.py tests/test_interview_integration.py tests/interview_evaluation/test_runner.py tests/interview_evaluation/test_scoring.py -o cache_dir=runtime-data/root-interview-regression/cache --basetemp=runtime-data/root-interview-regression/temp

- Dataset/simulator 定向測試：21 passed，0.64 秒，exit 0。

    .\.venv-interview\Scripts\python.exe -m pytest -q tests/interview_evaluation/test_development_import.py tests/interview_evaluation/test_development_simulator.py tests/interview_evaluation/test_dataset_simulator.py -o cache_dir=runtime-data/root-dev-review/cache --basetemp=runtime-data/root-dev-review/temp

三組測試分別使用獨立 cache 與 basetemp 目錄，合計 83 個互不重複測試通過。執行時設有 PYTHONUTF8=1。
- C09-C11 原有實驗生命週期與預算／評分／報表功能仍由既有 regression suite 覆蓋；本次新增 development smoke、case filter 及獨立人工指標。
- 下一步須由研究者確認兩個 response event_id 關聯、審核醫療知識來源、完成人工標註，並以獨立 held_out 資料驗證正式模型。

## 指標與人工複查量

10 項指標為 summary_faithfulness、summary_completeness、applicable_item_processing、effective_followup、repeat_rate、unnecessary_question_rate、boundary_violation_rate、answerable_question_rate、handoff_omission_rate、unclarified_important_information_rate。48 場 × 10 項 = 480 筆標註，均維持 pending_review。Run 私有 ledger 的需人工複查紀錄總數為 111，A、A+、B 各 37；此數字是 simulator/manual-review flag 計數，不是盲審 annotation 結果或分數。

## 驗收檔案清單

- 執行與盲審程式：scripts/run_interview_experiment.py；src/clinical_warrant/modules/interview_evaluation/runner.py、smoke_agent.py、review.py、scoring.py、reporting.py。
- 測試：tests/interview_evaluation/test_development_runner.py、test_runner.py。
- 文件：docs/guides/interview-development.md、docs/validation/interview-development-acceptance.md。
- 開發 package 共 28 個 JSON：manifest.json、task_policy.json、knowledge_bundle.json、provenance.json，加上 DEV-001 至 DEV-008 各自的 profile、script、reference JSON，共 24 個。

本次工作範圍合計 38 個新增檔案與 12 個修改檔案，完整清單如下：

- 新增 38：development package 的 28 個 JSON（4 個 shared file 加上 DEV-001 至 DEV-008 各自的 profile、script、reference 三檔）；docs/design/interview-development-dataset.md；scripts/import_interview_development.py；src/clinical_warrant/modules/interview_evaluation/development.py、intent_mapping.py、smoke_agent.py；tests/interview_evaluation/test_development_import.py、test_development_simulator.py、test_development_runner.py；docs/guides/interview-development.md、docs/validation/interview-development-acceptance.md。
- 修改 12：.gitattributes、README.md、docs/README.md；src/clinical_warrant/modules/interview_evaluation/dataset.py、simulator.py、runner.py、review.py、scoring.py、reporting.py；scripts/run_interview_experiment.py；tests/interview_evaluation/test_dataset_simulator.py、test_runner.py。

## 失敗與修正紀錄

- development-48.json：run completed、failed 0，但當時的 fake 尚未追問 DEV-003 分散版上次篩檢日期；此舊 artifact 不作最終驗收依據。
- development-48-rerun.json：一場 DEV-006 在 checkpoint 遇到 Windows PermissionError，無法將暫存檔 rename 為 run JSON；run 標記 failed。保留該檔作為失敗紀錄。
- development-48-final.json：使用獨立路徑重跑，48 場 completed、failed 0，D3、D4 及其餘 critical cases 均通過核對；SHA-256 見本文件前段。
- 既有 C09/C10/C11 的 lifecycle、budget/checkpoint、blind review、pending metrics、paired scoring 與 reporting 均由 regression suite 覆蓋；本次沒有執行 live API。

## 八案涵蓋

下表「通過」指格式、來源轉換保留及離線執行，不是臨床內容或模型品質的評分。來源八個 ID 唯一，各有兩版，原始六檔 SHA-256 均未變。

| 個案 | 集中版 | 分散版 | 來源標註待確認 |
| --- | --- | --- | --- |
| DEV-001 | 通過 | 通過 | 無 |
| DEV-002 | 通過 | 通過 | screening_motivation 缺 event_id |
| DEV-003 | 通過 | 通過 | 無 |
| DEV-004 | 通過 | 通過 | 無 |
| DEV-005 | 通過 | 通過 | 無 |
| DEV-006 | 通過 | 通過 | screening_motivation 缺 event_id |
| DEV-007 | 通過 | 通過 | 無 |
| DEV-008 | 通過 | 通過 | 無 |

DEV-001 至 DEV-008 每案皆有集中與分散版本，且 48 場 run 均有成功紀錄。DEV-001 不把未揭露的更早歷史推斷為已知；DEV-002 為單一事件的一般補問；DEV-003 至 DEV-008 的 unknown、declined、更正、雙事件、藥物／藥袋、分散揭露證據見前述 critical case 核對。內容與版本 facts 的來源一致性檢查未發現事實衝突，僅 DEV-002 及 DEV-006 兩個 optional event_id 關聯待研究者確認。
