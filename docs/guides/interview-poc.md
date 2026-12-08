# 訪談 PoC 開發與交付

本輪實作後端、共同契約及實驗工具。完整計畫為 [實作計畫](../plans/Clinical_Warrant_PoC_Codex_Implementation_Plan_v1.md)，前端同學先讀 [API 交接](frontend-api-handoff.md) 與 [契約設計](../design/interview-api.md)。共同 JSON 格式與離線 mock 範例在 repo 的 `contracts/interview/v1/`。

## 環境

一般環境使用 Python 3.10 以上，安裝：

```powershell
python -m venv .venv-interview
.\.venv-interview\Scripts\python.exe -m pip install -e ".[dev,interview,openai]"
```

本次工作區原 `.venv` 已失效，另建 `.venv-interview` 並實際驗收，不覆寫原環境。`.tools`、`.venv-interview`、`.worktrees`、`runtime-data` 都由 Git 忽略。舊 CLI 與舊資料庫保留；新訪談資料庫預設 `runtime-data/interview-demo.sqlite3`。

預設 mock／dry-run 不呼叫付費 API。live 重用既有後端憑證設定；憑證不得放進前端、資料包或實驗產物。精確入口與最新驗收記錄見 [工程驗收](../validation/interview-poc-acceptance.md)。

## 啟動 API

```powershell
.\.venv-interview\Scripts\python.exe -m clinical_warrant.interfaces.http --mode mock
```

預設 `127.0.0.1:8000`、單一 worker；OpenAPI `/openapi.json`，互動文件 `/docs`。可用 `--db`、`--host`、`--port` 指定開發位置。前端開發來源預設允許 `localhost:5173`／`127.0.0.1:5173`。API 不包含帳號或正式部署設定。

live 入口需明確設定：

```powershell
.\.venv-interview\Scripts\python.exe -m clinical_warrant.interfaces.http --mode live --config runtime-data/api-config.json
```

設定 JSON 包含 `run_config`、`task_policy`、`knowledge_bundle`。`run_config` 必須給定研究端指定的 model、max_rounds、max_calls、max_output_tokens、time_anchor、max_attempts；時間需有時區。新 runtime 的 SDK retries 固定為 0，有限外層重試逐 attempt 計數。model 及上限不能由 dry-run 默默帶入 live。

來源 bundle 為版本化 `sources`／`rules` 陣列，項目使用 id、version、完整 text／statement／template、allowed_uses。受限規則另給 required_fields、premises、exceptions、limitations；每個條件格式為 `{field_key, operator:"equals", value}`。只有明列 global_fields 才可使用初始資料，其他欄位須同一公開事件。來源模板須包含全部必要限制；本輪保守比對完整模板，不支援自由改寫的語意驗證。具體臨床值及條件由研究端提供。

每個 API session 另存私有 runtime manifest 與主張檢核紀錄；設定改版不會透明套到舊訪談。模型送出前先保存 attempt 預留，重啟時未完成 attempt 保留 interrupted 與未知用量。模型失敗保留原文，成功後才一起提交新事實及回覆；人工修訂不進模型歷程。

## 實驗入口

```powershell
.\.venv-interview\Scripts\python.exe scripts/run_interview_experiment.py --dataset tests/fixtures/interview_engineering --validate-only
.\.venv-interview\Scripts\python.exe scripts/run_interview_experiment.py --dataset tests/fixtures/interview_engineering --dry-run --output runtime-data/interview-run.json
.\.venv-interview\Scripts\python.exe scripts/export_interview_review.py --run runtime-data/interview-run.json --output runtime-data/review.jsonl
.\.venv-interview\Scripts\python.exe scripts/score_interview_experiment.py --run runtime-data/interview-run.json --mapping runtime-data/review.jsonl.mapping.json --annotations runtime-data/review.jsonl.annotations.json --output runtime-data/metrics.json
```

每次執行換新的輸出路徑；已存在的 run、評閱與報告不覆寫。review JSONL 交給評閱者，mapping 留在研究端分開保存；annotation template 預設全部 pending_review。人工判讀完整可見文字與原始摘要後另存 annotations，再執行計分。上述工程包是一個基本個案、兩版本、三組共六場，不是研究樣本；正式資料包使用相同 `--dataset` 入口。詳細格式與標註欄位見[實驗工具指南](interview-experiments.md)。

CLI run 另記 Git SHA、是否有未提交內容、實際 Python 原始碼雜湊、三組提示雜湊、共同契約版本與資料包雜湊。這些是重現依據，不是評分正解。研究端應固定版本後另建新 run，不能回填或覆寫舊結果。

live runner 入口為同一支 script 加 `--live --config PATH_TO_RUN_CONFIG`，明確提供共同模型、上限與時間基準；沒有憑證寫入或付費呼叫會在 dry-run 發生。本輪僅驗證離線入口。

## 待研究端提供

- development／held_out 正式個案包與版本、split、固定時間基準及檔案雜湊。
- 同一基本個案兩種資訊揭露分布的有限腳本、同義問法、公開事件指涉、未知／拒答與更正範圍。
- 共同訪談核心項目、分支與停止政策。
- 公開來源與規則的 ID、版本、支持段落、前提、例外及允許用途。
- 獨立應報告集合、必要交接集合、語意判讀規格及人工標註。
- live 模型、生成設定、回合與呼叫預算凍結；本輪不自行執行付費批次。

## 待前端串接

前端同學負責 C06–C08。請以相同範例驗證 mock／real client，串接建立／對話／重送／刷新／結束／交接／修訂／下載；來源跳轉分別處理 dialogue、initial_metadata 與 reference。人工修訂永遠另存，沒有 AI 摘要仍可對當時 session revision 註記。最終瀏覽器驗收需待前端提供後進行。
