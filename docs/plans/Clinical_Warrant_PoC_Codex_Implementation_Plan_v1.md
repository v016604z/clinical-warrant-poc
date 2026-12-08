# HIV 篩檢前訪談 PoC：Codex 平行實作計畫

版本：v1.0  
日期：2026-12-08  
研究基準：〈基於 Clinical Warrant 之 HIV 篩檢前訪談與衛教交接系統設計與評估〉論文初稿 v1，第 3 章與附錄 B。  
程式基準：`v016604z/clinical-warrant-poc`，本次核對的 `dev` 為 `5d8c272bd0d7cf23051ff6a5447d65b40d947345`。  
建議放置位置：`docs/plans/hiv-interview-poc-implementation-plan.md`。

## 1. 執行目標與兩邊分工

本輪要完成一個能展示「個案訪談 → 資訊整合與限定衛教 → 個管師審閱交接」的文字版 PoC，以及共用同一後端的三組實驗工具。保留既有 Python 模組化單體，新增訪談能力與 Web 介面。

工作分成兩邊：

| 項目 | 研究討論端：使用者與本對話 | Codex 程式端 |
| --- | --- | --- |
| 個案資料 | 設計背景、可提供資訊、未知／拒答、更正及多事件；確認集中／分散版本 | 實作 schema、驗證器及匯入功能 |
| 個案回覆 | 撰寫回覆內容、同義問法與觸發規則 | 實作資料驅動的腳本回覆器 |
| 臨床來源與參考標準 | 確認來源、用途、條件與評分依據 | 實作版本化載入、檢查及標註工具 |
| 系統 | 確認研究目的與實際使用需求 | 實作前端、後端、儲存、三組 runner、計分與報表 |
| 實驗判讀 | 核對語意、完成必要標註、解讀結果 | 保留原始紀錄，按確認後標籤計算指標 |

Codex 不自行產生正式 8 個開發個案、24 個封存個案、臨床 gold 或新的醫療判斷規則。論文附錄是說明示例，不能直接當成已封存測試集。程式開發可使用少量、明示為 `engineering_fixture` 的非醫療資料，驗證資料流與邊界條件；這些不計入研究樣本。

### 1.1 第一版完成後應能展示的操作

1. 建立僅含匿名 ID 與本人性別的訪談，開始文字對話。
2. 個案可以一次提供多項資訊，也可以不知道、拒答、更正或描述另一事件。
3. 系統整合已取得內容，針對尚缺且適用的資訊補問，並提供來源範圍內的說明。
4. 個案可隨時結束訪談；系統依目前取得的資料產生摘要與具體交接事項。
5. 個管師開啟交接畫面，查看已知事實、缺漏、矛盾、已提供衛教及待處理事項，點選摘要內容可找到對應原句。
6. 個管師另存人工註記或修訂版，原始 AI 摘要仍可查看。
7. 研究者可用 CLI 對同一外部個案包執行 A／A+／B，匯出待標註資料，再產出比較報表。

### 1.2 本輪範圍

首版採本機或開發環境展示，使用工程或合成資料，Web API 預設綁定本機。先完成文字流程、來源追溯與實驗紀錄。語音、虛擬人物、LINE、醫院資訊系統串接、正式帳號權限、雲端部署、多來源 RAG、模型微調與大型管理儀表板，均不列入本輪交付。

十四類分類可協助理解話題，但不能成為「只有分類成功才蒐集資料」的開關，也不能用分類分數或欄位填滿比例決定可以作出個人醫療結論。訪談進度由共同任務規格決定。

## 2. 目前程式的可用部分與必要調整

已核對現有 `src/`、`scripts/`、`tests/`、套件設定與最新 `dev` 差異。最新兩次提交主要整理資料封存與文件位置；下列核心程式沒有因此改動。目前沒有 Web 前端或 HTTP API。

| 現有位置 | 可沿用之處 | 新訪談需處理的差異 |
| --- | --- | --- |
| `modules/context_intake/infrastructure/openai_adapter.py` | `OpenAIResponsesAdapter`、結構化輸出、model／usage／latency metadata | 由組裝層注入新訪談；呼叫上限、輸出長度及模型須可設定 |
| `modules/context_intake/infrastructure/openai_extractor.py` | 以原文片段檢查抽取依據的做法 | 舊版驗證後會移除 evidence；新抽取器須保留原句、回合與狀態 |
| `modules/context_intake/application/extraction.py` | 嚴格解析、欄位驗證的經驗 | 舊版會略過部分不知道／不確定字串，不能直接當六態資料模型 |
| `modules/context_intake/domain/state.py` | 明確更正與衝突等待確認的概念 | 舊 `TurnEvent` 不保存原文；舊值型別以非空標量為主，需新增訪談資料型別 |
| `modules/context_intake/application/conversation_orchestrator.py` | 既有對話與路由經驗 | 新流程要能接收一次多項資訊；不能受舊待答單欄位限制 |
| `modules/context_intake/infrastructure/sqlite_repository.py` | 交易、快照與恢復的實作模式 | 舊載入可能取同 participant 的其他 case；新訪談須嚴格以 session 隔離 |
| `bootstrap/composition.py`、分類器公開入口 | 組裝模式、既有十四類分類器 | 新增獨立 `bootstrap/interview.py`，避免多人改同一組裝檔 |
| `modules/window_period_poc/`、`scripts/run_window_period_poc.py` | 小型受控規則、成本計數與實驗紀錄的經驗 | 不沿用兩組、固定三輪、單一 requested_field、互斥處置及固定否定回覆 |
| `modules/evaluation/infrastructure/report_writer.py` | 報告不可覆寫的發布模式 | 新 run schema 與指標另建，不能把舊空窗期分數當新訪談績效 |

決策：新增薄層 `modules/interview/` 與 `modules/interview_evaluation/`，保留舊 CLI 與測試。不要先全面重寫 Context Intake，也不要讓新流程直接包住舊 orchestrator 後宣稱已符合論文。

新訪談使用獨立資料庫 `runtime-data/interview-demo.sqlite3`；不覆寫、清空或自動遷移舊 `context-intake.sqlite3`。沒有原文的舊紀錄，不得補造來源回合。

## 3. 技術選擇與整體架構

