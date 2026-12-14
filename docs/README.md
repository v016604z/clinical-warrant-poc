# 文件索引

新進讀者可先看[專案 README](../README.md)了解研究目的、環境與入口。本頁按使用情境索引文件；API 契約、研究證據及來源審查記錄各自保留在其主文件，不在此重述。

## 架構與契約

- [系統架構](design/architecture.md)：模組責任、資料流、前後端、Knowledge Base 與實驗邊界。
- [訪談 API 契約說明](design/interview-api.md)：Interview v1 端點及請求／回應；契約本身位於 `contracts/interview/v1/`。
- [前端 API 交接](guides/frontend-api-handoff.md)：前端 adapter 行為及目前契約缺口。
- [訪談資料集設計](design/interview-development-dataset.md)：原始來源格式、v2／v4 資料關係與研究隔離。
- [Knowledge Base schema](design/rag-kb-schema.md)：來源、文件、chunks、權利及審查紀錄。

## 本機操作與研究工具

- [訪談 PoC](guides/interview-poc.md)：本機 HTTP mock／live 設定及後端操作。
- [訪談實驗工具](guides/interview-experiments.md)：資料包驗證、離線 smoke、設定、JSONL 盲評匯出與計分。
- [原始案例設計](guides/interview-casebook.md)：案例來源、內容設計與研究用途。
- [固定腳本 48 場](guides/interview-fixed-script-48.md)：8 案、兩種揭露順序、三組策略的研究設計、封存與結果比較。
- [可靠性驗證](guides/interview-reliability-validation.md)：失敗修復、checkpoint、五案例條件及離線驗收。
- [CDC 資料蒐集](guides/data-collection.md)：CDC QA 快照擷取與來源 manifest。
- [Knowledge Base 操作](guides/rag-kb-usage.md)：離線 build、merge、validate 與 Bundle 發布。
- [前端操作及測試](../web/README.md)：Node 環境、mock／HTTP transport、瀏覽器測試。

## 研究資料與來源證據

- [原始固定腳本封存](../evaluation-results/fixed-script-48/README.md)：48 場研究產物、原始統計與封存驗證入口。
- [單場補充封存](../evaluation-results/fixed-script-48/supplement/README.md)：補跑比較與替換分析統計，不取代原始結果。
- [固定腳本補充驗證記錄](validation/interview-fixed-script-supplement.json)：DEV-001/002/004/008 補充批次的鎖定條件與逐場狀態。
- [CDC Knowledge Base 管線報告](reports/cdc-knowledge-pipeline-20261209.md)：snapshot、品質檢查與 KB 產物狀態。
- [CDC FAQ 來源審查](reviews/cdc-faq-dev8-source-review-20261212.md)：用途審查、Bundle 範圍及發布 provenance。
- [CDC FAQ release 證據索引](reviews/cdc-faq-dev8-release-20261212/README.md)：鎖定 release 產物及其 manifest。
- [CDC FAQ 候選 review](reviews/cdc-faq-dev8-review.md)、[人工審查](reviews/cdc-faq-dev8-human-review.md)與[共識記錄](reviews/cdc-faq-dev8-review-consensus.md)：保存不同階段的人工證據。

## 驗證與參考

- [訪談來源契約檢查](validation/interview-source-contract.md)：資料來源與契約驗證方式。
- [OpenAI API Smoke Test](validation/openai-api-smoke-test.md)：明確 opt-in 的 API 測試；一般離線測試不會送出模型請求。
- [專案提案](plans/類神經網路商業應用%20期末專案提案.pdf)及[Clinical Warrant 參考文獻](references/Clinical%20warrant%20in%20medical%20LLM%20evaluation.pdf)：研究背景資料。

版本鎖定的訪談資料包位於 `evaluation/interview/`。研究封存位於 `evaluation-results/fixed-script-48/`，CDC 發布證據位於 `docs/reviews/cdc-faq-dev8-release-20261212/`。
