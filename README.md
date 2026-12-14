# Clinical Warrant HIV 訪談概念驗證（PoC）

本概念驗證研究 HIV 篩檢前訪談中，三種策略如何整理受訪者提供的資訊、使用公開衛教來源並產生供工作人員檢視的摘要。資料包含 8 個合成開發個案，不是臨床服務或臨床效能證據。

## 研究設計

固定腳本在相同資料包及預定揭露訊息下，比較基本訪談、明確加入來源與適用性檢查，以及結構化抽取與控制流程。三組沿用共同訪談契約與生命週期：

| 組別 | 實際策略 |
| --- | --- |
| A | 基本訪談；依可見對話與共同任務作答，不推測未提供資訊。 |
| A+ | 明確依據資料包中的公開來源及任務政策，回答前檢查資訊是否足夠、規則是否適用及回答範圍；不使用 B 的結構化抽取與續接控制。 |
| B | 加入結構化事實抽取、來源／事件引用檢核及已驗證狀態續接；未知、拒答、矛盾及更正需保留。 |

固定腳本使用 A/A+ 的 `interview-prompts.v4`、B 的 `interview-prompts.v7`。封存保存各場實際使用的提示版本、摘要雜湊及執行紀錄；封存不會成為目前 runtime 的提示來源。

研究矩陣為 8 案 × 2 種資訊揭露順序（集中／分散）× 3 組，共 48 場。封存實際包含 24 場 v3 baseline 和 v4 新增四案的 24 場。原始 48 場與單場補跑補充分析分開保存，補充分析不取代原統計。

- [原始 48 場封存與統計](evaluation-results/fixed-script-48/README.md)
- [單場補充與替換後統計](evaluation-results/fixed-script-48/supplement/README.md)
- [固定腳本設計、版本與驗證方式](docs/guides/interview-fixed-script-48.md)

## 系統與資料

後端以 Python 提供訪談 HTTP API、SQLite session 儲存、Knowledge Base CLI 與實驗工具；`web/` 是 React、TypeScript、Vite 前端。訪談 API 契約版本為 `contracts/interview/v1/`。前端瀏覽器 mock 和後端 `--mode mock` 是兩種不同 transport，後端 mock 會透過 HTTP 寫入 SQLite。

CDC 快照包含 119 筆 FAQ。逐筆檢視來源用途與重用權利後，4 筆列為一般衛教用途；研究 Bundle 有 4 個來源、0 條醫療規則。這是特定研究資料包的來源狀態，不是所有 runtime 的預設 KB；各場輸入依其鎖定資料包及設定判定。Bundle 來源審查與案例—FAQ 人工共識是不同證據，均非臨床審核。

- [CDC 來源審查與 Bundle 證據](docs/reviews/cdc-faq-dev8-source-review-20261212.md)
- [CDC 人工審查共識](docs/reviews/cdc-faq-dev8-review-consensus.md)
- [來源蒐集指南](docs/guides/data-collection.md)與[Knowledge Base 操作指南](docs/guides/rag-kb-usage.md)

## 安裝與啟動

需要 Python 3.10 以上。於 repository 根目錄建立環境並安裝開發、HTTP、資料蒐集、評閱及 OpenAI adapter 依賴：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,collect,interview,interview-review,openai]"
```

啟動後端 HTTP mock（預設 `127.0.0.1:8000`）：

```powershell
.\.venv\Scripts\python.exe -m clinical_warrant.interfaces.http --mode mock
```

前端需要 Node.js 20.19 以上。在另一個終端啟動 Vite，使用後端 HTTP mock：

```powershell
Set-Location web
npm.cmd ci
$env:VITE_API_MODE = 'real'
npm.cmd run dev
```

開啟 Vite 顯示的本機網址。預設 proxy 將 `/api` 轉到 `127.0.0.1:8000`。模型憑證只可由後端研究環境使用，不可放入前端。完整本機流程見[PoC 指南](docs/guides/interview-poc.md)及[前端 README](web/README.md)。

## 測試與工具入口

Python 離線測試使用本地 fixtures：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

前端的 `npm.cmd run typecheck`、`npm.cmd run build`、`npm.cmd run test:e2e` 與 `npm.cmd run test:e2e:real` 是不同檢查，詳見 [web/README.md](web/README.md)。OpenAI smoke test 預設略過，設定 `RUN_OPENAI_API_SMOKE=1` 才會送出 API 請求，見[說明](docs/validation/openai-api-smoke-test.md)。

一般訪談實驗入口是 `scripts/run_interview_experiment.py`。以實際 v4 資料包驗證格式，不會執行場次或呼叫模型：

```powershell
.\.venv\Scripts\python.exe scripts/run_interview_experiment.py --dataset evaluation/interview/development/dev_hiv_interview_v4_fixed_script_8cases --validate-only
```

Knowledge Base CLI 子命令為 `clinical-warrant kb build`、`clinical-warrant kb merge`、`clinical-warrant kb validate`。評閱材料匯出與計分入口為 `scripts/export_interview_review.py`、`scripts/score_interview_experiment.py`。使用方式見[實驗工具指南](docs/guides/interview-experiments.md)。完整 Python 離線測試含封存檢查，需本機 Git 物件庫保有固定來源 commit `14d33516e42d2828b73c9c778648dba42dd9e94c` 及其 blob，精簡來源若缺少物件可能無法通過。

## 專案目錄與文件

```text
src/clinical_warrant/     後端業務模組、bootstrap、HTTP 與 CLI
contracts/                版本化 API 契約
web/                      React 前端及前端測試
data/                     原始／封存來源資料
evaluation/interview/     版本鎖定的研究資料包
evaluation-results/       固定腳本結果、補充分析與盲評封存
scripts/ tools/            實驗、Knowledge Base、封存與評閱工具
tests/                    Python 離線測試及活頁簿驗證
docs/                     架構、操作指南與研究證據索引
```

從[文件索引](docs/README.md)進入：系統細節見[架構說明](docs/design/architecture.md)，API 契約見[訪談 API 文件](docs/design/interview-api.md)，研究執行與結果見上方固定腳本指南及封存 README。
