# 系統架構

Clinical Warrant HIV 訪談原型把受訪者提供的資訊、已審閱的公開來源及來源限制整理成可追溯的訪談記錄，供工作人員檢視。系統不診斷，也不以工程測試代替臨床驗證。

## 元件與責任

| 元件 | 位置 | 責任 |
| --- | --- | --- |
| 訪談 domain/application | `src/clinical_warrant/modules/interview/` | 訪談狀態、生命週期、事實與來源檢核、失敗續接及策略代理。 |
| 訪談儲存／模型 adapter | 同模組的 `infrastructure/`；共用 adapter 在 `src/clinical_warrant/infrastructure/` | SQLite session 儲存，以及由後端設定的模型 I/O。 |
| Knowledge Base | `src/clinical_warrant/modules/knowledge_base/` | 匯入及檢查來源、建立品質記錄、輸出版本化 Knowledge Bundle。 |
| 實驗與評閱 | `src/clinical_warrant/modules/interview_evaluation/` | 驗證鎖定資料包、以共用訪談流程執行條件、匯出盲評及產生配對報告。 |
| HTTP／CLI | `src/clinical_warrant/interfaces/` | Interview v1 HTTP adapter 與 `clinical-warrant kb` 指令。 |
| Web 前端 | `web/` | React／TypeScript／Vite UI，透過 `InterviewApi` 切換瀏覽器 mock 或 HTTP transport。 |

每個業務模組以 domain 表達資料與規則、application 編排流程、infrastructure 處理 I/O；跨模組組裝由 bootstrap 負責。API 欄位與端點以 [`contracts/interview/v1/`](../../contracts/interview/v1/) 及[訪談 API 文件](interview-api.md)為準，本文件不重述契約。

```mermaid
flowchart LR
    Web[React 前端] -->|Interview v1| HTTP[HTTP adapter]
    HTTP --> App[InterviewService / lifecycle]
    App --> Store[(SQLite sessions)]
    App --> Model[後端模型 adapter]
    App --> Bundle[版本鎖定 Knowledge Bundle]
    KB[Knowledge Base CLI] -->|檢查及匯出| Bundle
    Sources[來源快照] --> KB
    Eval[實驗 runner] -->|共用 lifecycle| App
    Eval --> Runs[研究 run 與評閱產物]
```

## HTTP 與前端

後端入口為 `python -m clinical_warrant.interfaces.http`，本機預設 `--mode mock`、`127.0.0.1:8000`，session 寫入根目錄下的 `runtime-data/interview-demo.sqlite3`。`--mode live` 需明確提供研究端設定；模型憑證只由後端取得。HTTP adapter 實作 Interview v1，具體請求與回應見契約文件。

前端預設使用瀏覽器 localStorage mock；設定 `VITE_API_MODE=real` 才透過 Vite proxy 使用 HTTP API。這個 `real` transport 連到的仍可為後端 `--mode mock`，不代表呼叫模型。前端不保存模型憑證。前端安裝、路由、proxy 與測試由 [`web/README.md`](../../web/README.md) 說明；操作 API 的端到端流程見[前端 API 交接](../guides/frontend-api-handoff.md)。

## A／A+／B 執行策略

實驗 runner 依各資料包載入 task policy 與 Knowledge Bundle，並將其作為條件輸入。這是資料包與 run config 的設定，不代表每個 runtime 都有預設 Bundle。三組沿用同一訪談契約及 lifecycle，並以組別提示和控制步驟形成比較：

- **A** 是基本訪談基準，只依可見對話和共同任務作答，不推測未提供資訊。
- **A+** 明確依據資料包中的公開來源及任務政策，回答前檢視個案資訊是否足夠、規則是否適用及回應範圍；不使用 B 的結構化抽取與語意修正。
- **B** 增加完整對話的結構化事實抽取、來源／事件引用檢核及已驗證狀態續接；A、A+ 不取得 B 的續接控制資料。

目前程式 runtime 使用 A/A+ `interview-prompts.v4`、B `interview-prompts.v7`；B 另使用 `evidence-ids.v1`。runner 為每次執行記錄提示版本、提示摘要雜湊、資料與程式來源指紋。封存中的值描述該次執行，不會自動隨目前程式更新。精確研究條件及封存來源見[固定腳本 48 場指南](../guides/interview-fixed-script-48.md)。

已知、未知、拒答、不適用及待釐清等事實狀態分開保存。驗證器檢查事實、摘要主張和來源引用是否符合契約，但 schema 或提示本身不保證內容正確。失敗輸出與續接狀態須按 run 記錄解讀；操作細節見[訪談可靠性驗證](../guides/interview-reliability-validation.md)。

## Knowledge Base 與來源

`clinical-warrant kb build|merge|validate` 是 Knowledge Base CLI。它從 CDC QA 或符合契約的 JSONL 載入來源，依權利、用途、來源版本及品質檢查建立候選與 Knowledge Bundle。輸出以新目錄保存，來源與 Bundle 均有版本及雜湊；權利未知或品質待審的來源不得因已匯出而視為核准。Schema 及指令分別見[Knowledge Base 契約](rag-kb-schema.md)與[操作指南](../guides/rag-kb-usage.md)。

目前 CDC 快照記錄 119 筆 FAQ；逐筆檢視來源用途與重用權利後，4 筆限一般衛教用途，該研究 Bundle 有 4 個來源、0 條醫療規則。此 Bundle 只在鎖定它的資料包與設定中使用，不是所有 runtime 的預設 KB。原 KB 的 `needs_review` 狀態仍保留。Bundle 來源審查與案例—FAQ 人工共識是不同證據，均非臨床審核。詳細來源狀態見[CDC 管線報告](../reports/cdc-knowledge-pipeline-20261209.md)、[用途審查記錄](../reviews/cdc-faq-dev8-source-review-20261212.md)及[人工共識記錄](../reviews/cdc-faq-dev8-review-consensus.md)。

## 實驗、盲評與封存

目前通用實驗入口為 `scripts/run_interview_experiment.py`：它驗證資料包並執行指定條件，預設及 `--dry-run` 使用 mock，只有明確設定 live 才呼叫模型。Knowledge Base CLI、review export 和 score 入口列於[實驗工具指南](../guides/interview-experiments.md)。`tools/run_interview_reliability_batch.py` 受歷史來源雜湊鎖定，僅供相符來源的既有批次驗收，不是新的 live 實驗入口。

目前固定腳本設計是 8 案 × 集中／分散兩種揭露順序 × A/A+/B 三組。48 場封存由 24 場 v3 baseline 與 24 場 v4 新增四案條件組成。原始 48 場統計與 DEV-002 單場補跑後的補充對照分開保存；補充資料提供替換後分析，不覆寫原始結果。封存及統計見[原始封存](../../evaluation-results/fixed-script-48/README.md)和[補充封存](../../evaluation-results/fixed-script-48/supplement/README.md)。離線整合入口為 `tools/integrate_interview_reliability_48.py`，封存唯讀檢查入口為 `tools/verify_interview_archive_48.py`；均不會執行模型呼叫。

盲評材料由 `scripts/export_interview_review.py` 匯出，研究端分開保管解盲 mapping 與人工 annotations，再由 `scripts/score_interview_experiment.py` 計分。人工尚未評定的欄位維持 pending；工程 fixture、合成情境及 dry-run 只驗證軟體流程，不提供模型表現或研究效能證據。
