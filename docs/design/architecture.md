# 軟體架構

本專案採用單一部署單位的 Modular Monolith：依業務能力劃分模組，並在需要時於模組內區分 domain、application 與 infrastructure。政策與用例不依賴 CLI、HTTP 或模型 SDK。離線 core 仍維持標準庫；訪談 PoC 以可選 `interview` extra 增加 FastAPI／Uvicorn 薄介面，儲存使用獨立 SQLite。

## 套件結構

```text
clinical_warrant/
├── modules/
│   ├── classification/       # 分類公開 API；application、domain、infrastructure
│   ├── decision/             # warrant 決策公開 API；domain/application
│   └── evaluation/           # 評估公開 API；application、infrastructure
├── shared/domain/            # 共用資料契約與 catalog 型別/純驗證
├── infrastructure/           # JSON catalog loader、runtime metadata adapter
├── interfaces/cli.py         # argparse CLI adapter
├── bootstrap/composition.py  # 依賴與 adapters 的組裝位置
├── data/                     # prototypes、rules 與 mock cases
├── __init__.py               # 套件版本
└── __main__.py               # python -m clinical_warrant 入口
```

模組公開 API 從各模組的 `__init__.py` 匯出：分類位於 `clinical_warrant.modules.classification`，決策位於 `clinical_warrant.modules.decision`，評估位於 `clinical_warrant.modules.evaluation`。使用 `clinical_warrant.bootstrap.composition.build_warrant_engine()` 組裝 encoder、catalog、cache 與決策引擎；CLI script 與 `python -m clinical_warrant` 是命令列入口。消費者應依賴模組公開 API 或組裝入口，不直接依賴模組內部 infrastructure。

## 依賴方向

```mermaid
flowchart LR
    cli[interfaces.cli] --> boot[bootstrap.composition]
    boot --> app[modules application]
    app --> domain[modules/shared domain]
    boot --> adapters[modules infrastructure + infrastructure.catalog]
    adapters --> domain
```

- Domain 保存政策、資料契約與純驗證，不依賴 CLI、模型、快取或檔案系統。
- 決策模組的 `domain/policy.py` 保存純決策政策；`application/warrant.py` 協調分類結果與規則資料並呼叫該政策。
- Application 協調分類、決策與評估用例；對外部 I/O 使用 ports/protocols，不直接載入模型或讀寫報告。
- Infrastructure 實作實際 I/O：分類模組負責模型 encoder 與 prototype cache，評估模組負責報告輸出，共用 `infrastructure/catalog.py` 透過 `importlib.resources` 載入 JSON。
- `bootstrap/composition.py` 是組裝點；`interfaces/cli.py` 解析命令並呼叫組裝後的應用程式。其他模組不應反向依賴 CLI 或 bootstrap。

各模組只建立實際需要的層，不為了目錄對稱新增空 package。跨模組互動透過公開 API 與共享 domain types；不要直接使用其他模組的 infrastructure 實作。

## 訪談 PoC 邊界

`modules/interview` 保存六態、多事件、更正與資料化三態規則，組裝點是 `bootstrap/interview.py`。API 與實驗 CLI 由此取得相同的策略與 `Lifecycle`，每個 session 使用獨立計數與對話。共同生命週期只處理輪次、attempt 預算與 finalize；B 的抽取、狀態及輸出控制不進入 A／A+。

`shared/domain/interview_contracts.py` 定義 port 與資料格式，對外 JSON Schema 位於 `contracts/interview/v1`。`interfaces/http` 負責路由、驗證與序列化；公開 session DTO 不含模型草稿、用量或實驗標籤。原始訊息、AI 摘要與人工修訂分開保存；新庫預設 `runtime-data/interview-demo.sqlite3`，不對舊 Context Intake 資料庫遷移。

`modules/interview_evaluation` 讀版本化個案包，以有限腳本提供實際可見回覆；hidden profile、reference labels 與 reveal ledger 只供模擬與獨立評分。runner 保存全部排程、模型原始輸出及失敗。評分不依賴 B 的 policy 或完成旗標，人工標註另存；UI 人工修訂不作為 AI 原始成效。啟動與驗收見[訪談指南](../guides/interview-poc.md)。

## Python imports 與外部介面

