# Clinical Warrant HIV 訪談與衛教交接 PoC

本專案提供 HIV 篩檢前訪談、衛教來源引用與人工交接的研究原型。後端以版本化契約保存對話、已知與未知資訊、來源依據及摘要；前端提供受訪者訪談與工作人員檢視介面。這是工程與研究工具，不是臨床服務，也不代表醫療內容已完成臨床驗證。

## 研究架構

同一訪談流程可執行三種策略，並在相同資料與設定下比較：

- **A**：基本訪談提示。
- **A+**：在 A 的提示基礎上明確檢查回答範圍及公開來源。
- **B**：加入結構化事實抽取、來源與規則檢核、已驗證狀態的續接控制。

三組都使用同一版訪談契約、個案資料、任務政策及 Knowledge Bundle。A、A+ 不會使用 B 的結構化控制資料；組別差異由版本化提示與執行紀錄保存。各組功能細節及限制見[實驗工具指南](docs/guides/interview-experiments.md)與[架構說明](docs/design/architecture.md)。

## 主要目錄

```text
src/clinical_warrant/
├── modules/
│   ├── interview/             # 訪談狀態、生命週期、模型代理與 SQLite 儲存
│   ├── interview_evaluation/  # 資料包、實驗執行、盲評與報告
│   └── knowledge_base/        # 來源清理、文件切分、品質檢查與 Bundle 輸出
├── bootstrap/                 # 組裝訪談及 Knowledge Base 服務
├── infrastructure/            # 共用 OpenAI Responses Adapter
└── interfaces/
    ├── http/                  # 訪談 HTTP API
    └── cli.py                 # Knowledge Base CLI
contracts/interview/v1/        # 對外 JSON 契約
web/                           # React、TypeScript、Vite 前端
data/archive/                  # 歷史來源與研究資料
evaluation/interview/          # 訪談資料包與 v3 baseline / v4 開發來源
evaluation-results/            # 已封存的研究執行與評閱資料
scripts/ tools/                # 執行、匯出、建置與封存檢查工具
tests/                         # 離線 Python 測試
```

## 安裝

需要 Python 3.10 以上。建立虛擬環境並安裝後端、離線測試與 HTTP 開發依賴：

```powershell
python -m venv .venv-interview
.\.venv-interview\Scripts\python.exe -m pip install -e ".[dev,collect,interview,interview-review,openai]"
```

啟動本機 HTTP mock 後端：

```powershell
.\.venv-interview\Scripts\python.exe -m clinical_warrant.interfaces.http --mode mock
```

前端需要 Node.js 20.19 以上。先在終端 A 啟動本機 HTTP mock 後端，再於終端 B 啟動 Vite 並選擇 HTTP transport：

```powershell
cd web
npm install
$env:VITE_API_MODE = 'real'
npm run dev
```

本機前端預設使用瀏覽器內的 mock；上方步驟改用後端 HTTP mock。Vite 會將同源 `/api` 代理至 `127.0.0.1:8000`。前端模式與路由詳見 [web/README.md](web/README.md)。模型憑證只放在後端環境，不能放入前端。

確認安裝後的 CLI 入口：

```powershell
.\.venv-interview\Scripts\clinical-warrant.exe --help
```

## 離線測試

一般測試使用本地 fixtures，不會呼叫 OpenAI：

```powershell
.\.venv-interview\Scripts\python.exe -m pytest -q
```

OpenAI API smoke test 預設略過。只有明確設定 `RUN_OPENAI_API_SMOKE=1` 時才會送出 API 請求；細節見[Smoke Test 說明](docs/validation/openai-api-smoke-test.md)。前端的 typecheck、build 與瀏覽器測試是獨立檢查，請分開記錄，不能用其中一項代替其他驗收。

## 訪談實驗

目前一般訪談實驗 CLI 是 `scripts/run_interview_experiment.py`。它驗證指定資料包或執行指定條件；預設及 `--dry-run` 使用 mock，只有明確提供 live 設定才會呼叫模型。以下命令只驗證／執行工程 fixture，不呼叫模型：

```powershell
.\.venv-interview\Scripts\python.exe scripts/run_interview_experiment.py --dataset tests/fixtures/interview_engineering --validate-only
.\.venv-interview\Scripts\python.exe scripts/run_interview_experiment.py --dataset tests/fixtures/interview_engineering --dry-run --output runtime-data/interview-run.json
```

已完成的固定腳本 48 場封存位於 [`evaluation-results/fixed-script-48/`](evaluation-results/fixed-script-48/README.md)，包含 24 場 v3 baseline 與 24 場 v4 新增案例條件；該 24 場 v3 baseline 是現行研究來源，不是已淘汰的 v2 pilot plan。補充診斷、替換後 selected 48 與 all-consumed 統計見[補充封存紀錄](evaluation-results/fixed-script-48/supplement/README.md)。原始 48 場與補充分析分開保存，未以補跑結果覆寫原統計。prompt v4/v7、A/A+/B 設計、封存驗證與重現命令見[固定腳本研究指南](docs/guides/interview-fixed-script-48.md)。其他資料包的匯出、盲化與計分方式見[實驗指南](docs/guides/interview-experiments.md)。離線 fake 或合成資料只驗證工程流程，不構成模型、醫療或臨床效能證據。

## Knowledge Base

[CDC 快照](data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/)包含 [QA 資料](data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/qa.jsonl)、[原始 HTML](data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/raw/) 與 [manifest](data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/manifest.json)。`kb build` 會核對來源雜湊，`kb merge` 合併已建置的資料，`kb validate` 驗證輸出。來源雜湊不符時建置會停止。

研究端依用途審閱來源與權利，將核准的 Knowledge Bundle 鎖定版本及 SHA-256 後，才匯入訪談實驗。詳見[資料蒐集指南](docs/guides/data-collection.md)、[知識庫操作指南](docs/guides/rag-kb-usage.md)與[文件索引](docs/README.md)。