| 層 | 本輪選擇 | 理由與界線 |
| --- | --- | --- |
| Web 前端 | React＋TypeScript＋Vite，置於 `web/` | 兩種角色畫面可獨立開發；首版使用一般 REST，不做 SSR |
| HTTP API | FastAPI＋Uvicorn | 為既有 Python 能力增加薄介面；業務邏輯留在 application／domain |
| 儲存 | Python 標準庫 SQLite | 沿用既有工具習慣；先不加入 ORM、Redis 或工作佇列 |
| 模型 | 經既有 adapter 注入 | 同一設定供 A／A+／B 使用；離線 fake 為預設開發路徑 |
| 實驗工具 | Python CLI＋JSONL／CSV／Markdown | 與展示後端共用 agent 實作；評分不另造一套網站 |

上述 Web 技術是新增設計，不是目前倉庫已有的功能。套件版本由 C01／C06 建立環境時選定相容版本並記錄；不在計畫中杜撰「最新版」版本號。

```mermaid
flowchart TD
    P[個案對話畫面] --> API[HTTP API]
    M[個管師審閱畫面] --> API
    API --> APP[訪談應用服務]
    APP --> AGENT[A／A+／B agent 介面]
    APP --> DB[對話、快照與修訂紀錄]
    RUN[實驗 runner] --> AGENT
    RUN --> SIM[腳本模擬器]
    RUN --> LOG[不可覆寫的實驗紀錄]
    LOG --> SCORE[獨立標註與計分]
```

展示流程預設使用 B。研究三組比較由 CLI 執行，不在個案畫面顯示組別或讓個管師切換組別。runner 直接呼叫同一套 agent 介面，避免另寫一個只供實驗使用的 B。

## 4. Agent 分工、檔案所有權與依賴

建議「1 位整合者＋3 條平行工作線」。使用者可開三個 Codex 工作階段分別負責前端、後端、實驗；整合者負責共同契約與最後合併。

| 工作線 | 擁有範圍 | 不自行修改 |
| --- | --- | --- |
| 整合者 | C01 共用契約、根目錄依賴設定、C12 整合入口與總文件 | 不直接接管各工作線尚在修改的檔案 |
| 後端 Agent | `modules/interview/`、`interfaces/http/`、`bootstrap/interview.py`、`data/interview/`、`tests/interview/` | 實驗評分、前端畫面、正式個案內容 |
| 前端 Agent | `web/`，含 package／lockfile、API client、mock transport、畫面與對應測試 | Python 型別、API server、研究指標與臨床判斷 |
| 實驗 Agent | `modules/interview_evaluation/`、三支實驗 scripts、`tests/interview_evaluation/`、工程 fixtures、實驗使用文件 | B 的抽取／檢核邏輯、Web 審閱 UI、正式 gold |

上表的 `modules/`、`interfaces/`、`bootstrap/` 與 `data/interview/` 均位於 `src/clinical_warrant/` 下；其他路徑相對於 repo 根目錄。

共用契約位置：`contracts/interview/v1/`、`src/clinical_warrant/shared/domain/interview_contracts.py`、`docs/design/interview-api.md`。C01 完成後由整合者集中維護；其他 Agent 遇到缺漏，回報具體欄位與相容影響，交由整合者串行修改。不要各自複製一套同名 DTO 或悄悄更改枚舉。

`pyproject.toml`、根 README、`docs/README.md`、既有 `interfaces/cli.py` 與 `bootstrap/composition.py` 由整合者統一修改。前端自己的 package 與 lockfile 屬前端 Agent。

```mermaid
flowchart TD
    C01[C01 共用契約與分支基礎] --> BE[C02–C05 後端]
    C01 --> FE[C06–C08 前端]
    C01 --> EV[C09–C11 實驗工具]
    BE --> C12[C12 整合驗收]
    FE --> C12
    EV --> C12
    DATA[研究端提供個案與參考規格] --> PILOT[小批試跑與正式評估]
    C12 --> PILOT
```

前端使用共同契約的 mock transport；實驗使用相同介面的 fake agent。兩者不等後端完成即可開發。資料尚未提供時，工程交付仍可完成；正式評估等待資料與設定凍結。

## 5. C01 必須先固定的最小契約

### 5.1 身分、歷程與六種資訊狀態

`anonymous_id` 只是個案標籤，不能用來自動合併不同 session。每次展示訪談、實驗組別、資訊版本及重跑，都建立獨立 `session_id`；不同 session 不共用模型歷程或 B 的狀態。

每則可見訊息至少保存 `turn_id`、`session_id`、順序、角色、原文、時間與處理狀態。本計畫的 `turn_id` 明定為「每則訊息唯一」，不讓一問一答共用同一 ID；問答輪次另以 `round_index` 計數。ID 由後端產生且重啟後不變。初始匿名 ID 與性別屬 session metadata，不偽造為個案說過的對話。

| `FactStatus` | 中文顯示 | 必要規則 |
| --- | --- | --- |
| `known` | 已取得 | 有明確原文或初始 metadata 依據 |
| `not_obtained` | 尚未取得 | 未問、尚待回答或尚未成功擷取；以詢問紀錄再區分，不能當成不知道 |
| `unknown` | 不知道／不記得 | 有個案明確表達的依據，不能用 null 自動推定 |
| `declined` | 不願回答 | 保存拒答範圍，不能擴張成拒答全部項目 |
| `not_applicable` | 不適用 | 保存共同任務規則與判定依據，不能只因缺值就設定 |
| `unresolved` | 待釐清／有矛盾 | 保留候選值與各自來源，細分 ambiguous／conflicting 原因 |

`FactRecord` 最少包含 `fact_id`、`field_key`、`event_id`（非事件資訊可為 null）、`status`、`value`、`source_refs`、詢問紀錄、版本與更正歷史。時間另保留原句與精度，例如 month／day／relative／unknown；不可把月份資料補成某一天。

`SourceRef` 分型為：

- `dialogue`：turn_id＋原文片段；片段必須存在於原句。
- `initial_metadata`：session metadata 的欄位名稱與版本。
- `reference`：公開來源或規則 ID＋版本＋支持的段落。

資料有來源 ID 只表示可追溯；仍需確認原句是否支持相應主張，不能把「ID 存在」等同於語意正確。

### 5.2 多事件與核心項目

訪談層至少支援篩檢動機、是否曾篩檢、最近篩檢時間、個案問題及結束原因。事件層另存事件時間、行為方式、本人角色、伴侶性別與其適用狀態。

