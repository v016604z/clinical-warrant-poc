# HIV 空窗期 PoC：Commit 5 驗收摘要

狀態：**離線流程驗收與報告已完成；全套回歸尚未通過，因目前 checkout 缺少既有 CDC 快照。** Commit 1–4 已存在於 `dev`；本次是 Commit 5 的驗收記錄，不是 Git commit。未執行 live API。

## 兩次離線 dry-run

在 repo 根目錄以 `.venv` 的 Python 3.14.2 執行兩次：

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe scripts\run_window_period_poc.py --mode dry-run
.\.venv\Scripts\python.exe scripts\run_window_period_poc.py --mode dry-run
```

兩個 run 都 exit code 0，各排定 24 場（12 題 × 2 組），並產生 `summary.json`、`predictions.jsonl`、`errors.jsonl`、`comparison.md` 四個檔案。兩份 summary、48 筆 predictions 和 236 筆 errors 均可解析，摘要與比較表相符。兩次的群組指標、metadata、逐輪預測、errors 與比較文件完全一致；run ID 不同，且各次均新建 run 目錄，沒有覆寫。

| Run ID | 本機比較報告 |
|---|---|
| `20261208T081840Z-bb74efdc5f` | [comparison.md](../../../evaluation-runs/window-period-poc/run-20261208T081840Z-bb74efdc5f/comparison.md) |
| `20261208T081850Z-a646cb674b` | [comparison.md](../../../evaluation-runs/window-period-poc/run-20261208T081850Z-a646cb674b/comparison.md) |

Run 產物位於 `.gitignore` 排除的 `evaluation-runs/`，連結只在保留該本機目錄時有效。摘要記錄相同的 `reference_rules.json` 與 `cases.jsonl` SHA-256；`mode=dry-run`、`real_model=false`、`classifier_real_model=false`、`external_api_calls=0`，每組 12/12 場均開始。

### Scripted 指標（只作流程示範）

| 指標 | Standard Agent | Case Sufficiency Agent |
|---|---:|---:|
| 第一輪判斷正確率 | 4/12（0.333） | 4/12（0.333） |
| 貿然回答率 | 0/4（0） | 0/4（0） |
| 不必要補問率 | 0/8（0） | 8/8（1.0） |
| 平均 assistant 回合 | 12/12（1.0） | 36/12（3.0） |
| 正常結束場次 | 12/12 | 0/12 |
| 技術錯誤場次 | 0/12 | 0/12 |

預設 scripted adapter 讓 Standard Agent 回覆 `undetermined/abstain`；B 組假 provider 不擷取欄位，因而多輪補問直到達回合上限。B 的 errors 記錄 `turn_limit_exceeded=12`、`repeated_question=35`、`unnecessary_question=8`、`unnecessary_followup_question=18`、`incorrect_initial_question=3` 及 `judgment_mismatch=26`。這些數字刻意呈現 fake 流程下的評估與錯誤紀錄行為，**不是**模型品質、組間效果或臨床安全證據。兩次結果一致只驗證 scripted 流程可重現。

## 回歸測試

### 全套 pytest：修正前後

2026-12-08 在 Python 3.14.2、pytest 8.4.2 執行；測試 PowerShell process 中的四個 live smoke 開關皆為停用。初次全套命令與結果：

```powershell
$env:PYTHONPATH = "src"
$env:RUN_SENTENCE_TRANSFORMER_SMOKE = "0"
$env:RUN_CONTEXT_INTAKE_OPENAI_SMOKE = "0"
$env:RUN_CONTEXT_INTAKE_OPENAI_E2E = "0"
$env:RUN_OPENAI_API_SMOKE = "0"
.\.venv\Scripts\python.exe -m pytest -q
```

修正前 exit code 1：`787 passed, 6 skipped, 8 failed, 16 errors`，另有 2 warnings。架構檔 BOM 移除後使用相同命令重跑，exit code 1：`788 passed, 6 skipped, 7 failed, 16 errors`，另有 2 warnings。兩次 warnings 都是 pytest cacheprovider 建立 `.pytest_cache\v\cache\nodeids` 與 `lastfailed` 時遇到 WinError 183（檔案已存在），不是測試失敗根因。architecture failure 已消失（8 個 architecture tests 通過），剩下的 7 failures 與 16 errors 全部是 CDC QA snapshot/manifest 缺失。最後一次完整輸出存於本機忽略目錄的 [final-suite.txt](../../../evaluation-runs/window-period-poc/validation-20261208-ab0238f91c1a446287991c5a57be4731/final-suite.txt)；初次 ID 與 traceback 見 [full-suite-summary.txt](../../../evaluation-runs/window-period-poc/validation-20261208-ab0238f91c1a446287991c5a57be4731/full-suite-summary.txt)。

已分類的初次失敗：

- **16 errors** 均在 `tests/test_kb_adapters.py` setup 階段讀取不存在的 `src/clinical_warrant/data/tw_cdc_hiv_qa/manifest.json`。具體涵蓋 CDC records mapping、payload/hash/snapshot/attachment/label validation、manifest 欄位驗證及 manifest snapshot hash 衝突測試；共同原因都是 setup 無法開啟該 manifest。
- **7 個 CDC 相關 failures**：`test_kb_cdc_e2e::test_checked_in_cdc_snapshot_build_validates_with_traceable_chunks`、`test_kb_cleaning::test_119_cdc_records_remove_comments_preserve_numbers_lists_and_original_sources`、`test_kb_cli::test_cdc_adapter_config_records_explicit_use_and_policy_evidence`、`test_kb_cli::test_offline_cdc_cli_build_and_validate`、`test_kb_cli::test_cdc_snapshot_hash_mismatch_is_rejected_with_diagnostics`、`test_kb_cross_source_e2e::test_cdc_and_project_authored_generic_merge_with_rights_quarantine`、`test_kb_preparation::test_cdc_119_cleaned_documents_keep_hash_identity_and_isolate_attachment`。目前 checkout 沒有 `qa.jsonl`／manifest；以下候選目錄也都不存在：`src/clinical_warrant/data/datasets/tw_cdc_hiv_qa`、`datasets/tw_cdc_hiv_qa`、`data/datasets/tw_cdc_hiv_qa`、`src/clinical_warrant/data/tw_cdc_hiv_qa`；`git ls-files` 未列出 CDC QA 快照。不能用跳過測試、假資料或自行重爬來代替原資料。
- **1 architecture failure（已修正）**：`test_architecture.py` 原先解析 `src/clinical_warrant/data/__init__.py` 時遇到 UTF-8 BOM（`U+FEFF`）。在 `src/clinical_warrant/data/context_intake/__init__.py` 與 `src/clinical_warrant/data/context_intake/categories/__init__.py` 也發現 BOM。Commit 5 對這三個檔案只移除開頭的 3 個 BOM bytes，其餘檔案內容不變；修正後 architecture tests 為 `8 passed`，完整測試的 architecture failure 消失。
- **6 skips**：CDC collector 選用依賴 1、模型 smoke 1、OpenAI extractor smoke 1、Context Intake OpenAI E2E 2、OpenAI adapter API smoke 1。live smoke 未啟用，沒有外部 API 呼叫。

以下兩組 focused 命令在 2026-12-08 執行於相同環境、四個 smoke gate 保持停用。PoC tests 為 222 passed、exit 0；其後完整測試也通過所有 PoC tests。既有受影響回歸為 254 passed、5 skipped、exit 0；其後完整測試仍有 CDC 資料相依失敗。

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m pytest -q tests/test_window_period_poc_agents.py tests/test_window_period_poc_evaluation.py tests/test_window_period_poc_policy.py tests/test_window_period_poc_runner.py
```