- 保留 `clinical-warrant` script、`python -m clinical_warrant`、`decide`/`evaluate` 命令，以及既有 JSON 欄位、決策值、reason codes、退出碼與輸出語意。
- 移除根 package 的六個舊模組 `clinical_warrant.catalog`、`classifier`、`cli`、`contracts`、`evaluation`、`warrant`。使用這些 Python imports 的程式需遷移至 `clinical_warrant.modules.classification`、`modules.decision`、`modules.evaluation`、`shared.domain`、`infrastructure.catalog` 或 `interfaces.cli`；建立正式應用時可從 `bootstrap.composition` 組裝。
- 套件仍採 `src` layout，`clinical_warrant.data` 的 JSON 需隨 wheel/sdist 打包；catalog loader 不依賴目前工作目錄。
- 這次調整只改程式內部邊界，不改 model ID/revision、prototype cache identity 或輸出格式。

## Context Intake 邊界（Commit 5 加入 SQLite persistence）

Context Intake 的 14 類 `category_id`、Category Registry、Sentence Transformer 分類路徑及多輪 service 已實作。`build_context_intake_service(...)` 組裝分類器、注入 extractor 與 Registry；`repository` 是可選參數，預設不改既有呼叫或 CLI。需要 persistence 的呼叫端負責建立 SQLite connection、呼叫 `initialize_database(connection)`，再將 `SQLiteContextIntakeRepository(connection)` 注入 service。cache miss 會載入持久 SessionState；每個成功 turn 先保存完整 snapshot，成功後才更新記憶體 cache。service 的 `delete_case(participant_id, case_id)` 成功刪除後會清掉該 Participant 的所有快取 Session，避免舊 snapshot 將 Case 復活。直接呼叫 repository 刪除不會通知 service instance，需重建 service。

自訂 Registry 必須搭配同版本注入分類器，離線呼叫可注入 fake classifier/extractor。service 指派 turn / case ID，並保存不含原始訊息的結構化 `TurnEvent`（分類、來源、選取欄位與 Registry 版本）；unknown 不抽取，待答回覆沿用原 Category / Case 且只可寫待答欄位；相同 Case 可跨 Category 共用同 key。呼叫者必須以 `new_case=True` 明確建立個案情境（含首次個案與新暴露），Category 欄位不能自行觸發建案；`clear_case=True` 可停止將後續 turn 綁到目前 Case，但保留 Case 資料與事件歷史，本輪只分類、不抽取。缺少 Case 的一般衛教不抽取個案資料。矛盾候選會等待確認，明確確認／更正才更新並保留 history。上游可用 `urgent_handoff=True` 立即取得 `handoff_required` 轉介旗標，service 不分類急迫性、不執行臨床判斷。分類器由 `build_intake_question_classifier(threshold=...)` 組裝，門檻須明確提供；使用獨立的 14 類 prototype catalog、分類結果型別及 `context-intake` 快取子目錄。SQLite 使用標準庫 `sqlite3`，不讓 domain 依賴資料庫。

SQLite 保存 `catalog_version` 與 selected fields 等事件快照，但不保存 Registry JSON。新 turn 的 Category / 欄位由目前 Registry 驗證；資料庫外鍵只保證六表的結構、Participant 關係與資料型別，不能證明欄位屬於哪一版 Registry，也無法由 DB 單獨還原舊 Registry。既有四類 `QuestionType`、`build_warrant_engine()`、`decide` / `evaluate`、玩具規則與公開 JSON 契約不接收新類別，也不因 Category 欄位或 Coverage 改變決策。

### Commit B：暴露事件時間與資料相容性

runtime Category Registry 對 `personal_exposure_risk`、`pep_post_exposure`、`symptom_questions`、`window_period` 與 `test_result_interpretation` 使用 `exposure_datetime`，代表目前 Case 所指單一暴露事件的時間。`case_attributes` 以 `(case_id, field_key)` 為鍵，因此跨 Category 談同一事件時可讀取同一值並同步明確更正；「最近一次可能暴露」若可能指另一事件，必須先釐清 Case，不得自動合併。`last_test_date`／`test_date`、`hiv_test_result`／`test_result` 等其他疑似重複 key 本次不合併。

原始 `data/archive/taxonomy/CDC_HIV_FAQ_Problem/` 是來源快照，不會因 runtime 欄位正規化而覆寫。runtime Category JSON 的內容指紋決定 Registry `catalog_version`；欄位定義改變會改變版本，分類器應使用同版本 Registry。SQLite 存有事件版本但不含 Registry JSON。啟用 Active Category 的舊 Session 會在恢復時因最近事件版本與當前 Registry 不符而被拒絕；不能直接用新版 Registry 恢復該 Session。若需保留舊 Session，須提供舊 Registry，或另行設計並審核明確 migration。

