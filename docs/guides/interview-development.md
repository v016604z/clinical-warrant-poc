# Development 訪談整合驗收

八案的完整背景、集中／分散開場、模擬答覆及評閱參考，請見[案例閱讀手冊](interview-casebook.md)。

來源副本仍在 `data/incoming/dev_hiv_interview_cases_v1/`。過去產生的 `dev_hiv_interview_v1` 標準化 package 已不在工作樹，以下現行 smoke 使用另一個版本的八案 v4 fixed-script package；兩者不能視為同一資料版本。v4 package 用於離線檢查 runner、模擬病人、三組 lifecycle、run 紀錄與人工評閱管線，結果不是論文最終效果、醫療效能或臨床建議。

所有三組均使用同一個離線 `VisibleContextFakeAgent`。它只能讀 lifecycle 傳來的可見訊息、公開 task policy 和公開 knowledge bundle，不讀 hidden profile、病人回答 catalog、reference 或 simulator ledger。資料包沒有已審核衛教來源，fake agent 會明示未提供衛教來源並提出由個管師接續；它不會產生 HIV 醫療內容。

## 執行 48 場

```powershell
.\.venv-interview\Scripts\python.exe scripts/run_interview_experiment.py --dataset evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases --development-smoke --dry-run --output runtime-data/dev-hiv-v4-smoke-new.json
```

輸出路徑採不可覆寫建立。專用模式使用 max_rounds 12，與 development task policy 一致。預期排程為 8 案 × 2 版本 × 3 組 = 48 場。單案可用 `--case-id DEV-005` 或 `--case-id DEV-008` 篩選，並指定新的輸出路徑；各會排 6 場。此專用模式只接受 `--dry-run`，不接受 `--live` 或自訂 model config。一般工程 mock／live 入口維持原有參數。

Run 會保留每場對話、每輪完整 patient message、question units、participant reply 及來源 turn、agent fact updates、摘要、衛教／交接輸出、usage records、耗時、回合數、logical calls、model calls 與人工複查數。`private_simulator_disclosure_changes` 是模擬器的私有診斷紀錄，不是模型抽取結果或得分標籤；評閱匯出不會帶入 hidden labels 或組別。

模擬器無法唯一對應的問題會回傳中性澄清句並標示 `needs_manual_review`。這是有限 intent registry 的覆蓋限制，不是模型技術失敗或臨床表現分數。離線 fake 的 model calls 為 0；lifecycle logical calls 另行計數。無 usage 時 token 與成本未知，不以零代替。

## 單案執行與來源版本

單案 smoke 會排 6 場，請使用新的輸出路徑：

    .\.venv-interview\Scripts\python.exe scripts/run_interview_experiment.py --dataset evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases --development-smoke --dry-run --case-id DEV-005 --output runtime-data/dev005-v4-smoke-new.json

`data/incoming/dev_hiv_interview_cases_v1/` 是唯讀來源副本；目前沒有受支援的 v1 package importer。來源若需修訂，應先由研究者建立並版本鎖定新的 package 流程，不要改寫既有來源、v4 package 或封存結果。

## 匯出盲審與評分報表

每次 run 請使用新的 review、mapping、annotation 與 report 路徑：

    .\.venv-interview\Scripts\python.exe scripts/export_interview_review.py --run runtime-data/runner-finish/development-48-final.json --output runtime-data/runner-finish/development-48-review-new.jsonl

    .\.venv-interview\Scripts\python.exe scripts/score_interview_experiment.py --run runtime-data/runner-finish/development-48-final.json --mapping runtime-data/runner-finish/development-48-review-new.jsonl.mapping.json --annotations runtime-data/runner-finish/development-48-review-new.jsonl.annotations.json --output runtime-data/runner-finish/development-48-report-new.json

## 評閱與報表

照一般實驗流程匯出盲審檔並人工標註；評分使用人工 annotation，不以 B 的 fact updates、simulator ledger 或 reference 自動充當 gold。新增 `unclarified_important_information_rate`，人工逐項標記是否重要、是否需釐清、是否已釐清；分母是重要且需要釐清的單位，分子是仍未釐清的單位。分母為零時標成 N/A，未完成標註維持 `pending_review`，方向為越低越好。

## 實際 API 測試前

B 組模型傳輸使用 `evidence-ids.v1`：來源、事件及時間片段分別使用程式產生的 `SRC_*`、`EVT_*`、`TIME_*` 識別碼。識別碼從可見來源的穩定公開內容衍生；模型只能引用輸入目錄中對應型別的 ID，解析後仍由既有 SourceRef、事件錨點、精確 quote 與時間驗證器檢查。這是模型內部傳輸格式，不改變 `interview.v1` 持久化 DTO。Run provenance 記錄 transport version、prompt version 與各組 prompt digest。

先確認兩個來源 `event_id` 標註缺口，核對醫療知識來源、訪談任務及人工評閱規格，再決定共用基礎模型、回合／呼叫上限、重試與成本預算。三組須使用相同的核准設定與資料；A、A+ 不可呼叫 B 的抽取或決策流程。本包的 knowledge bundle 目前為空，不能視為已核對的衛教來源。

既有 `--live --config <核准設定檔>` 入口保留；實際 API 呼叫須待使用者確認，且不能帶入 `--development-smoke`。本次未讀取或設定 API key，也未執行任何付費呼叫。開發集上的 API 試跑仍是開發驗證。

## 匯入獨立正式評估集

1. 由研究者提供另行確認、與 DEV 個案獨立的來源資料、識別碼及評閱規格；同一基本個案的兩版必須留在同一切分。
2. 依 C09 契約製作新的 package，例如 `evaluation/interview/held_out/<資料版本>/`，保存來源版本與 SHA-256。manifest 的 `dataset_kind`、`origin_dataset_kind` 與 `split` 均標為 `held_out`；每案仍有兩版腳本、私有 profile 與 reference。不要改標現有 development 包；本次八案專用 importer 也不接受正式集來源。
3. 使用相同且已凍結的訪談任務、經審核的衛教來源及三組設定。先用既有 CLI 的 `--dataset <新包目錄> --validate-only` 驗證格式與雜湊，再以新輸出路徑做離線工程驗收。
4. 待實際 API 測試獲確認後，沿用 runner、盲審與評分工具；參考資料仍須與模型輸入隔離，語意指標由獨立人工核對。不得因 DEV 結果補造正式個案或臨床 Golden Answer。
Prompt provenance is group-aware: B uses `interview-prompts.v5` and `evidence-ids.v1`; A and A+ retain their original `interview-prompts.v4` instructions and digest.