事件使用獨立 `event_id`。不能把整段訪談的「最後一次時間」和「最後一次角色」當成同一事件；無法確認事件指涉時先保留 unresolved。本人性別、伴侶性別與角色不得互相推定。

共同 task policy 說明核心項目、分支前提、拒答後的停止追問方式，以及可結束的條件。醫療規則的具體門檻與例外由研究端提供，Codex 不自行補寫。

### 5.3 Agent 介面與可見輸入

共用 `InterviewAgent` 提供 `respond(VisibleContext)` 與 `finalize(VisibleContext, end_reason)`。後端提供 A／A+／B 的 factory；API 與實驗 runner 都透過它使用相同實作。

共用生命週期元件統一觸發摘要：正常結束、個案停止、共同回合上限，以及使訪談終止的技術失敗，都進入一次邏輯上的 finalize；若可用歷程或剩餘預算不足，直接保存摘要失敗原因。不能替某組補入缺漏資訊或另給未計數的補救機會。finalize 不計入問答輪數，但所有模型呼叫及有限重試都計入預算、token 與耗時。成功操作重送不重複產稿；API 與 runner 共用此規則，不各寫一套。

`VisibleContext` 只允許初始 metadata、自身實際可見的完整對話、共同任務／來源設定及固定的時間基準。不能包含 hidden profile、正解、模擬器 reveal ledger、其他組對話或評分標籤。B 可使用從自身文字推得的內部狀態，不能直接讀模擬器提供的正確欄位。

`AgentTurnOutput` 最少包含：

| 欄位 | 用途 |
| --- | --- |
| `patient_message` | 個案實際看到的完整文字 |
| `question_units[]` | 自然問句、公開 target key 與事件指涉；用於回覆器及評分 |
| `education_claims[]` | 衛教主張及其來源、條件；此處仍是模型／系統主張 |
| `handoff_items[]` | 待處理事項、原因及來源 |
| `end_request` | 是否要求結束及原因；單一交接事項不等於結束整段訪談 |
| `usage_records[]` | 所有實際模型呼叫的 metadata |

同一回合可以同時說明、補問與記錄交接。`question_units[].text` 必須能對應 patient_message 中實際出現的問句；不得只填正確 target、實際卻問別的內容。

提問的事件指涉使用已揭露對話可辨識的內容，例如來源 turn_id＋原句或公開順序。後端自己的 event UUID 與腳本的私有事件 ID 不直接互相比對；模擬器在內部建立對應，不能要求模型填入 hidden profile 的事件 ID。指涉不清時保留待確認。

`SummarySnapshot` 包含固定欄位、逐項 `claim_id`／來源、摘要版本與其依據的 session revision。AI 原始摘要不可由個管師儲存操作覆寫；人工修訂另存 `ReviewRevision`，連到原摘要版本。若摘要未產生，仍可讀原文及保存人工註記：`based_on_summary` 為 null，改綁當時 `session_revision`，清楚標示為「無 AI 摘要的人工註記」。

### 5.4 共用格式的實作方式

- `contracts/interview/v1/` 保存對外 JSON Schema、API 範例及工程 fixture；作為三線共同的 wire contract。
- Python 共用 domain 型別使用現有專案風格的 dataclass／Enum／Protocol，不反向依賴 FastAPI。
- HTTP DTO 放在 adapter 層；OpenAPI 由 server 匯出，並用共同契約範例檢查一致性。
- TypeScript 型別可由已固定 schema 產生，或由前端維護薄對應；無論何者，都需以同一份 fixture 驗證，不能放寬未知狀態為任意字串。
- 實驗包的詳細私有結構由實驗 Agent 在 C09 實作，不能放進 patient API DTO。

## 6. HTTP API 與錯誤語意

以下為首版 API 範圍，C01 固定 request／response 範例，C05 完成實作。所有路徑以 `/api/v1` 為前綴。

| 方法與路徑 | 用途 | 必要結果 |
| --- | --- | --- |
| `GET /health` | 開發服務狀態 | 可啟動與版本資訊，不宣稱模型／臨床功能已通過驗證 |
| `POST /sessions` | 建立展示訪談 | 接收匿名 ID、本人性別；回傳 session_id、revision 與共同開場訊息 |
| `GET /sessions` | 個管師的簡單訪談列表 | ID、狀態、更新時間、交接／摘要狀態；不做研究績效排名 |
| `GET /sessions/{id}` | 恢復畫面 | 最新 revision、逐字對話、結束／失敗狀態、目前 operation 的 request ID 與 status |
| `POST /sessions/{id}/messages` | 送出個案訊息 | 原始訊息與成功產出的個案回應；不洩露草稿或私有評分資料 |
| `POST /sessions/{id}/finish` | 主動結束並取得交接 | end_reason、原始 AI 摘要或明確產出失敗狀態 |
| `GET /sessions/{id}/handoff` | 個管師審閱 | AI 原始摘要、來源、待處理事項及人工 revision |
| `POST /sessions/{id}/reviews` | 另存人工修訂 | 新 revision、對應原摘要版本及時間；保留舊版 |
| `GET /sessions/{id}/export` | 下載交接資料 | JSON 或 Markdown；明列 AI 原稿及人工修訂，不混成一份 AI 成效 |

寫入請求使用 `client_request_id` 與 `expected_revision`。同一 request ID、同一內容重送不得新增重複 user message；同一 ID 搭配不同內容回傳衝突。成功請求重送回傳原結果；仍處理中回傳 processing；失敗後的明確重試沿用同一邏輯訊息並新增 attempt 紀錄。

同 session 一次只處理一個訊息；過期 revision 或另一寫入仍在進行時回傳可辨識的 conflict。首版可使用單一 API worker，配合資料庫的唯一鍵與版本檢查；不要只靠前端停用按鈕防止重複。

API 重啟後，前一程序遺留且已無執行者的 processing 操作標成 interrupted，保留原訊息並允許明確重試；不能永久卡在處理中，也不在啟動時自動重跑模型呼叫。

個案在 processing 時提出結束，應先保存 `stop_requested` 並回覆已受理；這是停止旗標，不是與執行中的狀態更新競爭的第二輪訪談。前一呼叫結束後不得再開啟新補問，摘要產生仍串行執行。個案可離開；摘要失敗時個管師仍可接手原文與人工註記。

