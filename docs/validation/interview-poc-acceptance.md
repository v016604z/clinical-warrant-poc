# 訪談 PoC 工程驗收紀錄

日期：2026-12-08。開發基準 `dev`：`3354d16`；整合分支 `feat/interview-integration`。正式個案、臨床來源及人工參考尚未交付；本文件記錄離線工程驗收，不是醫療或研究成效。

## 環境

原 `.venv` 的 Python 3.14 路徑已失效，保留原狀。當時於 `.tools/python-official/tools/` 使用 Python 官方 NuGet 3.12.10 發行版，標準庫 `venv` 建立 `.venv-interview`；該 runtime 位置是 2026-12-08 的環境紀錄，不是目前可用路徑。uv standalone Python 的 DLL 及 uv venv launcher 曾被 Windows 應用程式控制封鎖，已改用官方 runtime 與標準 venv；未調整系統安全原則。

驗收版本：Python 3.12.10、pytest 8.4.2、FastAPI 0.165.2、Uvicorn 0.56.0、HTTPX 0.29.0、Pydantic 2.14.4、jsonschema 4.26.0、OpenAI 3.66.0。所有依賴安裝在新 venv。沒有使用真實模型呼叫或執行付費批次。

測試先建立 `runtime-data`，並指定可寫入的 cache 與 temp：

```powershell
New-Item -ItemType Directory -Force runtime-data | Out-Null
.\.venv-interview\Scripts\python.exe -m pytest <測試路徑> -q --tb=short -o cache_dir=runtime-data/pytest-cache --basetemp=runtime-data/<本次獨立目錄>
```

## C01 與修改前基準

C01 `4b532f1`：JSON Schema 語法、共用範例、六態與 VisibleContext 白名單，以及既有架構測試，9 passed，exit 0。第一次使用預設 pytest cache 出現既有目錄不可寫警告，後續改指定 runtime-data。

新模組實作前完整舊測試加 C01：700 passed、5 skipped、7 failed、115 errors，exit 1，詳細本機紀錄 `runtime-data/baseline-tests.log`。當時既有 KB 測試引用不在該 checkout 的 CDC QA 快照路徑 `src/clinical_warrant/data/tw_cdc_hiv_qa/manifest.json`，以及搬移前的 `docs/rag-kb-schema.md`，造成失敗。CDC 快照現已保存在 `data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/`；舊測試結果只描述當時狀態，不代表目前資料封存狀況。本輪不重抓資料、不改寫來源。最初一次測試另因 basetemp 父目錄不存在而產生 setup errors，建立目錄後已重新跑出上述基準。

相關舊回歸集合實際執行：CLI、公開 API、架構、Context Intake 狀態／SQLite／持久化／對話／模擬 CLI／錯誤、空窗期 agents／policy／runner／evaluation、既有 adapter、C01 契約，共 330 passed、1 skipped，exit 0。略過項目是需明確 opt-in 的付費 OpenAI smoke test。

## 驗收界線

工程 fixture 不計入 8／24 正式研究個案；人工評閱未完成時保留 pending_review。未執行 live 模型品質驗證、正式資料評估或瀏覽器前端驗收。前端由同學另行維護，本輪不建立替代畫面。

## C02–C12 最終整合

以下命令已在整合 worktree 實際執行，使用同一 `.venv-interview`，沒有付費模型請求：

```powershell
.\.venv-interview\Scripts\python.exe -m pytest tests/interview tests/interview_evaluation tests/test_interview_contracts.py tests/test_interview_integration.py tests/test_architecture.py tests/test_openai_adapter.py -q --tb=short -o cache_dir=runtime-data/pytest-cache --basetemp=runtime-data/c12-final-acceptance
```

結果 **82 passed、1 skipped，exit 0**。略過的是付費 live smoke；驗收涵蓋六態與事件更正、三態規則前提／例外、精確來源模板及限制、A／A+ 不使用 B 控制、每 attempt 的預算與中斷記錄、API 去重／失敗重試／停止與失敗交錯、review 併發、設定換版阻擋、來源及原稿保留。實際 subprocess 啟動 HTTP server，三次程序啟停後確認原文與摘要一致。live 缺顯式設定時會在建立資料庫或尋找憑證前 exit 2。

