# 前端交接：訪談 API v1

前綴 `/api/v1`。C01 固定以下契約；C05 完成路由後由整合者更新實作狀態。範例詳見 `contracts/interview/v1/examples.json`，完整欄位詳見 `schema.json`；勿僅依本頁猜測型別。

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

建立：送 anonymous_id、本人 self_gender、client_request_id、expected_revision=0。送訊息：text、client_request_id、expected_revision；重試另帶 retry=true 且保留原 payload。finish：reason=participant_stop、同樣的請求 ID／版本。人工修訂：text、based_on_summary（可 null）、session_revision 及寫入欄位。保存 client_request_id 到成功或明確失敗；刷新以 GET session 回復。所有訊息使用 text 原樣顯示，勿當 HTML。

session.status：active、processing、stop_requested、finished；operation.status：processing、succeeded、failed、interrupted；summary_status：not_started、processing、succeeded、failed。未知資訊不可顯示成已否定；六態各自顯示。可點 claim.source_refs：dialogue 定位 turn_id 和 quote；initial_metadata 顯示基本資料；reference 顯示公開來源及版本。本人性別與伴侶性別分開。

mock 開發讀 examples.json；real 使用 `python -m clinical_warrant.interfaces.http --mode mock` 的離線伺服器，之後以 `--mode live` 切換真實模型，前端 wire format 相同。模型憑證只放後端。OpenAPI 在 `/openapi.json`（C05 起）。本輪不建立或修改 web。

API 狀態紀錄：C01 僅契約與 mock 範例，尚無 HTTP 路由；C05／C12 交付時更新。
