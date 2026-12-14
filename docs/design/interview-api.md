# 訪談契約 v1

前後端共用 [JSON Schema](../../contracts/interview/v1/schema.json)、[模擬資料](../../contracts/interview/v1/examples.json)與 [HTTP 範例](../../contracts/interview/v1/http-examples.json)。[Python 訪談契約](../../src/clinical_warrant/shared/domain/interview_contracts.py)不依賴 HTTP 或模型 SDK。前端串接方式見 [API 交接指南](../guides/frontend-api-handoff.md)。

## 識別與來源

每次建立新的 session_id；anonymous_id 只作標籤。每則訊息有唯一 turn_id，sequence 表示訊息順序，round_index 表示問答輪。不得以 anonymous_id 載入前次訪談。SourceRef 的 kind 為 dialogue、initial_metadata 或 reference；source_id 分別是 turn_id、metadata 欄位或公開來源 ID，quote 保留原句，reference 必須記錄 version。來源可定位不等於已驗證語意支持。

六態：known、not_obtained、unknown、declined、not_applicable、unresolved。缺值或抽取失敗屬尚未取得；不知道、拒答、不適用均需來源。event_id 只供後端事件隔離，模型問句及模擬器用已公開 turn_id、quote 或 ordinal 表示 event_ref，不使用隱藏事件 ID。

## 寫入與生命週期

所有寫入攜帶 client_request_id。建立 session 的 expected_revision=0；其餘使用最近讀到的 revision。revision 單調增加；同 ID 相同內容重送回原操作結果，即使其 revision 已過期；同 ID 不同內容為 request_conflict。過期 revision 為 revision_conflict。失敗或 interrupted 操作以相同 ID、相同原 payload 並設 retry=true 明確重試；retry 不參與 payload 身分。不得新增第二則 user 訊息。

同 session 一次處理一則訊息。模型呼叫前先保存個案原文；模型期間不持有 SQLite 寫入鎖。成功後原子保存 assistant 回覆與新狀態；失敗只保留原文與 attempt。啟動時將無執行者的 processing 標為 interrupted，不自動重送模型。首版限單一 API worker。

處理中 finish 先保存 stop_requested 並回 202；在執行呼叫完成後停止追加補問，串行 finalize。共同正常結束、個案停止、回合上限與終止性失敗只觸發一次邏輯 finalize。摘要不計問答輪，仍計模型呼叫／重試成本；沒有預算或失敗時保留 summary_status 與原因、原始對話。人工 ReviewRevision 只追加，綁定 session_revision；無 AI 摘要可 based_on_summary=null。

## 分工

整合者：contracts、shared/domain/interview_contracts.py、根依賴、總文件及整合驗收。
後端線：modules/interview、interfaces/http、bootstrap/interview.py、tests/interview。
實驗線：modules/interview_evaluation、三支實驗 scripts、tests/interview_evaluation、tests/fixtures/interview_engineering。
前端線：web（本輪不修改）。契約變更須由整合者統一提交並通知兩線。

A／A+ 僅共用格式與生命週期，不使用 B 的抽取／語意控制。VisibleContext 白名單只有初始資料、自身對話、共同任務、共同公開來源與時間基準。隱藏資料、標註與 reveal ledger 不進模型。實驗標註以完整可見文字與原始摘要為準；模型自報欄位僅候選。
