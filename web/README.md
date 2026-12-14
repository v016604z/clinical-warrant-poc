# HIV 訪談工作台前端

React、TypeScript 與 Vite 前端。介面 mock 與正式 Interview v1 HTTP API 使用相同 `InterviewApi` facade；mock 是瀏覽器 localStorage 流程示例，正式後端的 `--mode mock` 則是真實 HTTP 服務，並以 SQLite 保存 session，兩者用途不同。本工作區不含正式個案、臨床來源或研究答案。

## 環境與安裝

- Node.js 20.19 或更新版本與 npm。
- 瀏覽器驗收需使用已安裝的 Google Chrome；Playwright 不下載瀏覽器。
- 後端環境與資料庫啟動方式見 [訪談 PoC 開發與交付](../docs/guides/interview-poc.md)。

```sh
cd web
npm install
npm run dev
```

Vite 預設網址為 `http://localhost:5173`；目前 `dev` script 的 `--host 0.0.0.0` 會監聽所有網路介面。若只需本機瀏覽器，可執行 `npm.cmd exec -- vite --host 127.0.0.1`，直接將 Vite 綁定 loopback。開發伺服器會將同源 `/api` 請求代理到 `http://127.0.0.1:8000`。若後端在其他位置，啟動前設定 `VITE_API_PROXY_TARGET`，例如 `http://127.0.0.1:8001`。

## API 模式

預設使用前端 mock。可用 `VITE_API_MODE=real` 選擇 HTTP API；網址參數 `?mode=mock` 或 `?mode=real` 可覆寫此設定。未設定或不是 `real` 時使用前端 mock。前端 mock 情境及重設方式見 `src/api/mock.ts` 的 `mockApi.setMode()` 與 `mockApi.reset()`；瀏覽器狀態 key 為 `clinical-warrant.mock.v1`。

real transport 預設使用同源 `/api/v1`，由 Vite proxy 轉送，可避免開發環境跨來源 CORS。只有要直接連線其他 API origin 時才設定 `VITE_API_BASE_URL`：它是服務 origin，不要附加 `/api/v1`。後端目前只允許 `http://localhost:5173` 與 `http://127.0.0.1:5173` 的 CORS 來源；其他瀏覽器來源可能無法讀取 API 回應。模型憑證不得放在前端環境變數。

後端環境依[專案 README](../README.md)在 repo 根目錄建立共用 `.venv` 並安裝依賴；預設 SQLite 位置為 `runtime-data/interview-demo.sqlite3`。在 repo 根目錄啟動真實 HTTP mock server：

```powershell
.\.venv\Scripts\python.exe -m clinical_warrant.interfaces.http --mode mock
```

可用 `--db`、`--host`、`--port` 指定資料庫與監聽位置。live mode 需後端明確提供 config，並只在研究端設定模型憑證；細節見上述後端指南。

## 驗證命令

```sh
npm run typecheck
npm run build
npm run test:e2e
npm run test:e2e:real
```

- `test:e2e` 使用前端 mock transport，包含訪談與交接 UI 瀏覽器流程，以及 API adapter fixture spec；預設設定排除 real HTTP spec。
- `test:e2e:real` 使用 `playwright.real.config.ts`，會啟動隔離的後端 HTTP mock 與臨時 SQLite 資料庫，再經 Vite 同源 proxy 驗收。預設 Python 執行檔為 `%TEMP%\clinical-warrant-c12-venv\Scripts\python.exe`；可用 `C12_PYTHON` 指定。測試 API 預設 port 8001；先以 proxy target 啟動 Vite，再另開終端執行 real spec：

  ```powershell
  $env:VITE_API_PROXY_TARGET = 'http://127.0.0.1:8001'
  npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
  ```

  ```powershell
  npm run test:e2e:real
  ```

  `C12_API_BASE_URL`、`PW_BASE_URL` 可覆寫測試設定。
- Typecheck、build 與瀏覽器驗收是不同檢查；請分別記錄實際執行結果，不以單一測試通過宣稱整份 repo 驗收完成。

## 前端路由

- `/case`：個案入口與訪談列表。
- `/case/new`：以匿名識別碼與本人性別建立訪談。
- `/interview/:sessionId`：對話、重送、刷新恢復與結束。
- `/staff`：個管師訪談列表。
- `/staff/sessions/:sessionId`：摘要來源檢視與人工審閱。

## 已知契約缺口

前端 adapter 保留正式摘要 `section/text` 及 source_ref 原文；摘要 claim 沒有 status、event 或 next_steps 時，不由文字推導。session facts 的六態獨立保留，wire 未提供 facts 時與明確空陣列區分。Review API 只有單一 `text`，前端以標示的純文字保存並原文顯示，不能回拆成欄位。更多待後端對齊項目列於 [API 交接](../docs/guides/frontend-api-handoff.md)：operation kind、來源 catalog 與 metadata 快照、reference 顯示資訊、summary/review 獨立版本及明確待辦資訊。`self_gender` 目前是非空字串，契約未定義 enum。
