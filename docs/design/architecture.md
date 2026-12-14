# 系統架構

本系統是以 Clinical Warrant 為原則的 HIV 篩檢前訪談及衛教交接研究原型。訪談內容依據受訪者提供的資訊及版本化公開來源整理；可追溯的來源、狀態與限制隨結果保存，最後由工作人員檢視。系統不自行宣稱診斷，也不以程式通過測試代表臨床驗證。

## 業務模組

`src/clinical_warrant/modules/` 僅保留三個業務模組：

| 模組 | 責任 |
| --- | --- |
| `interview` | 訪談狀態、生命週期、事實與來源檢核、失敗續接、模型代理及 SQLite 儲存。 |
| `interview_evaluation` | 版本鎖定資料包、模擬執行、評閱資料、計分與研究報告。 |
| `knowledge_base` | 匯入公開來源、品質檢查、清理、切分、去重、run 驗證及 Knowledge Bundle 匯出。 |

每個模組內的 domain 描述規則及資料契約，application 編排流程，infrastructure 處理外部 I/O。模組間不讀取彼此的內部實作；組裝工作由 bootstrap 負責。共用的訪談契約位於 `shared/domain/interview_contracts.py`，共用 OpenAI Responses Adapter 位於 `infrastructure/openai_adapter.py`。

```mermaid
flowchart LR
    Web[React 前端] -->|Interview v1 HTTP| HTTP[interfaces.http]
    HTTP --> Interview[interview]
    Interview --> SQLite[(SQLite session store)]
    Interview --> Adapter[OpenAI Responses Adapter]
    Interview -.明確提供同一份版本化來源.-> Bundle[Knowledge Bundle]
    KB[knowledge_base] -->|檢查及匯出| Bundle
    Sources[CDC QA 或其他來源] --> KB
    CLI[clinical-warrant kb CLI] --> KB
    Eval[interview_evaluation] -->|同一 lifecycle 執行 A / A+ / B| Interview
    Eval -->|run 與盲評資料| Archive[evaluation-results]
```

## 訪談前後端

後端 HTTP 入口為 `python -m clinical_warrant.interfaces.http`。開發時預設使用 mock agent；資料寫入本機 SQLite。FastAPI adapter 提供建立 session、送出訊息、完成或停止訪談及工作人員 review 等端點。協定定義於 `contracts/interview/v1/`，細節見[訪談 API 契約](interview-api.md)。

`web/` 是 React、TypeScript 與 Vite 前端，透過同一個 `InterviewApi` facade 支援瀏覽器 mock 與 HTTP transport。瀏覽器 localStorage mock 是 UI 開發工具；後端 `--mode mock` 則是本機 HTTP 服務，兩者的資料儲存與測試範圍不同。前端不持有模型憑證；live 設定僅由後端研究環境提供。

Live 模式需要研究端明確提供模型名稱、回合及呼叫上限、輸出 token 上限、時區時間基準與嘗試次數。模型互動會記錄執行版本、token 用量及失敗狀態。失敗時不把未驗證的模型輸出當成已確認事實；重啟或續接會依 session 綁定設定及 checkpoint 驗證。

## A／A+／B 策略

三組由同一個 `InterviewService` 與 lifecycle 執行。每個條件使用相同的訪談契約、個案版本、任務政策、Knowledge Bundle 和生成上限；差異由組別提示及 B 的額外控制流程表達。

- **A** 使用基本訪談提示與共同公開來源。
- **A+** 使用共同來源，並在回覆前明確檢視回答範圍與來源依據。
- **B** 在共通訪談流程外增加結構化事實擷取、來源／事件引用驗證與已驗證狀態續接。續接資料只供 B 使用；A、A+ 不取得這些控制資料。

已知、未知、拒答、不適用等事實狀態分開保存。事實、摘要主張與來源引用需符合契約和驗證器；提示詞要求或 JSON schema 本身不保證輸出正確。各條件的提示版本、資料包雜湊、執行來源指紋與結果會一併留存，以支援重現及盲評。

## Knowledge Base 與衛教來源

Knowledge Base CLI 由 `clinical-warrant kb build`、`kb merge`、`kb validate` 提供。輸入 adapter 讀取 CDC QA 或符合契約的 generic JSONL；流程保留權利與用途聲明，清理及切分內容，產生品質問題、拒收紀錄、manifest 及 SHA-256。輸出目錄採新建方式，已存在的 run 不會被覆寫。資料 schema 見[Knowledge Base 契約](rag-kb-schema.md)，指令見[操作指南](../guides/rag-kb-usage.md)。

經檢查的 Knowledge Bundle 是明確的訪談輸入，包含版本化來源及規則；每個實驗資料包鎖定其版本及雜湊。來源權利未知時須維持未知狀態，不得以生成了文件或 chunks 推論已取得授權。來源內容品質檢查也不能替代醫療專業審查。

已追蹤的 CDC QA 快照位於 `data/archive/datasets/tw_cdc_hiv_qa/snapshot-20261209/`，包含 `qa.jsonl`、`manifest.json` 及 `raw/` HTML。建置 CDC run 前仍須檢查快照的來源與原始頁面雜湊，並依實際用途判定權利欄位；指南見[資料蒐集](../guides/data-collection.md)。

## 實驗與評閱

`scripts/run_interview_experiment.py` 是目前通用實驗 CLI，驗證指定資料包並執行條件；預設及 `--dry-run` 使用 mock，只有明確指定 live 設定才會建立模型呼叫。`tools/run_interview_reliability_batch.py` 按歷史來源雜湊鎖定，僅用於相符版本的既有批次，不是重跑原始 live 批次或新實驗的通用入口。

目前固定腳本封存位於 [`evaluation-results/fixed-script-48/`](../../evaluation-results/fixed-script-48/README.md)，合併 24 場 v3 baseline 與 24 場 v4 新增案例條件；v3 baseline 是現行比較研究來源，與已淘汰的舊 v2 pilot plan 不同。原始 48 場資料與補充診斷、替換後 selected 48/all-consumed 統計分開保存於 [`supplement/`](../../evaluation-results/fixed-script-48/supplement/README.md)，不覆寫原統計。原始實驗 run 由封存保存；當前離線再現整合作業使用 `tools/integrate_interview_reliability_48.py`，封存完整性由 `tools/verify_interview_archive_48.py` 檢查，兩者均不發出模型呼叫。48 場設計與嚴格驗證命令見[固定腳本研究指南](../guides/interview-fixed-script-48.md)。

盲評流程由 `scripts/export_interview_review.py` 匯出評閱材料，再由研究端保存 mapping 與 annotation，最後使用 `scripts/score_interview_experiment.py` 產生報告。受評材料不應帶入組別或內部欄位。人工評分留白表示尚待評閱；合成資料或 fake agent 的 dry-run 只證明工程流程可執行，不能當作模型表現或研究成效。