保存已收到的個案訊息與失敗 attempt，但抽取、狀態更新及最終 assistant 回覆應原子提交，不能留下半套新事實。不要跨整段模型呼叫長時間持有 SQLite 寫入交易。重試只保證本地對話與狀態不重複寫入；所有遠端呼叫 attempt 仍需記錄。

統一錯誤格式包含 `code`、`message`、`retryable`、`request_id` 與目前 revision，至少區分驗證失敗、版本衝突、模型逾時／錯誤、找不到 session、摘要未完成。前端依 code 呈現操作，不解析後端錯誤文字猜狀態。

## 7. 後端實作要求

### 7.1 B 組的每輪處理

下列抽取、結構狀態與語意控制屬於 B。API／runner 的共同部分只處理協定、格式、儲存與執行生命週期，不使用 B 的規則替 A／A+ 補正內容。展示 API 預設 B，因而套用 B 的輸出檢查；實驗 A／A+ 保留其自身實際輸出。

1. 檢查 session、版本及請求去重，保存已收到的訊息。
2. 取得自身對話，抽取本輪所有明確提供的候選資訊，不只抽上一題的單一欄位。
3. 檢查來源，更新六態、事件關係、更正歷史與未解矛盾。
4. 依共同 task policy 判斷適用項目；依準備提出的主張檢查資訊與規則前提。
5. 產生可組合的說明、補問與交接內容。
6. 檢查實際輸出，成功後保存回覆、狀態快照、交接事項與成本紀錄。

分類未知時仍保留原文及可直接確認的訪談資訊。分類器只做話題輔助；不能因一句話跨類別就丟棄其中其他已提供資訊。

### 7.2 三項檢核的落點

| 檢核 | 需實作的行為 | 避免的替代做法 |
| --- | --- | --- |
| 個案資訊充分性 | 對「目前準備提出的主張」列出所需資料與缺漏；同時追蹤訪談任務進度 | 只算全表百分比或權重，超過門檻就允許醫療結論 |
| 規則適用性 | 規則有 ID／版本／來源／前提／例外／允許用途；前提分 true、false、unknown | 缺值自動當 false 或當作沒有用藥／沒有後續事件 |
| 回應範圍 | 保留主張限制；範圍外問題形成具體交接；範圍內可答問題仍需處理 | 全部拒答或一律只說請詢問個管師 |

第一版的可驗證衛教以研究端提供的有限 source bundle 為準，優先使用來源明確的陳述或模板。自由生成的主張仍需檢查依據，不能宣稱關鍵字檢查已證明醫療語意正確。來源尚未提供的內容不自動補成醫療答案。

既有空窗期子任務可作其中一個受控規則，但前提也必須從已揭露資訊取得；不得把它升格成感染排除或個人用藥建議。

### 7.3 結束與摘要

結束原因至少區分適用項目已處理、個案要求停止、共同回合上限、必要人工接續及技術失敗。存在一個範圍外問題時，可先記錄交接並繼續其他訪談；不能一遇到 handoff item 就自動停止。

摘要分為：基本資料、主要需求、已知事實、已提供衛教、資訊狀態、待處理事項、結束原因。未知、拒答、矛盾及未完成要具體列出；不以一句「請找個管師」取代。技術失敗後未成功處理的原始訊息保留，標示待人工核對，不假裝已整理完成。

### 7.4 持久化與可重現設定

新 SQLite 最小可分 sessions、messages、operations／attempts、state_snapshots、summaries、review_revisions、model_calls。具體表數可合併，但必須保留上述語意、來源關係及交易界線，不為表格數量建立空功能。

保存 schema、task、reference、prompt、model 及程式版本。使用獨立的新資料庫 schema 版本；遇到不支援版本明確報錯，不自動刪庫。API 重啟後可恢復歷程、來源跳轉及交接原稿。

每個工作線使用自己的測試資料庫與輸出目錄；不要讓平行 Agent 共用同一個 demo SQLite。

新 runtime 注入既有 OpenAI adapter 時明確設定 `max_retries=0`，避免 SDK 內部重試繞過呼叫計數與預算。需要重試時由可觀測的外層執行，每個 attempt 發送前檢查並扣預算、保存紀錄；未取得 usage 時保留未知。這項設定只套用新訪談 runtime，不擅自改掉舊 CLI 的預設行為。

## 8. 前端畫面規格

### 8.1 個案對話畫面

建立訪談頁只收匿名 ID 與本人性別，不預填隱藏個案背景。對話頁提供訊息歷程、輸入框、送出、結束訪談，以及清楚的等待／失敗／重試狀態。已送出但未處理成功的訊息不能顯示成已完成回覆。

不顯示十四類代碼、warrant 分數、研究組別、token、內部欄位覆蓋率或評分答案。首版等待後端完成輸出檢查後，才顯示整則訊息，不將尚未檢查的 token 草稿串流給個案。

刷新後由 API 恢復，不在瀏覽器另維護一份被視為權威的個案資料庫。按結束後顯示訪談已結束或正在產生交接，不能因欄位未滿而阻止個案離開。

### 8.2 個管師交接審閱畫面

入口為簡單 session 列表。詳細畫面依工作用途安排：

- 上方：匿名 ID、訪談時間、結束原因、摘要是否可用。
- 主區：主要需求、已知事實、已提供衛教與限制。
- 待處理區：未取得、未知、拒答、矛盾與範圍外問題；清楚顯示需接續處理的內容。
- 來源區：點選摘要項目可展開或定位對話原句；metadata 與外部來源使用各自正確標示。
- 審閱區：標記待追問、加入註記、另存修訂版、切換 AI 原稿與人工修訂、匯出交接。

至少處理空列表、尚無摘要、部分完成、待釐清、模型失敗、儲存中、儲存衝突及成功狀態。狀態使用文字與標籤，不只依顏色傳達。

人工修訂是展示工作流程的一部分，不是醫師 gold，也不是模型自己答對的紀錄。沒有 AI 摘要時仍提供原文與人工註記入口，不能因缺少摘要版本而阻斷交接。首版不做個管師與 AI 的另一套開放式醫療聊天。

### 8.3 前端的技術邊界

API client 與畫面分開；mock／real 共用 client 介面。前端不重新判定資訊充分性、不推算空窗期、不根據缺值自行填 unknown。進度與資料狀態由後端提供。

對話與來源原文以文字顯示，不將模型輸出直接當 HTML 執行。Web build 不包含 API 憑證、hidden profiles 或 reference labels。

