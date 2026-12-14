# 文件索引

文件依用途整理；首頁的安裝、mock 啟動與離線測試步驟見[專案 README](../README.md)。

## 設計與契約

- [系統架構](design/architecture.md)：三個業務模組、HTTP／CLI 邊界、A／A+／B 執行差異與資料流。
- [訪談 API 契約](design/interview-api.md)：HTTP 請求、回應與版本化 JSON 契約。
- [訪談開發資料集](design/interview-development-dataset.md)：開發資料包的欄位與建置規格。
- [Knowledge Base 資料契約](design/rag-kb-schema.md)：來源、文件、區塊、權利與 review 記錄。

## 操作指南

- [前端 API 交接](guides/frontend-api-handoff.md)：前端串接與操作流程。
- [訪談 PoC](guides/interview-poc.md)：啟動本機 HTTP mock／live 後端與實驗入口。
- [訪談實驗工具](guides/interview-experiments.md)：資料包驗證、dry-run、盲評匯出及報告。
- [訪談開發資料](guides/interview-development.md)：開發資料包、固定腳本與 Knowledge Bundle。
- [固定腳本 48 場](guides/interview-fixed-script-48.md)：封存的 A／A+／B 比較設計與結果位置。
- [可靠性驗證](guides/interview-reliability-validation.md)：重試、狀態續接與離線驗收方法。
- [CDC 資料蒐集](guides/data-collection.md)：建立本機 CDC QA 快照及 manifest。
- [Knowledge Base 操作](guides/rag-kb-usage.md)：離線 build、merge、validate 與 Bundle 輸出。
- [OpenAI API Smoke Test](validation/openai-api-smoke-test.md)：明確 opt-in 的 API 測試說明。

## 驗收與研究紀錄

- [訪談 PoC 驗收](validation/interview-poc-acceptance.md)
- [訪談開發驗收](validation/interview-development-acceptance.md)
- [訪談來源契約檢查](validation/interview-source-contract.md)
- [訪談可靠性驗收](validation/interview-reliability-acceptance.md)
- [生成設定紀錄](validation/interview-generation-settings.md)
- [CDC Knowledge Base 報告](reports/cdc-knowledge-pipeline-20261209.md)

已封存的資料包、計畫、執行紀錄及人工評閱結果保存在 `evaluation/interview/` 與 `evaluation-results/`。這些歷史證據應依各自的版本鎖解讀，不應以新程式碼回寫或取代。