結果 `222 passed`、exit 0；一則 pytest cache warning（無法寫入 `.pytest_cache\v\cache\nodeids`）。

```powershell
$env:PYTHONPATH = "src"
.\.venv\Scripts\python.exe -m pytest -q tests/test_classifier.py tests/test_context_intake_case_router.py tests/test_context_intake_chat_cli_errors.py tests/test_context_intake_classifier.py tests/test_context_intake_composition.py tests/test_context_intake_conversation_orchestrator.py tests/test_context_intake_coverage.py tests/test_context_intake_evaluation.py tests/test_context_intake_extraction.py tests/test_context_intake_intake.py tests/test_context_intake_openai_extractor.py tests/test_context_intake_openai_sqlite_integration.py tests/test_context_intake_persistence_integration.py tests/test_context_intake_simulation_cli.py tests/test_context_intake_sqlite.py tests/test_context_intake_state.py tests/test_openai_adapter.py tests/test_warrant.py
```

結果 `254 passed, 5 skipped`、exit 0；一則 pytest cache warning。同組 skipped 為真實 SentenceTransformer smoke 1、計費 OpenAI extractor 1、Context Intake OpenAI E2E 2、OpenAI adapter API smoke 1。四個 live/smoke gate 皆停用；未讀取 key／`.env`、未呼叫 API、未下載模型。架構修正後已完成全套重跑，結果列於上方。

### 最終 gate 結果

| Gate | 結果 |
|---|---|
| PoC policy、agents、evaluation、runner 測試 | focused 222 passed、exit 0；全套重跑時亦通過 |
| 受影響的 classifier、Context Intake、OpenAI Adapter、Warrant 測試 | focused 254 passed / 5 skipped、exit 0 |
| `tests/test_architecture.py` | 修正前 1 個失敗；移除 3 個 package resource BOM 後 8 passed、exit 0 |
| 全套 pytest | 修正前 787 passed / 6 skipped / 8 failed / 16 errors；修正後 788 passed / 6 skipped / 7 failed / 16 errors；兩次 exit 1 |
| Live API pilot | 未執行；本次驗收只涵蓋離線流程與回歸測試 |

最後全套的 7 failures 與 16 errors 均由目前 checkout 缺少 `qa.jsonl`／manifest 引起；候選資料目錄均已核對不存在，repo 也沒有追蹤該 CDC QA snapshot。要通過這些既有 CDC 測試，需先取得可核對的原始 snapshot 路徑及其 manifest；不略過測試、不造假資料、不在本 repo 重新爬取來湊通過。

## 限制與解讀

- dry-run 不初始化真實分類模型或 OpenAI client，不讀 `.env`／API key，不發外部請求；CLI 類別匯入不等於建立 provider。
- scripted adapter 的回答是固定流程輸出，不能當作真實 LLM 表現；正式案例也只屬合成資料，不代表臨床 gold 或感染排除。
- 此處理的是固定 CDC 空窗期上限任務，沒有 RAG、真實病患評估或 live pilot。
- 先前 README 記錄的 run `20261208T032354Z-e2a7f12c4a` 在本次以升權唯讀檢查時不存在；上列兩次新 run 為本次可核對的本機報告。
