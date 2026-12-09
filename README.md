# clinical-warrant-poc

A proof-of-concept for clinical warrant-based response decision support using sentence embeddings and rule-based validation.

HIV 篩檢前訪談後端與三組實驗工具的入口見[訪談 PoC 指南](docs/guides/interview-poc.md)、[前端契約交接](docs/guides/frontend-api-handoff.md)與[工程驗收](docs/validation/interview-poc-acceptance.md)。預設採離線工程 fixture；前端由另一工作線維護。

已確認的 DEV-001～DEV-008 合成開發資料整合與 48 場離線流程，見[開發資料指南](docs/guides/interview-development.md)。Development Set 僅供開發驗證，正式評估須使用獨立資料集。

## 專案結構

採用 Python Packaging Authority（PyPA）文件中的 `src` 佈局，將可匯入的程式碼與專案工具、文件分開。

```text
clinical-warrant-poc/
├── data/archive/              # 封存研究資料、分類來源與舊 fixture
├── docs/
│   ├── design/                 # 系統與資料設計
│   ├── guides/                 # 開發、CLI 與資料操作指南
│   ├── plans/                  # 研究計畫與提案
│   ├── references/             # 研究參考文件
│   ├── results/                # 歷史結果與驗收摘要
│   └── validation/             # 驗收與 smoke test 記錄
├── evaluation/
│   ├── context_intake/         # Context Intake fixtures 與分類資料
│   ├── v1/                     # 四類合成評估資料
│   ├── v2/                     # 知識庫試驗資料與報告
│   └── window_period_poc/      # 空窗期 PoC 輸入
├── evaluation-runs/            # 本機產生、由 gitignore 排除的執行結果
├── scripts/                    # 評估與 PoC runner
├── tools/
│   └── crawl_cdc_hiv_qa.py     # CDC 愛滋主題資料蒐集器
├── pyproject.toml             # 套件、CLI 與 pytest 設定
├── src/clinical_warrant/
│   ├── modules/                # 依業務能力劃分的模組化單體
│   │   ├── classification/    # 分類公開 API；內含 domain/application/infrastructure
│   │   ├── decision/          # warrant 決策公開 API；內含 application
│   │   └── evaluation/        # 情境評估公開 API；含 application/infrastructure
│   ├── shared/domain/         # 共用契約與 catalog 純型別/驗證
│   ├── infrastructure/        # 共用 JSON catalog loader
│   ├── interfaces/cli.py      # CLI adapter
│   ├── bootstrap/             # 組裝應用程式與 adapters
│   ├── data/                  # 隨 Python 套件發布的 runtime JSON 資源
│   ├── __init__.py            # 套件版本
│   └── __main__.py            # python -m clinical_warrant 入口
├── tests/                     # 離線單元及 CLI 測試
├── .gitignore
├── LICENSE
└── README.md
```

CDC QA 原始快照目前不在這份 checkout；`src/clinical_warrant/data/` 是套件 runtime 資源，不含 CDC QA 快照。若需建立快照，請依[資料蒐集指南](docs/guides/data-collection.md)使用既有 crawler；封存 taxonomy 對照檔位於 `data/archive/taxonomy/CDC_HIV_FAQ_Problem/`。

文件分類與入口見[文件導覽](docs/README.md)；封存資料的用途及其與套件資源的差異見[封存資料說明](data/archive/README.md)。

目前已建立可安裝的 Python 套件與命令列入口。`decide` 可讀取 JSON 並輸出三態決策；`evaluate` 可執行 JSONL 情境評估並保存逐筆報告。

## 開發

使用 Python 3.10 以上版本，在專案目錄建立隔離環境並安裝套件與開發依賴：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

首次使用真實 encoder 前，依[分類器文件](docs/guides/classifier.md)先安裝 PyTorch 官方 CPU wheel，再安裝固定版本的 model extra；模型第一次載入需連線下載，模型權重沿用 Hugging Face 快取，prototype vectors 可用 `CLINICAL_WARRANT_CACHE` 指定位置。

查看命令列說明並執行測試：

```powershell
.\.venv\Scripts\clinical-warrant.exe --help
.\.venv\Scripts\python.exe -m clinical_warrant --help
.\.venv\Scripts\python.exe -m pytest
```

句向量分類器使用的模型、revision、CPU 執行方式、快取與 128-token 限制，見[分類器文件](docs/guides/classifier.md)。一般測試不載入模型；真實模型 smoke test 須明確啟用。

程式分層、模組公開 API、依賴方向與 Python import 入口，見[架構文件](docs/design/architecture.md)。本次重構移除了六個舊 root-level Python imports；請改用新的模組公開 API或組裝入口。