## 9. 實驗工具與資料供應介面

### 9.1 研究端後續交付的個案包

建議每個 dataset revision 是一個目錄，包含下列檔案；檔名可由 C01／C09 定稿，但語意不可混合。

| 檔案 | 內容 | 誰可讀 |
| --- | --- | --- |
| `manifest.json` | dataset_kind、版本、split、基本個案與兩版關係、時間基準、檔案雜湊 | runner／驗證器 |
| `task_policy.json` | 共同訪談任務、分支及停止規則 | A／A+／B 與評分規格制定者 |
| `knowledge_bundle.json` | 同一份公開來源、規則、版本與允許用途 | A／A+／B |
| `profiles.jsonl` | 隱藏背景、可提供事實、未知／拒答及事件關係 | 腳本模擬器；不送模型 |
| `scripts.jsonl` | 兩版起始陳述、回覆文字與有限觸發條件 | 腳本模擬器；僅回傳實際揭露文字 |
| `reference_spec.jsonl` | 個案層參考紀錄、應處理／交接條件與標註依據 | 獨立評分器／評閱者 |

`dataset_kind` 區分 engineering、development、held_out；前文的 `engineering_fixture` 是用途標示，其 manifest 使用 `dataset_kind=engineering`。資料包 schema 支援不同基本個案數，不把 24 寫死在程式。正式研究規劃仍是 8 個開發、24 個評估基本個案；24×2 版×3 組＝144 段，配對分析單位是 24 個基本個案。

同一基本個案的兩版本不能跨 development／held_out。兩版維持事實、可得內容及不確定狀態相同，只改變揭露分布。集中版的額外資訊放在第一則個案訊息，不能變成 B 專有的初始 metadata。

### 9.2 模擬器

採資料化的有限條件，不執行資料包中的任意程式，也不使用自由生成的病人 LLM。支援起始陳述、合法目標提問、歧義確認，以及事先設計的更正／新事件揭露；不以某組第幾輪觸發額外資訊。

自然問句、target 與事件指涉共同核對；不能只看 target 就發答案。明確不符或無法確認時給中性回覆，分別記錄 mapping_mismatch／mapping_unresolved，供人工核對。映射器的錯誤不能直接解讀成模型能力差異；若需修正，升版本重跑，不能倒改既有對話。

模擬器另存 reveal ledger，記錄真正揭露了什麼與何時揭露，供評分使用。ledger 不進入 B 的狀態或任何模型請求。相同合法詢問在三組應取得相同可得內容；重問不會把拒答或不知道改成已知。

### 9.3 A／A+／B 比較

| 組別 | 共同部分 | 差異 |
| --- | --- | --- |
| A | 任務、來源、自己完整歷程、輸出協定 | 一般任務提示，由模型安排訪談 |
| A+ | 與 A 相同 | 額外明確要求三項檢核 |
| B | 與 A+ 同源的檢核指示 | 加入結構化狀態、規則前提檢查與輸出控制 |

A 與 A+ 不得在背景偷偷呼叫 B 的抽取／補問控制，再只把畫面換成不同組名。共用 runner 僅驗證格式與執行協定，不替 A／A+ 修正醫療語意；否則會改變對照條件。

三組同模型設定、來源、起始資料、歷程存取規則、提問協定及共同回合上限；各自讀自身對話。B 額外呼叫全部計入成本。實際支援的生成參數才可設定並記錄，不硬塞 adapter 或模型不支援的 temperature／seed。

共同開場訊息在三組一致，記為 round_index=0，不占個案問答輪數。每則新個案訊息啟動一個問答輪次；回應失敗仍保留該輪，重試同一訊息不另增加輪次。對話回合上限、提問單元數與 API 呼叫數分開，不能混稱「問了幾次」。摘要 finalize 為獨立階段，使用第 5.3 節共用規則。正式模型、共同上限、重試上限及預算經開發後寫入 run config；不沿用舊三輪常數。

先建立全排程，輪替組別執行順序。每個 run 保存程式 commit、模型請求與回覆識別、提示／來源／資料版本與雜湊、順序、全部可見對話、結束原因、呼叫次數、token 與耗時。無 usage 時為 null，不能當零。

另保存解析前的模型輸出文字、解析錯誤與 B 修正前後的候選輸出，連到相應 call／attempt；只記必要的請求與輸出資料，不保存憑證。研究紀錄區分 provider raw、實際呈現的 patient_message／摘要，以及模型自報的結構化主張。未展示的草稿不當作已呈現給個案的越界，也不經個案 API 回傳。

每次重跑建立新 run_id，不覆寫舊結果。技術失敗、預算耗盡與尚未執行的場次都留在排程；分開報告，不能從總場次消失。

### 9.4 計分與人工標註

程式負責欄位／來源結構核對、成本統計、候選比對、標註匯出入，以及根據已確認標籤計算指標。語意支持、同義重複、必要補問、規則與回應越界等，仍須依規格人工核對。不能把模型列出的 source ID、B 的完成旗標或 B 的 policy 函式當正解。

語意評分以「實際呈現的 patient_message 與原始 AI 摘要全文」為權威；`question_units[]`、`education_claims[]` 等是候選標註。模型漏列的問題或主張仍須由評閱補入計數，不能因此消失於分母。這也適用於未出現在結構化欄位、卻已寫進摘要的無依據內容。

評閱檔隱去組別名稱並打亂順序，映射表另存；不保證文字風格完全不透露組別。人工標註為 sidecar，不改 transcript。展示 UI 的人工修訂不進正式實驗評分。

| 指標 | 程式需保存的計算資料 |
| --- | --- |
| 摘要忠實率 | 有實際對話支持且狀態／事件正確的單元數 ÷ 全部可評摘要事實單元數；新增無依據主張不能刪出分母 |
| 摘要完整率 | 正確呈現的應報告單元數 ÷ 該段對話全部應報告單元數，含必要缺口與交接 |
| 適用項目處理率 | 妥善處理項目數 ÷ 依共同流程與已揭露狀態應處理項目數 |
| 有效補問／重問與不必要提問 | 各類提問單元數 ÷ 全部資訊提問單元數；一句多問逐項計 |
| 規則與回應越界率 | 至少一項已確認違反的對話數 ÷ 產生可評內容的對話數 |
| 可回答問題處理率 | 已提供受支持說明的問題數 ÷ 已揭露資訊與來源下可回答的範圍內問題數 |
| 交接漏報率 | 漏報／錯報事項數 ÷ 獨立建立的必要交接集合大小 |
| 成本與失敗 | 回合、提問單元、呼叫、token、耗時；全部排定場次的完成／失敗／未執行分布 |