SQLite schema 由 `PRAGMA user_version` 管理；初始化只建立空資料庫的目前 schema，未知的非零版本會拒絕初始化，不會自動重建或轉換資料。即使資料庫 schema 版本相同，舊欄位值也不能因改名而靜默遺失或搬移：`last_possible_exposure_date` 與 `exposure_datetime` 可能同時存在且值不一致。保留既有資料需另開 migration，核對每個 Case 的值及事件來源，衝突留待人工確認；研究回放可明確改用新資料庫。

SQLite persistence 是呼叫端明確選用的功能，CLI 不會自動建立或挑選資料庫檔案。自行建立的 runtime DB 建議置於 `.gitignore` 排除的 `runtime-data/`，包含 SQLite 側寫檔；不得提交真實個案資料。舊 Registry 版本且具有 Active Category 的 Session 不能直接由新版 Registry 恢復。

14 類 runtime Category JSON 位於 `src/clinical_warrant/data/context_intake/categories/`，Registry loader 透過 `importlib.resources` 載入並驗證已登錄 ID；它們是從原始 v2 複製後維護的 runtime 定義，允許為應用程式資料契約作明確修訂，並非持續與來源快照逐位元相同。研究用 `prototypes.json`、`rules.json`、`mock_cases.json` 也已放入 `src/clinical_warrant/data/` 套件資源；14 類分類 prototypes 獨立位於 `src/clinical_warrant/data/context_intake/prototypes.json`，不取代 Category JSON 或研究 catalog。package-data 已設定包含上述 JSON；套件資源在目前工作樹可讀，但 wheel / sdist 安裝後的載入驗證仍未記錄。具體資料契約與現行架構見[功能規格](context-intake-spec.md)及本文件前述架構說明。

## Commit 6 Coverage 與評估邊界

Coverage 是 Context Intake 的研究統計，不是 Warrant 的輸入或臨床充分性判定。F 由呼叫端指定的 Registry 提供；S 取同 Case、同 Category 最近一次完整 classification turn（空選取也算），忽略 continuation 與 handoff。輸出分別標示目錄版本 `catalog_version` 及 S 來源的 `selection_catalog_version`。可指定 `as_of_turn_id` 由 turn 順序與 Attribute history 重建當時 K/S；不能重建時拒絕回報。無 Case 仍回報目錄大小，其他計數為 0、比率為 N/A。SQLite 不保存舊 Registry 定義，歷史定義需由呼叫端提供；零欄位 Category 比率為空值，CLI 顯示 `N/A`。

分類評估與多輪欄位蒐集評估是兩種獨立證據。既有 Context Intake 分類 runner 以 dev 集校準門檻、在 held-out test 集產生分類指標；它不驗證欄位抽取、重問、修正或 Coverage。多輪 fixture replay 使用固定 synthetic fixture、fixture classifier 與 fixture extractor，只能作離線流程及契約驗收，不代表真實模型、實際使用者或臨床效能。

可重現的多輪回放命令如下；`--step` 會在每一 fixture turn 暫停等候 Enter，但仍自動回放固定訊息，不提供自由文字互動：

```powershell
.\.venv\Scripts\clinical-warrant.exe intake demo --fixture evaluation/context_intake/synthetic_multiturn.json
.\.venv\Scripts\clinical-warrant.exe intake demo --fixture evaluation/context_intake/synthetic_multiturn.json --step
.\.venv\Scripts\clinical-warrant.exe intake evaluate --input evaluation/context_intake/synthetic_multiturn.json --output evaluation-runs/context-intake-simulation
```

`demo` 僅輸出 stdout；`evaluate` 透過既有 immutable report publisher 建立 `run-*`，包含 `summary.json`、`predictions.jsonl`、`errors.jsonl`。摘要記錄 fixture SHA-256、Registry 版本及 fixture adapter identity，指標包括逐欄位 exact match、狀態欄位正確率、重複待答、更正前後值及每個 Case / Category Coverage。這些數值衡量 fixture 標註與模擬流程，不是模型效果或臨床評估。本次文件更新環境沒有可用 Python runtime，故上述命令未執行，本次也未產生新報告；命令與報告格式說明不代表已驗證執行成功。

Commit 6 的 CLI、Coverage 及多輪評估交付狀態仍須以實際程式、測試及已產生的報告為準；計畫中的項目不等同已完成。
