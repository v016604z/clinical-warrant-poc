# 訪談 PoC 本機操作

本指南說明本機 FastAPI 服務的啟動與瀏覽器整合驗收。HTTP 契約見[前端 API 交接](frontend-api-handoff.md)及 `contracts/interview/v1/`；資料包、離線 runner、JSONL 盲評與計分見[實驗工具指南](interview-experiments.md)。

## 環境與安裝

需要 Python 3.10 以上。依[專案 README](../../README.md)在 repository 根目錄建立 `.venv`，並安裝列出的開發與 HTTP 依賴；README 的 extras 也包含本指南 live 模式使用的 OpenAI adapter。

API 預設以 SQLite 保存 session，資料庫位於 `runtime-data/interview-demo.sqlite3`。`runtime-data/` 與虛擬環境均不納入版本控制。

## 啟動本機 API

```powershell
& .\.venv\Scripts\python.exe -m clinical_warrant.interfaces.http --mode mock
```

預設監聽 `127.0.0.1:8000`、單一 worker；OpenAPI 位於 `/openapi.json`，互動文件位於 `/docs`。可用 `--db`、`--host`、`--port` 指定本機位置。後端 `--mode mock` 是真實 HTTP 服務與 SQLite，和前端瀏覽器內的 localStorage mock 不同。此 PoC 不含帳號或正式部署設定。

## 前端瀏覽器驗收

`web/README.md` 記錄前端安裝、型別檢查、build、瀏覽器 mock 測試與 real HTTP 測試的目前指令。real HTTP 測試使用隔離的 mock server 和暫存 SQLite，不呼叫 live 模型 API。typecheck、build、mock 瀏覽器測試與 real HTTP 測試是不同驗收項目，應分別記錄結果。

## Live API 設定

Live 模式須明確提供研究端設定檔及後端憑證：

```powershell
& .\.venv\Scripts\python.exe -m clinical_warrant.interfaces.http `
  --mode live --config runtime-data/api-config.json
```

設定檔包含 `run_config`、`task_policy` 與 `knowledge_bundle`。`run_config` 指定 model、回合與呼叫上限、輸出 token 上限、時間錨點及重試次數；API 設定也可帶入經驗證的 `reasoning_effort` 與 `service_tier`。SDK retry 固定為 0，由 runner 逐次管理有限重試。憑證只存於研究端後端環境，不得放進前端、資料包或 run 產物。

正式或付費呼叫前，須另行核准資料範圍、模型設定與預算；mock 驗收不能代替模型品質或臨床驗證。