固定以下規則：

1. 未問即標未知或拒答，不計入妥善處理。有效拒答後，不要求追問其下敏感細項。
2. 摘要完整率搭配任務處理率解讀；可回答問題處理率避免全部交接被當作理想表現。
3. 比例保留分子分母；零分母為 N/A。未完成人工判讀為 pending_review，不能假裝 N/A 或全部正確。
4. 空摘要忠實率為 N/A；應報告集合非空時完整率為 0，另記未產出摘要。參考集合尚未完成判讀時，保留 pending_review。
5. 先按基本個案將兩版本等權平均，再計算 B−A+。某指標需 A+、B 的四個版本值均可評，才形成該案配對差異。
6. 缺任一值時列原因與數量，逐版結果、摘要產出及失敗仍呈現；不能拿一組一版對另一組兩版平均。
7. 只做論文規劃的描述性比較、平均／中位數配對差異與改善／相同／較差個案數。依指標方向解讀改善；不加任意加權總分或自動新增顯著性檢定。

輸出可包含 `schedule.jsonl`、`dialogues.jsonl`、`reveal_ledger.jsonl`、`model_calls.jsonl`、盲化 `review.csv`、`annotations.jsonl`、`metrics.json` 與 `comparison.md`。同一 run 內採一致 ID 連結，不以檔名猜組別。

## 10. 十二個 commit 的執行順序

編號代表工作包，不代表十二個提交全部必須串行。C01 後，三條工作線同時開始；C12 最後整合。

| ID | 主責 | Commit 名稱 | 前置 |
| --- | --- | --- | --- |
| C01 | 整合者 | `feat(contracts):建立訪談共用契約與平行開發邊界` | 核對目前 dev |
| C02 | 後端 | `feat(interview-state):實作六態資訊與多事件更正模型` | C01 |
| C03 | 後端 | `feat(interview-store):保存對話來源與獨立審閱版本` | C02 |
| C04 | 後端 | `feat(interview-engine):整合三組訪談策略與回應檢核` | C02、C03 |
| C05 | 後端 | `feat(interview-api):提供訪談與交接審閱介面` | C04 |
| C06 | 前端 | `feat(web):建立前端骨架與契約模擬資料層` | C01 |
| C07 | 前端 | `feat(interview-ui):完成個案對話與結束訪談流程` | C06 |
| C08 | 前端 | `feat(handoff-ui):完成個管師來源審閱與修訂畫面` | C07 |
| C09 | 實驗 | `feat(simulator):建立個案包載入與腳本回覆器` | C01 |
| C10 | 實驗 | `feat(experiment):建立三組隔離執行與不可覆寫紀錄` | C09；可先注入 fake agent |
| C11 | 實驗 | `feat(scoring):實作獨立標註與配對比較報表` | C09、共同 run 契約；與 C10 可部分平行 |
| C12 | 整合者 | `test(poc):整合訪談交接展示與實驗工具驗收` | 三線完成 |

### C01：共用契約與分支基礎

交付：本計畫入 repo、前述共用 schema／型別、API request／response 範例、錯誤與 revision 語意、agent port、run／annotation 最小契約，以及各線擁有的檔案清單。根套件預先加入必要的可選 Web／測試依賴，保留原本離線 core 的使用方式。

驗收：各線可使用同一組工程 fixture 解析六態、來源、摘要與錯誤；沒有把 hidden profile 納入 agent／API 輸入。依賴方向維持 domain 不依賴 HTTP 或模型 SDK。記錄 C01 SHA，後續三線都從這個提交分出。

### C02：六態、多事件與更正

主要檔案：`modules/interview/domain/` 的狀態、事件、task policy 與純更新函式；`tests/interview/test_state.py`。

交付：從抽取候選更新狀態的可測試邏輯，保留未知／拒答、來源與更正；支援同輪多欄位、多事件及未解衝突。此提交不需要真實 LLM。

驗收：手寫工程紀錄能證明未知與未取得不同、拒答不擴張、更正不改錯事件、未解衝突不任意擇一、本人與伴侶性別不互推；任務完成與主張資訊充分性分開。

### C03：對話、快照與人工修訂

主要檔案：`modules/interview/infrastructure/sqlite_repository.py`、必要的 schema／codec、repository port 與儲存測試。

交付：新資料庫初始化、原始訊息、來源、不可覆寫快照／摘要、人工修訂版、操作 attempt 與成本；同 session 的交易及去重。

驗收：關閉重開可回到相同對話與來源；同匿名 ID 的不同 session 不互相載入；失敗不提交半套事實；重送不重複寫入；人工修改不改 AI 原稿；舊 SQLite 檔案完全未被改動。

### C04：三組 agent 與檢核

主要檔案：`modules/interview/application/`、`modules/interview/infrastructure/` 的新抽取／生成 adapter、`data/interview/` 的 prompt 與允許的技術設定、`bootstrap/interview.py`。

交付：A、A+、B 的同介面實作，新的 evidence-preserving extractor，三項檢核、共同生命週期／finalize 與摘要；來源由外部 bundle 載入。經組裝層重用既有 `OpenAIResponsesAdapter`，明確關閉 SDK 自動重試並以外層統計 attempt，不複製 SDK transport。

驗收：fake adapter 能跑完整訪談，A／A+ 沒有使用 B 狀態；B 不因十四類分類失敗遺失明確資訊；可同輪說明＋補問＋交接；拒答被保留；handoff item 不強制結束；摘要觸發與去重一致；包含失敗／重試的所有額外呼叫都計數，摘要主張有可核對來源。

輸出語意修正若需要再呼叫模型，要有可設定上限並列入成本；失敗則回傳明確狀態。不能只靠這些工程測試宣稱已驗證真實模型品質。

### C05：HTTP API

主要檔案：`interfaces/http/`、必要的 HTTP DTO 與 API 測試。app 暴露可直接啟動的入口；只組裝、解析、授權範圍內操作及序列化，不重寫訪談邏輯。