完整測試最後重跑為 **761 passed、5 skipped、7 failed、115 errors，exit 1**，紀錄 `runtime-data/full-validation.log`。失敗仍為開工前相同的舊 KB 文件／CDC 快照缺失，沒有新增失敗類別；不能把整個 repository 宣稱為全綠。相關舊 CLI／Intake／空窗期案例在完整重跑中通過；前述 330 項獨立基準亦已實跑。

實際 CLI 管線（每一命令 exit 0）：

```powershell
.\.venv-interview\Scripts\python.exe scripts/run_interview_experiment.py --dataset tests/fixtures/interview_engineering --validate-only
.\.venv-interview\Scripts\python.exe scripts/run_interview_experiment.py --dataset tests/fixtures/interview_engineering --dry-run --output runtime-data/c12-final-engineering-run.json
.\.venv-interview\Scripts\python.exe scripts/export_interview_review.py --run runtime-data/c12-final-engineering-run.json --output runtime-data/c12-review.jsonl
.\.venv-interview\Scripts\python.exe scripts/score_interview_experiment.py --run runtime-data/c12-final-engineering-run.json --mapping runtime-data/c12-review.jsonl.mapping.json --annotations runtime-data/c12-review.jsonl.annotations.json --output runtime-data/c12-pending-metrics.json
.\.venv-interview\Scripts\python.exe scripts/score_interview_experiment.py --run runtime-data/c12-final-engineering-run.json --mapping runtime-data/c12-review.jsonl.mapping.json --annotations runtime-data/c12-arithmetic-annotations.json --output runtime-data/c12-arithmetic-metrics.json
```

shared factory 完成一基本個案 × 兩版 × 三組，共六場。42 次為 fake lifecycle 邏輯呼叫預留，實際付費模型呼叫為 0。預設報表全部 pending_review。另存的算術 labels 驗證 A+ 兩版平均 0.75、B 兩版平均 0.875、B−A+=0.125，只形成一個基本個案配對；這些 labels 明示為算術 fixture，並非對實際摘要作語意判讀或研究效果。再次使用原 run 路徑會 exit 2，且原檔 SHA-256 不變。

wheel 使用 `uv build --wheel --no-build-isolation` 建置成功；安裝到獨立 `runtime-data/wheel-final-site` 後，切換至 repo 外的工作目錄，確認從安裝位置匯入 HTTP、資料包、runner、標註與計分，再用同一 factory 跑完六場。runtime 不依賴 repo 內 contracts 路徑。`git diff --check` 通過，未修改 `web/`，未 push、部署或合併遠端 PR。

## 本地工作包提交

以下是整合分支的工作包主提交；修正各自保留為獨立 fix commit，可用 `git log dev..feat/interview-integration --oneline` 檢視完整歷程。

| 工作包 | SHA |
|---|---|
| C01 共用契約 | `4b532f191770acc011aec64728cfca741d23f77a` |
| C02 六態與多事件 | `9ff1ffe` |
| C03 獨立 SQLite | `a899b1e` |
| C04 三組與生命週期 | `e111637`、`2a4d27d` |
| C05 HTTP | `9326d6e` |
| C09 個案包與模擬 | `64d5d4e` |
| C10 實驗 runner | `6ba301c` |
| C11 獨立評分 | `290c4e2` |
| C12 跨線驗收、啟動及交付 | 本文件所屬 `test(poc)` 提交，最終 SHA 見對話交付 |

後端最後一筆提交曾因子 Agent 的審核未辨識使用者授權而被拒絕；主 Agent 重新核對本次附件第 4／91／446／502 行的直接授權後，同一提交通過審核並整合。沒有另向使用者要求重複確認，亦未繞過審核。

## C12 前端真實 HTTP 補驗收

日期：2026-12-08。此補驗收以 `dev` HEAD `4d62a0b` 為基準，在尚未提交的工作區進行；下列結果不屬於該 SHA。只驗收 `web/` 與本文件，未修改後端、共用契約、研究資料或評分程式。下文的真實 HTTP 指 Chrome 直接操作 FastAPI 與臨時 SQLite；server 使用 `--mode mock`，模型回覆是確定性工程 mock，沒有 live 模型或付費請求。

### 環境與啟動