單筆決策 CLI 的 JSON 格式、三態優先順序與限制見[決策 CLI 文件](docs/guides/decision-cli.md)。

Context Intake 的 14 類分類、個案欄位收集、Coverage 公式與現行架構見[功能規格](docs/design/context-intake-spec.md)及[架構文件](docs/design/architecture.md)。Context Intake 分類評估是獨立的研究流程；分類指標不代表欄位抽取正確性或臨床效能，多輪評估結果亦須依實際執行狀態標示。

### Context Intake 即時對話與離線示範

執行即時對話前，需依[分類器文件](docs/guides/classifier.md)的順序先安裝 PyTorch CPU wheel，再安裝 OpenAI 與模型 extras：

```powershell
.\.venv\Scripts\python.exe -m pip install torch==2.14.1 --index-url https://download.pytorch.org/whl/cpu
.\.venv\Scripts\python.exe -m pip install -e ".[dev,openai,model]"
```

即時對話使用 OpenAI API（在專案 `.env` 或程序環境設定 `OPENAI_API_KEY`，可用 `OPENAI_MODEL` 指定模型），並將匿名 Participant ID、Session/Case ID、結構化欄位及回合 metadata 保存到本機 SQLite。預設資料庫為 `runtime-data/context-intake.sqlite3`；SQLite 不保存 API Key 或完整對話原文。`--threshold` 預設 `0.5` 是 POC 起始值，正式研究評估須另行校準 14 類分類器門檻。離開後以原有 Participant ID 和 Session ID 恢復；缺少其中一個、ID 不符或 Session 不存在時，CLI 會拒絕恢復：

```powershell
.\.venv\Scripts\clinical-warrant.exe intake chat
.\.venv\Scripts\clinical-warrant.exe intake chat --session-id SESSION_ID --participant-id PARTICIPANT_ID
```

互動中輸入自由文字；`:case` 查看目前個案，`:use CASE_ID` 切換，`:clear` 清除目前關聯但保留既有個案，`:exit` 離開。每輪顯示 Category、選取/已知欄位、補問與 Coverage。OpenAI API 發生錯誤時，該輪不會寫入未完成狀態。不要在共享電腦或未受保護的資料夾保存真實個案資料。

Commit 5 的 synthetic SQLite 端到端 runner、可重現命令、報告欄位與測試結果解讀見[驗收文件](docs/validation/context-intake-commit5-validation.md)。該 runner 使用 Fake classifier/provider，不呼叫外部 API；結果只驗證工程流程，不代表真實模型品質或臨床效能。

離線示範使用固定的合成多輪對話 fixture，接線的是 fixture classifier / extractor，不呼叫真實模型、不連網，也不代表實際使用者或臨床評估。`demo --step` 只在每輪暫停供人工檢視，仍會自動依 fixture 回放，不能輸入自由文字。

```powershell
.\.venv\Scripts\clinical-warrant.exe intake demo --fixture evaluation/context_intake/synthetic_multiturn.json
.\.venv\Scripts\clinical-warrant.exe intake demo --fixture evaluation/context_intake/synthetic_multiturn.json --step
.\.venv\Scripts\clinical-warrant.exe intake evaluate --input evaluation/context_intake/synthetic_multiturn.json --output evaluation-runs/context-intake-simulation
```

`demo` 將逐輪輸出與指標印到 stdout，不寫檔；`evaluate` 在輸出目錄建立不可覆寫的 `run-*` 子目錄，內含 `summary.json`、`predictions.jsonl`、`errors.jsonl`。評估指標是 fixture 標註下的抽取 exact match、嚴格型別狀態欄位正確率、重複待答次數、更正前後值與各 Case / Category Coverage，只用於離線流程契約檢查。執行環境若尚未安裝本專案，請先依上方開發步驟建立 `.venv` 並安裝套件。