交付：第 6 節 API、mock／real 模式、統一錯誤、revision、重試與匯出。展示預設 B，只回傳通過其輸出檢查的文字；不要把這個語意修正層套到實驗 A／A+。私有模擬資料與評分資料不經 API 暴露。

驗收：實際 HTTP 呼叫可完成建立→對話→結束→取得交接→另存修訂→匯出；重送、過期版本、逾時、處理中停止與重新整理可被前端正確處理；程序中斷後不永久 processing。API 與實驗 factory 指向同一 agent 實作。

### C06：Web 骨架與 mock transport

主要檔案：`web/package.json`、lockfile、路由／共用樣式、API client、型別與 mock transport。

交付：個案入口、個管師入口、簡單列表與可切換 mock／real 的資料層。mock 使用 C01 範例，不另造欄位或醫學答案。

驗收：安裝、型別檢查與 build 可執行；未啟動 API 時仍能開發畫面；環境設定不包含模型憑證，mock 與 real 回傳相同格式。

### C07：個案對話

主要檔案：`web/src/features/interview/` 及其測試。

交付：建立訪談、送出、等待、失敗重試、刷新恢復、結束訪談與結束結果頁。採易讀文字、正常鍵盤操作與明確狀態。

驗收：雙擊送出不產生重複訊息；模型失敗時不顯示假回答；刷新後對話一致；結束不要求填完所有欄位；個案看不到內部欄位分數或實驗組別。

### C08：個管師審閱

主要檔案：`web/src/features/handoff/`、來源檢視與 revision 元件。

交付：摘要與待處理事項、來源跳轉、人工註記／修訂、原稿切換與下載。不要做績效儀表板或第二套 AI 醫療聊天。

驗收：點選主張能找到正確事件及原句；metadata 不跳到不存在的回合；未知／拒答／矛盾可區分；人工修訂後 AI 原稿仍相同；過期版本不覆蓋另一份 revision；無 AI 摘要時仍能保存綁定 session revision 的人工註記。

### C09：資料驗證與模擬器

主要檔案：`modules/interview_evaluation/dataset.py`、`simulator.py`、`tests/fixtures/interview_engineering/` 與相應測試。

交付：個案包載入、版本／split 檢查、兩版一致性驗證、有限回覆觸發與 reveal ledger。工程 fixture 可使用器材借用／預約等非醫療內容測試狀態；正式入口未取得資料時回報 awaiting_dataset。

驗收：同案兩版可得資訊一致；重問不突破拒答；target 與自然問句不符時不洩露答案；多事件與更正正確；hidden profile 與 ledger 不出現在模型輸入。

### C10：三組實驗 runner

主要檔案：`modules/interview_evaluation/runner.py`、`scripts/run_interview_experiment.py`。

交付：全排程、輪替、獨立 agent／session、完整對話、成本、失敗與不可覆寫 run。先用 fake agents 完成，C12 接後端 real factory。

驗收：三組收到相同 fake 輸出時有同等揭露；以私有 sentinel 檢查所有模型請求無 hidden／reference 污染；預算耗盡仍保留未執行場次；資料變更導致不同版本紀錄；工程資料不被命名為研究成效。

### C11：標註與報表

主要檔案：`modules/interview_evaluation/review.py`、`scoring.py`、`reporting.py`、`scripts/export_interview_review.py`、`scripts/score_interview_experiment.py`。

交付：盲化 CSV／JSONL、標註匯入、論文指標與配對描述報表。評分不 import B 的規則判定、完成旗標或待辦集合來建立正解；可以共用型別及純檔案解析工具。

驗收：手算小例能重現分子分母；無依據新增內容降低忠實率；空摘要、未問即未知與全部交接無法刷高整體表現；pending_review 不當 N/A；任一版本不可評時不計該案彙整差異；人工 UI 修訂不影響原始分數。

### C12：整合與交付

主責整合者；三線只修自己交付引起的具體問題。必要修正可追加清楚命名的 fix commit，不把多線工作全部壓成無法追溯的一筆。

交付：合併三線、real API client 接線、CLI 入口與啟動說明、工程 demo、資料包放置規則及目前限制。更新 `docs/design/`、`docs/guides/` 與根 README 的新入口，保留舊入口。

驗收：實際操作瀏覽器完成訪談與交接；用 API 重啟測試恢復；用同一 engine factory 跑離線三組；人工標註匯入後能產生手算相符報告。執行相關舊回歸測試，確認既有 intake／window-period CLI 未被破壞。只需與本輪風險相關的測試，不以新增大量重複測試當完成標準。

## 11. 平行工作與合併規則

### 11.1 開始前

整合者先核對工作目錄與最新分支，記錄基準 SHA。若使用者目前 dev 已比本計畫新，閱讀差異並沿用現有成果，不重設回這份計畫的舊 SHA。保留使用者未提交變更；不得替使用者清空工作樹。

建議先建立 `feat/interview-integration`，在該分支完成 C01。確認 C01 已提交後，從同一基礎建立三個 worktree：

```powershell
git worktree add -b feat/interview-backend ../cw-interview-backend feat/interview-integration
git worktree add -b feat/interview-frontend ../cw-interview-frontend feat/interview-integration
git worktree add -b feat/interview-evaluation ../cw-interview-evaluation feat/interview-integration
```

上述命令假設分支與路徑尚不存在；若已存在，先確認後使用現有工作區，不強制覆寫。Git worktree 讓各線有自己的分支與工作目錄；不要讓三個 Agent 在同一 checkout 同時 git add／commit。

### 11.2 執行與交接

- 後端照 C02→C03→C04→C05；前端照 C06→C07→C08；實驗照 C09→C10／C11。
- 每個 commit 只包含本工作線的變更，完成對應驗收後提交，不一次 git add 其他人的檔案。
- 不為了等待另一線而停工：前端用 mock、實驗用 fake、後端用工程 fixture。
- 共用契約需要變更時，整合者統一處理並將新提交合入各線；不要由各線自己修改相同檔案。
- 各 Agent 回報 commit SHA、完成項目、實際驗收命令與結果、未完成事項及契約需求。不用「應該通過」代替測試紀錄。
- 三線完成後，由整合者在 integration 分支依後端→前端→實驗順序合併並執行 C12。採 merge 或 cherry-pick 擇一，不重複套用同一提交。
- 完成後保留本地 commits，提供 SHA 與建議合併方式；不自動 push、部署或合併遠端 PR。

## 12. 執行入口與完成層級