本機使用 Node.js 24.21.0、npm 11.19.0、Python 3.10 的 C12 TEMP venv、FastAPI 0.162.5、Uvicorn 0.54.0、HTTPX 0.29.0、jsonschema 4.26.0，以及已安裝的 Google Chrome。可由 repo 根目錄重建 server 環境：

```powershell
$venv = Join-Path $env:TEMP 'clinical-warrant-c12-venv'
python -m venv $venv
$python = Join-Path $venv 'Scripts\python.exe'
& $python -m pip install --upgrade pip setuptools wheel
& $python -m pip install '.[interview]'
```

Vite 開發伺服器不由 Playwright 管理。真 HTTP 驗收在第一個終端機以同源 proxy 連到隔離 API port 8001；Real spec 自行啟動／停止自己建立的 API 程序並建立唯一 TEMP SQLite：

```powershell
cd web
$env:VITE_API_MODE = 'real'
$env:VITE_API_PROXY_TARGET = 'http://127.0.0.1:8001'
npm.cmd run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

第二個終端機執行：

```powershell
cd web
$env:C12_PYTHON = Join-Path $env:TEMP 'clinical-warrant-c12-venv\Scripts\python.exe'
npm.cmd run test:e2e:real
```

Playwright 的 real 設定不啟動 Vite 子程序；前端 client 預設使用相對 `/api/v1`，Vite 以 `VITE_API_PROXY_TARGET` 轉送 `/api`。一般開發的 proxy 預設為 `http://127.0.0.1:8000`。若用瀏覽器直接呼叫另一 origin，這份 server 的跨源 409 錯誤回應未能讓 Chrome 讀取：同一 stale-review 請求由 Playwright API request 取得 HTTP 409 與 `revision_conflict`，瀏覽器跨源 fetch 則為 `net::ERR_FAILED`。本次使用同源 proxy 驗收；部署時需配置同源反向代理，或由後端修正錯誤回應的 CORS header。

### 測試結果

Playwright 使用已安裝 Chrome；既有 C07/C08 mock UI 13 項與 API adapter 5 項合計 **18 passed，exit 0**：

```powershell
npm.cmd run test:e2e -- --workers=1
```

新增 real HTTP 瀏覽器流程 **4 passed，exit 0**：

```powershell
npm.cmd run test:e2e:real
```

四項流程依序涵蓋：建立、送訊息、以真實 server 程序停啟測完成訊息存於同一 SQLite 後刷新、finish/handoff、summary 原始來源 quote 精確定位、人工版本另存／切換、JSON 匯出與刷新回讀；SQLite 注入 `summary_status=failed` 後以真 HTTP 保存無摘要人工註記並驗證 `based_on_summary: null`；真實 review HTTP 已提交但首個瀏覽器回應被丟棄後，以相同 request body／ID 重試且只保留一版；以 request fixture 取得實際 409 並驗證瀏覽器 stale 草稿保留及明確重新載入。沒有 page.route 假後端或假成功 response；lost-response 項目以 `route.fetch()` 呼叫真 server 後只中止第一次回應。

no-summary 項目是對隔離 TEMP SQLite 直接注入失敗狀態，不是模型失敗測試。程序重啟案例驗證已完成對話的持久性，沒有宣稱本輪瀏覽器測到 in-flight 中斷、process crash 或模型錯誤。舊 mock UI 的 failed/interrupted 情境只驗本地 mock transport，不等同真 HTTP 失敗。正式臨床來源、研究個案、live 模型品質與臨床效益均未驗證。

本輪另外完成：`npm.cmd run typecheck` exit 0、`npm.cmd run build` exit 0。真 HTTP handoff 的桌機／手機截圖為 [桌機圖](../../web/docs/screenshots/c12-handoff-desktop.png) 與 [手機圖](../../web/docs/screenshots/c12-handoff-mobile.png)；手機視窗以 Playwright 驗證沒有水平溢出，人工註記全文可讀。舊 C07/C08 截圖測試輸出改存 ignored `web/test-results/`，保留原交付圖片。Playwright artifacts 位於 ignored `web/test-results/`。

此次驗收沒有執行 repo 全套 pytest，也沒有重跑或改寫本文件前段記錄的歷史全 repo 失敗。工作完成時 HEAD 仍為 `4d62a0b`；未 stage、commit 或 push。
