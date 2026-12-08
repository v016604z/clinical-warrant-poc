# HIV 訪談工作台前端

React、TypeScript 與 Vite 前端。C01 共用契約尚未落地，`src/api/contracts.ts` 是前端暫定的 wire 對應；mock 僅供介面流程演示，不代表正式 API、研究資料或醫療規則。`realApi` 只按預期路徑發出 HTTP 請求，目前沒有可連線的 interview server。

## 需求

- Node.js 20.19 或更新版本
- npm
- C07 瀏覽器驗收使用已安裝的 Google Chrome；Playwright 不下載瀏覽器

## 安裝、啟動與驗收

```sh
cd web
npm install
npm run dev
```

Vite 預設於 `http://localhost:5173` 啟動。可直接執行的檢查：

```sh
npm run typecheck
npm run build
npm run preview
```

## 瀏覽器端對端驗收

在第一個終端機啟動測試伺服器：

```sh
npm run dev -- --host 127.0.0.1 --port 4173 --strictPort
```

再於第二個終端機執行：

```sh
npm run test:e2e
```

Playwright 使用本機 `C:\Program Files\Google\Chrome\Application\chrome.exe`，不會下載瀏覽器。測試涵蓋 C07 訪談操作及 C08 審閱流程；桌機與手機截圖會輸出到 `docs/screenshots/`。

## 路由

- `/case`：個案入口與自己的訪談列表。
- `/case/new`：以匿名識別碼與選填本人性別建立訪談。
- `/interview/:sessionId`：訊息歷程、送出、失敗／中斷重試與結束訪談。
- `/staff`：個管師訪談列表。
- `/staff/sessions/:sessionId`：交接審閱入口。

## API 模式與 mock 情境

預設離線使用 mock transport；瀏覽器 localStorage key 為 `clinical-warrant.mock.v1`。頂端資料來源可切換 mock／API；開發時也可用網址參數 `?mode=mock` 或 `?mode=real` 覆寫環境設定。清除上述 localStorage key 會重設 mock 資料。

個案列表／個管師列表可選 mock 情境：`normal` 一般資料、`empty` 空清單、`failed` 服務失敗、`interrupted` 訊息中斷、`summary_failed` 摘要失敗、`conflict` revision 衝突。操作流程中的背景處理會保存「已送達／處理中」，可在完成前結束訪談；刷新會從 mock store 恢復對話，遺留的 processing 操作會標為 interrupted 並可用同 request ID 重試。

real 模式採用以下設定：

```dotenv
VITE_API_MODE=real
VITE_API_BASE_URL=http://localhost:8000
```

`VITE_API_BASE_URL` 是服務 origin，不要自行附加 `/api/v1`；client 會加上此 prefix。`VITE_API_MODE` 未設定或不等於 `real` 時預設 mock。沒有任何模型憑證需要放進前端環境變數。

## 暫定 API 對齊清單

API client 預期 `GET/POST /api/v1/sessions`、`GET /sessions/{id}`、`POST /sessions/{id}/messages|finish|reviews`、`GET /sessions/{id}/handoff|export`。後端尚未實作／連線驗證；以下 wire 欄位仍須依 C01/C05 確認：

- `SessionRecord`：`session_id`、`anonymous_id`、`status`、`revision`、`updated_at`、初始 metadata 的 value/version、`finish_reason`、摘要與待辦狀態、最新 operation。
- 訊息：每則唯一 `turn_id`、`session_id`、`round_index`、角色、原文、時間、`delivery_status` 與 `operation_status`。
- 寫入 request：`client_request_id`、`expected_revision`、業務 payload。mock 對相同 ID 與相同業務 payload 去重回放（revision 不納入 fingerprint）；相同 ID 的不同 payload 衝突。正式後端對 revision 是否納入重試 payload、processing 回應與 attempt 儲存方式需明確約定。
- operation：`processing|succeeded|failed|interrupted`、attempt、retryable、`stop_requested`，以及處理中 finish 的受理回應；刷新後遺留的處理狀態需可恢復。
- `SummarySnapshot`：版本、session revision、finish reason、events、claims；claim 含明確 kind/event_id/status/source_refs。來源定位需以同一 `turn_id` 的原文精確 substring 為準，找不到來源應明示；有兩側 event_id 時不一致不得配對，未提供事件指涉需註明。
- `ReviewInput/Revision`：`based_on_summary`、`session_revision`、人工修訂內容、follow-up items、note；修改需另存 revision，不覆蓋 AI 原稿。無 AI summary 時使用 `based_on_summary: null` 並綁當時 session revision。
- 匯出走 `/sessions/{id}/export`，需清楚區分 AI 摘要與人工修訂；mock JSON 不代表正式匯出格式。
- education source 需含標題、版本、passage 與可用 HTTP(S) URL；initial metadata source 需保留欄位原值及版本。

六種 `FactStatus` 嚴格區分；`null` 只表示沒有提供值，不推論為 `unknown`。`ClaimKind` 含 `limitation`，顯示衛教範圍與限制；不能把 `other` 推論為限制。
