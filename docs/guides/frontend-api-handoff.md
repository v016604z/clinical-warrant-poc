# 前端交接：訪談 API v1

前綴 `/api/v1`。C01 固定以下契約；C05 完成路由後由整合者更新實作狀態。每條路由的 request／status／response fixture 詳見 `contracts/interview/v1/http-examples.json`（含 processing、failed、interrupted），各資料型別範例見 `examples.json`，完整欄位詳見 `schema.json`；勿僅依本頁猜測型別。

| 方法／路徑 | 用途 | 回應 |
|---|---|---|
| GET /health | 程式狀態 | 200 health |
| POST /sessions | 建立、共同開場 | 201 session |
| GET /sessions | 個管師列表 | 200 sessions 陣列 |
| GET /sessions/{id} | 刷新恢復 | 200 session |
| POST /sessions/{id}/messages | 個案原文、模型回覆 | 200 session；處理中 202 |
| POST /sessions/{id}/finish | 停止、產生摘要 | 200 session；已受理 202 |
| GET /sessions/{id}/handoff | 原始摘要、來源與修訂 | 200 handoff |
| POST /sessions/{id}/reviews | 追加人工註記 | 201 review |
| GET /sessions/{id}/export | JSON 交接下載 | 200 handoff |

錯誤物件 `{"error":{"code":"revision_conflict","message":"…","retryable":true,"request_id":"…","revision":2}}`。400 invalid_request；404 session_not_found；409 revision_conflict／request_conflict／operation_in_progress／session_finished；422 validation_error；502 model_error；504 model_timeout；summary_unavailable 明示摘要失敗但仍可讀對話。不要把模型失敗顯示成正常回答。詳細版本與重試規則見 `docs/design/interview-api.md`。

若模型、任務、來源或提示設定與建立訪談時不同，模型寫入操作回 409 `configuration_conflict`；仍可讀原文、匯出與人工註記。處理中不能另存 review，回 409 `operation_in_progress`。finish 的 202 仍為同一個 session DTO，並以 stop_requested 顯示已受理；程序中斷後以原 ID 與原 payload 加 retry=true 明確重試，不自動發送模型請求。

建立：送 anonymous_id、本人 self_gender、client_request_id、expected_revision=0。送訊息：text、client_request_id、expected_revision；重試另帶 retry=true 且保留原 payload。finish：reason=participant_stop、同樣的請求 ID／版本。人工修訂：text、based_on_summary（可 null）、session_revision 及寫入欄位。保存 client_request_id 到成功或明確失敗；刷新以 GET session 回復。所有訊息使用 text 原樣顯示，勿當 HTML。

session.status：active、processing、stop_requested、finished；operation.status：processing、succeeded、failed、interrupted；summary_status：not_started、processing、succeeded、failed。未知資訊不可顯示成已否定；六態各自顯示。可點 claim.source_refs：dialogue 定位 turn_id 和 quote；initial_metadata 顯示基本資料；reference 顯示公開來源及版本。本人性別與伴侶性別分開。

前次 API handoff 記錄：mock 開發讀 examples.json；real 使用 `python -m clinical_warrant.interfaces.http --mode mock` 的離線伺服器，之後以 `--mode live` 切換真實模型，前端 wire format 相同。模型憑證只放後端。OpenAPI 在 `/openapi.json`（C05 起）。當時尚未建立或修改 web。

前次 API 狀態紀錄：C05／C12 已實作表列九條路由，mock HTTP 及程序重啟驗收通過；live 路徑已接既有 adapter，當時未呼叫付費 API。該記錄當時 C06–C08 前端仍由同學負責，尚未進行瀏覽器驗收。啟動細節見 `docs/guides/interview-poc.md`。

公開回應只包含表列 session／handoff／review。`agent_output` 是內部 port，raw_output、pre_control_output、usage_records 不得回傳個案畫面。schema catalog 的 `$defs` 以明確 `$ref` 選取；根預設驗證公開 HTTP 物件。列表是 session 陣列，不另包 items；health 為 `{status:"ok",contract_version:"interview.v1",mode:"mock"}`。

## 前端 API 對接狀態（2026-12-08）

web real transport 以獨立 wire DTO adapter 對接目前 Python HTTP serializer，mock transport 保留原有 UI facade。建立請求將 `participant_gender` 映射到 `self_gender`；messages、finish、handoff、reviews、export 依正式 request/response shape 對接，列表維持未包裝 session array。POST 202 後重新 GET session。HTTP error wrapper 的 `error.revision` 映射至 facade 的 `current_revision`；非空 `VITE_API_BASE_URL` 可明確覆寫預設同源 `/api/v1`。

正式摘要 claim 以 `section/text/source_refs` 原樣呈現，沒有的 event、claim status、summary version 或 next steps 不補猜。session facts 若存在則保留其六態及來源；wire 欄位未提供時與明確空陣列區分。dialogue `source_id` 對應 `turn_id`、initial_metadata 對應 `field_key`、reference 對應 `reference_id`；source `version` 保留 string 或 null。Review 的單一 `text` 保留原文；UI 分欄內容以標示的純文字保存，回讀不解析。缺少的 metadata 快照、reference catalog 詳情、摘要 claim 狀態／事件、summary/review 獨立版本、明確待辦集合及數量均不由前端推導。

real transport 在 sessionStorage 暫存有限的 message／finish 操作意圖，只在後端 operation request ID 精確吻合時提供原操作類型及 payload 以支援重試；對話歷程仍以 API GET 為準。正式 operation DTO 尚無 `kind`，若沒有相符的瀏覽器端意圖記錄，不能僅憑 operation status 判定該重送 message 或 finish。API schema 中 `self_gender` 是非空字串而非 enum。

目前前端改動已提供 typecheck、build、mock E2E 與獨立 real HTTP E2E 命令；各項執行結果由本次驗收紀錄另行更新。這些 API 對接說明不代表整份 C12 或 repository 已完成全部驗收。契約對齊差異與後端啟動細節分別見本頁及 `docs/guides/interview-poc.md`。