較早一次離線 fixture 驗收曾受當時 Python／WSL 環境限制；日期、受阻命令與 SQLite 檔案忽略檢查見[Commit 5 驗收文件的歷史環境記錄](docs/validation/context-intake-commit5-validation.md#2026-11-23-歷史環境檢查)。該記錄不代表目前 Python 環境或即時對話 CLI 的驗證狀態。

舊 Registry 版本且仍有 Active Category 的 Session 不可直接以新版 Registry 恢復；保留資料需配對舊 Registry，或另行審查 migration。相關相容性限制見[功能規格](docs/design/context-intake-spec.md)及[架構文件](docs/design/architecture.md)。

CDC 愛滋公開問答的蒐集範圍、執行方式與資料使用限制見[資料蒐集指南](docs/guides/data-collection.md)。目前 checkout 缺少 QA 快照及 manifest，請先依指南使用 crawler 取得資料，再執行知識庫命令。

可複用 RAG Knowledge Base 的資料處理契約、版本策略與驗收範圍見[資料契約 v1](docs/design/rag-kb-schema.md)；離線命令、權利設定、review evidence 與失敗診斷見[KB 使用與驗收](docs/guides/rag-kb-usage.md)。Commit 6 的 CDC／跨來源驗收曾記錄 384 passed、1 skipped；此歷史結果不代表目前全套測試狀態，最新 Context Intake 驗收見[Commit 5 驗收文件](docs/validation/context-intake-commit5-validation.md)。

### KB command line

The CDC QA snapshot and manifest are not included in this checkout. After obtaining them with the [data collection guide](docs/guides/data-collection.md), build the snapshot locally. `--as-of` and `--stale-after-days` are required; strict mode is opt-in and defaults to false.

```powershell
.\.venv\Scripts\clinical-warrant.exe kb build --adapter cdc_qa --source-root data/archive/datasets/tw_cdc_hiv_qa --input data/archive/datasets/tw_cdc_hiv_qa/qa.jsonl --output-dir evaluation-runs/kb-cdc --intended-use local_reference --usage-decision unknown --as-of 2026-11-22 --stale-after-days 1095
.\.venv\Scripts\clinical-warrant.exe kb validate --dataset evaluation-runs/kb-cdc
.\.venv\Scripts\clinical-warrant.exe kb merge --inputs evaluation-runs/kb-cdc --output-dir evaluation-runs/kb-merged
```

For `generic_jsonl`, provide `--dataset-id`, `--attribution`, and `--rights-config FILE` containing the complete rights object required by the schema. This repository has no generic rights or mapping config file; create a UTF-8 JSON file for the source and intended use. For the checked-in nonmedical fixture, a minimal conservative `rights.json` is:

```json
{
  "status": "unknown",
  "statement": "Rights have not been verified for this use.",
  "policy_locators": [],
  "intended_use": "local_fixture_validation",
  "usage_decision": "unknown"
}
```

Then run the fixture with the standard field names (so no mapping file is needed):

```powershell
.\.venv\Scripts\clinical-warrant.exe kb build --adapter generic_jsonl --input tests/fixtures/kb_generic.jsonl --output-dir evaluation-runs/kb-generic --dataset-id example_articles --attribution "Example Publisher" --rights-config rights.json --as-of 2026-11-22 --stale-after-days 1095
```

An optional `--mapping FILE` contains a JSON object of logical fields to source field names. Build publishes a new immutable run directory; an existing output path is an error.

## 情境評估

使用 repo 內的合成測試資料執行情境評估；模型只在此命令開始後載入一次：

```powershell
.\.venv\Scripts\clinical-warrant.exe evaluate --input evaluation/v1/synthetic_hiv_cases.jsonl --output evaluation-runs
```

每次執行會在輸出目錄新增獨立的 `run-*` 子目錄，包含 `summary.json`、`predictions.jsonl` 與 `errors.jsonl`。預期與實際結果不一致會記錄在報告中，不會使評估程序失敗；`errors.jsonl` 空白表示此批次各項預期欄位皆相符。所有案例都使用虛構文字與軟體流程用的玩具條件，不代表臨床驗證或準確率保證。資料格式、指標分母及比較方式見[情境評估文件](docs/guides/evaluation.md)。

HIV 空窗期的 12 筆合成情境、兩組 Agent、多輪 dry-run 指令及限制見[PoC 文件](evaluation/window_period_poc/README.md)；Commit 5 的測試與 dry-run 結果見[驗收摘要](docs/results/window-period-poc/validation.md)。dry-run 使用 fake/scripted adapter，不呼叫 OpenAI，也不代表模型表現。

固定模型 revision、CPU 與預設 threshold `0.5` 的一次真實模型 baseline 為 20/20 分類正確率 19/20（0.95）、unknown rate 2/20（0.10），決策、缺漏欄位與 reason codes 均為 20/20；未使用評估資料調整 threshold。唯一分類錯誤是 `missing-null-marker`，但該例決策及其餘欄位比對正確。詳見[baseline 摘要](docs/results/baseline/summary.json)及[報告說明](docs/results/baseline/README.md)。

## 參考

- [PyPA：src layout vs flat layout](https://packaging.python.org/en/latest/discussions/src-layout-vs-flat-layout/)：本專案目錄佈局的依據。
- [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html)：後續命名、匯入與程式碼風格的參考；這份骨架並非 Google 的制式專案模板。