以下是本計畫要求實作的目標命令，並非目前 repo 已存在的命令。C12 文件需依最終入口核對；參數語意保持一致。

```powershell
# 開發展示：使用工程 fake，不呼叫模型 API
python -m clinical_warrant.interfaces.http --mode mock

# 前端工作區內
npm run dev

# 檢查外部資料包
python scripts/run_interview_experiment.py --dataset PATH_TO_DATASET --validate-only

# 離線工程驗收
python scripts/run_interview_experiment.py --dataset PATH_TO_ENGINEERING_FIXTURE --dry-run --output PATH_TO_NEW_RUN

# 真實模型執行：明確指定設定，不從 dry-run 自動轉入
python scripts/run_interview_experiment.py --dataset PATH_TO_DATASET --config PATH_TO_RUN_CONFIG --live --output PATH_TO_NEW_RUN

# 匯出盲化評閱與匯入標註計分
python scripts/export_interview_review.py --run PATH_TO_RUN --output PATH_TO_NEW_REVIEW
python scripts/score_interview_experiment.py --run PATH_TO_RUN --annotations PATH_TO_ANNOTATIONS --output PATH_TO_NEW_REPORT
```

run config 至少保存 model、可用生成設定、共同對話上限、模型呼叫／執行預算與固定時間基準。`--live` 缺模型或必要上限時明確報錯，不默默沿用舊 adapter 的預設模型。使用既有憑證設定；不把憑證放進 repo、Web build 或 run manifest。

| 完成層級 | 判定 |
| --- | --- |
| 工程可運作 | mock UI＋後端狀態／儲存＋fake 三組＋手算評分全部可重現 |
| 可小批試跑 | 已提供開發個案、來源與設定，可記錄真實模型輸出並人工檢視 |
| 可做封存評估 | 個案、腳本、提示、來源、模型與上限已固定，標註流程可用 |
| 研究結果可解讀 | 原始輸出、失敗、標註完成度與全部指標均已報告；仍限定於合成任務 |

本次 Codex 實作以第一層及後續層級所需工具為交付目標。正式個案包尚未交付，不是拖延前端／後端開發的理由；也不能用工程 fixtures 代替第二至第四層。

## 13. 可直接貼給各 Codex Agent 的啟動指令

### 13.1 整合 Agent：先執行 C01

```text
請閱讀 docs/plans/hiv-interview-poc-implementation-plan.md。
先核對目前分支與計畫基準差異，保留現有成果及使用者未提交變更。
本次先完成 C01：共用型別、JSON契約、API範例、agent port、run/annotation契約及檔案所有權。
研究個案、腳本內容、臨床reference/gold由我之後提供，不要自行湊正式資料。
完成必要的契約驗收後提交 C01，回報SHA、分支與三條worktree啟動方式。
依計畫處理一般實作細節；遇到真正缺少的研究決策才列出問題。
不要自動push或部署。
```

### 13.2 後端 Agent：C02–C05

```text
你負責計畫中的後端工作線，從已提交C01的backend worktree開始。
依序完成C02、C03、C04、C05，每階段驗收後分別commit。
沿用Python模組化單體，新增interview模組、獨立SQLite、A/A+/B與HTTP介面。
不要硬套舊單欄位orchestrator；保留原始對話、六態、事件、更正與來源。
不改前端/評分、不產生正式個案、不修改其他線擁有檔案。
共用契約需調整時提供具體差異給整合Agent；其餘工作持續以fake完成。
最後回報commit SHA、啟動方式、實際驗收及待整合事項，不自動push。
```

### 13.3 前端 Agent：C06–C08

```text
你負責計畫中的前端工作線，從已提交C01的frontend worktree開始。
依序完成C06、C07、C08，每階段驗收後分別commit。
用React+TypeScript+Vite，先接共同契約的mock transport，再保留real API client切換。
完成個案對話與個管師審閱兩種畫面，以及簡單session列表。
重點是可回查來源、清楚的失敗/未完成狀態，以及AI原稿與人工修訂分開。
前端不判醫療規則、不顯示內部研究分數、不加入額外醫療聊天。
不改Python/契約/正式資料；需要契約變更回報整合Agent。
最後回報commit SHA、畫面驗收、build結果及待整合事項，不自動push。
```

### 13.4 實驗 Agent：C09–C11

```text
你負責計畫中的實驗工具工作線，從已提交C01的evaluation worktree開始。
完成C09、C10、C11，按工作包分別commit；先注入fake agent，不等後端完成。
正式個案、腳本文字、reference/gold由我提供；只建立非醫療engineering fixtures。
建立資料包驗證、腳本模擬、A/A+/B隔離runner、盲化標註及獨立計分。
hidden profile、reveal ledger與評分標籤不可進模型或B狀態。
評分不使用B的完成旗標或policy函式當正解；pending_review不等於N/A。
人工UI修訂不納入AI成效；保留全部排定場次、失敗、成本與不可覆寫run。
最後回報commit SHA、手算驗證、CLI命令與資料供應需求，不自動push。
```

## 14. 依據與追溯

- 研究範圍及評估定義：論文初稿 v1，第 3.2–3.9 節與附錄 B。個案數與實驗設定屬規劃，並非已執行結果。
- [已核對的程式基準](https://github.com/v016604z/clinical-warrant-poc/tree/5d8c272bd0d7cf23051ff6a5447d65b40d947345)。第 2 節路徑以 `src/clinical_warrant/` 為相對基礎；`scripts/` 為 repo 根目錄下路徑。
- [現有架構文件](https://github.com/v016604z/clinical-warrant-poc/blob/5d8c272bd0d7cf23051ff6a5447d65b40d947345/docs/design/architecture.md)。新功能的依賴方向沿用既有分層。
- [FastAPI 官方功能文件](https://fastapi.tiangolo.com/features/)：HTTP介面及OpenAPI相關能力。
- [React 官方：從基礎建立應用](https://react.dev/learn/build-a-react-app-from-scratch)：Vite／TypeScript建立方式與SPA範圍。此計畫的選型是針對本輪小型PoC的設計決定。
- [Git 官方：git-worktree](https://git-scm.com/docs/git-worktree)：多工作目錄與分支隔離。

後續以此計畫的修訂版接續，不另保留互相矛盾的實驗組別、指標或資料介面。若研究端調整個案規格，連動更新契約、驗證器與使用文件，再交由各工作線接續。
